# -*- coding: utf-8 -*-
"""
Presets clínicos de Transfer Functions 3D (Atlas Anatômico CT, DSA, Angio-TC,
Angio-RM TOF e RM Anatômico calibrados por percentis reais do volume, e WW/WL dinâmico)
aplicados in-place sem realocar objetos VTK durante arrastes interativos.
"""
from __future__ import annotations

from typing import Any, Optional, Tuple

import numpy as np

from processamento_imagem.windowing_mr import extrair_voxels_foreground_mr


def aplicar_tf_anatomico(opacity_tf: Any, color_tf: Any, volume_property: Any) -> None:
    """Aplica o preset visual 'Atlas Anatômico' (CT) in-place."""
    opacity_tf.RemoveAllPoints()
    for x, op in (
        (-1000, 0.000),
        (-200, 0.000),
        (-50, 0.000),
        (20, 0.015),
        (60, 0.060),
        (140, 0.380),
        (220, 0.680),
        (400, 0.850),
        (1000, 0.980),
        (3071, 1.000),
    ):
        opacity_tf.AddPoint(x, op)

    color_tf.RemoveAllPoints()
    for x, r, g, b in (
        (-1000, 0.00, 0.00, 0.00),
        (-50, 0.00, 0.00, 0.00),
        (20, 0.55, 0.25, 0.15),
        (60, 0.90, 0.68, 0.55),
        (140, 0.95, 0.28, 0.10),
        (220, 0.92, 0.08, 0.08),
        (400, 0.88, 0.84, 0.72),
        (1000, 0.97, 0.97, 0.93),
        (3071, 1.00, 1.00, 1.00),
    ):
        color_tf.AddRGBPoint(x, r, g, b)

    volume_property.SetScalarOpacity(opacity_tf)
    volume_property.SetColor(color_tf)
    volume_property.ShadeOn()
    volume_property.SetAmbient(0.15)
    volume_property.SetDiffuse(0.9)
    volume_property.SetSpecular(0.5)
    volume_property.SetSpecularPower(60.0)
    opacity_tf.Modified()
    color_tf.Modified()
    volume_property.Modified()


def aplicar_tf_dsa(opacity_tf: Any, color_tf: Any, volume_property: Any) -> None:
    """Aplica o preset vascular DSA (subtração óssea CT) in-place."""
    opacity_tf.RemoveAllPoints()
    for x, op in ((-1000, 0.0), (80, 0.0), (150, 0.5), (200, 1.0)):
        opacity_tf.AddPoint(x, op)

    color_tf.RemoveAllPoints()
    for x, r, g, b in (
        (-1000, 0.0, 0.0, 0.0),
        (79, 0.0, 0.0, 0.0),
        (80, 0.35, 0.02, 0.05),
        (150, 0.85, 0.05, 0.05),
        (250, 0.95, 0.45, 0.15),
        (300, 1.00, 0.95, 0.95),
    ):
        color_tf.AddRGBPoint(x, r, g, b)

    volume_property.SetScalarOpacity(opacity_tf)
    volume_property.SetColor(color_tf)
    volume_property.ShadeOn()
    volume_property.SetAmbient(0.20)
    volume_property.SetDiffuse(0.85)
    volume_property.SetSpecular(0.6)
    volume_property.SetSpecularPower(50.0)
    opacity_tf.Modified()
    color_tf.Modified()
    volume_property.Modified()


def aplicar_tf_angio(opacity_tf: Any, color_tf: Any, volume_property: Any) -> None:
    """Aplica o preset Angio-TC in-place."""
    opacity_tf.RemoveAllPoints()
    for x, op in ((-1024, 0.0), (120, 0.0), (150, 0.2), (200, 0.8), (400, 1.0)):
        opacity_tf.AddPoint(x, op)

    color_tf.RemoveAllPoints()
    for x, r, g, b in ((120, 0.5, 0.0, 0.0), (200, 1.0, 0.3, 0.0), (400, 1.0, 0.9, 0.5)):
        color_tf.AddRGBPoint(x, r, g, b)

    volume_property.SetScalarOpacity(opacity_tf)
    volume_property.SetColor(color_tf)
    volume_property.ShadeOn()
    volume_property.SetAmbient(0.20)
    volume_property.SetDiffuse(0.85)
    volume_property.SetSpecular(0.6)
    volume_property.SetSpecularPower(50.0)
    opacity_tf.Modified()
    color_tf.Modified()
    volume_property.Modified()


def aplicar_tf_mr_tof(
    opacity_tf: Any,
    color_tf: Any,
    volume_property: Any,
    volume_ou_array: Any,
) -> Optional[Tuple[float, float]]:
    """
    Calibra Transfer Functions 3D para Angio-RM TOF utilizando percentis reais do volume
    (`p85`–`p99.8` do foreground) em vez de limiares fixos de HU de TC.
    Retorna `(p85, p998)` para telemetria/testes ou `None` se o volume estiver vazio.
    """
    fg = extrair_voxels_foreground_mr(volume_ou_array, seq_type="TOF")
    if fg.size < 8:
        return None

    v_min = float(np.min(fg))
    p85, p92, p97, p998 = (float(v) for v in np.percentile(fg, [85.0, 92.0, 97.0, 99.8]))
    if p998 <= p85:
        p998 = max(p85 + 1e-4, float(np.max(fg)))
        p92 = p85 + 0.35 * (p998 - p85)
        p97 = p85 + 0.70 * (p998 - p85)

    p_zero = min(0.0, v_min)
    opacity_tf.RemoveAllPoints()
    for x, op in (
        (p_zero, 0.00),
        (p85, 0.00),
        (p92, 0.15),
        (p97, 0.65),
        (p998, 0.98),
    ):
        opacity_tf.AddPoint(x, op)

    color_tf.RemoveAllPoints()
    for x, r, g, b in (
        (p_zero, 0.00, 0.00, 0.00),
        (p85, 0.45, 0.05, 0.05),
        (p92, 0.90, 0.18, 0.08),
        (p97, 1.00, 0.55, 0.18),
        (p998, 1.00, 0.95, 0.80),
    ):
        color_tf.AddRGBPoint(x, r, g, b)

    volume_property.SetScalarOpacity(opacity_tf)
    volume_property.SetColor(color_tf)
    volume_property.ShadeOn()
    volume_property.SetAmbient(0.22)
    volume_property.SetDiffuse(0.85)
    volume_property.SetSpecular(0.55)
    volume_property.SetSpecularPower(50.0)
    opacity_tf.Modified()
    color_tf.Modified()
    volume_property.Modified()
    return p85, p998


def aplicar_tf_mr_anatomico(
    opacity_tf: Any,
    color_tf: Any,
    volume_property: Any,
    volume_ou_array: Any,
    seq_type: str = "GENERIC",
) -> Optional[Tuple[float, float]]:
    """Calibra Transfer Functions 3D de RM com percentis reais do foreground (sem HU fixo)."""
    if str(seq_type or "").strip().upper() == "TOF":
        return aplicar_tf_mr_tof(opacity_tf, color_tf, volume_property, volume_ou_array)

    fg = extrair_voxels_foreground_mr(volume_ou_array, seq_type=seq_type)
    if fg.size < 8:
        return None

    v_min = float(np.min(fg))
    p15, p45, p80, p96, p995 = (float(v) for v in np.percentile(fg, [15.0, 45.0, 80.0, 96.0, 99.5]))
    if p995 <= p15:
        p995 = max(p15 + 1e-4, float(np.max(fg)))

    p_zero = min(0.0, v_min)
    opacity_tf.RemoveAllPoints()
    for x, op in ((p_zero, 0.00), (p15, 0.00), (p45, 0.06), (p80, 0.28), (p96, 0.55), (p995, 0.72)):
        opacity_tf.AddPoint(x, op)

    color_tf.RemoveAllPoints()
    for x, r, g, b in (
        (p_zero, 0.00, 0.00, 0.00),
        (p15, 0.15, 0.14, 0.13),
        (p45, 0.52, 0.48, 0.44),
        (p80, 0.84, 0.80, 0.74),
        (p995, 1.00, 0.98, 0.95),
    ):
        color_tf.AddRGBPoint(x, r, g, b)

    volume_property.SetScalarOpacity(opacity_tf)
    volume_property.SetColor(color_tf)
    volume_property.ShadeOn()
    volume_property.SetAmbient(0.20)
    volume_property.SetDiffuse(0.85)
    volume_property.SetSpecular(0.35)
    volume_property.SetSpecularPower(40.0)
    opacity_tf.Modified()
    color_tf.Modified()
    volume_property.Modified()
    return p15, p995


def aplicar_tf_ww_wl(
    opacity_tf: Any,
    color_tf: Any,
    volume_property: Any,
    ww: float,
    wl: float,
    is_mr: bool = False,
) -> None:
    """Muta in-place opacidade e cor para uma janela (WW, WL) arbitrária em CT ou MR."""
    ww_safe = max(1e-6, float(ww))
    min_val = float(wl) - ww_safe / 2.0
    max_val = float(wl) + ww_safe / 2.0

    opacity_tf.RemoveAllPoints()
    color_tf.RemoveAllPoints()

    if is_mr:
        low = min_val + 0.12 * ww_safe
        mid = min_val + 0.45 * ww_safe
        high = min_val + 0.85 * ww_safe

        for x, op in ((min_val, 0.00), (low, 0.00), (mid, 0.08), (high, 0.35), (max_val, 0.58)):
            opacity_tf.AddPoint(x, op)
        for x, v in ((min_val, 0.00), (low, 0.05), (mid, 0.50), (high, 0.85), (max_val, 1.00)):
            color_tf.AddRGBPoint(x, v, v, v)
    else:
        for x, op in (
            (min_val - 100, 0.00),
            (min_val, 0.00),
            (min_val + 0.2 * ww_safe, 0.15),
            (min_val + 0.5 * ww_safe, 0.50),
            (max_val, 0.85),
        ):
            opacity_tf.AddPoint(x, op)
        for x, r, g, b in (
            (min_val - 100, 0.0, 0.0, 0.0),
            (min_val, 0.45, 0.25, 0.25),
            (min_val + 0.2 * ww_safe, 0.85, 0.65, 0.55),
            (min_val + 0.5 * ww_safe, 0.95, 0.90, 0.80),
            (max_val, 1.0, 1.0, 1.0),
        ):
            color_tf.AddRGBPoint(x, r, g, b)

    opacity_tf.Modified()
    color_tf.Modified()
    volume_property.Modified()
