# -*- coding: utf-8 -*-
"""
Testes de regressão das ferramentas interativas 2D/3D (Bisturi 3D, CropBox,
Crosshair, Reslice, Régua, Elipse) e paridade entre `FiltroEventosDicom` (2D)
e `FiltroEventosDicom3D` (3D), incluindo inicialização lazy do viewport 3D.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, List, Tuple
from unittest.mock import MagicMock

import numpy as np
import pytest
from PyQt6.QtCore import QPointF, Qt
from PyQt6.QtWidgets import QApplication
from vtkmodules.vtkRenderingCore import vtkRenderWindow, vtkRenderer

from core.volume_bridge import VolumeGeometry, numpy_to_vtk_image
from core.vtk_bootstrap import bootstrap_vtk_factories
from navegacao.coordenador import CoordenadorNavegacao
from navegacao.filtros_eventos import FiltroEventosDicom, FiltroEventosDicom3D


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    bootstrap_vtk_factories()
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    assert isinstance(app, QApplication)
    return app


@dataclass
class _FakeMouseEvent:
    x: float
    y: float
    _button: Qt.MouseButton = Qt.MouseButton.LeftButton
    _buttons: Qt.MouseButton = Qt.MouseButton.LeftButton
    _modifiers: Qt.KeyboardModifier = Qt.KeyboardModifier.NoModifier

    def button(self) -> Qt.MouseButton:
        return self._button

    def buttons(self) -> Qt.MouseButton:
        return self._buttons

    def modifiers(self) -> Qt.KeyboardModifier:
        return self._modifiers

    def position(self) -> QPointF:
        return QPointF(self.x, self.y)


class _StubInteractor:
    """Interactor leve compatível com InteractorProtocol usando vtkRenderer real (sem abrir janela)."""

    def __init__(self, width: int = 400, height: int = 400, dpr: float = 1.0) -> None:
        self._width = width
        self._height = height
        self._dpr = dpr
        self.renderer = vtkRenderer()
        self.render_window = MagicMock()
        renderers_col = MagicMock()
        renderers_col.GetFirstRenderer.return_value = self.renderer
        self.render_window.GetRenderers.return_value = renderers_col
        self.cursor: Any = Qt.CursorShape.ArrowCursor
        self.style: Any = None
        self.mouse_tracking: bool = False
        self._filters: List[Any] = []

    def GetRenderWindow(self) -> Any:
        return self.render_window

    def SetInteractorStyle(self, style: Any) -> None:
        self.style = style

    def Disable(self) -> None:
        pass

    def setMouseTracking(self, enable: bool) -> None:
        self.mouse_tracking = enable

    def setCursor(self, cursor: Any) -> None:
        self.cursor = cursor

    def devicePixelRatioF(self) -> float:
        return self._dpr

    def height(self) -> int:
        return self._height

    def installEventFilter(self, obj: Any) -> None:
        self._filters.append(obj)

    def removeEventFilter(self, obj: Any) -> None:
        if obj in self._filters:
            self._filters.remove(obj)


def _criar_volume_teste(valor: int = 300) -> Any:
    arr = np.full((12, 16, 16), valor, dtype=np.int16)
    geom = VolumeGeometry.create(
        spacing=(1.0, 1.0, 2.0),
        origin_lps=(0.0, 0.0, 0.0),
        direction_lps=(1, 0, 0, 0, 1, 0, 0, 0, 1),
    )
    return numpy_to_vtk_image(arr, geom)


def test_bisturi_ciclo_completo_em_filtro_2d_e_3d_incluindo_recorte_e_limpeza(qapp: QApplication) -> None:
    """Regressão para AttributeError('FiltroEventosDicom' has no attribute 'bisturi_poly')."""
    vol = _criar_volume_teste(valor=400)
    coord = CoordenadorNavegacao()

    inter_2d = _StubInteractor(width=300, height=300, dpr=1.0)
    inter_3d = _StubInteractor(width=300, height=300, dpr=1.0)

    # Configura câmera real no renderer 2D para que OperadorBisturi projete DisplayToWorld
    rw_real = vtkRenderWindow()
    rw_real.SetOffScreenRendering(1)
    rw_real.SetSize(300, 300)
    rw_real.AddRenderer(inter_2d.renderer)
    inter_2d.render_window.Render.side_effect = lambda: None

    coord.navegador_2d.configurar_mpr(vol, {"Axial": inter_2d.renderer})
    coord.navegador_3d.configurar_3d(vol, inter_3d.renderer)

    filtro_2d = FiltroEventosDicom(
        "Axial",
        coord.navegador_2d,
        inter_2d,
        coordenador=coord,
    )
    filtro_3d = FiltroEventosDicom3D(
        coord.navegador_3d,
        inter_3d,
        coordenador=coord,
    )
    coord.filtros_eventos = {"Axial": filtro_2d, "3D": filtro_3d}

    # 1. Verifica pipeline visual 2D completo inicializado em AMBOS os filtros (2D e 3D)
    for f in (filtro_2d, filtro_3d):
        assert hasattr(f, "bisturi_pontos")
        assert hasattr(f, "bisturi_poly")
        assert hasattr(f, "bisturi_actor")
        assert f._bisturi_coord.GetCoordinateSystemAsString() == "Display"
        assert f.arrastando_bisturi is False

    # 2. Ciclo completo no filtro 2D: press -> move -> release
    filtro_2d.ferramenta_ativa = "Bisturi"
    ferr = filtro_2d.ferramenta_atual

    assert ferr.on_mouse_press(_FakeMouseEvent(100, 100), filtro_2d) is True
    assert filtro_2d.arrastando_bisturi is True
    assert inter_2d.renderer.HasViewProp(filtro_2d.bisturi_actor)

    assert ferr.on_mouse_move(_FakeMouseEvent(200, 100), filtro_2d) is True
    assert ferr.on_mouse_move(_FakeMouseEvent(200, 200), filtro_2d) is True
    assert ferr.on_mouse_move(_FakeMouseEvent(100, 200), filtro_2d) is True
    assert filtro_2d.bisturi_poly.GetNumberOfPoints() == 4
    assert filtro_2d.bisturi_poly.GetNumberOfLines() == 1

    assert ferr.on_mouse_release(_FakeMouseEvent(100, 200), filtro_2d) is True
    assert filtro_2d.arrastando_bisturi is False
    # Polígono fechado (4 pontos + retorno ao ponto inicial = 5)
    assert len(coord.pontos_corte) == 5
    assert coord.pontos_corte[0] == coord.pontos_corte[-1]
    assert coord.renderer_corte is inter_2d.renderer
    assert filtro_2d.bisturi_poly.GetNumberOfPoints() == 5

    # 3. Aplicar corte (fallback síncrono) e verificar limpeza visual automática
    coord.aplicar_bisturi(cortar_fora=False)
    assert coord.pontos_corte == []
    assert coord.renderer_corte is None
    assert not inter_2d.renderer.HasViewProp(filtro_2d.bisturi_actor)
    assert filtro_2d.bisturi_poly.GetNumberOfPoints() == 0
    assert hasattr(coord, "volume_original_bisturi")

    # 4. Novo traço no filtro 3D após resetar e checar limpeza cruzada entre viewports
    coord.resetar_bisturi()
    filtro_3d.ferramenta_ativa = "Bisturi"
    ferr_3d = filtro_3d.ferramenta_atual
    assert ferr_3d.on_mouse_press(_FakeMouseEvent(50, 50), filtro_3d) is True
    assert ferr_3d.on_mouse_move(_FakeMouseEvent(150, 50), filtro_3d) is True
    assert ferr_3d.on_mouse_move(_FakeMouseEvent(100, 150), filtro_3d) is True
    assert ferr_3d.on_mouse_release(_FakeMouseEvent(100, 150), filtro_3d) is True
    assert inter_3d.renderer.HasViewProp(filtro_3d.bisturi_actor)
    assert len(coord.pontos_corte) == 4

    # Iniciar novo traço no 2D deve limpar o contorno pendente do 3D automaticamente
    assert ferr.on_mouse_press(_FakeMouseEvent(10, 10), filtro_2d) is True
    assert not inter_3d.renderer.HasViewProp(filtro_3d.bisturi_actor)
    assert filtro_3d.bisturi_poly.GetNumberOfPoints() == 0

    # Reset limpa tudo mesmo sem corte aplicado
    coord.limpar_bisturi_todas_telas(render=True)
    assert not inter_2d.renderer.HasViewProp(filtro_2d.bisturi_actor)
    assert filtro_2d.bisturi_poly.GetNumberOfPoints() == 0
    assert coord.pontos_corte == []

    rw_real.Finalize()


def test_bisturi_propagado_quando_viewport_3d_nasce_via_lazy_init(qapp: QApplication) -> None:
    """Garante que se o Bisturi for ativado antes do 3D lazy nascer, o filtro 3D já herda Bisturi."""
    from exibicao.layout_4_up import Layout4Up

    vol1 = _criar_volume_teste(valor=100)
    vol2 = _criar_volume_teste(valor=250)

    lay = Layout4Up()
    lay.aplicar_modo_visualizacao("3-up")  # 3D oculto (lazy)
    coord = CoordenadorNavegacao()
    coord.inicializar_visualizacao(vol1, lay.visoes)

    assert "3D" not in coord.filtros_eventos
    assert coord._3d_inicializado is False

    # Troca de série enquanto 3D ainda é lazy atualiza a referência
    coord.atualizar_volume_referencia(vol2)
    coord.filtros_eventos["Axial"].ferramenta_ativa = "Bisturi"

    # Agora o 3D é inicializado sob demanda (ex.: ao abrir Dissecção 3D)
    assert coord.garantir_3d_inicializado() is True
    assert "3D" in coord.filtros_eventos
    assert coord.filtros_eventos["3D"].ferramenta_ativa == "Bisturi"
    assert coord.navegador_3d.volume_ator.GetMapper().GetInput() is vol2

    for q in lay.visoes.values():
        q.interactor.Finalize()
    lay.close()


def test_outras_ferramentas_2d_3d_sem_atributos_faltando_com_coordenador_injetado(qapp: QApplication) -> None:
    """Valida CropBox, Crosshair, Reslice, Régua e Elipse em FiltroEventosDicom com parent=None."""
    from manipulacao_da_imagem.crosshair import OperadorCrosshair
    from manipulacao_da_imagem.mip import OperadorProjecao

    vol = _criar_volume_teste(valor=200)
    coord = CoordenadorNavegacao()

    inter_ax = _StubInteractor()
    inter_cor = _StubInteractor()
    inter_sag = _StubInteractor()
    renderers = {"Axial": inter_ax.renderer, "Coronal": inter_cor.renderer, "Sagital": inter_sag.renderer}
    coord.navegador_2d.configurar_mpr(vol, renderers)
    coord.operador_projecao = OperadorProjecao(coord.navegador_2d.mappers, renderers, vol.GetBounds())
    coord.operador_crosshair = OperadorCrosshair()
    coord.operador_crosshair.inicializar(renderers)

    # parent=None de propósito para garantir zero dependência de filtro.parent()
    filtro = FiltroEventosDicom(
        "Axial",
        coord.navegador_2d,
        inter_ax,
        operador_interacao_reslice=coord.operador_interacao_reslice,
        parent=None,
        coordenador=coord,
    )
    coord.filtros_eventos["Axial"] = filtro

    # Substitui picker por posição controlada no centro do volume
    cx, cy, cz = vol.GetCenter()
    filtro.picker = MagicMock()
    filtro.picker.GetPickPosition.return_value = (cx, cy, cz)

    # 1. Crosshair (press -> move -> release)
    filtro.modo_crosshair = True
    assert filtro.ferramenta_atual.on_mouse_press(_FakeMouseEvent(100, 100), filtro) is True
    assert filtro.arrastando_crosshair is True
    assert filtro.ferramenta_atual.on_mouse_move(_FakeMouseEvent(110, 110), filtro) is True
    assert filtro.ferramenta_atual.on_mouse_release(_FakeMouseEvent(110, 110), filtro) is True
    assert filtro.arrastando_crosshair is False
    filtro.modo_crosshair = False

    # 2. CropBox (hover -> press -> move -> release)
    mock_widget = MagicMock()
    mock_widget.GetEnabled.return_value = True
    mock_rep = MagicMock()
    mock_rep.GetBounds.return_value = (cx - 10.0, cx + 10.0, cy - 10.0, cy + 10.0, cz - 10.0, cz + 10.0)
    mock_widget.GetRepresentation.return_value = mock_rep
    setattr(coord.navegador_2d, "crop_widgets", {"Axial": mock_widget})

    filtro.ferramenta_ativa = "CropBox"
    filtro.picker.GetPickPosition.return_value = (cx - 10.0, cy, cz)
    assert filtro.ferramenta_atual.on_mouse_move(
        _FakeMouseEvent(100, 100, _button=Qt.MouseButton.NoButton, _buttons=Qt.MouseButton.NoButton), filtro
    ) is False
    assert filtro.ferramenta_atual.on_mouse_press(_FakeMouseEvent(100, 100), filtro) is True
    assert filtro.drag_crop_index == 0
    filtro.picker.GetPickPosition.return_value = (cx - 12.0, cy, cz)
    assert filtro.ferramenta_atual.on_mouse_move(_FakeMouseEvent(98, 100), filtro) is True
    assert filtro.ferramenta_atual.on_mouse_release(_FakeMouseEvent(98, 100), filtro) is True
    assert filtro.drag_crop_index is None

    # 3. Reslice (hover -> press no centro -> move -> release)
    filtro.ferramenta_ativa = "Reslice"
    filtro.picker.GetPickPosition.return_value = (cx, cy, cz)
    assert filtro.ferramenta_atual.on_mouse_move(
        _FakeMouseEvent(100, 100, _button=Qt.MouseButton.NoButton, _buttons=Qt.MouseButton.NoButton), filtro
    ) is True
    assert filtro.ferramenta_atual.on_mouse_press(_FakeMouseEvent(100, 100), filtro) is True
    assert filtro.alvo_reslice == "Centro"
    assert filtro.ferramenta_atual.on_mouse_move(_FakeMouseEvent(105, 105), filtro) is True
    assert filtro.ferramenta_atual.on_mouse_release(_FakeMouseEvent(105, 105), filtro) is True
    assert filtro.alvo_reslice is None

    # 4. Régua e Elipse (press -> move -> release) com parent=None
    filtro.ferramenta_ativa = "Regua"
    assert filtro.ferramenta_atual.on_mouse_press(_FakeMouseEvent(50, 50), filtro) is True
    filtro.picker.GetPickPosition.return_value = (cx + 10.0, cy, cz)
    assert filtro.ferramenta_atual.on_mouse_move(_FakeMouseEvent(80, 50), filtro) is True
    assert filtro.ferramenta_atual.on_mouse_release(_FakeMouseEvent(80, 50), filtro) is True
    assert len(coord.coordenador_medidas.medidas) == 1

    filtro.ferramenta_ativa = "Elipse"
    filtro.picker.GetPickPosition.return_value = (cx, cy, cz)
    assert filtro.ferramenta_atual.on_mouse_press(_FakeMouseEvent(60, 60), filtro) is True
    filtro.picker.GetPickPosition.return_value = (cx + 5.0, cy, cz)
    assert filtro.ferramenta_atual.on_mouse_move(_FakeMouseEvent(75, 60), filtro) is True
    assert filtro.ferramenta_atual.on_mouse_release(_FakeMouseEvent(75, 60), filtro) is True
    assert len(coord.coordenador_medidas.medidas) == 2
