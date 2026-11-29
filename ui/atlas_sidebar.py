# -*- coding: utf-8 -*-
"""
Barra lateral direita recolhível do **Atlas Educativo e Territórios Arteriais** (`ui/atlas_sidebar.py`).
Layout "Reading-First": seletor segmentado em 1 linha (`Anatomia` | `ASPECTS` | `Artérias`),
faixa rápida + gaveta `⚙ Ajustes ▾`, 2 abas (`Leitura` | `Estruturas`) e linha discreta `Sob o cursor`.
"""
from __future__ import annotations

from typing import Dict, Optional

from PyQt6.QtCore import QSize, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QIcon, QPainter, QPixmap
from PyQt6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from core.atlas_catalog import (
    ATLAS_LAYERS,
    LAYER_ARTERIAL,
    LAYER_ASPECTS,
    LAYER_NEURO_PENFIELD,
    AtlasStructureInfo,
    list_layer_structures,
)
from core.atlas_engine import AtlasHitResult
from ui.atlas_controls_panel import (
    ALIGNMENT_MODE_ANATOMICAL,
    ALIGNMENT_MODE_ELASTIC,
    ALIGNMENT_MODE_FAST,
    AtlasControlsPanel,
)
from ui.atlas_reading_view import AtlasReadingView
from ui.textos_e_estilos import QSS_SCROLLBAR_VIEWPORT

__all__ = [
    "ALIGNMENT_MODE_ANATOMICAL",
    "ALIGNMENT_MODE_ELASTIC",
    "ALIGNMENT_MODE_FAST",
    "AtlasEducationalSidebar",
]

_SEGMENT_TITLES: Dict[str, str] = {
    LAYER_NEURO_PENFIELD: "Anatomia",
    LAYER_ASPECTS: "ASPECTS",
    LAYER_ARTERIAL: "Artérias",
}


def _icone_cor(rgb: tuple[int, int, int], tamanho: int = 10) -> QIcon:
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
    """Painel direito Reading-First do Atlas Educativo."""

    layer_changed = pyqtSignal(str)
    opacity_changed = pyqtSignal(float)
    offsets_changed = pyqtSignal(float, float, float)  # ap, si, rl
    realign_requested = pyqtSignal()
    structure_clicked = pyqtSignal(str, int)
    alignment_mode_changed = pyqtSignal(str)
    cancel_registration_requested = pyqtSignal()
    display_mode_changed = pyqtSignal(str)
    isolate_toggled = pyqtSignal(bool)
    overlay_visibility_toggled = pyqtSignal(bool)
    aspects_hemisphere_changed = pyqtSignal(str)
    aspects_region_toggled = pyqtSignal(str, bool)
    aspects_clear_requested = pyqtSignal()

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._layer_id: str = LAYER_NEURO_PENFIELD
        self._layer_buttons: Dict[str, QPushButton] = {}
        self._construir_ui()
        self.definir_camada_ativa(LAYER_NEURO_PENFIELD, emitir=False)
        self.limpar_selecao()

    def _construir_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(8, 8, 8, 6)
        root.setSpacing(6)

        # 1. Seletor de camadas em 1 única linha (Segmented Control)
        seg_box = QFrame(self)
        seg_box.setObjectName("atlas_layer_segmented")
        seg_box.setStyleSheet(
            "QFrame#atlas_layer_segmented { background: #10151f; border: 1px solid #242f42; border-radius: 6px; }"
        )
        seg_lay = QHBoxLayout(seg_box)
        seg_lay.setContentsMargins(2, 2, 2, 2)
        seg_lay.setSpacing(2)

        self._btn_group = QButtonGroup(self)
        self._btn_group.setExclusive(True)
        for layer in ATLAS_LAYERS:
            btn = QPushButton(_SEGMENT_TITLES.get(layer.id, layer.short_title), seg_box)
            btn.setCheckable(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setToolTip(f"{layer.title}\n{layer.subtitle}")
            btn.setStyleSheet(
                "QPushButton { background: transparent; color: #94a3b8; border: 1px solid transparent; "
                "border-radius: 4px; padding: 4px 6px; font-size: 11px; font-weight: 600; }"
                "QPushButton:hover { background: #1b2434; color: #e2e8f0; }"
                "QPushButton:checked { background: #0c3352; border: 1px solid #00a8ff; color: #ffffff; }"
            )
            btn.clicked.connect(lambda _c=False, lid=layer.id: self.definir_camada_ativa(lid, emitir=True))
            self._btn_group.addButton(btn)
            self._layer_buttons[layer.id] = btn
            seg_lay.addWidget(btn, 1)
        root.addWidget(seg_box)

        # 2. Faixa rápida de 1 linha + barra de progresso inline + gaveta recolhível Ajustes
        self.controls_panel = AtlasControlsPanel(self)
        self.controls_panel.overlay_visibility_toggled.connect(self.overlay_visibility_toggled.emit)
        self.controls_panel.display_mode_changed.connect(self.display_mode_changed.emit)
        self.controls_panel.isolate_toggled.connect(self.isolate_toggled.emit)
        self.controls_panel.alignment_mode_changed.connect(self.alignment_mode_changed.emit)
        self.controls_panel.cancel_registration_requested.connect(self.cancel_registration_requested.emit)
        self.controls_panel.opacity_changed.connect(self.opacity_changed.emit)
        self.controls_panel.offsets_changed.connect(self.offsets_changed.emit)
        self.controls_panel.realign_requested.connect(self.realign_requested.emit)
        root.addWidget(self.controls_panel)

        # 3. Área principal em 2 abas limpas: Leitura | Estruturas
        self.tabs_atlas = QTabWidget(self)
        self.tabs_atlas.setObjectName("atlas_content_tabs")
        self.tabs_atlas.setStyleSheet(
            "QTabWidget#atlas_content_tabs::pane { border: none; border-top: 1px solid #1f2937; background: transparent; }"
            "QTabWidget#atlas_content_tabs > QTabBar::tab { "
            "background: transparent; color: #8fa1b9; border: none; border-bottom: 2px solid transparent; "
            "padding: 5px 12px; font-size: 11px; font-weight: 700; }"
            "QTabWidget#atlas_content_tabs > QTabBar::tab:hover { color: #e2e8f0; }"
            "QTabWidget#atlas_content_tabs > QTabBar::tab:selected { color: #ffffff; border-bottom: 2px solid #38bdf8; }"
        )

        self.reading_view = AtlasReadingView(self)
        self.aspects_panel = self.reading_view.aspects_panel
        self.aspects_panel.hemisphere_changed.connect(self.aspects_hemisphere_changed.emit)
        self.aspects_panel.region_toggled.connect(self.aspects_region_toggled.emit)
        self.aspects_panel.clear_requested.connect(self.aspects_clear_requested.emit)

        self.lista_estruturas = QListWidget(self)
        self.lista_estruturas.setIconSize(QSize(10, 10))
        self.lista_estruturas.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.lista_estruturas.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.lista_estruturas.setWordWrap(False)
        vbar_l = self.lista_estruturas.verticalScrollBar()
        if vbar_l is not None:
            vbar_l.setStyleSheet(QSS_SCROLLBAR_VIEWPORT)
        self.lista_estruturas.setStyleSheet(
            "QListWidget { background: transparent; border: none; font-size: 11px; color: #dbe4f0; padding-top: 4px; }"
            "QListWidget::item { padding: 5px 6px; border-radius: 4px; }"
            "QListWidget::item:selected { background: #0c3352; color: #ffffff; }"
            "QListWidget::item:hover { background: #1a2332; }"
        )
        self.lista_estruturas.itemClicked.connect(self._on_lista_item_clicked)

        self.tabs_atlas.addTab(self.reading_view, "Leitura")
        self.tabs_atlas.addTab(self.lista_estruturas, "Estruturas")
        root.addWidget(self.tabs_atlas, stretch=1)

        # 4. Linha discreta de status sob o cursor (1 linha fina no rodapé)
        self.lbl_hover_cursor = QLabel("Sob o cursor: —", self)
        self.lbl_hover_cursor.setWordWrap(False)
        self.lbl_hover_cursor.setStyleSheet(
            "background: transparent; color: #64748b; border: none; border-top: 1px solid #1f2937; "
            "padding: 4px 2px 0px 2px; font-size: 10px; font-weight: 600;"
        )
        root.addWidget(self.lbl_hover_cursor)

        self._vincular_aliases_compat()

    def _vincular_aliases_compat(self) -> None:
        c = self.controls_panel
        self.btn_olho_overlay = c.btn_olho_overlay
        self.combo_alinhamento = c.combo_alinhamento
        self.lbl_reg_status = c.lbl_reg_status
        self.progress_reg = c.progress_reg
        self.btn_cancelar_reg = c.btn_cancelar_reg
        self.slider_opacidade = c.slider_opacidade
        self.lbl_opacidade_val = c.lbl_opacidade_val
        self.spin_ap = c.spin_ap
        self.spin_si = c.spin_si
        self.spin_rl = c.spin_rl
        self.btn_realinhar = c.btn_realinhar
        self.btn_modo_contorno = c.btn_modo_contorno
        self.btn_isolar_selecionada = c.btn_isolar_selecionada
        self.btn_ajustes = c.btn_ajustes
        self.drawer_ajustes = c.drawer_ajustes
        self.btn_ajuste_fino = c.btn_ajuste_fino
        self.box_ajuste_fino = c.box_ajuste_fino
        self.lbl_offset_indicador = c.lbl_offset_indicador

        rv = self.reading_view
        self.empty_state_widget = rv.empty_state_widget
        self.reading_widget = rv.reading_widget
        self.lbl_cor_swatch = rv.lbl_cor_swatch
        self.lbl_estrutura_nome = rv.lbl_estrutura_nome
        self.lbl_badge_codigo = rv.lbl_badge_codigo
        self.lbl_badge_hemisferio = rv.lbl_badge_hemisferio
        self.lbl_subdivisao = rv.lbl_subdivisao
        self.lbl_penfield = rv.lbl_penfield
        self.lbl_funcao = rv.lbl_funcao
        self.lbl_deficit = rv.lbl_deficit
        self.lbl_arteria = rv.lbl_arteria
        self.lbl_emergencia = rv.lbl_emergencia
        self.lbl_mni_coord = rv.lbl_mni_coord

    def definir_visibilidade_overlay_ui(self, visivel: bool) -> None:
        self.controls_panel.definir_visibilidade_overlay_ui(visivel)

    def definir_modo_alinhamento(self, modo: str, *, emitir: bool = False) -> None:
        self.controls_panel.definir_modo_alinhamento(modo, emitir=emitir)

    def atualizar_status_registro(self, mensagem: str, *, em_andamento: bool = False, progresso: int = 0) -> None:
        self.controls_panel.atualizar_status_registro(mensagem, em_andamento=em_andamento, progresso=progresso)

    def _on_lista_item_clicked(self, item: QListWidgetItem) -> None:
        lid = item.data(Qt.ItemDataRole.UserRole)
        if isinstance(lid, int):
            self.structure_clicked.emit(self._layer_id, lid)
            self.tabs_atlas.setCurrentIndex(0)

    def definir_camada_ativa(self, layer_id: str, *, emitir: bool = False) -> None:
        self._layer_id = layer_id
        btn = self._layer_buttons.get(layer_id)
        if btn is not None:
            btn.setChecked(True)
        self.reading_view.definir_aspects_visivel(layer_id == LAYER_ASPECTS)
        self.lista_estruturas.clear()
        for st in list_layer_structures(layer_id):
            txt = f"[{st.code}] {st.name}"
            if st.penfield_zone and st.code.startswith(("M1-", "CI-")):
                txt = f"[{st.code}] {st.name} · {st.penfield_zone.replace('Homúnculo de Penfield: ', '')}"
            it = QListWidgetItem(_icone_cor(st.color_rgb), txt)
            it.setToolTip(txt)
            it.setData(Qt.ItemDataRole.UserRole, st.label_id)
            self.lista_estruturas.addItem(it)
        if emitir:
            self.layer_changed.emit(layer_id)

    def exibir_estrutura(
        self,
        info: AtlasStructureInfo,
        hemisphere: str = "Hemisfério Esquerdo",
        mni_mm: Optional[tuple[float, float, float]] = None,
    ) -> None:
        self.reading_view.exibir_estrutura(info, hemisphere=hemisphere, mni_mm=mni_mm)
        for i in range(self.lista_estruturas.count()):
            it = self.lista_estruturas.item(i)
            if it is not None and it.data(Qt.ItemDataRole.UserRole) == info.label_id:
                self.lista_estruturas.setCurrentItem(it)
                break
        self.tabs_atlas.setCurrentIndex(0)

    def exibir_hit(self, hit: AtlasHitResult) -> None:
        self.exibir_estrutura(hit.structure, hemisphere=hit.hemisphere, mni_mm=hit.mni_mm)

    def atualizar_hover_cursor(self, texto: str = "") -> None:
        limpo = str(texto or "").strip()
        self.lbl_hover_cursor.setText(f"Sob o cursor: {limpo}" if limpo else "Sob o cursor: —")
        fg = "#93c5fd" if limpo else "#64748b"
        self.lbl_hover_cursor.setStyleSheet(
            f"background: transparent; color: {fg}; border: none; border-top: 1px solid #1f2937; "
            "padding: 4px 2px 0px 2px; font-size: 10px; font-weight: 600;"
        )

    def limpar_selecao(self, mensagem_hint: Optional[str] = None) -> None:
        self.atualizar_hover_cursor("")
        self.reading_view.limpar_selecao(mensagem_hint)
