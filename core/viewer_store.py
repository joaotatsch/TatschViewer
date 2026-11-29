# -*- coding: utf-8 -*-
"""
Single Source of Truth (`ViewerStore`) para o estado clínico e de UI do TatschViewer 2.0.

Centraliza estado observável com sinais Qt tipados:
- estudo / lista de séries e série ativa (global e por viewport)
- layout ativo, viewport focado, ferramenta ativa e modo do botão esquerdo (`W`/`Z`/`P`)
- projeção (`Normal`/`MIP`/`MinIP`/`Average`) + espessura do slab
- sincronização anatômica (`sync_scroll`) e visibilidade de overlays
- janelamento (`WW`/`WL`) e registro de tarefas assíncronas ativas
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

from PyQt6.QtCore import QObject, pyqtSignal

from core.navigation_bindings import (
    MouseNavigationConfig,
    preset_config,
    save_navigation_config,
)


@dataclass(frozen=True)
class ViewerStateSnapshot:
    active_directory: str
    active_series_id: str
    layout_mode: str
    active_viewport_name: str
    active_tool: str
    left_mouse_mode: str
    projection_mode: str
    slab_thickness_mm: float
    sync_scroll_enabled: bool
    overlays_visible: bool
    window_width: float
    window_level: float
    series_count: int
    active_jobs_count: int
    navigation_profile: str = "radiant"


class ViewerStore(QObject):
    """Store reativo central com sinais tipados e mutações idempotentes."""

    series_list_changed = pyqtSignal(list)
    active_series_changed = pyqtSignal(str)
    layout_mode_changed = pyqtSignal(str)
    active_viewport_changed = pyqtSignal(str)
    active_tool_changed = pyqtSignal(str)
    left_mouse_mode_changed = pyqtSignal(str)
    projection_changed = pyqtSignal(str, float)
    sync_scroll_changed = pyqtSignal(bool)
    overlays_visibility_changed = pyqtSignal(bool)
    window_level_changed = pyqtSignal(float, float)
    navigation_config_changed = pyqtSignal(object)
    status_message_changed = pyqtSignal(str)
    jobs_changed = pyqtSignal(int)

    def __init__(
        self,
        parent: Optional[QObject] = None,
        navigation_config: Optional[MouseNavigationConfig] = None,
    ) -> None:
        super().__init__(parent if isinstance(parent, QObject) else None)
        self.active_directory: str = ""
        self.series_list: List[Dict[str, Any]] = []
        self.active_series_id: str = ""
        self.active_metadata: Dict[str, Any] = {}
        self.viewport_series: Dict[str, str] = {}

        self.layout_mode: str = "3-up-1plus2"
        self.layout_explicitly_chosen: bool = False
        self.active_viewport_name: str = ""

        self.active_tool: str = "Normal"
        self.left_mouse_mode: str = "W"

        self.projection_mode: str = "Normal"
        self.slab_thickness_mm: float = 0.0
        self.last_mip_thickness_mm: int = 20

        self.sync_scroll_enabled: bool = False
        self.overlays_visible: bool = True

        self.window_width: float = 2000.0
        self.window_level: float = 400.0
        self.navigation_config: MouseNavigationConfig = (
            navigation_config if navigation_config is not None else preset_config("radiant")
        )

        self.active_jobs: Dict[str, str] = {}

    def set_series_list(self, directory: str, series: List[Dict[str, Any]]) -> None:
        self.active_directory = directory
        self.series_list = list(series)
        self.series_list_changed.emit(self.series_list)

    def set_active_series(self, series_id: str, metadata: Optional[Dict[str, Any]] = None) -> None:
        mudou = series_id != self.active_series_id
        self.active_series_id = series_id
        if metadata is not None:
            self.active_metadata = dict(metadata)
        if mudou:
            self.active_series_changed.emit(series_id)

    def set_viewport_series(self, viewport_name: str, series_id: str) -> None:
        self.viewport_series[viewport_name] = series_id

    def get_pinned_series_ids(self) -> List[str]:
        """Retorna todos os `series_id` atualmente exibidos em algum viewport ou série ativa."""
        pinned: List[str] = []
        if self.active_series_id:
            pinned.append(self.active_series_id)
        for sid in self.viewport_series.values():
            if sid and sid not in pinned:
                pinned.append(sid)
        return pinned

    def set_layout_mode(self, mode: str, explicit: Optional[bool] = None) -> None:
        if explicit is not None:
            self.layout_explicitly_chosen = explicit
        if mode != self.layout_mode:
            self.layout_mode = mode
            self.layout_mode_changed.emit(mode)

    def set_active_viewport(self, viewport_name: str) -> None:
        if viewport_name != self.active_viewport_name:
            self.active_viewport_name = viewport_name
            self.active_viewport_changed.emit(viewport_name)

    def set_active_tool(self, tool_name: str) -> None:
        if tool_name != self.active_tool:
            self.active_tool = tool_name
            self.active_tool_changed.emit(tool_name)

    def set_left_mouse_mode(self, mode: str) -> None:
        norm = mode.upper()
        if norm not in ("W", "Z", "P"):
            return
        if norm != self.left_mouse_mode:
            self.left_mouse_mode = norm
            self.left_mouse_mode_changed.emit(norm)

    def set_projection(self, mode: str, thickness_mm: float) -> None:
        thick = max(0.0, float(thickness_mm))
        if mode != "Normal" and thick > 0.0:
            self.last_mip_thickness_mm = max(1, int(round(thick)))
        mudou = (mode != self.projection_mode) or (abs(thick - self.slab_thickness_mm) > 1e-6)
        self.projection_mode = mode
        self.slab_thickness_mm = thick
        if mudou:
            self.projection_changed.emit(mode, thick)

    def set_sync_scroll(self, enabled: bool) -> None:
        val = bool(enabled)
        if val != self.sync_scroll_enabled:
            self.sync_scroll_enabled = val
            self.sync_scroll_changed.emit(val)

    def set_overlays_visible(self, visible: bool) -> None:
        val = bool(visible)
        if val != self.overlays_visible:
            self.overlays_visible = val
            self.overlays_visibility_changed.emit(val)

    def set_window_level(self, ww: float, wl: float) -> None:
        ww_f = max(1e-6, float(ww))
        wl_f = float(wl)
        if abs(ww_f - self.window_width) > 1e-6 or abs(wl_f - self.window_level) > 1e-6:
            self.window_width = ww_f
            self.window_level = wl_f
            self.window_level_changed.emit(ww_f, wl_f)

    def get_navigation_config(self) -> MouseNavigationConfig:
        return self.navigation_config

    def set_navigation_config(
        self,
        config: MouseNavigationConfig,
        *,
        persist: bool = False,
        config_path: Optional[str] = None,
    ) -> None:
        mudou = config != self.navigation_config
        self.navigation_config = config
        if persist:
            save_navigation_config(config, config_path)
        if mudou or persist:
            self.navigation_config_changed.emit(config)

    def set_status_message(self, message: str) -> None:
        self.status_message_changed.emit(message)

    def register_job(self, job_id: str, label: str) -> None:
        self.active_jobs[job_id] = label
        self.jobs_changed.emit(len(self.active_jobs))

    def finish_job(self, job_id: str) -> None:
        if job_id in self.active_jobs:
            del self.active_jobs[job_id]
            self.jobs_changed.emit(len(self.active_jobs))

    def get_window_level(self) -> Tuple[float, float]:
        return (self.window_width, self.window_level)

    def snapshot(self) -> ViewerStateSnapshot:
        return ViewerStateSnapshot(
            active_directory=self.active_directory,
            active_series_id=self.active_series_id,
            layout_mode=self.layout_mode,
            active_viewport_name=self.active_viewport_name,
            active_tool=self.active_tool,
            left_mouse_mode=self.left_mouse_mode,
            projection_mode=self.projection_mode,
            slab_thickness_mm=self.slab_thickness_mm,
            sync_scroll_enabled=self.sync_scroll_enabled,
            overlays_visible=self.overlays_visible,
            window_width=self.window_width,
            window_level=self.window_level,
            series_count=len(self.series_list),
            active_jobs_count=len(self.active_jobs),
            navigation_profile=self.navigation_config.profile,
        )
