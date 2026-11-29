# -*- coding: utf-8 -*-
"""
Botões de ferramenta estilo RadiAnt (`MultiButtonToolButton`) com atribuição direta
por clique Esquerdo, Meio ou Direito na barra principal e selos SVG de silhueta de mouse
com o botão ativo pintado (`mouse_left` azul `#00a8ff`, `mouse_middle` verde `#10b981`,
`mouse_right` âmbar `#f59e0b`).
"""
from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from PyQt6.QtCore import QObject, QPointF, QRectF, QSize, Qt, pyqtSignal
from PyQt6.QtGui import QBrush, QColor, QMouseEvent, QPainter, QPaintEvent, QPen, QPolygonF
from PyQt6.QtWidgets import QMenu, QStyle, QStyleOptionToolButton, QToolButton, QWidget

from core.navigation_bindings import MOUSE_BUTTON_FIELDS, NONE_ACTION, TOOL_NAME_TO_ACTION, MouseNavigationConfig
from core.viewer_store import ViewerStore
from traducoes import tr
from ui.mouse_quick_popover import MouseQuickPopover
from ui.responsive_top_bar import ICON_SIZE
from ui.toolbar_icons import obter_icone_toolbar, obter_svg_renderer_toolbar

_MOUSE_SVG_KEYS: Dict[str, str] = {
    "left": "mouse_left",
    "middle": "mouse_middle",
    "right": "mouse_right",
}

_BUTTON_TO_FIELD: Dict[Qt.MouseButton, str] = {
    Qt.MouseButton.LeftButton: "left_drag",
    Qt.MouseButton.MiddleButton: "middle_drag",
    Qt.MouseButton.RightButton: "right_drag",
}

_MODE_TO_ACTION: Dict[str, str] = {
    "W": "window_level",
    "Z": "zoom",
    "P": "pan",
}

_ACTION_TO_MODE: Dict[str, str] = {v: k for k, v in _MODE_TO_ACTION.items()}


def _button_label_human(button_id: str) -> str:
    if button_id == "left":
        return str(tr("mouse_btn_esq_nome"))
    if button_id == "right":
        return str(tr("mouse_btn_dir_nome"))
    return str(tr("mouse_btn_meio_nome"))


class MultiButtonToolButton(QToolButton):
    """
    Botão clínico da toolbar com atribuição direta ao mouse:
    - Clique Esquerdo -> `left_drag` (SVG `mouse_left` com botão esquerdo azul `#00a8ff`)
    - Clique do Meio -> `middle_drag` (SVG `mouse_middle` com scroll verde `#10b981`)
    - Clique Direito -> `right_drag` (SVG `mouse_right` com botão direito âmbar `#f59e0b`)
    Quando `split_menu=True` (`Janela`), clicar na seta `▾` (`SC_ToolButtonMenu`) abre
    o menu de presets CT/RM enquanto clicar no corpo atribui `window_level` ao botão clicado.
    """

    mouse_button_assigned = pyqtSignal(str, str)  # (field_name, action_id)

    def __init__(
        self,
        action_id: str,
        label_key: str,
        icon_name: str,
        tooltip_key: str,
        *,
        shortcut_hint: str = "",
        split_menu: bool = False,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.action_id: str = action_id
        self._label_key: str = label_key
        self._tooltip_key: str = tooltip_key
        self._shortcut_hint: str = shortcut_hint
        self._split_menu: bool = split_menu
        self._bound_buttons: Tuple[str, ...] = ()
        self._extra_tooltip_line: str = ""

        self.setObjectName(f"btn_tool_{action_id}")
        self.setText(tr(label_key))
        self.setIcon(obter_icone_toolbar(icon_name))
        self.setIconSize(ICON_SIZE)
        self.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.PreventContextMenu)
        self.setCheckable(True)
        self.setProperty("mouseBound", "none")

        if split_menu:
            self.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
            self.setProperty("splitMouseTool", True)

        self._atualizar_tooltip()

    @property
    def bound_buttons(self) -> Tuple[str, ...]:
        return self._bound_buttons

    @property
    def bound_mouse_svg_keys(self) -> Tuple[str, ...]:
        return tuple(_MOUSE_SVG_KEYS[b] for b in self._bound_buttons if b in _MOUSE_SVG_KEYS)

    def set_extra_tooltip_line(self, linha: str) -> None:
        self._extra_tooltip_line = str(linha or "").strip()
        self._atualizar_tooltip()

    def set_bound_buttons(self, buttons: Sequence[str]) -> None:
        ordem = ("left", "middle", "right")
        norm = tuple(b for b in ordem if b in buttons)
        self._bound_buttons = norm

        if not norm:
            prop_val = "none"
        elif len(norm) > 1:
            prop_val = "multi"
        else:
            prop_val = norm[0]

        if self.property("mouseBound") != prop_val:
            self.setProperty("mouseBound", prop_val)
            st = self.style()
            if st is not None:
                st.unpolish(self)
                st.polish(self)

        is_left = "left" in norm
        if self.isChecked() != is_left:
            self.blockSignals(True)
            self.setChecked(is_left)
            self.blockSignals(False)

        self._atualizar_tooltip()
        self.updateGeometry()
        self.update()

    def setMenu(self, menu: Optional[QMenu]) -> None:
        super().setMenu(menu)
        self.updateGeometry()
        self.update()

    def retraduzir(self) -> None:
        self.setText(tr(self._label_key))
        self._atualizar_tooltip()
        self.updateGeometry()
        self.update()

    def sizeHint(self) -> QSize:
        sz = super().sizeHint()
        n = len(self._bound_buttons)
        extra_badges = (n * 19 + max(0, n - 1) * 3 + 4) if n > 0 else 0
        extra_menu = 16 if (self._split_menu and self.menu() is not None) else 0
        min_text = 0
        if self.toolButtonStyle() != Qt.ToolButtonStyle.ToolButtonIconOnly and self.text():
            min_text = self.fontMetrics().horizontalAdvance(self.text()) + 6
        base_min = 32 + min_text + extra_badges + extra_menu
        return QSize(max(sz.width(), base_min), max(sz.height(), 36))

    def minimumSizeHint(self) -> QSize:
        return self.sizeHint()

    def _atualizar_tooltip(self) -> None:
        titulo = str(tr(self._tooltip_key))
        if self._shortcut_hint:
            titulo = f"{titulo} ({self._shortcut_hint})"
        linhas: List[str] = [titulo]
        if self._extra_tooltip_line:
            linhas.append(self._extra_tooltip_line)
        if self._bound_buttons:
            nomes = " · ".join(_button_label_human(b) for b in self._bound_buttons)
            linhas.append(str(tr("tip_tool_ativo_em")).format(botoes=nomes))
        dica_key = "tip_tool_radiant_split_hint" if self._split_menu else "tip_tool_radiant_hint"
        linhas.append(str(tr(dica_key)))
        self.setToolTip("\n".join(linhas))

    def _hit_menu_arrow(self, event: QMouseEvent) -> bool:
        if not self._split_menu or self.menu() is None:
            return False
        opt = QStyleOptionToolButton()
        self.initStyleOption(opt)
        st = self.style()
        if st is None:
            return False
        rect = st.subControlRect(
            QStyle.ComplexControl.CC_ToolButton,
            opt,
            QStyle.SubControl.SC_ToolButtonMenu,
            self,
        )
        return rect.isValid() and rect.contains(event.position().toPoint())

    def mousePressEvent(self, event: Optional[QMouseEvent]) -> None:
        if event is None:
            return
        btn = event.button()
        if btn == Qt.MouseButton.LeftButton and self._hit_menu_arrow(event):
            super().mousePressEvent(event)
            return
        campo = _BUTTON_TO_FIELD.get(btn)
        if campo is not None:
            event.accept()
            self.mouse_button_assigned.emit(campo, self.action_id)
            return
        super().mousePressEvent(event)

    def paintEvent(self, event: Optional[QPaintEvent]) -> None:
        super().paintEvent(event)
        painter = QPainter(self)
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

            right_limit = float(self.width()) - 3.0
            if self._split_menu and self.menu() is not None:
                right_limit = float(self.width()) - 18.0
                opt = QStyleOptionToolButton()
                self.initStyleOption(opt)
                st = self.style()
                if st is not None:
                    mrect = st.subControlRect(
                        QStyle.ComplexControl.CC_ToolButton,
                        opt,
                        QStyle.SubControl.SC_ToolButtonMenu,
                        self,
                    )
                    if mrect.isValid():
                        right_limit = float(mrect.left()) - 3.0
                        cx = float(mrect.center().x()) + 0.5
                        cy = float(mrect.center().y()) + 0.5
                        tri = QPolygonF(
                            [
                                QPointF(cx - 3.2, cy - 1.6),
                                QPointF(cx + 3.2, cy - 1.6),
                                QPointF(cx, cy + 2.4),
                            ]
                        )
                        painter.setPen(Qt.PenStyle.NoPen)
                        painter.setBrush(QBrush(QColor("#cbd5e1")))
                        painter.drawPolygon(tri)

            if self._bound_buttons:
                badge_w = 17.0
                badge_h = 22.0
                gap = 2.5
                n = len(self._bound_buttons)
                total_w = n * badge_w + max(0, n - 1) * gap
                start_x = max(1.0, right_limit - total_w - 1.0)
                y = max(1.0, (float(self.height()) - badge_h) * 0.5)
                border_cols = {"left": "#00a8ff", "middle": "#10b981", "right": "#f59e0b"}

                for idx, b_id in enumerate(self._bound_buttons):
                    svg_key = _MOUSE_SVG_KEYS.get(b_id, "mouse_left")
                    rect = QRectF(start_x + idx * (badge_w + gap), y, badge_w, badge_h)
                    painter.setPen(QPen(QColor(border_cols.get(b_id, "#334155")), 0.9))
                    painter.setBrush(QBrush(QColor(11, 15, 23, 235)))
                    painter.drawRoundedRect(rect, 4.0, 4.0)
                    svg_rect = rect.adjusted(1.2, 1.0, -1.2, -1.0)
                    svg_renderer = obter_svg_renderer_toolbar(svg_key)
                    if svg_renderer is not None:
                        svg_renderer.render(painter, svg_rect)
                    else:
                        obter_icone_toolbar(svg_key).paint(painter, svg_rect.toRect(), Qt.AlignmentFlag.AlignCenter)
        finally:
            painter.end()


class RadiAntMouseToolbarController(QObject):
    """
    Gerencia os 7 botões diretos estilo RadiAnt (`Janela`, `Zoom`, `Pan`, `Mira`,
    `Reslice`, `Régua`, `Elipse`) e o botão compacto `[🖱️ ▾]` (`MouseQuickPopover`),
    sincronizando micro-badges e persistência JSON em tempo real com o `ViewerStore`.
    """

    def __init__(
        self,
        store: ViewerStore,
        parent: QWidget,
        *,
        on_binding_applied: Optional[Callable[[str, str], None]] = None,
        persist_changes: bool = True,
        config_path: Optional[str] = None,
    ) -> None:
        super().__init__(parent)
        self.store = store
        self._on_binding_applied = on_binding_applied
        self._persist_changes = persist_changes
        self._config_path = config_path

        self.btn_window_level = MultiButtonToolButton(
            "window_level", "btn_janela_curto", "wl", "btn_presets",
            shortcut_hint="W · 1–6", split_menu=True, parent=parent,
        )
        self.btn_zoom = MultiButtonToolButton(
            "zoom", "btn_modo_zoom", "zoom", "tip_modo_zoom",
            shortcut_hint="Z", parent=parent,
        )
        self.btn_pan = MultiButtonToolButton(
            "pan", "btn_modo_pan", "pan", "tip_modo_pan",
            shortcut_hint="P", parent=parent,
        )
        self.btn_crosshair = MultiButtonToolButton(
            "crosshair", "btn_crosshair_curto", "crosshair", "btn_crosshair",
            shortcut_hint="C", parent=parent,
        )
        self.btn_reslice = MultiButtonToolButton(
            "reslice", "btn_reslice_curto", "reslice", "btn_reslice",
            parent=parent,
        )
        self.btn_regua = MultiButtonToolButton(
            "regua", "btn_regua_curto", "ruler", "btn_regua",
            shortcut_hint="L", parent=parent,
        )
        self.btn_elipse = MultiButtonToolButton(
            "elipse", "btn_elipse_curto", "ellipse", "btn_elipse",
            shortcut_hint="E", parent=parent,
        )

        self.buttons: Dict[str, MultiButtonToolButton] = {
            "window_level": self.btn_window_level,
            "zoom": self.btn_zoom,
            "pan": self.btn_pan,
            "crosshair": self.btn_crosshair,
            "reslice": self.btn_reslice,
            "regua": self.btn_regua,
            "elipse": self.btn_elipse,
        }
        for btn in self.buttons.values():
            btn.mouse_button_assigned.connect(self.atribuir_botao_mouse)

        self.btn_popover = QToolButton(parent)
        self.btn_popover.setObjectName("btn_mouse_popover")
        self.btn_popover.setIcon(obter_icone_toolbar("mouse"))
        self.btn_popover.setIconSize(ICON_SIZE)
        self.btn_popover.setText("▾")
        self.btn_popover.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.btn_popover.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_popover.setFixedHeight(34)
        self.btn_popover.clicked.connect(self._toggle_popover)

        self.popover = MouseQuickPopover(
            self.store,
            parent=parent,
            persist_changes=persist_changes,
            config_path=config_path,
        )

        self.store.navigation_config_changed.connect(self._on_estado_alterado)
        self.store.active_tool_changed.connect(self._on_estado_alterado)
        self.store.left_mouse_mode_changed.connect(self._on_estado_alterado)
        self.sincronizar_com_estado()

    def _toggle_popover(self) -> None:
        if self.popover.isVisible():
            self.popover.hide()
        else:
            self.popover.abrir_ancorado(self.btn_popover)

    def _on_estado_alterado(self, *_args: Any) -> None:
        self.sincronizar_com_estado()

    def atribuir_botao_mouse(self, campo: str, action_id: str) -> None:
        atual = self.store.get_navigation_config()
        valor = str(getattr(atual, campo, "") or "")
        efetiva = self._acao_efetiva_active_tool()
        ja_vinculado = valor == action_id or (valor == "active_tool" and efetiva == action_id)
        if campo in MOUSE_BUTTON_FIELDS and ja_vinculado:
            if valor == "active_tool" and TOOL_NAME_TO_ACTION.get(str(self.store.active_tool)) == action_id:
                self.store.set_active_tool("Normal")
            self.store.set_navigation_config(
                atual.with_button_action(campo, NONE_ACTION),
                persist=self._persist_changes,
                config_path=self._config_path,
            )
            if self._on_binding_applied is not None:
                self._on_binding_applied(campo, NONE_ACTION)
            return

        novo = atual.with_button_action(campo, action_id)
        if campo == "left_drag":
            modo = _ACTION_TO_MODE.get(action_id)
            if modo is not None:
                self.store.set_left_mouse_mode(modo)
                self.store.set_active_tool("Normal")
        self.store.set_navigation_config(
            novo,
            persist=self._persist_changes,
            config_path=self._config_path,
        )
        if self._on_binding_applied is not None:
            self._on_binding_applied(campo, action_id)

    def _acao_efetiva_active_tool(self) -> str:
        tool = str(getattr(self.store, "active_tool", "Normal") or "Normal")
        if tool != "Normal" and tool in TOOL_NAME_TO_ACTION:
            return TOOL_NAME_TO_ACTION[tool]
        modo = str(getattr(self.store, "left_mouse_mode", "W") or "W").upper()
        return _MODE_TO_ACTION.get(modo, "window_level")

    def sincronizar_com_estado(self) -> None:
        cfg: MouseNavigationConfig = self.store.get_navigation_config()
        efetiva_active = self._acao_efetiva_active_tool()

        for action_id, btn in self.buttons.items():
            bound = list(cfg.buttons_for_action(action_id))
            if cfg.left_drag == "active_tool" and efetiva_active == action_id and "left" not in bound:
                bound.insert(0, "left")
            if cfg.middle_drag == "active_tool" and efetiva_active == action_id and "middle" not in bound:
                bound.append("middle")
            if cfg.right_drag == "active_tool" and efetiva_active == action_id and "right" not in bound:
                bound.append("right")
            btn.set_bound_buttons(bound)

        perfil_lbl = tr(f"nav_perfil_curto_{cfg.profile}")
        self.btn_popover.setToolTip(tr("tip_pill_popover").format(perfil=perfil_lbl))

    def retraduzir(self) -> None:
        for btn in self.buttons.values():
            btn.retraduzir()
        self.popover.retraduzir()
        self.sincronizar_com_estado()
