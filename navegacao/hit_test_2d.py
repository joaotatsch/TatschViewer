# -*- coding: utf-8 -*-
"""
Hit-test analítico 2D em coordenadas de tela (CPU puro, zero OpenGL picking).

Substitui `vtkPropPicker().PickProp()` e `vtkCellPicker().Pick()` no hover contínuo,
eliminando dezenas de render passes offscreen por segundo em GPUs integradas.
"""
from __future__ import annotations

import math
from typing import Any, Callable, Iterable, Optional, Sequence, Tuple


def point_to_segment_distance_sq(
    px: float,
    py: float,
    x1: float,
    y1: float,
    x2: float,
    y2: float,
) -> float:
    """Retorna o quadrado da distância euclidiana de `(px, py)` ao segmento `(x1, y1)-(x2, y2)`."""
    vx = x2 - x1
    vy = y2 - y1
    wx = px - x1
    wy = py - y1
    seg_len_sq = vx * vx + vy * vy
    if seg_len_sq <= 1e-12:
        return wx * wx + wy * wy
    t = max(0.0, min(1.0, (wx * vx + wy * vy) / seg_len_sq))
    proj_x = x1 + t * vx
    proj_y = y1 + t * vy
    dx = px - proj_x
    dy = py - proj_y
    return dx * dx + dy * dy


def world_to_display_xy(renderer: Any, world_pt: Sequence[float]) -> Optional[Tuple[float, float]]:
    """Projeta um ponto 3D do mundo para coordenadas de display VTK `(x_px, y_px)` em CPU."""
    if renderer is None:
        return None
    try:
        renderer.SetWorldPoint(float(world_pt[0]), float(world_pt[1]), float(world_pt[2]), 1.0)
        renderer.WorldToDisplay()
        disp = renderer.GetDisplayPoint()
        return (float(disp[0]), float(disp[1]))
    except Exception:
        return None


def display_to_plane_world(
    renderer: Any,
    x_vtk: float,
    y_vtk: float,
    plane_origin: Sequence[float],
    plane_normal: Sequence[float],
) -> Optional[Tuple[float, float, float]]:
    """
    Calcula analiticamente a interseção do raio do cursor `(x_vtk, y_vtk)` com o plano
    da fatia atual em projeção paralela (custo ~microssegundos em CPU, zero OpenGL pick).
    """
    if renderer is None:
        return None
    try:
        cam = renderer.GetActiveCamera()
        if cam is None:
            return None
        renderer.SetDisplayPoint(float(x_vtk), float(y_vtk), 0.0)
        renderer.DisplayToWorld()
        wp0 = renderer.GetWorldPoint()
        w0 = float(wp0[3]) if len(wp0) >= 4 and abs(float(wp0[3])) > 1e-12 else 1.0
        p0x, p0y, p0z = float(wp0[0]) / w0, float(wp0[1]) / w0, float(wp0[2]) / w0

        renderer.SetDisplayPoint(float(x_vtk), float(y_vtk), 1.0)
        renderer.DisplayToWorld()
        wp1 = renderer.GetWorldPoint()
        w1 = float(wp1[3]) if len(wp1) >= 4 and abs(float(wp1[3])) > 1e-12 else 1.0
        p1x, p1y, p1z = float(wp1[0]) / w1, float(wp1[1]) / w1, float(wp1[2]) / w1

        dx, dy, dz = p1x - p0x, p1y - p0y, p1z - p0z
        if (dx * dx + dy * dy + dz * dz) < 1e-18:
            dx, dy, dz = cam.GetDirectionOfProjection()
        nx, ny, nz = float(plane_normal[0]), float(plane_normal[1]), float(plane_normal[2])
        denom = dx * nx + dy * ny + dz * nz
        if abs(denom) < 1e-9:
            return (p0x, p0y, p0z)

        ox, oy, oz = float(plane_origin[0]), float(plane_origin[1]), float(plane_origin[2])
        t = ((ox - p0x) * nx + (oy - p0y) * ny + (oz - p0z) * nz) / denom
        return (p0x + t * dx, p0y + t * dy, p0z + t * dz)
    except Exception:
        return None


def hit_test_medidas_2d(
    cursor_xy: Tuple[float, float],
    medidas: Iterable[Any],
    view_name: str,
    world_to_display_fn: Callable[[Sequence[float]], Optional[Tuple[float, float]]],
    tol_px: float = 9.0,
) -> Optional[Any]:
    """
    Detecta se o cursor em coordenadas de display VTK `(x, y)` está sobre alguma medição
    visível (`MedidaRegua` ou `MedidaElipse`) da visão especificada, sem chamar OpenGL.
    """
    px, py = float(cursor_xy[0]), float(cursor_xy[1])
    tol_sq = float(tol_px) * float(tol_px)

    for med in medidas:
        if getattr(med, "view_name", None) != view_name:
            continue
        actor = getattr(med, "actor", None)
        if actor is not None and not actor.GetVisibility():
            continue

        src = getattr(med, "source", None)
        if src is None:
            continue

        # Caso 1: MedidaRegua (vtkLineSource -> Point1 / Point2)
        if hasattr(src, "GetPoint1") and hasattr(src, "GetPoint2"):
            d1 = world_to_display_fn(src.GetPoint1())
            d2 = world_to_display_fn(src.GetPoint2())
            if d1 is not None and d2 is not None:
                if point_to_segment_distance_sq(px, py, d1[0], d1[1], d2[0], d2[1]) <= tol_sq:
                    return med

        # Caso 2: MedidaElipse (vtkRegularPolygonSource -> Center / Radius)
        elif hasattr(src, "GetCenter") and hasattr(src, "GetRadius"):
            center_w = src.GetCenter()
            radius_mm = float(src.GetRadius())
            dc = world_to_display_fn(center_w)
            if dc is None:
                continue
            # Projeta um ponto na borda usando o vetor u do plano (ou +X)
            if hasattr(med, "_base_ortonormal"):
                u_vec, _v_vec = med._base_ortonormal()
                edge_w = (
                    float(center_w[0]) + radius_mm * float(u_vec[0]),
                    float(center_w[1]) + radius_mm * float(u_vec[1]),
                    float(center_w[2]) + radius_mm * float(u_vec[2]),
                )
            else:
                edge_w = (float(center_w[0]) + radius_mm, float(center_w[1]), float(center_w[2]))
            de = world_to_display_fn(edge_w)
            if de is None:
                continue
            r_px = math.hypot(de[0] - dc[0], de[1] - dc[1])
            dist_px = math.hypot(px - dc[0], py - dc[1])
            if abs(dist_px - r_px) <= tol_px or dist_px <= tol_px:
                return med

    return None
