# -*- coding: utf-8 -*-
"""
Consultas geométricas exatas e fallback no plano da fatia para picking do Atlas (`core/atlas_picking.py`).

Garante paridade visual 1:1 com o overlay VTK:
- Converte coordenadas físicas RAS (`mm`) para índices `(iz, iy, ix)` usando exatamente a
  mesma origem, espaçamento, matriz de direção `LPS -> RAS` e offsets manuais `RL/AP/SI`.
- Aplica fallback determinístico estritamente no plano da fatia (`<= 2.5 mm`) quando o
  voxel exato for `0` (ex.: bordas finas, sulcos ou franja do modo Contorno).
"""
from __future__ import annotations

import math
from typing import Any, List, Optional, Sequence, Tuple

import numpy as np


def volume_geometry_para_vtk_ras(
    geom: Any,
) -> Tuple[Tuple[float, float, float], Tuple[float, float, float], Tuple[float, ...]]:
    """Extrai `(origin_ras, spacing, direction_vtk_9)` idênticos ao `VolumeGeometry` no VTK."""
    ox, oy, oz = geom.origin_lps
    origin_ras = (-float(ox), -float(oy), float(oz))
    sp = geom.spacing
    spacing = (float(sp[0]), float(sp[1]), float(sp[2]))
    d_lps = geom.direction_lps
    if len(d_lps) == 9:
        dir_vtk = tuple(-float(v) if idx < 6 else float(v) for idx, v in enumerate(d_lps))
    else:
        dir_vtk = (-1.0, 0.0, 0.0, 0.0, -1.0, 0.0, 0.0, 0.0, 1.0)
    return origin_ras, spacing, dir_vtk


def base_ortonormal_plano(
    plane_normal: Optional[Sequence[float]],
) -> Tuple[Tuple[float, float, float], Tuple[float, float, float]]:
    """Constrói dois vetores ortonormais `(u, v)` contidos no plano definido por `plane_normal`."""
    if plane_normal is not None and len(plane_normal) >= 3:
        nx, ny, nz = float(plane_normal[0]), float(plane_normal[1]), float(plane_normal[2])
    else:
        nx, ny, nz = 0.0, 0.0, 1.0
    mag = math.sqrt(nx * nx + ny * ny + nz * nz)
    if mag < 1e-9:
        nx, ny, nz = 0.0, 0.0, 1.0
    else:
        nx, ny, nz = nx / mag, ny / mag, nz / mag

    ref = (0.0, 1.0, 0.0) if abs(nx) > 0.9 else (1.0, 0.0, 0.0)
    ux = ref[1] * nz - ref[2] * ny
    uy = ref[2] * nx - ref[0] * nz
    uz = ref[0] * ny - ref[1] * nx
    umag = max(1e-9, math.sqrt(ux * ux + uy * uy + uz * uz))
    u = (ux / umag, uy / umag, uz / umag)

    vx = ny * u[2] - nz * u[1]
    vy = nz * u[0] - nx * u[2]
    vz = nx * u[1] - ny * u[0]
    vmag = max(1e-9, math.sqrt(vx * vx + vy * vy + vz * vz))
    v = (vx / vmag, vy / vmag, vz / vmag)
    return u, v


def _construir_matrizes_direcao(
    direction_vtk: Optional[Sequence[float]],
) -> Tuple[Optional[Tuple[Tuple[float, float, float], ...]], Optional[Tuple[Tuple[float, float, float], ...]]]:
    if direction_vtk is None or len(direction_vtk) != 9:
        return None, None
    d_arr = np.asarray(direction_vtk, dtype=np.float64).reshape(3, 3)
    if np.allclose(d_arr, np.eye(3, dtype=np.float64), atol=1e-9):
        return None, None
    try:
        inv_arr = np.linalg.inv(d_arr)
    except np.linalg.LinAlgError:
        return None, None
    d_rows = tuple((float(d_arr[r, 0]), float(d_arr[r, 1]), float(d_arr[r, 2])) for r in range(3))
    inv_rows = tuple((float(inv_arr[r, 0]), float(inv_arr[r, 1]), float(inv_arr[r, 2])) for r in range(3))
    return d_rows, inv_rows


def amostrar_mascara_grade_ras(
    mask_zyx: np.ndarray,
    world_ras: Sequence[float],
    *,
    origin_ras: Sequence[float],
    spacing: Sequence[float],
    direction_vtk: Optional[Sequence[float]] = None,
    manual_offsets_ras: Sequence[float] = (0.0, 0.0, 0.0),
    tolerance_mm: float = 2.5,
    plane_normal: Optional[Sequence[float]] = None,
) -> Tuple[int, Tuple[float, float, float]]:
    """
    Amostra rótulo não-zero da máscara `(Z, Y, X)` na coordenada física RAS informada,
    com busca rápida no plano da fatia (`<= tolerance_mm`) se o voxel exato for zero.
    """
    if mask_zyx.ndim != 3 or mask_zyx.size == 0:
        return 0, (float(world_ras[0]), float(world_ras[1]), float(world_ras[2]))

    wx, wy, wz = float(world_ras[0]), float(world_ras[1]), float(world_ras[2])
    ox = float(origin_ras[0]) + float(manual_offsets_ras[0])
    oy = float(origin_ras[1]) + float(manual_offsets_ras[1])
    oz = float(origin_ras[2]) + float(manual_offsets_ras[2])
    sx = max(1e-6, float(spacing[0]))
    sy = max(1e-6, float(spacing[1]))
    sz = max(1e-6, float(spacing[2]))

    dir_rows, inv_rows = _construir_matrizes_direcao(direction_vtk)
    nz, ny, nx = int(mask_zyx.shape[0]), int(mask_zyx.shape[1]), int(mask_zyx.shape[2])

    def _world_to_cont_idx(px: float, py: float, pz: float) -> Tuple[float, float, float]:
        dx, dy, dz = px - ox, py - oy, pz - oz
        if inv_rows is not None:
            lx = inv_rows[0][0] * dx + inv_rows[0][1] * dy + inv_rows[0][2] * dz
            ly = inv_rows[1][0] * dx + inv_rows[1][1] * dy + inv_rows[1][2] * dz
            lz = inv_rows[2][0] * dx + inv_rows[2][1] * dy + inv_rows[2][2] * dz
        else:
            lx, ly, lz = dx, dy, dz
        return lx / sx, ly / sy, lz / sz

    def _idx_to_world(ix: int, iy: int, iz: int) -> Tuple[float, float, float]:
        lx, ly, lz = float(ix) * sx, float(iy) * sy, float(iz) * sz
        if dir_rows is not None:
            return (
                ox + dir_rows[0][0] * lx + dir_rows[0][1] * ly + dir_rows[0][2] * lz,
                oy + dir_rows[1][0] * lx + dir_rows[1][1] * ly + dir_rows[1][2] * lz,
                oz + dir_rows[2][0] * lx + dir_rows[2][1] * ly + dir_rows[2][2] * lz,
            )
        return (ox + lx, oy + ly, oz + lz)

    fx, fy, fz = _world_to_cont_idx(wx, wy, wz)
    ix0, iy0, iz0 = int(round(fx)), int(round(fy)), int(round(fz))
    if 0 <= ix0 < nx and 0 <= iy0 < ny and 0 <= iz0 < nz:
        lbl = int(mask_zyx[iz0, iy0, ix0])
        if lbl > 0:
            return lbl, (wx, wy, wz)

    tol = float(tolerance_mm)
    if tol <= 0.0:
        return 0, (wx, wy, wz)

    tol_sq = tol * tol
    best_dist_sq = tol_sq + 1e-9
    best_hit: Optional[Tuple[int, Tuple[float, float, float]]] = None

    # Pass 2: cantos da célula trilinear envolvente dentro de `tolerance_mm`
    xs_c = {math.floor(fx), math.ceil(fx)}
    ys_c = {math.floor(fy), math.ceil(fy)}
    zs_c = {math.floor(fz), math.ceil(fz)}
    for cz in zs_c:
        if not (0 <= cz < nz):
            continue
        for cy in ys_c:
            if not (0 <= cy < ny):
                continue
            for cx in xs_c:
                if not (0 <= cx < nx):
                    continue
                lbl = int(mask_zyx[cz, cy, cx])
                if lbl <= 0:
                    continue
                cw = _idx_to_world(cx, cy, cz)
                d_sq = (cw[0] - wx) ** 2 + (cw[1] - wy) ** 2 + (cw[2] - wz) ** 2
                if d_sq <= tol_sq and d_sq < best_dist_sq:
                    best_dist_sq = d_sq
                    best_hit = (lbl, cw)
    if best_hit is not None:
        return best_hit

    # Pass 3: anéis concêntricos no plano da fatia atual (`<= tolerance_mm`)
    u, v = base_ortonormal_plano(plane_normal)
    radii: List[float] = sorted({round(r, 4) for r in (0.75, 1.4, 2.0, tol) if 0.0 < r <= tol + 1e-9})
    for rad in radii:
        ring_best: Optional[Tuple[float, int, Tuple[float, float, float]]] = None
        for k in range(12):
            ang = (2.0 * math.pi * k) / 12.0
            ca, sa = math.cos(ang), math.sin(ang)
            px = wx + rad * (ca * u[0] + sa * v[0])
            py = wy + rad * (ca * u[1] + sa * v[1])
            pz = wz + rad * (ca * u[2] + sa * v[2])
            cfx, cfy, cfz = _world_to_cont_idx(px, py, pz)
            cx, cy, cz = int(round(cfx)), int(round(cfy)), int(round(cfz))
            if 0 <= cx < nx and 0 <= cy < ny and 0 <= cz < nz:
                lbl = int(mask_zyx[cz, cy, cx])
                if lbl > 0:
                    cw = _idx_to_world(cx, cy, cz)
                    d_sq = (cw[0] - wx) ** 2 + (cw[1] - wy) ** 2 + (cw[2] - wz) ** 2
                    if ring_best is None or d_sq < ring_best[0]:
                        ring_best = (d_sq, lbl, (px, py, pz))
        if ring_best is not None:
            return ring_best[1], ring_best[2]

    return 0, (wx, wy, wz)
