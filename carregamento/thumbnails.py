# -*- coding: utf-8 -*-
"""
Geração leve de thumbnails 2D em escala de cinza (bytes uint8) para o Study Browser.
Isola SimpleITK e NumPy na camada `carregamento/` fora de `ui/`.
"""
from __future__ import annotations

import logging
from typing import Any, Optional, Tuple

import numpy as np

logger = logging.getLogger(__name__)


def gerar_thumbnail_bytes_dicom(caminho_arquivo: str, size: int = 64) -> Optional[Tuple[bytes, int, int]]:
    """
    Decodifica apenas 1 fatia central (baixo custo de RAM/CPU) e devolve
    `(bytes_uint8_grayscale, largura, altura)` pronto para criar `QImage` na main thread.
    """
    try:
        import SimpleITK as sitk

        img = sitk.ReadImage(caminho_arquivo)
        arr = sitk.GetArrayFromImage(img)
        if arr.ndim == 3:
            arr = arr[arr.shape[0] // 2]
        elif arr.ndim == 4:
            arr = arr[arr.shape[0] // 2, :, :, 0]
        if arr.ndim == 3 and arr.shape[-1] in (3, 4):
            arr = 0.299 * arr[..., 0] + 0.587 * arr[..., 1] + 0.114 * arr[..., 2]
        if arr.ndim != 2 or arr.size == 0:
            return None

        arr_f = arr.astype(np.float32, copy=False)
        p_lo, p_hi = float(np.percentile(arr_f, 2.0)), float(np.percentile(arr_f, 98.0))
        if p_hi <= p_lo:
            p_hi = p_lo + 1.0
        norm = np.clip((arr_f - p_lo) / (p_hi - p_lo), 0.0, 1.0)
        u8 = (norm * 255.0).astype(np.uint8)

        h, w = u8.shape
        step_y = max(1, h // size)
        step_x = max(1, w // size)
        sub = np.ascontiguousarray(u8[::step_y, ::step_x])
        return sub.tobytes(), int(sub.shape[1]), int(sub.shape[0])
    except Exception as exc:
        logger.debug("Thumbnail ignorada para '%s': %s", caminho_arquivo, exc)
        return None


def gerar_thumbnail_bytes_sitk(sitk_image: Any, size: int = 64) -> Optional[Tuple[bytes, int, int]]:
    """Gera thumbnail da fatia central de um volume SimpleITK virtual em RAM."""
    try:
        import SimpleITK as sitk

        arr = sitk.GetArrayViewFromImage(sitk_image)
        if arr.ndim == 3:
            sl = arr[arr.shape[0] // 2]
        elif arr.ndim == 2:
            sl = arr
        else:
            return None
        if sl.size == 0:
            return None

        arr_f = sl.astype(np.float32, copy=False)
        p_lo, p_hi = float(np.percentile(arr_f, 5.0)), float(np.percentile(arr_f, 99.0))
        if p_hi <= p_lo:
            p_hi = p_lo + 1.0
        u8 = (np.clip((arr_f - p_lo) / (p_hi - p_lo), 0.0, 1.0) * 255.0).astype(np.uint8)
        h, w = u8.shape
        sub = np.ascontiguousarray(u8[:: max(1, h // size), :: max(1, w // size)])
        return sub.tobytes(), int(sub.shape[1]), int(sub.shape[0])
    except Exception:
        return None
