# -*- coding: utf-8 -*-
"""
Grupo compacto e interativo de Navegação por Mouse na Barra Principal:
- Pílulas interativas em 1 clique com ícones SVG dedicados (`mouse_left`, `mouse_right`, `mouse_middle`).
- Popover rápido não-modal (`MouseQuickPopover` de `ui.mouse_quick_popover`, re-exportado aqui).
- Sincronizado em tempo real com `ViewerStore` e persistido em `navigation_bindings.json`.
"""
from __future__ import annotations

from typing import Callable, Dict, Optional

from PyQt6.QtCore import QSize, Qt
from PyQt6.QtGui import QAction
from PyQt6.QtWidgets import QHBoxLayout, QMenu, QToolButton, QWidget

from core.navigation_bindings import DRAG_ACTIONS, MouseNavigationConfig
from core.viewer_store import ViewerStore
from traducoes import tr
from ui.mouse_quick_popover import (
    MouseQuickPopover,  # noqa: F401 (re-export)
    is_en,
    rotulo_curto_drag,
    rotulo_menu_drag,
)
from ui.responsive_top_bar import ICON_SIZE
from ui.toolbar_icons import obter_icone_toolbar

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

_CURTO_MODO_ESQ: Dict[str, str] = {"W": "W/L", "Z": "Zoom", "P": "Pan"}

_QSS_MOUSE_PILLS = """
QToolButton#btn_mouse_esq {
    background-color: rgba(0, 168, 255, 30);
    color: #e6f5ff;
    border: 1px solid #00a8ff;
    border-radius: 6px;
    padding: 2px 6px;
    font-size: 11px;
    font-weight: 700;
    min-height: 34px;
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
    min-height: 34px;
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
    min-height: 34px;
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
    min-height: 34px;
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


class MouseToolbarGroup(QWidget):
    """
    Grupo compacto e interativo de Navegação por Mouse na toolbar principal:
    `[<mouse_left> W/L ▾]  [<mouse_right> Zoom ▾]  [<mouse_middle> Pan ▾]  [🖱️ ▾]`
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

        self.btn_esq, self.menu_esq = self._criar_pilula("btn_mouse_esq", "mouse_left")
        self.btn_dir, self.menu_dir = self._criar_pilula("btn_mouse_dir", "mouse_right")
        self.btn_meio, self.menu_meio = self._criar_pilula("btn_mouse_meio", "mouse_middle")
        lay.addWidget(self.btn_esq)
        lay.addWidget(self.btn_dir)
        lay.addWidget(self.btn_meio)

        self.btn_popover = QToolButton(self)
        self.btn_popover.setObjectName("btn_mouse_popover")
        self.btn_popover.setIcon(obter_icone_toolbar("mouse"))
        self.btn_popover.setIconSize(ICON_SIZE)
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

    def _criar_pilula(self, object_name: str, icone_nome: str) -> tuple[QToolButton, QMenu]:
        btn = QToolButton(self)
        btn.setObjectName(object_name)
        btn.setIcon(obter_icone_toolbar(icone_nome))
        btn.setIconSize(ICON_SIZE)
        btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        menu = QMenu(btn)
        btn.setMenu(menu)
        return btn, menu

    def _popular_menus(self) -> None:
        self.menu_esq.clear()
        self.acoes_esq.clear()
        for acao, suf_atalho in (("window_level", " (W)"), ("zoom", " (Z)"), ("pan", " (P)"), ("stack_scroll", "")):
            act = self.menu_esq.addAction(f"{rotulo_menu_drag(acao)}{suf_atalho}")
            if act is not None:
                act.setCheckable(True)
                act.triggered.connect(lambda _c=False, a=acao: self.definir_acao_botao("left_drag", a))
                self.acoes_esq[acao] = act

        self.menu_esq.addSeparator()
        act_tool = self.menu_esq.addAction(rotulo_menu_drag("active_tool"))
        if act_tool is not None:
            act_tool.setCheckable(True)
            act_tool.triggered.connect(lambda _c=False: self.definir_acao_botao("left_drag", "active_tool"))
            self.acoes_esq["active_tool"] = act_tool

        self.menu_dir.clear()
        self.acoes_dir.clear()
        for acao in ("zoom", "window_level", "pan", "stack_scroll", "active_tool"):
            act = self.menu_dir.addAction(rotulo_menu_drag(acao))
            if act is not None:
                act.setCheckable(True)
                act.triggered.connect(lambda _c=False, a=acao: self.definir_acao_botao("right_drag", a))
                self.acoes_dir[acao] = act

        self.menu_meio.clear()
        self.acoes_meio.clear()
        for acao in ("pan", "zoom", "window_level", "stack_scroll", "active_tool"):
            act = self.menu_meio.addAction(rotulo_menu_drag(acao))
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
        ferramenta = str(getattr(self.store, "active_tool", "Normal") or "Normal")
        modo_esq = str(getattr(self.store, "left_mouse_mode", "W") or "W").upper()
        mapa_ferr = _CURTO_FERRAMENTA_EN if is_en() else _CURTO_FERRAMENTA_PT

        if cfg.left_drag == "active_tool":
            if ferramenta != "Normal" and ferramenta in mapa_ferr:
                return mapa_ferr[ferramenta], True
            return _CURTO_MODO_ESQ.get(modo_esq, "W/L"), False

        return rotulo_curto_drag(cfg.left_drag), False

    def atualizar_visual(self) -> None:
        cfg = self.store.get_navigation_config()

        rotulo_esq, ferr_modal = self._resolver_rotulo_esquerdo(cfg)
        self.btn_esq.setText(f"{rotulo_esq} ▾")
        self.btn_dir.setText(f"{rotulo_curto_drag(cfg.right_drag)} ▾")
        self.btn_meio.setText(f"{rotulo_curto_drag(cfg.middle_drag)} ▾")

        if bool(self.btn_esq.property("toolActive")) != ferr_modal:
            self.btn_esq.setProperty("toolActive", ferr_modal)
            style = self.btn_esq.style()
            if style is not None:
                style.unpolish(self.btn_esq)
                style.polish(self.btn_esq)

        perfil_lbl = tr(f"nav_perfil_curto_{cfg.profile}")
        self.btn_esq.setToolTip(tr("tip_pill_esq").format(acao=rotulo_esq))
        self.btn_dir.setToolTip(tr("tip_pill_dir").format(acao=rotulo_menu_drag(cfg.right_drag)))
        self.btn_meio.setToolTip(tr("tip_pill_meio").format(acao=rotulo_menu_drag(cfg.middle_drag)))
        self.btn_popover.setToolTip(tr("tip_pill_popover").format(perfil=perfil_lbl))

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
