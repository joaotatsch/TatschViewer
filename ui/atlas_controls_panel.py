# -*- coding: utf-8 -*-
"""
Faixa rápida de 1 linha (`Olho`, `Contorno`, `Isolar`, `⚙ Ajustes ▾`), barra de progresso
inline (apenas durante o registro) e gaveta recolhível `Ajustes` (`ui/atlas_controls_panel.py`).
"""
from __future__ import annotations

from typing import Optional

from PyQt6.QtCore import QSize, Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QComboBox,
    QDoubleSpinBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QSlider,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from core.atlas_catalog import DISPLAY_MODE_CONTOUR, DISPLAY_MODE_FILLED
from ui.toolbar_icons import obter_icone_toolbar

ALIGNMENT_MODE_ELASTIC = "elastic"
ALIGNMENT_MODE_ANATOMICAL = "anatomical"
ALIGNMENT_MODE_FAST = "fast"

_QSS_SPIN_ATLAS = (
    "QDoubleSpinBox { background-color: #1a2230; color: #e4ebf5; border: 1px solid #303d52; "
    "border-radius: 4px; padding: 1px 14px 1px 4px; font-size: 10px; font-weight: 600; }"
    "QDoubleSpinBox:focus { border-color: #00a8ff; }"
    "QDoubleSpinBox::up-button, QDoubleSpinBox::down-button { "
    "background-color: #232d3f; border-left: 1px solid #303d52; width: 13px; }"
    "QDoubleSpinBox::up-button:hover, QDoubleSpinBox::down-button:hover { background-color: #2f3d56; }"
)

_QSS_QUICK_BTN = (
    "QPushButton { background: #161d29; color: #b9c6d8; border: 1px solid #283345; "
    "border-radius: 5px; padding: 3px 7px; font-size: 10px; font-weight: 600; min-height: 22px; }"
    "QPushButton:hover { background: #202a3b; border-color: #3f526e; color: #ffffff; }"
    "QPushButton:checked { background: #0c3b5e; border: 1px solid #38bdf8; color: #ffffff; }"
)


class AtlasControlsPanel(QWidget):
    """Controles minimalistas: barra rápida de 1 linha + gaveta recolhível `⚙ Ajustes ▾`."""

    overlay_visibility_toggled = pyqtSignal(bool)
    display_mode_changed = pyqtSignal(str)
    isolate_toggled = pyqtSignal(bool)
    alignment_mode_changed = pyqtSignal(str)
    cancel_registration_requested = pyqtSignal()
    opacity_changed = pyqtSignal(float)
    offsets_changed = pyqtSignal(float, float, float)  # ap, si, rl
    realign_requested = pyqtSignal()

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._construir_ui()

    def _construir_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(4)

        # Faixa rápida de 1 linha
        row_quick = QHBoxLayout()
        row_quick.setSpacing(4)

        self.btn_olho_overlay = QToolButton(self)
        self.btn_olho_overlay.setObjectName("btn_olho_atlas_overlay")
        self.btn_olho_overlay.setCheckable(True)
        self.btn_olho_overlay.setChecked(True)
        self.btn_olho_overlay.setIcon(obter_icone_toolbar("eye"))
        self.btn_olho_overlay.setIconSize(QSize(16, 16))
        self.btn_olho_overlay.setFixedSize(28, 24)
        self.btn_olho_overlay.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_olho_overlay.setToolTip("Mostrar / ocultar overlay do Atlas (atalho A ou segure Espaço)")
        self.btn_olho_overlay.setStyleSheet(
            "QToolButton { background: #161d29; border: 1px solid #283345; border-radius: 5px; }"
            "QToolButton:hover { background: #202a3b; border-color: #38bdf8; }"
            "QToolButton:checked { background: #0c3b5e; border-color: #38bdf8; }"
        )
        self.btn_olho_overlay.toggled.connect(self._on_olho_toggled)

        self.btn_modo_contorno = QPushButton("Contorno", self)
        self.btn_modo_contorno.setCheckable(True)
        self.btn_modo_contorno.setChecked(False)
        self.btn_modo_contorno.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_modo_contorno.setToolTip("Alterna overlay Preenchido / apenas Contorno")
        self.btn_modo_contorno.setStyleSheet(_QSS_QUICK_BTN)
        self.btn_modo_contorno.toggled.connect(self._on_contorno_toggled)

        self.btn_isolar_selecionada = QPushButton("Isolar", self)
        self.btn_isolar_selecionada.setCheckable(True)
        self.btn_isolar_selecionada.setChecked(False)
        self.btn_isolar_selecionada.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_isolar_selecionada.setToolTip("Isola apenas a estrutura selecionada ocultando as demais")
        self.btn_isolar_selecionada.setStyleSheet(_QSS_QUICK_BTN)
        self.btn_isolar_selecionada.toggled.connect(self.isolate_toggled.emit)

        self.btn_ajustes = QPushButton("⚙ Ajustes ▾", self)
        self.btn_ajustes.setCheckable(True)
        self.btn_ajustes.setChecked(False)
        self.btn_ajustes.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_ajustes.setToolTip("Abrir ajustes de alinhamento, transparência e deslocamento manual")
        self.btn_ajustes.setStyleSheet(_QSS_QUICK_BTN)
        self.btn_ajustes.toggled.connect(self._on_ajustes_toggled)

        row_quick.addWidget(self.btn_olho_overlay)
        row_quick.addWidget(self.btn_modo_contorno, 1)
        row_quick.addWidget(self.btn_isolar_selecionada, 1)
        row_quick.addWidget(self.btn_ajustes, 1)
        root.addLayout(row_quick)

        # Barra inline de progresso (visível somente enquanto registro estiver em andamento)
        self.reg_inline_bar = QFrame(self)
        self.reg_inline_bar.setStyleSheet(
            "QFrame { background: #121822; border: 1px solid #223044; border-radius: 5px; }"
        )
        reg_lay = QVBoxLayout(self.reg_inline_bar)
        reg_lay.setContentsMargins(7, 4, 7, 5)
        reg_lay.setSpacing(3)

        row_st = QHBoxLayout()
        row_st.setSpacing(5)
        self.lbl_reg_inline = QLabel("Registrando...", self.reg_inline_bar)
        self.lbl_reg_inline.setWordWrap(True)
        self.lbl_reg_inline.setStyleSheet("color: #93c5fd; font-size: 10px; border: none;")
        self.btn_cancelar_reg = QPushButton("Cancelar", self.reg_inline_bar)
        self.btn_cancelar_reg.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_cancelar_reg.setFixedHeight(20)
        self.btn_cancelar_reg.setStyleSheet(
            "QPushButton { background: #3b1c24; color: #fecaca; border: 1px solid #ef4444; "
            "border-radius: 4px; padding: 1px 7px; font-size: 10px; font-weight: 600; }"
            "QPushButton:hover { background: #5a2230; color: #ffffff; }"
        )
        self.btn_cancelar_reg.clicked.connect(self.cancel_registration_requested.emit)
        row_st.addWidget(self.lbl_reg_inline, 1)
        row_st.addWidget(self.btn_cancelar_reg)
        reg_lay.addLayout(row_st)

        self.progress_reg = QProgressBar(self.reg_inline_bar)
        self.progress_reg.setRange(0, 100)
        self.progress_reg.setValue(0)
        self.progress_reg.setTextVisible(False)
        self.progress_reg.setFixedHeight(5)
        self.progress_reg.setStyleSheet(
            "QProgressBar { background: #1c2432; border: 1px solid #2b374b; border-radius: 2px; }"
            "QProgressBar::chunk { background: #00a8ff; border-radius: 2px; }"
        )
        self.progress_reg.hide()
        self.btn_cancelar_reg.hide()
        reg_lay.addWidget(self.progress_reg)
        self.reg_inline_bar.hide()
        root.addWidget(self.reg_inline_bar)

        # Gaveta recolhida por padrão (`⚙ Ajustes ▾`)
        self.drawer_ajustes = QFrame(self)
        self.drawer_ajustes.setStyleSheet(
            "QFrame { background: #121822; border: 1px solid #222c3c; border-radius: 6px; }"
        )
        drw = QVBoxLayout(self.drawer_ajustes)
        drw.setContentsMargins(8, 6, 8, 7)
        drw.setSpacing(5)

        lbl_alin = QLabel("ALINHAMENTO ANATÔMICO", self.drawer_ajustes)
        lbl_alin.setStyleSheet("color: #7d8da6; font-size: 9px; font-weight: 700; border: none;")
        drw.addWidget(lbl_alin)

        self.combo_alinhamento = QComboBox(self.drawer_ajustes)
        self.combo_alinhamento.addItem("Alta Precisão (Elástico B-Spline)", ALIGNMENT_MODE_ELASTIC)
        self.combo_alinhamento.addItem("Registro Anatômico (Rígido + Afim)", ALIGNMENT_MODE_ANATOMICAL)
        self.combo_alinhamento.addItem("Aproximação Rápida (Instantâneo)", ALIGNMENT_MODE_FAST)
        self.combo_alinhamento.setCurrentIndex(1)
        self.combo_alinhamento.setStyleSheet(
            "QComboBox { background: #1a2230; color: #e4ebf5; border: 1px solid #303d52; "
            "border-radius: 4px; padding: 3px 6px; font-size: 10px; font-weight: 600; }"
        )
        self.combo_alinhamento.currentIndexChanged.connect(self._on_modo_alinhamento_changed)
        drw.addWidget(self.combo_alinhamento)

        self.lbl_reg_status = QLabel("Pronto para alinhar ao exame ativo", self.drawer_ajustes)
        self.lbl_reg_status.setWordWrap(True)
        self.lbl_reg_status.setStyleSheet("color: #93c5fd; font-size: 10px; border: none;")
        drw.addWidget(self.lbl_reg_status)

        row_op = QHBoxLayout()
        lbl_op_t = QLabel("Transparência:", self.drawer_ajustes)
        lbl_op_t.setStyleSheet("color: #b4c0d2; font-size: 11px; border: none;")
        self.lbl_opacidade_val = QLabel("42%", self.drawer_ajustes)
        self.lbl_opacidade_val.setStyleSheet("color: #7cc7ff; font-size: 11px; font-weight: 700; border: none;")
        row_op.addWidget(lbl_op_t)
        row_op.addStretch(1)
        row_op.addWidget(self.lbl_opacidade_val)
        drw.addLayout(row_op)

        self.slider_opacidade = QSlider(Qt.Orientation.Horizontal, self.drawer_ajustes)
        self.slider_opacidade.setRange(0, 85)
        self.slider_opacidade.setValue(42)
        self.slider_opacidade.valueChanged.connect(self._on_slider_opacidade)
        drw.addWidget(self.slider_opacidade)

        row_lbl_off = QHBoxLayout()
        lbl_off = QLabel("AJUSTE FINO MANUAL (MM)", self.drawer_ajustes)
        lbl_off.setStyleSheet("color: #7d8da6; font-size: 9px; font-weight: 700; border: none;")
        self.lbl_offset_indicador = QLabel("offset ativo", self.drawer_ajustes)
        self.lbl_offset_indicador.setStyleSheet(
            "background: rgba(245, 158, 11, 35); color: #fbbf24; border: 1px solid #d97706; "
            "border-radius: 4px; padding: 0px 5px; font-size: 9px; font-weight: 700;"
        )
        self.lbl_offset_indicador.hide()
        row_lbl_off.addWidget(lbl_off)
        row_lbl_off.addStretch(1)
        row_lbl_off.addWidget(self.lbl_offset_indicador)
        drw.addLayout(row_lbl_off)

        row_nudge = QHBoxLayout()
        row_nudge.setSpacing(3)
        self.spin_ap = self._criar_spin_nudge("AP ", self.drawer_ajustes)
        self.spin_si = self._criar_spin_nudge("SI ", self.drawer_ajustes)
        self.spin_rl = self._criar_spin_nudge("RL ", self.drawer_ajustes)
        self.btn_realinhar = QToolButton(self.drawer_ajustes)
        self.btn_realinhar.setText("↺")
        self.btn_realinhar.setToolTip("Recalcular alinhamento e zerar ajuste manual (AP/SI/RL)")
        self.btn_realinhar.setFixedSize(22, 22)
        self.btn_realinhar.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_realinhar.clicked.connect(self._on_realign_clicked)
        row_nudge.addWidget(self.spin_ap, 1)
        row_nudge.addWidget(self.spin_si, 1)
        row_nudge.addWidget(self.spin_rl, 1)
        row_nudge.addWidget(self.btn_realinhar)
        drw.addLayout(row_nudge)

        self.drawer_ajustes.hide()
        root.addWidget(self.drawer_ajustes)

        # Aliases de compatibilidade
        self.btn_ajuste_fino = self.btn_ajustes
        self.box_ajuste_fino = self.drawer_ajustes

    def _criar_spin_nudge(self, prefixo: str, parent: QWidget) -> QDoubleSpinBox:
        sp = QDoubleSpinBox(parent)
        sp.setRange(-35.0, 35.0)
        sp.setSingleStep(2.0)
        sp.setDecimals(0)
        sp.setPrefix(prefixo)
        sp.setSuffix("mm")
        sp.setFixedHeight(22)
        sp.setStyleSheet(_QSS_SPIN_ATLAS)
        sp.valueChanged.connect(self._on_spin_offset_changed)
        return sp

    def _on_olho_toggled(self, visivel: bool) -> None:
        self.btn_olho_overlay.setIcon(obter_icone_toolbar("eye" if visivel else "eye_off"))
        self.overlay_visibility_toggled.emit(bool(visivel))

    def _on_contorno_toggled(self, contorno: bool) -> None:
        self.display_mode_changed.emit(DISPLAY_MODE_CONTOUR if contorno else DISPLAY_MODE_FILLED)

    def _on_ajustes_toggled(self, expandido: bool) -> None:
        self.drawer_ajustes.setVisible(bool(expandido))
        self.btn_ajustes.setText("⚙ Ajustes ▴" if expandido else "⚙ Ajustes ▾")

    def definir_visibilidade_overlay_ui(self, visivel: bool) -> None:
        self.btn_olho_overlay.blockSignals(True)
        self.btn_olho_overlay.setChecked(bool(visivel))
        self.btn_olho_overlay.setIcon(obter_icone_toolbar("eye" if visivel else "eye_off"))
        self.btn_olho_overlay.blockSignals(False)

    def _on_spin_offset_changed(self, _v: float) -> None:
        ap, si, rl = float(self.spin_ap.value()), float(self.spin_si.value()), float(self.spin_rl.value())
        self.atualizar_indicador_offset(ap, si, rl)
        self.offsets_changed.emit(ap, si, rl)

    def atualizar_indicador_offset(self, ap: float, si: float, rl: float) -> None:
        ativo = any(abs(v) > 1e-3 for v in (ap, si, rl))
        self.lbl_offset_indicador.setVisible(ativo)
        if ativo:
            self.lbl_offset_indicador.setToolTip(f"Deslocamento manual ativo: AP {ap:+.0f} / SI {si:+.0f} / RL {rl:+.0f} mm")

    def _on_slider_opacidade(self, valor: int) -> None:
        self.lbl_opacidade_val.setText(f"{valor}%")
        self.opacity_changed.emit(float(valor) / 100.0)

    def _on_modo_alinhamento_changed(self, idx: int) -> None:
        modo = str(self.combo_alinhamento.itemData(idx) or ALIGNMENT_MODE_ANATOMICAL)
        self.alignment_mode_changed.emit(modo)

    def definir_modo_alinhamento(self, modo: str, *, emitir: bool = False) -> None:
        idx = self.combo_alinhamento.findData(modo)
        if idx < 0:
            return
        if not emitir:
            self.combo_alinhamento.blockSignals(True)
        self.combo_alinhamento.setCurrentIndex(idx)
        if not emitir:
            self.combo_alinhamento.blockSignals(False)

    def definir_modo_exibicao(self, modo: str, *, emitir: bool = False) -> None:
        eh_contorno = modo == DISPLAY_MODE_CONTOUR
        if not emitir:
            self.btn_modo_contorno.blockSignals(True)
        self.btn_modo_contorno.setChecked(eh_contorno)
        if not emitir:
            self.btn_modo_contorno.blockSignals(False)
        else:
            self.display_mode_changed.emit(DISPLAY_MODE_CONTOUR if eh_contorno else DISPLAY_MODE_FILLED)

    def atualizar_status_registro(self, mensagem: str, *, em_andamento: bool = False, progresso: int = 0) -> None:
        self.lbl_reg_status.setText(mensagem)
        self.lbl_reg_inline.setText(mensagem)
        self.progress_reg.setValue(max(0, min(100, int(progresso))))
        self.progress_reg.setVisible(em_andamento)
        self.btn_cancelar_reg.setVisible(em_andamento)
        self.reg_inline_bar.setVisible(em_andamento)

    def _on_realign_clicked(self) -> None:
        for sp in (self.spin_ap, self.spin_si, self.spin_rl):
            sp.blockSignals(True)
            sp.setValue(0.0)
            sp.blockSignals(False)
        self.atualizar_indicador_offset(0.0, 0.0, 0.0)
        self.realign_requested.emit()
