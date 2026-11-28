# -*- coding: utf-8 -*-
"""
Rescale DICOM (padrão, Enhanced MR `PixelValueTransformationSequence` e Philips privado
`ScaleSlope` 2005,100E) e seleção/promoção segura de `dtype` sem truncamento para RM/CT.
"""
from __future__ import annotations

from typing import Any, Sequence, Tuple

import numpy as np

TAG_PHILIPS_SCALE_INTERCEPT: Tuple[int, int] = (0x2005, 0x100D)
TAG_PHILIPS_SCALE_SLOPE: Tuple[int, int] = (0x2005, 0x100E)


def extrair_rescale_fatores(ds: Any, is_mr: bool) -> Tuple[float, float, bool]:
    """
    Extrai `(slope, intercept, usa_float_mr)` de tags padrão, Enhanced MR
    (`PixelValueTransformationSequence`) ou Philips privado (`ScaleSlope` 2005,100E).
    """
    slope_raw = getattr(ds, "RescaleSlope", None)
    intercept_raw = getattr(ds, "RescaleIntercept", None)

    if slope_raw in (None, "") or intercept_raw in (None, ""):
        shared = getattr(ds, "SharedFunctionalGroupsSequence", None)
        if shared and len(shared) > 0:
            pvt = getattr(shared[0], "PixelValueTransformationSequence", None)
            if pvt and len(pvt) > 0:
                if slope_raw in (None, ""):
                    slope_raw = getattr(pvt[0], "RescaleSlope", None)
                if intercept_raw in (None, ""):
                    intercept_raw = getattr(pvt[0], "RescaleIntercept", None)

    slope = float(slope_raw) if slope_raw not in (None, "") else 1.0
    intercept = float(intercept_raw) if intercept_raw not in (None, "") else 0.0

    if is_mr and abs(slope - 1.0) <= 1e-7 and abs(intercept) <= 1e-7 and TAG_PHILIPS_SCALE_SLOPE in ds:
        try:
            ss = float(ds[TAG_PHILIPS_SCALE_SLOPE].value)
            if ss > 0.0 and abs(ss - 1.0) > 1e-7:
                si = 0.0
                if TAG_PHILIPS_SCALE_INTERCEPT in ds:
                    try:
                        si = float(ds[TAG_PHILIPS_SCALE_INTERCEPT].value)
                    except (TypeError, ValueError):
                        si = 0.0
                return (1.0 / ss), (-si / ss), True
        except (TypeError, ValueError):
            pass

    slope_nao_unitario = abs(slope - 1.0) > 1e-7
    intercept_frac = abs(intercept - round(intercept)) > 1e-7
    usa_float_mr = bool(is_mr and (slope_nao_unitario or intercept_frac))
    return slope, intercept, usa_float_mr


def aplicar_rescale_array(raw: np.ndarray, ds: Any, is_mr: bool) -> np.ndarray:
    slope, intercept, usa_float_mr = extrair_rescale_fatores(ds, is_mr=is_mr)
    if usa_float_mr or abs(slope - 1.0) > 1e-7 or abs(intercept - round(intercept)) > 1e-7:
        out_f: np.ndarray = raw.astype(np.float32) * np.float32(slope) + np.float32(intercept)
        return out_f
    if abs(intercept) > 1e-7:
        out_i: np.ndarray = raw.astype(np.int32) + int(round(intercept))
        return out_i
    return raw


def escolher_dtype_volume(
    amostras: Sequence[np.ndarray],
    is_mr: bool,
    ds_ref: Any = None,
) -> np.dtype[Any]:
    """Seleciona dtype ideal sem truncamento: `int16` para CT; `float32`/`uint16`/`int32`/`int16` para RM."""
    if not is_mr or not amostras:
        return np.dtype(np.int16)
    if any(np.issubdtype(a.dtype, np.floating) for a in amostras):
        return np.dtype(np.float32)

    vmin = min(int(np.min(a)) for a in amostras if a.size > 0)
    vmax = max(int(np.max(a)) for a in amostras if a.size > 0)
    if vmin < -32768 or vmax > 65535 or (vmin < 0 and vmax > 32767):
        return np.dtype(np.int32)
    bits_stored = int(getattr(ds_ref, "BitsStored", 0) or 0) if ds_ref is not None else 0
    if vmax > 32767 or (any(a.dtype == np.uint16 for a in amostras) and vmin >= 0 and bits_stored >= 16):
        return np.dtype(np.uint16)
    return np.dtype(np.int16)


def requer_promocao_dtype(arr: np.ndarray, target_dtype: np.dtype[Any], is_mr: bool) -> bool:
    if not is_mr or arr.size == 0 or np.issubdtype(target_dtype, np.floating):
        return False
    if np.issubdtype(arr.dtype, np.floating):
        return True
    vmin, vmax = int(np.min(arr)), int(np.max(arr))
    if target_dtype == np.int16:
        return vmin < -32768 or vmax > 32767
    if target_dtype == np.uint16:
        return vmin < 0 or vmax > 65535
    return False


def converter_fatia_para_dtype(arr: np.ndarray, target_dtype: np.dtype[Any]) -> np.ndarray:
    """Converte fatia/volume para `target_dtype` com clip seguro apenas nos limites do tipo alvo."""
    if arr.dtype == target_dtype:
        return arr
    if np.issubdtype(target_dtype, np.floating):
        return arr.astype(target_dtype, copy=False)
    info = np.iinfo(target_dtype)
    clipped: np.ndarray = np.clip(arr, info.min, info.max).astype(target_dtype, copy=False)
    return clipped


def normalizar_volume_dtype(arr: np.ndarray, is_mr: bool, ds_ref: Any = None) -> np.ndarray:
    """Preserva `float32`/`uint16`/`int32`/`int16` em RM e normaliza CT para `int16`."""
    target = escolher_dtype_volume([arr], is_mr=is_mr, ds_ref=ds_ref)
    return converter_fatia_para_dtype(arr, target)


def converter_fatia_para_int16(
    arr: np.ndarray,
    is_mr: bool,
    scale_mr_float: bool = False,
    shift_mr_u16: bool = False,
) -> np.ndarray:
    """Alias legado preservado para retrocompatibilidade; CT usa `int16` e RM usa `normalizar_volume_dtype`."""
    if is_mr and not scale_mr_float and not shift_mr_u16:
        return normalizar_volume_dtype(arr, is_mr=True)
    if not is_mr:
        return converter_fatia_para_dtype(arr, np.dtype(np.int16))
    if np.issubdtype(arr.dtype, np.floating):
        return converter_fatia_para_dtype(arr * 1000.0 if scale_mr_float else arr, np.dtype(np.int16))
    if arr.dtype == np.uint16 and shift_mr_u16:
        out_u: np.ndarray = (arr.astype(np.int32) >> 1).astype(np.int16)
        return out_u
    return converter_fatia_para_dtype(arr, np.dtype(np.int16))
