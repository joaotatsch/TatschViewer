# -*- coding: utf-8 -*-
"""
Barra de status clínica enxuta (~26 px) no rodapé da MainWindow exibindo em tempo real
o perfil ativo e o resumo dos comandos de mouse do `ViewerStore`, com seletor rápido
(`OHIF`, `RadiAnt`, `Horos`, `Notebook` ou `Configurar Mouse e Navegação...`).
"""
from __future__ import annotations

from typing import Callable, Optional

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QHBoxLayout, QLabel, QMenu, QToolButton, QWidget

from core.navigation_bindings import PRESET_NAMES, MouseNavigationConfig, preset_config
from core.viewer_store import ViewerStore
from traducoes import tr

_CURTO_DRAG_PT = {
    "active_tool": "Ferramenta",
    "window_level": "W/L",
    "zoom": "Zoom",
    "pan": "Pan",
    "stack_scroll": "Fatias",
}

_CURTO_DRAG_EN = {
    "active_tool": "Tool",
    "window_level": "W/L",
    "zoom": "Zoom",
    "pan": "Pan",
    "stack_scroll": "Scroll",
}

_CURTO_WHEEL_PT = {
    "scroll_slices": "Fatias",
    "zoom": "Zoom",
    "slab_thickness": "Slab",
}

_CURTO_WHEEL_EN = {
    "scroll_slices": "Slices",
    "zoom": "Zoom",
    "slab_thickness": "Slab",
}


def formatar_resumo_navegacao_curto(config: MouseNavigationConfig, idioma: str = "pt") -> str:
    """Formata o resumo compacto da barra de status (ex.: `Esq: Ferramenta · Dir: Zoom · Meio: Pan · Roda: Fatias`)."""
    is_en = str(idioma).lower().startswith("en")
    drag_map = _CURTO_DRAG_EN if is_en else _CURTO_DRAG_PT
    whl_map = _CURTO_WHEEL_EN if is_en else _CURTO_WHEEL_PT

    l_lbl, r_lbl, m_lbl, w_lbl = ("L", "R", "M", "Wheel") if is_en else ("Esq", "Dir", "Meio", "Roda")
    partes = [
        f"{l_lbl}: {drag_map.get(config.left_drag, config.left_drag)}",
        f"{r_lbl}: {drag_map.get(config.right_drag, config.right_drag)}",
        f"{m_lbl}: {drag_map.get(config.middle_drag, config.middle_drag)}",
        f"{w_lbl}: {whl_map.get(config.wheel, config.wheel)}",
    ]
    return " · ".join(partes)


class NavigationStatusWidget(QWidget):
    """Widget permanente (~26 px) na QStatusBar exibindo perfil rápido e mapa de mouse ao vivo."""

    def __init__(
        self,
        store: ViewerStore,
        on_open_settings: Optional[Callable[[], None]] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.store = store
        self._on_open_settings = on_open_settings
        self.setFixedHeight(24)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(4, 0, 6, 0)
        lay.setSpacing(8)

        self.btn_perfil = QToolButton(self)
        self.btn_perfil.setObjectName("btn_status_nav_profile")
        self.btn_perfil.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.btn_perfil.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_perfil.setStyleSheet(
            "QToolButton#btn_status_nav_profile {"
            "  background-color: #1c2432; color: #7cc7ff;"
            "  border: 1px solid #2e3b52; border-radius: 4px;"
            "  padding: 1px 8px; font-size: 11px; font-weight: 600;"
            "}"
            "QToolButton#btn_status_nav_profile:hover {"
            "  background-color: #253247; border-color: #00a8ff; color: #ffffff;"
            "}"
            "QToolButton#btn_status_nav_profile::menu-indicator { image: none; width: 0px; }"
        )

        self.menu_perfis = QMenu(self.btn_perfil)
        self.btn_perfil.setMenu(self.menu_perfis)
        lay.addWidget(self.btn_perfil)

        self.lbl_resumo = QLabel("", self)
        self.lbl_resumo.setStyleSheet("color: #aab6c8; font-size: 11px;")
        lay.addWidget(self.lbl_resumo)

        self._popular_menu()
        self.store.navigation_config_changed.connect(self.atualizar_config)
        self.atualizar_config(self.store.get_navigation_config())

    def _popular_menu(self) -> None:
        self.menu_perfis.clear()
        self._acoes_perfis = {}
        atual = self.store.get_navigation_config().profile
        for nome in PRESET_NAMES:
            act = self.menu_perfis.addAction(tr(f"nav_perfil_{nome}"))
            act.setCheckable(True)
            act.setChecked(nome == atual)
            act.triggered.connect(lambda _c=False, p=nome: self._aplicar_perfil(p))
            self._acoes_perfis[nome] = act

        self.menu_perfis.addSeparator()
        act_cfg = self.menu_perfis.addAction(tr("menu_config_mouse"))
        if self._on_open_settings is not None:
            act_cfg.triggered.connect(self._on_open_settings)

    def _aplicar_perfil(self, profile_name: str) -> None:
        atual = self.store.get_navigation_config()
        novo = preset_config(profile_name, preserve_ergonomics_from=atual)
        self.store.set_navigation_config(novo, persist=True)
        nome_exib = tr(f"nav_perfil_{novo.profile}")
        self.store.set_status_message(tr("nav_msg_aplicado").format(perfil=nome_exib))

    def atualizar_config(self, config: MouseNavigationConfig) -> None:
        from traducoes import Tradutor

        idioma = Tradutor().idioma
        perfil_nome = tr(f"nav_perfil_{config.profile}")
        prefixo = tr("status_perfil_lbl")
        self.btn_perfil.setText(f"🖱️ {prefixo}: {perfil_nome} ▾")
        self.lbl_resumo.setText(formatar_resumo_navegacao_curto(config, idioma=idioma))
        for nome, act in self._acoes_perfis.items():
            act.setChecked(nome == config.profile)

    def retraduzir(self) -> None:
        self._popular_menu()
        self.atualizar_config(self.store.get_navigation_config())
