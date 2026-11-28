# -*- coding: utf-8 -*-
"""
Rescale DICOM (padrão, Enhanced MR `PixelValueTransformationSequence` e Philips privado
`ScaleSlope` 2005,100E), fast-path sem compressão via `np.frombuffer` sobre `PixelData`
e seleção/promoção segura de `dtype` sem truncamento para RM/CT.
"""
from __future__ import annotations

from typing import Any, Dict, Optional, Sequence, Tuple

import numpy as np
from pydicom.tag import Tag

TAG_PHILIPS_SCALE_INTERCEPT: Tuple[int, int] = (0x2005, 0x100D)
TAG_PHILIPS_SCALE_SLOPE: Tuple[int, int] = (0x2005, 0x100E)

UNCOMPRESSED_LE_TRANSFER_SYNTAXES = frozenset(
    {
        "1.2.840.10008.1.2",    # Implicit VR Little Endian
        "1.2.840.10008.1.2.1",  # Explicit VR Little Endian
    }
)

# Tags mínimas para decodificação 1-pass sem parsear cabeçalhos privados gigantes (ex.: CSA)
DECODE_SPECIFIC_TAGS: Tuple[Any, ...] = (
    Tag(0x0008, 0x0060),  # Modality
    Tag(0x0028, 0x0002),  # SamplesPerPixel
    Tag(0x0028, 0x0004),  # PhotometricInterpretation
    Tag(0x0028, 0x0006),  # PlanarConfiguration
    Tag(0x0028, 0x0008),  # NumberOfFrames
    Tag(0x0028, 0x0010),  # Rows
    Tag(0x0028, 0x0011),  # Columns
    Tag(0x0028, 0x0100),  # BitsAllocated
    Tag(0x0028, 0x0101),  # BitsStored
    Tag(0x0028, 0x0102),  # HighBit
    Tag(0x0028, 0x0103),  # PixelRepresentation
    Tag(0x0028, 0x1052),  # RescaleIntercept
    Tag(0x0028, 0x1053),  # RescaleSlope
    Tag(0x5200, 0x9229),  # SharedFunctionalGroupsSequence
    Tag(*TAG_PHILIPS_SCALE_INTERCEPT),
    Tag(*TAG_PHILIPS_SCALE_SLOPE),
    Tag(0x7FE0, 0x0010),  # PixelData
)

_UNCOMPRESSED_DTYPE_MAP: Dict[Tuple[int, int], np.dtype[Any]] = {
    (8, 0): np.dtype("<u1"),
    (8, 1): np.dtype("<i1"),
    (16, 0): np.dtype("<u2"),
    (16, 1): np.dtype("<i2"),
    (32, 0): np.dtype("<u4"),
    (32, 1): np.dtype("<i4"),
}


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


def decodificar_fatia_uncompressed_fast(
    ds: Any,
    *,
    is_mr: bool,
    out: Optional[np.ndarray] = None,
) -> Optional[np.ndarray]:
    """
    Fast-path direto via `np.frombuffer` sobre `PixelData` para Transfer Syntaxes
    Little Endian sem compressão (`ImplicitVRLittleEndian` / `ExplicitVRLittleEndian`).
    Quando `out` é fornecido com shape/dtype compatíveis, grava diretamente no buffer
    pré-alocado sem cópia intermediária. Retorna `None` para sintaxes comprimidas/RGB/BigEndian.
    """
    tsuid = getattr(getattr(ds, "file_meta", None), "TransferSyntaxUID", None)
    tsuid_str = str(tsuid or "").strip()
    if tsuid_str:
        if tsuid_str not in UNCOMPRESSED_LE_TRANSFER_SYNTAXES:
            return None
    elif not bool(getattr(ds, "is_little_endian", True)):
        return None

    spp = int(getattr(ds, "SamplesPerPixel", 1) or 1)
    if spp != 1:
        return None
    photo = str(getattr(ds, "PhotometricInterpretation", "MONOCHROME2") or "MONOCHROME2").strip().upper()
    if photo not in ("MONOCHROME1", "MONOCHROME2"):
        return None

    nf_raw = getattr(ds, "NumberOfFrames", 1)
    try:
        num_frames = int(str(nf_raw).strip()) if nf_raw not in (None, "") else 1
    except (TypeError, ValueError):
        return None
    if num_frames != 1:
        return None

    rows = int(getattr(ds, "Rows", 0) or 0)
    cols = int(getattr(ds, "Columns", 0) or 0)
    bits_alloc = int(getattr(ds, "BitsAllocated", 0) or 0)
    bits_stored = int(getattr(ds, "BitsStored", bits_alloc) or bits_alloc)
    high_bit = int(getattr(ds, "HighBit", bits_stored - 1) if getattr(ds, "HighBit", None) is not None else bits_stored - 1)
    pixel_rep = int(getattr(ds, "PixelRepresentation", 0) or 0)

    src_dtype = _UNCOMPRESSED_DTYPE_MAP.get((bits_alloc, pixel_rep))
    if src_dtype is None or rows <= 0 or cols <= 0:
        return None

    raw_bytes = getattr(ds, "PixelData", None)
    expected_bytes = rows * cols * src_dtype.itemsize
    if not isinstance(raw_bytes, (bytes, bytearray, memoryview)) or len(raw_bytes) < expected_bytes:
        return None

    raw_view = np.frombuffer(raw_bytes, dtype=src_dtype, count=rows * cols).reshape((rows, cols))
    needs_bit_mask = 0 < bits_stored < bits_alloc
    if needs_bit_mask and high_bit != bits_stored - 1:
        return None

    slope, intercept, usa_float_mr = extrair_rescale_fatores(ds, is_mr=is_mr)
    is_identity = abs(slope - 1.0) <= 1e-7 and abs(intercept) <= 1e-7 and not usa_float_mr
    can_write_out = out is not None and out.shape == (rows, cols)

    if needs_bit_mask:
        if pixel_rep == 0:
            mask = (1 << bits_stored) - 1
            if is_identity and can_write_out and out is not None and out.dtype == raw_view.dtype:
                np.bitwise_and(raw_view, mask, out=out)
                return out
            raw: np.ndarray = np.bitwise_and(raw_view, mask)
        else:
            shift = bits_alloc - bits_stored
            raw = np.right_shift(np.left_shift(raw_view, shift), shift)
    else:
        raw = raw_view

    if is_identity:
        if can_write_out and out is not None and not requer_promocao_dtype(raw, out.dtype, is_mr=is_mr):
            if raw.dtype == out.dtype:
                np.copyto(out, raw)
            else:
                out[:] = converter_fatia_para_dtype(raw, out.dtype)
            return out
        return np.array(raw, copy=True) if raw is raw_view else raw

    if not usa_float_mr and abs(slope - 1.0) <= 1e-7 and abs(intercept - round(intercept)) <= 1e-7:
        int_inc = int(round(intercept))
        if can_write_out and out is not None and out.dtype == np.int16 and not is_mr:
            tmp_i32 = raw.astype(np.int32)
            tmp_i32 += int_inc
            np.clip(tmp_i32, -32768, 32767, out=tmp_i32)
            np.copyto(out, tmp_i32, casting="unsafe")
            return out
        out_i: np.ndarray = raw.astype(np.int32) + int_inc
        return out_i

    if can_write_out and out is not None and out.dtype == np.float32:
        np.multiply(raw, np.float32(slope), out=out, casting="unsafe")
        if abs(intercept) > 1e-7:
            np.add(out, np.float32(intercept), out=out)
        return out

    out_f: np.ndarray = raw.astype(np.float32) * np.float32(slope) + np.float32(intercept)
    return out_f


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
