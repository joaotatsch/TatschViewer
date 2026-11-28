# -*- coding: utf-8 -*-
"""
Barras / Pílulas Contextuais Flutuantes (estilo OHIF / 3D Slicer).

Exibe controles secundários apenas quando o modo clínico correspondente está ativo:
- Pílula MIP/Projeção: seletor MIP/MinIP/Avg/Normal + Espessura (mm).
- Pílula Dissecção 3D: Cubo, Bisturi, Cortar Dentro, Cortar Fora, Reset, Fechar.
- Banner Semente Vascular: aviso não-bloqueante ("Esc para cancelar") substituindo QMessageBox.
"""
from __future__ import annotations

from typing import Optional

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSlider,
    QSpinBox,
    QWidget,
)

from traducoes import tr
from ui.textos_e_estilos import QSS_PILULA_CONTEXTUAL


class BarraContextualFlutuante(QFrame):
    """Widget flutuante ancorado no topo central da área de viewports."""

    sinal_projecao_alterada = pyqtSignal(str)
    sinal_espessura_alterada = pyqtSignal(int)
    sinal_cubo_toggled = pyqtSignal(bool)
    sinal_cubo_aplicar = pyqtSignal()
    sinal_cubo_reset = pyqtSignal()
    sinal_bisturi_toggled = pyqtSignal(bool)
    sinal_bisturi_cortar = pyqtSignal(bool)  # cortar_fora: bool
    sinal_bisturi_reset = pyqtSignal()
    sinal_cancelar_modo = pyqtSignal()

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("contextual_pill")
        self.setStyleSheet(QSS_PILULA_CONTEXTUAL)
        self._modo_atual: str = "none"

        self._layout_raiz = QHBoxLayout(self)
        self._layout_raiz.setContentsMargins(12, 6, 12, 6)
        self._layout_raiz.setSpacing(8)

        # --- Sub-painel 1: Projeção (MIP / MinIP / Average) ---
        self._painel_mip = QWidget(self)
        lay_mip = QHBoxLayout(self._painel_mip)
        lay_mip.setContentsMargins(0, 0, 0, 0)
        lay_mip.setSpacing(6)

        self.lbl_mip_titulo = QLabel(tr("pill_projecao"), self._painel_mip)
        lay_mip.addWidget(self.lbl_mip_titulo)

        self._botoes_modo: dict[str, QPushButton] = {}
        for modo in ("MIP", "MinIP", "Average", "Normal"):
            btn = QPushButton(modo, self._painel_mip)
            btn.setCheckable(True)
            btn.clicked.connect(lambda _c, m=modo: self.sinal_projecao_alterada.emit(m))
            lay_mip.addWidget(btn)
            self._botoes_modo[modo] = btn

        self.slider_espessura = QSlider(Qt.Orientation.Horizontal, self._painel_mip)
        self.slider_espessura.setRange(0, 50)
        self.slider_espessura.setFixedWidth(96)
        lay_mip.addWidget(self.slider_espessura)

        self.spin_espessura = QSpinBox(self._painel_mip)
        self.spin_espessura.setSuffix(" mm")
        self.spin_espessura.setRange(0, 50)
        self.spin_espessura.setValue(0)
        self.spin_espessura.setFixedWidth(78)
        self.spin_espessura.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay_mip.addWidget(self.spin_espessura)

        self.slider_espessura.valueChanged.connect(self._on_slider_changed)
        self.spin_espessura.valueChanged.connect(self._on_spin_changed)

        # --- Sub-painel 2: Dissecção 3D (Cubo + Bisturi) ---
        self._painel_disseccao = QWidget(self)
        lay_dis = QHBoxLayout(self._painel_disseccao)
        lay_dis.setContentsMargins(0, 0, 0, 0)
        lay_dis.setSpacing(6)

        self.lbl_disseccao = QLabel(tr("pill_disseccao"), self._painel_disseccao)
        lay_dis.addWidget(self.lbl_disseccao)

        self.btn_cubo = QPushButton(tr("disseccao_cubo"), self._painel_disseccao)
        self.btn_cubo.setCheckable(True)
        self.btn_cubo.clicked.connect(self.sinal_cubo_toggled.emit)
        lay_dis.addWidget(self.btn_cubo)

        self.btn_cubo_aplicar = QPushButton(tr("disseccao_aplicar"), self._painel_disseccao)
        self.btn_cubo_aplicar.clicked.connect(self.sinal_cubo_aplicar.emit)
        lay_dis.addWidget(self.btn_cubo_aplicar)

        self.btn_bisturi = QPushButton(tr("bisturi_desenhar"), self._painel_disseccao)
        self.btn_bisturi.setCheckable(True)
        self.btn_bisturi.clicked.connect(self.sinal_bisturi_toggled.emit)
        lay_dis.addWidget(self.btn_bisturi)

        self.btn_cortar_dentro = QPushButton(tr("bisturi_interior"), self._painel_disseccao)
        self.btn_cortar_dentro.clicked.connect(lambda: self.sinal_bisturi_cortar.emit(False))
        lay_dis.addWidget(self.btn_cortar_dentro)

        self.btn_cortar_fora = QPushButton(tr("bisturi_exterior"), self._painel_disseccao)
        self.btn_cortar_fora.clicked.connect(lambda: self.sinal_bisturi_cortar.emit(True))
        lay_dis.addWidget(self.btn_cortar_fora)

        self.btn_disseccao_reset = QPushButton(tr("pill_reset"), self._painel_disseccao)
        self.btn_disseccao_reset.clicked.connect(self._on_reset_disseccao)
        lay_dis.addWidget(self.btn_disseccao_reset)

        self.btn_disseccao_fechar = QPushButton("✕", self._painel_disseccao)
        self.btn_disseccao_fechar.setFixedWidth(28)
        self.btn_disseccao_fechar.clicked.connect(self.sinal_cancelar_modo.emit)
        lay_dis.addWidget(self.btn_disseccao_fechar)

        # --- Sub-painel 3: Banner Semente Vascular (não-bloqueante) ---
        self._painel_semente = QWidget(self)
        lay_sem = QHBoxLayout(self._painel_semente)
        lay_sem.setContentsMargins(0, 0, 0, 0)
        lay_sem.setSpacing(10)

        self.lbl_semente = QLabel(tr("banner_semente_vascular"), self._painel_semente)
        self.lbl_semente.setStyleSheet("color: #ffd166; font-weight: 700;")
        lay_sem.addWidget(self.lbl_semente)

        self.btn_cancelar_semente = QPushButton(tr("btn_cancelar"), self._painel_semente)
        self.btn_cancelar_semente.clicked.connect(self.sinal_cancelar_modo.emit)
        lay_sem.addWidget(self.btn_cancelar_semente)

        self._layout_raiz.addWidget(self._painel_mip)
        self._layout_raiz.addWidget(self._painel_disseccao)
        self._layout_raiz.addWidget(self._painel_semente)

        self.ocultar()

    def _on_slider_changed(self, valor: int) -> None:
        if self.spin_espessura.value() != valor:
            self.spin_espessura.blockSignals(True)
            self.spin_espessura.setValue(valor)
            self.spin_espessura.blockSignals(False)
            self.sinal_espessura_alterada.emit(valor)

    def _on_spin_changed(self, valor: int) -> None:
        if self.slider_espessura.value() != valor:
            self.slider_espessura.blockSignals(True)
            self.slider_espessura.setValue(valor)
            self.slider_espessura.blockSignals(False)
        self.sinal_espessura_alterada.emit(valor)

    def _on_reset_disseccao(self) -> None:
        self.sinal_cubo_reset.emit()
        self.sinal_bisturi_reset.emit()

    def atualizar_espessura_externa(self, valor: int) -> None:
        self.spin_espessura.blockSignals(True)
        self.slider_espessura.blockSignals(True)
        self.spin_espessura.setValue(valor)
        self.slider_espessura.setValue(valor)
        self.spin_espessura.blockSignals(False)
        self.slider_espessura.blockSignals(False)

    def mostrar_mip(self, modo: str, espessura: int) -> None:
        if modo == "Normal":
            if self._modo_atual == "mip":
                self.ocultar()
            return
        self._modo_atual = "mip"
        self._painel_mip.show()
        self._painel_disseccao.hide()
        self._painel_semente.hide()
        for nome, btn in self._botoes_modo.items():
            btn.setChecked(nome == modo)
        self.atualizar_espessura_externa(espessura)
        self.adjustSize()
        self.show()
        self.reposicionar()

    def mostrar_disseccao(self, cubo_ativo: bool = False, bisturi_ativo: bool = False) -> None:
        self._modo_atual = "disseccao"
        self._painel_mip.hide()
        self._painel_disseccao.show()
        self._painel_semente.hide()
        self.btn_cubo.setChecked(cubo_ativo)
        self.btn_bisturi.setChecked(bisturi_ativo)
        self.adjustSize()
        self.show()
        self.reposicionar()

    def mostrar_semente(self) -> None:
        self._modo_atual = "semente"
        self._painel_mip.hide()
        self._painel_disseccao.hide()
        self._painel_semente.show()
        self.adjustSize()
        self.show()
        self.reposicionar()

    def ocultar(self) -> None:
        self._modo_atual = "none"
        self._painel_mip.hide()
        self._painel_disseccao.hide()
        self._painel_semente.hide()
        self.hide()

    def reposicionar(self) -> None:
        pai = self.parentWidget()
        if pai is None or self.isHidden():
            return
        self.adjustSize()
        x = max(8, (pai.width() - self.width()) // 2)
        self.move(x, 10)
        self.raise_()

    def retraduzir(self) -> None:
        self.lbl_mip_titulo.setText(tr("pill_projecao"))
        self.lbl_disseccao.setText(tr("pill_disseccao"))
        self.btn_cubo.setText(tr("disseccao_cubo"))
        self.btn_cubo_aplicar.setText(tr("disseccao_aplicar"))
        self.btn_bisturi.setText(tr("bisturi_desenhar"))
        self.btn_cortar_dentro.setText(tr("bisturi_interior"))
        self.btn_cortar_fora.setText(tr("bisturi_exterior"))
        self.btn_disseccao_reset.setText(tr("pill_reset"))
        self.lbl_semente.setText(tr("banner_semente_vascular"))
        self.btn_cancelar_semente.setText(tr("btn_cancelar"))
        self.reposicionar()
