# -*- coding: utf-8 -*-
"""
Módulo Configurável de Navegação e Mapeamento de Mouse do TatschViewer 2.0.

Define `MouseNavigationConfig` (serializável em JSON em `AppDataLocation/TatschViewer/navigation_bindings.json`),
os perfis clínicos prontos (`radiant` como padrão inicial, `ohif`, `horos`, `notebook`), validação/clamping de
parâmetros de ergonomia e resolução direta de ações de navegação e ferramentas clínicas por botão do mouse.
"""
from __future__ import annotations

import json
import logging
import os
from dataclasses import asdict, dataclass
from typing import Any, Dict, Mapping, Optional, Tuple

from PyQt6.QtCore import Qt

logger = logging.getLogger(__name__)

# Ações diretas de navegação 2D e ferramentas clínicas vinculáveis a qualquer botão
DIRECT_NAV_ACTIONS: Tuple[str, ...] = (
    "window_level",
    "zoom",
    "pan",
    "stack_scroll",
)

DIRECT_TOOL_ACTIONS: Tuple[str, ...] = (
    "crosshair",
    "reslice",
    "regua",
    "elipse",
    "bisturi",
    "semente",
)

ACTION_TO_TOOL_NAME: Dict[str, str] = {
    "crosshair": "Crosshair",
    "reslice": "Reslice",
    "regua": "Regua",
    "elipse": "Elipse",
    "bisturi": "Bisturi",
    "semente": "Semente",
}

TOOL_NAME_TO_ACTION: Dict[str, str] = {v: k for k, v in ACTION_TO_TOOL_NAME.items()}

# Ações válidas para gatilhos de arraste 2D
DRAG_ACTIONS: Tuple[str, ...] = (
    "active_tool",
    *DIRECT_NAV_ACTIONS,
    *DIRECT_TOOL_ACTIONS,
)

# Estado transitório de botão desvinculado via 2º clique (não persistido como ação no load)
NONE_ACTION: str = "none"
MOUSE_BUTTON_FIELDS: Tuple[str, ...] = ("left_drag", "right_drag", "middle_drag")

# Ações válidas para gatilhos da roda do mouse
WHEEL_ACTIONS: Tuple[str, ...] = (
    "scroll_slices",
    "zoom",
    "slab_thickness",
)

# Nomes canônicos dos perfis embutidos (RadiAnt é o padrão clínico inicial)
DEFAULT_PROFILE: str = "radiant"

PRESET_NAMES: Tuple[str, ...] = (
    "radiant",
    "ohif",
    "horos",
    "notebook",
)

DEFAULT_WL_SENSITIVITY: float = 2.0
DEFAULT_ZOOM_SENSITIVITY: float = 0.008
DEFAULT_DRAG_THRESHOLD_PX: int = 4
DEFAULT_STACK_SCROLL_PX_PER_SLICE: float = 6.0


def _clamp_float(val: Any, minimo: float, maximo: float, padrao: float) -> float:
    try:
        f = float(val)
    except (TypeError, ValueError):
        return padrao
    if f != f:  # NaN
        return padrao
    return max(minimo, min(maximo, f))


def _clamp_int(val: Any, minimo: int, maximo: int, padrao: int) -> int:
    try:
        i = int(round(float(val)))
    except (TypeError, ValueError):
        return padrao
    return max(minimo, min(maximo, i))


def _validar_drag(val: Any, padrao: str) -> str:
    s = str(val or "").strip().lower()
    return s if s in DRAG_ACTIONS else padrao


def _validar_wheel(val: Any, padrao: str) -> str:
    s = str(val or "").strip().lower()
    return s if s in WHEEL_ACTIONS else padrao


@dataclass(frozen=True)
class MouseNavigationConfig:
    """Configuração imutável e serializável do mapeamento de mouse 2D e ergonomia."""

    profile: str = DEFAULT_PROFILE
    left_drag: str = "window_level"
    right_drag: str = "zoom"
    middle_drag: str = "pan"
    shift_left_drag: str = "active_tool"
    ctrl_left_drag: str = "pan"
    wheel: str = "scroll_slices"
    ctrl_wheel: str = "zoom"
    wl_sensitivity: float = DEFAULT_WL_SENSITIVITY
    zoom_sensitivity: float = DEFAULT_ZOOM_SENSITIVITY
    invert_wheel: bool = False
    invert_zoom: bool = False
    drag_threshold_px: int = DEFAULT_DRAG_THRESHOLD_PX
    stack_scroll_px_per_slice: float = DEFAULT_STACK_SCROLL_PX_PER_SLICE

    def has_active_tool_binding(self) -> bool:
        """Retorna True se ao menos um botão/modificador delega para `active_tool`."""
        return "active_tool" in (
            self.left_drag,
            self.right_drag,
            self.middle_drag,
            self.shift_left_drag,
            self.ctrl_left_drag,
        )

    def has_direct_tool_action(self, action: str) -> bool:
        """Retorna True se `action` está atribuída diretamente a qualquer botão/modificador."""
        return action in (
            self.left_drag,
            self.right_drag,
            self.middle_drag,
            self.shift_left_drag,
            self.ctrl_left_drag,
        )

    def buttons_for_action(self, action: str) -> Tuple[str, ...]:
        """Retorna tupla ordenada (`left`, `middle`, `right`) dos botões vinculados a `action`."""
        res = []
        if self.left_drag == action:
            res.append("left")
        if self.middle_drag == action:
            res.append("middle")
        if self.right_drag == action:
            res.append("right")
        return tuple(res)

    def with_button_action(self, field_name: str, action: str) -> "MouseNavigationConfig":
        """Retorna nova configuração com `field_name` atribuído a `action` (ou `'none'`) e perfil re-detectado."""
        if field_name not in ("left_drag", "right_drag", "middle_drag", "shift_left_drag", "ctrl_left_drag"):
            return self
        if action == NONE_ACTION:
            if field_name not in MOUSE_BUTTON_FIELDS:
                return self
        elif action not in DRAG_ACTIONS:
            return self
        dados = self.to_dict()
        dados[field_name] = action
        dados["profile"] = "custom"
        parcial = MouseNavigationConfig(**dados)
        detected = parcial.detect_profile_name()
        if detected != parcial.profile:
            return MouseNavigationConfig(**{**parcial.to_dict(), "profile": detected})
        return parcial

    def resolve_drag_action(
        self,
        button: Qt.MouseButton,
        modifiers: Qt.KeyboardModifier = Qt.KeyboardModifier.NoModifier,
    ) -> Optional[str]:
        """Resolve a ação de arraste configurada para a combinação botão + modificadores."""
        if button == Qt.MouseButton.LeftButton:
            has_shift = bool(modifiers & Qt.KeyboardModifier.ShiftModifier)
            has_ctrl = bool(modifiers & Qt.KeyboardModifier.ControlModifier)
            if has_shift and not has_ctrl:
                return self.shift_left_drag
            if has_ctrl and not has_shift:
                return self.ctrl_left_drag
            return self.left_drag
        if button == Qt.MouseButton.RightButton:
            return self.right_drag
        if button == Qt.MouseButton.MiddleButton:
            return self.middle_drag
        return None

    def resolve_wheel_action(
        self,
        modifiers: Qt.KeyboardModifier = Qt.KeyboardModifier.NoModifier,
    ) -> str:
        """Resolve a ação da roda do mouse (`wheel` ou `ctrl_wheel`)."""
        if bool(modifiers & Qt.KeyboardModifier.ControlModifier):
            return self.ctrl_wheel
        return self.wheel

    @staticmethod
    def cursor_for_action(action: Optional[str]) -> Qt.CursorShape:
        """Retorna o cursor visual apropriado para a ação direta em execução."""
        if action == "window_level":
            return Qt.CursorShape.SizeAllCursor
        if action == "zoom":
            return Qt.CursorShape.SizeVerCursor
        if action == "pan":
            return Qt.CursorShape.ClosedHandCursor
        if action == "stack_scroll":
            return Qt.CursorShape.SplitVCursor
        if action in ("regua", "elipse", "semente", "crosshair"):
            return Qt.CursorShape.CrossCursor
        return Qt.CursorShape.ArrowCursor

    def bindings_tuple(self) -> Tuple[str, str, str, str, str, str, str]:
        return (
            self.left_drag,
            self.right_drag,
            self.middle_drag,
            self.shift_left_drag,
            self.ctrl_left_drag,
            self.wheel,
            self.ctrl_wheel,
        )

    def detect_profile_name(self) -> str:
        """Retorna o nome do preset correspondente aos bindings atuais ou `'custom'`."""
        atual = self.bindings_tuple()
        for nome in PRESET_NAMES:
            if NAVIGATION_PRESETS[nome].bindings_tuple() == atual:
                return nome
        return "custom"

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "MouseNavigationConfig":
        if not isinstance(data, Mapping):
            return preset_config(DEFAULT_PROFILE)

        raw_profile = str(data.get("profile", DEFAULT_PROFILE)).strip().lower()
        base = preset_config(raw_profile) if raw_profile in NAVIGATION_PRESETS else preset_config(DEFAULT_PROFILE)

        cfg = cls(
            profile=raw_profile if raw_profile in (*PRESET_NAMES, "custom") else "custom",
            left_drag=_validar_drag(data.get("left_drag", base.left_drag), base.left_drag),
            right_drag=_validar_drag(data.get("right_drag", base.right_drag), base.right_drag),
            middle_drag=_validar_drag(data.get("middle_drag", base.middle_drag), base.middle_drag),
            shift_left_drag=_validar_drag(data.get("shift_left_drag", base.shift_left_drag), base.shift_left_drag),
            ctrl_left_drag=_validar_drag(data.get("ctrl_left_drag", base.ctrl_left_drag), base.ctrl_left_drag),
            wheel=_validar_wheel(data.get("wheel", base.wheel), base.wheel),
            ctrl_wheel=_validar_wheel(data.get("ctrl_wheel", base.ctrl_wheel), base.ctrl_wheel),
            wl_sensitivity=_clamp_float(data.get("wl_sensitivity", base.wl_sensitivity), 0.2, 10.0, DEFAULT_WL_SENSITIVITY),
            zoom_sensitivity=_clamp_float(
                data.get("zoom_sensitivity", base.zoom_sensitivity), 0.001, 0.05, DEFAULT_ZOOM_SENSITIVITY
            ),
            invert_wheel=bool(data.get("invert_wheel", base.invert_wheel)),
            invert_zoom=bool(data.get("invert_zoom", base.invert_zoom)),
            drag_threshold_px=_clamp_int(
                data.get("drag_threshold_px", base.drag_threshold_px), 0, 32, DEFAULT_DRAG_THRESHOLD_PX
            ),
            stack_scroll_px_per_slice=_clamp_float(
                data.get("stack_scroll_px_per_slice", base.stack_scroll_px_per_slice),
                1.0,
                40.0,
                DEFAULT_STACK_SCROLL_PX_PER_SLICE,
            ),
        )
        detected = cfg.detect_profile_name()
        if cfg.profile != detected:
            return cls(**{**cfg.to_dict(), "profile": detected})
        return cfg


# Perfis clínicos prontos
NAVIGATION_PRESETS: Dict[str, MouseNavigationConfig] = {
    "radiant": MouseNavigationConfig(
        profile="radiant",
        left_drag="window_level",
        right_drag="zoom",
        middle_drag="pan",
        shift_left_drag="active_tool",
        ctrl_left_drag="pan",
        wheel="scroll_slices",
        ctrl_wheel="zoom",
    ),
    "ohif": MouseNavigationConfig(
        profile="ohif",
        left_drag="active_tool",
        right_drag="zoom",
        middle_drag="pan",
        shift_left_drag="active_tool",
        ctrl_left_drag="active_tool",
        wheel="scroll_slices",
        ctrl_wheel="zoom",
    ),
    "horos": MouseNavigationConfig(
        profile="horos",
        left_drag="active_tool",
        right_drag="pan",
        middle_drag="stack_scroll",
        shift_left_drag="window_level",
        ctrl_left_drag="zoom",
        wheel="scroll_slices",
        ctrl_wheel="zoom",
    ),
    "notebook": MouseNavigationConfig(
        profile="notebook",
        left_drag="active_tool",
        right_drag="window_level",
        middle_drag="pan",
        shift_left_drag="zoom",
        ctrl_left_drag="pan",
        wheel="scroll_slices",
        ctrl_wheel="zoom",
    ),
}


def preset_config(
    profile_name: str,
    *,
    preserve_ergonomics_from: Optional[MouseNavigationConfig] = None,
) -> MouseNavigationConfig:
    """Retorna uma configuração de perfil pronto (opcionalmente preservando sensibilidades/inversões)."""
    key = str(profile_name or DEFAULT_PROFILE).strip().lower()
    base = NAVIGATION_PRESETS.get(key, NAVIGATION_PRESETS[DEFAULT_PROFILE])
    if preserve_ergonomics_from is None:
        return base
    return MouseNavigationConfig(
        profile=base.profile,
        left_drag=base.left_drag,
        right_drag=base.right_drag,
        middle_drag=base.middle_drag,
        shift_left_drag=base.shift_left_drag,
        ctrl_left_drag=base.ctrl_left_drag,
        wheel=base.wheel,
        ctrl_wheel=base.ctrl_wheel,
        wl_sensitivity=preserve_ergonomics_from.wl_sensitivity,
        zoom_sensitivity=preserve_ergonomics_from.zoom_sensitivity,
        invert_wheel=preserve_ergonomics_from.invert_wheel,
        invert_zoom=preserve_ergonomics_from.invert_zoom,
        drag_threshold_px=preserve_ergonomics_from.drag_threshold_px,
        stack_scroll_px_per_slice=preserve_ergonomics_from.stack_scroll_px_per_slice,
    )


def resolve_navigation_config_path(custom_path: Optional[str] = None) -> str:
    """Resolve `AppDataLocation/TatschViewer/navigation_bindings.json`."""
    if custom_path:
        parent = os.path.dirname(os.path.abspath(custom_path))
        if parent:
            os.makedirs(parent, exist_ok=True)
        return custom_path

    base_dir = ""
    try:
        from PyQt6.QtCore import QStandardPaths

        base_dir = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppDataLocation)
    except Exception:
        base_dir = ""

    if not base_dir:
        base_dir = os.path.join(os.path.expanduser("~"), ".tatschviewer")

    app_dir = base_dir if "TatschViewer" in base_dir else os.path.join(base_dir, "TatschViewer")
    os.makedirs(app_dir, exist_ok=True)
    return os.path.join(app_dir, "navigation_bindings.json")


def save_navigation_config(
    config: MouseNavigationConfig,
    path: Optional[str] = None,
) -> str:
    """Persiste `MouseNavigationConfig` em JSON de forma atômica."""
    target = resolve_navigation_config_path(path)
    tmp_path = f"{target}.tmp"
    with open(tmp_path, "w", encoding="utf-8") as fh:
        json.dump(config.to_dict(), fh, indent=2, ensure_ascii=False)
    os.replace(tmp_path, target)
    return target


def load_navigation_config(path: Optional[str] = None) -> MouseNavigationConfig:
    """Carrega `MouseNavigationConfig` do disco ou retorna o perfil padrão `radiant`."""
    try:
        target = resolve_navigation_config_path(path)
        if not os.path.exists(target):
            return preset_config(DEFAULT_PROFILE)
        with open(target, "r", encoding="utf-8") as fh:
            raw = json.load(fh)
        return MouseNavigationConfig.from_dict(raw)
    except Exception as exc:
        logger.warning("Falha ao carregar navigation_bindings.json; restaurando perfil RadiAnt: %s", exc)
        return preset_config(DEFAULT_PROFILE)
