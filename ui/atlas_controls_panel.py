# -*- coding: utf-8 -*-
"""
Sub-widget de controles de alinhamento, visualização (`Preenchido`/`Contorno`, `Isolar selecionada`),
transparência e expansor compacto `Ajuste fino manual ▾` do Atlas Educativo (`ui/atlas_controls_panel.py`).
"""
from __future__ import annotations

from typing import Optional

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QButtonGroup,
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

_QSS_TOGGLE_CTRL = (
    "QPushButton { background: #1a2230; color: #b9c6d8; border: 1px solid #2d3a4f; "
    "border-radius: 4px; padding: 3px 6px; font-size: 10px; font-weight: 600; }"
    "QPushButton:hover { background: #232e40; border-color: #3f526e; color: #ffffff; }"
    "QPushButton:checked { background: #0c3b5e; border: 1px solid #38bdf8; color: #ffffff; }"
)


class AtlasControlsPanel(QFrame):
    """Painel compacto de alinhamento, modo Contorno/Preenchido, isolamento e ajuste fino recolhível."""

    alignment_mode_changed = pyqtSignal(str)
    cancel_registration_requested = pyqtSignal()
    display_mode_changed = pyqtSignal(str)
    isolate_toggled = pyqtSignal(bool)
    opacity_changed = pyqtSignal(float)
    offsets_changed = pyqtSignal(float, float, float)  # ap, si, rl
    realign_requested = pyqtSignal()

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setStyleSheet("QFrame { background: #131822; border: 1px solid #242d3b; border-radius: 6px; }")
        self._construir_ui()

    def _construir_ui(self) -> None:
        ctrl_lay = QVBoxLayout(self)
        ctrl_lay.setContentsMargins(8, 6, 8, 6)
        ctrl_lay.setSpacing(5)

        lbl_alin = QLabel("ALINHAMENTO ANATÔMICO", self)
        lbl_alin.setStyleSheet("color: #7d8da6; font-size: 9px; font-weight: 700; border: none;")
        ctrl_lay.addWidget(lbl_alin)

        self.combo_alinhamento = QComboBox(self)
        self.combo_alinhamento.addItem("Alta Precisão (Elástico B-Spline)", ALIGNMENT_MODE_ELASTIC)
        self.combo_alinhamento.addItem("Registro Anatômico (Rígido + Afim)", ALIGNMENT_MODE_ANATOMICAL)
        self.combo_alinhamento.addItem("Aproximação Rápida (Instantâneo)", ALIGNMENT_MODE_FAST)
        self.combo_alinhamento.setCurrentIndex(1)
        self.combo_alinhamento.setToolTip(
            "Alta Precisão (Elástico B-Spline): refina sulcos/ventrículos e recorta sobre a cavidade intracraniana.\n"
            "Registro Anatômico (Rígido + Afim): alinha rotação, inclinação e escala rapidamente (~1,5–3 s).\n"
            "Aproximação Rápida: encaixe instantâneo pela caixa craniana."
        )
        self.combo_alinhamento.setStyleSheet(
            "QComboBox { background: #1a2230; color: #e4ebf5; border: 1px solid #303d52; "
            "border-radius: 4px; padding: 3px 6px; font-size: 10px; font-weight: 600; }"
        )
        self.combo_alinhamento.currentIndexChanged.connect(self._on_modo_alinhamento_changed)
        ctrl_lay.addWidget(self.combo_alinhamento)

        self.reg_status_box = QFrame(self)
        self.reg_status_box.setStyleSheet("QFrame { background: transparent; border: none; }")
        reg_lay = QVBoxLayout(self.reg_status_box)
        reg_lay.setContentsMargins(0, 1, 0, 1)
        reg_lay.setSpacing(3)

        row_st = QHBoxLayout()
        row_st.setSpacing(5)
        self.lbl_reg_status = QLabel("Pronto para alinhar ao exame ativo", self.reg_status_box)
        self.lbl_reg_status.setWordWrap(True)
        self.lbl_reg_status.setStyleSheet("color: #93c5fd; font-size: 10px; border: none;")
        self.btn_cancelar_reg = QPushButton("Cancelar", self.reg_status_box)
        self.btn_cancelar_reg.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_cancelar_reg.setFixedHeight(20)
        self.btn_cancelar_reg.setStyleSheet(
            "QPushButton { background: #3b1c24; color: #fecaca; border: 1px solid #ef4444; "
            "border-radius: 4px; padding: 1px 7px; font-size: 10px; font-weight: 600; }"
            "QPushButton:hover { background: #5a2230; color: #ffffff; }"
        )
        self.btn_cancelar_reg.clicked.connect(self.cancel_registration_requested.emit)
        self.btn_cancelar_reg.hide()
        row_st.addWidget(self.lbl_reg_status, 1)
        row_st.addWidget(self.btn_cancelar_reg)
        reg_lay.addLayout(row_st)

        self.progress_reg = QProgressBar(self.reg_status_box)
        self.progress_reg.setRange(0, 100)
        self.progress_reg.setValue(0)
        self.progress_reg.setTextVisible(False)
        self.progress_reg.setFixedHeight(6)
        self.progress_reg.setStyleSheet(
            "QProgressBar { background: #1c2432; border: 1px solid #2b374b; border-radius: 3px; }"
            "QProgressBar::chunk { background: #00a8ff; border-radius: 2px; }"
        )
        self.progress_reg.hide()
        reg_lay.addWidget(self.progress_reg)
        ctrl_lay.addWidget(self.reg_status_box)

        # Seletor Preenchido vs Contorno + Toggle Isolar selecionada
        row_vis = QHBoxLayout()
        row_vis.setSpacing(4)
        self._vis_group = QButtonGroup(self)
        self._vis_group.setExclusive(True)

        self.btn_modo_preenchido = QPushButton("Preenchido", self)
        self.btn_modo_preenchido.setCheckable(True)
        self.btn_modo_preenchido.setChecked(True)
        self.btn_modo_preenchido.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_modo_preenchido.setStyleSheet(_QSS_TOGGLE_CTRL)
        self.btn_modo_preenchido.clicked.connect(lambda: self.display_mode_changed.emit(DISPLAY_MODE_FILLED))

        self.btn_modo_contorno = QPushButton("Contorno", self)
        self.btn_modo_contorno.setCheckable(True)
        self.btn_modo_contorno.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_modo_contorno.setToolTip("Exibe apenas contornos finos sem cobrir sinais precoces no parênquima")
        self.btn_modo_contorno.setStyleSheet(_QSS_TOGGLE_CTRL)
        self.btn_modo_contorno.clicked.connect(lambda: self.display_mode_changed.emit(DISPLAY_MODE_CONTOUR))

        self._vis_group.addButton(self.btn_modo_preenchido)
        self._vis_group.addButton(self.btn_modo_contorno)

        self.btn_isolar_selecionada = QPushButton("Isolar selecionada", self)
        self.btn_isolar_selecionada.setCheckable(True)
        self.btn_isolar_selecionada.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_isolar_selecionada.setToolTip("Oculta as demais estruturas da camada quando uma estrutura está selecionada")
        self.btn_isolar_selecionada.setStyleSheet(_QSS_TOGGLE_CTRL)
        self.btn_isolar_selecionada.toggled.connect(self.isolate_toggled.emit)

        row_vis.addWidget(self.btn_modo_preenchido)
        row_vis.addWidget(self.btn_modo_contorno)
        row_vis.addWidget(self.btn_isolar_selecionada, 1)
        ctrl_lay.addLayout(row_vis)

        row_op = QHBoxLayout()
        lbl_op_t = QLabel("Transparência:", self)
        lbl_op_t.setStyleSheet("color: #b4c0d2; font-size: 11px; border: none;")
        self.lbl_opacidade_val = QLabel("42%", self)
        self.lbl_opacidade_val.setStyleSheet("color: #7cc7ff; font-size: 11px; font-weight: 700; border: none;")
        row_op.addWidget(lbl_op_t)
        row_op.addStretch(1)
        row_op.addWidget(self.lbl_opacidade_val)
        ctrl_lay.addLayout(row_op)

        self.slider_opacidade = QSlider(Qt.Orientation.Horizontal, self)
        self.slider_opacidade.setRange(0, 85)
        self.slider_opacidade.setValue(42)
        self.slider_opacidade.valueChanged.connect(self._on_slider_opacidade)
        ctrl_lay.addWidget(self.slider_opacidade)

        # Expansor compacto para Ajuste Fino Manual (inicia recolhido)
        row_exp = QHBoxLayout()
        row_exp.setSpacing(4)
        self.btn_ajuste_fino = QPushButton("Ajuste fino manual ▾", self)
        self.btn_ajuste_fino.setCheckable(True)
        self.btn_ajuste_fino.setChecked(False)
        self.btn_ajuste_fino.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_ajuste_fino.setStyleSheet(
            "QPushButton { background: transparent; color: #8fa6c6; border: none; "
            "text-align: left; padding: 1px 0px; font-size: 10px; font-weight: 700; }"
            "QPushButton:hover { color: #dbeafe; }"
        )
        self.btn_ajuste_fino.toggled.connect(self._on_ajuste_fino_toggled)

        self.lbl_offset_indicador = QLabel("offset ativo", self)
        self.lbl_offset_indicador.setStyleSheet(
            "background: rgba(245, 158, 11, 35); color: #fbbf24; border: 1px solid #d97706; "
            "border-radius: 4px; padding: 0px 5px; font-size: 9px; font-weight: 700;"
        )
        self.lbl_offset_indicador.hide()
        row_exp.addWidget(self.btn_ajuste_fino)
        row_exp.addStretch(1)
        row_exp.addWidget(self.lbl_offset_indicador)
        ctrl_lay.addLayout(row_exp)

        self.box_ajuste_fino = QFrame(self)
        self.box_ajuste_fino.setStyleSheet("QFrame { background: transparent; border: none; }")
        row_nudge = QHBoxLayout(self.box_ajuste_fino)
        row_nudge.setContentsMargins(0, 2, 0, 0)
        row_nudge.setSpacing(3)
        self.spin_ap = self._criar_spin_nudge("AP ", self.box_ajuste_fino)
        self.spin_si = self._criar_spin_nudge("SI ", self.box_ajuste_fino)
        self.spin_rl = self._criar_spin_nudge("RL ", self.box_ajuste_fino)
        self.btn_realinhar = QToolButton(self.box_ajuste_fino)
        self.btn_realinhar.setText("↺")
        self.btn_realinhar.setToolTip("Recalcular alinhamento e zerar ajuste manual (AP/SI/RL)")
        self.btn_realinhar.setFixedSize(22, 22)
        self.btn_realinhar.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_realinhar.clicked.connect(self._on_realign_clicked)
        row_nudge.addWidget(self.spin_ap, 1)
        row_nudge.addWidget(self.spin_si, 1)
        row_nudge.addWidget(self.spin_rl, 1)
        row_nudge.addWidget(self.btn_realinhar)
        self.box_ajuste_fino.hide()
        ctrl_lay.addWidget(self.box_ajuste_fino)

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

    def _on_ajuste_fino_toggled(self, expandido: bool) -> None:
        self.box_ajuste_fino.setVisible(bool(expandido))
        self.btn_ajuste_fino.setText("Ajuste fino manual ▴" if expandido else "Ajuste fino manual ▾")

    def _on_spin_offset_changed(self, _v: float) -> None:
        ap = float(self.spin_ap.value())
        si = float(self.spin_si.value())
        rl = float(self.spin_rl.value())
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
        alvo = self.btn_modo_contorno if modo == DISPLAY_MODE_CONTOUR else self.btn_modo_preenchido
        if not emitir:
            self.btn_modo_preenchido.blockSignals(True)
            self.btn_modo_contorno.blockSignals(True)
        alvo.setChecked(True)
        if not emitir:
            self.btn_modo_preenchido.blockSignals(False)
            self.btn_modo_contorno.blockSignals(False)
        else:
            self.display_mode_changed.emit(modo)

    def atualizar_status_registro(self, mensagem: str, *, em_andamento: bool = False, progresso: int = 0) -> None:
        self.lbl_reg_status.setText(mensagem)
        self.progress_reg.setValue(max(0, min(100, int(progresso))))
        self.progress_reg.setVisible(em_andamento)
        self.btn_cancelar_reg.setVisible(em_andamento)

    def _on_realign_clicked(self) -> None:
        for sp in (self.spin_ap, self.spin_si, self.spin_rl):
            sp.blockSignals(True)
            sp.setValue(0.0)
            sp.blockSignals(False)
        self.atualizar_indicador_offset(0.0, 0.0, 0.0)
        self.realign_requested.emit()
