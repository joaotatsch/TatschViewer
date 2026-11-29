# -*- coding: utf-8 -*-
"""
Testes automatizados do **Módulo de Atlas Educativo e Territórios Arteriais**:
1. Catálogo neuroanatômico completo (Penfield em M1 e Cápsula Interna, Núcleos da Base,
   S1/V1/A1, Tálamo, Tronco Encefálico, Cerebelo, 10 regiões ASPECTS e 10 territórios arteriais).
2. Máscaras MNI152 compactas empacotadas em `assets/atlas/mni152_atlas_v1.npz` (voxels não nulos,
   consulta exata nos centroides e detecção de hemisfério).
3. Registro intracraniano automático (incluindo recorte de pescoço em Angio-TC) e ajustes AP/SI.
4. Overlay VTK 2D (LUT RGBA, destaque de estrutura selecionada e desinstalação limpa).
5. Carregamento estritamente lazy (zero impacto no startup da `MainWindow`), barra lateral direita
   recolhível, cliques 2D sem arraste e zero warnings de stylesheet Qt.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, List, Optional
from unittest.mock import MagicMock

import numpy as np
import pytest
from PyQt6.QtCore import QEvent, QMessageLogContext, QObject, QPointF, Qt, QtMsgType, qInstallMessageHandler
from PyQt6.QtWidgets import QApplication
from vtkmodules.vtkRenderingCore import vtkRenderer

import core.atlas_mni_builder as atlas_builder
from core.atlas_catalog import (
    LAYER_ARTERIAL,
    LAYER_ASPECTS,
    LAYER_NEURO_PENFIELD,
    list_layer_structures,
)
from core.atlas_engine import AtlasEngine
from core.atlas_mni_builder import (
    MNI_BRAIN_BOUNDS_RAS,
    MNI_SHAPE_ZYX,
    carregar_mascaras_mni152,
    limpar_cache_atlas_mni,
    resolver_caminho_atlas_npz,
)
from core.navigation_bindings import preset_config
from core.volume_bridge import VolumeGeometry, numpy_to_vtk_image
from core.vtk_bootstrap import bootstrap_vtk_factories
from navegacao.atlas_overlay import AtlasOverlayRenderer
from navegacao.coordenador import CoordenadorNavegacao
from navegacao.filtros_eventos import FiltroEventosDicom
from navegacao.navegacao_2d import Navegador2D
from ui.toolbar_icons import obter_icone_toolbar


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
    ) -> None:
        super().__init__(ev_type)
        self._x = x
        self._y = y
        self._button = button
        self._buttons = buttons

    def button(self) -> Qt.MouseButton:
        return self._button

    def buttons(self) -> Qt.MouseButton:
        return self._buttons

    def modifiers(self) -> Qt.KeyboardModifier:
        return Qt.KeyboardModifier.NoModifier

    def position(self) -> QPointF:
        return QPointF(self._x, self._y)


class _StubInteractor(QObject):
    def __init__(self, width: int = 400, height: int = 400) -> None:
        super().__init__()
        self._height = height
        self.renderer = vtkRenderer()
        self.render_window = MagicMock()
        self.render_window.GetSize.return_value = (width, height)
        col = MagicMock()
        col.GetFirstRenderer.return_value = self.renderer
        self.render_window.GetRenderers.return_value = col

    def GetRenderWindow(self) -> Any:
        return self.render_window

    def SetInteractorStyle(self, _style: Any) -> None:
        pass

    def setMouseTracking(self, _enable: bool) -> None:
        pass

    def setCursor(self, _cursor: Any) -> None:
        pass

    def devicePixelRatioF(self) -> float:
        return 1.0

    def height(self) -> int:
        return self._height

    def installEventFilter(self, _obj: Any) -> None:
        pass

    def removeEventFilter(self, _obj: Any) -> None:
        pass


def test_atlas_catalog_completo_e_mascaras_mni152_npz() -> None:
    """Valida as 3 camadas, os 38 itens clínicos e o ativo real offline `assets/atlas_mni152.npz`."""
    npz_str = resolver_caminho_atlas_npz()
    assert npz_str is not None
    npz_path = Path(npz_str)
    assert npz_path.exists()
    assert npz_path.name == "atlas_mni152.npz"
    assert 400_000 <= npz_path.stat().st_size <= 3_500_000

    meta = atlas_builder.carregar_metadados_atlas_mni152()
    assert meta["atlas_version"] == "mni152_real_v2"
    assert len(meta["sources"]) >= 5

    ct_hu = atlas_builder.carregar_template_ct_hu_mni152()
    t1_u8 = atlas_builder.carregar_template_t1_mni152()
    brain_mask = atlas_builder.carregar_brain_mask_mni152()
    assert ct_hu.shape == MNI_SHAPE_ZYX and ct_hu.dtype == np.int16
    assert float(np.max(ct_hu)) >= 400.0 and float(np.min(ct_hu)) <= -800.0
    assert t1_u8.shape == MNI_SHAPE_ZYX and t1_u8.dtype == np.uint8
    assert brain_mask.shape == MNI_SHAPE_ZYX and int(np.count_nonzero(brain_mask)) > 150_000

    limpar_cache_atlas_mni()
    masks = carregar_mascaras_mni152()
    assert set(masks.keys()) == {LAYER_NEURO_PENFIELD, LAYER_ASPECTS, LAYER_ARTERIAL}
    for layer_id, arr in masks.items():
        assert arr.shape == MNI_SHAPE_ZYX
        assert arr.dtype == np.uint8
        assert int(np.count_nonzero(arr)) > 5000, f"Camada {layer_id} vazia"
        # Nenhum rótulo abaixo do forame magno (iz < 8 -> z < -56 mm)
        assert int(np.count_nonzero(arr[:8])) == 0, f"Vazamento abaixo do forame magno em {layer_id}"

    codigos_neuro = {s.code for s in list_layer_structures(LAYER_NEURO_PENFIELD)}
    assert {
        "M1-MI", "M1-MS", "M1-FACE",
        "CI-ANT", "CI-JOELHO", "CI-POST-MS", "CI-POST-MI",
        "CAUD", "PUT", "GP",
        "S1", "V1", "A1", "TAL",
        "MESENC", "PONTE", "BULBO", "CEREB",
    }.issubset(codigos_neuro)

    codigos_aspects = {s.code for s in list_layer_structures(LAYER_ASPECTS)}
    assert codigos_aspects == {"C", "L", "IC", "I", "M1", "M2", "M3", "M4", "M5", "M6"}

    codigos_arterias = {s.code for s in list_layer_structures(LAYER_ARTERIAL)}
    assert {"ACA", "ACM-CORT", "ACM-LENT", "ACP", "AChA", "VB-BAS", "SCA", "AICA", "PICA", "WS"} == codigos_arterias

    engine = AtlasEngine()
    for layer_id in (LAYER_NEURO_PENFIELD, LAYER_ASPECTS, LAYER_ARTERIAL):
        mask = masks[layer_id]
        for st in list_layer_structures(layer_id):
            assert st.primary_function.strip()
            assert st.arterial_supply.strip()
            assert st.emergency_note.strip()
            assert int(np.count_nonzero(mask == st.label_id)) > 0, f"{layer_id}/{st.code} sem voxels"
            if st.code in ("M1-MI", "M1-MS", "M1-FACE", "CI-JOELHO", "CI-POST-MS", "CI-POST-MI"):
                assert "Penfield" in st.penfield_zone

            hit_l = engine.consultar_mni(st.mni_centroid_mm, layer_id=layer_id)
            assert hit_l is not None, f"Centroide fora da máscara: {layer_id}/{st.code}"
            assert hit_l.structure.label_id == st.label_id
            if st.bilateral:
                assert hit_l.hemisphere == "Hemisfério Esquerdo"
                cx, cy, cz = st.mni_centroid_mm
                hit_r = engine.consultar_mni((abs(cx), cy, cz), layer_id=layer_id)
                assert hit_r is not None and hit_r.structure.label_id == st.label_id
                assert hit_r.hemisphere == "Hemisfério Direito"
            else:
                assert hit_l.hemisphere == "Linha Média"


def test_atlas_registro_intracraniano_angio_tc_pescoco_e_offsets() -> None:
    """Angio-TC crânio+pescoço (`span_z > 175 mm`) deve recortar o pescoço e ancorar no crânio."""
    nz, ny, nx = 130, 64, 64  # Z: -180..+80 mm (span 260 mm), X/Y: -100..+100 mm
    vol = np.full((nz, ny, nx), -1000, dtype=np.int16)
    zz = np.linspace(-180.0, 80.0, nz)[:, None, None]
    yy = np.linspace(-100.0, 100.0, ny)[None, :, None]
    xx = np.linspace(-100.0, 100.0, nx)[None, None, :]

    # Crânio (elipsoide calota óssea de Z=-60 a Z=+76 mm) + pescoço/ombros abaixo de Z=-60 mm
    skull_r = (xx / 72.0) ** 2 + (yy / 90.0) ** 2 + ((zz - 8.0) / 68.0) ** 2
    vol[(skull_r >= 0.78) & (skull_r <= 1.0)] = 900
    vol[skull_r < 0.78] = 35
    neck = (zz < -60.0) & ((xx / 55.0) ** 2 + (yy / 55.0) ** 2 <= 1.0)
    vol[neck] = 400

    eng = AtlasEngine()
    reg = eng.registrar_volume(vol, (-100.0, 100.0, -100.0, 100.0, -180.0, 80.0), modality="CT")
    px0, px1, py0, py1, pz0, pz1 = reg.patient_bounds_ras
    assert (pz1 - pz0) <= 150.0  # pescoço foi recortado automaticamente
    assert pz0 >= -85.0 and pz1 >= 60.0

    # Round-trip mundo <-> MNI e ajuste fino AP/SI
    w_pt = reg.mni_to_world((-34.0, -20.0, 56.0))
    mni_back = reg.world_to_mni(w_pt)
    assert mni_back == pytest.approx((-34.0, -20.0, 56.0), abs=1e-4)

    reg_shift = eng.ajustar_offsets(offset_ap_mm=8.0, offset_si_mm=-6.0)
    w_shifted = reg_shift.mni_to_world((-34.0, -20.0, 56.0))
    assert w_shifted[1] == pytest.approx(w_pt[1] + 8.0, abs=1e-4)
    assert w_shifted[2] == pytest.approx(w_pt[2] - 6.0, abs=1e-4)


def test_atlas_overlay_vtk_2d_lut_e_desinstalacao() -> None:
    """Valida composição sem Z-fighting via vtkImageStack, LUT RGBA e restauração limpa do ator base."""
    eng = AtlasEngine()
    mask = eng.obter_mascara_camada(LAYER_NEURO_PENFIELD)
    arr = np.full((32, 48, 48), 35, dtype=np.int16)
    vol = numpy_to_vtk_image(arr, VolumeGeometry.create((3.0, 3.0, 3.0), (-70, -85, -45), (1, 0, 0, 0, 1, 0, 0, 0, 1)))
    nav = Navegador2D()
    rnds = {"Axial": vtkRenderer(), "Coronal": vtkRenderer(), "Sagital": vtkRenderer()}
    nav.configurar_mpr(vol, rnds)

    overlay = AtlasOverlayRenderer()
    overlay.atualizar_dados(mask, eng.registration, LAYER_NEURO_PENFIELD, opacity=0.45, selected_label=None)
    overlay.instalar_em_navegador_2d(nav)

    assert set(overlay._atores_2d.keys()) == {"Axial", "Coronal", "Sagital"}
    assert set(overlay._stacks_2d.keys()) == {"Axial", "Coronal", "Sagital"}
    for visao, mapper in overlay._mappers_2d.items():
        assert mapper.GetSlicePlane() is nav.planos[visao]
        stack = overlay._stacks_2d[visao]
        assert rnds[visao].HasViewProp(stack) == 1
        assert stack.HasImage(nav.atores[visao]) != 0
        assert stack.HasImage(overlay._atores_2d[visao]) != 0
        # Dentro de vtkImageStack NÃO usar ForceTranslucentOn (evita regressão monocromática do shader VTK)
        assert overlay._atores_2d[visao].GetForceTranslucent() == 0

    assert overlay._lut.GetTableValue(0)[3] == pytest.approx(0.0)
    assert overlay._lut.GetTableValue(2)[3] == pytest.approx(0.45, abs=1e-3)

    # Regressão visual offscreen: garante que a composição vtkImageStack renderiza CORES RGBA reais (não escala de cinza)
    from vtkmodules.util import numpy_support
    from vtkmodules.vtkRenderingCore import vtkRenderWindow, vtkWindowToImageFilter

    overlay.atualizar_dados(
        eng.obter_mascara_camada(LAYER_ASPECTS),
        eng.registration,
        LAYER_ASPECTS,
        opacity=0.60,
        selected_label=6,
    )
    rw = vtkRenderWindow()
    rw.SetOffScreenRendering(1)
    rw.SetSize(160, 160)
    rw.AddRenderer(rnds["Axial"])
    rnds["Axial"].ResetCamera()
    rw.Render()
    w2i = vtkWindowToImageFilter()
    w2i.SetInput(rw)
    w2i.SetInputBufferTypeToRGB()
    w2i.Update()
    rgb = numpy_support.vtk_to_numpy(w2i.GetOutput().GetPointData().GetScalars()).reshape(160, 160, 3)
    colored_pixels = int(np.count_nonzero((rgb[:, :, 0] != rgb[:, :, 1]) | (rgb[:, :, 1] != rgb[:, :, 2])))
    assert colored_pixels > 50, f"Overlay Atlas no vtkImageStack renderizou em escala de cinza (colored={colored_pixels})"
    rw.Finalize()

    overlay.atualizar_aparencia(selected_label=2, atualizar_selecao=True)
    assert overlay._lut.GetTableValue(2)[3] > overlay._lut.GetTableValue(1)[3]

    overlay.desinstalar()
    assert overlay._atores_2d == {}
    assert overlay._stacks_2d == {}
    for visao, rnd in rnds.items():
        assert rnd.HasViewProp(nav.atores[visao]) == 1  # ator base restaurado no renderer


def test_atlas_alinhamento_lps_ras_assimetrico_e_rejeicao_mesa_tc() -> None:
    """
    Valida alinhamento geométrico real LPS->RAS (`DirectionMatrix = diag(-1,-1,+1)`):
    - Crânio deslocado assimetricamente em X (+18 mm) e Y (+26 mm) no espaço RAS do paciente,
      com mesa/suporte de TC posterior (`180 HU`) e estrutura facial inferior.
    - O registro deve centrar o Atlas exatamente no crânio real (sem espelhar A<->P nem L<->R)
      e posicionar ASPECTS M2 dentro do parênquima encefálico do paciente.
    """
    nz, ny, nx = 96, 128, 128
    sp_x, sp_y, sp_z = 2.0, 2.0, 2.0
    origin_lps = (-128.0, -128.0, -84.0)
    geom = VolumeGeometry.create((sp_x, sp_y, sp_z), origin_lps, (1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0))

    # Coordenadas RAS reais correspondentes a cada voxel (iz, iy, ix) via to_vtk_origin_ras + diag(-1,-1,+1)
    ox_r, oy_r, oz_r = geom.to_vtk_origin_ras()  # (+128, +128, -84)
    wx = (ox_r - np.arange(nx, dtype=np.float64) * sp_x)[None, None, :]
    wy = (oy_r - np.arange(ny, dtype=np.float64) * sp_y)[None, :, None]
    wz = (oz_r + np.arange(nz, dtype=np.float64) * sp_z)[:, None, None]

    vol = np.full((nz, ny, nx), -1000, dtype=np.int16)
    # Crânio deslocado assimetricamente: centro RAS = (+18, +26, +12) mm
    cx_real, cy_real, cz_real = 18.0, 26.0, 12.0
    skull_r = ((wx - cx_real) / 70.0) ** 2 + ((wy - cy_real) / 88.0) ** 2 + ((wz - cz_real) / 68.0) ** 2
    vol[(skull_r >= 0.80) & (skull_r <= 1.0)] = 950  # calota óssea
    vol[skull_r < 0.80] = 35                         # parênquima cerebral
    # Mesa/suporte de TC posterior (< 380 HU) que NÃO pode puxar o registro para trás
    mesa = (wy < -75.0) & (wy > -95.0) & (np.abs(wx) < 100.0) & (wz > -1000.0)
    vol[mesa] = 180

    vtk_vol = numpy_to_vtk_image(vol, geom)
    dm = vtk_vol.GetDirectionMatrix()
    dir_t = tuple(float(dm.GetElement(r, c)) for r in range(3) for c in range(3))
    b = vtk_vol.GetBounds()
    o = vtk_vol.GetOrigin()
    s = vtk_vol.GetSpacing()

    eng = AtlasEngine()
    reg = eng.registrar_volume(
        vol,
        (float(b[0]), float(b[1]), float(b[2]), float(b[3]), float(b[4]), float(b[5])),
        modality="CT",
        origin_ras=(float(o[0]), float(o[1]), float(o[2])),
        spacing=(float(s[0]), float(s[1]), float(s[2])),
        direction_vtk=dir_t,
    )
    px0, px1, py0, py1, pz0, pz1 = reg.patient_bounds_ras
    assert abs(((px0 + px1) * 0.5) - cx_real) < 6.0
    assert abs(((py0 + py1) * 0.5) - cy_real) < 6.0
    assert py0 > -70.0  # mesa posterior em Y=-85 mm foi rejeitada
    assert pz1 == pytest.approx(cz_real + 68.0 - 6.0, abs=8.0)

    # ASPECTS M2 (label 6) deve cair estritamente dentro do parênquima craniano do paciente
    m2_world = eng.obter_centro_mundo_estrutura(LAYER_ASPECTS, 6, hemisphere_sign=-1.0)
    assert m2_world is not None
    r_m2 = ((m2_world[0] - cx_real) / 70.0) ** 2 + ((m2_world[1] - cy_real) / 88.0) ** 2 + ((m2_world[2] - cz_real) / 68.0) ** 2
    assert r_m2 < 1.0, f"ASPECTS M2 caiu fora do crânio (r2={r_m2:.2f}, pos={m2_world})"
    hit = eng.consultar_ponto_mundo(m2_world, layer_id=LAYER_ASPECTS)
    assert hit is not None and hit.structure.code == "M2"


def test_atlas_lazy_loading_sidebar_direita_cliques_e_zero_warnings_qss(qapp: QApplication) -> None:
    """
    Garante:
    - Carregamento estritamente sob demanda (zero carga de máscaras ao abrir `MainWindow`).
    - Zero warnings `Could not parse stylesheet` / `Unknown property` ao abrir e operar o Atlas.
    - Clique em estruturas 2D abre/atualiza a barra direita com Penfield, função, artéria e emergência.
    - Recolher a barra direita mantém o modo ativo e reabre ao clicar numa estrutura; desativar limpa tudo.
    """
    from interface import MainWindow

    limpar_cache_atlas_mni()
    assert atlas_builder._ATLAS_CACHE is None
    assert not obter_icone_toolbar("atlas").isNull()

    mensagens: List[str] = []

    def _handler(_msg_type: QtMsgType, _ctx: QMessageLogContext, message: Optional[str]) -> None:
        mensagens.append(str(message or ""))

    anterior = qInstallMessageHandler(_handler)
    win: Any = None
    try:
        win = MainWindow()
        win.resize(1366, 768)
        qapp.processEvents()

        # Lazy guarantee: nenhuma máscara carregada antes da ativação do Atlas
        assert atlas_builder._ATLAS_CACHE is None
        assert win.gerenciador_atlas.ativo is False
        assert win.gerenciador_atlas._engine is None
        assert win.dock_atlas.isHidden() is True
        assert win.btn_atlas.isChecked() is False

        # Ativar modo Atlas via botão da toolbar
        win.btn_atlas.setChecked(True)
        qapp.processEvents()
        assert win.gerenciador_atlas.ativo is True
        assert atlas_builder._ATLAS_CACHE is not None
        assert win.dock_atlas.isHidden() is False

        # Registrar espaço padrão MNI para teste determinístico de cliques mundo
        win.gerenciador_atlas._engine.registrar_volume(None, MNI_BRAIN_BOUNDS_RAS, modality="MR")
        sidebar = win.atlas_sidebar

        # 1. Clique em M1-MS (Homúnculo de Penfield: Membro Superior e Mão)
        assert win.gerenciador_atlas.on_clique_mundo(-34.0, -20.0, 56.0, visao="Axial") is True
        assert "Área Motora Primária (M1)" in sidebar.lbl_estrutura_nome.text()
        assert "Membro Superior" in sidebar.lbl_penfield.text()
        assert sidebar.lbl_penfield.isHidden() is False
        assert "Artéria Cerebral Média" in sidebar.lbl_arteria.text()
        assert sidebar.lbl_funcao.text() != "—"
        assert sidebar.lbl_emergencia.text().strip() != ""

        # Recolher barra lateral direita e verificar reabertura ao clicar no Joelho da Cápsula Interna
        win.btn_recolher_atlas.click()
        qapp.processEvents()
        assert win.dock_atlas.isHidden() is True
        assert win.gerenciador_atlas.ativo is True

        assert win.gerenciador_atlas.on_clique_mundo(15.0, 0.0, 6.0, visao="Axial") is True
        assert win.dock_atlas.isHidden() is False
        assert "Cápsula Interna — Joelho" in sidebar.lbl_estrutura_nome.text()
        assert sidebar.lbl_badge_hemisferio.text() == "Hemisfério Direito"
        assert "Corticobulbar" in sidebar.lbl_penfield.text()

        # 2. Trocar para camada ASPECTS e clicar na Fita Insular (I)
        sidebar.definir_camada_ativa(LAYER_ASPECTS, emitir=True)
        assert win.gerenciador_atlas.layer_id == LAYER_ASPECTS
        assert win.gerenciador_atlas.on_clique_mundo(-37.0, 4.0, 4.0, visao="Axial") is True
        assert "Fita Insular" in sidebar.lbl_estrutura_nome.text()
        assert sidebar.lbl_badge_codigo.text() == "I"

        # 3. Trocar para Territórios Arteriais e clicar em PICA
        sidebar.definir_camada_ativa(LAYER_ARTERIAL, emitir=True)
        assert win.gerenciador_atlas.on_clique_mundo(-20.0, -62.0, -44.0, visao="Coronal") is True
        assert "PICA" in sidebar.lbl_estrutura_nome.text()
        assert "Wallenberg" in sidebar.lbl_emergencia.text()

        # 4. Transparência + seleção pelo índice lateral
        sidebar.slider_opacidade.setValue(60)
        assert win.gerenciador_atlas._opacity == pytest.approx(0.60)
        assert sidebar.lbl_opacidade_val.text() == "60%"
        sidebar.structure_clicked.emit(LAYER_ARTERIAL, 2)
        assert "ACM" in sidebar.lbl_estrutura_nome.text()

        # 5. Clique real via FiltroEventosDicom (sem arraste em perfil RadiAnt) dispara consulta ao Atlas
        win.store.set_navigation_config(preset_config("radiant"), persist=False)
        arr = np.full((32, 32, 32), 40, dtype=np.int16)
        vol = numpy_to_vtk_image(arr, VolumeGeometry.create((4.0, 4.0, 4.0), (-64, -64, -64), (1, 0, 0, 0, 1, 0, 0, 0, 1)))
        inter = _StubInteractor()
        coord = CoordenadorNavegacao(viewer_host=win)
        coord.navegador_2d.configurar_mpr(vol, {"Axial": inter.renderer})
        filtro = FiltroEventosDicom("Axial", coord.navegador_2d, inter, coordenador=coord, viewer_host=win, store=win.store)
        chamadas: List[str] = []
        orig_clique = win.gerenciador_atlas.on_clique_mundo
        win.gerenciador_atlas.on_clique_mundo = lambda x, y, z, visao="Axial": (
            chamadas.append(visao), orig_clique(x, y, z, visao=visao)
        )[1]
        filtro.eventFilter(inter, _StubMouseEvent(QEvent.Type.MouseButtonPress, 200, 200))
        filtro.eventFilter(
            inter,
            _StubMouseEvent(QEvent.Type.MouseButtonRelease, 200, 200, Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton),
        )
        assert chamadas == ["Axial"]

        # 6. Desativar Atlas oculta barra e limpa estado
        win.btn_atlas.setChecked(False)
        qapp.processEvents()
        assert win.gerenciador_atlas.ativo is False
        assert win.dock_atlas.isHidden() is True
    finally:
        if win is not None:
            lay = getattr(win.coordenador_exibicao, "widget_layout_ativo", None)
            if lay is not None and hasattr(lay, "visoes"):
                for q in lay.visoes.values():
                    try:
                        q.interactor.Finalize()
                    except Exception:
                        pass
            win.close()
            win.deleteLater()
            qapp.processEvents()
        qInstallMessageHandler(anterior)

    erros_qss = [m for m in mensagens if "Could not parse stylesheet" in m or "Unknown property" in m]
    assert erros_qss == [], f"Warnings Qt QSS detectados: {erros_qss}"
