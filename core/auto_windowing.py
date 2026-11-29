# -*- coding: utf-8 -*-
"""
Motor de Janelamento Automático por Cabeçalhos DICOM (`core/auto_windowing.py`).

Arquitetura:
- Leitura pontual em apenas 1 fatia representativa (central) por série, sem overhead no scan.
- Suporte completo a `MultiValue`/listas em `WindowCenter`, `WindowWidth` e
  `WindowCenterWidthExplanation`.
- Cascata clínica de TC (`CT`):
  1. Localizer/Scout (`ImageType`/descrição) -> janela DICOM válida ou auto-windowing (nunca Cérebro 80/40).
  2. Kernel (`ConvolutionKernel`) + Descrição/Região:
     Osso (2500/500) -> Pulmão (1500/-600) -> Angio-TC (600/150) -> Crânio suave (80/40)
     -> Tórax/Abdome/Pelve/Pescoço/Partes Moles suave (400/40).
  3. Fallback em `WindowCenter`/`WindowWidth` do DICOM validado (`10 <= W <= 4000`, `-1000 <= L <= 1500`).
  4. Fallback seguro de partes moles (`400/40`).
- Cascata clínica de RM (`MR`):
  - Classificação combinando tags físicas (`ScanningSequence`, `SequenceVariant`, `TR`, `TE`,
    `TI`, `DiffusionBValue`, `ImageType`) e `SeriesDescription`.
  - Validação de todos os pares `WindowCenter`/`WindowWidth` DICOM contra o histograma do
    foreground (`<= 250k` voxels); se ausente ou inconsistente, auto-windowing por sequência
    via `processamento_imagem.windowing_mr`.
"""
from __future__ import annotations

import logging
import math
import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np

from processamento_imagem.windowing_mr import (
    MAX_WINDOWING_SAMPLES,
    MriSequenceClassifier,
    _extrair_amostra_e_foreground,
    calcular_auto_window_mr,
    calcular_estatisticas_mr,
    extrair_voxels_foreground_mr,
    validar_ww_wl_dicom_mr,
)

logger = logging.getLogger(__name__)

CT_VALID_WW_MIN: float = 10.0
CT_VALID_WW_MAX: float = 4000.0
CT_VALID_WL_MIN: float = -1000.0
CT_VALID_WL_MAX: float = 1500.0

_TOKEN_SPLIT_RE = re.compile(r"[\s\\/_.,;:+()-]+")

_BONE_KERNEL_PREFIXES = ("BONE", "OSSO", "H60", "H70", "H80", "HR60", "HR64", "HR68", "HR70", "FC30", "FC31", "FC35", "FC80", "FC81", "B60", "B75", "B80")
_BONE_KERNEL_EXACT = frozenset({"YB", "YC", "YD"})
_BONE_DESC_TOKENS = ("BONE", "OSSO", "OSSEO", "ÓSSEO", "BONY", "SKELET")
_SOFT_KERNEL_PREFIXES = (
    "H10", "H20", "H30", "H31", "H32", "H40", "H41", "HR36", "HR40",
    "B10", "B20", "B30", "B31", "B40", "B41", "BR36", "BR40",
    "FC21", "FC23", "FC24", "FC64", "STANDARD", "STD", "SOFT", "UA", "UB",
)

_LUNG_KERNEL_PREFIXES = ("LUNG", "PULM", "B70", "BL57", "BL64", "FC51", "FC52", "FC53")
_LUNG_DESC_TOKENS = ("LUNG", "PULM", "HRCT", "ALTA RESOL")
_SOFT_EXCLUDE_LUNG_TOKENS = ("MEDIAST", "PMOLES", "PARTES MOLES", "SOFT", "STD", "STANDARD")

_ANGIO_DIRECT_TOKENS = ("ANGIO", "CTA", "ARTERIAL", "POLIGONO", "POLÍGONO", "WILLIS", "CAROT", "AORTA", "ANGIOTC")
_ANGIO_VASC_THIN_TOKENS = ("VASC", "ARTER", "TSA", "CEREBR", "CRAN", "HEAD", "BRAIN", "PESC", "NECK", "AORT", "POLIG", "CAROT")

_BRAIN_TOKENS = ("CRANIO", "CRÂNIO", "HEAD", "BRAIN", "ENCEF", "ENCÉF", "CEREBR", "CÉREBR")
_SOFT_SUBSTR_TOKENS = ("ABD", "PELV", "TORAX", "TÓRAX", "CHEST", "THORAX", "MEDIAST", "PESCO", "NECK", "PMOLES", "PARTES MOLES", "SOFT", "BODY", "CORPO", "LIVER", "FIGADO", "FÍGADO", "COLUNA", "SPINE")
_SOFT_EXACT_TOKENS = frozenset({"TX"})
_LOCALIZER_TOKENS = ("LOCALIZER", "SCOUT", "TOPOGRAM", "SURVIEW")

# Tags lidas pontualmente na fatia central/representativa (1 arquivo por série)
REPRESENTATIVE_WINDOW_TAGS: Tuple[str, ...] = (
    "PatientName", "InstitutionName", "StudyDate", "StudyTime",
    "SeriesInstanceUID", "FrameOfReferenceUID", "Modality",
    "SeriesDescription", "ProtocolName", "BodyPartExamined",
    "ConvolutionKernel", "ContrastBolusAgent", "SliceThickness", "ImageType",
    "WindowCenter", "WindowWidth", "WindowCenterWidthExplanation",
    "ScanningSequence", "SequenceVariant", "EchoTime", "RepetitionTime",
    "InversionTime", "DiffusionBValue",
)


@dataclass(frozen=True)
class AutoWindowDecision:
    window_width: float
    window_level: float
    source: str
    preset_key: Optional[str] = None
    sequence_type: Optional[str] = None
    reason: str = ""


def _normalizar_lista_str(val: Any) -> List[str]:
    if val is None or val == "":
        return []
    if isinstance(val, (bytes, bytearray)):
        txt = val.decode("latin-1", errors="ignore").strip("\x00 ")
        return [p.strip() for p in txt.split("\\") if p.strip()]
    if isinstance(val, str):
        return [p.strip() for p in val.split("\\") if p.strip()]
    if hasattr(val, "__iter__"):
        out: List[str] = []
        for item in val:
            s = str(item or "").strip()
            if s:
                out.append(s)
        return out
    s_u = str(val).strip()
    return [s_u] if s_u else []


def _normalizar_lista_float(val: Any) -> List[float]:
    if val is None or val == "":
        return []
    if isinstance(val, (int, float, np.number)):
        fv = float(val)
        return [fv] if math.isfinite(fv) else []
    out: List[float] = []
    for tok in _normalizar_lista_str(val):
        try:
            fv = float(tok)
            if math.isfinite(fv):
                out.append(fv)
        except ValueError:
            continue
    return out


def _parse_float_opt(val: Any) -> Optional[float]:
    vals = _normalizar_lista_float(val)
    return vals[0] if vals else None


def _tokens_upper(texto: str) -> List[str]:
    return [t for t in _TOKEN_SPLIT_RE.split(texto.upper()) if t]


def extrair_cabecalhos_windowing_dataset(ds: Any) -> Dict[str, Any]:
    """
    Extrai os cabeçalhos clínicos/físicos relevantes para auto-windowing de um único
    Dataset `pydicom` (fatia central/representativa), preservando listas `MultiValue`.
    """
    props: Dict[str, Any] = {}
    for attr, chave in (
        ("BodyPartExamined", "BodyPartExamined"),
        ("ContrastBolusAgent", "ContrastBolusAgent"),
        ("SeriesDescription", "SeriesDescription"),
        ("ProtocolName", "ProtocolName"),
    ):
        val = getattr(ds, attr, None)
        if val not in (None, ""):
            txt = " ".join(_normalizar_lista_str(val)).strip()
            if txt:
                props[chave] = txt

    for attr in ("ConvolutionKernel", "ImageType", "ScanningSequence", "SequenceVariant"):
        val = getattr(ds, attr, None)
        if val not in (None, ""):
            itens = _normalizar_lista_str(val)
            if itens:
                props[attr] = "\\".join(itens)

    for attr in ("SliceThickness", "RepetitionTime", "EchoTime", "InversionTime"):
        num = _parse_float_opt(getattr(ds, attr, None))
        if num is not None and num >= 0.0:
            props[attr] = num

    ww_list = _normalizar_lista_float(getattr(ds, "WindowWidth", None))
    wl_list = _normalizar_lista_float(getattr(ds, "WindowCenter", None))
    exp_list = _normalizar_lista_str(getattr(ds, "WindowCenterWidthExplanation", None))
    if ww_list:
        props["WindowWidthRaw"] = ww_list
        props["WindowWidth"] = ww_list[0]
    if wl_list:
        props["WindowCenterRaw"] = wl_list
        props["WindowCenter"] = wl_list[0]
    if exp_list:
        props["WindowCenterWidthExplanation"] = exp_list

    return props


def _parear_janelas_dicom(meta: Dict[str, Any]) -> List[Tuple[float, float, str]]:
    wws = _normalizar_lista_float(meta.get("WindowWidthRaw", meta.get("WindowWidth")))
    wls = _normalizar_lista_float(meta.get("WindowCenterRaw", meta.get("WindowCenter")))
    exps = [e.upper() for e in _normalizar_lista_str(meta.get("WindowCenterWidthExplanation"))]
    if not wws or not wls:
        return []
    n = max(len(wws), len(wls)) if (len(wws) == 1 or len(wls) == 1) else min(len(wws), len(wls))
    pares: List[Tuple[float, float, str]] = []
    for i in range(n):
        w = wws[i] if i < len(wws) else wws[0]
        l = wls[i] if i < len(wls) else wls[0]
        exp = exps[i] if i < len(exps) else ""
        if math.isfinite(w) and math.isfinite(l) and w > 0.0:
            pares.append((float(w), float(l), exp))
    return pares


def selecionar_par_wl_ct_dicom(
    meta: Dict[str, Any],
    *,
    prefer_keywords: Sequence[str] = (),
) -> Optional[Tuple[float, float, str]]:
    """
    Seleciona o melhor par `(W, L, explanation)` válido do DICOM para TC dentro da faixa
    plausível (`10 <= W <= 4000` e `-1000 <= L <= 1500`), respeitando `MultiValue` e explicações.
    """
    validos = [
        (w, l, exp)
        for w, l, exp in _parear_janelas_dicom(meta)
        if CT_VALID_WW_MIN <= w <= CT_VALID_WW_MAX and CT_VALID_WL_MIN <= l <= CT_VALID_WL_MAX
    ]
    if not validos:
        return None
    if prefer_keywords:
        kws = tuple(k.upper() for k in prefer_keywords if k)
        for w, l, exp in validos:
            if exp and any(k in exp for k in kws):
                return (w, l, exp)
    return validos[0]


def _auto_window_localizer(np_array: Optional[np.ndarray]) -> Tuple[float, float]:
    if np_array is None or np_array.size == 0:
        return 500.0, 50.0
    step = max(1, (np_array.size + MAX_WINDOWING_SAMPLES - 1) // MAX_WINDOWING_SAMPLES)
    flat = np.asarray(np_array).ravel()[::step].astype(np.float64, copy=False)
    if not np.issubdtype(np_array.dtype, np.integer):
        flat = flat[np.isfinite(flat)]
    if flat.size < 8:
        return 500.0, 50.0
    p02, p98 = (float(v) for v in np.percentile(flat, [2.0, 98.0]))
    if p98 <= p02:
        return 500.0, 50.0
    ww = max(CT_VALID_WW_MIN, min(CT_VALID_WW_MAX, p98 - p02))
    wl = max(CT_VALID_WL_MIN, min(CT_VALID_WL_MAX, (p02 + p98) / 2.0))
    return ww, wl


def _kernel_eh_osso(kernel_tokens: Sequence[str]) -> bool:
    return any(t in _BONE_KERNEL_EXACT or t.startswith(_BONE_KERNEL_PREFIXES) for t in kernel_tokens)


def _kernel_eh_pulmao(kernel_tokens: Sequence[str]) -> bool:
    return any(t.startswith(_LUNG_KERNEL_PREFIXES) for t in kernel_tokens)


def _kernel_eh_suave(kernel_tokens: Sequence[str]) -> bool:
    return any(t.startswith(_SOFT_KERNEL_PREFIXES) for t in kernel_tokens)


def inferir_janelamento_ct(
    meta: Dict[str, Any],
    np_array: Optional[np.ndarray] = None,
) -> AutoWindowDecision:
    """Executa a cascata clínica de janelamento automático para Tomografia Computadorizada (`CT`)."""
    img_type = " ".join(_normalizar_lista_str(meta.get("ImageType"))).upper()
    kernel_str = " ".join(_normalizar_lista_str(meta.get("ConvolutionKernel"))).upper()
    kernel_toks = _tokens_upper(kernel_str)
    series_desc = " ".join(
        p for p in (str(meta.get("SeriesDescription", "") or ""), str(meta.get("Description", "") or "")) if p
    ).strip().upper()
    protocol_desc = str(meta.get("ProtocolName", "") or "").strip().upper()
    desc = " ".join(p for p in (series_desc, protocol_desc) if p).upper()
    body = str(meta.get("BodyPartExamined", "") or "").upper()
    full_text = f"{desc} {body}".strip()
    full_toks = set(_tokens_upper(full_text))
    contrast = str(meta.get("ContrastBolusAgent", "") or "").strip()
    slice_thick = _parse_float_opt(meta.get("SliceThickness"))

    # 1. Localizer / Scout: jamais forçar janela de cérebro 80/40
    if any(tok in img_type for tok in _LOCALIZER_TOKENS) or any(tok in desc for tok in _LOCALIZER_TOKENS):
        par_loc = selecionar_par_wl_ct_dicom(meta, prefer_keywords=("LOCALIZER", "SCOUT", "TOPOGRAM"))
        if par_loc is not None:
            return AutoWindowDecision(par_loc[0], par_loc[1], source="dicom_wl", preset_key=None, reason="localizer_dicom")
        ww_l, wl_l = _auto_window_localizer(np_array)
        return AutoWindowDecision(ww_l, wl_l, source="localizer_auto", preset_key=None, reason="localizer_percentile")

    # 2. Kernel de reconstrução + Descrição da Série (ProtocolName só entra se SeriesDescription ausente e kernel não suave)
    desc_reconstrucao = series_desc if (series_desc or _kernel_eh_suave(kernel_toks)) else desc
    if _kernel_eh_osso(kernel_toks) or any(tok in desc_reconstrucao for tok in _BONE_DESC_TOKENS):
        return AutoWindowDecision(2500.0, 500.0, source="kernel/description", preset_key="osso", reason=f"bone kernel={kernel_str or '-'}")

    eh_pulmao_kernel = _kernel_eh_pulmao(kernel_toks)
    eh_pulmao_desc = any(tok in desc_reconstrucao for tok in _LUNG_DESC_TOKENS) and not any(
        tok in desc_reconstrucao for tok in _SOFT_EXCLUDE_LUNG_TOKENS
    )
    if eh_pulmao_kernel or eh_pulmao_desc:
        return AutoWindowDecision(1500.0, -600.0, source="kernel/description", preset_key="pulmao", reason=f"lung kernel={kernel_str or '-'}")

    eh_angio_direto = any(tok in desc for tok in _ANGIO_DIRECT_TOKENS)
    eh_angio_contraste_fino = bool(
        contrast and slice_thick is not None and 0.0 < slice_thick <= 1.25
        and any(tok in full_text for tok in _ANGIO_VASC_THIN_TOKENS)
    )
    if eh_angio_direto or eh_angio_contraste_fino:
        return AutoWindowDecision(600.0, 150.0, source="kernel/description", preset_key="angio_tc", reason="angio_tc")

    if any(tok in full_text for tok in _BRAIN_TOKENS):
        return AutoWindowDecision(80.0, 40.0, source="kernel/description", preset_key="cerebro", reason="brain_soft")

    if any(tok in full_text for tok in _SOFT_SUBSTR_TOKENS) or bool(full_toks & _SOFT_EXACT_TOKENS):
        return AutoWindowDecision(400.0, 40.0, source="kernel/description", preset_key="abdome", reason="soft_tissue")

    # 3. Fallback: DICOM WindowCenter/WindowWidth validado (com suporte a MultiValue + explicação)
    prefer_exp = tuple(_tokens_upper(full_text)[:4])
    par_dcm = selecionar_par_wl_ct_dicom(meta, prefer_keywords=prefer_exp)
    if par_dcm is not None:
        return AutoWindowDecision(
            par_dcm[0], par_dcm[1], source="dicom_wl", preset_key=None,
            reason=f"dicom_wl({par_dcm[2] or 'first_valid'})",
        )

    # 4. Fallback seguro de partes moles
    return AutoWindowDecision(400.0, 40.0, source="ct_fallback", preset_key="abdome", reason="ct_default_soft")


def inferir_janelamento_mr(
    meta: Dict[str, Any],
    np_array: Optional[np.ndarray] = None,
) -> Optional[AutoWindowDecision]:
    """Classifica sequência RM (tags físicas + descrição) e valida W/L DICOM contra foreground."""
    descricao = str(meta.get("SeriesDescription") or meta.get("Description") or "")
    seq_type = MriSequenceClassifier.classificar(descricao, meta)

    if np_array is None or np_array.size == 0:
        pares = _parear_janelas_dicom(meta)
        if pares:
            return AutoWindowDecision(pares[0][0], pares[0][1], source="dicom_wl", sequence_type=seq_type, reason="mr_dicom_no_pixels")
        return None

    fg = extrair_voxels_foreground_mr(np_array, seq_type=seq_type)
    if fg.size == 0:
        return None

    for w, l, exp in _parear_janelas_dicom(meta):
        valido = validar_ww_wl_dicom_mr(w, l, fg)
        if valido is not None:
            return AutoWindowDecision(
                valido[0], valido[1], source="dicom_wl", sequence_type=seq_type,
                reason=f"mr_dicom_validated({exp or 'pair'})",
            )

    res = calcular_auto_window_mr(np_array, descricao=descricao, metadata=meta, validar_dicom=False, _fg_precomp=fg)
    if res is None:
        return None
    return AutoWindowDecision(res[0], res[1], source="mr_foreground", sequence_type=seq_type, reason=f"mr_seq={seq_type}")


def inferir_janelamento_automatico(
    meta: Dict[str, Any],
    np_array: Optional[np.ndarray] = None,
) -> Optional[AutoWindowDecision]:
    """Despacha o motor de janelamento automático conforme a modalidade (`CT`, `MR` ou genérica)."""
    mod = str(meta.get("Modality", "") or "").strip().upper()
    if mod == "CT":
        return inferir_janelamento_ct(meta, np_array=np_array)
    if mod == "MR":
        return inferir_janelamento_mr(meta, np_array=np_array)
    pares = _parear_janelas_dicom(meta)
    if pares:
        return AutoWindowDecision(pares[0][0], pares[0][1], source="dicom_wl", reason=f"modality={mod or 'N/A'}")
    return None


def aplicar_auto_windowing_serie(
    np_array: Optional[np.ndarray],
    propriedades: Dict[str, Any],
) -> Optional[AutoWindowDecision]:
    """
    Aplica o motor de auto-windowing nos metadados `propriedades` da série carregada
    (TC e RM), preservando estatísticas de foreground MR e registrando a decisão em `logger.debug`.
    """
    mod = str(propriedades.get("Modality", "") or "").strip().upper()
    if mod == "MR" and np_array is not None:
        descricao = str(propriedades.get("SeriesDescription") or propriedades.get("Description") or "")
        seq_type = MriSequenceClassifier.classificar(descricao, propriedades)
        propriedades["SequenceType"] = seq_type
        propriedades["ScalarDtype"] = str(np_array.dtype)
        v_min, fg = _extrair_amostra_e_foreground(np_array, seq_type=seq_type)
        if fg.size == 0:
            return None
        stats = calcular_estatisticas_mr(np_array, seq_type=seq_type, _fg_precomp=fg, _vol_min_precomp=v_min)
        if stats is not None:
            propriedades["VolumeMin"] = stats["volume_min"]
            propriedades["MrDynamicMin"] = stats["fg_min"]
            propriedades["MrDynamicMax"] = stats["fg_max"]
            propriedades["MrDynamicRange"] = stats["dynamic_range"]
        for w, l, exp in _parear_janelas_dicom(propriedades):
            valido = validar_ww_wl_dicom_mr(w, l, fg)
            if valido is not None:
                propriedades["WindowWidth"], propriedades["WindowCenter"] = valido
                propriedades["WindowSource"] = "DICOM"
                propriedades["AutoWindowSource"] = "dicom_wl"
                dec = AutoWindowDecision(valido[0], valido[1], source="dicom_wl", sequence_type=seq_type, reason=exp or "mr_dicom")
                logger.debug(
                    "Auto-windowing [MR]: seq=%s W=%.4g L=%.4g source=%s (%s)",
                    seq_type, dec.window_width, dec.window_level, dec.source, dec.reason,
                )
                return dec
        res = calcular_auto_window_mr(np_array, descricao=descricao, metadata=propriedades, validar_dicom=False, _fg_precomp=fg)
        if res is None:
            return None
        propriedades["WindowWidth"], propriedades["WindowCenter"] = res
        propriedades["WindowSource"] = "AUTO_MR"
        propriedades["AutoWindowSource"] = "mr_foreground"
        dec_mr = AutoWindowDecision(res[0], res[1], source="mr_foreground", sequence_type=seq_type, reason=f"mr_seq={seq_type}")
        logger.debug(
            "Auto-windowing [MR]: seq=%s W=%.4g L=%.4g source=%s (%s)",
            seq_type, dec_mr.window_width, dec_mr.window_level, dec_mr.source, dec_mr.reason,
        )
        return dec_mr

    dec_out = inferir_janelamento_automatico(propriedades, np_array=np_array)
    if dec_out is None:
        return None
    propriedades["WindowWidth"] = dec_out.window_width
    propriedades["WindowCenter"] = dec_out.window_level
    propriedades["WindowSource"] = "DICOM" if dec_out.source == "dicom_wl" else "AUTO_CT"
    propriedades["AutoWindowSource"] = dec_out.source
    if dec_out.preset_key:
        propriedades["AutoWindowPreset"] = dec_out.preset_key
    else:
        propriedades.pop("AutoWindowPreset", None)
    logger.debug(
        "Auto-windowing [%s]: W=%.4g L=%.4g source=%s preset=%s (%s)",
        mod or "N/A", dec_out.window_width, dec_out.window_level, dec_out.source, dec_out.preset_key or "-", dec_out.reason,
    )
    return dec_out
