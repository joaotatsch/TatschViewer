# -*- coding: utf-8 -*-
"""
Motor de registro anatômico multi-resolução para o Atlas Educativo (`processamento_imagem/registro_atlas.py`).

Suporta:
- **Fase A (`anatomical`)**: Isolamento intracraniano + downsampling `2.8 mm` + `Euler3DTransform`
  + `AffineTransform` em `sitk.CompositeTransform`.
- **Fase B (`elastic`)**: Refinamento elástico grosseiro `sitk.BSplineTransformInitializer`
  (`4×4×4` sobre ROI intracraniano, `LBFGSB` com bounds em mm) acoplado ao mesmo
  `sitk.CompositeTransform`, mantendo cancelamento cooperativo via `CancellationToken`.
- Projeção das máscaras `uint8` via `sitk.sitkNearestNeighbor` seguida de recorte anatômico
  pós-registro (zero vazamento sobre osso `> 110 HU`, seios da face ou ar).
"""
from __future__ import annotations

import gc
import logging
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Optional, Sequence, Tuple, Union

import numpy as np

from core.atlas_mni_builder import (
    carregar_brain_mask_mni152,
    carregar_template_ct_hu_mni152,
    gerar_template_intracraniano_mni152,
)
from core.task_runner import CancellationToken, TaskCancelledError
from core.volume_bridge import VolumeGeometry, numpy_to_sitk_image
from processamento_imagem.mascara_intracraniana import (
    aplicar_recorte_intracraniano,
    construir_mascara_recorte_paciente,
    isolar_conteudo_intracraniano,
    mapear_ct_para_registro,
    mni_array_para_sitk,
    reamostrar_isotropico,
)

logger = logging.getLogger(__name__)

ProgressCallback = Callable[[int, int, str], None]
CacheKey = Union[str, Tuple[str, str]]

__all__ = [
    "AtlasRegistrationCache",
    "AtlasRegistrationResult",
    "gerar_template_intracraniano_mni152",
    "isolar_conteudo_intracraniano",
    "mni_array_para_sitk",
    "projetar_mascara_para_paciente",
    "reamostrar_isotropico",
    "registrar_atlas_anatomico",
    "registrar_atlas_rigido_afim",
]


def projetar_mascara_para_paciente(
    mni_mask_uint8: np.ndarray,
    composite_transform: Any,
    patient_geometry: VolumeGeometry,
    patient_size_xyz: Tuple[int, int, int],
) -> np.ndarray:
    """Projeta máscara `uint8` MNI152 no espaço físico exato do paciente com `sitk.sitkNearestNeighbor`."""
    import SimpleITK as sitk

    moving_mask = mni_array_para_sitk(np.ascontiguousarray(mni_mask_uint8, dtype=np.uint8))
    resampled = sitk.Resample(
        moving_mask,
        [int(patient_size_xyz[0]), int(patient_size_xyz[1]), int(patient_size_xyz[2])],
        composite_transform,
        sitk.sitkNearestNeighbor,
        patient_geometry.origin_lps,
        patient_geometry.spacing,
        patient_geometry.direction_lps,
        0,
        sitk.sitkUInt8,
    )
    arr_out = np.ascontiguousarray(sitk.GetArrayFromImage(resampled), dtype=np.uint8)
    del moving_mask, resampled
    return arr_out


@dataclass
class AtlasRegistrationResult:
    """Resultado do registro anatômico (`sitk.CompositeTransform`: Rígido + Afim [+ Elástico B-Spline])."""

    composite_transform: Any
    patient_geometry: VolumeGeometry
    patient_size_xyz: Tuple[int, int, int]
    elapsed_ms: float
    modality: str
    stage_metrics: Dict[str, float] = field(default_factory=dict)
    intracranial_voxels: int = 0
    used_affine: bool = True
    used_bspline: bool = False
    alignment_mode: str = "anatomical"
    linear_transform: Optional[Any] = field(default=None, repr=False)
    clip_mask_packed: Optional[np.ndarray] = field(default=None, repr=False)
    projected_masks: Dict[str, np.ndarray] = field(default_factory=dict, repr=False)

    def transform_patient_ras_to_mni_ras(
        self, world_ras: Sequence[float], *, offset_rl_mm: float = 0.0, offset_ap_mm: float = 0.0, offset_si_mm: float = 0.0,
    ) -> Tuple[float, float, float]:
        wx = float(world_ras[0]) - float(offset_rl_mm)
        wy = float(world_ras[1]) - float(offset_ap_mm)
        wz = float(world_ras[2]) - float(offset_si_mm)
        p_mni_lps = self.composite_transform.TransformPoint((-wx, -wy, wz))
        return (-float(p_mni_lps[0]), -float(p_mni_lps[1]), float(p_mni_lps[2]))

    def transform_mni_ras_to_patient_ras(
        self, mni_ras: Sequence[float], *, offset_rl_mm: float = 0.0, offset_ap_mm: float = 0.0, offset_si_mm: float = 0.0,
    ) -> Optional[Tuple[float, float, float]]:
        mx, my, mz = float(mni_ras[0]), float(mni_ras[1]), float(mni_ras[2])
        tx_list = [self.composite_transform]
        if self.linear_transform is not None:
            tx_list.append(self.linear_transform)
        for tx in tx_list:
            try:
                p_pat_lps = tx.GetInverse().TransformPoint((-mx, -my, mz))
                return (
                    -float(p_pat_lps[0]) + float(offset_rl_mm),
                    -float(p_pat_lps[1]) + float(offset_ap_mm),
                    float(p_pat_lps[2]) + float(offset_si_mm),
                )
            except Exception:
                continue
        return None

    def get_or_project_mask(self, layer_id: str, mni_mask_uint8: np.ndarray) -> np.ndarray:
        cached = self.projected_masks.get(layer_id)
        if cached is not None:
            return cached
        projected = projetar_mascara_para_paciente(
            mni_mask_uint8, self.composite_transform, self.patient_geometry, self.patient_size_xyz,
        )
        clipped = aplicar_recorte_intracraniano(projected, self.clip_mask_packed)
        self.projected_masks[layer_id] = clipped
        return clipped

    def clear_projected_masks(self) -> None:
        self.projected_masks.clear()


class AtlasRegistrationCache:
    """Cache LRU de sessão indexado por `series_key` ou `(series_key, alignment_mode)`."""

    def __init__(self, max_entries: int = 4) -> None:
        self._max_entries = max(1, int(max_entries))
        self._entries: "OrderedDict[str, AtlasRegistrationResult]" = OrderedDict()

    @staticmethod
    def _norm_key(key: CacheKey) -> str:
        if isinstance(key, tuple):
            return f"{key[0]}::{key[1]}" if key[0] else ""
        return str(key or "")

    def get(self, key: CacheKey) -> Optional[AtlasRegistrationResult]:
        k = self._norm_key(key)
        if not k or k not in self._entries:
            return None
        self._entries.move_to_end(k)
        return self._entries[k]

    def put(self, key: CacheKey, result: AtlasRegistrationResult) -> None:
        k = self._norm_key(key)
        if not k:
            return
        self._entries[k] = result
        self._entries.move_to_end(k)
        while len(self._entries) > self._max_entries:
            _old_key, old_res = self._entries.popitem(last=False)
            old_res.clear_projected_masks()

    def invalidate(self, key: CacheKey) -> None:
        k = self._norm_key(key)
        if not k:
            return
        old_res = self._entries.pop(k, None)
        if old_res is not None:
            old_res.clear_projected_masks()
        if "::" not in k:
            for item_k in [cand for cand in list(self._entries.keys()) if cand.startswith(f"{k}::")]:
                rem = self._entries.pop(item_k, None)
                if rem is not None:
                    rem.clear_projected_masks()

    def clear(self) -> None:
        for res in self._entries.values():
            res.clear_projected_masks()
        self._entries.clear()

    def __len__(self) -> int:
        return len(self._entries)


def _configurar_metodo_mi(
    sitk: Any, fixed_metric_mask: Any, *, learning_rate: float, max_iters: int,
    shrink_factors: Sequence[int], smoothing_sigmas: Sequence[float], sampling_per_level: Sequence[float],
    usar_gd: bool = True,
) -> Any:
    reg = sitk.ImageRegistrationMethod()
    reg.SetMetricAsMattesMutualInformation(numberOfHistogramBins=32)
    reg.SetMetricSamplingStrategy(reg.RANDOM)
    reg.SetMetricSamplingPercentagePerLevel(list(sampling_per_level), seed=42)
    if fixed_metric_mask is not None:
        reg.SetMetricFixedMask(fixed_metric_mask)
    reg.SetInterpolator(sitk.sitkLinear)
    reg.SetShrinkFactorsPerLevel(list(shrink_factors))
    reg.SetSmoothingSigmasPerLevel(list(smoothing_sigmas))
    reg.SmoothingSigmasAreSpecifiedInPhysicalUnitsOn()
    if usar_gd:
        reg.SetOptimizerAsRegularStepGradientDescent(
            learningRate=float(learning_rate), minStep=1e-3, numberOfIterations=int(max_iters),
            relaxationFactor=0.5, gradientMagnitudeTolerance=1e-4,
        )
        reg.SetOptimizerScalesFromPhysicalShift()
    return reg


def _anexar_callbacks_iteracao(
    sitk: Any, reg: Any, *, token: Optional[CancellationToken], progress_cb: Optional[ProgressCallback],
    pct_start: int, pct_end: int, max_total_iters: int, stage_label: str,
) -> None:
    estado = {"iter": 0}

    def _on_iter() -> None:
        estado["iter"] += 1
        if token is not None and token.is_cancelled:
            reg.StopRegistration()
            return
        if progress_cb is not None:
            frac = min(1.0, estado["iter"] / float(max(1, max_total_iters)))
            progress_cb(int(round(pct_start + frac * (pct_end - pct_start))), 100, stage_label)

    reg.AddCommand(sitk.sitkIterationEvent, _on_iter)


def _matriz_afim_valida(affine_tx: Any) -> bool:
    det = float(np.linalg.det(np.asarray(affine_tx.GetMatrix(), dtype=np.float64).reshape(3, 3)))
    return 0.45 <= det <= 2.25


def _executar_estagio_bspline(
    sitk: Any,
    fixed_brain: Any,
    moving_iso: Any,
    fixed_metric_mask: Any,
    linear_composite: Any,
    *,
    max_disp_mm: float = 10.0,
    token: Optional[CancellationToken] = None,
    progress_cb: Optional[ProgressCallback] = None,
) -> Tuple[Any, float]:
    """Estágio 3/3 (Fase B): grade B-Spline grosseira `4×4×4` no ROI craniano com LBFGSB limitado."""
    coords = np.argwhere(sitk.GetArrayFromImage(fixed_metric_mask) > 0)
    if coords.shape[0] > 0:
        z0, y0, x0 = (int(v) for v in coords.min(axis=0))
        z1, y1, x1 = (int(v) for v in coords.max(axis=0))
        roi_img = sitk.RegionOfInterest(fixed_brain, size=[max(8, x1 - x0 + 1), max(8, y1 - y0 + 1), max(8, z1 - z0 + 1)], index=[x0, y0, z0])
    else:
        roi_img = fixed_brain

    bs_tx = sitk.BSplineTransformInitializer(roi_img, [4, 4, 4], 3)
    del roi_img
    reg_bs = _configurar_metodo_mi(
        sitk, fixed_metric_mask, learning_rate=1.0, max_iters=18,
        shrink_factors=(2, 1), smoothing_sigmas=(2.0, 0.5), sampling_per_level=(0.18, 0.22), usar_gd=False,
    )
    bound = float(max(2.0, min(14.0, max_disp_mm)))
    reg_bs.SetOptimizerAsLBFGSB(
        gradientConvergenceTolerance=1e-4,
        numberOfIterations=18,
        maximumNumberOfCorrections=5,
        maximumNumberOfFunctionEvaluations=35,
        costFunctionConvergenceFactor=1e8,
        lowerBound=-bound,
        upperBound=bound,
    )
    reg_bs.SetMovingInitialTransform(linear_composite)
    reg_bs.SetInitialTransform(bs_tx, inPlace=True)
    _anexar_callbacks_iteracao(
        sitk, reg_bs, token=token, progress_cb=progress_cb,
        pct_start=66, pct_end=96, max_total_iters=30,
        stage_label="Estágio 3/3 — Refinamento elástico B-Spline...",
    )
    reg_bs.Execute(fixed_brain, moving_iso)
    return bs_tx, float(reg_bs.GetMetricValue())


def registrar_atlas_rigido_afim(
    np_array: np.ndarray,
    geometry: VolumeGeometry,
    modality: str = "CT",
    *,
    iso_spacing_mm: Optional[float] = None,
    include_bspline: bool = False,
    max_bspline_disp_mm: float = 10.0,
    token: Optional[CancellationToken] = None,
    progress_cb: Optional[ProgressCallback] = None,
) -> AtlasRegistrationResult:
    """Executa registro MNI152 -> Paciente (Fase A: Rígido+Afim; Fase B opcional: +Elástico B-Spline)."""
    import SimpleITK as sitk

    t0 = time.perf_counter()
    iso_target = (3.0 if include_bspline else 2.8) if iso_spacing_mm is None else float(iso_spacing_mm)
    iso = float(max(2.5, min(3.0, iso_target)))

    def _emit(pct: int, msg: str) -> None:
        if progress_cb is not None:
            progress_cb(pct, 100, msg)

    def _check_cancel() -> None:
        if token is not None:
            token.raise_if_cancelled()

    _check_cancel()
    _emit(5, "Preparando volume e template MNI152...")
    nz, ny, nx = (int(np_array.shape[0]), int(np_array.shape[1]), int(np_array.shape[2]))
    patient_size_xyz = (nx, ny, nz)

    patient_sitk = patient_iso = fixed_brain = brain_mask = fixed_metric_mask = moving_sitk = moving_iso = None
    try:
        patient_sitk = numpy_to_sitk_image(np_array, geometry)
        patient_iso = reamostrar_isotropico(patient_sitk, iso, default_value=-1000.0 if modality.upper() == "CT" else 0.0)
        patient_sitk = None
        _check_cancel()

        _emit(14, "Isolando cavidade intracraniana (parênquima + líquor)...")
        fixed_brain, brain_mask, intra_voxels = isolar_conteudo_intracraniano(patient_iso, modality=modality, token=token)
        patient_iso = None
        if intra_voxels < 64:
            raise RuntimeError("Conteúdo intracraniano insuficiente para registro anatômico automático.")

        clip_packed = construir_mascara_recorte_paciente(np_array, geometry, modality, brain_mask)
        fixed_metric_mask = sitk.BinaryDilate(brain_mask, (2 if include_bspline else 3,) * 3)
        brain_mask = None
        if str(modality or "CT").strip().upper() == "CT":
            has_skull = bool(np.any(sitk.GetArrayViewFromImage(fixed_brain) > 0.74))
            mni_bm = carregar_brain_mask_mni152() > 0
            halo_mni: Optional[np.ndarray] = None
            if has_skull:
                halo_mni = sitk.GetArrayFromImage(sitk.BinaryDilate(mni_array_para_sitk(mni_bm.astype(np.uint8)), (2, 2, 2))) > 0
            mni_tpl = mapear_ct_para_registro(
                carregar_template_ct_hu_mni152().astype(np.float32), mni_bm, include_inner_table=has_skull, halo_mask=halo_mni,
            )
            moving_sitk = mni_array_para_sitk(mni_tpl)
        else:
            moving_sitk = mni_array_para_sitk(gerar_template_intracraniano_mni152("MR"))
        moving_iso = reamostrar_isotropico(moving_sitk, iso, default_value=0.0)
        moving_sitk = None
        _check_cancel()

        _emit(20, "Alinhando centro de massa intracraniano...")
        rigid_tx = sitk.CenteredTransformInitializer(
            fixed_brain, moving_iso, sitk.Euler3DTransform(), sitk.CenteredTransformInitializerFilter.MOMENTS,
        )

        _emit(26, "Estágio 1 — Registro rígido (rotação e translação)...")
        reg_rigid = _configurar_metodo_mi(
            sitk, fixed_metric_mask, learning_rate=2.0, max_iters=70,
            shrink_factors=(2, 1), smoothing_sigmas=(2.0, 0.5), sampling_per_level=(0.25, 0.35),
        )
        reg_rigid.SetInitialTransform(rigid_tx, inPlace=True)
        _anexar_callbacks_iteracao(
            sitk, reg_rigid, token=token, progress_cb=progress_cb,
            pct_start=26, pct_end=48 if include_bspline else 60, max_total_iters=110,
            stage_label="Estágio 1 — Registro rígido...",
        )
        reg_rigid.Execute(fixed_brain, moving_iso)
        _check_cancel()
        rigid_metric = float(reg_rigid.GetMetricValue())

        _emit(50 if include_bspline else 62, "Estágio 2 — Registro afim (escala craniana)...")
        affine_tx = sitk.AffineTransform(3)
        affine_tx.SetCenter(rigid_tx.GetCenter())
        reg_affine = _configurar_metodo_mi(
            sitk, fixed_metric_mask, learning_rate=1.0, max_iters=60,
            shrink_factors=(2, 1), smoothing_sigmas=(1.5, 0.5), sampling_per_level=(0.25, 0.35),
        )
        reg_affine.SetMovingInitialTransform(rigid_tx)
        reg_affine.SetInitialTransform(affine_tx, inPlace=True)
        _anexar_callbacks_iteracao(
            sitk, reg_affine, token=token, progress_cb=progress_cb,
            pct_start=50 if include_bspline else 62, pct_end=65 if include_bspline else 94, max_total_iters=95,
            stage_label="Estágio 2 — Registro afim...",
        )
        reg_affine.Execute(fixed_brain, moving_iso)
        _check_cancel()
        affine_metric = float(reg_affine.GetMetricValue())

        linear_composite = sitk.CompositeTransform(3)
        linear_composite.AddTransform(rigid_tx)
        used_affine = _matriz_afim_valida(affine_tx) and (affine_metric <= rigid_metric + 0.03)
        if used_affine:
            linear_composite.AddTransform(affine_tx)
        base_metric = affine_metric if used_affine else rigid_metric
        metrics: Dict[str, float] = {"rigid_metric": rigid_metric, "affine_metric": affine_metric}

        used_bspline = False
        final_composite = linear_composite
        if include_bspline:
            _emit(66, "Estágio 3/3 — Refinamento elástico B-Spline...")
            bs_tx, bspline_metric = _executar_estagio_bspline(
                sitk, fixed_brain, moving_iso, fixed_metric_mask, linear_composite,
                max_disp_mm=max_bspline_disp_mm, token=token, progress_cb=progress_cb,
            )
            _check_cancel()
            metrics["bspline_metric"] = bspline_metric
            if bspline_metric <= base_metric + 0.01:
                final_composite = sitk.CompositeTransform(3)
                for idx in range(linear_composite.GetNumberOfTransforms()):
                    final_composite.AddTransform(linear_composite.GetNthTransform(idx))
                final_composite.AddTransform(bs_tx)
                used_bspline = True

        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        _emit(100, f"Registro concluído ({elapsed_ms / 1000.0:.1f} s).")
        logger.info("Atlas registrado (%s, %.1f ms, affine=%s, bspline=%s).", modality, elapsed_ms, used_affine, used_bspline)
        return AtlasRegistrationResult(
            composite_transform=final_composite,
            linear_transform=linear_composite,
            patient_geometry=geometry,
            patient_size_xyz=patient_size_xyz,
            elapsed_ms=elapsed_ms,
            modality=str(modality or "CT").upper(),
            stage_metrics=metrics,
            intracranial_voxels=intra_voxels,
            used_affine=used_affine,
            used_bspline=used_bspline,
            alignment_mode="elastic" if used_bspline else "anatomical",
            clip_mask_packed=clip_packed,
        )
    except TaskCancelledError:
        raise
    finally:
        del patient_sitk, patient_iso, fixed_brain, brain_mask, fixed_metric_mask, moving_sitk, moving_iso
        gc.collect()


registrar_atlas_anatomico = registrar_atlas_rigido_afim
