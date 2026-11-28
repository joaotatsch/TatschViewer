# -*- coding: utf-8 -*-
"""
Barra lateral direita recolhível do **Atlas Educativo e Territórios Arteriais** (`ui/atlas_sidebar.py`).
Pure PyQt6 (sem imports de VTK, pydicom ou SimpleITK), projetada para residentes de
Medicina de Emergência e Neurologia.
"""
from __future__ import annotations

from typing import Dict, Optional

from PyQt6.QtCore import QSize, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QIcon, QPainter, QPixmap
from PyQt6.QtWidgets import (
    QButtonGroup,
    QComboBox,
    QDoubleSpinBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSlider,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from core.atlas_catalog import (
    ATLAS_LAYERS,
    LAYER_NEURO_PENFIELD,
    AtlasStructureInfo,
    get_layer_meta,
    list_layer_structures,
)
from core.atlas_engine import AtlasHitResult
from ui.textos_e_estilos import QSS_SCROLLBAR_VIEWPORT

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


def _icone_cor(rgb: tuple[int, int, int], tamanho: int = 12) -> QIcon:
    pix = QPixmap(tamanho, tamanho)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setBrush(QColor(*rgb))
    p.setPen(QColor("#0b0d11"))
    p.drawRoundedRect(1, 1, tamanho - 2, tamanho - 2, 3, 3)
    p.end()
    return QIcon(pix)


class AtlasEducationalSidebar(QWidget):
    """Painel direito educativo com seletor de registro, progresso não-bloqueante e ajuste RL/AP/SI."""

    layer_changed = pyqtSignal(str)
    opacity_changed = pyqtSignal(float)
    offsets_changed = pyqtSignal(float, float, float)  # ap, si, rl
    realign_requested = pyqtSignal()
    structure_clicked = pyqtSignal(str, int)
    alignment_mode_changed = pyqtSignal(str)
    cancel_registration_requested = pyqtSignal()

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._layer_id: str = LAYER_NEURO_PENFIELD
        self._layer_buttons: Dict[str, QPushButton] = {}
        self._construir_ui()
        self.definir_camada_ativa(LAYER_NEURO_PENFIELD, emitir=False)
        self.limpar_selecao()

    def _construir_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(8, 8, 8, 8)
        root.setSpacing(7)

        lbl_camada = QLabel("CAMADA DO ATLAS", self)
        lbl_camada.setStyleSheet("color: #7d8da6; font-size: 10px; font-weight: 700;")
        root.addWidget(lbl_camada)

        lay_tabs = QVBoxLayout()
        lay_tabs.setSpacing(4)
        self._btn_group = QButtonGroup(self)
        self._btn_group.setExclusive(True)
        for layer in ATLAS_LAYERS:
            btn = QPushButton(layer.title, self)
            btn.setCheckable(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setToolTip(layer.subtitle)
            btn.setStyleSheet(
                "QPushButton { background: #161c26; color: #c7d2e2; border: 1px solid #2a3444; "
                "border-radius: 5px; padding: 5px 8px; text-align: left; font-size: 11px; font-weight: 600; }"
                "QPushButton:hover { background: #1e2736; border-color: #3d4f6a; color: #ffffff; }"
                "QPushButton:checked { background: #0c3352; border: 1px solid #00a8ff; color: #ffffff; }"
            )
            btn.clicked.connect(lambda _c=False, lid=layer.id: self.definir_camada_ativa(lid, emitir=True))
            self._btn_group.addButton(btn)
            self._layer_buttons[layer.id] = btn
            lay_tabs.addWidget(btn)
        root.addLayout(lay_tabs)

        # Controles de Alinhamento, Transparência e Ajuste Fino RL/AP/SI
        ctrl_box = QFrame(self)
        ctrl_box.setStyleSheet("QFrame { background: #131822; border: 1px solid #242d3b; border-radius: 6px; }")
        ctrl_lay = QVBoxLayout(ctrl_box)
        ctrl_lay.setContentsMargins(8, 6, 8, 6)
        ctrl_lay.setSpacing(5)

        lbl_alin = QLabel("ALINHAMENTO ANATÔMICO", ctrl_box)
        lbl_alin.setStyleSheet("color: #7d8da6; font-size: 9px; font-weight: 700; border: none;")
        ctrl_lay.addWidget(lbl_alin)

        self.combo_alinhamento = QComboBox(ctrl_box)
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

        self.reg_status_box = QFrame(ctrl_box)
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

        row_op = QHBoxLayout()
        lbl_op_t = QLabel("Transparência:", ctrl_box)
        lbl_op_t.setStyleSheet("color: #b4c0d2; font-size: 11px; border: none;")
        self.lbl_opacidade_val = QLabel("42%", ctrl_box)
        self.lbl_opacidade_val.setStyleSheet("color: #7cc7ff; font-size: 11px; font-weight: 700; border: none;")
        row_op.addWidget(lbl_op_t)
        row_op.addStretch(1)
        row_op.addWidget(self.lbl_opacidade_val)
        ctrl_lay.addLayout(row_op)

        self.slider_opacidade = QSlider(Qt.Orientation.Horizontal, ctrl_box)
        self.slider_opacidade.setRange(0, 85)
        self.slider_opacidade.setValue(42)
        self.slider_opacidade.valueChanged.connect(self._on_slider_opacidade)
        ctrl_lay.addWidget(self.slider_opacidade)

        row_nudge = QHBoxLayout()
        row_nudge.setSpacing(3)
        self.spin_ap = self._criar_spin_nudge("AP ", ctrl_box)
        self.spin_si = self._criar_spin_nudge("SI ", ctrl_box)
        self.spin_rl = self._criar_spin_nudge("RL ", ctrl_box)
        self.btn_realinhar = QToolButton(ctrl_box)
        self.btn_realinhar.setText("↺")
        self.btn_realinhar.setToolTip("Recalcular alinhamento e zerar ajuste manual (AP/SI/RL)")
        self.btn_realinhar.setFixedSize(22, 22)
        self.btn_realinhar.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_realinhar.clicked.connect(self._on_realign_clicked)
        row_nudge.addWidget(self.spin_ap, 1)
        row_nudge.addWidget(self.spin_si, 1)
        row_nudge.addWidget(self.spin_rl, 1)
        row_nudge.addWidget(self.btn_realinhar)
        ctrl_lay.addLayout(row_nudge)
        root.addWidget(ctrl_box)

        self.lbl_hover_cursor = QLabel("Sob o cursor: —", self)
        self.lbl_hover_cursor.setWordWrap(True)
        self.lbl_hover_cursor.setStyleSheet(
            "background: #10151e; color: #8fa6c6; border: 1px solid #222c3c; "
            "border-radius: 5px; padding: 3px 7px; font-size: 10px; font-weight: 600;"
        )
        root.addWidget(self.lbl_hover_cursor)

        # Card Educativo (scrollável)
        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        vbar_s = scroll.verticalScrollBar()
        if vbar_s is not None:
            vbar_s.setStyleSheet(QSS_SCROLLBAR_VIEWPORT)

        card_wrap = QFrame(scroll)
        card_wrap.setStyleSheet("QFrame { background: #141a24; border: 1px solid #263143; border-radius: 7px; }")
        card_lay = QVBoxLayout(card_wrap)
        card_lay.setContentsMargins(10, 9, 10, 9)
        card_lay.setSpacing(6)

        hdr_row = QHBoxLayout()
        hdr_row.setSpacing(7)
        self.lbl_cor_swatch = QLabel(card_wrap)
        self.lbl_cor_swatch.setFixedSize(14, 14)
        self.lbl_cor_swatch.setStyleSheet("background: #00a8ff; border-radius: 3px; border: 1px solid #0b0d11;")
        self.lbl_estrutura_nome = QLabel("Clique em uma estrutura no 2D ou 3D", card_wrap)
        self.lbl_estrutura_nome.setWordWrap(True)
        self.lbl_estrutura_nome.setStyleSheet("color: #f0f5fc; font-size: 13px; font-weight: 700; border: none;")
        hdr_row.addWidget(self.lbl_cor_swatch, 0, Qt.AlignmentFlag.AlignTop)
        hdr_row.addWidget(self.lbl_estrutura_nome, 1)
        card_lay.addLayout(hdr_row)

        meta_row = QHBoxLayout()
        meta_row.setSpacing(5)
        self.lbl_badge_hemisferio = QLabel("", card_wrap)
        self.lbl_badge_hemisferio.setStyleSheet(
            "background: #1e2a3d; color: #7cc7ff; border: 1px solid #2f4566; border-radius: 4px; "
            "padding: 1px 6px; font-size: 10px; font-weight: 700;"
        )
        self.lbl_badge_codigo = QLabel("", card_wrap)
        self.lbl_badge_codigo.setStyleSheet(
            "background: #232c3b; color: #cbd5e1; border: 1px solid #354155; border-radius: 4px; "
            "padding: 1px 6px; font-size: 10px; font-weight: 700;"
        )
        meta_row.addWidget(self.lbl_badge_codigo)
        meta_row.addWidget(self.lbl_badge_hemisferio)
        meta_row.addStretch(1)
        card_lay.addLayout(meta_row)

        self.lbl_subdivisao = QLabel("", card_wrap)
        self.lbl_subdivisao.setWordWrap(True)
        self.lbl_subdivisao.setStyleSheet("color: #9cb0c9; font-size: 11px; border: none;")
        card_lay.addWidget(self.lbl_subdivisao)

        self.lbl_penfield = QLabel("", card_wrap)
        self.lbl_penfield.setWordWrap(True)
        self.lbl_penfield.setStyleSheet(
            "background: rgba(139, 92, 246, 45); color: #ddd6fe; border: 1px solid #7c3aed; "
            "border-radius: 5px; padding: 4px 7px; font-size: 11px; font-weight: 600;"
        )
        self.lbl_penfield.hide()
        card_lay.addWidget(self.lbl_penfield)

        self.lbl_funcao = self._adicionar_secao_card(card_lay, card_wrap, "⚡ FUNÇÃO PRINCIPAL", "#7cc7ff")
        self.lbl_arteria = self._adicionar_secao_card(card_lay, card_wrap, "🩸 IRRIGAÇÃO ARTERIAL", "#f87171")
        self.lbl_emergencia = self._adicionar_secao_card(
            card_lay, card_wrap, "🚨 CORRELAÇÃO NA EMERGÊNCIA", "#fbbf24",
            box_qss="background: rgba(245, 158, 11, 24); color: #fef3c7; border: 1px solid rgba(245, 158, 11, 110); border-radius: 5px; padding: 6px;",
        )

        self.lbl_mni_coord = QLabel("", card_wrap)
        self.lbl_mni_coord.setStyleSheet("color: #6b7a90; font-size: 10px; border: none;")
        card_lay.addWidget(self.lbl_mni_coord)
        card_lay.addStretch(1)
        scroll.setWidget(card_wrap)
        root.addWidget(scroll, stretch=3)

        lbl_idx = QLabel("ESTRUTURAS DA CAMADA (CLIQUE PARA FOCAR)", self)
        lbl_idx.setStyleSheet("color: #7d8da6; font-size: 10px; font-weight: 700;")
        root.addWidget(lbl_idx)

        self.lista_estruturas = QListWidget(self)
        self.lista_estruturas.setIconSize(QSize(12, 12))
        self.lista_estruturas.setMaximumHeight(165)
        vbar_l = self.lista_estruturas.verticalScrollBar()
        if vbar_l is not None: vbar_l.setStyleSheet(QSS_SCROLLBAR_VIEWPORT)
        self.lista_estruturas.setStyleSheet(
            "QListWidget { background: #11161f; border: 1px solid #242d3b; border-radius: 6px; font-size: 11px; color: #dbe4f0; }"
            "QListWidget::item { padding: 4px 6px; border-radius: 4px; }"
            "QListWidget::item:selected { background: #0c3352; color: #ffffff; }"
            "QListWidget::item:hover { background: #1b2432; }"
        )
        self.lista_estruturas.itemClicked.connect(self._on_lista_item_clicked)
        root.addWidget(self.lista_estruturas, stretch=2)
        lbl_ref = QLabel("Atlas MNI152 real (Harvard-Oxford · JHU-DTI · Diedrichsen · Rorden CT BSD-2 · Liu Arterial CC BY-SA 4.0) — uso educacional.", self)
        lbl_ref.setWordWrap(True); lbl_ref.setStyleSheet("color: #607089; font-size: 9px;")
        root.addWidget(lbl_ref)

    def _criar_spin_nudge(self, prefixo: str, parent: QWidget) -> QDoubleSpinBox:
        sp = QDoubleSpinBox(parent)
        sp.setRange(-35.0, 35.0)
        sp.setSingleStep(2.0)
        sp.setDecimals(0)
        sp.setPrefix(prefixo)
        sp.setSuffix("mm")
        sp.setFixedHeight(22)
        sp.setStyleSheet(_QSS_SPIN_ATLAS)
        sp.valueChanged.connect(
            lambda _v: self.offsets_changed.emit(self.spin_ap.value(), self.spin_si.value(), self.spin_rl.value())
        )
        return sp

    def _adicionar_secao_card(
        self, lay: QVBoxLayout, parent: QWidget, titulo: str, cor_titulo: str, box_qss: str = ""
    ) -> QLabel:
        lbl_t = QLabel(titulo, parent)
        lbl_t.setStyleSheet(f"color: {cor_titulo}; font-size: 10px; font-weight: 700; border: none; margin-top: 2px;")
        lay.addWidget(lbl_t)
        lbl_v = QLabel("", parent)
        lbl_v.setWordWrap(True)
        lbl_v.setStyleSheet(box_qss or "color: #dbe4f0; font-size: 11px; border: none;")
        lay.addWidget(lbl_v)
        return lbl_v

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

    def atualizar_status_registro(self, mensagem: str, *, em_andamento: bool = False, progresso: int = 0) -> None:
        """Atualiza barra de progresso não-bloqueante, mensagem e visibilidade do botão Cancelar."""
        self.lbl_reg_status.setText(mensagem)
        self.progress_reg.setValue(max(0, min(100, int(progresso))))
        self.progress_reg.setVisible(em_andamento)
        self.btn_cancelar_reg.setVisible(em_andamento)

    def _on_realign_clicked(self) -> None:
        for sp in (self.spin_ap, self.spin_si, self.spin_rl):
            sp.blockSignals(True)
            sp.setValue(0.0)
            sp.blockSignals(False)
        self.realign_requested.emit()

    def _on_lista_item_clicked(self, item: QListWidgetItem) -> None:
        lid = item.data(Qt.ItemDataRole.UserRole)
        if isinstance(lid, int):
            self.structure_clicked.emit(self._layer_id, lid)

    def definir_camada_ativa(self, layer_id: str, *, emitir: bool = False) -> None:
        self._layer_id = layer_id
        btn = self._layer_buttons.get(layer_id)
        if btn is not None:
            btn.setChecked(True)
        self.lista_estruturas.clear()
        for st in list_layer_structures(layer_id):
            txt = f"[{st.code}] {st.name}"
            if st.penfield_zone and st.code.startswith(("M1-", "CI-")):
                txt = f"[{st.code}] {st.name} · {st.penfield_zone.replace('Homúnculo de Penfield: ', '')}"
            it = QListWidgetItem(_icone_cor(st.color_rgb), txt)
            it.setData(Qt.ItemDataRole.UserRole, st.label_id)
            self.lista_estruturas.addItem(it)
        if emitir:
            self.layer_changed.emit(layer_id)

    def exibir_estrutura(self, info: AtlasStructureInfo, hemisphere: str = "Hemisfério Esquerdo", mni_mm: Optional[tuple[float, float, float]] = None) -> None:
        r, g, b = info.color_rgb
        self.lbl_cor_swatch.setStyleSheet(f"background: rgb({r},{g},{b}); border-radius: 3px; border: 1px solid #0b0d11;")
        self.lbl_estrutura_nome.setText(info.name)
        self.lbl_badge_codigo.setText(info.code)
        self.lbl_badge_codigo.show()
        self.lbl_badge_hemisferio.setText(hemisphere)
        self.lbl_badge_hemisferio.show()
        self.lbl_subdivisao.setText(f"{get_layer_meta(info.layer_id).short_title} · {info.subdivision}")
        if info.penfield_zone:
            self.lbl_penfield.setText(f"🧠 {info.penfield_zone}")
            self.lbl_penfield.show()
        else:
            self.lbl_penfield.hide()
        self.lbl_funcao.setText(info.primary_function)
        self.lbl_arteria.setText(info.arterial_supply)
        self.lbl_emergencia.setText(info.emergency_note)
        coords = mni_mm if mni_mm is not None else info.mni_centroid_mm
        self.lbl_mni_coord.setText(f"MNI152 aprox.: X={coords[0]:+.0f} · Y={coords[1]:+.0f} · Z={coords[2]:+.0f} mm")
        for i in range(self.lista_estruturas.count()):
            it = self.lista_estruturas.item(i)
            if it is not None and it.data(Qt.ItemDataRole.UserRole) == info.label_id:
                self.lista_estruturas.setCurrentItem(it)
                break

    def exibir_hit(self, hit: AtlasHitResult) -> None:
        self.exibir_estrutura(hit.structure, hemisphere=hit.hemisphere, mni_mm=hit.mni_mm)

    def atualizar_hover_cursor(self, texto: str = "") -> None:
        """Exibe de forma discreta a estrutura sob o cursor sem alterar a seleção fixada."""
        limpo = str(texto or "").strip()
        self.lbl_hover_cursor.setText(f"Sob o cursor: {limpo}" if limpo else "Sob o cursor: —")
        fg, bg, bd = ("#93c5fd", "#121c2b", "#2b4466") if limpo else ("#8fa6c6", "#10151e", "#222c3c")
        self.lbl_hover_cursor.setStyleSheet(
            f"background: {bg}; color: {fg}; border: 1px solid {bd}; border-radius: 5px; padding: 3px 7px; font-size: 10px; font-weight: 600;"
        )

    def limpar_selecao(self, mensagem_hint: Optional[str] = None) -> None:
        self.atualizar_hover_cursor("")
        self.lbl_cor_swatch.setStyleSheet("background: #334155; border-radius: 3px; border: 1px solid #0b0d11;")
        self.lbl_estrutura_nome.setText("Selecione uma estrutura")
        self.lbl_badge_codigo.hide()
        self.lbl_badge_hemisferio.hide()
        self.lbl_penfield.hide()
        self.lbl_subdivisao.setText(mensagem_hint or "Clique sobre o parênquima encefálico no 2D/3D ou escolha uma estrutura na lista abaixo.")
        self.lbl_funcao.setText("—")
        self.lbl_arteria.setText("—")
        self.lbl_emergencia.setText("Dica: alterne entre Anatomia + Penfield, ASPECTS e Territórios Arteriais nos botões acima.")
        self.lbl_mni_coord.setText("")
