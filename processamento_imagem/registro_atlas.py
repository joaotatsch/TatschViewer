# -*- coding: utf-8 -*-
"""
Motor de registro anatômico multi-resolução para o Atlas Educativo (`processamento_imagem/registro_atlas.py`).

Fase A:
- Importação lazy de `SimpleITK` (zero overhead no startup).
- Isolamento intracraniano rápido (CT: `0–85 HU` + morfologia/maior componente; MR: foreground normalizado).
- Downsampling isotrópico (`2.5–3.0 mm`) exclusivo para otimização `MattesMutualInformation`.
- `sitk.CompositeTransform` com Estágio 1 Rígido (`Euler3DTransform`) + Estágio 2 Afim (`AffineTransform`),
  preparado para encadear o estágio elástico B-Spline na Fase B sem refatoração.
- Projeção das máscaras `uint8` no espaço físico exato da série (`Origin`, `Spacing`, `Direction`)
  obrigatoriamente via `sitk.sitkNearestNeighbor`.
"""
from __future__ import annotations

import gc
import logging
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Optional, Sequence, Tuple

import numpy as np

from core.atlas_mni_builder import (
    MNI_ORIGIN_RAS,
    MNI_SPACING_MM,
    gerar_template_intracraniano_mni152,
)
from core.task_runner import CancellationToken, TaskCancelledError
from core.volume_bridge import VolumeGeometry, numpy_to_sitk_image

logger = logging.getLogger(__name__)

ProgressCallback = Callable[[int, int, str], None]

_MNI_ORIGIN_LPS: Tuple[float, float, float] = (-float(MNI_ORIGIN_RAS[0]), -float(MNI_ORIGIN_RAS[1]), float(MNI_ORIGIN_RAS[2]))
_MNI_DIRECTION_LPS: Tuple[float, ...] = (-1.0, 0.0, 0.0, 0.0, -1.0, 0.0, 0.0, 0.0, 1.0)


def mni_array_para_sitk(arr: np.ndarray) -> Any:
    """Converte volume NumPy `(91, 109, 91)` em espaço MNI152 RAS para `SimpleITK.Image` em DICOM LPS."""
    import SimpleITK as sitk

    img = sitk.GetImageFromArray(np.ascontiguousarray(arr))
    img.SetOrigin(_MNI_ORIGIN_LPS)
    img.SetSpacing(MNI_SPACING_MM)
    img.SetDirection(_MNI_DIRECTION_LPS)
    return img


def reamostrar_isotropico(sitk_img: Any, spacing_mm: float = 2.8, *, is_label: bool = False, default_value: float = 0.0) -> Any:
    """Reamostra temporariamente uma imagem 3D SimpleITK para grade isotrópica (`2.5–3.0 mm`)."""
    import SimpleITK as sitk

    iso = float(max(2.0, min(3.5, spacing_mm)))
    new_size = [max(8, int(round((float(sz) * float(sp)) / iso))) for sz, sp in zip(sitk_img.GetSize(), sitk_img.GetSpacing())]
    interp = sitk.sitkNearestNeighbor if is_label else sitk.sitkLinear
    return sitk.Resample(
        sitk_img, new_size, sitk.Transform(), interp,
        sitk_img.GetOrigin(), (iso, iso, iso), sitk_img.GetDirection(),
        float(default_value), sitk_img.GetPixelID(),
    )


def _coords_z_fisicas_lps(sitk_img: Any, shape_zyx: Tuple[int, int, int]) -> np.ndarray:
    nz, ny, nx = shape_zyx
    oz = float(sitk_img.GetOrigin()[2])
    sx, sy, sz = (float(v) for v in sitk_img.GetSpacing())
    d = sitk_img.GetDirection()
    vx = (np.arange(nx, dtype=np.float32) * sx)[None, None, :]
    vy = (np.arange(ny, dtype=np.float32) * sy)[None, :, None]
    vz = (np.arange(nz, dtype=np.float32) * sz)[:, None, None]
    return np.asarray(oz + float(d[6]) * vx + float(d[7]) * vy + float(d[8]) * vz, dtype=np.float32)


def _maior_componente_conectado(sitk: Any, mask_u8: Any) -> Tuple[Any, int]:
    cc = sitk.ConnectedComponent(mask_u8)
    rel = sitk.RelabelComponent(cc, sortByObjectSize=True)
    largest = sitk.Cast(sitk.Equal(rel, 1), sitk.sitkUInt8)
    stats = sitk.StatisticsImageFilter()
    stats.Execute(largest)
    count = int(round(float(stats.GetSum())))
    del cc, rel, stats
    return largest, count


def isolar_conteudo_intracraniano(
    sitk_patient_iso: Any,
    modality: str = "CT",
    token: Optional[CancellationToken] = None,
) -> Tuple[Any, Any, int]:
    """Isola conteúdo intracraniano em CT (`0–85 HU` + morfologia/CC) ou MR (foreground normalizado)."""
    import SimpleITK as sitk

    if token is not None:
        token.raise_if_cancelled()

    arr = sitk.GetArrayFromImage(sitk_patient_iso).astype(np.float32, copy=False)
    mod = str(modality or "CT").strip().upper()
    wz = _coords_z_fisicas_lps(sitk_patient_iso, (int(arr.shape[0]), int(arr.shape[1]), int(arr.shape[2])))

    if mod == "CT":
        bone = (arr > 300.0) & (arr < 2500.0)
        head_z_keep = np.ones(arr.shape, dtype=bool)
        if int(np.count_nonzero(bone)) >= 64:
            wz_bone = wz[bone]
            z_low, z_vertex = float(np.percentile(wz_bone, 1.0)), float(np.percentile(wz_bone, 99.2))
            if (z_vertex - z_low) > 170.0:
                head_z_keep = wz >= (z_vertex - 155.0)

        raw_mask = sitk.GetImageFromArray(((arr >= 0.0) & (arr <= 85.0) & head_z_keep).astype(np.uint8))
        raw_mask.CopyInformation(sitk_patient_iso)
        eroded = sitk.BinaryErode(raw_mask, (1, 1, 1))
        largest, count = _maior_componente_conectado(sitk, eroded)
        if count >= 150:
            brain_mask = sitk.BinaryFillhole(sitk.BinaryDilate(largest, (1, 1, 1)))
        else:
            largest, count = _maior_componente_conectado(sitk, raw_mask)
            if count < 100:
                soft = sitk.GetImageFromArray(((arr > -150.0) & (arr < 250.0) & head_z_keep).astype(np.uint8))
                soft.CopyInformation(sitk_patient_iso)
                largest, count = _maior_componente_conectado(sitk, soft)
                del soft
            brain_mask = sitk.BinaryFillhole(largest)
        del raw_mask, eroded, largest

        mask_np = sitk.GetArrayFromImage(brain_mask) > 0
        voxels = int(np.count_nonzero(mask_np))
        norm = np.zeros(arr.shape, dtype=np.float32)
        if voxels > 0:
            norm[mask_np] = 0.15 + 0.85 * (np.clip(arr[mask_np], 0.0, 85.0) / 85.0)
        fixed_brain = sitk.GetImageFromArray(norm)
        fixed_brain.CopyInformation(sitk_patient_iso)
        return fixed_brain, brain_mask, voxels

    p_low, p_high = (float(v) for v in np.percentile(arr, [2.0, 99.0]))
    norm_mr = np.clip((arr - p_low) / max(1e-5, p_high - p_low), 0.0, 1.0).astype(np.float32)
    fg = norm_mr > 0.12
    if int(np.count_nonzero(fg)) >= 64:
        wz_fg = wz[fg]
        z_low, z_vertex = float(np.percentile(wz_fg, 1.0)), float(np.percentile(wz_fg, 99.2))
        if (z_vertex - z_low) > 175.0:
            fg &= wz >= (z_vertex - 155.0)

    fg_img = sitk.GetImageFromArray(fg.astype(np.uint8))
    fg_img.CopyInformation(sitk_patient_iso)
    opened = sitk.BinaryMorphologicalOpening(fg_img, (1, 1, 1))
    largest, count = _maior_componente_conectado(sitk, opened)
    if count < 150:
        largest, count = _maior_componente_conectado(sitk, fg_img)
    brain_mask = sitk.BinaryFillhole(largest)
    del fg_img, opened, largest

    mask_np = sitk.GetArrayFromImage(brain_mask) > 0
    voxels = int(np.count_nonzero(mask_np))
    fixed_brain = sitk.GetImageFromArray(np.where(mask_np, np.maximum(norm_mr, 0.12), 0.0).astype(np.float32))
    fixed_brain.CopyInformation(sitk_patient_iso)
    return fixed_brain, brain_mask, voxels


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
    """Resultado do registro anatômico (`sitk.CompositeTransform` Rígido + Afim, pronto para Fase B B-Spline)."""

    composite_transform: Any
    patient_geometry: VolumeGeometry
    patient_size_xyz: Tuple[int, int, int]
    elapsed_ms: float
    modality: str
    stage_metrics: Dict[str, float] = field(default_factory=dict)
    intracranial_voxels: int = 0
    used_affine: bool = True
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
        try:
            p_pat_lps = self.composite_transform.GetInverse().TransformPoint((-mx, -my, mz))
            return (
                -float(p_pat_lps[0]) + float(offset_rl_mm),
                -float(p_pat_lps[1]) + float(offset_ap_mm),
                float(p_pat_lps[2]) + float(offset_si_mm),
            )
        except Exception:
            return None

    def get_or_project_mask(self, layer_id: str, mni_mask_uint8: np.ndarray) -> np.ndarray:
        cached = self.projected_masks.get(layer_id)
        if cached is not None:
            return cached
        projected = projetar_mascara_para_paciente(mni_mask_uint8, self.composite_transform, self.patient_geometry, self.patient_size_xyz)
        self.projected_masks[layer_id] = projected
        return projected

    def clear_projected_masks(self) -> None:
        self.projected_masks.clear()


class AtlasRegistrationCache:
    """Cache LRU de sessão por `series_key` para troca instantânea entre camadas do Atlas."""

    def __init__(self, max_entries: int = 3) -> None:
        self._max_entries = max(1, int(max_entries))
        self._entries: "OrderedDict[str, AtlasRegistrationResult]" = OrderedDict()

    def get(self, series_key: str) -> Optional[AtlasRegistrationResult]:
        if not series_key or series_key not in self._entries:
            return None
        self._entries.move_to_end(series_key)
        return self._entries[series_key]

    def put(self, series_key: str, result: AtlasRegistrationResult) -> None:
        if not series_key:
            return
        self._entries[series_key] = result
        self._entries.move_to_end(series_key)
        while len(self._entries) > self._max_entries:
            _old_key, old_res = self._entries.popitem(last=False)
            old_res.clear_projected_masks()

    def invalidate(self, series_key: str) -> None:
        old_res = self._entries.pop(series_key, None)
        if old_res is not None:
            old_res.clear_projected_masks()

    def clear(self) -> None:
        for res in self._entries.values():
            res.clear_projected_masks()
        self._entries.clear()

    def __len__(self) -> int:
        return len(self._entries)


def _configurar_metodo_mi(
    sitk: Any, fixed_metric_mask: Any, *, learning_rate: float, max_iters: int,
    shrink_factors: Sequence[int], smoothing_sigmas: Sequence[float], sampling_per_level: Sequence[float],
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


def registrar_atlas_rigido_afim(
    np_array: np.ndarray,
    geometry: VolumeGeometry,
    modality: str = "CT",
    *,
    iso_spacing_mm: float = 2.8,
    token: Optional[CancellationToken] = None,
    progress_cb: Optional[ProgressCallback] = None,
) -> AtlasRegistrationResult:
    """Executa Fase A: isolamento intracraniano -> downsampling -> Rígido (Euler3D) -> Afim (AffineTransform)."""
    import SimpleITK as sitk

    t0 = time.perf_counter()
    iso = float(max(2.5, min(3.0, iso_spacing_mm)))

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

        _emit(15, "Isolando conteúdo intracraniano...")
        fixed_brain, brain_mask, intra_voxels = isolar_conteudo_intracraniano(patient_iso, modality=modality, token=token)
        patient_iso = None
        if intra_voxels < 64:
            raise RuntimeError("Conteúdo intracraniano insuficiente para registro anatômico automático.")

        fixed_metric_mask = sitk.BinaryDilate(brain_mask, (3, 3, 3))
        brain_mask = None
        moving_sitk = mni_array_para_sitk(gerar_template_intracraniano_mni152())
        moving_iso = reamostrar_isotropico(moving_sitk, iso, default_value=0.0)
        moving_sitk = None
        _check_cancel()

        _emit(22, "Alinhando centro de massa intracraniano...")
        rigid_tx = sitk.CenteredTransformInitializer(
            fixed_brain, moving_iso, sitk.Euler3DTransform(), sitk.CenteredTransformInitializerFilter.MOMENTS,
        )

        _emit(28, "Estágio 1/2 — Registro rígido (rotação e translação)...")
        reg_rigid = _configurar_metodo_mi(
            sitk, fixed_metric_mask, learning_rate=2.0, max_iters=70,
            shrink_factors=(2, 1), smoothing_sigmas=(2.0, 0.5), sampling_per_level=(0.25, 0.35),
        )
        reg_rigid.SetInitialTransform(rigid_tx, inPlace=True)
        _anexar_callbacks_iteracao(
            sitk, reg_rigid, token=token, progress_cb=progress_cb,
            pct_start=28, pct_end=60, max_total_iters=110, stage_label="Estágio 1/2 — Registro rígido...",
        )
        reg_rigid.Execute(fixed_brain, moving_iso)
        _check_cancel()
        rigid_metric = float(reg_rigid.GetMetricValue())

        _emit(62, "Estágio 2/2 — Registro afim (escala e proporção craniana)...")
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
            pct_start=62, pct_end=94, max_total_iters=95, stage_label="Estágio 2/2 — Registro afim...",
        )
        reg_affine.Execute(fixed_brain, moving_iso)
        _check_cancel()
        affine_metric = float(reg_affine.GetMetricValue())

        composite = sitk.CompositeTransform(3)
        composite.AddTransform(rigid_tx)
        used_affine = _matriz_afim_valida(affine_tx) and (affine_metric <= rigid_metric + 0.03)
        if used_affine:
            composite.AddTransform(affine_tx)
        else:
            logger.warning("Estágio afim descartado por guarda de estabilidade (rigid=%.4f affine=%.4f).", rigid_metric, affine_metric)

        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        _emit(100, f"Registro concluído ({elapsed_ms / 1000.0:.1f} s).")
        logger.info("Atlas registrado (%s, %.1f ms, rigid=%.4f, affine=%.4f, used_affine=%s).", modality, elapsed_ms, rigid_metric, affine_metric, used_affine)
        return AtlasRegistrationResult(
            composite_transform=composite, patient_geometry=geometry, patient_size_xyz=patient_size_xyz,
            elapsed_ms=elapsed_ms, modality=str(modality or "CT").upper(),
            stage_metrics={"rigid_metric": rigid_metric, "affine_metric": affine_metric},
            intracranial_voxels=intra_voxels, used_affine=used_affine,
        )
    except TaskCancelledError:
        raise
    finally:
        del patient_sitk, patient_iso, fixed_brain, brain_mask, fixed_metric_mask, moving_sitk, moving_iso
        gc.collect()
