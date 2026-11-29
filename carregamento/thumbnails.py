# -*- coding: utf-8 -*-
"""
Geração leve de thumbnails 2D em escala de cinza (bytes uint8) para o Study Browser.
Prioriza leitura direta 1-slice via `pydicom` + `np.frombuffer` com subamostragem antes
do percentil, mantendo fallback transparente para `SimpleITK` em sintaxes comprimidas.
"""
from __future__ import annotations

import logging
from typing import Any, Optional, Tuple

import numpy as np

from carregamento.fast_dicom_io import decodificar_fatia_raw_fast
from carregamento.mr_dtype_rescale import DECODE_SPECIFIC_TAGS, decodificar_fatia_uncompressed_fast

logger = logging.getLogger(__name__)


def _normalizar_thumbnail_2d(
    arr: np.ndarray,
    size: int,
    p_low: float = 2.0,
    p_high: float = 98.0,
) -> Optional[Tuple[bytes, int, int]]:
    if arr.ndim == 3 and arr.shape[-1] in (3, 4):
        arr = 0.299 * arr[..., 0] + 0.587 * arr[..., 1] + 0.114 * arr[..., 2]
    elif arr.ndim == 3:
        arr = arr[arr.shape[0] // 2]
    elif arr.ndim == 4:
        arr = arr[arr.shape[0] // 2, :, :, 0]
    if arr.ndim != 2 or arr.size == 0:
        return None

    h, w = int(arr.shape[0]), int(arr.shape[1])
    step_y = max(1, h // max(1, size))
    step_x = max(1, w // max(1, size))
    sub = arr[::step_y, ::step_x]
    sub_f = sub.astype(np.float32, copy=False)
    p_lo, p_hi = (float(v) for v in np.percentile(sub_f, [p_low, p_high]))
    if p_hi <= p_lo:
        p_hi = p_lo + 1.0
    u8 = np.ascontiguousarray((np.clip((sub_f - p_lo) / (p_hi - p_lo), 0.0, 1.0) * 255.0).astype(np.uint8))
    return u8.tobytes(), int(u8.shape[1]), int(u8.shape[0])


def _ler_fatia_rapida_pydicom(caminho_arquivo: str) -> Optional[np.ndarray]:
    raw_fast = decodificar_fatia_raw_fast(caminho_arquivo, is_mr=False)
    if raw_fast is not None:
        return raw_fast
    try:
        import pydicom

        ds = pydicom.dcmread(caminho_arquivo, force=True, defer_size="1 KB", specific_tags=list(DECODE_SPECIFIC_TAGS))
        tsuid = getattr(getattr(ds, "file_meta", None), "TransferSyntaxUID", None)
        if not bool(getattr(tsuid, "is_compressed", False)):
            fast = decodificar_fatia_uncompressed_fast(ds, is_mr=False)
            if fast is not None:
                return fast
            return np.asarray(ds.pixel_array)
        return None
    except Exception:
        return None


def gerar_thumbnail_bytes_dicom(caminho_arquivo: str, size: int = 64) -> Optional[Tuple[bytes, int, int]]:
    """
    Decodifica apenas 1 fatia central (fast-path `pydicom` + `np.frombuffer`, fallback `SimpleITK`)
    e devolve `(bytes_uint8_grayscale, largura, altura)` pronto para criar `QImage` na main thread.
    """
    try:
        arr = _ler_fatia_rapida_pydicom(caminho_arquivo)
        if arr is not None:
            res_fast = _normalizar_thumbnail_2d(arr, size=size, p_low=2.0, p_high=98.0)
            if res_fast is not None:
                return res_fast

        import SimpleITK as sitk

        img = sitk.ReadImage(caminho_arquivo)
        arr_sitk = sitk.GetArrayFromImage(img)
        return _normalizar_thumbnail_2d(arr_sitk, size=size, p_low=2.0, p_high=98.0)
    except Exception as exc:
        logger.debug("Thumbnail ignorada para '%s': %s", caminho_arquivo, exc)
        return None


def gerar_thumbnail_bytes_sitk(sitk_image: Any, size: int = 64) -> Optional[Tuple[bytes, int, int]]:
    """Gera thumbnail da fatia central de um volume SimpleITK virtual em RAM."""
    try:
        import SimpleITK as sitk

        arr = sitk.GetArrayViewFromImage(sitk_image)
        return _normalizar_thumbnail_2d(arr, size=size, p_low=5.0, p_high=99.0)
    except Exception:
        return None
