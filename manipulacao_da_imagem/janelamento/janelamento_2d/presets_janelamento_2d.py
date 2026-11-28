# -*- coding: utf-8 -*-
"""
Módulo de presets de janelamento 2D (MPR), unificado com `ui.config_presets`.
"""
from __future__ import annotations

from typing import Any, Dict, List, Tuple
from PyQt6.QtCore import QObject

from ui.config_presets import ALIASES_PRESETS, PRESETS_CLINICOS, obter_preset_clinico


class PresetsJanelamento2D(QObject):
    """Fornece presets de janelamento 2D a partir da fonte única `PRESETS_CLINICOS`."""

    def __init__(self) -> None:
        super().__init__()
        self.presets: Dict[str, Dict[str, Any]] = PRESETS_CLINICOS

    def obter_preset(self, nome_preset: str) -> Tuple[float, float]:
        preset = obter_preset_clinico(nome_preset)
        if preset is not None and preset.get("ww", 0) > 0:
            return float(preset["ww"]), float(preset["wl"])
        padrao = PRESETS_CLINICOS["cerebro"]
        return float(padrao["ww"]), float(padrao["wl"])

    def listar_presets(self) -> List[str]:
        return [k for k in self.presets.keys() if k != "customizado"]

    def obter_dados_presets(self) -> Dict[str, Dict[str, Any]]:
        return self.presets

    def resolver_alias(self, chave: str) -> str:
        return ALIASES_PRESETS.get(chave, chave)
