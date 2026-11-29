# -*- coding: utf-8 -*-
"""
Fast-path binário DICOM PS3.5 para `header_scan` (`ler_meta_dicom_rapido`) e `pixel_decode`
(`decodificar_fatia_raw_fast`) usando `DicomFastReader` (`carregamento.dicom_stream_reader`).

Qualquer arquivo fora do caminho rápido (sem magic `DICM`, Big Endian, Deflated, sintaxe
comprimida na decodificação, Enhanced MR / Philips ScaleSlope ou charset exótico) retorna
`None` para fallback transparente via `pydicom` / `SimpleITK`.
"""
from __future__ import annotations

import math
from typing import Any, Dict, Optional, Set, Tuple

import numpy as np

from carregamento.dicom_stream_reader import UNDEF_LEN, DicomFastReader, dec_num, dec_str, dec_us_or_int
from carregamento.mr_dtype_rescale import (
    TAG_PHILIPS_SCALE_SLOPE,
    converter_fatia_para_dtype,
    requer_promocao_dtype,
)
from carregamento.mr_series_split import (
    TAG_B_VALUE_STD,
    TAG_GE_B_VALUE,
    TAG_PHILIPS_B_VALUE,
    TAG_SIEMENS_B_VALUE,
)

_CHARSET_MAP: Dict[str, str] = {
    "": "latin-1",
    "ISO_IR 6": "ascii",
    "ISO 2022 IR 6": "ascii",
    "ISO_IR 100": "latin-1",
    "ISO 2022 IR 100": "latin-1",
    "ISO_IR 101": "iso-8859-2",
    "ISO_IR 192": "utf-8",
}

_META_WANT_TAGS: Set[Tuple[int, int]] = {
    (0x0008, 0x0005), (0x0008, 0x0008), (0x0008, 0x0020), (0x0008, 0x0060),
    (0x0008, 0x1030), (0x0008, 0x103E), (0x0018, 0x0050), (0x0018, 0x0081),
    (0x0018, 0x0086), (0x0018, 0x0088), (0x0018, 0x1030), (0x0018, 0x1210), TAG_B_VALUE_STD,
    TAG_SIEMENS_B_VALUE, (0x0020, 0x000D), (0x0020, 0x000E), (0x0020, 0x0011),
    (0x0020, 0x0013), (0x0020, 0x0032), (0x0020, 0x0037), (0x0020, 0x0052),
    (0x0020, 0x0100), (0x0020, 0x0105), (0x0028, 0x0002), (0x0028, 0x0008),
    (0x0028, 0x0010), (0x0028, 0x0011), (0x0028, 0x0030), TAG_GE_B_VALUE,
    TAG_PHILIPS_B_VALUE,
}

_PIXEL_WANT_TAGS: Set[Tuple[int, int]] = {
    (0x0008, 0x0060), (0x0028, 0x0002), (0x0028, 0x0004), (0x0028, 0x0008),
    (0x0028, 0x0010), (0x0028, 0x0011), (0x0028, 0x0100), (0x0028, 0x0101),
    (0x0028, 0x0102), (0x0028, 0x0103), (0x0028, 0x1052), (0x0028, 0x1053),
}

_SRC_DTYPE_MAP: Dict[Tuple[int, int], np.dtype[Any]] = {
    (8, 0): np.dtype("<u1"), (8, 1): np.dtype("<i1"),
    (16, 0): np.dtype("<u2"), (16, 1): np.dtype("<i2"),
    (32, 0): np.dtype("<u4"), (32, 1): np.dtype("<i4"),
}


def _extrair_b_value_raw(tags: Dict[Tuple[int, int], Tuple[bytes, bytes]]) -> Optional[int]:
    for tag, p_int, p_flt, ge_mod in (
        (TAG_B_VALUE_STD, False, False, False),
        (TAG_SIEMENS_B_VALUE, True, False, False),
        (TAG_GE_B_VALUE, True, False, True),
        (TAG_PHILIPS_B_VALUE, False, True, False),
    ):
        entry = tags.get(tag)
        if entry is None:
            continue
        val = dec_num(entry[0], entry[1], prefer_int=p_int, prefer_float=p_flt)
        if val is not None and val >= 0.0:
            b = int(round(val))
            return (b % 100000) if (ge_mod and b >= 100000) else b
    return None


def _montar_meta_dict(caminho: str, tags: Dict[Tuple[int, int], Tuple[bytes, bytes]], codec: str) -> Optional[Dict[str, Any]]:
    uid = dec_str(tags.get((0x0020, 0x000E), (b"", b""))[0], "ascii")
    if not uid:
        return None
    modality = dec_str(tags.get((0x0008, 0x0060), (b"", b""))[0], "ascii").upper()
    desc = dec_str(tags.get((0x0008, 0x103E), (b"", b""))[0], codec) or "Sem Descrição"
    num = dec_str(tags.get((0x0020, 0x0011), (b"", b""))[0], "ascii") or "N/A"
    img_type_str = dec_str(tags.get((0x0008, 0x0008), (b"", b""))[0], "ascii")
    proto = dec_str(tags.get((0x0018, 0x1030), (b"", b""))[0], codec)
    kernel = dec_str(tags.get((0x0018, 0x1210), (b"", b""))[0], "ascii")
    frame_uid = dec_str(tags.get((0x0020, 0x0052), (b"", b""))[0], "ascii")
    study_uid = dec_str(tags.get((0x0020, 0x000D), (b"", b""))[0], "ascii")
    study_desc = dec_str(tags.get((0x0008, 0x1030), (b"", b""))[0], codec)
    study_date = dec_str(tags.get((0x0008, 0x0020), (b"", b""))[0], "ascii")

    st_txt = dec_str(tags.get((0x0018, 0x0050), (b"", b""))[0], "ascii")
    slice_thick = ""
    if st_txt:
        try:
            slice_thick = f"{float(st_txt.split('\\', 1)[0]):.1f}"
        except ValueError:
            slice_thick = st_txt

    iop_tuple: Tuple[float, ...] = ()
    iop_txt = dec_str(tags.get((0x0020, 0x0037), (b"", b""))[0], "ascii")
    if iop_txt:
        parts = iop_txt.split("\\")
        if len(parts) == 6:
            try:
                iop_tuple = tuple(round(float(v), 3) + 0.0 for v in parts)
            except ValueError:
                iop_tuple = ()

    ix, iy, iz = 0.0, 0.0, 0.0
    ipp_txt = dec_str(tags.get((0x0020, 0x0032), (b"", b""))[0], "ascii")
    if ipp_txt:
        parts_p = ipp_txt.split("\\")
        if len(parts_p) == 3:
            try:
                ix, iy, iz = float(parts_p[0]), float(parts_p[1]), float(parts_p[2])
            except ValueError:
                ix, iy, iz = 0.0, 0.0, 0.0
    ipp_arr = np.array([ix, iy, iz], dtype=float)

    z_pos = iz
    if len(iop_tuple) == 6:
        rx, ry, rz, cx, cy, cz = iop_tuple
        nx, ny, nz = ry * cz - rz * cy, rz * cx - rx * cz, rx * cy - ry * cx
        n_norm = math.sqrt(nx * nx + ny * ny + nz * nz)
        if n_norm > 1e-6:
            z_pos = (ix * nx + iy * ny + iz * nz) / n_norm

    is_scout = ("SCOUT" in img_type_str.upper()) or ("LOCALIZER" in img_type_str.upper())
    parts_type = [p.strip().upper() for p in img_type_str.split("\\")] if img_type_str else []
    is_mag = True
    if parts_type:
        is_mag_p = any(p in ("M", "MAGNITUDE", "ADC", "DWI") or p.startswith("M_") for p in parts_type)
        is_ph_p = any(
            p in ("R", "REAL", "P", "PHASE", "I", "IMAGINARY") or p.startswith("R_") or p.startswith("P_")
            for p in parts_type
        )
        if is_ph_p and not is_mag_p:
            is_mag = False

    b_val = _extrair_b_value_raw(tags) if modality == "MR" else None
    te_entry = tags.get((0x0018, 0x0081))
    te_num = dec_num(te_entry[0], te_entry[1]) if (modality == "MR" and te_entry is not None) else None
    echo_time = round(te_num, 2) if (te_num is not None and te_num >= 0.0) else None
    tp_entry = tags.get((0x0020, 0x0100))
    tp_num = dec_num(tp_entry[0], tp_entry[1]) if (modality == "MR" and tp_entry is not None) else None
    temporal_pos = int(round(tp_num)) if (tp_num is not None and tp_num >= 1.0) else None

    def _u(tag: Tuple[int, int], default: int) -> int:
        ent = tags.get(tag)
        return dec_us_or_int(ent[0], ent[1], default=default) if ent is not None else default

    return {
        "file": caminho, "uid": uid, "desc": desc, "num": num, "iop": iop_tuple, "ipp": ipp_arr,
        "z_pos": z_pos, "inst": _u((0x0020, 0x0013), 0), "echo": _u((0x0018, 0x0086), 1),
        "echo_time": echo_time, "b_value": b_val, "temporal_pos": temporal_pos,
        "is_mag": is_mag, "scout": is_scout, "proto": proto, "kernel": kernel, "modality": modality,
        "num_frames": max(1, _u((0x0028, 0x0008), 1)), "rows": _u((0x0028, 0x0010), 0),
        "cols": _u((0x0028, 0x0011), 0), "samples_per_pixel": max(1, _u((0x0028, 0x0002), 1)),
        "frame_uid": frame_uid, "study_uid": study_uid, "study_desc": study_desc,
        "study_date": study_date, "slice_thickness": slice_thick,
    }


def ler_meta_dicom_rapido(caminho: str) -> Optional[Dict[str, Any]]:
    """Extração binária 1-pass de cabeçalho DICOM para `header_scan` (fallback `None` -> `pydicom`)."""
    try:
        with open(caminho, "rb") as f:
            rdr = DicomFastReader(f)
            meta = rdr.parse_preamble_and_meta()
            if meta is None:
                return None
            _tsuid, is_implicit, _is_uncomp = meta
            tags: Dict[Tuple[int, int], Tuple[bytes, bytes]] = {}
            modality, codec = "", "latin-1"

            while True:
                hdr = rdr.read_element_header(is_implicit=is_implicit)
                if hdr is None:
                    break
                g, e, vr, ln = hdr
                if g == 0x7FE0 or g > 0x2001 or (g > 0x0028 and modality and modality != "MR"):
                    break
                if ln == UNDEF_LEN:
                    if not rdr.skip_undefined_sequence(is_implicit or vr == b"UN"):
                        return None
                    continue
                key = (g, e)
                if key in _META_WANT_TAGS:
                    val = rdr.read_bytes(ln)
                    if val is None:
                        return None
                    tags[key] = (val, vr)
                    if key == (0x0008, 0x0060):
                        modality = val.decode("ascii", errors="ignore").strip("\x00 ").upper()
                    elif key == (0x0008, 0x0005):
                        cs = val.decode("ascii", errors="ignore").strip("\x00 ").split("\\", 1)[0].strip()
                        mapped = _CHARSET_MAP.get(cs)
                        if mapped is None:
                            return None
                        codec = mapped
                elif not rdr.skip(ln):
                    break

            return _montar_meta_dict(caminho, tags, codec)
    except Exception:
        return None


def _as_byte_view(arr: Any) -> memoryview:
    return memoryview(arr).cast("B")


def _aplicar_mascara_inplace(arr: np.ndarray, bits_alloc: int, bits_stored: int, pixel_rep: int) -> None:
    if pixel_rep == 0:
        np.bitwise_and(arr, (1 << bits_stored) - 1, out=arr)
    else:
        shift = bits_alloc - bits_stored
        np.left_shift(arr, shift, out=arr)
        np.right_shift(arr, shift, out=arr)


def decodificar_fatia_raw_fast(
    caminho: str,
    out: Optional[np.ndarray] = None,
    *,
    is_mr: Optional[bool] = None,
) -> Optional[np.ndarray]:
    """
    Decodifica 1 fatia DICOM Little Endian não-comprimida lendo direto do disco para `out`
    (`readinto`) com máscara/rescale *in-place* quando livre de overflow.
    Retorna `None` para fallback transparente (`pydicom` / `SimpleITK`).
    """
    try:
        with open(caminho, "rb") as f:
            rdr = DicomFastReader(f)
            meta = rdr.parse_preamble_and_meta()
            if meta is None or not meta[2]:
                return None
            is_implicit = meta[1]

            tags: Dict[Tuple[int, int], Tuple[bytes, bytes]] = {}
            px_len = -1
            mr_flag = bool(is_mr) if is_mr is not None else False

            while True:
                hdr = rdr.read_element_header(is_implicit=is_implicit)
                if hdr is None:
                    return None
                g, e, vr, ln = hdr
                if g == 0x7FE0 and e == 0x0010:
                    if ln == UNDEF_LEN:
                        return None
                    px_len = ln
                    break
                if (g, e) == (0x5200, 0x9229) or (mr_flag and (g, e) == TAG_PHILIPS_SCALE_SLOPE):
                    return None
                if ln == UNDEF_LEN:
                    if not rdr.skip_undefined_sequence(is_implicit or vr == b"UN"):
                        return None
                    continue
                key = (g, e)
                if key in _PIXEL_WANT_TAGS:
                    val = rdr.read_bytes(ln)
                    if val is None:
                        return None
                    tags[key] = (val, vr)
                    if key == (0x0008, 0x0060) and is_mr is None:
                        mr_flag = val.decode("ascii", errors="ignore").strip("\x00 ").upper() == "MR"
                elif not rdr.skip(ln):
                    return None

            if px_len <= 0:
                return None

            def _u(tag: Tuple[int, int], default: int) -> int:
                ent = tags.get(tag)
                return dec_us_or_int(ent[0], ent[1], default=default) if ent is not None else default

            if _u((0x0028, 0x0002), 1) != 1 or _u((0x0028, 0x0008), 1) != 1:
                return None
            photo = dec_str(tags.get((0x0028, 0x0004), (b"MONOCHROME2", b""))[0], "ascii").upper() or "MONOCHROME2"
            if photo not in ("MONOCHROME1", "MONOCHROME2"):
                return None

            rows, cols = _u((0x0028, 0x0010), 0), _u((0x0028, 0x0011), 0)
            bits_alloc = _u((0x0028, 0x0100), 0)
            bits_stored = _u((0x0028, 0x0101), bits_alloc) or bits_alloc
            high_bit = _u((0x0028, 0x0102), bits_stored - 1)
            pixel_rep = _u((0x0028, 0x0103), 0)
            src_dtype = _SRC_DTYPE_MAP.get((bits_alloc, pixel_rep))
            if src_dtype is None or rows <= 0 or cols <= 0:
                return None
            expected = rows * cols * src_dtype.itemsize
            needs_mask = 0 < bits_stored < bits_alloc
            if px_len < expected or (needs_mask and high_bit != bits_stored - 1):
                return None

            s_ent, i_ent = tags.get((0x0028, 0x1053)), tags.get((0x0028, 0x1052))
            slope = dec_num(s_ent[0], s_ent[1]) if s_ent is not None else 1.0
            intercept = dec_num(i_ent[0], i_ent[1]) if i_ent is not None else 0.0
            slope, intercept = (1.0 if slope is None else slope), (0.0 if intercept is None else intercept)

            slope_unit = abs(slope - 1.0) <= 1e-7
            int_inc = int(round(intercept))
            inc_is_int = abs(intercept - int_inc) <= 1e-7
            usa_float_mr = bool(mr_flag and ((not slope_unit) or (not inc_is_int)))
            is_identity = slope_unit and abs(intercept) <= 1e-7 and not usa_float_mr
            can_out = out is not None and out.shape == (rows, cols) and bool(out.flags["C_CONTIGUOUS"])

            if can_out and out is not None:
                if is_identity and src_dtype == out.dtype:
                    if not rdr.read_into_buffer(_as_byte_view(out), expected):
                        return None
                    if needs_mask:
                        _aplicar_mascara_inplace(out, bits_alloc, bits_stored, pixel_rep)
                    return out

                if slope_unit and inc_is_int and not usa_float_mr and out.dtype == np.int16 and bits_alloc == 16 and bits_stored <= 15:
                    if pixel_rep == 0:
                        min_v, max_v = int_inc, ((1 << bits_stored) - 1) + int_inc
                    else:
                        half = 1 << (bits_stored - 1)
                        min_v, max_v = -half + int_inc, (half - 1) + int_inc
                    if -32768 <= min_v and max_v <= 32767:
                        if not rdr.read_into_buffer(_as_byte_view(out), expected):
                            return None
                        if needs_mask:
                            _aplicar_mascara_inplace(out, 16, bits_stored, pixel_rep)
                        if int_inc != 0:
                            out += np.int16(int_inc)
                        return out

            raw = np.empty((rows, cols), dtype=src_dtype)
            if not rdr.read_into_buffer(_as_byte_view(raw), expected):
                return None
            if needs_mask:
                _aplicar_mascara_inplace(raw, bits_alloc, bits_stored, pixel_rep)

            if is_identity:
                if can_out and out is not None and not requer_promocao_dtype(raw, out.dtype, is_mr=mr_flag):
                    if raw.dtype == out.dtype:
                        np.copyto(out, raw)
                    else:
                        out[:] = converter_fatia_para_dtype(raw, out.dtype)
                    return out
                return raw

            if slope_unit and inc_is_int and not usa_float_mr:
                tmp_i32 = raw.astype(np.int32)
                tmp_i32 += int_inc
                if can_out and out is not None and out.dtype == np.int16 and not mr_flag:
                    np.clip(tmp_i32, -32768, 32767, out=tmp_i32)
                    np.copyto(out, tmp_i32, casting="unsafe")
                    return out
                return tmp_i32

            if can_out and out is not None and out.dtype == np.float32:
                np.multiply(raw, np.float32(slope), out=out, casting="unsafe")
                if abs(intercept) > 1e-7:
                    np.add(out, np.float32(intercept), out=out)
                return out

            out_f: np.ndarray = raw.astype(np.float32) * np.float32(slope) + np.float32(intercept)
            return out_f
    except Exception:
        return None
