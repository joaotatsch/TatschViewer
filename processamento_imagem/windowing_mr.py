# -*- coding: utf-8 -*-
"""
Pipeline estatístico de Ressonância Magnética (MR):
- Classificação de sequências clínicas (`MriSequenceClassifier`): T1, T1+C, T2, FLAIR,
  DWI, ADC, SWI/T2*, TOF/MRA, PHASE e GENERIC.
- Filtragem de fundo preto/ar orientada ao foreground com subamostragem uniforme (`<= 250k` voxels).
- Validação de tags DICOM `WindowCenter`/`WindowWidth` contra o histograma real do foreground.
- Auto-windowing calibrado por classe de sequência e presets dinâmicos relativos de RM.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, Optional, Tuple

import numpy as np

logger = logging.getLogger(__name__)

# Teto de voxels subamostrados para manter o auto-windowing MR abaixo de 20 ms
MAX_WINDOWING_SAMPLES: int = 250_000

# Percentis (p_low, p_high) calibrados sobre o foreground (sem fundo/ar) por sequência de RM
SEQ_PERCENTIS_MR: Dict[str, Tuple[float, float]] = {
    "T1": (2.0, 98.5),
    "T1+C": (2.0, 99.2),
    "T2": (2.0, 96.5),
    "FLAIR": (1.5, 97.5),
    "DWI": (1.0, 99.5),
    "ADC": (1.0, 98.5),
    "SWI": (1.0, 99.0),
    "TOF": (5.0, 99.8),
    "PHASE": (2.0, 98.0),
    "GENERIC": (2.0, 98.5),
}

# Percentis relativos de foreground para os 6 presets dinâmicos de RM (atalhos 1–6)
PRESET_MR_PERCENTIS: Dict[str, Tuple[float, float]] = {
    "mr_alto_contraste": (12.0, 88.0),
    "mr_parenquima_suave": (1.0, 99.5),
    "mr_dwi": (10.0, 99.5),
    "mr_swi": (0.5, 92.0),
    "mr_tof": (50.0, 99.9),
}


class MriSequenceClassifier:
    """Classifica a sequência de RM combinando descrição, `ImageType` e tags físicas (`TR`/`TE`/`TI`)."""

    @staticmethod
    def classificar(descricao: str, metadata: Optional[Dict[str, Any]] = None) -> str:
        meta = metadata or {}
        partes = [
            str(descricao or ""),
            str(meta.get("Description", "") or ""),
            str(meta.get("SeriesDescription", "") or ""),
            str(meta.get("ProtocolName", "") or ""),
        ]
        desc = " ".join(partes).lower()
        img_type = str(meta.get("ImageType", "") or "").lower()
        has_contrast = bool(str(meta.get("ContrastBolusAgent", "") or "").strip()) or any(
            tok in desc for tok in ("+c", "pos", "pós", "post", "gd", "gadol", "contr", "_ce", "ce_", " ce")
        )

        if "adc" in desc or "apparent diffusion" in desc or "adc" in img_type:
            return "ADC"
        if any(tok in desc for tok in ("tof", "mra", "angio", "time of flight", "time-of-flight", "cemra", "ce-mra")) or "tof" in img_type:
            return "TOF"
        if any(tok in desc for tok in ("swi", "swan", "t2*", "t2star", "t2_star", "suscept", "hemo", "venobold")):
            return "SWI"
        if (
            any(tok in desc for tok in ("dwi", "difus", "diff", "b1000", "b800", "b500", "b0", "trace"))
            or "diffusion" in img_type or "dwi" in img_type
            or meta.get("DiffusionBValue") is not None
        ):
            return "DWI"
        if any(tok in desc for tok in ("flair", "tirm", "dark_fluid", "darkfluid", "stir")):
            return "FLAIR"
        if any(tok in desc for tok in ("t1", "mprage", "bravo", "fspgr", "spgr", "vibe", "flash")):
            return "T1+C" if has_contrast else "T1"
        if any(tok in desc for tok in ("t2", "tse", "fse", "ffe", "haste", "fiesta", "ciss", "space", "propeller", "blade", "pd")):
            return "T2"
        if any(tok in desc for tok in ("pha", "phase", "fase")) or "phase" in img_type:
            return "PHASE"

        # Classificação física por ScanningSequence / TR / TE / TI quando descrição é genérica
        scan_seq = str(meta.get("ScanningSequence", "") or "").upper()
        tr = _parse_primeiro_float(meta.get("RepetitionTime"))
        te = _parse_primeiro_float(meta.get("EchoTime"))
        ti = _parse_primeiro_float(meta.get("InversionTime"))
        if ("IR" in scan_seq or (ti is not None and ti > 0.0)):
            if ti is not None and ti >= 1500.0 and ((tr is None or tr >= 4000.0) or (te is not None and te >= 60.0)):
                return "FLAIR"
            if ti is not None and 200.0 <= ti <= 1300.0 and (te is None or te <= 30.0):
                return "T1+C" if has_contrast else "T1"
        if "GR" in scan_seq and te is not None and te >= 15.0 and (tr is None or tr >= 20.0):
            return "SWI"
        if tr is not None and te is not None:
            if tr >= 2000.0 and te >= 60.0:
                return "T2"
            if tr <= 1000.0 and te <= 30.0:
                return "T1+C" if has_contrast else "T1"
        return "GENERIC"


def _resolver_array_numpy(volume_ou_array: Any) -> Optional[np.ndarray]:
    if volume_ou_array is None:
        return None
    if isinstance(volume_ou_array, np.ndarray):
        return volume_ou_array
    np_ref = getattr(volume_ou_array, "_np_ref", None)
    if isinstance(np_ref, np.ndarray):
        return np_ref
    if hasattr(volume_ou_array, "np_array") and isinstance(volume_ou_array.np_array, np.ndarray):
        return volume_ou_array.np_array
    if hasattr(volume_ou_array, "GetPointData"):
        try:
            from vtkmodules.util import numpy_support

            scalars = volume_ou_array.GetPointData().GetScalars()
            if scalars is not None:
                arr: np.ndarray = numpy_support.vtk_to_numpy(scalars)
                return arr
        except Exception:
            return None
    try:
        arr_conv: np.ndarray = np.asarray(volume_ou_array)
        return arr_conv
    except Exception:
        return None


def _parse_primeiro_float(val: Any) -> Optional[float]:
    if val is None or val == "":
        return None
    if isinstance(val, (list, tuple)):
        return _parse_primeiro_float(val[0]) if val else None
    if hasattr(val, "__iter__") and not isinstance(val, (str, bytes, bytearray)):
        itens = list(val)
        return _parse_primeiro_float(itens[0]) if itens else None
    if isinstance(val, str):
        tok = val.split("\\")[0].strip()
        if not tok:
            return None
        try:
            v = float(tok)
            return v if np.isfinite(v) else None
        except ValueError:
            return None
    try:
        v = float(val)
        return v if np.isfinite(v) else None
    except (TypeError, ValueError):
        return None


def _estimar_piso_ruido_bordas(arr: np.ndarray) -> Optional[float]:
    """Estima o piso de ruído do ar amostrando os 4 cantos das fatias do volume."""
    if arr.ndim == 3:
        nz, ny, nx = arr.shape
        if ny < 8 or nx < 8:
            return None
        z_step = max(1, nz // 16)
        ry = max(2, ny // 16)
        rx = max(2, nx // 16)
        sub = arr[::z_step]
        cantos = np.concatenate(
            [
                sub[:, :ry, :rx].ravel(),
                sub[:, :ry, -rx:].ravel(),
                sub[:, -ry:, :rx].ravel(),
                sub[:, -ry:, -rx:].ravel(),
            ]
        ).astype(np.float64, copy=False)
    elif arr.ndim == 2:
        ny, nx = arr.shape
        if ny < 8 or nx < 8:
            return None
        ry = max(2, ny // 16)
        rx = max(2, nx // 16)
        cantos = np.concatenate(
            [
                arr[:ry, :rx].ravel(),
                arr[:ry, -rx:].ravel(),
                arr[-ry:, :rx].ravel(),
                arr[-ry:, -rx:].ravel(),
            ]
        ).astype(np.float64, copy=False)
    else:
        return None

    if not np.issubdtype(arr.dtype, np.integer):
        cantos = cantos[np.isfinite(cantos)]
    if cantos.size < 8:
        return None
    med = float(np.median(cantos))
    mad = float(np.median(np.abs(cantos - med)))
    p95 = float(np.percentile(cantos, 95.0))
    return max(p95, med + 3.5 * 1.4826 * mad)


def _extrair_amostra_e_foreground(
    arr: np.ndarray,
    seq_type: str = "GENERIC",
    max_samples: int = MAX_WINDOWING_SAMPLES,
) -> Tuple[float, np.ndarray]:
    """Subamostra o volume em passagem única (`<= max_samples` voxels) e devolve `(v_min, fg)`."""
    if arr.size == 0:
        return 0.0, np.empty(0, dtype=np.float64)

    step = max(1, (arr.size + max_samples - 1) // max_samples)
    flat = np.asarray(arr).ravel()[::step].astype(np.float64, copy=False)
    if not np.issubdtype(arr.dtype, np.integer):
        flat = flat[np.isfinite(flat)]
    if flat.size == 0:
        return 0.0, flat

    v_min = float(np.min(flat))
    v_max = float(np.max(flat))
    if v_max <= v_min:
        return v_min, flat

    if seq_type == "PHASE":
        nz = flat[np.abs(flat) > 1e-9]
        return v_min, (nz if nz.size >= 32 else flat)

    p995 = float(np.percentile(flat, 99.5))
    hi_ref = p995 if p995 > v_min else v_max
    span = max(1e-12, hi_ref - v_min)

    rel_frac = 0.01 if seq_type == "ADC" else 0.025
    limiar = v_min + rel_frac * span

    piso_bordas = _estimar_piso_ruido_bordas(arr)
    if piso_bordas is not None and piso_bordas < (v_min + 0.25 * span):
        limiar = max(limiar, piso_bordas)
    limiar = min(limiar, v_min + 0.25 * span)

    fg = flat[flat > limiar]
    min_req = max(16, int(flat.size * 0.005))
    if fg.size < min_req:
        fg = flat[flat > (v_min + 1e-6 * span)]
    if fg.size < 8:
        fg = flat
    return v_min, fg


def extrair_voxels_foreground_mr(volume_ou_array: Any, seq_type: str = "GENERIC") -> np.ndarray:
    """
    Extrai amostra 1D (`float64`, `<= 250k` voxels) dos tecidos (foreground), excluindo o
    fundo preto/ar e o ruído de fundo de forma invariante à escala (de ADC a RM 16 bits).
    """
    arr = _resolver_array_numpy(volume_ou_array)
    if arr is None or arr.size == 0:
        return np.empty(0, dtype=np.float64)
    _, fg = _extrair_amostra_e_foreground(arr, seq_type=seq_type)
    return fg


def validar_ww_wl_dicom_mr(dicom_ww: Any, dicom_wl: Any, fg_voxels: np.ndarray) -> Optional[Tuple[float, float]]:
    """
    Valida `WindowWidth`/`WindowCenter` gravados no DICOM contra o histograma real do foreground.
    Retorna `(ww, wl)` se coerente com os tecidos; caso contrário retorna `None`.
    """
    ww = _parse_primeiro_float(dicom_ww)
    wl = _parse_primeiro_float(dicom_wl)
    if ww is None or wl is None or ww <= 0.0 or fg_voxels.size < 8:
        return None

    p05, p95 = np.percentile(fg_voxels, [5.0, 95.0])
    fg_span = float(p95 - p05)
    if fg_span <= 1e-12:
        return None

    if ww < 0.25 * fg_span or ww > 4.5 * fg_span:
        return None
    if wl < float(p05) - 0.5 * fg_span or wl > float(p95) + 0.5 * fg_span:
        return None

    win_lo = wl - ww / 2.0
    win_hi = wl + ww / 2.0
    overlap = max(0.0, min(win_hi, float(p95)) - max(win_lo, float(p05)))
    if (overlap / fg_span) < 0.45:
        return None
    return float(ww), float(wl)


def calcular_estatisticas_mr(
    volume_ou_array: Any,
    seq_type: str = "GENERIC",
    *,
    _fg_precomp: Optional[np.ndarray] = None,
    _vol_min_precomp: Optional[float] = None,
) -> Optional[Dict[str, float]]:
    """Calcula estatísticas dinâmicas de foreground do volume MR em passagem subamostrada única."""
    if _fg_precomp is not None and _vol_min_precomp is not None:
        fg, v_min = _fg_precomp, float(_vol_min_precomp)
    else:
        arr = _resolver_array_numpy(volume_ou_array)
        if arr is None or arr.size == 0:
            return None
        v_min, fg = _extrair_amostra_e_foreground(arr, seq_type=seq_type)

    if fg.size == 0:
        return None
    p01, p50, p99 = np.percentile(fg, [1.0, 50.0, 99.0])
    dyn_range = max(1e-6, float(p99 - p01))
    return {
        "volume_min": v_min,
        "fg_min": float(p01),
        "fg_median": float(p50),
        "fg_max": float(p99),
        "dynamic_range": dyn_range,
    }


def calcular_auto_window_mr(
    np_array: Any,
    percentil_superior: Optional[float] = None,
    *,
    descricao: str = "",
    metadata: Optional[Dict[str, Any]] = None,
    validar_dicom: bool = True,
    _fg_precomp: Optional[np.ndarray] = None,
) -> Optional[Tuple[float, float]]:
    """
    Calcula `(window_width, window_level)` de RM orientado ao foreground (excluindo fundo preto/ar),
    calibrado por classe de sequência (`MriSequenceClassifier`) e validando tags DICOM quando presentes.
    """
    meta = metadata or {}
    seq_type = MriSequenceClassifier.classificar(descricao or str(meta.get("Description", "")), meta)

    if _fg_precomp is not None:
        fg = _fg_precomp
    else:
        arr = _resolver_array_numpy(np_array)
        if arr is None or arr.size == 0:
            return None
        _, fg = _extrair_amostra_e_foreground(arr, seq_type=seq_type)

    if fg.size == 0:
        return None

    if validar_dicom and "WindowWidth" in meta and "WindowCenter" in meta:
        valido = validar_ww_wl_dicom_mr(meta.get("WindowWidth"), meta.get("WindowCenter"), fg)
        if valido is not None:
            return valido

    p_lo, p_hi_default = SEQ_PERCENTIS_MR.get(seq_type, (2.0, 98.5))
    p_hi = float(percentil_superior) if percentil_superior is not None else p_hi_default
    if p_hi <= p_lo:
        p_hi = p_hi_default

    val_lo, val_hi = (float(v) for v in np.percentile(fg, [p_lo, p_hi]))
    if val_hi <= val_lo:
        val_lo = float(np.min(fg))
        val_hi = float(np.max(fg))
    if val_hi <= val_lo:
        return None

    ww = max(1e-6, val_hi - val_lo)
    wl = (val_lo + val_hi) / 2.0
    return ww, wl


def calcular_preset_mr_relativo(
    volume_ou_array: Any,
    chave_preset: str,
    *,
    descricao: str = "",
    metadata: Optional[Dict[str, Any]] = None,
) -> Optional[Tuple[float, float]]:
    """Calcula `(ww, wl)` relativo ao histograma real do volume para os 6 presets dinâmicos de RM."""
    arr = _resolver_array_numpy(volume_ou_array)
    if arr is None or arr.size == 0:
        return None

    meta = metadata or {}
    if chave_preset == "mr_auto":
        return calcular_auto_window_mr(arr, descricao=descricao, metadata=meta, validar_dicom=False)

    pcts = PRESET_MR_PERCENTIS.get(chave_preset)
    if pcts is None:
        return calcular_auto_window_mr(arr, descricao=descricao, metadata=meta, validar_dicom=False)

    seq_type = MriSequenceClassifier.classificar(descricao or str(meta.get("Description", "")), meta)
    _, fg = _extrair_amostra_e_foreground(arr, seq_type=seq_type)
    if fg.size == 0:
        return None

    val_lo, val_hi = np.percentile(fg, [pcts[0], pcts[1]])
    val_lo_f, val_hi_f = float(val_lo), float(val_hi)
    if val_hi_f <= val_lo_f:
        val_lo_f = float(np.min(fg))
        val_hi_f = float(np.max(fg))
    if val_hi_f <= val_lo_f:
        return None

    ww = max(1e-6, val_hi_f - val_lo_f)
    wl = (val_lo_f + val_hi_f) / 2.0
    return ww, wl


def aplicar_auto_window_mr_serie(np_array: np.ndarray, propriedades: Dict[str, Any]) -> None:
    """Classifica a sequência MR, valida/estima WW/WL orientado ao foreground e registra estatísticas."""
    if str(propriedades.get("Modality", "") or "").strip().upper() != "MR":
        return
    try:
        descricao = str(propriedades.get("Description", "") or "")
        seq_type = MriSequenceClassifier.classificar(descricao, propriedades)
        propriedades["SequenceType"] = seq_type
        propriedades["ScalarDtype"] = str(np_array.dtype)

        v_min, fg = _extrair_amostra_e_foreground(np_array, seq_type=seq_type)
        if fg.size == 0:
            return

        stats = calcular_estatisticas_mr(
            np_array, seq_type=seq_type, _fg_precomp=fg, _vol_min_precomp=v_min
        )
        if stats is not None:
            propriedades["VolumeMin"] = stats["volume_min"]
            propriedades["MrDynamicMin"] = stats["fg_min"]
            propriedades["MrDynamicMax"] = stats["fg_max"]
            propriedades["MrDynamicRange"] = stats["dynamic_range"]

        valido_dicom = validar_ww_wl_dicom_mr(
            propriedades.get("WindowWidth"),
            propriedades.get("WindowCenter"),
            fg,
        )
        if valido_dicom is not None:
            ww_ok, wl_ok = valido_dicom
            propriedades["WindowWidth"] = ww_ok
            propriedades["WindowCenter"] = wl_ok
            propriedades["WindowSource"] = "DICOM"
            logger.info("MR Windowing DICOM validado: seq=%s WW=%.4g WL=%.4g", seq_type, ww_ok, wl_ok)
            return

        res = calcular_auto_window_mr(
            np_array, descricao=descricao, metadata=propriedades, validar_dicom=False, _fg_precomp=fg
        )
        if res is not None:
            ww_calc, wl_calc = res
            propriedades["WindowWidth"] = ww_calc
            propriedades["WindowCenter"] = wl_calc
            propriedades["WindowSource"] = "AUTO_MR"
            logger.info("MR Auto-Windowing foreground: seq=%s WW=%.4g WL=%.4g", seq_type, ww_calc, wl_calc)
    except Exception as exc:
        logger.warning("Erro no Auto-Windowing MR: %s", exc)
