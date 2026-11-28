# -*- coding: utf-8 -*-
"""
Controle de Navegação e Mapeamento de Mouse em Primeira Classe na Barra Principal:
- Pílulas interativas em 1 clique: `[Esq: <ação> ▾]` (azul `#00a8ff`),
  `[Dir: <ação> ▾]` (âmbar `#f59e0b`) e `[Meio: <ação> ▾]` (verde `#10b981`).
- Popover rápido não-modal `[🖱️ ▾]` ancorado abaixo do botão com perfis em 1 clique
  (`OHIF`, `RadiAnt`, `Horos`, `Notebook`), Roda/Ctrl+Roda, Shift+Esq/Ctrl+Esq,
  sliders compactos de sensibilidade (W/L, Zoom), checkboxes de inversão e Restaurar Padrão.
- Sincronizado em tempo real com `ViewerStore` (`navigation_config_changed`,
  `active_tool_changed`, `left_mouse_mode_changed`) e persistido em `navigation_bindings.json`.
"""
from __future__ import annotations

from typing import Callable, Dict, Optional

from PyQt6.QtCore import QPoint, QSize, Qt
from PyQt6.QtGui import QAction, QGuiApplication
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QSlider,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from core.navigation_bindings import (
    DRAG_ACTIONS,
    PRESET_NAMES,
    WHEEL_ACTIONS,
    MouseNavigationConfig,
    preset_config,
)
from core.viewer_store import ViewerStore
from traducoes import Tradutor, tr
from ui.toolbar_icons import obter_icone_toolbar

_CURTO_DRAG_PT: Dict[str, str] = {
    "active_tool": "Ferramenta",
    "window_level": "W/L",
    "zoom": "Zoom",
    "pan": "Pan",
    "stack_scroll": "Fatias",
}

_CURTO_DRAG_EN: Dict[str, str] = {
    "active_tool": "Tool",
    "window_level": "W/L",
    "zoom": "Zoom",
    "pan": "Pan",
    "stack_scroll": "Scroll",
}

_CURTO_FERRAMENTA_PT: Dict[str, str] = {
    "Crosshair": "Mira",
    "Reslice": "Reslice",
    "Regua": "Régua",
    "Elipse": "Elipse",
    "Bisturi": "Bisturi",
    "Semente": "Semente",
    "SementeDSA": "Semente",
    "CropBox": "Cubo",
}

_CURTO_FERRAMENTA_EN: Dict[str, str] = {
    "Crosshair": "Crosshair",
    "Reslice": "Reslice",
    "Regua": "Ruler",
    "Elipse": "Ellipse",
    "Bisturi": "Scalpel",
    "Semente": "Seed",
    "SementeDSA": "Seed",
    "CropBox": "Box",
}

_CURTO_MODO_ESQ: Dict[str, str] = {
    "W": "W/L",
    "Z": "Zoom",
    "P": "Pan",
}

_QSS_POPOVER_MOUSE = """
QFrame#mouse_quick_popover {
    background-color: #151a23;
    border: 1px solid #30445e;
    border-radius: 8px;
}
QFrame#mouse_quick_popover QLabel {
    color: #d8e2f0;
    font-size: 11px;
    font-weight: 600;
}
QFrame#mouse_quick_popover QLabel#popover_titulo {
    color: #f1f5f9;
    font-size: 12px;
    font-weight: 700;
}
QFrame#mouse_quick_popover QLabel#popover_perfil_badge {
    background-color: rgba(0, 168, 255, 36);
    color: #7dd3fc;
    border: 1px solid #00a8ff;
    border-radius: 4px;
    padding: 1px 6px;
    font-size: 10px;
    font-weight: 700;
}
QFrame#mouse_quick_popover QPushButton {
    background-color: #1e2633;
    color: #dbe4f0;
    border: 1px solid #324056;
    border-radius: 5px;
    padding: 4px 8px;
    font-size: 11px;
    font-weight: 600;
}
QFrame#mouse_quick_popover QPushButton:hover {
    background-color: #273245;
    border-color: #00a8ff;
    color: #ffffff;
}
QFrame#mouse_quick_popover QPushButton:checked {
    background-color: #0066aa;
    border-color: #00a8ff;
    color: #ffffff;
}
QFrame#mouse_quick_popover QComboBox {
    background-color: #1b222e;
    color: #e4e8ef;
    border: 1px solid #334155;
    border-radius: 4px;
    padding: 2px 6px;
    font-size: 11px;
    font-weight: 600;
    min-height: 22px;
}
QFrame#mouse_quick_popover QCheckBox {
    color: #cfd8e6;
    font-size: 11px;
    spacing: 5px;
}
"""

_QSS_MOUSE_PILLS = """
QToolButton#btn_mouse_esq {
    background-color: rgba(0, 168, 255, 30);
    color: #e6f5ff;
    border: 1px solid #00a8ff;
    border-radius: 6px;
    padding: 2px 6px;
    font-size: 11px;
    font-weight: 700;
    min-height: 28px;
}
QToolButton#btn_mouse_esq:hover {
    background-color: rgba(0, 168, 255, 58);
    border-color: #38bdf8;
    color: #ffffff;
}
QToolButton#btn_mouse_esq[toolActive="true"] {
    background-color: #0066aa;
    border: 1px solid #38bdf8;
    color: #ffffff;
}
QToolButton#btn_mouse_dir {
    background-color: rgba(245, 158, 11, 22);
    color: #fef3c7;
    border: 1px solid rgba(245, 158, 11, 175);
    border-radius: 6px;
    padding: 2px 6px;
    font-size: 11px;
    font-weight: 600;
    min-height: 28px;
}
QToolButton#btn_mouse_dir:hover {
    background-color: rgba(245, 158, 11, 48);
    border-color: #f59e0b;
    color: #ffffff;
}
QToolButton#btn_mouse_meio {
    background-color: rgba(16, 185, 129, 22);
    color: #d1fae5;
    border: 1px solid rgba(16, 185, 129, 175);
    border-radius: 6px;
    padding: 2px 6px;
    font-size: 11px;
    font-weight: 600;
    min-height: 28px;
}
QToolButton#btn_mouse_meio:hover {
    background-color: rgba(16, 185, 129, 48);
    border-color: #10b981;
    color: #ffffff;
}
QToolButton#btn_mouse_popover {
    background-color: #1c2330;
    color: #dbe4f0;
    border: 1px solid #344156;
    border-radius: 6px;
    padding: 2px 5px;
    font-size: 11px;
    font-weight: 700;
    min-height: 28px;
}
QToolButton#btn_mouse_popover:hover {
    background-color: #263144;
    border-color: #00a8ff;
    color: #ffffff;
}
QToolButton#btn_mouse_esq::menu-indicator,
QToolButton#btn_mouse_dir::menu-indicator,
QToolButton#btn_mouse_meio::menu-indicator,
QToolButton#btn_mouse_popover::menu-indicator {
    image: none;
    width: 0px;
}
"""


def _is_en() -> bool:
    return str(Tradutor().idioma).lower().startswith("en")


def _rotulo_curto_drag(acao: str) -> str:
    mapa = _CURTO_DRAG_EN if _is_en() else _CURTO_DRAG_PT
    return mapa.get(acao, acao)


def _rotulo_menu_drag(acao: str) -> str:
    chave_map = {
        "window_level": "nav_opt_wl",
        "zoom": "nav_opt_zoom",
        "pan": "nav_opt_pan",
        "stack_scroll": "nav_opt_scroll",
        "active_tool": "nav_opt_active_tool",
    }
    return tr(chave_map.get(acao, f"nav_act_{acao}"))


class MouseQuickPopover(QFrame):
    """Popover rápido não-modal ancorado sob `[🖱️ ▾]` para perfis, roda, modificadores e sensibilidade."""

    def __init__(
        self,
        store: ViewerStore,
        parent: Optional[QWidget] = None,
        *,
        persist_changes: bool = True,
        config_path: Optional[str] = None,
    ) -> None:
        super().__init__(parent, Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint)
        self.store = store
        self._persist_changes = persist_changes
        self._config_path = config_path
        self._bloqueando_sync: bool = False

        self.setObjectName("mouse_quick_popover")
        self.setMinimumWidth(332)
        self.setStyleSheet(_QSS_POPOVER_MOUSE)

        raiz = QVBoxLayout(self)
        raiz.setContentsMargins(12, 10, 12, 10)
        raiz.setSpacing(8)

        # Cabeçalho: título + badge do perfil ativo
        hdr = QHBoxLayout()
        hdr.setSpacing(6)
        self.lbl_titulo = QLabel(tr("nav_popover_titulo"), self)
        self.lbl_titulo.setObjectName("popover_titulo")
        hdr.addWidget(self.lbl_titulo)
        hdr.addStretch(1)
        self.lbl_perfil_badge = QLabel("", self)
        self.lbl_perfil_badge.setObjectName("popover_perfil_badge")
        hdr.addWidget(self.lbl_perfil_badge)
        raiz.addLayout(hdr)

        # Perfis rápidos em 1 clique
        lay_perfis = QHBoxLayout()
        lay_perfis.setSpacing(4)
        self.botoes_perfil: Dict[str, QPushButton] = {}
        for nome in PRESET_NAMES:
            btn = QPushButton(tr(f"nav_perfil_curto_{nome}"), self)
            btn.setCheckable(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _c=False, p=nome: self.aplicar_perfil(p))
            lay_perfis.addWidget(btn, 1)
            self.botoes_perfil[nome] = btn
        raiz.addLayout(lay_perfis)

        sep1 = QFrame(self)
        sep1.setFrameShape(QFrame.Shape.HLine)
        sep1.setStyleSheet("color: #273244;")
        raiz.addWidget(sep1)

        # Seletores de Roda, Ctrl+Roda, Shift+Esq e Ctrl+Esq
        self._form_controles = QFormLayout()
        self._form_controles.setContentsMargins(0, 0, 0, 0)
        self._form_controles.setSpacing(6)
        self._form_controles.setLabelAlignment(Qt.AlignmentFlag.AlignRight)

        self.lbl_roda = QLabel(tr("nav_pop_roda"), self)
        self.combo_wheel = QComboBox(self)
        self._form_controles.addRow(self.lbl_roda, self.combo_wheel)

        self.lbl_ctrl_roda = QLabel(tr("nav_pop_ctrl_roda"), self)
        self.combo_ctrl_wheel = QComboBox(self)
        self._form_controles.addRow(self.lbl_ctrl_roda, self.combo_ctrl_wheel)

        self.lbl_shift_esq = QLabel(tr("nav_pop_shift_esq"), self)
        self.combo_shift_left = QComboBox(self)
        self._form_controles.addRow(self.lbl_shift_esq, self.combo_shift_left)

        self.lbl_ctrl_esq = QLabel(tr("nav_pop_ctrl_esq"), self)
        self.combo_ctrl_left = QComboBox(self)
        self._form_controles.addRow(self.lbl_ctrl_esq, self.combo_ctrl_left)
        raiz.addLayout(self._form_controles)

        self._popular_combos()

        self.combo_wheel.currentIndexChanged.connect(lambda _i: self._aplicar_da_ui(persist=True))
        self.combo_ctrl_wheel.currentIndexChanged.connect(lambda _i: self._aplicar_da_ui(persist=True))
        self.combo_shift_left.currentIndexChanged.connect(lambda _i: self._aplicar_da_ui(persist=True))
        self.combo_ctrl_left.currentIndexChanged.connect(lambda _i: self._aplicar_da_ui(persist=True))

        # Aviso sutil caso nenhum gatilho esteja vinculado a `active_tool`
        self.lbl_aviso_active_tool = QLabel(tr("nav_aviso_sem_active_tool"), self)
        self.lbl_aviso_active_tool.setWordWrap(True)
        self.lbl_aviso_active_tool.setStyleSheet(
            "QLabel { background-color: rgba(245, 158, 11, 28); color: #fcd34d; "
            "border: 1px solid #f59e0b; border-radius: 4px; padding: 5px 7px; font-size: 10px; }"
        )
        self.lbl_aviso_active_tool.hide()
        raiz.addWidget(self.lbl_aviso_active_tool)

        sep2 = QFrame(self)
        sep2.setFrameShape(QFrame.Shape.HLine)
        sep2.setStyleSheet("color: #273244;")
        raiz.addWidget(sep2)

        # Sliders compactos de sensibilidade (W/L e Zoom)
        form_sens = QFormLayout()
        form_sens.setContentsMargins(0, 0, 0, 0)
        form_sens.setSpacing(6)
        form_sens.setLabelAlignment(Qt.AlignmentFlag.AlignRight)

        wl_row = QHBoxLayout()
        wl_row.setSpacing(6)
        self.slider_wl = QSlider(Qt.Orientation.Horizontal, self)
        self.slider_wl.setRange(5, 60)
        self.lbl_wl_val = QLabel("2.0", self)
        self.lbl_wl_val.setFixedWidth(36)
        self.lbl_wl_val.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        wl_row.addWidget(self.slider_wl, 1)
        wl_row.addWidget(self.lbl_wl_val)
        self.lbl_sens_wl = QLabel(tr("nav_pop_sens_wl"), self)
        form_sens.addRow(self.lbl_sens_wl, wl_row)

        zoom_row = QHBoxLayout()
        zoom_row.setSpacing(6)
        self.slider_zoom = QSlider(Qt.Orientation.Horizontal, self)
        self.slider_zoom.setRange(2, 25)
        self.lbl_zoom_val = QLabel("1.0x", self)
        self.lbl_zoom_val.setFixedWidth(36)
        self.lbl_zoom_val.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        zoom_row.addWidget(self.slider_zoom, 1)
        zoom_row.addWidget(self.lbl_zoom_val)
        self.lbl_sens_zoom = QLabel(tr("nav_pop_sens_zoom"), self)
        form_sens.addRow(self.lbl_sens_zoom, zoom_row)
        raiz.addLayout(form_sens)

        self.slider_wl.valueChanged.connect(
            lambda _v: self._aplicar_da_ui(persist=not self.slider_wl.isSliderDown())
        )
        self.slider_wl.sliderReleased.connect(lambda: self._aplicar_da_ui(persist=True))
        self.slider_zoom.valueChanged.connect(
            lambda _v: self._aplicar_da_ui(persist=not self.slider_zoom.isSliderDown())
        )
        self.slider_zoom.sliderReleased.connect(lambda: self._aplicar_da_ui(persist=True))

        # Checkboxes de inversão
        checks = QHBoxLayout()
        checks.setSpacing(10)
        self.chk_invert_wheel = QCheckBox(tr("nav_pop_inv_roda"), self)
        self.chk_invert_zoom = QCheckBox(tr("nav_pop_inv_zoom"), self)
        self.chk_invert_wheel.toggled.connect(lambda _c: self._aplicar_da_ui(persist=True))
        self.chk_invert_zoom.toggled.connect(lambda _c: self._aplicar_da_ui(persist=True))
        checks.addWidget(self.chk_invert_wheel)
        checks.addWidget(self.chk_invert_zoom)
        raiz.addLayout(checks)

        # Rodapé: Restaurar Padrão
        rodape = QHBoxLayout()
        rodape.setContentsMargins(0, 2, 0, 0)
        self.btn_restaurar = QPushButton(tr("nav_btn_restaurar"), self)
        self.btn_restaurar.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_restaurar.clicked.connect(self.restaurar_padrao)
        rodape.addWidget(self.btn_restaurar)
        rodape.addStretch(1)
        raiz.addLayout(rodape)

        self.store.navigation_config_changed.connect(self.sincronizar_com_config)
        self.sincronizar_com_config(self.store.get_navigation_config())

    def _popular_combos(self) -> None:
        self._bloqueando_sync = True
        try:
            for combo in (self.combo_wheel, self.combo_ctrl_wheel):
                atual = combo.currentData()
                combo.clear()
                for acao in WHEEL_ACTIONS:
                    combo.addItem(tr(f"nav_whl_{acao}"), userData=acao)
                if atual is not None:
                    idx = combo.findData(atual)
                    if idx >= 0:
                        combo.setCurrentIndex(idx)

            for combo in (self.combo_shift_left, self.combo_ctrl_left):
                atual = combo.currentData()
                combo.clear()
                for acao in DRAG_ACTIONS:
                    combo.addItem(_rotulo_menu_drag(acao), userData=acao)
                if atual is not None:
                    idx = combo.findData(atual)
                    if idx >= 0:
                        combo.setCurrentIndex(idx)
        finally:
            self._bloqueando_sync = False

    def _selecionar_combo(self, combo: QComboBox, valor: str) -> None:
        idx = combo.findData(valor)
        if idx >= 0:
            combo.setCurrentIndex(idx)

    def sincronizar_com_config(self, cfg: MouseNavigationConfig) -> None:
        self._bloqueando_sync = True
        try:
            for nome, btn in self.botoes_perfil.items():
                btn.setChecked(nome == cfg.profile)
            self.lbl_perfil_badge.setText(tr(f"nav_perfil_curto_{cfg.profile}"))

            self._selecionar_combo(self.combo_wheel, cfg.wheel)
            self._selecionar_combo(self.combo_ctrl_wheel, cfg.ctrl_wheel)
            self._selecionar_combo(self.combo_shift_left, cfg.shift_left_drag)
            self._selecionar_combo(self.combo_ctrl_left, cfg.ctrl_left_drag)

            self.slider_wl.setValue(max(5, min(60, int(round(cfg.wl_sensitivity * 10.0)))))
            self.slider_zoom.setValue(max(2, min(25, int(round(cfg.zoom_sensitivity * 1000.0)))))
            self.lbl_wl_val.setText(f"{cfg.wl_sensitivity:.1f}")
            self.lbl_zoom_val.setText(f"{cfg.zoom_sensitivity / 0.008:.2f}x")

            self.chk_invert_wheel.setChecked(bool(cfg.invert_wheel))
            self.chk_invert_zoom.setChecked(bool(cfg.invert_zoom))
            self.lbl_aviso_active_tool.setVisible(not cfg.has_active_tool_binding())
        finally:
            self._bloqueando_sync = False

    def _aplicar_da_ui(self, *, persist: bool = True) -> None:
        if self._bloqueando_sync:
            return
        atual = self.store.get_navigation_config()
        wl_sens = self.slider_wl.value() / 10.0
        zoom_sens = self.slider_zoom.value() / 1000.0
        parcial = MouseNavigationConfig(
            profile="custom",
            left_drag=atual.left_drag,
            right_drag=atual.right_drag,
            middle_drag=atual.middle_drag,
            shift_left_drag=str(self.combo_shift_left.currentData() or atual.shift_left_drag),
            ctrl_left_drag=str(self.combo_ctrl_left.currentData() or atual.ctrl_left_drag),
            wheel=str(self.combo_wheel.currentData() or atual.wheel),
            ctrl_wheel=str(self.combo_ctrl_wheel.currentData() or atual.ctrl_wheel),
            wl_sensitivity=wl_sens,
            zoom_sensitivity=zoom_sens,
            invert_wheel=self.chk_invert_wheel.isChecked(),
            invert_zoom=self.chk_invert_zoom.isChecked(),
            drag_threshold_px=atual.drag_threshold_px,
            stack_scroll_px_per_slice=atual.stack_scroll_px_per_slice,
        )
        detected = parcial.detect_profile_name()
        nova_cfg = MouseNavigationConfig(**{**parcial.to_dict(), "profile": detected})
        self.lbl_wl_val.setText(f"{nova_cfg.wl_sensitivity:.1f}")
        self.lbl_zoom_val.setText(f"{nova_cfg.zoom_sensitivity / 0.008:.2f}x")
        self.store.set_navigation_config(
            nova_cfg,
            persist=bool(persist and self._persist_changes),
            config_path=self._config_path,
        )

    def aplicar_perfil(self, profile_name: str) -> None:
        atual = self.store.get_navigation_config()
        novo = preset_config(profile_name, preserve_ergonomics_from=atual)
        if novo.left_drag == "active_tool":
            self.store.set_left_mouse_mode("W")
        self.store.set_navigation_config(
            novo,
            persist=self._persist_changes,
            config_path=self._config_path,
        )

    def restaurar_padrao(self) -> None:
        self.store.set_active_tool("Normal")
        self.store.set_left_mouse_mode("W")
        self.store.set_navigation_config(
            preset_config("ohif"),
            persist=self._persist_changes,
            config_path=self._config_path,
        )

    def abrir_ancorado(self, anchor: QWidget) -> None:
        self.sincronizar_com_config(self.store.get_navigation_config())
        self.adjustSize()
        pos = anchor.mapToGlobal(QPoint(0, anchor.height() + 4))
        screen = QGuiApplication.screenAt(pos) or QGuiApplication.primaryScreen()
        if screen is not None:
            geo = screen.availableGeometry()
            x = max(geo.left() + 6, min(pos.x(), geo.right() - self.width() - 6))
            y = pos.y()
            if y + self.height() > geo.bottom() - 6:
                y = max(geo.top() + 6, anchor.mapToGlobal(QPoint(0, 0)).y() - self.height() - 4)
            pos = QPoint(x, y)
        self.move(pos)
        self.show()
        self.raise_()

    def retraduzir(self) -> None:
        self.lbl_titulo.setText(tr("nav_popover_titulo"))
        for nome, btn in self.botoes_perfil.items():
            btn.setText(tr(f"nav_perfil_curto_{nome}"))
        self.lbl_roda.setText(tr("nav_pop_roda"))
        self.lbl_ctrl_roda.setText(tr("nav_pop_ctrl_roda"))
        self.lbl_shift_esq.setText(tr("nav_pop_shift_esq"))
        self.lbl_ctrl_esq.setText(tr("nav_pop_ctrl_esq"))
        self.lbl_aviso_active_tool.setText(tr("nav_aviso_sem_active_tool"))
        self.lbl_sens_wl.setText(tr("nav_pop_sens_wl"))
        self.lbl_sens_zoom.setText(tr("nav_pop_sens_zoom"))
        self.chk_invert_wheel.setText(tr("nav_pop_inv_roda"))
        self.chk_invert_zoom.setText(tr("nav_pop_inv_zoom"))
        self.btn_restaurar.setText(tr("nav_btn_restaurar"))
        self._popular_combos()
        self.sincronizar_com_config(self.store.get_navigation_config())


class MouseToolbarGroup(QWidget):
    """
    Grupo compacto e interativo de Navegação por Mouse na toolbar principal:
    `[Esq: <ação> ▾]  [Dir: <ação> ▾]  [Meio: <ação> ▾]  [🖱️ ▾]`
    """

    def __init__(
        self,
        store: ViewerStore,
        on_select_left_action: Optional[Callable[[str], None]] = None,
        parent: Optional[QWidget] = None,
        *,
        persist_changes: bool = True,
        config_path: Optional[str] = None,
    ) -> None:
        super().__init__(parent)
        self.store = store
        self._on_select_left_action = on_select_left_action
        self._persist_changes = persist_changes
        self._config_path = config_path

        self.setObjectName("mouse_toolbar_group")
        self.setStyleSheet(_QSS_MOUSE_PILLS)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(2)

        # Pílula 1: Botão Esquerdo (ícone mouse esquerdo azul `#00a8ff`)
        self.btn_esq = QToolButton(self)
        self.btn_esq.setObjectName("btn_mouse_esq")
        self.btn_esq.setIcon(obter_icone_toolbar("mouse_left"))
        self.btn_esq.setIconSize(QSize(18, 18))
        self.btn_esq.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.btn_esq.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.btn_esq.setCursor(Qt.CursorShape.PointingHandCursor)
        self.menu_esq = QMenu(self.btn_esq)
        self.btn_esq.setMenu(self.menu_esq)
        lay.addWidget(self.btn_esq)

        # Pílula 2: Botão Direito (ícone mouse direito âmbar `#f59e0b`)
        self.btn_dir = QToolButton(self)
        self.btn_dir.setObjectName("btn_mouse_dir")
        self.btn_dir.setIcon(obter_icone_toolbar("mouse_right"))
        self.btn_dir.setIconSize(QSize(18, 18))
        self.btn_dir.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.btn_dir.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.btn_dir.setCursor(Qt.CursorShape.PointingHandCursor)
        self.menu_dir = QMenu(self.btn_dir)
        self.btn_dir.setMenu(self.menu_dir)
        lay.addWidget(self.btn_dir)

        # Pílula 3: Botão do Meio (ícone mouse meio/scroll verde `#10b981`)
        self.btn_meio = QToolButton(self)
        self.btn_meio.setObjectName("btn_mouse_meio")
        self.btn_meio.setIcon(obter_icone_toolbar("mouse_middle"))
        self.btn_meio.setIconSize(QSize(18, 18))
        self.btn_meio.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.btn_meio.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.btn_meio.setCursor(Qt.CursorShape.PointingHandCursor)
        self.menu_meio = QMenu(self.btn_meio)
        self.btn_meio.setMenu(self.menu_meio)
        lay.addWidget(self.btn_meio)

        # Botão 4: Popover rápido `[🖱️ ▾]`
        self.btn_popover = QToolButton(self)
        self.btn_popover.setObjectName("btn_mouse_popover")
        self.btn_popover.setIcon(obter_icone_toolbar("mouse"))
        self.btn_popover.setIconSize(QSize(18, 18))
        self.btn_popover.setText("▾")
        self.btn_popover.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.btn_popover.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_popover.clicked.connect(self.toggle_popover)
        lay.addWidget(self.btn_popover)

        self.popover = MouseQuickPopover(
            self.store,
            parent=self,
            persist_changes=self._persist_changes,
            config_path=self._config_path,
        )

        self.acoes_esq: Dict[str, QAction] = {}
        self.acoes_dir: Dict[str, QAction] = {}
        self.acoes_meio: Dict[str, QAction] = {}

        self._popular_menus()

        self.store.navigation_config_changed.connect(self._on_store_changed)
        self.store.active_tool_changed.connect(self._on_store_changed)
        self.store.left_mouse_mode_changed.connect(self._on_store_changed)
        self.atualizar_visual()

    def _popular_menus(self) -> None:
        self.menu_esq.clear()
        self.acoes_esq.clear()
        for acao, suf_atalho in (
            ("window_level", " (W)"),
            ("zoom", " (Z)"),
            ("pan", " (P)"),
            ("stack_scroll", ""),
        ):
            act = self.menu_esq.addAction(f"{_rotulo_menu_drag(acao)}{suf_atalho}")
            if act is not None:
                act.setCheckable(True)
                act.triggered.connect(lambda _c=False, a=acao: self.definir_acao_botao("left_drag", a))
                self.acoes_esq[acao] = act

        self.menu_esq.addSeparator()
        act_tool = self.menu_esq.addAction(_rotulo_menu_drag("active_tool"))
        if act_tool is not None:
            act_tool.setCheckable(True)
            act_tool.triggered.connect(lambda _c=False: self.definir_acao_botao("left_drag", "active_tool"))
            self.acoes_esq["active_tool"] = act_tool

        self.menu_dir.clear()
        self.acoes_dir.clear()
        for acao in ("zoom", "window_level", "pan", "stack_scroll", "active_tool"):
            act = self.menu_dir.addAction(_rotulo_menu_drag(acao))
            if act is not None:
                act.setCheckable(True)
                act.triggered.connect(lambda _c=False, a=acao: self.definir_acao_botao("right_drag", a))
                self.acoes_dir[acao] = act

        self.menu_meio.clear()
        self.acoes_meio.clear()
        for acao in ("pan", "zoom", "window_level", "stack_scroll", "active_tool"):
            act = self.menu_meio.addAction(_rotulo_menu_drag(acao))
            if act is not None:
                act.setCheckable(True)
                act.triggered.connect(lambda _c=False, a=acao: self.definir_acao_botao("middle_drag", a))
                self.acoes_meio[acao] = act

    def definir_acao_botao(self, campo: str, acao: str) -> MouseNavigationConfig:
        """Atualiza `left_drag`, `right_drag` ou `middle_drag` no `ViewerStore` e persiste em JSON."""
        if campo not in ("left_drag", "right_drag", "middle_drag") or acao not in DRAG_ACTIONS:
            return self.store.get_navigation_config()

        atual = self.store.get_navigation_config()
        dados = atual.to_dict()
        dados[campo] = acao
        parcial = MouseNavigationConfig(**{**dados, "profile": "custom"})
        detected = parcial.detect_profile_name()
        nova_cfg = MouseNavigationConfig(**{**parcial.to_dict(), "profile": detected})

        if campo == "left_drag" and self._on_select_left_action is not None:
            self._on_select_left_action(acao)

        self.store.set_navigation_config(
            nova_cfg,
            persist=self._persist_changes,
            config_path=self._config_path,
        )
        return nova_cfg

    def toggle_popover(self) -> None:
        if self.popover.isVisible():
            self.popover.hide()
        else:
            self.popover.abrir_ancorado(self.btn_popover)

    def _on_store_changed(self, *_args: object) -> None:
        self.atualizar_visual()

    def _resolver_rotulo_esquerdo(self, cfg: MouseNavigationConfig) -> tuple[str, bool]:
        """Retorna `(rotulo_curto, ferramenta_modal_ativa_no_esquerdo)`."""
        ferramenta = str(getattr(self.store, "active_tool", "Normal") or "Normal")
        modo_esq = str(getattr(self.store, "left_mouse_mode", "W") or "W").upper()
        mapa_ferr = _CURTO_FERRAMENTA_EN if _is_en() else _CURTO_FERRAMENTA_PT

        if cfg.left_drag == "active_tool":
            if ferramenta != "Normal" and ferramenta in mapa_ferr:
                return mapa_ferr[ferramenta], True
            return _CURTO_MODO_ESQ.get(modo_esq, "W/L"), False

        return _rotulo_curto_drag(cfg.left_drag), False

    def atualizar_visual(self) -> None:
        cfg = self.store.get_navigation_config()

        rotulo_esq, ferr_modal = self._resolver_rotulo_esquerdo(cfg)
        self.btn_esq.setText(f"{rotulo_esq} ▾")
        self.btn_dir.setText(f"{_rotulo_curto_drag(cfg.right_drag)} ▾")
        self.btn_meio.setText(f"{_rotulo_curto_drag(cfg.middle_drag)} ▾")

        # Atualiza destaque visual azul mais intenso quando uma ferramenta modal está no botão esquerdo
        if bool(self.btn_esq.property("toolActive")) != ferr_modal:
            self.btn_esq.setProperty("toolActive", ferr_modal)
            style = self.btn_esq.style()
            if style is not None:
                style.unpolish(self.btn_esq)
                style.polish(self.btn_esq)

        perfil_lbl = tr(f"nav_perfil_curto_{cfg.profile}")
        self.btn_esq.setToolTip(tr("tip_pill_esq").format(acao=rotulo_esq))
        self.btn_dir.setToolTip(tr("tip_pill_dir").format(acao=_rotulo_menu_drag(cfg.right_drag)))
        self.btn_meio.setToolTip(tr("tip_pill_meio").format(acao=_rotulo_menu_drag(cfg.middle_drag)))
        self.btn_popover.setToolTip(tr("tip_pill_popover").format(perfil=perfil_lbl))

        # Sincroniza marcas de seleção nos menus
        modo_esq = str(getattr(self.store, "left_mouse_mode", "W") or "W").upper()
        acao_esq_efetiva = cfg.left_drag
        if cfg.left_drag == "active_tool" and getattr(self.store, "active_tool", "Normal") == "Normal":
            acao_esq_efetiva = {"W": "window_level", "Z": "zoom", "P": "pan"}.get(modo_esq, "active_tool")

        for acao, act in self.acoes_esq.items():
            act.setChecked(acao == cfg.left_drag or (cfg.left_drag == "active_tool" and acao == acao_esq_efetiva))
        for acao, act in self.acoes_dir.items():
            act.setChecked(acao == cfg.right_drag)
        for acao, act in self.acoes_meio.items():
            act.setChecked(acao == cfg.middle_drag)

    def retraduzir(self) -> None:
        self._popular_menus()
        self.popover.retraduzir()
        self.atualizar_visual()
