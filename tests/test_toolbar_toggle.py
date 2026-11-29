# -*- coding: utf-8 -*-
"""
Testes automatizados do comportamento consistente de toggle (1º clique ativa, 2º desativa)
nos botões da toolbar (`tests/test_toolbar_toggle.py`).
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, List, Optional, Tuple
from unittest.mock import MagicMock

import numpy as np
import pytest
from PyQt6.QtCore import QEvent, QObject, QPointF, Qt, QTimer
from PyQt6.QtGui import QMouseEvent
from PyQt6.QtWidgets import QApplication, QStyle, QStyleOptionToolButton
from vtkmodules.vtkRenderingCore import vtkRenderWindow, vtkRenderer

from controladores.gerenciador_atlas import GerenciadorAtlas
from core.atlas_mni_builder import MNI_BRAIN_BOUNDS_RAS
from core.navigation_bindings import NONE_ACTION, MouseNavigationConfig, preset_config
from core.volume_bridge import VolumeGeometry, numpy_to_vtk_image
from core.vtk_bootstrap import bootstrap_vtk_factories
from interface import MainWindow
from navegacao.coordenador import CoordenadorNavegacao
from navegacao.filtro_eventos_3d import FiltroEventosDicom3D
from navegacao.filtros_eventos import FiltroEventosDicom
from ui.atlas_sidebar import ALIGNMENT_MODE_FAST


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    bootstrap_vtk_factories()
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    assert isinstance(app, QApplication)
    return app


class _StubMouseEvent(QEvent):
    def __init__(
        self,
        ev_type: QEvent.Type,
        x: float,
        y: float,
        button: Qt.MouseButton = Qt.MouseButton.LeftButton,
        buttons: Qt.MouseButton = Qt.MouseButton.LeftButton,
        modifiers: Qt.KeyboardModifier = Qt.KeyboardModifier.NoModifier,
    ) -> None:
        super().__init__(ev_type)
        self._pos = QPointF(x, y)
        self._button = button
        self._buttons = buttons
        self._mods = modifiers

    def button(self) -> Qt.MouseButton:
        return self._button

    def buttons(self) -> Qt.MouseButton:
        return self._buttons

    def modifiers(self) -> Qt.KeyboardModifier:
        return self._mods

    def position(self) -> QPointF:
        return self._pos


class _StubInteractor(QObject):
    def __init__(self) -> None:
        super().__init__()
        self.renderer = vtkRenderer()
        self.render_window = vtkRenderWindow()
        self.render_window.SetOffScreenRendering(1)
        self.render_window.SetSize(400, 400)
        self.render_window.AddRenderer(self.renderer)
        self.cursor: Optional[Qt.CursorShape] = None

    def GetRenderWindow(self) -> vtkRenderWindow:
        return self.render_window

    def SetInteractorStyle(self, _s: Any) -> None:
        pass

    def setMouseTracking(self, _v: bool) -> None:
        pass

    def setCursor(self, cursor: Qt.CursorShape) -> None:
        self.cursor = cursor

    def Disable(self) -> None:
        pass

    def devicePixelRatioF(self) -> float:
        return 1.0

    def width(self) -> int:
        return 400

    def height(self) -> int:
        return 400

    def installEventFilter(self, _obj: Any) -> None:
        pass

    def removeEventFilter(self, _obj: Any) -> None:
        pass


def _click_widget(widget: Any, button: Qt.MouseButton, pos: Optional[QPointF] = None) -> None:
    pt = pos if pos is not None else QPointF(max(4.0, widget.width() * 0.3), max(4.0, widget.height() * 0.5))
    ev = QMouseEvent(
        QEvent.Type.MouseButtonPress,
        pt,
        widget.mapToGlobal(pt.toPoint()).toPointF(),
        button,
        button,
        Qt.KeyboardModifier.NoModifier,
    )
    widget.mousePressEvent(ev)


def _setup_win(tmp_path: Path, qapp: QApplication) -> Any:
    win: Any = MainWindow()
    cfg_json = tmp_path / "toggle_bindings.json"
    ctrl = win.mouse_tool_controller
    ctrl._config_path = str(cfg_json)
    ctrl.popover._config_path = str(cfg_json)
    win.store.set_navigation_config(preset_config("radiant"), persist=False)
    win.resize(1366, 768)
    win.show()
    qapp.processEvents()
    return win


def test_toggle_primeiro_e_segundo_clique_botoes_mouse_e_seta_janela(qapp: QApplication, tmp_path: Path) -> None:
    """1º clique vincula e exibe badge; 2º clique no mesmo botão desvincula para `'none'`, mantendo outros botões e seta `▾`."""
    win = _setup_win(tmp_path, qapp)
    try:
        ctrl = win.mouse_tool_controller
        assert ctrl.btn_window_level.bound_buttons == ("left",)
        assert ctrl.btn_zoom.bound_buttons == ("right",)
        assert ctrl.btn_pan.bound_buttons == ("middle",)

        # 2º clique esquerdo em Janela -> desvincula esquerdo para "none", remove badge e destaque
        _click_widget(ctrl.btn_window_level, Qt.MouseButton.LeftButton)
        assert win.store.get_navigation_config().left_drag == NONE_ACTION
        assert ctrl.btn_window_level.bound_buttons == ()
        assert ctrl.btn_window_level.property("mouseBound") == "none"
        assert ctrl.btn_window_level.isChecked() is False

        # 3º clique esquerdo em Janela -> reativa normalmente
        _click_widget(ctrl.btn_window_level, Qt.MouseButton.LeftButton)
        assert win.store.get_navigation_config().left_drag == "window_level"
        assert ctrl.btn_window_level.bound_buttons == ("left",)
        assert ctrl.btn_window_level.isChecked() is True

        # Mesma ferramenta em Esquerdo e Direito -> 2º clique esquerdo remove só o esquerdo
        _click_widget(ctrl.btn_zoom, Qt.MouseButton.LeftButton)
        assert ctrl.btn_zoom.bound_buttons == ("left", "right")
        _click_widget(ctrl.btn_zoom, Qt.MouseButton.LeftButton)
        assert win.store.get_navigation_config().left_drag == NONE_ACTION
        assert win.store.get_navigation_config().right_drag == "zoom"
        assert ctrl.btn_zoom.bound_buttons == ("right",)
        assert ctrl.btn_zoom.isChecked() is False

        # 2º clique direito em Zoom -> desvincula também o direito
        _click_widget(ctrl.btn_zoom, Qt.MouseButton.RightButton)
        assert win.store.get_navigation_config().right_drag == NONE_ACTION
        assert ctrl.btn_zoom.bound_buttons == ()
        assert ctrl.btn_zoom.property("mouseBound") == "none"

        # Seta `▾` de Janela abre presets sem desvincular botão ativo
        _click_widget(ctrl.btn_window_level, Qt.MouseButton.LeftButton)
        opt = QStyleOptionToolButton()
        ctrl.btn_window_level.initStyleOption(opt)
        st = ctrl.btn_window_level.style()
        assert st is not None
        menu_rect = st.subControlRect(QStyle.ComplexControl.CC_ToolButton, opt, QStyle.SubControl.SC_ToolButtonMenu, ctrl.btn_window_level)
        menu_presets = ctrl.btn_window_level.menu()
        assert menu_rect.isValid() and menu_presets is not None

        assigned: List[Tuple[str, str]] = []
        opened: List[bool] = []
        ctrl.btn_window_level.mouse_button_assigned.connect(lambda f, a: assigned.append((f, a)))

        def _on_show() -> None:
            opened.append(True)
            QTimer.singleShot(0, menu_presets.close)

        menu_presets.aboutToShow.connect(_on_show)
        _click_widget(ctrl.btn_window_level, Qt.MouseButton.LeftButton, QPointF(float(menu_rect.center().x()), float(menu_rect.center().y())))
        assert opened == [True]
        assert assigned == []
        assert win.store.get_navigation_config().left_drag == "window_level"
    finally:
        win.close()
        win.deleteLater()


def test_botao_desativado_none_no_op_e_atlas_pick(qapp: QApplication, tmp_path: Path) -> None:
    """Botão em `'none'` não altera W/L, Zoom, Pan nem cria medição; com Atlas aberto, clique esquerdo dispara `atlas_pick`."""
    win = _setup_win(tmp_path, qapp)
    inter = _StubInteractor()
    try:
        ctrl = win.mouse_tool_controller
        arr = np.full((16, 40, 40), 120, dtype=np.int16)
        vol = numpy_to_vtk_image(arr, VolumeGeometry.create((4.0, 4.0, 4.0), (-80, -80, -32), (1, 0, 0, 0, 1, 0, 0, 0, 1)))
        coord = CoordenadorNavegacao(viewer_host=win)
        coord.navegador_2d.configurar_mpr(vol, {"Axial": inter.renderer})
        filtro: Any = FiltroEventosDicom("Axial", coord.navegador_2d, inter, coordenador=coord, viewer_host=win, store=win.store)
        coord.filtros_eventos["Axial"] = filtro
        win.coordenador_navegacao = coord

        # Desvincula botão esquerdo (window_level -> none) e direito (zoom -> none)
        _click_widget(ctrl.btn_window_level, Qt.MouseButton.LeftButton)
        _click_widget(ctrl.btn_zoom, Qt.MouseButton.RightButton)
        assert win.store.get_navigation_config().left_drag == NONE_ACTION
        assert win.store.get_navigation_config().right_drag == NONE_ACTION

        prop = coord.navegador_2d.atores["Axial"].GetProperty()
        ww0, wl0 = float(prop.GetColorWindow()), float(prop.GetColorLevel())
        cam = inter.renderer.GetActiveCamera()
        sc0, pos0 = float(cam.GetParallelScale()), tuple(cam.GetPosition())

        assert filtro.eventFilter(inter, _StubMouseEvent(QEvent.Type.MouseButtonPress, 120, 120)) is True
        assert filtro.eventFilter(inter, _StubMouseEvent(QEvent.Type.MouseMove, 170, 150)) is True
        assert filtro.eventFilter(inter, _StubMouseEvent(QEvent.Type.MouseButtonRelease, 170, 150, Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton)) is True
        assert float(prop.GetColorWindow()) == pytest.approx(ww0)
        assert float(prop.GetColorLevel()) == pytest.approx(wl0)
        assert tuple(cam.GetPosition()) == pos0

        assert filtro.eventFilter(inter, _StubMouseEvent(QEvent.Type.MouseButtonPress, 120, 120, Qt.MouseButton.RightButton, Qt.MouseButton.RightButton)) is True
        assert filtro.eventFilter(inter, _StubMouseEvent(QEvent.Type.MouseMove, 120, 180, Qt.MouseButton.NoButton, Qt.MouseButton.RightButton)) is True
        assert filtro.eventFilter(inter, _StubMouseEvent(QEvent.Type.MouseButtonRelease, 120, 180, Qt.MouseButton.RightButton, Qt.MouseButton.NoButton)) is True
        assert float(cam.GetParallelScale()) == pytest.approx(sc0)

        # Liga Régua no esquerdo e desliga no 2º clique -> arraste não deve criar medição
        _click_widget(ctrl.btn_regua, Qt.MouseButton.LeftButton)
        _click_widget(ctrl.btn_regua, Qt.MouseButton.LeftButton)
        assert win.store.get_navigation_config().left_drag == NONE_ACTION
        filtro.eventFilter(inter, _StubMouseEvent(QEvent.Type.MouseButtonPress, 100, 100))
        filtro.eventFilter(inter, _StubMouseEvent(QEvent.Type.MouseButtonRelease, 140, 100, Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton))
        assert len(coord.coordenador_medidas.medidas) == 0

        # Filtro 3D também consome botão em "none"
        f3d = FiltroEventosDicom3D(MagicMock(), inter, coordenador=coord)
        assert f3d.eventFilter(inter, _StubMouseEvent(QEvent.Type.MouseButtonPress, 100, 100)) is True
        assert f3d.eventFilter(inter, _StubMouseEvent(QEvent.Type.MouseMove, 130, 130)) is True
        assert f3d.eventFilter(inter, _StubMouseEvent(QEvent.Type.MouseButtonRelease, 130, 130, Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton)) is True

        # Com Atlas Educativo aberto e esquerdo em "none", clique curto continua disparando atlas_pick
        ga = GerenciadorAtlas(win)
        ga.definir_modo_alinhamento(ALIGNMENT_MODE_FAST)
        ga.alternar_modo_atlas(True)
        assert ga._engine is not None
        ga._engine.registrar_volume(None, MNI_BRAIN_BOUNDS_RAS, modality="MR")
        win.gerenciador_atlas = ga

        picks: List[Tuple[float, float, float]] = []
        orig_pick = ga.on_clique_mundo

        def _spy_pick(wx: float, wy: float, wz: float, visao: str = "Axial") -> bool:
            picks.append((wx, wy, wz))
            return orig_pick(wx, wy, wz, visao=visao)

        ga.on_clique_mundo = _spy_pick  # type: ignore[method-assign]
        filtro.eventFilter(inter, _StubMouseEvent(QEvent.Type.MouseButtonPress, 200, 200))
        filtro.eventFilter(inter, _StubMouseEvent(QEvent.Type.MouseButtonRelease, 202, 202, Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton))
        assert len(picks) == 1

        picks.clear()
        ga.definir_visibilidade_overlay(False)
        filtro.eventFilter(inter, _StubMouseEvent(QEvent.Type.MouseButtonPress, 200, 200))
        filtro.eventFilter(inter, _StubMouseEvent(QEvent.Type.MouseButtonRelease, 201, 201, Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton))
        assert picks == []
    finally:
        win.close()
        inter.render_window.Finalize()
        win.deleteLater()


def test_desativar_mira_reslice_sync_atlas_e_persistencia(qapp: QApplication, tmp_path: Path) -> None:
    """2º clique em Mira/Reslice limpa modo ao desvincular último botão; Sync/Atlas alternam; load ignora `'none'`."""
    win = _setup_win(tmp_path, qapp)
    inter = _StubInteractor()
    try:
        ctrl = win.mouse_tool_controller
        arr = np.full((16, 32, 32), 50, dtype=np.int16)
        vol = numpy_to_vtk_image(arr, VolumeGeometry.create((4.0, 4.0, 4.0), (-64, -64, -32), (1, 0, 0, 0, 1, 0, 0, 0, 1)))
        coord = CoordenadorNavegacao(viewer_host=win)
        coord.navegador_2d.configurar_mpr(vol, {"Axial": inter.renderer})
        coord.operador_crosshair = MagicMock()
        coord.operador_crosshair.ator = MagicMock()
        coord.operador_projecao = MagicMock()
        filtro = FiltroEventosDicom("Axial", coord.navegador_2d, inter, coordenador=coord, viewer_host=win, store=win.store)
        coord.filtros_eventos["Axial"] = filtro
        win.coordenador_navegacao = coord

        # Mira vinculada no esquerdo -> depois no direito também
        _click_widget(ctrl.btn_crosshair, Qt.MouseButton.LeftButton)
        filtro.modo_crosshair = True
        _click_widget(ctrl.btn_crosshair, Qt.MouseButton.RightButton)
        # Desvincula apenas o esquerdo -> ainda há vínculo no direito, então Mira segue visível
        _click_widget(ctrl.btn_crosshair, Qt.MouseButton.LeftButton)
        coord.operador_crosshair.ator.SetVisibility.assert_called_with(True)
        # Desvincula o último botão (direito) -> modo e ator da Mira desligam
        _click_widget(ctrl.btn_crosshair, Qt.MouseButton.RightButton)
        assert win.store.get_navigation_config().right_drag == NONE_ACTION
        assert filtro.modo_crosshair is False
        coord.operador_crosshair.ator.SetVisibility.assert_called_with(False)

        # Reslice: 1º clique ativa, 2º desativa operador de projeção
        _click_widget(ctrl.btn_reslice, Qt.MouseButton.LeftButton)
        coord.operador_projecao.set_reslice_ativo.assert_called_with(True)
        _click_widget(ctrl.btn_reslice, Qt.MouseButton.LeftButton)
        assert win.store.get_navigation_config().left_drag == NONE_ACTION
        coord.operador_projecao.set_reslice_ativo.assert_called_with(False)

        # Sync e Atlas: 1º clique liga, 2º clique desliga
        assert win.btn_sync_scroll.isChecked() is False
        win.btn_sync_scroll.click()
        assert win.btn_sync_scroll.isChecked() is True and win.is_sincronizacao_ativa() is True
        win.btn_sync_scroll.click()
        assert win.btn_sync_scroll.isChecked() is False and win.is_sincronizacao_ativa() is False

        assert win.btn_atlas.isChecked() is False
        win.btn_atlas.click()
        assert win.btn_atlas.isChecked() is True and win.gerenciador_atlas.ativo is True
        win.btn_atlas.click()
        assert win.btn_atlas.isChecked() is False and win.gerenciador_atlas.ativo is False

        # Reabertura do programa não persiste "none"
        restored = MouseNavigationConfig.from_dict({"profile": "custom", "left_drag": NONE_ACTION, "right_drag": NONE_ACTION, "middle_drag": NONE_ACTION})
        assert (restored.left_drag, restored.right_drag, restored.middle_drag) == ("window_level", "zoom", "pan")
        cfg_base = preset_config("radiant")
        assert cfg_base.with_button_action("shift_left_drag", NONE_ACTION) == cfg_base
    finally:
        win.close()
        inter.render_window.Finalize()
        win.deleteLater()
