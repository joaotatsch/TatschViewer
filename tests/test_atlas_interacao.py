# -*- coding: utf-8 -*-
"""
Testes automatizados do conflito de clique esquerdo vs navegação e hover do Atlas Educativo:
1. Clique curto (`<= 6 px`) com `left_drag == "window_level"` (ou `"zoom"`) dispara `atlas_pick`
   e NÃO modifica W/L nem ParallelScale da câmera.
2. Arraste (`> 6 px`) com `left_drag == "window_level"` modifica W/L normalmente e NÃO dispara `atlas_pick`.
3. `Alt + Clique Esquerdo` com `left_drag == "regua"` dispara `atlas_pick` sem acionar régua;
   clique normal sem `Alt` aciona régua sem disparar `atlas_pick`.
4. Hover (`NoButton`) atualiza `lbl_hover_cursor` na sidebar sem alterar a estrutura fixada e limpa no `Leave`.
"""
from __future__ import annotations

import time
from typing import Any, List
from unittest.mock import MagicMock

import numpy as np
import pytest
from PyQt6.QtCore import QEvent, QObject, QPointF, Qt
from PyQt6.QtWidgets import QApplication
from vtkmodules.vtkRenderingCore import vtkRenderWindow, vtkRenderer

from controladores.gerenciador_atlas import GerenciadorAtlas
from core.atlas_mni_builder import MNI_BRAIN_BOUNDS_RAS
from core.navigation_bindings import MouseNavigationConfig, preset_config
from core.viewer_store import ViewerStore
from core.volume_bridge import VolumeGeometry, numpy_to_vtk_image
from core.vtk_bootstrap import bootstrap_vtk_factories
from navegacao.coordenador import CoordenadorNavegacao
from navegacao.filtros_eventos import FiltroEventosDicom
from ui.atlas_sidebar import ALIGNMENT_MODE_FAST, AtlasEducationalSidebar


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
        self._x = x
        self._y = y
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
        return QPointF(self._x, self._y)


class _StubInteractor(QObject):
    def __init__(self, width: int = 400, height: int = 400) -> None:
        super().__init__()
        self._width = width
        self._height = height
        self.renderer = vtkRenderer()
        self.render_window = vtkRenderWindow()
        self.render_window.SetOffScreenRendering(1)
        self.render_window.SetSize(width, height)
        self.render_window.AddRenderer(self.renderer)

    def GetRenderWindow(self) -> Any:
        return self.render_window

    def SetInteractorStyle(self, _style: Any) -> None:
        pass

    def setMouseTracking(self, _enable: bool) -> None:
        pass

    def setCursor(self, _cursor: Any) -> None:
        pass

    def Disable(self) -> None:
        pass

    def devicePixelRatioF(self) -> float:
        return 1.0

    def width(self) -> int:
        return self._width

    def height(self) -> int:
        return self._height

    def installEventFilter(self, _obj: Any) -> None:
        pass

    def removeEventFilter(self, _obj: Any) -> None:
        pass


def _criar_cenario(qapp: QApplication) -> tuple[Any, CoordenadorNavegacao, FiltroEventosDicom, _StubInteractor, List[tuple[float, float, float]]]:
    store = ViewerStore()
    sidebar = AtlasEducationalSidebar()
    arr = np.full((32, 40, 40), 40, dtype=np.int16)
    vol = numpy_to_vtk_image(arr, VolumeGeometry.create((4.0, 4.0, 4.0), (-80, -80, -64), (1, 0, 0, 0, 1, 0, 0, 0, 1)))

    class _Host:
        def __init__(self) -> None:
            self.store = store
            self.atlas_sidebar = sidebar
            self.dock_atlas = None
            self.btn_atlas = None
            self.vtk_image_ativa = vol
            self._np_view_ref = None
            self._prop_dicom_ref = {"Modality": "MR"}
            self.coordenador_exibicao = None
            self.coordenador_navegacao: Any = None
            self.gerenciador_atlas: Any = None

        def is_sincronizacao_ativa(self) -> bool:
            return False

        def sincronizar_rolagem_global(self, *_args: Any, **_kwargs: Any) -> None:
            pass

    host: Any = _Host()
    coord = CoordenadorNavegacao(viewer_host=host)
    host.coordenador_navegacao = coord
    inter: Any = _StubInteractor()
    coord.navegador_2d.configurar_mpr(vol, {"Axial": inter.renderer})
    inter.renderer.GetActiveCamera().SetParallelScale(90.0)
    coord.navegador_2d.atualizar_janelamento("Axial", 80.0, 40.0)

    ga = GerenciadorAtlas(host)
    ga.definir_modo_alinhamento(ALIGNMENT_MODE_FAST)
    ga.alternar_modo_atlas(True)
    assert ga._engine is not None
    ga._engine.registrar_volume(None, MNI_BRAIN_BOUNDS_RAS, modality="MR")
    host.gerenciador_atlas = ga

    picks: List[tuple[float, float, float]] = []
    orig_pick = ga.on_clique_mundo

    def _spy_pick(wx: float, wy: float, wz: float, visao: str = "Axial") -> bool:
        picks.append((wx, wy, wz))
        return orig_pick(wx, wy, wz, visao=visao)

    ga.on_clique_mundo = _spy_pick  # type: ignore[method-assign]
    filtro = FiltroEventosDicom("Axial", coord.navegador_2d, inter, coordenador=coord, viewer_host=host, store=store)
    filtro._ultimo_hover_hud_ts = time.monotonic() + 100.0  # isola teste de hover do HUD
    qapp.processEvents()
    return host, coord, filtro, inter, picks


def test_clique_curto_vs_arraste_wl_e_zoom_com_atlas_ativo(qapp: QApplication) -> None:
    """Clique curto (`<= 6 px`) em W/L ou Zoom dispara `atlas_pick` sem alterar W/L nem Zoom; arraste (`> 6 px`) altera W/L e NÃO dispara pick."""
    host, coord, filtro, inter, picks = _criar_cenario(qapp)
    try:
        # 1. left_drag == "window_level": tap de 5 px <= 6 px -> atlas_pick SIM, W/L intocado
        host.store.set_navigation_config(preset_config("radiant"), persist=False)
        prop = coord.navegador_2d.atores["Axial"].GetProperty()
        ww0, wl0 = float(prop.GetColorWindow()), float(prop.GetColorLevel())

        filtro.eventFilter(inter, _StubMouseEvent(QEvent.Type.MouseButtonPress, 200, 200))
        filtro.eventFilter(inter, _StubMouseEvent(QEvent.Type.MouseMove, 203, 204))  # 5.0 px <= 6 px
        assert float(prop.GetColorWindow()) == pytest.approx(ww0)
        assert float(prop.GetColorLevel()) == pytest.approx(wl0)
        filtro.eventFilter(
            inter,
            _StubMouseEvent(QEvent.Type.MouseButtonRelease, 203, 204, Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton),
        )
        assert len(picks) == 1
        assert float(prop.GetColorWindow()) == pytest.approx(ww0)
        assert float(prop.GetColorLevel()) == pytest.approx(wl0)

        # 2. left_drag == "window_level": arraste > 6 px -> modifica W/L e NÃO dispara atlas_pick
        picks.clear()
        filtro.eventFilter(inter, _StubMouseEvent(QEvent.Type.MouseButtonPress, 200, 200))
        filtro.eventFilter(inter, _StubMouseEvent(QEvent.Type.MouseMove, 224, 210))
        filtro.eventFilter(
            inter,
            _StubMouseEvent(QEvent.Type.MouseButtonRelease, 224, 210, Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton),
        )
        assert picks == []
        assert float(prop.GetColorWindow()) != pytest.approx(ww0) or float(prop.GetColorLevel()) != pytest.approx(wl0)

        # 3. left_drag == "zoom": clique curto <= 4 px -> atlas_pick SIM, ParallelScale intocada
        picks.clear()
        cfg_zoom: MouseNavigationConfig = preset_config("radiant").with_button_action("left_drag", "zoom")
        host.store.set_navigation_config(cfg_zoom, persist=False)
        cam = inter.renderer.GetActiveCamera()
        scale0 = float(cam.GetParallelScale())
        filtro.eventFilter(inter, _StubMouseEvent(QEvent.Type.MouseButtonPress, 180, 180))
        filtro.eventFilter(inter, _StubMouseEvent(QEvent.Type.MouseMove, 181, 183))  # ~3.16 px <= 4 px
        assert float(cam.GetParallelScale()) == pytest.approx(scale0)
        filtro.eventFilter(
            inter,
            _StubMouseEvent(QEvent.Type.MouseButtonRelease, 181, 183, Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton),
        )
        assert len(picks) == 1
        assert float(cam.GetParallelScale()) == pytest.approx(scale0)
    finally:
        inter.render_window.Finalize()
        host.atlas_sidebar.close()


def test_alt_clique_esquerdo_com_regua_e_hover_throttled(qapp: QApplication) -> None:
    """`Alt + Clique Esquerdo` com régua dispara Atlas sem criar régua; clique normal cria régua; hover atualiza `lbl_hover_cursor` sem mudar seleção."""
    host, coord, filtro, inter, picks = _criar_cenario(qapp)
    try:
        cfg_regua = preset_config("radiant").with_button_action("left_drag", "regua")
        host.store.set_navigation_config(cfg_regua, persist=False)

        # 1. Alt + Clique Esquerdo em régua -> dispara atlas_pick, NÃO inicia régua
        filtro.eventFilter(
            inter,
            _StubMouseEvent(QEvent.Type.MouseButtonPress, 200, 200, Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.AltModifier),
        )
        assert filtro.arrastando_regua is False
        filtro.eventFilter(
            inter,
            _StubMouseEvent(QEvent.Type.MouseButtonRelease, 200, 200, Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.AltModifier),
        )
        assert len(picks) == 1
        assert filtro.arrastando_regua is False

        # 2. Clique esquerdo normal em régua -> aciona régua e NÃO dispara atlas_pick
        picks.clear()
        filtro.eventFilter(inter, _StubMouseEvent(QEvent.Type.MouseButtonPress, 200, 200))
        assert filtro.arrastando_regua is True
        filtro.eventFilter(
            inter,
            _StubMouseEvent(QEvent.Type.MouseButtonRelease, 210, 210, Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton),
        )
        assert picks == []
        assert filtro.arrastando_regua is False

        # 3. Hover throttled atualiza lbl_hover_cursor sem alterar seleção fixada
        host.gerenciador_atlas.on_clique_mundo(-34.0, -20.0, 56.0, visao="Axial")
        titulo_fixado = host.atlas_sidebar.lbl_estrutura_nome.text()
        assert "Área Motora Primária" in titulo_fixado

        # Move sem clique após janela de throttle expirar exatamente sobre Caudado (-13, 12, 8) mm
        from navegacao.hit_test_2d import world_to_display_xy

        inter.renderer.ResetCamera()
        coord.navegador_2d.planos["Axial"].SetOrigin(0.0, 0.0, 8.0)
        disp = world_to_display_xy(inter.renderer, (-13.0, 12.0, 8.0))
        assert disp is not None
        rw_h = int(inter.render_window.GetSize()[1])
        x_qt, y_qt = float(disp[0]), float(rw_h - 1) - float(disp[1])
        filtro._ultimo_hover_atlas_ts = 0.0
        filtro.eventFilter(
            inter,
            _StubMouseEvent(QEvent.Type.MouseMove, x_qt, y_qt, Qt.MouseButton.NoButton, Qt.MouseButton.NoButton),
        )
        # Card fixado não muda com hover!
        assert host.atlas_sidebar.lbl_estrutura_nome.text() == titulo_fixado
        assert host.atlas_sidebar.lbl_hover_cursor.text().startswith("Sob o cursor: ")
        assert host.atlas_sidebar.lbl_hover_cursor.text() != "Sob o cursor: —"

        # Leave limpa indicador de hover
        filtro.eventFilter(inter, QEvent(QEvent.Type.Leave))
        assert host.atlas_sidebar.lbl_hover_cursor.text() == "Sob o cursor: —"
    finally:
        inter.render_window.Finalize()
        host.atlas_sidebar.close()
