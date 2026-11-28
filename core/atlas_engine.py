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


@dataclass(frozen=True)
class AtlasRegistration:
    """Mapeamento afim linear separável entre coordenadas RAS do paciente e espaço MNI152."""

    patient_bounds_ras: Tuple[float, float, float, float, float, float]
    mni_bounds_ras: Tuple[float, float, float, float, float, float] = MNI_BRAIN_BOUNDS_RAS
    offset_ap_mm: float = 0.0
    offset_si_mm: float = 0.0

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
        pcx, pcy, pcz = (px0 + px1) * 0.5, (py0 + py1) * 0.5 + self.offset_ap_mm, (pz0 + pz1) * 0.5 + self.offset_si_mm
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
        pcx, pcy, pcz = (px0 + px1) * 0.5, (py0 + py1) * 0.5 + self.offset_ap_mm, (pz0 + pz1) * 0.5 + self.offset_si_mm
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

    def with_offsets(self, *, offset_ap_mm: float, offset_si_mm: float) -> "AtlasRegistration":
        return AtlasRegistration(
            patient_bounds_ras=self.patient_bounds_ras,
            mni_bounds_ras=self.mni_bounds_ras,
            offset_ap_mm=float(offset_ap_mm),
            offset_si_mm=float(offset_si_mm),
        )


@dataclass(frozen=True)
class AtlasHitResult:
    structure: AtlasStructureInfo
    hemisphere: str
    mni_mm: Tuple[float, float, float]
    world_ras_mm: Tuple[float, float, float]


def _estimar_bounds_intracraniano(
    np_array: Optional[np.ndarray],
    volume_bounds_ras: Tuple[float, float, float, float, float, float],
    modality: str = "CT",
) -> Tuple[float, float, float, float, float, float]:
    """
    Estima a caixa craniana/encefálica real do paciente em coordenadas RAS (`< 15 ms`).
    Se o exame incluir pescoço (ex.: Angio-TC crânio+pescoço com `span_z > 175 mm`),
    alinha o topo ao vértex craniano (`145 mm` de altura encefálica).
    """
    bx0, bx1, by0, by1, bz0, bz1 = (float(v) for v in volume_bounds_ras)
    if np_array is None or np_array.ndim != 3 or np_array.size == 0:
        return (bx0, bx1, by0, by1, bz0, bz1)

    nz, ny, nx = np_array.shape
    sz = max(1, nz // 48)
    sy = max(1, ny // 64)
    sx = max(1, nx // 64)
    sub = np_array[::sz, ::sy, ::sx]

    mod = str(modality or "CT").strip().upper()
    if mod == "CT":
        # Tecido craniano/encefálico (evita ar < -200 e artefatos metálicos extremos)
        fg = (sub > -150) & (sub < 1800)
        # Se houver calota óssea (> 300 HU), refina o topo e largura pelo crânio real
        skull = (sub > 250) & (sub < 2200)
        mask = skull if int(np.count_nonzero(skull)) >= 64 else fg
    else:
        sub_f = sub.astype(np.float32, copy=False)
        vmax = float(np.percentile(sub_f, 99.0))
        vmin = float(np.min(sub_f))
        thresh = vmin + 0.12 * max(1e-6, vmax - vmin)
        mask = sub_f > thresh

    coords = np.argwhere(mask)
    if coords.shape[0] < 32:
        return (bx0, bx1, by0, by1, bz0, bz1)

    # Recorta outliers (mesa de TC / ruído de borda) usando percentis 2–98%
    z_lo, z_hi = np.percentile(coords[:, 0], [2.0, 98.5])
    y_lo, y_hi = np.percentile(coords[:, 1], [3.0, 97.0])
    x_lo, x_hi = np.percentile(coords[:, 2], [3.0, 97.0])

    def _map(idx_f: float, n_sub: int, lo_mm: float, hi_mm: float) -> float:
        frac = float(idx_f) / max(1.0, float(n_sub - 1))
        return lo_mm + frac * (hi_mm - lo_mm)

    px0 = _map(x_lo, sub.shape[2], bx0, bx1)
    px1 = _map(x_hi, sub.shape[2], bx0, bx1)
    py0 = _map(y_lo, sub.shape[1], by0, by1)
    py1 = _map(y_hi, sub.shape[1], by0, by1)
    pz0 = _map(z_lo, sub.shape[0], bz0, bz1)
    pz1 = _map(z_hi, sub.shape[0], bz0, bz1)

    # Se for Angio-TC crânio+pescoço (altura > 175 mm), ancora no vértex craniano (145 mm)
    if (pz1 - pz0) > 175.0:
        pz0 = pz1 - 145.0
        # Reestima X/Y apenas na fatia craniana superior para não incluir ombros
        z_cut_idx = int(max(0, min(sub.shape[0] - 1, round(((pz0 - bz0) / max(1e-3, bz1 - bz0)) * (sub.shape[0] - 1)))))
        coords_head = coords[coords[:, 0] >= z_cut_idx]
        if coords_head.shape[0] >= 32:
            y_lo, y_hi = np.percentile(coords_head[:, 1], [3.0, 97.0])
            x_lo, x_hi = np.percentile(coords_head[:, 2], [3.0, 97.0])
            px0 = _map(x_lo, sub.shape[2], bx0, bx1)
            px1 = _map(x_hi, sub.shape[2], bx0, bx1)
            py0 = _map(y_lo, sub.shape[1], by0, by1)
            py1 = _map(y_hi, sub.shape[1], by0, by1)

    # Margem interna sutil (~5%) quando usando calota óssea para encaixar o parênquima
    if mod == "CT":
        dx, dy, dz = (px1 - px0) * 0.05, (py1 - py0) * 0.05, (pz1 - pz0) * 0.04
        px0, px1 = px0 + dx, px1 - dx
        py0, py1 = py0 + dy, py1 - dy
        pz1 = pz1 - dz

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

    def _garantir_mascaras(self) -> Dict[str, np.ndarray]:
        if self._masks is None:
            self._masks = carregar_mascaras_mni152()
        return self._masks

    @property
    def registration(self) -> AtlasRegistration:
        return self._registration

    def obter_mascara_camada(self, layer_id: str) -> np.ndarray:
        masks = self._garantir_mascaras()
        return masks.get(layer_id, masks[LAYER_NEURO_PENFIELD])

    def registrar_volume(
        self,
        np_array: Optional[np.ndarray],
        volume_bounds_ras: Tuple[float, float, float, float, float, float],
        modality: str = "CT",
    ) -> AtlasRegistration:
        bounds_brain = _estimar_bounds_intracraniano(np_array, volume_bounds_ras, modality=modality)
        self._registration = AtlasRegistration(patient_bounds_ras=bounds_brain)
        return self._registration

    def ajustar_offsets(self, *, offset_ap_mm: float, offset_si_mm: float) -> AtlasRegistration:
        self._registration = self._registration.with_offsets(offset_ap_mm=offset_ap_mm, offset_si_mm=offset_si_mm)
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
        w_pos = world_ras_mm if world_ras_mm is not None else self._registration.mni_to_world((mx, my, mz))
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
    ) -> Optional[AtlasHitResult]:
        w_t = (float(world_ras[0]), float(world_ras[1]), float(world_ras[2]))
        mni_xyz = self._registration.world_to_mni(w_t)
        return self.consultar_mni(mni_xyz, layer_id=layer_id, world_ras_mm=w_t)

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
        return self._registration.mni_to_world((cx, cy, cz))
