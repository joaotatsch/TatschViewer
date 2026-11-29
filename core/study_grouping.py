# -*- coding: utf-8 -*-
"""
Agrupamento e ordenação determinística de séries DICOM por Estudo (camada core pura).
"""
from __future__ import annotations

import os
import re
from typing import Any, Dict, List, Tuple

_SOFT_SPLIT_RE = re.compile(r"[\s\\/_.,;:+()-]+")
_MODALIDADES_2D_UNICO = frozenset({"CR", "DX", "MG", "XA", "RF", "DR"})
_MODALIDADES_NAO_DIAG = frozenset({"SR", "PR", "KO", "DOC", "OT"})
_REPORT_TOKENS = ("DOSE", "REPORT", "PATIENT PROTOCOL", "PROTOCOL", "SUMMARY", "SCREEN SAVE")
_SCOUT_TOKENS = ("LOCALIZER", "SCOUT", "TOPOGRAM", "SURVIEW")
_BONE_KERNEL_PREFIXES = ("BONE", "OSSO", "H60", "H70", "H80", "HR60", "HR64", "HR68", "HR70", "FC30", "FC31", "FC35", "FC80", "FC81", "B60", "B75", "B80")
_BONE_KERNEL_EXACT = frozenset({"YB", "YC", "YD"})
_BONE_DESC_TOKENS = ("BONE", "OSSO", "OSSEO", "ÓSSEO", "BONY", "SKELET")
_LUNG_KERNEL_PREFIXES = ("LUNG", "PULM", "B70", "BL57", "BL64", "FC51", "FC52", "FC53")
_LUNG_DESC_TOKENS = ("LUNG", "PULM", "HRCT", "ALTA RESOL")
_SOFT_EXCLUDE_LUNG_TOKENS = ("MEDIAST", "PMOLES", "PARTES MOLES", "SOFT", "STD", "STANDARD")


def numero_serie_sort_key(serie: Dict[str, Any]) -> Tuple[int, int, str]:
    """Chave de ordenação numérica estável por `Number` e fallback por `Description`."""
    raw = str(serie.get("Number", "") or "").strip()
    try:
        return (0, int(raw), str(serie.get("Description", "") or ""))
    except ValueError:
        return (1, 0, str(serie.get("Description", "") or ""))


def agrupar_series_por_estudo(
    series: List[Dict[str, Any]],
) -> List[Tuple[str, str, str, List[Dict[str, Any]]]]:
    """
    Agrupa séries por estudo de forma determinística e sem duplicação de cabeçalhos:
    - Normaliza `StudyInstanceUID` (strip).
    - Se houver exatamente 1 `StudyInstanceUID` não-vazio no exame, séries sem UID são
      anexadas ao mesmo estudo (evitando dividir séries acima e abaixo de `"Estudo DICOM"`).
    - Caso múltiplas séries não possuam UID, agrupa pelo diretório comum em vez de subpastas.
    - Seleciona a melhor `StudyDescription` e `StudyDate` não-vazias dentro de cada estudo,
      devolvendo `(chave, descricao_estudo, data_dd_mm_aaaa, itens)`.
    """
    uids_validos = {
        str(s.get("StudyInstanceUID") or "").strip()
        for s in series
        if str(s.get("StudyInstanceUID") or "").strip()
    }
    uid_unico = next(iter(uids_validos)) if len(uids_validos) == 1 else ""

    dirs_sem_uid = [
        str(s.get("Directory") or "").strip()
        for s in series
        if not str(s.get("StudyInstanceUID") or "").strip() and str(s.get("Directory") or "").strip()
    ]
    raiz_comum = "Estudo"
    if dirs_sem_uid:
        try:
            raiz_comum = os.path.commonpath(dirs_sem_uid)
        except ValueError:
            raiz_comum = dirs_sem_uid[0]

    grupos: Dict[str, List[Dict[str, Any]]] = {}
    ordem_chaves: List[str] = []
    for s in series:
        uid = str(s.get("StudyInstanceUID") or "").strip()
        if not uid:
            uid = uid_unico if uid_unico else f"__dir__:{raiz_comum}"
        if uid not in grupos:
            grupos[uid] = []
            ordem_chaves.append(uid)
        grupos[uid].append(s)

    resultado: List[Tuple[str, str, str, List[Dict[str, Any]]]] = []
    for chave in ordem_chaves:
        itens = sorted(grupos[chave], key=numero_serie_sort_key)
        study_desc = next(
            (str(x.get("StudyDescription") or "").strip() for x in itens if str(x.get("StudyDescription") or "").strip()),
            "Estudo DICOM",
        )
        study_date = next(
            (str(x.get("StudyDate") or "").strip() for x in itens if str(x.get("StudyDate") or "").strip()),
            "",
        )
        if len(study_date) == 8 and study_date.isdigit():
            study_date_fmt = f"{study_date[6:8]}/{study_date[4:6]}/{study_date[0:4]}"
        else:
            study_date_fmt = study_date
        resultado.append((chave, study_desc, study_date_fmt, itens))
    return resultado


def _tier_abertura_serie(serie: Dict[str, Any]) -> int:
    desc = str(serie.get("Description", "") or "").upper()
    s_id = str(serie.get("SeriesID", "") or "").upper()
    mod = str(serie.get("Modality", "") or "").strip().upper()
    kernel = str(serie.get("ConvolutionKernel", "") or "").upper()
    kernel_toks = [t for t in _SOFT_SPLIT_RE.split(kernel) if t]
    num_frames = int(serie.get("NumFrames") or len(serie.get("Files") or []) or 0)

    if mod in _MODALIDADES_NAO_DIAG or any(tok in desc for tok in _REPORT_TOKENS):
        return 5
    if "_SCOUT" in s_id or any(tok in desc for tok in _SCOUT_TOKENS):
        return 4
    if num_frames <= 1 and mod not in _MODALIDADES_2D_UNICO:
        return 3
    if any(tok in desc for tok in _BONE_DESC_TOKENS) or any(
        t in _BONE_KERNEL_EXACT or t.startswith(_BONE_KERNEL_PREFIXES) for t in kernel_toks
    ):
        return 2
    eh_pulm_kernel = any(t.startswith(_LUNG_KERNEL_PREFIXES) for t in kernel_toks)
    eh_pulm_desc = any(tok in desc for tok in _LUNG_DESC_TOKENS) and not any(
        tok in desc for tok in _SOFT_EXCLUDE_LUNG_TOKENS
    )
    if eh_pulm_kernel or eh_pulm_desc:
        return 1
    return 0


def selecionar_serie_inicial_preferencial(series: List[Dict[str, Any]]) -> Dict[str, Any]:
    """
    Seleciona a série inicial mais adequada na abertura fria de uma pasta/ZIP:
    prioriza reconstruções de partes moles / parênquima (ex.: `#3 Cranio S/C`) sobre
    reconstruções ósseas (`#4 Cranio OSSO`), pulmão, fatia única, localizer/scout e relatórios.
    """
    if not series:
        raise ValueError("Lista de séries vazia.")
    return min(
        series,
        key=lambda s: (
            _tier_abertura_serie(s),
            numero_serie_sort_key(s),
            -int(s.get("NumFrames") or len(s.get("Files") or []) or 0),
        ),
    )
