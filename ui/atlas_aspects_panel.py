# -*- coding: utf-8 -*-
"""
Sub-widget interativo de prática do escore **ASPECTS** (`ui/atlas_aspects_panel.py`).
Integrado à aba `Leitura` quando a camada `ASPECTS` está ativa, em formato compacto.
"""
from __future__ import annotations

from typing import Dict, Optional

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from core.aspects_score import (
    ASPECTS_EDUCATIONAL_NOTE,
    ASPECTS_REGIONS,
    HEMISPHERE_LEFT,
    HEMISPHERE_RIGHT,
    AspectsScoreState,
)

_QSS_HEMI = (
    "QPushButton { background: #18202c; color: #b9c6d8; border: 1px solid #2a364a; "
    "border-radius: 4px; padding: 3px 6px; font-size: 10px; font-weight: 600; }"
    "QPushButton:hover { background: #222d3e; color: #ffffff; border-color: #3f526e; }"
    "QPushButton:checked { background: #0c3352; border: 1px solid #38bdf8; color: #ffffff; }"
)

_QSS_REGIAO = (
    "QPushButton { background: #161e2a; color: #cbd5e1; border: 1px solid #2b374a; "
    "border-radius: 4px; padding: 3px 2px; font-size: 10px; font-weight: 700; }"
    "QPushButton:hover { background: #232f42; border-color: #64748b; color: #ffffff; }"
    "QPushButton:checked { background: #7f1d1d; border: 1px solid #ef4444; color: #fee2e2; }"
)


class AtlasAspectsPanel(QFrame):
    """Painel compacto de pontuação interativa ASPECTS por hemisfério (10 -> 0)."""

    hemisphere_changed = pyqtSignal(str)
    region_toggled = pyqtSignal(str, bool)
    clear_requested = pyqtSignal()

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("atlas_aspects_panel")
        self.setStyleSheet(
            "QFrame#atlas_aspects_panel { background: #121824; border: 1px solid #222d3f; border-radius: 6px; }"
        )
        self.region_buttons: Dict[str, QPushButton] = {}
        self._construir_ui()

    def _construir_ui(self) -> None:
        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 6, 8, 6)
        lay.setSpacing(4)

        row_top = QHBoxLayout()
        row_top.setSpacing(6)
        self.lbl_aspects_score = QLabel("ASPECTS: 10/10", self)
        self.lbl_aspects_score.setStyleSheet(
            "background: #0f293d; color: #7dd3fc; border: 1px solid #0284c7; "
            "border-radius: 4px; padding: 2px 8px; font-size: 11px; font-weight: 700;"
        )
        self.btn_limpar_aspects = QPushButton("Limpar", self)
        self.btn_limpar_aspects.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_limpar_aspects.setFixedHeight(21)
        self.btn_limpar_aspects.setStyleSheet(
            "QPushButton { background: #1b2433; color: #cbd5e1; border: 1px solid #324055; "
            "border-radius: 4px; padding: 1px 8px; font-size: 10px; font-weight: 600; }"
            "QPushButton:hover { background: #2a374c; border-color: #38bdf8; color: #ffffff; }"
        )
        self.btn_limpar_aspects.clicked.connect(self.clear_requested.emit)
        row_top.addWidget(self.lbl_aspects_score)
        row_top.addStretch(1)
        row_top.addWidget(self.btn_limpar_aspects)
        lay.addLayout(row_top)

        row_hemi = QHBoxLayout()
        row_hemi.setSpacing(4)
        self._hemi_group = QButtonGroup(self)
        self._hemi_group.setExclusive(True)

        self.btn_hemi_direito = QPushButton("Hemisfério Direito", self)
        self.btn_hemi_direito.setCheckable(True)
        self.btn_hemi_direito.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_hemi_direito.setStyleSheet(_QSS_HEMI)
        self.btn_hemi_direito.clicked.connect(lambda: self.hemisphere_changed.emit(HEMISPHERE_RIGHT))

        self.btn_hemi_esquerdo = QPushButton("Hemisfério Esquerdo", self)
        self.btn_hemi_esquerdo.setCheckable(True)
        self.btn_hemi_esquerdo.setChecked(True)
        self.btn_hemi_esquerdo.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_hemi_esquerdo.setStyleSheet(_QSS_HEMI)
        self.btn_hemi_esquerdo.clicked.connect(lambda: self.hemisphere_changed.emit(HEMISPHERE_LEFT))

        self._hemi_group.addButton(self.btn_hemi_direito)
        self._hemi_group.addButton(self.btn_hemi_esquerdo)
        row_hemi.addWidget(self.btn_hemi_direito, 1)
        row_hemi.addWidget(self.btn_hemi_esquerdo, 1)
        lay.addLayout(row_hemi)

        grid = QGridLayout()
        grid.setSpacing(3)
        for idx, code in enumerate(ASPECTS_REGIONS):
            btn = QPushButton(code, self)
            btn.setCheckable(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setStyleSheet(_QSS_REGIAO)
            btn.toggled.connect(lambda checked, c=code: self.region_toggled.emit(c, checked))
            self.region_buttons[code] = btn
            grid.addWidget(btn, idx // 5, idx % 5)
        lay.addLayout(grid)

        self.lbl_aspects_resumo = QLabel("Nenhuma região marcada como acometida.", self)
        self.lbl_aspects_resumo.setWordWrap(True)
        self.lbl_aspects_resumo.setStyleSheet("color: #9cb0c9; font-size: 10px; border: none;")
        lay.addWidget(self.lbl_aspects_resumo)

        self.lbl_aspects_nota = QLabel(ASPECTS_EDUCATIONAL_NOTE, self)
        self.lbl_aspects_nota.setWordWrap(True)
        self.lbl_aspects_nota.setStyleSheet("color: #64748b; font-size: 9px; border: none;")
        lay.addWidget(self.lbl_aspects_nota)

    def sincronizar_estado(self, state: AspectsScoreState) -> None:
        """Sincroniza placar, hemisfério e botões das 10 regiões sem re-emitir sinais."""
        self.btn_hemi_direito.blockSignals(True)
        self.btn_hemi_esquerdo.blockSignals(True)
        self.btn_hemi_direito.setChecked(state.hemisphere == HEMISPHERE_RIGHT)
        self.btn_hemi_esquerdo.setChecked(state.hemisphere == HEMISPHERE_LEFT)
        self.btn_hemi_direito.blockSignals(False)
        self.btn_hemi_esquerdo.blockSignals(False)

        for code, btn in self.region_buttons.items():
            btn.blockSignals(True)
            btn.setChecked(state.is_affected(code))
            btn.blockSignals(False)

        score = state.score
        self.lbl_aspects_score.setText(state.score_text)
        if score >= 8:
            fg, bg, bd = ("#7dd3fc", "#0f293d", "#0284c7")
        elif score >= 6:
            fg, bg, bd = ("#fde68a", "#3b2a10", "#d97706")
        else:
            fg, bg, bd = ("#fecaca", "#45141a", "#ef4444")
        self.lbl_aspects_score.setStyleSheet(
            f"background: {bg}; color: {fg}; border: 1px solid {bd}; "
            "border-radius: 4px; padding: 2px 8px; font-size: 11px; font-weight: 700;"
        )
        self.lbl_aspects_resumo.setText(state.summary_text())
