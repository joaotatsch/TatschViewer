# -*- coding: utf-8 -*-
"""
Agrupamento e ordenação determinística de séries DICOM por Estudo (camada core pura).
"""
from __future__ import annotations

import os
from typing import Any, Dict, List, Tuple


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
