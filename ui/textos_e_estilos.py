# -*- coding: utf-8 -*-
"""
Centralização das folhas de estilo QSS do tema Dark Mode Clínico (estilo OHIF)
e re-exportação da fonte única `PRESETS_CLINICOS`.
"""
from __future__ import annotations

import ctypes
import sys
from typing import Any

from ui.config_presets import ALIASES_PRESETS, ATALHOS_PRESETS, PRESETS_CLINICOS, obter_preset_clinico

__all__ = [
    "PRESETS_CLINICOS",
    "ATALHOS_PRESETS",
    "ALIASES_PRESETS",
    "obter_preset_clinico",
    "aplicar_barra_titulo_escura_windows",
    "QSS_TEMA_CLINICO",
    "QSS_DIALOGO_CLINICO",
    "QSS_PILULA_CONTEXTUAL",
    "QSS_SCROLLBAR_VIEWPORT",
    "HTML_ATALHOS_CLINICOS",
]


def aplicar_barra_titulo_escura_windows(widget: Any) -> bool:
    """
    Aplica `DWMWA_USE_IMMERSIVE_DARK_MODE` via `dwmapi` no Windows 10/11 para
    alinhar a barra de título nativa ao tema clínico escuro (fallback seguro em outros SOs).
    """
    if sys.platform != "win32" or widget is None:
        return False
    try:
        hwnd = int(widget.winId())
        if hwnd <= 0:
            return False
        dwmapi = ctypes.windll.dwmapi
        valor = ctypes.c_int(1)
        # Atributo 20 = Windows 10 20H1+ / Windows 11; 19 = Windows 10 1903–1909
        for attr in (20, 19):
            hr = dwmapi.DwmSetWindowAttribute(
                ctypes.c_void_p(hwnd),
                ctypes.c_uint(attr),
                ctypes.byref(valor),
                ctypes.sizeof(valor),
            )
            if hr == 0:
                return True
    except Exception:
        return False
    return False


QSS_TEMA_CLINICO = """
QMainWindow {
    background-color: #0d0f12;
    color: #e4e8ef;
    font-family: 'Segoe UI', Arial, sans-serif;
}
QToolBar {
    background-color: #14181f;
    border-bottom: 1px solid #252c38;
    spacing: 2px;
    padding: 2px 2px;
}
QToolBar::separator {
    background-color: #2b3342;
    width: 1px;
    margin: 5px 2px;
}
QDockWidget {
    color: #d8dee9;
    font-weight: 600;
    font-size: 12px;
}
QDockWidget::title {
    background-color: #14181f;
    padding: 6px 10px;
    border-bottom: 1px solid #252c38;
}
QToolBar QToolButton, QToolBar QPushButton {
    background-color: transparent;
    color: #dbe2ec;
    border: 1px solid transparent;
    border-radius: 6px;
    padding: 2px 4px;
    font-size: 11px;
    font-weight: 600;
    min-height: 34px;
}
QToolBar QToolButton:hover, QToolBar QPushButton:hover {
    background-color: #222936;
    border: 1px solid #3c4b64;
    color: #ffffff;
}
QToolBar QToolButton:checked, QToolBar QPushButton:checked {
    background-color: #0066aa;
    border: 1px solid #00a8ff;
    color: #ffffff;
}
QToolBar QToolButton[mouseBound="none"] {
    background-color: transparent;
    border: 1px solid transparent;
    color: #dbe2ec;
}
QToolBar QToolButton[mouseBound="none"]:hover {
    background-color: #222936;
    border: 1px solid #3c4b64;
    color: #ffffff;
}
QToolBar QToolButton[mouseBound="left"], QToolBar QToolButton[mouseBound="left"]:checked {
    background-color: rgba(0, 168, 255, 36);
    border: 1px solid #00a8ff;
    color: #ffffff;
    padding-right: 23px;
}
QToolBar QToolButton[mouseBound="right"] {
    background-color: rgba(245, 158, 11, 24);
    border: 1px solid #d97706;
    color: #fffbeb;
    padding-right: 23px;
}
QToolBar QToolButton[mouseBound="middle"] {
    background-color: rgba(16, 185, 129, 24);
    border: 1px solid #10b981;
    color: #ecfdf5;
    padding-right: 23px;
}
QToolBar QToolButton[mouseBound="multi"], QToolBar QToolButton[mouseBound="multi"]:checked {
    background-color: rgba(0, 168, 255, 38);
    border: 1px solid #38bdf8;
    color: #ffffff;
    padding-right: 41px;
}
QToolBar QToolButton[splitMouseTool="true"] {
    padding-right: 18px;
}
QToolBar QToolButton[splitMouseTool="true"][mouseBound="left"], QToolBar QToolButton[splitMouseTool="true"][mouseBound="left"]:checked,
QToolBar QToolButton[splitMouseTool="true"][mouseBound="right"],
QToolBar QToolButton[splitMouseTool="true"][mouseBound="middle"] {
    padding-right: 38px;
}
QToolBar QToolButton[splitMouseTool="true"][mouseBound="multi"], QToolBar QToolButton[splitMouseTool="true"][mouseBound="multi"]:checked {
    padding-right: 56px;
}
QToolBar QToolButton[splitMouseTool="true"]::menu-button {
    width: 14px;
    border-left: 1px solid #2f3b4d;
    border-top-right-radius: 5px;
    border-bottom-right-radius: 5px;
    background-color: transparent;
}
QToolBar QToolButton[splitMouseTool="true"]::menu-button:hover {
    background-color: rgba(0, 168, 255, 45);
}
QToolBar QToolButton#btn_mouse_popover {
    background-color: #1a2230;
    color: #dbe2ec;
    border: 1px solid #334155;
    border-radius: 6px;
    padding: 3px 5px;
}
QToolBar QToolButton#btn_mouse_popover:hover {
    background-color: #243044;
    border: 1px solid #00a8ff;
    color: #ffffff;
}
QToolBar QToolButton#btn_mais_overflow {
    background-color: #1c2330;
    color: #eef4fc;
    border: 1px solid #354258;
    border-radius: 6px;
    padding: 0px 4px;
    font-size: 16px;
    font-weight: 700;
    min-width: 36px;
    min-height: 34px;
}
QToolBar QToolButton#btn_mais_overflow:hover {
    background-color: #273245;
    border: 1px solid #00a8ff;
    color: #ffffff;
}
QToolBar QToolButton::menu-indicator {
    image: none;
    width: 0px;
}
QMenu {
    background-color: #181d26;
    color: #e4e8ef;
    border: 1px solid #2f3848;
    border-radius: 6px;
    padding: 4px;
    font-size: 12px;
}
QMenu::item {
    padding: 7px 24px 7px 12px;
    border-radius: 4px;
    margin: 1px 2px;
}
QMenu::item:selected {
    background-color: #007acc;
    color: #ffffff;
}
QMenu::item:disabled {
    color: #7c8799;
    font-weight: bold;
}
QMenu::separator {
    height: 1px;
    background-color: #2b3342;
    margin: 4px 8px;
}
QPushButton {
    background-color: #222936;
    color: #e4e8ef;
    border: 1px solid #343f52;
    border-radius: 5px;
    padding: 5px 12px;
    font-size: 12px;
}
QPushButton:hover {
    background-color: #2d3748;
    border-color: #4a5a75;
}
QPushButton:checked {
    background-color: #0066aa;
    border-color: #00a8ff;
    color: #ffffff;
}
QSpinBox, QDoubleSpinBox, QComboBox {
    background-color: #1c222d;
    color: #e4e8ef;
    border: 1px solid #343f52;
    border-radius: 5px;
    padding: 3px 6px;
    font-size: 12px;
    font-weight: 600;
}
QMessageBox, QDialog, QProgressDialog {
    background-color: #161a22;
    color: #e4e8ef;
}
QMessageBox QLabel, QDialog QLabel, QProgressDialog QLabel {
    color: #e4e8ef;
}
QTabWidget::pane {
    border: 1px solid #2b3342;
    background-color: #14181f;
    border-radius: 4px;
}
QTabBar::tab {
    background-color: #1a202b;
    color: #9aa6b8;
    border: 1px solid #2b3342;
    padding: 6px 14px;
    border-top-left-radius: 5px;
    border-top-right-radius: 5px;
    font-weight: 600;
}
QTabBar::tab:selected {
    background-color: #232d3d;
    color: #ffffff;
    border-bottom-color: #00a8ff;
}
QCheckBox {
    color: #d8dee9;
    spacing: 6px;
}
QTreeWidget {
    background-color: #11151b;
    color: #e4e8ef;
    border: none;
    outline: 0;
}
QTreeWidget::item {
    padding: 1px;
    border-radius: 6px;
}
QTreeWidget::item:hover {
    background-color: #1c222e;
}
QTreeWidget::item:selected {
    background-color: #1b2f47;
    border: 1px solid #00a8ff;
}
QScrollBar:vertical {
    background: #11151b;
    width: 10px;
    margin: 0px;
    border: none;
}
QScrollBar::handle:vertical {
    background: #364052;
    min-height: 28px;
    border-radius: 5px;
    margin: 2px;
}
QScrollBar::handle:vertical:hover {
    background: #51617a;
}
QScrollBar::handle:vertical:pressed {
    background: #00a8ff;
}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0px;
}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {
    background: none;
}
QScrollBar:horizontal {
    background: #11151b;
    height: 10px;
    margin: 0px;
    border: none;
}
QScrollBar::handle:horizontal {
    background: #364052;
    min-width: 28px;
    border-radius: 5px;
    margin: 2px;
}
QScrollBar::handle:horizontal:hover {
    background: #51617a;
}
QScrollBar::handle:horizontal:pressed {
    background: #00a8ff;
}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {
    width: 0px;
}
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {
    background: none;
}
"""

QSS_DIALOGO_CLINICO = """
QDialog, QMessageBox {
    background-color: #161a22;
    color: #e4e8ef;
    font-family: 'Segoe UI', Arial, sans-serif;
}
QLabel {
    color: #e4e8ef;
    font-size: 12px;
}
QPushButton {
    background-color: #222936;
    color: #ffffff;
    border: 1px solid #343f52;
    border-radius: 5px;
    padding: 6px 14px;
    font-weight: 600;
}
QPushButton:hover {
    background-color: #2d3748;
    border-color: #00a8ff;
}
"""

QSS_PILULA_CONTEXTUAL = """
QFrame#contextual_pill {
    background-color: rgba(20, 25, 34, 232);
    border: 1px solid #00a8ff;
    border-radius: 10px;
}
QFrame#contextual_pill QLabel {
    color: #e4e8ef;
    font-size: 12px;
    font-weight: 600;
}
QFrame#contextual_pill QPushButton, QFrame#contextual_pill QToolButton {
    background-color: #222936;
    color: #e4e8ef;
    border: 1px solid #354155;
    border-radius: 5px;
    padding: 4px 10px;
    font-size: 11px;
    font-weight: 600;
}
QFrame#contextual_pill QPushButton:hover, QFrame#contextual_pill QToolButton:hover {
    background-color: #2f3b4f;
    border-color: #00a8ff;
}
QFrame#contextual_pill QPushButton:checked, QFrame#contextual_pill QToolButton:checked {
    background-color: #007acc;
    border-color: #24a0ed;
    color: #ffffff;
}
QFrame#contextual_pill QSpinBox {
    background-color: #131720;
    color: #ffffff;
    border: 1px solid #3b475c;
    border-radius: 5px;
    padding: 2px 6px;
    font-weight: 700;
}
"""

QSS_SCROLLBAR_VIEWPORT = """
QScrollBar:vertical {
    background: #14171d;
    width: 12px;
    margin: 0px;
    border: 1px solid #0f1116;
    border-radius: 5px;
}
QScrollBar::handle:vertical {
    background: #3d4656;
    min-height: 28px;
    border-radius: 4px;
    margin: 2px;
}
QScrollBar::handle:vertical:hover {
    background: #5b6982;
}
QScrollBar::handle:vertical:pressed {
    background: #00a8ff;
}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0px;
}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {
    background: none;
}
"""

HTML_ATALHOS_CLINICOS = """
<h2 style="color:#00a8ff; margin-bottom:8px;">Atalhos Clínicos — TatschViewer 2.0</h2>
<table width="100%" cellpadding="6" style="border-collapse:collapse; font-size:12px;">
  <tr style="border-bottom:1px solid #2f3848;"><th align="left">Atalho</th><th align="left">Ação</th></tr>
  <tr><td><b>1 / 2 / 3 / 4 / 5 / 6</b></td><td>Presets: Cérebro · AVC · Hemorragia · Angio-TC · Osso · Pulmão</td></tr>
  <tr><td><b>W / Z / P</b></td><td>Botão esquerdo: Janelamento (W/L) · Zoom · Pan</td></tr>
  <tr><td><b>C</b></td><td>Crosshair sincronizado (segurar ou toggle)</td></tr>
  <tr><td><b>L / E</b></td><td>Régua linear / Elipse ROI (com Área, Média, SD, Min/Max)</td></tr>
  <tr><td><b>M</b></td><td>Alternar MIP ↔ Normal (lembrando última espessura)</td></tr>
  <tr><td><b>S</b></td><td>Alternar Sincronização Anatômica entre viewports (🔗)</td></tr>
  <tr><td><b>O / A</b></td><td>Ocultar overlays 4 cantos / Alternar visibilidade do overlay Atlas</td></tr>
  <tr><td><b>R / Shift+R</b></td><td>Resetar câmera do viewport ativo / Reset geral (câmeras + W/L)</td></tr>
  <tr><td><b>Espaço</b></td><td>Maximizar viewport (ou segurar com Atlas aberto para piscar imagem pura)</td></tr>
  <tr><td><b>Tab</b></td><td>Recolher / expandir painel lateral (Study Browser)</td></tr>
  <tr><td><b>↑ ↓ / PgUp PgDn</b></td><td>Avançar/voltar 1 fatia (aceleração contínua) ou 10 fatias</td></tr>
  <tr><td><b>Delete / Backspace</b></td><td>Remover medida selecionada</td></tr>
  <tr><td><b>Esc</b></td><td>Cancelar ferramenta modal ativa e voltar para navegação normal</td></tr>
  <tr><td><b>?</b></td><td>Exibir esta janela de atalhos clínicos</td></tr>
</table>
"""
