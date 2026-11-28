# -*- coding: utf-8 -*-
"""
Diálogo de Configuração de Mouse e Navegação do TatschViewer 2.0.

Permite selecionar perfis clínicos prontos (OHIF, RadiAnt, Horos/OsiriX, Notebook)
ou personalizar cada botão/modificador e parâmetros de ergonomia (sensibilidade,
inversão de roda/zoom, limiar de arraste), com alerta não-bloqueante quando nenhum
botão está vinculado a `active_tool` e aplicação instantânea no `ViewerStore`.
"""
from __future__ import annotations

from typing import Dict, Optional

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSlider,
    QSpinBox,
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
from traducoes import tr
from ui.textos_e_estilos import QSS_DIALOGO_CLINICO, aplicar_barra_titulo_escura_windows

_DRAG_TRIGGER_KEYS = (
    ("left_drag", "nav_trig_left_drag"),
    ("right_drag", "nav_trig_right_drag"),
    ("middle_drag", "nav_trig_middle_drag"),
    ("shift_left_drag", "nav_trig_shift_left_drag"),
    ("ctrl_left_drag", "nav_trig_ctrl_left_drag"),
)

_WHEEL_TRIGGER_KEYS = (
    ("wheel", "nav_trig_wheel"),
    ("ctrl_wheel", "nav_trig_ctrl_wheel"),
)


class NavigationSettingsDialog(QDialog):
    """Diálogo ergonômico de mapeamento de mouse e navegação 2D (PT/EN)."""

    def __init__(
        self,
        store: ViewerStore,
        parent: Optional[QWidget] = None,
        *,
        config_path: Optional[str] = None,
        persist_on_apply: bool = True,
    ) -> None:
        super().__init__(parent)
        self.store = store
        self._config_path = config_path
        self._persist_on_apply = persist_on_apply
        self._config_inicial: MouseNavigationConfig = store.get_navigation_config()
        self._bloqueando_sync: bool = False

        self.setWindowTitle(tr("nav_dlg_titulo"))
        self.setMinimumWidth(580)
        self.setStyleSheet(QSS_DIALOGO_CLINICO)
        aplicar_barra_titulo_escura_windows(self)

        raiz = QVBoxLayout(self)
        raiz.setSpacing(10)

        # --- 1. Perfil Rápido ---
        grp_perfil = QGroupBox(tr("nav_grupo_perfil"), self)
        lay_perfil_v = QVBoxLayout(grp_perfil)
        lay_btns_perfil = QHBoxLayout()

        self.botoes_perfil: Dict[str, QPushButton] = {}
        for nome in PRESET_NAMES:
            btn = QPushButton(tr(f"nav_perfil_{nome}"), grp_perfil)
            btn.setCheckable(True)
            btn.clicked.connect(lambda _c=False, p=nome: self.aplicar_perfil_rapido(p))
            lay_btns_perfil.addWidget(btn)
            self.botoes_perfil[nome] = btn

        lay_perfil_v.addLayout(lay_btns_perfil)

        self.lbl_perfil_descricao = QLabel("", grp_perfil)
        self.lbl_perfil_descricao.setWordWrap(True)
        self.lbl_perfil_descricao.setStyleSheet("color: #9fb3c8; font-size: 11px; padding-top: 2px;")
        lay_perfil_v.addWidget(self.lbl_perfil_descricao)
        raiz.addWidget(grp_perfil)

        # --- 2. Mapeamento de Botões e Roda ---
        grp_botoes = QGroupBox(tr("nav_grupo_botoes"), self)
        form_botoes = QFormLayout(grp_botoes)
        form_botoes.setLabelAlignment(Qt.AlignmentFlag.AlignRight)

        self.combos_drag: Dict[str, QComboBox] = {}
        for campo, chave_lbl in _DRAG_TRIGGER_KEYS:
            combo = QComboBox(grp_botoes)
            for acao in DRAG_ACTIONS:
                combo.addItem(tr(f"nav_act_{acao}"), userData=acao)
            combo.currentIndexChanged.connect(self._on_controle_alterado)
            form_botoes.addRow(tr(chave_lbl), combo)
            self.combos_drag[campo] = combo

        self.combos_wheel: Dict[str, QComboBox] = {}
        for campo, chave_lbl in _WHEEL_TRIGGER_KEYS:
            combo = QComboBox(grp_botoes)
            for acao in WHEEL_ACTIONS:
                combo.addItem(tr(f"nav_whl_{acao}"), userData=acao)
            combo.currentIndexChanged.connect(self._on_controle_alterado)
            form_botoes.addRow(tr(chave_lbl), combo)
            self.combos_wheel[campo] = combo

        raiz.addWidget(grp_botoes)

        # --- Alerta visual não-bloqueante se `active_tool` ficar sem botão ---
        self.lbl_aviso_active_tool = QLabel(tr("nav_aviso_sem_active_tool"), self)
        self.lbl_aviso_active_tool.setWordWrap(True)
        self.lbl_aviso_active_tool.setStyleSheet(
            "QLabel { background-color: rgba(255, 193, 7, 0.14); color: #ffd166; "
            "border: 1px solid #f0ad4e; border-radius: 4px; padding: 8px 10px; font-size: 11px; }"
        )
        self.lbl_aviso_active_tool.hide()
        raiz.addWidget(self.lbl_aviso_active_tool)

        # --- 3. Sensibilidade e Ergonomia ---
        grp_ergo = QGroupBox(tr("nav_grupo_ergonomia"), self)
        form_ergo = QFormLayout(grp_ergo)
        form_ergo.setLabelAlignment(Qt.AlignmentFlag.AlignRight)

        # Slider W/L sensitivity: 5..60 -> 0.5..6.0 (padrão 2.0 = 20)
        wl_row = QHBoxLayout()
        self.slider_wl = QSlider(Qt.Orientation.Horizontal, grp_ergo)
        self.slider_wl.setRange(5, 60)
        self.lbl_wl_val = QLabel("2.0", grp_ergo)
        self.lbl_wl_val.setFixedWidth(42)
        self.slider_wl.valueChanged.connect(self._on_controle_alterado)
        wl_row.addWidget(self.slider_wl, 1)
        wl_row.addWidget(self.lbl_wl_val)
        form_ergo.addRow(tr("nav_lbl_wl_sens"), wl_row)

        # Slider Zoom sensitivity: 2..25 -> 0.002..0.025 (padrão 0.008 = 8)
        zoom_row = QHBoxLayout()
        self.slider_zoom = QSlider(Qt.Orientation.Horizontal, grp_ergo)
        self.slider_zoom.setRange(2, 25)
        self.lbl_zoom_val = QLabel("1.0x", grp_ergo)
        self.lbl_zoom_val.setFixedWidth(42)
        self.slider_zoom.valueChanged.connect(self._on_controle_alterado)
        zoom_row.addWidget(self.slider_zoom, 1)
        zoom_row.addWidget(self.lbl_zoom_val)
        form_ergo.addRow(tr("nav_lbl_zoom_sens"), zoom_row)

        # Limiar de arraste (px)
        self.spin_drag_threshold = QSpinBox(grp_ergo)
        self.spin_drag_threshold.setRange(0, 16)
        self.spin_drag_threshold.setSuffix(" px")
        self.spin_drag_threshold.valueChanged.connect(self._on_controle_alterado)
        form_ergo.addRow(tr("nav_lbl_drag_thresh"), self.spin_drag_threshold)

        # Checkboxes de inversão
        checks_row = QHBoxLayout()
        self.chk_invert_wheel = QCheckBox(tr("nav_chk_invert_wheel"), grp_ergo)
        self.chk_invert_zoom = QCheckBox(tr("nav_chk_invert_zoom"), grp_ergo)
        self.chk_invert_wheel.toggled.connect(self._on_controle_alterado)
        self.chk_invert_zoom.toggled.connect(self._on_controle_alterado)
        checks_row.addWidget(self.chk_invert_wheel)
        checks_row.addWidget(self.chk_invert_zoom)
        form_ergo.addRow("", checks_row)

        raiz.addWidget(grp_ergo)

        # --- Rodapé: Restaurar Padrão | Aplicar | OK | Cancelar ---
        rodape = QHBoxLayout()
        self.btn_restaurar = QPushButton(tr("nav_btn_restaurar"), self)
        self.btn_restaurar.clicked.connect(self.restaurar_padrao)
        rodape.addWidget(self.btn_restaurar)
        rodape.addStretch(1)

        self.btn_aplicar = QPushButton(tr("nav_btn_aplicar"), self)
        self.btn_aplicar.clicked.connect(self.aplicar_configuracao)
        rodape.addWidget(self.btn_aplicar)

        self.button_box = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            self,
        )
        self.button_box.accepted.connect(self._on_aceitar)
        self.button_box.rejected.connect(self._on_cancelar)
        rodape.addWidget(self.button_box)
        raiz.addLayout(rodape)

        self.carregar_config_na_ui(self._config_inicial)

    def _selecionar_combo_por_dado(self, combo: QComboBox, valor: str) -> None:
        idx = combo.findData(valor)
        if idx >= 0:
            combo.setCurrentIndex(idx)

    def carregar_config_na_ui(self, config: MouseNavigationConfig) -> None:
        self._bloqueando_sync = True
        try:
            for campo, combo in self.combos_drag.items():
                self._selecionar_combo_por_dado(combo, str(getattr(config, campo)))
            for campo, combo in self.combos_wheel.items():
                self._selecionar_combo_por_dado(combo, str(getattr(config, campo)))

            self.slider_wl.setValue(max(5, min(60, int(round(config.wl_sensitivity * 10.0)))))
            self.slider_zoom.setValue(max(2, min(25, int(round(config.zoom_sensitivity * 1000.0)))))
            self.spin_drag_threshold.setValue(int(config.drag_threshold_px))
            self.chk_invert_wheel.setChecked(bool(config.invert_wheel))
            self.chk_invert_zoom.setChecked(bool(config.invert_zoom))
        finally:
            self._bloqueando_sync = False

        self._atualizar_estado_visual()

    def construir_config_atual(self) -> MouseNavigationConfig:
        wl_sens = self.slider_wl.value() / 10.0
        zoom_sens = self.slider_zoom.value() / 1000.0
        parcial = MouseNavigationConfig(
            profile="custom",
            left_drag=str(self.combos_drag["left_drag"].currentData() or "active_tool"),
            right_drag=str(self.combos_drag["right_drag"].currentData() or "zoom"),
            middle_drag=str(self.combos_drag["middle_drag"].currentData() or "pan"),
            shift_left_drag=str(self.combos_drag["shift_left_drag"].currentData() or "active_tool"),
            ctrl_left_drag=str(self.combos_drag["ctrl_left_drag"].currentData() or "active_tool"),
            wheel=str(self.combos_wheel["wheel"].currentData() or "scroll_slices"),
            ctrl_wheel=str(self.combos_wheel["ctrl_wheel"].currentData() or "zoom"),
            wl_sensitivity=wl_sens,
            zoom_sensitivity=zoom_sens,
            invert_wheel=self.chk_invert_wheel.isChecked(),
            invert_zoom=self.chk_invert_zoom.isChecked(),
            drag_threshold_px=int(self.spin_drag_threshold.value()),
        )
        detected = parcial.detect_profile_name()
        return MouseNavigationConfig(**{**parcial.to_dict(), "profile": detected})

    def _atualizar_estado_visual(self) -> None:
        cfg = self.construir_config_atual()
        self.lbl_wl_val.setText(f"{cfg.wl_sensitivity:.1f}")
        self.lbl_zoom_val.setText(f"{cfg.zoom_sensitivity / 0.008:.2f}x")

        perfil = cfg.profile
        for nome, btn in self.botoes_perfil.items():
            btn.blockSignals(True)
            btn.setChecked(nome == perfil)
            btn.blockSignals(False)

        self.lbl_perfil_descricao.setText(tr(f"nav_desc_{perfil}"))
        self.lbl_aviso_active_tool.setVisible(not cfg.has_active_tool_binding())

    def _on_controle_alterado(self, *_args: object) -> None:
        if self._bloqueando_sync:
            return
        self._atualizar_estado_visual()

    def aplicar_perfil_rapido(self, profile_name: str) -> None:
        atual = self.construir_config_atual()
        novo = preset_config(profile_name, preserve_ergonomics_from=atual)
        self.carregar_config_na_ui(novo)

    def restaurar_padrao(self) -> None:
        self.carregar_config_na_ui(preset_config("radiant"))

    def aplicar_configuracao(self) -> MouseNavigationConfig:
        cfg = self.construir_config_atual()
        self.store.set_navigation_config(
            cfg,
            persist=self._persist_on_apply,
            config_path=self._config_path,
        )
        nome_perfil = tr(f"nav_perfil_{cfg.profile}")
        self.store.set_status_message(tr("nav_msg_aplicado").format(perfil=nome_perfil))
        return cfg

    def _on_aceitar(self) -> None:
        self.aplicar_configuracao()
        self.accept()

    def _on_cancelar(self) -> None:
        self.reject()
