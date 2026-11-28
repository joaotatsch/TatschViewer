# -*- coding: utf-8 -*-
"""
Fonte única de verdade para presets clínicos de janelamento (WW/WL) e atalhos 1–6.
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

# Mapeamento direto tecla 1..6 -> chave do preset clínico
ATALHOS_PRESETS: Dict[str, str] = {
    str(dados["atalho"]): chave
    for chave, dados in PRESETS_CLINICOS.items()
    if dados.get("atalho")
}

# Aliases legados para compatibilidade retroativa
ALIASES_PRESETS: Dict[str, str] = {
    "sangue_agudo": "hemorragia",
}


def obter_preset_clinico(chave: str) -> Optional[Dict[str, Any]]:
    chave_norm = ALIASES_PRESETS.get(chave, chave)
    return PRESETS_CLINICOS.get(chave_norm)
