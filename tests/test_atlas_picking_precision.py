# -*- coding: utf-8 -*-
"""
Testes de precisão exata e ergonomia de picking do Atlas Educativo (`tests/test_atlas_picking_precision.py`):
1. Paridade exata `Qt -> VTK -> Voxel do Atlas` com `devicePixelRatioF()` in {1.0, 1.25, 1.5},
   zoom 2.0x e pan deslocado nos três planos (`Axial`, `Coronal`, `Sagital`).
2. Paridade visual com `DirectionMatrix` DICOM LPS -> VTK (`diag(-1, -1, 1)`) e offsets `AP/SI/RL`.
3. `Isolar selecionada` ativo afeta apenas visualização: clicar em outra estrutura seleciona
   e transfere automaticamente o isolamento para ela.
4. Fallback rápido no plano da fatia (`<= 2.5 mm`) ao clicar 1 voxel fora da borda de uma estrutura.
5. Ergonomia de clique (`<= 6 px`): W/L intocado + `atlas_pick`; `Mira` (`crosshair`) move a mira
   E dispara `atlas_pick` no clique curto; overlay oculto bloqueia `atlas_pick`.
"""
from __future__ import annotations

from typing import Any, List, Optional, Tuple

import numpy as np
import pytest
from PyQt6.QtCore import QEvent, QObject, QPointF, Qt
from PyQt6.QtWidgets import QApplication
from vtkmodules.vtkRenderingCore import vtkRenderWindow, vtkRenderer

from controladores.gerenciador_atlas import GerenciadorAtlas
from core.atlas_catalog import LAYER_NEURO_PENFIELD
from core.atlas_mni_builder import MNI_BRAIN_BOUNDS_RAS, MNI_ORIGIN_RAS, MNI_SPACING_MM
from core.navigation_bindings import preset_config
from core.viewer_store import ViewerStore
from core.volume_bridge import VolumeGeometry, numpy_to_vtk_image
from core.vtk_bootstrap import bootstrap_vtk_factories
from manipulacao_da_imagem.crosshair import OperadorCrosshair
from navegacao.coordenador import CoordenadorNavegacao
from navegacao.filtros_eventos import FiltroEventosDicom
from navegacao.hit_test_2d import world_to_display_xy
from ui.atlas_sidebar import ALIGNMENT_MODE_FAST, AtlasEducationalSidebar


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    bootstrap_vtk_factories()
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    assert isinstance(app, QApplication)
    return app


class _MouseEv(QEvent):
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
        self._x, self._y = float(x), float(y)
        self._button, self._buttons, self._mods = button, buttons, modifiers

    def button(self) -> Qt.MouseButton:
        return self._button

    def buttons(self) -> Qt.MouseButton:
        return self._buttons

    def modifiers(self) -> Qt.KeyboardModifier:
        return self._mods

    def position(self) -> QPointF:
        return QPointF(self._x, self._y)


class _HiDPIInteractor(QObject):
    def __init__(self, width: int = 420, height: int = 340, dpr: float = 1.0) -> None:
        super().__init__()
        self._width, self._height, self._dpr = width, height, float(dpr)
        self.renderer = vtkRenderer()
        self.render_window = vtkRenderWindow()
        self.render_window.SetOffScreenRendering(1)
        self.render_window.SetSize(int(round(width * dpr)), int(round(height * dpr)))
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
        return self._dpr

    def width(self) -> int:
        return self._width

    def height(self) -> int:
        return self._height

    def installEventFilter(self, _obj: Any) -> None:
        pass

    def removeEventFilter(self, _obj: Any) -> None:
        pass


class _FakeHost:
    def __init__(self, store: ViewerStore, sidebar: AtlasEducationalSidebar, vol: Any) -> None:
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


@pytest.mark.parametrize("dpr", [1.0, 1.25, 1.5])
@pytest.mark.parametrize(
    ("visao", "alvo_mni"),
    [
        ("Axial", (-13.0, 12.0, 8.0)),     # Caudado esquerdo
        ("Coronal", (-34.0, -20.0, 56.0)),  # Área Motora Primária
        ("Sagital", (-12.0, -18.0, 8.0)),   # Tálamo esquerdo
    ],
)
def test_picking_hidpi_zoom_pan_todos_planos(
    qapp: QApplication, dpr: float, visao: str, alvo_mni: Tuple[float, float, float]
) -> None:
    """Hover e clique curto `Qt -> VTK -> Voxel` batem exatamente o `structure_id` com DPR + zoom 2x + pan."""
    store = ViewerStore()
    sidebar = AtlasEducationalSidebar()
    arr = np.full((64, 96, 96), 40, dtype=np.int16)
    geom = VolumeGeometry.create((2.0, 2.2, 2.5), (-96.0, -105.0, -75.0), (1, 0, 0, 0, 1, 0, 0, 0, 1))
    vol = numpy_to_vtk_image(arr, geom)
    host: Any = _FakeHost(store, sidebar, vol)
    coord = CoordenadorNavegacao(viewer_host=host)
    host.coordenador_navegacao = coord

    inter = _HiDPIInteractor(width=420, height=340, dpr=dpr)
    try:
        coord.navegador_2d.configurar_mpr(vol, {visao: inter.renderer})
        ga = GerenciadorAtlas(host)
        ga.definir_modo_alinhamento(ALIGNMENT_MODE_FAST)
        ga.alternar_modo_atlas(True)
        assert ga._engine is not None
        ga._engine.registrar_volume(None, MNI_BRAIN_BOUNDS_RAS, modality="MR")
        host.gerenciador_atlas = ga

        expected = ga._engine.consultar_ponto_mundo(alvo_mni, layer_id=LAYER_NEURO_PENFIELD, tolerance_mm=0.0)
        assert expected is not None

        plano = coord.navegador_2d.planos[visao]
        plano.SetOrigin(alvo_mni[0], alvo_mni[1], alvo_mni[2])
        cam = inter.renderer.GetActiveCamera()
        cam.SetParallelScale(float(cam.GetParallelScale()) / 2.0)  # zoom 2.0x
        fp = cam.GetFocalPoint()
        pos = cam.GetPosition()
        cam.SetFocalPoint(fp[0] + 14.0, fp[1] - 11.0, fp[2] + 7.0)  # pan deslocado
        cam.SetPosition(pos[0] + 14.0, pos[1] - 11.0, pos[2] + 7.0)
        inter.renderer.ResetCameraClippingRange()

        disp = world_to_display_xy(inter.renderer, alvo_mni)
        assert disp is not None
        rw_h = int(inter.render_window.GetSize()[1])
        x_qt = float(disp[0]) / dpr
        y_qt = (float(rw_h - 1) - float(disp[1])) / dpr

        filtro = FiltroEventosDicom(visao, coord.navegador_2d, inter, coordenador=coord, viewer_host=host, store=store)
        filtro._ultimo_hover_hud_ts = 1e12

        filtro._ultimo_hover_atlas_ts = 0.0
        filtro.eventFilter(inter, _MouseEv(QEvent.Type.MouseMove, x_qt, y_qt, Qt.MouseButton.NoButton, Qt.MouseButton.NoButton))
        assert f"[{expected.structure.code}] {expected.structure.name}" in sidebar.lbl_hover_cursor.text()

        filtro.eventFilter(inter, _MouseEv(QEvent.Type.MouseButtonPress, x_qt, y_qt))
        filtro.eventFilter(
            inter,
            _MouseEv(QEvent.Type.MouseButtonRelease, x_qt + 2.0, y_qt + 2.0, Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton),
        )
        assert ga._selected_label == expected.structure.label_id
        assert expected.structure.name in sidebar.lbl_estrutura_nome.text()
    finally:
        inter.render_window.Finalize()
        sidebar.close()


def test_paridade_anatomica_direcao_dicom_e_offsets_manuais(qapp: QApplication) -> None:
    """Modo anatômico consulta exatamente a grade projetada com `DirectionMatrix` LPS->RAS e offsets AP/SI/RL."""
    store = ViewerStore()
    sidebar = AtlasEducationalSidebar()
    geom = VolumeGeometry.create((2.0, 2.0, 2.0), (-90.0, -90.0, -50.0), (1, 0, 0, 0, 1, 0, 0, 0, 1))
    arr = np.full((32, 48, 48), 35, dtype=np.int16)
    vol = numpy_to_vtk_image(arr, geom)
    host: Any = _FakeHost(store, sidebar, vol)
    ga = GerenciadorAtlas(host)
    ga.definir_modo_alinhamento(ALIGNMENT_MODE_FAST)
    ga.alternar_modo_atlas(True)
    assert ga._engine is not None

    proj_mask = np.zeros((32, 48, 48), dtype=np.uint8)
    iz, iy, ix = 14, 22, 20
    proj_mask[iz, iy, ix] = 8  # Caudado

    class _FakeAnatReg:
        def __init__(self) -> None:
            self.patient_geometry = geom

        def get_or_project_mask(self, _layer_id: str, _mni_mask: np.ndarray) -> np.ndarray:
            return proj_mask

        def transform_patient_ras_to_mni_ras(
            self, world_ras: Any, *, offset_rl_mm: float = 0.0, offset_ap_mm: float = 0.0, offset_si_mm: float = 0.0,
        ) -> Tuple[float, float, float]:
            return (-14.0, 12.0, 8.0)

    try:
        ga._engine.definir_registro_anatomico(_FakeAnatReg())
        ga._engine.ajustar_offsets(offset_ap_mm=4.0, offset_si_mm=-3.0, offset_rl_mm=2.0)

        # VTK RAS origin = (-(-90), -(-90), -50) = (90, 90, -50); direction VTK = diag(-1, -1, 1)
        wx = 90.0 - ix * 2.0 + 2.0
        wy = 90.0 - iy * 2.0 + 4.0
        wz = -50.0 + iz * 2.0 - 3.0
        hit = ga._engine.consultar_ponto_mundo((wx, wy, wz), layer_id=LAYER_NEURO_PENFIELD, tolerance_mm=0.0)
        assert hit is not None
        assert hit.structure.label_id == 8
    finally:
        sidebar.close()


def test_isolar_ativo_transfere_para_nova_estrutura_clicada(qapp: QApplication) -> None:
    """Com `Isolar` ligado, clicar em outra região visível no exame transfere seleção e isolamento."""
    store = ViewerStore()
    sidebar = AtlasEducationalSidebar()
    arr = np.full((32, 40, 40), 40, dtype=np.int16)
    vol = numpy_to_vtk_image(arr, VolumeGeometry.create((4.0, 4.0, 4.0), (-80, -80, -64), (1, 0, 0, 0, 1, 0, 0, 0, 1)))
    host: Any = _FakeHost(store, sidebar, vol)
    coord = CoordenadorNavegacao(viewer_host=host)
    host.coordenador_navegacao = coord
    inter = _HiDPIInteractor()
    try:
        coord.navegador_2d.configurar_mpr(vol, {"Axial": inter.renderer})
        ga = GerenciadorAtlas(host)
        ga.definir_modo_alinhamento(ALIGNMENT_MODE_FAST)
        ga.alternar_modo_atlas(True)
        assert ga._engine is not None and ga._overlay is not None
        ga._engine.registrar_volume(None, MNI_BRAIN_BOUNDS_RAS, modality="MR")
        host.gerenciador_atlas = ga

        assert ga.on_clique_mundo(-34.0, -20.0, 56.0, visao="Axial") is True
        lbl_motor = ga._selected_label
        assert lbl_motor is not None

        ga.definir_isolar_selecionada(True)
        assert int(ga._overlay._lut_rgba_np[lbl_motor, 3]) > 0
        assert int(ga._overlay._lut_rgba_np[8, 3]) == 0  # Caudado oculto pelo isolamento

        # Mesmo oculto no overlay, clicar sobre Caudado deve selecionar e transferir o isolamento!
        assert ga.on_clique_mundo(-13.0, 12.0, 8.0, visao="Axial") is True
        assert ga._selected_label == 8
        assert "Caudado" in sidebar.lbl_estrutura_nome.text()
        assert int(ga._overlay._lut_rgba_np[8, 3]) > 0
        assert int(ga._overlay._lut_rgba_np[lbl_motor, 3]) == 0
    finally:
        inter.render_window.Finalize()
        sidebar.close()


def test_fallback_2_5mm_no_plano_em_borda_fina_e_fora_do_encéfalo(qapp: QApplication) -> None:
    """Voxel zero a <= 2.5 mm da estrutura recupera o rótulo adjacente; ponto distante retorna `None`."""
    store = ViewerStore()
    sidebar = AtlasEducationalSidebar()
    host: Any = _FakeHost(store, sidebar, None)
    ga = GerenciadorAtlas(host)
    ga.definir_modo_alinhamento(ALIGNMENT_MODE_FAST)
    ga.alternar_modo_atlas(True)
    assert ga._engine is not None
    try:
        ga._engine.registrar_volume(None, MNI_BRAIN_BOUNDS_RAS, modality="MR")
        mask = ga._engine.obter_mascara_camada(LAYER_NEURO_PENFIELD)
        orig_ras, sp = ga._engine.registration.overlay_origin_and_spacing_ras()
        assert orig_ras == pytest.approx(MNI_ORIGIN_RAS) and sp == pytest.approx(MNI_SPACING_MM)

        # Encontra voxel zero na fatia axial Z=41 que tenha vizinho direto não-zero em X ou Y (~2 mm)
        cand: Optional[Tuple[int, int, int, int]] = None
        iz = 41
        for iy in range(10, 95):
            for ix in range(10, 80):
                if mask[iz, iy, ix] == 0:
                    nbr = next((int(mask[iz, iy + dy, ix + dx]) for dy, dx in ((1, 0), (-1, 0), (0, 1), (0, -1)) if mask[iz, iy + dy, ix + dx] > 0), 0)
                    if nbr > 0:
                        cand = (ix, iy, iz, nbr)
                        break
            if cand is not None:
                break
        assert cand is not None
        wx = MNI_ORIGIN_RAS[0] + cand[0] * MNI_SPACING_MM[0]
        wy = MNI_ORIGIN_RAS[1] + cand[1] * MNI_SPACING_MM[1]
        wz = MNI_ORIGIN_RAS[2] + cand[2] * MNI_SPACING_MM[2]

        assert ga._engine.consultar_ponto_mundo((wx, wy, wz), layer_id=LAYER_NEURO_PENFIELD, tolerance_mm=0.0) is None
        hit_fb = ga._engine.consultar_ponto_mundo((wx, wy, wz), layer_id=LAYER_NEURO_PENFIELD, plane_normal=(0.0, 0.0, 1.0))
        assert hit_fb is not None
        assert hit_fb.structure.label_id == cand[3]
        assert ga._engine.consultar_ponto_mundo((wx + 120.0, wy, wz), layer_id=LAYER_NEURO_PENFIELD, plane_normal=(0.0, 0.0, 1.0)) is None
    finally:
        sidebar.close()


def test_mira_crosshair_sinergia_e_overlay_oculto(qapp: QApplication) -> None:
    """Com `Mira` ativa, clique curto move a crosshair E dispara `atlas_pick`; overlay oculto não dispara pick."""
    store = ViewerStore()
    sidebar = AtlasEducationalSidebar()
    arr = np.full((32, 40, 40), 40, dtype=np.int16)
    vol = numpy_to_vtk_image(arr, VolumeGeometry.create((4.0, 4.0, 4.0), (-80, -80, -64), (1, 0, 0, 0, 1, 0, 0, 0, 1)))
    host: Any = _FakeHost(store, sidebar, vol)
    coord = CoordenadorNavegacao(viewer_host=host)
    host.coordenador_navegacao = coord
    inter = _HiDPIInteractor()
    try:
        coord.navegador_2d.configurar_mpr(vol, {"Axial": inter.renderer})
        coord.operador_crosshair = OperadorCrosshair()
        coord.operador_crosshair.inicializar({"Axial": inter.renderer})
        ch_calls: List[Tuple[float, float, float]] = []
        orig_ch = coord.operador_crosshair.atualizar_posicao

        def _spy_ch(pos: Any, planos: dict[Any, Any]) -> None:
            ch_calls.append((float(pos[0]), float(pos[1]), float(pos[2])))
            orig_ch(pos, planos)

        coord.operador_crosshair.atualizar_posicao = _spy_ch  # type: ignore[method-assign]
        ga = GerenciadorAtlas(host)
        ga.definir_modo_alinhamento(ALIGNMENT_MODE_FAST)
        ga.alternar_modo_atlas(True)
        assert ga._engine is not None
        ga._engine.registrar_volume(None, MNI_BRAIN_BOUNDS_RAS, modality="MR")
        host.gerenciador_atlas = ga

        picks: List[Tuple[float, float, float]] = []
        orig_pick = ga.on_clique_mundo

        def _spy_pick(wx: float, wy: float, wz: float, visao: str = "Axial") -> bool:
            picks.append((wx, wy, wz))
            return orig_pick(wx, wy, wz, visao=visao)

        ga.on_clique_mundo = _spy_pick  # type: ignore[method-assign]

        store.set_navigation_config(preset_config("radiant").with_button_action("left_drag", "crosshair"), persist=False)
        filtro = FiltroEventosDicom("Axial", coord.navegador_2d, inter, coordenador=coord, viewer_host=host, store=store)
        coord.filtros_eventos = {"Axial": filtro}

        disp = world_to_display_xy(inter.renderer, (-13.0, 12.0, coord.navegador_2d.planos["Axial"].GetOrigin()[2]))
        assert disp is not None
        x_qt = float(disp[0])
        y_qt = float(inter.render_window.GetSize()[1] - 1) - float(disp[1])

        filtro.eventFilter(inter, _MouseEv(QEvent.Type.MouseButtonPress, x_qt, y_qt))
        filtro.eventFilter(inter, _MouseEv(QEvent.Type.MouseMove, x_qt + 2.0, y_qt + 2.0))
        filtro.eventFilter(
            inter,
            _MouseEv(QEvent.Type.MouseButtonRelease, x_qt + 2.0, y_qt + 2.0, Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton),
        )
        assert len(ch_calls) >= 1
        assert len(picks) == 1

        # Arraste > 6 px na Mira move crosshair SEM disparar atlas_pick
        picks.clear()
        ch_calls.clear()
        filtro.eventFilter(inter, _MouseEv(QEvent.Type.MouseButtonPress, x_qt, y_qt))
        filtro.eventFilter(inter, _MouseEv(QEvent.Type.MouseMove, x_qt + 12.0, y_qt + 10.0))
        filtro.eventFilter(
            inter,
            _MouseEv(QEvent.Type.MouseButtonRelease, x_qt + 12.0, y_qt + 10.0, Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton),
        )
        assert len(ch_calls) >= 2
        assert picks == []

        # Com overlay oculto (olho desligado), clique curto volta a não capturar atlas_pick
        ga.definir_visibilidade_overlay(False)
        store.set_navigation_config(preset_config("radiant"), persist=False)
        filtro.eventFilter(inter, _MouseEv(QEvent.Type.MouseButtonPress, x_qt, y_qt))
        filtro.eventFilter(
            inter,
            _MouseEv(QEvent.Type.MouseButtonRelease, x_qt + 1.0, y_qt + 1.0, Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton),
        )
        assert picks == []
    finally:
        inter.render_window.Finalize()
        sidebar.close()
