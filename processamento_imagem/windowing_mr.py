# -*- coding: utf-8 -*-
"""
Cálculo estatístico de auto-janelamento (WW/WL) para volumes de Ressonância Magnética (MR).
"""
from __future__ import annotations

from typing import Any, Optional, Tuple

import numpy as np


def calcular_auto_window_mr(
    np_array: Any,
    percentil_superior: float = 99.9,
) -> Optional[Tuple[float, float]]:
    """
    Estima `(window_width, window_level)` a partir do mínimo e do percentil superior
    de um volume NumPy MR. Retorna `None` se o volume for vazio ou constante.
    """
    if np_array is None or getattr(np_array, "size", 0) == 0:
        return None
    min_val = float(np.min(np_array))
    p_hi = float(np.percentile(np_array, percentil_superior))
    if p_hi <= min_val:
        return None
    ww = p_hi - min_val
    wl = min_val + (ww / 2.0)
    return ww, wl
