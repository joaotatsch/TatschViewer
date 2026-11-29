# -*- coding: utf-8 -*-
"""
Processamento visual 2D do overlay do Atlas (`core/atlas_visual.py`):
- Modo `Preenchido` vs `Contorno` (apenas bordas finas e nítidas sobre o parênquima).
- Modo `Isolar selecionada` (oculta todas as demais regiões mantendo a selecionada).
- Destaque visual diferenciado para regiões marcadas como acometidas no ASPECTS.
- Suavização visual 2D leve por fatia (`< 2 ms` em MNI152) preservando intacta a máscara
  `uint8` original de IDs para *picking* exato.
"""
from __future__ import annotations

from typing import FrozenSet, Iterable, Optional, Tuple

import numpy as np

from core.atlas_catalog import DISPLAY_MODE_CONTOUR, DISPLAY_MODE_FILLED, color_lut_for_layer

MNI_MIDLINE_IX: int = 45


def filtrar_hemisferio_mni(mask_uint8: np.ndarray, hemisphere: Optional[str]) -> np.ndarray:
    """Retorna cópia da máscara MNI152 filtrada para um hemisfério sem alterar o array original."""
    if hemisphere not in ("left", "right"):
        return mask_uint8
    out = np.array(mask_uint8, dtype=np.uint8, copy=True)
    if hemisphere == "left":
        out[:, :, MNI_MIDLINE_IX:] = 0
    else:
        out[:, :, : MNI_MIDLINE_IX + 1] = 0
    return out


def construir_tabela_rgba(
    layer_id: str,
    opacity: float,
    *,
    selected_label: Optional[int] = None,
    isolate_selected: bool = False,
    display_mode: str = DISPLAY_MODE_FILLED,
    highlighted_labels: Iterable[int] = (),
) -> np.ndarray:
    """Constrói LUT RGBA `(256, 4)` `uint8` para renderização em modo Preenchido ou Contorno."""
    cores = color_lut_for_layer(layer_id)
    lut = np.zeros((256, 4), dtype=np.uint8)
    op = max(0.0, min(0.90, float(opacity)))
    hl_set: FrozenSet[int] = frozenset(int(x) for x in highlighted_labels)
    is_contour = display_mode == DISPLAY_MODE_CONTOUR

    for idx, rgb in cores.items():
        if isolate_selected and selected_label is not None and idx != selected_label:
            continue

        r, g, b = int(rgb[0]), int(rgb[1]), int(rgb[2])
        is_hl = idx in hl_set
        is_sel = selected_label is not None and idx == selected_label

        if is_contour:
            if op <= 0.0:
                alpha_f = 0.0
            elif is_sel or is_hl:
                alpha_f = 0.98
            elif selected_label is None:
                alpha_f = min(0.95, max(0.72, op * 1.65))
            else:
                alpha_f = min(0.65, max(0.32, op * 0.85))
            if is_hl:
                r, g, b = 255, 68, 96
        else:
            if is_hl:
                r, g, b = 239, 68, 68
                alpha_f = min(0.94, max(0.72, op + 0.34)) if op > 0.0 else 0.0
            elif selected_label is None:
                alpha_f = op
            elif is_sel:
                alpha_f = min(0.92, max(0.58, op + 0.32)) if op > 0.0 else 0.0
            else:
                alpha_f = op * 0.35

        lut[idx] = (r, g, b, int(round(alpha_f * 255.0)))
    return lut


def _extrair_contorno_2d(sub: np.ndarray, hl_set: FrozenSet[int]) -> np.ndarray:
    """Extrai bordas 4-conectadas 2D mantendo o interior oco (`0`) para preservar o parênquima."""
    edge = np.zeros_like(sub, dtype=bool)
    if sub.shape[0] > 1:
        edge[:-1, :] |= (sub[:-1, :] != sub[1:, :]) & (sub[:-1, :] > 0)
        edge[1:, :] |= (sub[1:, :] != sub[:-1, :]) & (sub[1:, :] > 0)
    if sub.shape[1] > 1:
        edge[:, :-1] |= (sub[:, :-1] != sub[:, 1:]) & (sub[:, :-1] > 0)
        edge[:, 1:] |= (sub[:, 1:] != sub[:, :-1]) & (sub[:, 1:] > 0)

    if hl_set and sub.shape[0] > 2 and sub.shape[1] > 2:
        # Realça levemente a borda das regiões marcadas como acometidas no ASPECTS
        hl_mask = np.isin(sub, tuple(hl_set))
        if np.any(hl_mask):
            hl_edge = edge & hl_mask
            dil = hl_edge.copy()
            dil[:-1, :] |= hl_edge[1:, :]
            dil[1:, :] |= hl_edge[:-1, :]
            dil[:, :-1] |= hl_edge[:, 1:]
            dil[:, 1:] |= hl_edge[:, :-1]
            edge |= dil & hl_mask

    return np.where(edge, sub, 0)


def _suavizar_alfa_e_borda(rgba: np.ndarray) -> None:
    """Aplica suavização binomial 3×3 no canal alfa e propaga RGB na franja sem halo escuro."""
    if rgba.shape[0] < 3 or rgba.shape[1] < 3:
        return
    a = rgba[:, :, 3].astype(np.uint16)
    ah = a.copy()
    ah[:, 1:-1] = (a[:, :-2] + (a[:, 1:-1] << 1) + a[:, 2:] + 2) >> 2
    a_s = ah.copy()
    a_s[1:-1, :] = (ah[:-2, :] + (ah[1:-1, :] << 1) + ah[2:, :] + 2) >> 2

    fringe = (a == 0) & (a_s > 0)
    if np.any(fringe):
        for dy, dx in ((-1, 0), (1, 0), (0, -1), (0, 1)):
            sr = slice(max(0, dy), rgba.shape[0] + min(0, dy))
            sc = slice(max(0, dx), rgba.shape[1] + min(0, dx))
            dr = slice(max(0, -dy), rgba.shape[0] + min(0, -dy))
            dc = slice(max(0, -dx), rgba.shape[1] + min(0, -dx))
            fill = fringe[dr, dc] & (a[sr, sc] > 0)
            if np.any(fill):
                rgba[dr, dc, :3][fill] = rgba[sr, sc, :3][fill]
                fringe[dr, dc] &= ~fill

    rgba[:, :, 3] = np.clip(a_s, 0, 255).astype(np.uint8)


def renderizar_fatia_overlay_rgba(
    mask_2d: np.ndarray,
    lut_rgba: np.ndarray,
    *,
    display_mode: str = DISPLAY_MODE_FILLED,
    smooth: bool = True,
    highlighted_labels: Iterable[int] = (),
) -> np.ndarray:
    """
    Converte uma fatia 2D `uint8` em imagem RGBA `uint8` com contorno opcional e
    suavização leve de bordas (`< 2 ms` em fatias MNI152) sem alterar `mask_2d`.
    """
    h, w = int(mask_2d.shape[0]), int(mask_2d.shape[1])
    out = np.zeros((h, w, 4), dtype=np.uint8)
    nz_y = np.flatnonzero(mask_2d.any(axis=1))
    if nz_y.size == 0:
        return out
    nz_x = np.flatnonzero(mask_2d.any(axis=0))

    r0 = max(0, int(nz_y[0]) - 2)
    r1 = min(h, int(nz_y[-1]) + 3)
    c0 = max(0, int(nz_x[0]) - 2)
    c1 = min(w, int(nz_x[-1]) + 3)
    sub = mask_2d[r0:r1, c0:c1]

    hl_set: FrozenSet[int] = frozenset(int(x) for x in highlighted_labels)
    if display_mode == DISPLAY_MODE_CONTOUR:
        vis_ids = _extrair_contorno_2d(sub, hl_set)
        rgba = lut_rgba[vis_ids]
    else:
        rgba = lut_rgba[sub]

    if smooth:
        _suavizar_alfa_e_borda(rgba)

    out[r0:r1, c0:c1] = rgba
    return out


def construir_volume_overlay_rgba(
    mask_3d: np.ndarray,
    lut_rgba: np.ndarray,
    *,
    display_mode: str = DISPLAY_MODE_FILLED,
    smooth: bool = True,
    highlighted_labels: Iterable[int] = (),
    max_xy: int = 160,
) -> Tuple[np.ndarray, Tuple[int, int, int]]:
    """
    Gera volume RGBA `(Z, Y', X', 4)` para exibição suave 2D no VTK sem alterar a máscara
    `uint8` original de picking. Reamostra X/Y por stride inteiro quando `> max_xy`.
    """
    nz, ny, nx = int(mask_3d.shape[0]), int(mask_3d.shape[1]), int(mask_3d.shape[2])
    sy = max(1, ny // max(16, int(max_xy)))
    sx = max(1, nx // max(16, int(max_xy)))
    sub_vol = mask_3d[:, ::sy, ::sx] if (sy > 1 or sx > 1) else mask_3d
    snz, sny, snx = int(sub_vol.shape[0]), int(sub_vol.shape[1]), int(sub_vol.shape[2])
    rgba_vol = np.zeros((snz, sny, snx, 4), dtype=np.uint8)
    hl_tuple = tuple(int(x) for x in highlighted_labels)

    active_z = np.flatnonzero(sub_vol.any(axis=(1, 2)))
    for iz in active_z:
        rgba_vol[int(iz)] = renderizar_fatia_overlay_rgba(
            sub_vol[int(iz)],
            lut_rgba,
            display_mode=display_mode,
            smooth=smooth,
            highlighted_labels=hl_tuple,
        )
    return rgba_vol, (1, sy, sx)
