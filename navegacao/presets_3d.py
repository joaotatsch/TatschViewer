# -*- coding: utf-8 -*-
"""
Presets clínicos de Transfer Functions 3D (Atlas Anatômico, DSA, Angio e WW/WL dinâmico)
aplicados in-place sem realocar objetos VTK durante arrastes interativos.
"""
from __future__ import annotations

from typing import Any


def aplicar_tf_anatomico(opacity_tf: Any, color_tf: Any, volume_property: Any) -> None:
    """Aplica o preset visual 'Atlas Anatômico' in-place."""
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
    """Aplica o preset vascular DSA (subtração óssea) in-place."""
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


def aplicar_tf_ww_wl(
    opacity_tf: Any,
    color_tf: Any,
    volume_property: Any,
    ww: float,
    wl: float,
    is_mr: bool = False,
) -> None:
    """Muta in-place opacidade e cor para uma janela (WW, WL) arbitrária em CT ou MR."""
    min_val = wl - ww / 2.0
    max_val = wl + ww / 2.0
    if max_val <= min_val:
        max_val = min_val + 1.0

    opacity_tf.RemoveAllPoints()
    color_tf.RemoveAllPoints()

    if is_mr:
        low = min_val + 0.05 * ww
        mid = min_val + 0.40 * ww
        high = min_val + 0.85 * ww

        for x, op in ((min_val, 0.00), (low, 0.00), (mid, 0.08), (high, 0.35), (max_val, 0.55)):
            opacity_tf.AddPoint(x, op)
        for x, v in ((min_val, 0.00), (low, 0.05), (mid, 0.50), (high, 0.85), (max_val, 1.00)):
            color_tf.AddRGBPoint(x, v, v, v)
    else:
        for x, op in (
            (min_val - 100, 0.00),
            (min_val, 0.00),
            (min_val + 0.2 * ww, 0.15),
            (min_val + 0.5 * ww, 0.50),
            (max_val, 0.85),
        ):
            opacity_tf.AddPoint(x, op)
        for x, r, g, b in (
            (min_val - 100, 0.0, 0.0, 0.0),
            (min_val, 0.45, 0.25, 0.25),
            (min_val + 0.2 * ww, 0.85, 0.65, 0.55),
            (min_val + 0.5 * ww, 0.95, 0.90, 0.80),
            (max_val, 1.0, 1.0, 1.0),
        ):
            color_tf.AddRGBPoint(x, r, g, b)

    opacity_tf.Modified()
    color_tf.Modified()
    volume_property.Modified()
