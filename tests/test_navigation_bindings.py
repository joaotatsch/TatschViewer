# -*- coding: utf-8 -*-
"""
Testes unitários e de integração do Módulo Configurável de Navegação e Mapeamento de Mouse:
- Serialização, persistência JSON e clamping de `MouseNavigationConfig`
- Perfis prontos (`ohif`, `radiant`, `horos`, `notebook`) + sinal ao vivo no `ViewerStore`
- Despacho dinâmico em `FiltroEventosDicom` (botão direito/meio/esquerdo/modificadores/roda,
  ações diretas mesmo com Régua ativa, limiar `drag_threshold_px`, cursores dinâmicos e inversões)
- Diálogo `NavigationSettingsDialog` (perfis, alerta não-bloqueante sem `active_tool`, restaurar padrão)
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, List
from unittest.mock import MagicMock

import numpy as np
import pytest
from PyQt6.QtCore import QEvent, QObject, QPoint, QPointF, Qt
from PyQt6.QtWidgets import QApplication
from vtkmodules.vtkRenderingCore import vtkRenderer

from core.navigation_bindings import (
    MouseNavigationConfig,
    load_navigation_config,
    preset_config,
    save_navigation_config,
)
from core.viewer_store import ViewerStore
from core.volume_bridge import VolumeGeometry, numpy_to_vtk_image
from core.vtk_bootstrap import bootstrap_vtk_factories
from manipulacao_da_imagem.mip import OperadorProjecao
from navegacao.coordenador import CoordenadorNavegacao
from navegacao.filtros_eventos import FiltroEventosDicom
from ui.navigation_settings_dialog import NavigationSettingsDialog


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
        self._modifiers = modifiers

    def button(self) -> Qt.MouseButton:
        return self._button

    def buttons(self) -> Qt.MouseButton:
        return self._buttons

    def modifiers(self) -> Qt.KeyboardModifier:
        return self._modifiers

    def position(self) -> QPointF:
        return QPointF(self._x, self._y)


class _StubWheelEvent(QEvent):
    def __init__(
        self,
        delta_y: int,
        modifiers: Qt.KeyboardModifier = Qt.KeyboardModifier.NoModifier,
    ) -> None:
        super().__init__(QEvent.Type.Wheel)
        self._delta_y = delta_y
        self._modifiers = modifiers

    def angleDelta(self) -> QPoint:
        return QPoint(0, self._delta_y)

    def modifiers(self) -> Qt.KeyboardModifier:
        return self._modifiers


class _StubInteractor(QObject):
    def __init__(self, height: int = 400) -> None:
        super().__init__()
        self._height = height
        self.renderer = vtkRenderer()
        self.render_window = MagicMock()
        col = MagicMock()
        col.GetFirstRenderer.return_value = self.renderer
        self.render_window.GetRenderers.return_value = col
        self.cursor: Any = Qt.CursorShape.ArrowCursor
        self.style: Any = None

    def GetRenderWindow(self) -> Any:
        return self.render_window

    def SetInteractorStyle(self, style: Any) -> None:
        self.style = style

    def Disable(self) -> None:
        pass

    def setMouseTracking(self, enable: bool) -> None:
        pass

    def setCursor(self, cursor: Any) -> None:
        self.cursor = cursor

    def devicePixelRatioF(self) -> float:
        return 1.0

    def height(self) -> int:
        return self._height

    def installEventFilter(self, obj: Any) -> None:
        pass

    def removeEventFilter(self, obj: Any) -> None:
        pass


def _criar_cenario_2d(store: ViewerStore) -> tuple[CoordenadorNavegacao, FiltroEventosDicom, _StubInteractor]:
    arr = np.full((20, 32, 32), 250, dtype=np.int16)
    geom = VolumeGeometry.create((1.0, 1.0, 2.0), (0.0, 0.0, 0.0), (1, 0, 0, 0, 1, 0, 0, 0, 1))
    vol = numpy_to_vtk_image(arr, geom)

    inter_ax = _StubInteractor()
    inter_cor = _StubInteractor()
    inter_sag = _StubInteractor()
    renderers = {"Axial": inter_ax.renderer, "Coronal": inter_cor.renderer, "Sagital": inter_sag.renderer}

    host = MagicMock()
    host.store = store
    host.coordenador_exibicao.widget_layout_ativo.visoes = {}
    host.is_sincronizacao_ativa.return_value = False

    coord = CoordenadorNavegacao(viewer_host=host)
    coord.navegador_2d.configurar_mpr(vol, renderers)
    coord.operador_projecao = OperadorProjecao(coord.navegador_2d.mappers, renderers, vol.GetBounds())

    filtro = FiltroEventosDicom(
        "Axial",
        coord.navegador_2d,
        inter_ax,
        coordenador=coord,
        viewer_host=host,
        store=store,
    )
    coord.filtros_eventos["Axial"] = filtro
    cx, cy, cz = vol.GetCenter()
    filtro.picker = MagicMock()
    filtro.picker.GetPickPosition.return_value = (cx, cy, cz)
    return coord, filtro, inter_ax


def test_serializacao_persistencia_e_perfis_mouse_navigation_config(tmp_path: Path) -> None:
    # Verifica cada perfil pronto
    ohif = preset_config("ohif")
    assert (ohif.left_drag, ohif.right_drag, ohif.middle_drag, ohif.wheel, ohif.ctrl_wheel) == (
        "active_tool",
        "zoom",
        "pan",
        "scroll_slices",
        "zoom",
    )
    radiant = preset_config("radiant")
    assert (radiant.left_drag, radiant.right_drag, radiant.middle_drag, radiant.wheel, radiant.ctrl_wheel) == (
        "window_level",
        "zoom",
        "pan",
        "scroll_slices",
        "zoom",
    )
    assert radiant.has_active_tool_binding() is True

    horos = preset_config("horos")
    assert (horos.left_drag, horos.right_drag, horos.shift_left_drag, horos.ctrl_left_drag, horos.wheel) == (
        "active_tool",
        "pan",
        "window_level",
        "zoom",
        "scroll_slices",
    )

    notebook = preset_config("notebook")
    assert (notebook.left_drag, notebook.right_drag, notebook.shift_left_drag, notebook.ctrl_left_drag, notebook.wheel) == (
        "active_tool",
        "window_level",
        "zoom",
        "pan",
        "scroll_slices",
    )

    # Roundtrip JSON em arquivo customizado + clamping de parâmetros inválidos
    cfg_custom = MouseNavigationConfig(
        profile="custom",
        left_drag="active_tool",
        right_drag="window_level",
        middle_drag="stack_scroll",
        shift_left_drag="zoom",
        ctrl_left_drag="pan",
        wheel="scroll_slices",
        ctrl_wheel="slab_thickness",
        wl_sensitivity=3.5,
        zoom_sensitivity=0.012,
        invert_wheel=True,
        invert_zoom=True,
        drag_threshold_px=6,
    )
    json_file = tmp_path / "navigation_bindings.json"
    saved = save_navigation_config(cfg_custom, str(json_file))
    assert Path(saved).exists()

    loaded = load_navigation_config(str(json_file))
    assert loaded == cfg_custom
    assert loaded.profile == "custom"

    # Arquivo corrompido cai com segurança no perfil RadiAnt padrão
    corrupt_file = tmp_path / "corrupt.json"
    corrupt_file.write_text("{json invalido", encoding="utf-8")
    assert load_navigation_config(str(corrupt_file)) == preset_config("radiant")

    # Clamping e sanitização de ações desconhecidas
    sanitized = MouseNavigationConfig.from_dict(
        {
            "left_drag": "acao_invalida",
            "wl_sensitivity": 999.0,
            "zoom_sensitivity": -5.0,
            "drag_threshold_px": 100,
        }
    )
    assert sanitized.left_drag == "window_level"
    assert sanitized.wl_sensitivity == pytest.approx(10.0)
    assert sanitized.zoom_sensitivity == pytest.approx(0.001)
    assert sanitized.drag_threshold_px == 32


def test_filtro_eventos_despacho_ohif_radiant_notebook_horos_com_regua_ativa(qapp: QApplication) -> None:
    store = ViewerStore()
    recebidos: List[str] = []
    store.navigation_config_changed.connect(lambda c: recebidos.append(c.profile))

    coord, filtro, inter = _criar_cenario_2d(store)

    # Ativa Régua na toolbar — ações diretas no botão Direito/Meio devem funcionar mesmo assim!
    filtro.ferramenta_ativa = "Regua"

    # 1. Perfil OHIF: Botão Direito faz Zoom mesmo com Régua ativa
    store.set_navigation_config(preset_config("ohif"))
    cam = inter.renderer.GetActiveCamera()
    escala_antes = float(cam.GetParallelScale())
    ww_antes = float(coord.navegador_2d.atores["Axial"].GetProperty().GetColorWindow())

    assert filtro.eventFilter(
        inter,
        _StubMouseEvent(QEvent.Type.MouseButtonPress, 100, 100, Qt.MouseButton.RightButton, Qt.MouseButton.RightButton),
    ) is True
    assert inter.cursor == Qt.CursorShape.SizeVerCursor
    # Movimento menor que drag_threshold_px (4px) NÃO dispara zoom ainda
    assert filtro.eventFilter(
        inter,
        _StubMouseEvent(QEvent.Type.MouseMove, 100, 102, Qt.MouseButton.NoButton, Qt.MouseButton.RightButton),
    ) is True
    assert float(cam.GetParallelScale()) == pytest.approx(escala_antes)

    # Movimento acima do limiar dispara Zoom
    assert filtro.eventFilter(
        inter,
        _StubMouseEvent(QEvent.Type.MouseMove, 100, 140, Qt.MouseButton.NoButton, Qt.MouseButton.RightButton),
    ) is True
    assert float(cam.GetParallelScale()) > escala_antes
    assert float(coord.navegador_2d.atores["Axial"].GetProperty().GetColorWindow()) == pytest.approx(ww_antes)
    assert len(coord.coordenador_medidas.medidas) == 0

    assert filtro.eventFilter(
        inter,
        _StubMouseEvent(QEvent.Type.MouseButtonRelease, 100, 140, Qt.MouseButton.RightButton, Qt.MouseButton.NoButton),
    ) is True
    assert inter.cursor == Qt.CursorShape.CrossCursor  # Restaura cursor da Régua ativa

    # 2. Perfil RadiAnt: Esquerdo faz W/L direto (mesmo com Régua ativa) e Shift+Esquerdo cria Régua
    store.set_navigation_config(preset_config("radiant"))
    assert filtro.eventFilter(
        inter,
        _StubMouseEvent(QEvent.Type.MouseButtonPress, 100, 100, Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton),
    ) is True
    assert inter.cursor == Qt.CursorShape.SizeAllCursor
    assert filtro.eventFilter(
        inter,
        _StubMouseEvent(QEvent.Type.MouseMove, 130, 80, Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton),
    ) is True
    assert float(coord.navegador_2d.atores["Axial"].GetProperty().GetColorWindow()) > ww_antes
    assert len(coord.coordenador_medidas.medidas) == 0
    filtro.eventFilter(
        inter,
        _StubMouseEvent(QEvent.Type.MouseButtonRelease, 130, 80, Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton),
    )

    # Shift + Esquerdo no RadiAnt delega para `active_tool` (Régua)
    assert filtro.eventFilter(
        inter,
        _StubMouseEvent(
            QEvent.Type.MouseButtonPress,
            100,
            100,
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.ShiftModifier,
        ),
    ) is True
    assert len(coord.coordenador_medidas.medidas) == 1
    filtro.eventFilter(
        inter,
        _StubMouseEvent(QEvent.Type.MouseButtonRelease, 140, 100, Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton),
    )

    # 3. Perfil Notebook (e custom Direito=W/L): Botão Direito faz Janelamento direto com Régua ativa
    store.set_navigation_config(preset_config("notebook"))
    ww_antes_nb = float(coord.navegador_2d.atores["Axial"].GetProperty().GetColorWindow())
    assert filtro.eventFilter(
        inter,
        _StubMouseEvent(QEvent.Type.MouseButtonPress, 50, 50, Qt.MouseButton.RightButton, Qt.MouseButton.RightButton),
    ) is True
    assert inter.cursor == Qt.CursorShape.SizeAllCursor
    assert filtro.eventFilter(
        inter,
        _StubMouseEvent(QEvent.Type.MouseMove, 90, 50, Qt.MouseButton.NoButton, Qt.MouseButton.RightButton),
    ) is True
    assert float(coord.navegador_2d.atores["Axial"].GetProperty().GetColorWindow()) > ww_antes_nb
    filtro.eventFilter(
        inter,
        _StubMouseEvent(QEvent.Type.MouseButtonRelease, 90, 50, Qt.MouseButton.RightButton, Qt.MouseButton.NoButton),
    )

    # 4. Perfil Horos: Botão Direito faz Pan e Botão do Meio faz stack_scroll (arraste vertical de fatias)
    store.set_navigation_config(preset_config("horos"))
    pos_cam_antes = tuple(cam.GetPosition())
    assert filtro.eventFilter(
        inter,
        _StubMouseEvent(QEvent.Type.MouseButtonPress, 100, 100, Qt.MouseButton.RightButton, Qt.MouseButton.RightButton),
    ) is True
    assert inter.cursor == Qt.CursorShape.ClosedHandCursor
    assert filtro.eventFilter(
        inter,
        _StubMouseEvent(QEvent.Type.MouseMove, 140, 120, Qt.MouseButton.NoButton, Qt.MouseButton.RightButton),
    ) is True
    assert tuple(cam.GetPosition()) != pos_cam_antes
    filtro.eventFilter(
        inter,
        _StubMouseEvent(QEvent.Type.MouseButtonRelease, 140, 120, Qt.MouseButton.RightButton, Qt.MouseButton.NoButton),
    )

    z_antes = float(coord.navegador_2d.planos["Axial"].GetOrigin()[2])
    assert filtro.eventFilter(
        inter,
        _StubMouseEvent(QEvent.Type.MouseButtonPress, 100, 100, Qt.MouseButton.MiddleButton, Qt.MouseButton.MiddleButton),
    ) is True
    assert inter.cursor == Qt.CursorShape.SplitVCursor
    assert filtro.eventFilter(
        inter,
        _StubMouseEvent(QEvent.Type.MouseMove, 100, 130, Qt.MouseButton.NoButton, Qt.MouseButton.MiddleButton),
    ) is True
    assert float(coord.navegador_2d.planos["Axial"].GetOrigin()[2]) != pytest.approx(z_antes)
    filtro.eventFilter(
        inter,
        _StubMouseEvent(QEvent.Type.MouseButtonRelease, 100, 130, Qt.MouseButton.MiddleButton, Qt.MouseButton.NoButton),
    )

    # 5. Roda: Ctrl+Wheel faz Zoom; Wheel com slab_thickness altera MIP; invert_wheel inverte sentido
    escala_wheel_antes = float(cam.GetParallelScale())
    assert filtro.eventFilter(inter, _StubWheelEvent(120, Qt.KeyboardModifier.ControlModifier)) is True
    assert float(cam.GetParallelScale()) < escala_wheel_antes

    store.set_navigation_config(
        MouseNavigationConfig(
            profile="custom",
            wheel="slab_thickness",
            ctrl_wheel="zoom",
        )
    )
    assert filtro.eventFilter(inter, _StubWheelEvent(120)) is True
    assert coord.operador_projecao.espessuras["Axial"] == pytest.approx(2.0)
    assert coord.operador_projecao.modos["Axial"] == "MIP"

    assert recebidos == ["ohif", "radiant", "notebook", "horos", "custom"]


def test_navigation_settings_dialog_perfis_aviso_active_tool_e_aplicacao(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    store = ViewerStore()
    cfg_path = tmp_path / "nav_dlg.json"
    dlg = NavigationSettingsDialog(store, config_path=str(cfg_path), persist_on_apply=True)

    # Inicialmente RadiAnt -> aviso oculto (Shift+Esq aponta para active_tool)
    assert dlg.construir_config_atual().profile == "radiant"
    assert dlg.lbl_aviso_active_tool.isHidden() is True

    # Trocar para perfil Horos via botão rápido
    dlg.aplicar_perfil_rapido("horos")
    assert dlg.construir_config_atual().profile == "horos"
    assert dlg.botoes_perfil["horos"].isChecked() is True

    # Remover `active_tool` de todos os 5 combos deve exibir alerta não-bloqueante
    for combo in dlg.combos_drag.values():
        idx_pan = combo.findData("pan")
        combo.setCurrentIndex(idx_pan)
    assert dlg.construir_config_atual().has_active_tool_binding() is False
    assert dlg.lbl_aviso_active_tool.isHidden() is False

    # Aplicar persiste em disco e atualiza ViewerStore ao vivo
    dlg.chk_invert_wheel.setChecked(True)
    dlg.slider_wl.setValue(35)  # 3.5
    aplicada = dlg.aplicar_configuracao()
    assert store.get_navigation_config() == aplicada
    assert aplicada.invert_wheel is True
    assert aplicada.wl_sensitivity == pytest.approx(3.5)
    assert load_navigation_config(str(cfg_path)) == aplicada

    # Restaurar Padrão volta para RadiAnt e oculta o alerta
    dlg.restaurar_padrao()
    rest = dlg.construir_config_atual()
    assert rest == preset_config("radiant")
    assert dlg.lbl_aviso_active_tool.isHidden() is True
    dlg.close()
