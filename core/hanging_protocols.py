# -*- coding: utf-8 -*-
"""
Motor Declarativo de Hanging Protocols (inspiração OHIF Viewer).

Seleciona automaticamente o layout ótimo, preset de janelamento 2D, preset 3D
e estado de sincronização com base na modalidade, descrição e composição do estudo.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Sequence


@dataclass(frozen=True)
class HangingProtocol:
    id: str
    name: str
    priority: int
    layout_mode: str               # "1-up", "3-up-1plus2", "3-up", "4-up", "3d", "1x2", "2x2"
    default_preset: Optional[str]  # chave em PRESETS_CLINICOS ou None (auto/DICOM)
    preset_3d: Optional[str]       # "anatomico", "angio", "dsa" ou None (sem 3D)
    sync_scroll: bool
    matcher: Callable[[Sequence[Dict[str, Any]], Dict[str, Any]], bool]


def _texto_clinico(meta: Dict[str, Any]) -> str:
    partes = [
        str(meta.get("Description", "") or ""),
        str(meta.get("SeriesDescription", "") or ""),
        str(meta.get("ProtocolName", "") or ""),
        str(meta.get("BodyPartExamined", "") or ""),
        str(meta.get("SeriesID", "") or ""),
        str(meta.get("Name", "") or ""),
    ]
    return " ".join(partes).upper()


def _modalidade(meta: Dict[str, Any]) -> str:
    return str(meta.get("Modality", "") or "").strip().upper()


def _contem_alguma(texto: str, palavras: Sequence[str]) -> bool:
    return any(p in texto for p in palavras)


DEFAULT_HANGING_PROTOCOLS: List[HangingProtocol] = [
    HangingProtocol(
        id="dsa_subtracao",
        name="DSA / Subtração Vascular Virtual (Ax, Sag, Cor + 3D)",
        priority=120,
        layout_mode="4-up",
        default_preset="angio_tc",
        preset_3d="angio",
        sync_scroll=False,
        matcher=lambda _all, active: bool(active.get("virtual")),
    ),
    HangingProtocol(
        id="angio_tc_4up",
        name="Angio-TC Vascular (Ax, Sag e Cor)",
        priority=100,
        layout_mode="3-up-1plus2",
        default_preset="angio_tc",
        preset_3d="anatomico",
        sync_scroll=False,
        matcher=lambda _all, active: (
            _modalidade(active) == "CT"
            and _contem_alguma(_texto_clinico(active), ("ANGIO", "CTA", "ARTERIAL", "WILLIS", "CAROTID", "AORTA"))
        ),
    ),
    HangingProtocol(
        id="tc_cranio_rotina_3up",
        name="TC Crânio Rotina (Ax, Sag e Cor)",
        priority=85,
        layout_mode="3-up-1plus2",
        default_preset="cerebro",
        preset_3d=None,
        sync_scroll=False,
        matcher=lambda _all, active: (
            _modalidade(active) == "CT"
            and _contem_alguma(_texto_clinico(active), ("CRANIO", "CRÂNIO", "HEAD", "BRAIN", "ENCEF", "CEREBR"))
            and not _contem_alguma(_texto_clinico(active), ("OSSO", "BONE", "OSSEO", "ÓSSEO", "BONY"))
        ),
    ),
    HangingProtocol(
        id="tc_torax_3up",
        name="TC Tórax / Pulmão (Ax, Sag e Cor)",
        priority=75,
        layout_mode="3-up-1plus2",
        default_preset="pulmao",
        preset_3d=None,
        sync_scroll=False,
        matcher=lambda _all, active: (
            _modalidade(active) == "CT"
            and _contem_alguma(_texto_clinico(active), ("TORAX", "TÓRAX", "CHEST", "PULM", "LUNG", "THORAX"))
        ),
    ),
    HangingProtocol(
        id="rm_multiparametrica_2x2",
        name="RM Multiparamétrica (Ax, Sag e Cor)",
        priority=70,
        layout_mode="3-up-1plus2",
        default_preset=None,
        preset_3d=None,
        sync_scroll=False,
        matcher=lambda all_series, active: (
            _modalidade(active) == "MR"
            and sum(1 for s in all_series if not str(s.get("SeriesID", "")).endswith("_SCOUT")) >= 2
        ),
    ),
    HangingProtocol(
        id="fallback_3up",
        name="Ax, Sag e Cor (Padrão)",
        priority=0,
        layout_mode="3-up-1plus2",
        default_preset=None,
        preset_3d=None,
        sync_scroll=False,
        matcher=lambda _all, _active: True,
    ),
]


class HangingProtocolEngine:
    """Seleciona o melhor Hanging Protocol e ordena séries para layouts comparativos."""

    def __init__(self, protocols: Optional[Sequence[HangingProtocol]] = None) -> None:
        self._protocols: List[HangingProtocol] = sorted(
            list(protocols) if protocols is not None else list(DEFAULT_HANGING_PROTOCOLS),
            key=lambda p: p.priority,
            reverse=True,
        )

    def select_protocol(
        self,
        all_series: Sequence[Dict[str, Any]],
        active_meta: Dict[str, Any],
    ) -> HangingProtocol:
        for proto in self._protocols:
            if proto.matcher(all_series, active_meta):
                return proto
        return self._protocols[-1]

    @staticmethod
    def select_series_for_multiview(
        all_series: Sequence[Dict[str, Any]],
        max_slots: int = 4,
    ) -> List[Dict[str, Any]]:
        """
        Para estudos multiparamétricos (ex.: RM 2x2), prioriza sequências diagnósticas
        chave (FLAIR, T2, DWI, ADC, T1) e evita colocar SCOUTs nos quadrantes principais.
        """
        candidatas = [
            s for s in all_series if not str(s.get("SeriesID", "")).endswith("_SCOUT")
        ]
        if not candidatas:
            candidatas = list(all_series)

        def _score(s: Dict[str, Any]) -> int:
            desc = str(s.get("Description", "")).upper()
            if "FLAIR" in desc:
                return 100
            if "DWI" in desc or "DIFUS" in desc or "B1000" in desc:
                return 95
            if "ADC" in desc:
                return 90
            if "T2" in desc:
                return 85
            if "T1" in desc:
                return 80
            return 50

        ordenadas = sorted(candidatas, key=_score, reverse=True)
        return ordenadas[:max_slots]
