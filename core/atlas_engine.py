# -*- coding: utf-8 -*-
"""
Motor de registro estereotáxico aproximado (`Patient RAS <-> MNI152 RAS`) e consulta O(1)
do Atlas Educativo e Territórios Arteriais (`core/atlas_engine.py`).

Características:
- Zero impacto no startup: máscaras `uint8` só são carregadas quando o Atlas é ativado.
- Auto-alinhamento rápido (`< 15 ms`, subamostrado) pela caixa intracraniana do paciente,
  recortando automaticamente o pescoço em Angio-TC crânio+pescoço (`Z > 175 mm`).
- Suporte a ajuste fino manual (deslocamentos AP/SI em mm) e consulta direta em espaço MNI.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, Optional, Sequence, Tuple

import numpy as np

from core.atlas_catalog import (
    LAYER_NEURO_PENFIELD,
    AtlasStructureInfo,
    get_structure_info,
)
from core.atlas_mni_builder import (
    MNI_BRAIN_BOUNDS_RAS,
    MNI_ORIGIN_RAS,
    MNI_SHAPE_ZYX,
    MNI_SPACING_MM,
    carregar_mascaras_mni152,
)
from core.atlas_picking import amostrar_mascara_grade_ras, volume_geometry_para_vtk_ras
from core.atlas_visual import filtrar_hemisferio_mni


@dataclass(frozen=True)
class AtlasRegistration:
    """Mapeamento afim linear separável entre coordenadas RAS do paciente e espaço MNI152."""

    patient_bounds_ras: Tuple[float, float, float, float, float, float]
    mni_bounds_ras: Tuple[float, float, float, float, float, float] = MNI_BRAIN_BOUNDS_RAS
    offset_ap_mm: float = 0.0
    offset_si_mm: float = 0.0
    offset_rl_mm: float = 0.0

    def _scales(self) -> Tuple[float, float, float]:
        px0, px1, py0, py1, pz0, pz1 = self.patient_bounds_ras
        mx0, mx1, my0, my1, mz0, mz1 = self.mni_bounds_ras
        return (
            max(1e-3, (px1 - px0) / max(1e-3, mx1 - mx0)),
            max(1e-3, (py1 - py0) / max(1e-3, my1 - my0)),
            max(1e-3, (pz1 - pz0) / max(1e-3, mz1 - mz0)),
        )

    def world_to_mni(self, world_ras: Sequence[float]) -> Tuple[float, float, float]:
        wx, wy, wz = float(world_ras[0]), float(world_ras[1]), float(world_ras[2])
        px0, px1, py0, py1, pz0, pz1 = self.patient_bounds_ras
        mx0, mx1, my0, my1, mz0, mz1 = self.mni_bounds_ras
        pcx = (px0 + px1) * 0.5 + self.offset_rl_mm
        pcy = (py0 + py1) * 0.5 + self.offset_ap_mm
        pcz = (pz0 + pz1) * 0.5 + self.offset_si_mm
        mcx, mcy, mcz = (mx0 + mx1) * 0.5, (my0 + my1) * 0.5, (mz0 + mz1) * 0.5
        sx, sy, sz = self._scales()
        return (
            mcx + (wx - pcx) / sx,
            mcy + (wy - pcy) / sy,
            mcz + (wz - pcz) / sz,
        )

    def mni_to_world(self, mni_ras: Sequence[float]) -> Tuple[float, float, float]:
        mx, my, mz = float(mni_ras[0]), float(mni_ras[1]), float(mni_ras[2])
        px0, px1, py0, py1, pz0, pz1 = self.patient_bounds_ras
        mx0, mx1, my0, my1, mz0, mz1 = self.mni_bounds_ras
        pcx = (px0 + px1) * 0.5 + self.offset_rl_mm
        pcy = (py0 + py1) * 0.5 + self.offset_ap_mm
        pcz = (pz0 + pz1) * 0.5 + self.offset_si_mm
        mcx, mcy, mcz = (mx0 + mx1) * 0.5, (my0 + my1) * 0.5, (mz0 + mz1) * 0.5
        sx, sy, sz = self._scales()
        return (
            pcx + (mx - mcx) * sx,
            pcy + (my - mcy) * sy,
            pcz + (mz - mcz) * sz,
        )

    def overlay_origin_and_spacing_ras(self) -> Tuple[Tuple[float, float, float], Tuple[float, float, float]]:
        """Devolve `(origin_ras, spacing_mm)` para posicionar o volume `91×109×91` no paciente."""
        sx, sy, sz = self._scales()
        orig = self.mni_to_world(MNI_ORIGIN_RAS)
        sp = (MNI_SPACING_MM[0] * sx, MNI_SPACING_MM[1] * sy, MNI_SPACING_MM[2] * sz)
        return orig, sp

    def with_offsets(self, *, offset_ap_mm: float, offset_si_mm: float, offset_rl_mm: float = 0.0) -> "AtlasRegistration":
        return AtlasRegistration(
            patient_bounds_ras=self.patient_bounds_ras,
            mni_bounds_ras=self.mni_bounds_ras,
            offset_ap_mm=float(offset_ap_mm),
            offset_si_mm=float(offset_si_mm),
            offset_rl_mm=float(offset_rl_mm),
        )


@dataclass(frozen=True)
class AtlasHitResult:
    structure: AtlasStructureInfo
    hemisphere: str
    mni_mm: Tuple[float, float, float]
    world_ras_mm: Tuple[float, float, float]


def _voxel_indices_para_mundo_ras(
    coords_zyx: np.ndarray,
    sub_shape: Tuple[int, int, int],
    strides_zyx: Tuple[int, int, int],
    volume_bounds_ras: Tuple[float, float, float, float, float, float],
    origin_ras: Optional[Tuple[float, float, float]] = None,
    spacing: Optional[Tuple[float, float, float]] = None,
    direction_vtk: Optional[Sequence[float]] = None,
) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """
    Converte índices subamostrados `(iz, iy, ix)` de `np_array` para coordenadas físicas RAS (mm)
    respeitando integralmente `origin_ras`, `spacing` e `DirectionMatrix` do VTK (`LPS -> RAS`).
    """
    sz, sy, sx = strides_zyx
    if origin_ras is not None and spacing is not None and direction_vtk is not None and len(direction_vtk) == 9:
        vx = (coords_zyx[:, 2].astype(np.float64) * float(sx)) * float(spacing[0])
        vy = (coords_zyx[:, 1].astype(np.float64) * float(sy)) * float(spacing[1])
        vz = (coords_zyx[:, 0].astype(np.float64) * float(sz)) * float(spacing[2])
        d = np.asarray(direction_vtk, dtype=np.float64).reshape(3, 3)
        ox, oy, oz = float(origin_ras[0]), float(origin_ras[1]), float(origin_ras[2])
        wx = ox + d[0, 0] * vx + d[0, 1] * vy + d[0, 2] * vz
        wy = oy + d[1, 0] * vx + d[1, 1] * vy + d[1, 2] * vz
        wz = oz + d[2, 0] * vx + d[2, 1] * vy + d[2, 2] * vz
        return wx, wy, wz

    bx0, bx1, by0, by1, bz0, bz1 = volume_bounds_ras
    nz_s, ny_s, nx_s = sub_shape
    wx = bx0 + (coords_zyx[:, 2].astype(np.float64) / max(1.0, float(nx_s - 1))) * (bx1 - bx0)
    wy = by0 + (coords_zyx[:, 1].astype(np.float64) / max(1.0, float(ny_s - 1))) * (by1 - by0)
    wz = bz0 + (coords_zyx[:, 0].astype(np.float64) / max(1.0, float(nz_s - 1))) * (bz1 - bz0)
    return wx, wy, wz


def _estimar_bounds_intracraniano(
    np_array: Optional[np.ndarray],
    volume_bounds_ras: Tuple[float, float, float, float, float, float],
    modality: str = "CT",
    *,
    origin_ras: Optional[Tuple[float, float, float]] = None,
    spacing: Optional[Tuple[float, float, float]] = None,
    direction_vtk: Optional[Sequence[float]] = None,
) -> Tuple[float, float, float, float, float, float]:
    """
    Estima a caixa intracraniana real do paciente em coordenadas VTK RAS (`< 15 ms`):
    - Usa `origin_ras + D_vtk @ (idx * spacing)` para respeitar `LPS -> RAS` e qualquer direção DICOM.
    - Em TC, isola a calota craniana densa (`> 380 HU`, rejeitando mesa/suporte) e ajusta X/Y na
      banda supratentorial (`[z_vertex - 95, z_vertex - 15] mm`), evitando distorção por nariz,
      maxila, mandíbula ou ombros, com recuo para a tábua interna (~6 mm) e altura encefálica padrão (138 mm).
    """
    bx0, bx1, by0, by1, bz0, bz1 = (float(v) for v in volume_bounds_ras)
    if np_array is None or np_array.ndim != 3 or np_array.size == 0:
        return (bx0, bx1, by0, by1, bz0, bz1)

    nz, ny, nx = np_array.shape
    sz = max(1, nz // 56)
    sy = max(1, ny // 72)
    sx = max(1, nx // 72)
    sub = np_array[::sz, ::sy, ::sx]

    mod = str(modality or "CT").strip().upper()
    used_skull = False
    if mod == "CT":
        skull = (sub > 380) & (sub < 2500)
        if int(np.count_nonzero(skull)) >= 64:
            mask = skull
            used_skull = True
        else:
            brain_soft = (sub > 10) & (sub < 120)
            mask = brain_soft if int(np.count_nonzero(brain_soft)) >= 64 else ((sub > -150) & (sub < 1800))
    else:
        sub_f = sub.astype(np.float32, copy=False)
        vmax = float(np.percentile(sub_f, 99.0))
        vmin = float(np.min(sub_f))
        mask = sub_f > (vmin + 0.14 * max(1e-6, vmax - vmin))

    coords = np.argwhere(mask)
    if coords.shape[0] < 32:
        return (bx0, bx1, by0, by1, bz0, bz1)

    wx, wy, wz = _voxel_indices_para_mundo_ras(
        coords,
        (int(sub.shape[0]), int(sub.shape[1]), int(sub.shape[2])),
        (sz, sy, sx),
        (bx0, bx1, by0, by1, bz0, bz1),
        origin_ras=origin_ras,
        spacing=spacing,
        direction_vtk=direction_vtk,
    )

    z_low = float(np.percentile(wz, 1.5))
    z_vertex = float(np.percentile(wz, 99.2))
    span_z_raw = z_vertex - z_low

    # Ancora o polo superior no vértex da tábua interna e limita a altura ao encéfalo MNI (~138 mm)
    if used_skull:
        pz1 = z_vertex - min(6.0, span_z_raw * 0.045)
        if span_z_raw > 148.0:
            pz0 = pz1 - 138.0
        elif span_z_raw >= 105.0:
            pz0 = max(z_low + 4.0, pz1 - 138.0)
        else:
            pz0 = z_low
    else:
        pz1 = z_vertex - min(5.0, span_z_raw * 0.035)
        pz0 = (pz1 - 138.0) if span_z_raw > 152.0 else z_low

    # Ajusta X/Y preferencialmente na banda da calota supratentorial (acima de órbitas/maxila/ombros)
    vault_mask = (wz >= (z_vertex - 95.0)) & (wz <= (z_vertex - 15.0))
    if int(np.count_nonzero(vault_mask)) >= 48:
        wx_fit, wy_fit = wx[vault_mask], wy[vault_mask]
    else:
        head_mask = wz >= pz0
        wx_fit = wx[head_mask] if int(np.count_nonzero(head_mask)) >= 32 else wx
        wy_fit = wy[head_mask] if int(np.count_nonzero(head_mask)) >= 32 else wy

    px0, px1 = (float(v) for v in np.percentile(wx_fit, [1.5, 98.5]))
    py0, py1 = (float(v) for v in np.percentile(wy_fit, [1.5, 98.5]))

    # Recuo anatômico da tábua externa/couro cabeludo para o contorno cortical interno
    frac_inset = 0.045 if used_skull else 0.04
    inset_x = min(6.5, (px1 - px0) * frac_inset)
    inset_y = min(6.5, (py1 - py0) * frac_inset)
    px0, px1 = px0 + inset_x, px1 - inset_x
    py0, py1 = py0 + inset_y, py1 - inset_y

    if (px1 - px0) < 40.0 or (py1 - py0) < 40.0 or (pz1 - pz0) < 30.0:
        return (bx0, bx1, by0, by1, bz0, bz1)
    return (px0, px1, py0, py1, pz0, pz1)


def _rotulo_hemisferio(mni_x: float, bilateral: bool) -> str:
    if not bilateral or abs(mni_x) < 2.5:
        return "Linha Média"
    return "Hemisfério Direito" if mni_x > 0.0 else "Hemisfério Esquerdo"


class AtlasEngine:
    """Motor sob demanda de consulta neuroanatômica e registro MNI152 -> paciente."""

    def __init__(self) -> None:
        self._masks: Optional[Dict[str, np.ndarray]] = None
        self._registration: AtlasRegistration = AtlasRegistration(patient_bounds_ras=MNI_BRAIN_BOUNDS_RAS)
        self._anatomical_reg: Optional[Any] = None
        self._manual_offsets_ras: Tuple[float, float, float] = (0.0, 0.0, 0.0)

    def _garantir_mascaras(self) -> Dict[str, np.ndarray]:
        if self._masks is None:
            self._masks = carregar_mascaras_mni152()
        return self._masks

    @property
    def registration(self) -> AtlasRegistration:
        return self._registration

    @property
    def anatomical_registration(self) -> Optional[Any]:
        return self._anatomical_reg

    @property
    def manual_offsets_ras(self) -> Tuple[float, float, float]:
        return self._manual_offsets_ras

    def definir_registro_anatomico(self, reg_result: Optional[Any]) -> None:
        """Anexa ou limpa o resultado de registro anatômico SimpleITK (`CompositeTransform`)."""
        self._anatomical_reg = reg_result

    def obter_mascara_camada(self, layer_id: str) -> np.ndarray:
        masks = self._garantir_mascaras()
        return masks.get(layer_id, masks[LAYER_NEURO_PENFIELD])

    def obter_mascara_e_geometria_overlay(
        self, layer_id: str, *, hemisphere_filter: Optional[str] = None,
    ) -> Tuple[np.ndarray, Optional[Any], Tuple[float, float, float]]:
        """Devolve `(mask_uint8, patient_geometry_ou_None, (rl, ap, si))` conforme o modo ativo."""
        mni_mask = self.obter_mascara_camada(layer_id)
        if self._anatomical_reg is not None and hasattr(self._anatomical_reg, "get_or_project_mask"):
            full_proj = self._anatomical_reg.get_or_project_mask(layer_id, mni_mask)
            if hemisphere_filter in ("left", "right"):
                hemi_mask = filtrar_hemisferio_mni(mni_mask, hemisphere_filter)
                proj_hemi = self._anatomical_reg.get_or_project_mask(f"{layer_id}_hemi_{hemisphere_filter}", hemi_mask)
                return proj_hemi, self._anatomical_reg.patient_geometry, self._manual_offsets_ras
            return full_proj, self._anatomical_reg.patient_geometry, self._manual_offsets_ras
        if hemisphere_filter in ("left", "right"):
            return filtrar_hemisferio_mni(mni_mask, hemisphere_filter), None, (0.0, 0.0, 0.0)
        return mni_mask, None, (0.0, 0.0, 0.0)

    def registrar_volume(
        self,
        np_array: Optional[np.ndarray],
        volume_bounds_ras: Tuple[float, float, float, float, float, float],
        modality: str = "CT",
        *,
        origin_ras: Optional[Tuple[float, float, float]] = None,
        spacing: Optional[Tuple[float, float, float]] = None,
        direction_vtk: Optional[Sequence[float]] = None,
    ) -> AtlasRegistration:
        bounds_brain = _estimar_bounds_intracraniano(
            np_array,
            volume_bounds_ras,
            modality=modality,
            origin_ras=origin_ras,
            spacing=spacing,
            direction_vtk=direction_vtk,
        )
        self._anatomical_reg = None
        self._manual_offsets_ras = (0.0, 0.0, 0.0)
        self._registration = AtlasRegistration(patient_bounds_ras=bounds_brain)
        return self._registration

    def ajustar_offsets(
        self,
        *,
        offset_ap_mm: float,
        offset_si_mm: float,
        offset_rl_mm: float = 0.0,
    ) -> AtlasRegistration:
        self._manual_offsets_ras = (float(offset_rl_mm), float(offset_ap_mm), float(offset_si_mm))
        self._registration = self._registration.with_offsets(
            offset_ap_mm=offset_ap_mm,
            offset_si_mm=offset_si_mm,
            offset_rl_mm=offset_rl_mm,
        )
        return self._registration

    def consultar_mni(
        self,
        mni_ras: Sequence[float],
        layer_id: str = LAYER_NEURO_PENFIELD,
        *,
        world_ras_mm: Optional[Tuple[float, float, float]] = None,
    ) -> Optional[AtlasHitResult]:
        mx, my, mz = float(mni_ras[0]), float(mni_ras[1]), float(mni_ras[2])
        ox, oy, oz = MNI_ORIGIN_RAS
        sx, sy, sz = MNI_SPACING_MM
        ix = int(round((mx - ox) / sx))
        iy = int(round((my - oy) / sy))
        iz = int(round((mz - oz) / sz))
        nz, ny, nx = MNI_SHAPE_ZYX
        if not (0 <= ix < nx and 0 <= iy < ny and 0 <= iz < nz):
            return None

        mask = self.obter_mascara_camada(layer_id)
        label_id = int(mask[iz, iy, ix])
        if label_id == 0:
            return None
        info = get_structure_info(layer_id, label_id)
        if info is None:
            return None
        if world_ras_mm is not None:
            w_pos = world_ras_mm
        elif self._anatomical_reg is not None:
            rl, ap, si = self._manual_offsets_ras
            w_pos = (
                self._anatomical_reg.transform_mni_ras_to_patient_ras(
                    (mx, my, mz), offset_rl_mm=rl, offset_ap_mm=ap, offset_si_mm=si,
                )
                or self._registration.mni_to_world((mx, my, mz))
            )
        else:
            w_pos = self._registration.mni_to_world((mx, my, mz))
        return AtlasHitResult(
            structure=info,
            hemisphere=_rotulo_hemisferio(mx, info.bilateral),
            mni_mm=(round(mx, 1), round(my, 1), round(mz, 1)),
            world_ras_mm=w_pos,
        )

    def consultar_ponto_mundo(
        self,
        world_ras: Sequence[float],
        layer_id: str = LAYER_NEURO_PENFIELD,
        *,
        plane_normal: Optional[Sequence[float]] = None,
        tolerance_mm: float = 2.5,
    ) -> Optional[AtlasHitResult]:
        w_t = (float(world_ras[0]), float(world_ras[1]), float(world_ras[2]))
        reg_anat = self._anatomical_reg
        if reg_anat is not None and hasattr(reg_anat, "get_or_project_mask") and getattr(reg_anat, "patient_geometry", None) is not None:
            proj_mask = reg_anat.get_or_project_mask(layer_id, self.obter_mascara_camada(layer_id))
            orig_ras, spacing, dir_vtk = volume_geometry_para_vtk_ras(reg_anat.patient_geometry)
            label_id, matched_w = amostrar_mascara_grade_ras(
                proj_mask, w_t, origin_ras=orig_ras, spacing=spacing, direction_vtk=dir_vtk,
                manual_offsets_ras=self._manual_offsets_ras, tolerance_mm=tolerance_mm, plane_normal=plane_normal,
            )
            if label_id == 0:
                return None
            rl, ap, si = self._manual_offsets_ras
            mni_xyz = reg_anat.transform_patient_ras_to_mni_ras(matched_w, offset_rl_mm=rl, offset_ap_mm=ap, offset_si_mm=si)
        elif reg_anat is not None and hasattr(reg_anat, "transform_patient_ras_to_mni_ras"):
            rl, ap, si = self._manual_offsets_ras
            mni_raw = reg_anat.transform_patient_ras_to_mni_ras(w_t, offset_rl_mm=rl, offset_ap_mm=ap, offset_si_mm=si)
            label_id, mni_xyz = amostrar_mascara_grade_ras(
                self.obter_mascara_camada(layer_id), mni_raw, origin_ras=MNI_ORIGIN_RAS, spacing=MNI_SPACING_MM,
                tolerance_mm=tolerance_mm, plane_normal=plane_normal,
            )
            if label_id == 0:
                return None
        else:
            orig_ras, spacing = self._registration.overlay_origin_and_spacing_ras()
            label_id, matched_w = amostrar_mascara_grade_ras(
                self.obter_mascara_camada(layer_id), w_t, origin_ras=orig_ras, spacing=spacing,
                tolerance_mm=tolerance_mm, plane_normal=plane_normal,
            )
            if label_id == 0:
                return None
            mni_xyz = self._registration.world_to_mni(matched_w)

        info = get_structure_info(layer_id, label_id)
        if info is None:
            return None
        mx, my, mz = float(mni_xyz[0]), float(mni_xyz[1]), float(mni_xyz[2])
        return AtlasHitResult(
            structure=info,
            hemisphere=_rotulo_hemisferio(mx, info.bilateral),
            mni_mm=(round(mx, 1), round(my, 1), round(mz, 1)),
            world_ras_mm=w_t,
        )

    def obter_centro_mundo_estrutura(
        self,
        layer_id: str,
        label_id: int,
        hemisphere_sign: float = -1.0,
    ) -> Optional[Tuple[float, float, float]]:
        info = get_structure_info(layer_id, label_id)
        if info is None:
            return None
        cx, cy, cz = info.mni_centroid_mm
        if info.bilateral:
            cx = abs(cx) * (-1.0 if hemisphere_sign < 0 else 1.0)
        if self._anatomical_reg is not None and hasattr(self._anatomical_reg, "transform_mni_ras_to_patient_ras"):
            rl, ap, si = self._manual_offsets_ras
            pos = self._anatomical_reg.transform_mni_ras_to_patient_ras(
                (cx, cy, cz), offset_rl_mm=rl, offset_ap_mm=ap, offset_si_mm=si,
            )
            if pos is not None:
                return (float(pos[0]), float(pos[1]), float(pos[2]))
        return self._registration.mni_to_world((cx, cy, cz))
