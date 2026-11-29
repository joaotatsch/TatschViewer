# -*- coding: utf-8 -*-
"""
Popover rápido não-modal (`MouseQuickPopover`) ancorado sob `[🖱️ ▾]` para seleção de
perfis de navegação (`OHIF`, `RadiAnt`, `Horos`, `Notebook`), roda do mouse,
modificadores (`Shift+Esq`, `Ctrl+Esq`), sensibilidade e inversão de eixos.
"""
from __future__ import annotations

from typing import Dict, Optional

from PyQt6.QtCore import QPoint, Qt
from PyQt6.QtGui import QGuiApplication
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSlider,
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

_CURTO_DRAG_PT: Dict[str, str] = {
    "active_tool": "Ferramenta",
    "window_level": "W/L",
    "zoom": "Zoom",
    "pan": "Pan",
    "stack_scroll": "Fatias",
    "crosshair": "Mira",
    "reslice": "Reslice",
    "regua": "Régua",
    "elipse": "Elipse",
    "bisturi": "Bisturi",
    "semente": "Semente",
    "none": "Nenhum",
}

_CURTO_DRAG_EN: Dict[str, str] = {
    "active_tool": "Tool",
    "window_level": "W/L",
    "zoom": "Zoom",
    "pan": "Pan",
    "stack_scroll": "Scroll",
    "crosshair": "Crosshair",
    "reslice": "Reslice",
    "regua": "Ruler",
    "elipse": "Ellipse",
    "bisturi": "Scalpel",
    "semente": "Seed",
    "none": "None",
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


def is_en() -> bool:
    return str(Tradutor().idioma).lower().startswith("en")


def rotulo_curto_drag(acao: str) -> str:
    mapa = _CURTO_DRAG_EN if is_en() else _CURTO_DRAG_PT
    return mapa.get(acao, acao)


def rotulo_menu_drag(acao: str) -> str:
    chave_map = {
        "window_level": "nav_opt_wl",
        "zoom": "nav_opt_zoom",
        "pan": "nav_opt_pan",
        "stack_scroll": "nav_opt_scroll",
        "active_tool": "nav_opt_active_tool",
    }
    return str(tr(chave_map.get(acao, f"nav_act_{acao}")))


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

        checks = QHBoxLayout()
        checks.setSpacing(10)
        self.chk_invert_wheel = QCheckBox(tr("nav_pop_inv_roda"), self)
        self.chk_invert_zoom = QCheckBox(tr("nav_pop_inv_zoom"), self)
        self.chk_invert_wheel.toggled.connect(lambda _c: self._aplicar_da_ui(persist=True))
        self.chk_invert_zoom.toggled.connect(lambda _c: self._aplicar_da_ui(persist=True))
        checks.addWidget(self.chk_invert_wheel)
        checks.addWidget(self.chk_invert_zoom)
        raiz.addLayout(checks)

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
                    combo.addItem(rotulo_menu_drag(acao), userData=acao)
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
            preset_config("radiant"),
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
