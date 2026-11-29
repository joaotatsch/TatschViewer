# -*- coding: utf-8 -*-
"""
Fonte única de verdade para presets clínicos de janelamento:
- CT (`PRESETS_CLINICOS`): valores fixos em HU + atalhos `1–6`.
- RM (`PRESETS_MR_CLINICOS`): presets dinâmicos relativos ao histograma do volume + atalhos `1–6`.
"""
from __future__ import annotations

from typing import Any, Dict, Optional

PRESETS_CLINICOS: Dict[str, Dict[str, Any]] = {
    "cerebro": {"ww": 80, "wl": 40, "nome": "Cérebro (Parênquima)", "grupo": "neuro", "atalho": "1"},
    "avc_isquemico": {"ww": 35, "wl": 35, "nome": "AVC Isquêmico", "grupo": "neuro", "atalho": "2"},
    "hemorragia": {"ww": 160, "wl": 80, "nome": "Hemorragia Aguda", "grupo": "neuro", "atalho": "3"},
    "angio_tc": {"ww": 600, "wl": 150, "nome": "Angio-TC Vascular", "grupo": "neuro", "atalho": "4"},
    "osso": {"ww": 2000, "wl": 500, "nome": "Osso", "grupo": "corpo", "atalho": "5"},
    "pulmao": {"ww": 1500, "wl": -600, "nome": "Pulmão", "grupo": "corpo", "atalho": "6"},
    "mediastino": {"ww": 350, "wl": 50, "nome": "Mediastino", "grupo": "corpo", "atalho": ""},
    "abdome": {"ww": 400, "wl": 40, "nome": "Abdome", "grupo": "corpo", "atalho": ""},
    "customizado": {"ww": 0, "wl": 0, "nome": "Customizado", "grupo": "outros", "atalho": ""},
}

# Presets relativos para Ressonância Magnética (MR) — calculados sobre o histograma real do volume
PRESETS_MR_CLINICOS: Dict[str, Dict[str, Any]] = {
    "mr_auto": {
        "nome": "Auto RM",
        "tr_key": "preset_mr_auto",
        "grupo": "mr",
        "atalho": "1",
        "relativo": True,
    },
    "mr_alto_contraste": {
        "nome": "Alto Contraste",
        "tr_key": "preset_mr_alto_contraste",
        "grupo": "mr",
        "atalho": "2",
        "relativo": True,
    },
    "mr_parenquima_suave": {
        "nome": "Parênquima Suave",
        "tr_key": "preset_mr_parenquima_suave",
        "grupo": "mr",
        "atalho": "3",
        "relativo": True,
    },
    "mr_dwi": {
        "nome": "DWI / Destaque",
        "tr_key": "preset_mr_dwi",
        "grupo": "mr",
        "atalho": "4",
        "relativo": True,
    },
    "mr_swi": {
        "nome": "SWI / Suscetibilidade",
        "tr_key": "preset_mr_swi",
        "grupo": "mr",
        "atalho": "5",
        "relativo": True,
    },
    "mr_tof": {
        "nome": "Angio-RM TOF",
        "tr_key": "preset_mr_tof",
        "grupo": "mr",
        "atalho": "6",
        "relativo": True,
    },
    "customizado": {
        "nome": "Customizado",
        "tr_key": "preset_customizado",
        "grupo": "outros",
        "atalho": "",
        "relativo": False,
    },
}

# Mapeamento direto tecla 1..6 -> chave do preset clínico (CT e MR)
ATALHOS_PRESETS: Dict[str, str] = {
    str(dados["atalho"]): chave
    for chave, dados in PRESETS_CLINICOS.items()
    if dados.get("atalho")
}

ATALHOS_PRESETS_MR: Dict[str, str] = {
    str(dados["atalho"]): chave
    for chave, dados in PRESETS_MR_CLINICOS.items()
    if dados.get("atalho")
}

# Aliases legados para compatibilidade retroativa
ALIASES_PRESETS: Dict[str, str] = {
    "sangue_agudo": "hemorragia",
}


def obter_preset_clinico(chave: str) -> Optional[Dict[str, Any]]:
    chave_norm = ALIASES_PRESETS.get(chave, chave)
    return PRESETS_CLINICOS.get(chave_norm)


def obter_preset_mr(chave: str) -> Optional[Dict[str, Any]]:
    return PRESETS_MR_CLINICOS.get(chave)


def is_preset_mr(chave: str) -> bool:
    return chave in PRESETS_MR_CLINICOS and chave != "customizado"


def obter_presets_para_modalidade(modalidade: str) -> Dict[str, Dict[str, Any]]:
    if str(modalidade or "").strip().upper() == "MR":
        return PRESETS_MR_CLINICOS
    return PRESETS_CLINICOS


def obter_atalhos_para_modalidade(modalidade: str) -> Dict[str, str]:
    if str(modalidade or "").strip().upper() == "MR":
        return ATALHOS_PRESETS_MR
    return ATALHOS_PRESETS
