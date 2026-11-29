# -*- coding: utf-8 -*-
"""
Lógica pura de avaliação interativa do escore **ASPECTS** (`core/aspects_score.py`).
Zero dependências de Qt, VTK ou NumPy.
"""
from __future__ import annotations

from typing import Dict, FrozenSet, Iterable, Optional, Set, Tuple

ASPECTS_REGIONS: Tuple[str, ...] = ("C", "L", "IC", "I", "M1", "M2", "M3", "M4", "M5", "M6")

ASPECTS_CODE_TO_LABEL_ID: Dict[str, int] = {code: idx + 1 for idx, code in enumerate(ASPECTS_REGIONS)}
ASPECTS_LABEL_ID_TO_CODE: Dict[int, str] = {idx + 1: code for idx, code in enumerate(ASPECTS_REGIONS)}

HEMISPHERE_LEFT: str = "left"
HEMISPHERE_RIGHT: str = "right"

ASPECTS_EDUCATIONAL_NOTE: str = (
    "Uso exclusivamente educacional — não substitui avaliação radiológica clínica."
)


def normalizar_hemisferio_aspects(hemisphere: str) -> str:
    val = str(hemisphere or "").strip().lower()
    if val in (HEMISPHERE_RIGHT, "direito", "d", "right", "r"):
        return HEMISPHERE_RIGHT
    return HEMISPHERE_LEFT


class AspectsScoreState:
    """Mantém hemisfério selecionado e regiões marcadas como acometidas (10 -> 0)."""

    def __init__(self, hemisphere: str = HEMISPHERE_LEFT) -> None:
        self._hemisphere: str = normalizar_hemisferio_aspects(hemisphere)
        self._affected_by_hemi: Dict[str, Set[str]] = {
            HEMISPHERE_LEFT: set(),
            HEMISPHERE_RIGHT: set(),
        }

    @property
    def hemisphere(self) -> str:
        return self._hemisphere

    @property
    def hemisphere_label(self) -> str:
        return "Hemisfério Direito" if self._hemisphere == HEMISPHERE_RIGHT else "Hemisfério Esquerdo"

    @property
    def hemisphere_sign(self) -> float:
        return 1.0 if self._hemisphere == HEMISPHERE_RIGHT else -1.0

    @property
    def affected_regions(self) -> FrozenSet[str]:
        return frozenset(self._affected_by_hemi[self._hemisphere])

    @property
    def affected_label_ids(self) -> FrozenSet[int]:
        return frozenset(
            ASPECTS_CODE_TO_LABEL_ID[c]
            for c in self._affected_by_hemi[self._hemisphere]
            if c in ASPECTS_CODE_TO_LABEL_ID
        )

    @property
    def score(self) -> int:
        return max(0, 10 - len(self._affected_by_hemi[self._hemisphere]))

    @property
    def score_text(self) -> str:
        return f"ASPECTS: {self.score}/10"

    def is_affected(self, code: str) -> bool:
        return str(code).upper() in self._affected_by_hemi[self._hemisphere]

    def set_hemisphere(self, hemisphere: str) -> str:
        self._hemisphere = normalizar_hemisferio_aspects(hemisphere)
        return self._hemisphere

    def set_region_affected(self, code: str, affected: bool) -> int:
        norm = str(code or "").strip().upper()
        if norm not in ASPECTS_CODE_TO_LABEL_ID:
            return self.score
        alvo = self._affected_by_hemi[self._hemisphere]
        if affected:
            alvo.add(norm)
        else:
            alvo.discard(norm)
        return self.score

    def toggle_region(self, code: str) -> Tuple[bool, int]:
        norm = str(code or "").strip().upper()
        if norm not in ASPECTS_CODE_TO_LABEL_ID:
            return False, self.score
        alvo = self._affected_by_hemi[self._hemisphere]
        if norm in alvo:
            alvo.discard(norm)
            return False, self.score
        alvo.add(norm)
        return True, self.score

    def toggle_label_id(self, label_id: int) -> Tuple[Optional[str], bool, int]:
        code = ASPECTS_LABEL_ID_TO_CODE.get(int(label_id))
        if code is None:
            return None, False, self.score
        marcado, novo_score = self.toggle_region(code)
        return code, marcado, novo_score

    def set_affected_regions(self, codes: Iterable[str]) -> int:
        alvo = self._affected_by_hemi[self._hemisphere]
        alvo.clear()
        for c in codes:
            norm = str(c or "").strip().upper()
            if norm in ASPECTS_CODE_TO_LABEL_ID:
                alvo.add(norm)
        return self.score

    def clear(self) -> int:
        self._affected_by_hemi[self._hemisphere].clear()
        return self.score

    def clear_all(self) -> int:
        self._affected_by_hemi[HEMISPHERE_LEFT].clear()
        self._affected_by_hemi[HEMISPHERE_RIGHT].clear()
        return self.score

    def summary_text(self) -> str:
        marcadas = [c for c in ASPECTS_REGIONS if c in self._affected_by_hemi[self._hemisphere]]
        if not marcadas:
            return "Nenhuma região marcada como acometida."
        return "Acometidas (-1 cada): " + ", ".join(marcadas)
