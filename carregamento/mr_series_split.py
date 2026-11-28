# -*- coding: utf-8 -*-
"""
Extração de metadados de difusão/eco/tempo de RM (`DiffusionBValue`, Siemens/GE/Philips,
`EchoNumbers`/`EchoTime`, `TemporalPositionIdentifier`) e segmentação em sub-séries limpas
para o Study Browser (ex.: `DWI (b=0)` vs `DWI (b=1000)`, multi-eco e fases dinâmicas).
"""
from __future__ import annotations

import struct
from typing import Any, Dict, List, Optional, Tuple

TAG_B_VALUE_STD: Tuple[int, int] = (0x0018, 0x9087)
TAG_SIEMENS_B_VALUE: Tuple[int, int] = (0x0019, 0x100C)
TAG_GE_B_VALUE: Tuple[int, int] = (0x0043, 0x1039)
TAG_PHILIPS_B_VALUE: Tuple[int, int] = (0x2001, 0x1003)

MR_SCAN_EXTRA_TAGS: List[Any] = [
    "DiffusionBValue",
    "EchoTime",
    "TemporalPositionIdentifier",
    "NumberOfTemporalPositions",
    TAG_SIEMENS_B_VALUE,
    TAG_GE_B_VALUE,
    TAG_PHILIPS_B_VALUE,
]


def _parse_float_bruto(val: Any, *, prefer_int_le: bool = False, prefer_float_le: bool = False) -> Optional[float]:
    if val is None or val == "":
        return None
    if isinstance(val, (list, tuple)):
        return _parse_float_bruto(val[0], prefer_int_le=prefer_int_le, prefer_float_le=prefer_float_le) if val else None
    if hasattr(val, "__iter__") and not isinstance(val, (str, bytes, bytearray)):
        itens = list(val)
        return _parse_float_bruto(itens[0], prefer_int_le=prefer_int_le, prefer_float_le=prefer_float_le) if itens else None
    if isinstance(val, (bytes, bytearray)):
        raw = bytes(val)
        txt = raw.decode("ascii", errors="ignore").strip("\x00 ").strip()
        if txt:
            primeiro = txt.split("\\")[0].strip()
            try:
                return float(primeiro)
            except ValueError:
                pass
        if len(raw) == 4:
            try:
                if prefer_float_le:
                    v_f = float(struct.unpack("<f", raw)[0])
                    if 0.0 <= v_f <= 100000.0:
                        return v_f
                if prefer_int_le:
                    return float(struct.unpack("<i", raw)[0])
            except struct.error:
                return None
        if len(raw) == 8:
            try:
                return float(struct.unpack("<d", raw)[0])
            except struct.error:
                return None
        return None
    if isinstance(val, str):
        primeiro = val.split("\\")[0].strip()
        if not primeiro:
            return None
        try:
            return float(primeiro)
        except ValueError:
            return None
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


def extrair_b_value(ds: Any) -> Optional[int]:
    """
    Extrai `DiffusionBValue` via tag padrão `(0018,9087)` ou fallbacks privados
    Siemens `(0019,100C)`, GE `(0043,1039)` e Philips `(2001,1003)`.
    """
    # 1. Tag padrão DICOM (0018,9087)
    val_std = getattr(ds, "DiffusionBValue", None)
    if val_std is None and TAG_B_VALUE_STD in ds:
        val_std = ds[TAG_B_VALUE_STD].value
    num_std = _parse_float_bruto(val_std)
    if num_std is not None and num_std >= 0.0:
        return int(round(num_std))

    # 2. Siemens privado (0019,100C)
    if TAG_SIEMENS_B_VALUE in ds:
        num_sie = _parse_float_bruto(ds[TAG_SIEMENS_B_VALUE].value, prefer_int_le=True)
        if num_sie is not None and num_sie >= 0.0:
            return int(round(num_sie))

    # 3. GE privado (0043,1039) — primeiro elemento; remove prefixo >= 100000 (convenção Signa)
    if TAG_GE_B_VALUE in ds:
        num_ge = _parse_float_bruto(ds[TAG_GE_B_VALUE].value, prefer_int_le=True)
        if num_ge is not None and num_ge >= 0.0:
            b_ge = int(round(num_ge))
            if b_ge >= 100000:
                b_ge = b_ge % 100000
            return b_ge

    # 4. Philips privado (2001,1003)
    if TAG_PHILIPS_B_VALUE in ds:
        num_ph = _parse_float_bruto(ds[TAG_PHILIPS_B_VALUE].value, prefer_float_le=True)
        if num_ph is not None and num_ph >= 0.0:
            return int(round(num_ph))

    return None


def extrair_echo_time(ds: Any) -> Optional[float]:
    val = getattr(ds, "EchoTime", None)
    num = _parse_float_bruto(val)
    if num is not None and num >= 0.0:
        return round(num, 2)
    return None


def extrair_temporal_pos(ds: Any) -> Optional[int]:
    val = getattr(ds, "TemporalPositionIdentifier", None)
    num = _parse_float_bruto(val)
    if num is not None and num >= 1.0:
        return int(round(num))
    return None


def dividir_subseries_mr(
    itens: List[Dict[str, Any]],
) -> List[Tuple[str, str, Dict[str, Any], List[Dict[str, Any]]]]:
    """
    Separa uma série MR com múltiplos `b-value`, múltiplos ecos (`EchoNumbers`/`EchoTime`)
    ou múltiplas fases dinâmicas (`TemporalPositionIdentifier`) em sub-séries limpas.

    Retorna lista de tuplas `(sufixo_id, sufixo_desc, meta_extra, itens_subgrupo)`.
    Se a série já for homogênea (único b/eco/fase), retorna uma única entrada sem sufixo.
    """
    if not itens:
        return []

    b_vals = {x.get("b_value") for x in itens if x.get("b_value") is not None}
    split_b = len(b_vals) >= 2

    # Para ecos, usa EchoNumbers e/ou EchoTime arredondado (quando EchoNumbers não varia)
    echos_num = {int(x.get("echo", 1)) for x in itens}
    echos_te = {round(float(x["echo_time"]), 1) for x in itens if x.get("echo_time") is not None}
    split_echo_by_num = len(echos_num) >= 2
    split_echo_by_te = (not split_echo_by_num) and len(echos_te) >= 2
    split_echo = split_echo_by_num or split_echo_by_te

    temp_vals = {x.get("temporal_pos") for x in itens if x.get("temporal_pos") is not None}
    split_temp = len(temp_vals) >= 2

    if not (split_b or split_echo or split_temp):
        meta_unico: Dict[str, Any] = {}
        if len(b_vals) == 1:
            meta_unico["DiffusionBValue"] = next(iter(b_vals))
        if len(echos_te) == 1:
            meta_unico["EchoTime"] = next(iter(echos_te))
        if len(temp_vals) == 1:
            meta_unico["TemporalPosition"] = next(iter(temp_vals))
        return [("", "", meta_unico, itens)]

    buckets: Dict[Tuple[Any, Any, Any], List[Dict[str, Any]]] = {}
    for item in itens:
        k_b = item.get("b_value") if split_b else None
        if split_echo_by_num:
            k_e: Any = int(item.get("echo", 1))
        elif split_echo_by_te:
            k_e = round(float(item["echo_time"]), 1) if item.get("echo_time") is not None else None
        else:
            k_e = None
        k_t = item.get("temporal_pos") if split_temp else None
        buckets.setdefault((k_b, k_e, k_t), []).append(item)

    # Só efetiva o split se houver ao menos 2 subgrupos válidos (>=2 fatias)
    valid_keys = [k for k, v in buckets.items() if len(v) >= 2]
    if len(valid_keys) < 2:
        return [("", "", {}, itens)]

    def _sort_key(k: Tuple[Any, Any, Any]) -> Tuple[int, float, int, float, int, float]:
        kb, ke, kt = k
        return (
            0 if kb is not None else 1,
            float(kb) if kb is not None else 0.0,
            0 if ke is not None else 1,
            float(ke) if ke is not None else 0.0,
            0 if kt is not None else 1,
            float(kt) if kt is not None else 0.0,
        )

    subseries: List[Tuple[str, str, Dict[str, Any], List[Dict[str, Any]]]] = []
    for key in sorted(valid_keys, key=_sort_key):
        sub_itens = buckets[key]
        kb, ke, kt = key
        id_parts: List[str] = []
        lbl_parts: List[str] = []
        meta_extra: Dict[str, Any] = {}

        if kb is not None:
            id_parts.append(f"b{int(kb)}")
            lbl_parts.append(f"b={int(kb)}")
            meta_extra["DiffusionBValue"] = int(kb)

        if ke is not None:
            if split_echo_by_num:
                id_parts.append(f"e{int(ke)}")
                te0 = next((x.get("echo_time") for x in sub_itens if x.get("echo_time") is not None), None)
                meta_extra["EchoNumber"] = int(ke)
                if te0 is not None:
                    meta_extra["EchoTime"] = float(te0)
                    lbl_parts.append(f"Eco {int(ke)}, TE {te0:g}ms")
                else:
                    lbl_parts.append(f"Eco {int(ke)}")
            else:
                te_f = float(ke)
                id_parts.append(f"te{int(round(te_f))}")
                lbl_parts.append(f"TE {te_f:g}ms")
                meta_extra["EchoTime"] = te_f

        if kt is not None:
            id_parts.append(f"t{int(kt)}")
            lbl_parts.append(f"Fase {int(kt)}")
            meta_extra["TemporalPosition"] = int(kt)

        suf_id = "_" + "_".join(id_parts) if id_parts else ""
        suf_desc = f" ({', '.join(lbl_parts)})" if lbl_parts else ""
        subseries.append((suf_id, suf_desc, meta_extra, sub_itens))

    return subseries
