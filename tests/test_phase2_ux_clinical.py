# -*- coding: utf-8 -*-
"""
Testes automatizados da Fase 2 (UX/UI Clínica e Ergonomia Estilo OHIF):
- Fonte única de presets (`ui.config_presets` / `ui.textos_e_estilos` / `PresetsJanelamento2D`).
- Motor declarativo `HangingProtocolEngine` (todos os protocolos + priorização RM 2x2).
- Layout `3-up` assimétrico `1+2` (sem espaço vazio) e maximização/restauração.
- Preservação integral de estado visual na troca de layout (`GerenciadorLayouts`).
- `StudyBrowserWidget`, `BarraContextualFlutuante` e troca de idioma ao vivo (PT <-> EN).
- Formatadores do HUD clínico nos 4 cantos (HU vs SI, Slab MIP, SYNC, Zoom).
- `CoordenadorMedidas.verificar_visibilidade` (Axial, TELA 1, oblíquo) e `MedidaElipse`
  (Area, Mean, SD, Min, Max, HU vs SI e compatibilidade com Multitelas).
- Atalhos clínicos (`FiltroTeclado`) + guarda de foco em campos de texto/números.
"""
from __future__ import annotations

from typing import Any, Dict, List
from unittest.mock import MagicMock

import numpy as np
import pytest
import vtk
from PyQt6.QtCore import QEvent, Qt
from PyQt6.QtGui import QKeyEvent
from PyQt6.QtWidgets import QApplication, QLineEdit, QListWidgetItem, QSpinBox, QWidget
from vtkmodules.util.numpy_support import numpy_to_vtk

from controladores.gerenciador_eventos_teclado import FiltroTeclado
from controladores.gerenciador_layouts import GerenciadorLayouts, LayoutStateSnapshot
from core.hanging_protocols import HangingProtocolEngine
from exibicao.formatador_hud import (
    formatar_hud_inferior_direito,
    formatar_hud_inferior_esquerdo,
    formatar_hud_topo_direito,
)
from exibicao.layout_4_up import Layout4Up
from manipulacao_da_imagem.janelamento.janelamento_2d.presets_janelamento_2d import PresetsJanelamento2D
from medidas import CoordenadorMedidas
from traducoes import _tradutor_global, tr
from ui.config_presets import ATALHOS_PRESETS, PRESETS_CLINICOS, obter_preset_clinico
from ui.contextual_bars import BarraContextualFlutuante
from ui.study_browser import StudyBrowserWidget
from ui.textos_e_estilos import PRESETS_CLINICOS as PRESETS_TEXTOS


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    assert isinstance(app, QApplication)
    return app


def _criar_vtk_image_sintetico() -> vtk.vtkImageData:
    """Cria volume 20x20x20 (spacing 1mm) com padrão xadrez 40/60 HU (Mean=50, SD=10)."""
    arr = np.full((20, 20, 20), 40, dtype=np.int16)
    # Xadrez em X+Y+Z garante Mean=50 e SD=10 em qualquer plano ortogonal
    zz, yy, xx = np.indices((20, 20, 20))
    arr[(xx + yy + zz) % 2 == 1] = 60

    img = vtk.vtkImageData()
    img.SetDimensions(20, 20, 20)
    img.SetSpacing(1.0, 1.0, 1.0)
    img.SetOrigin(0.0, 0.0, 0.0)
    flat = np.ascontiguousarray(arr).ravel()
    vtk_arr = numpy_to_vtk(flat, deep=True, array_type=vtk.VTK_SHORT)
    img.GetPointData().SetScalars(vtk_arr)
    return img


# ---------------------------------------------------------------------------
# 1. Consolidação de Presets
# ---------------------------------------------------------------------------


def test_presets_clinicos_fonte_unica() -> None:
    assert PRESETS_TEXTOS is PRESETS_CLINICOS
    assert set(ATALHOS_PRESETS.keys()) == {"1", "2", "3", "4", "5", "6"}
    presets_2d = PresetsJanelamento2D()

    for chave in ("cerebro", "avc_isquemico", "hemorragia", "angio_tc", "osso", "pulmao"):
        p_cfg = obter_preset_clinico(chave)
        assert p_cfg is not None
        p_2d = presets_2d.obter_preset(chave)
        assert p_2d == (float(p_cfg["ww"]), float(p_cfg["wl"]))

    # Alias legado mantido com consistência
    assert obter_preset_clinico("sangue_agudo") == obter_preset_clinico("hemorragia")
    assert presets_2d.obter_preset("sangue_agudo") == (160.0, 80.0)


# ---------------------------------------------------------------------------
# 2. Motor Declarativo HangingProtocolEngine
# ---------------------------------------------------------------------------


def test_hanging_protocols_selecao_completa() -> None:
    engine = HangingProtocolEngine()

    p_dsa = engine.select_protocol([], {"Modality": "CT", "Description": "[SUB] Angio Cranio", "virtual": True})
    assert p_dsa.id == "dsa_subtracao"
    assert p_dsa.layout_mode == "4-up"
    assert p_dsa.preset_3d == "angio"

    p_angio = engine.select_protocol([], {"Modality": "CT", "Description": "ANGIO TC VASOS CERVICAIS"})
    assert p_angio.id == "angio_tc_4up"
    assert p_angio.layout_mode == "3-up-1plus2"
    assert p_angio.default_preset == "angio_tc"
    assert p_angio.preset_3d == "anatomico"

    p_cranio = engine.select_protocol([], {"Modality": "CT", "Description": "TC CRANIO SEM CONTRASTE"})
    assert p_cranio.id == "tc_cranio_rotina_3up"
    assert p_cranio.layout_mode == "3-up-1plus2"
    assert p_cranio.default_preset == "cerebro"
    assert p_cranio.preset_3d is None

    p_torax = engine.select_protocol([], {"Modality": "CT", "Description": "TC TORAX ALTA RESOLUCAO"})
    assert p_torax.id == "tc_torax_3up"
    assert p_torax.layout_mode == "3-up-1plus2"
    assert p_torax.default_preset == "pulmao"

    mr_series: List[Dict[str, Any]] = [
        {"SeriesID": "s0_SCOUT", "Modality": "MR", "Description": "LOCALIZER SCOUT"},
        {"SeriesID": "s1", "Modality": "MR", "Description": "AX T1 SE"},
        {"SeriesID": "s2", "Modality": "MR", "Description": "AX FLAIR"},
        {"SeriesID": "s3", "Modality": "MR", "Description": "AX DWI B1000"},
        {"SeriesID": "s4", "Modality": "MR", "Description": "AX ADC MAP"},
    ]
    p_mr = engine.select_protocol(mr_series, {"Modality": "MR", "Description": "AX FLAIR"})
    assert p_mr.id == "rm_multiparametrica_2x2"
    assert p_mr.layout_mode == "3-up-1plus2"
    assert p_mr.sync_scroll is False

    top4 = engine.select_series_for_multiview(mr_series, max_slots=4)
    assert len(top4) == 4
    assert all(not str(s["SeriesID"]).endswith("_SCOUT") for s in top4)
    assert top4[0]["Description"] == "AX FLAIR"

    p_fallback = engine.select_protocol([], {"Modality": "DX", "Description": "RX MAO"})
    assert p_fallback.id == "fallback_3up"
    assert p_fallback.layout_mode == "3-up-1plus2"
    assert p_fallback.preset_3d is None


# ---------------------------------------------------------------------------
# 3. Layout 3-Up Assimétrico (1+2) e Preservação de Estado Visual
# ---------------------------------------------------------------------------


def test_layout_3up_assimetrico_e_maximizacao(qapp: QApplication) -> None:
    layout = Layout4Up()
    layout.aplicar_modo_visualizacao("3-up")

    assert not layout.visoes["Axial"].isHidden()
    assert not layout.visoes["Coronal"].isHidden()
    assert not layout.visoes["Sagital"].isHidden()
    assert layout.visoes["3D"].isHidden()

    idx_ax = layout.layout_grade.indexOf(layout.visoes["Axial"])
    idx_cor = layout.layout_grade.indexOf(layout.visoes["Coronal"])
    idx_sag = layout.layout_grade.indexOf(layout.visoes["Sagital"])
    assert layout.layout_grade.getItemPosition(idx_ax) == (0, 0, 2, 1)
    assert layout.layout_grade.getItemPosition(idx_cor) == (0, 1, 1, 1)
    assert layout.layout_grade.getItemPosition(idx_sag) == (1, 1, 1, 1)

    # Maximizar Axial e restaurar 3-up
    layout.alternar_maximizacao(layout.visoes["Axial"])
    assert layout.quadrante_maximizado is layout.visoes["Axial"]
    assert layout.visoes["Coronal"].isHidden()
    assert layout.visoes["Sagital"].isHidden()

    layout.alternar_maximizacao(layout.visoes["Axial"])
    assert layout.quadrante_maximizado is None
    assert not layout.visoes["Coronal"].isHidden()
    assert not layout.visoes["Sagital"].isHidden()
    for v in layout.visoes.values():
        v.interactor.Finalize()
    layout.close()


def test_gerenciador_layouts_captura_estado_visual() -> None:
    fake_win = MagicMock()
    fake_win.vtk_image_ativa = _criar_vtk_image_sintetico()
    fake_win._prop_dicom_ref = {"Modality": "CT", "Description": "Angio"}
    fake_win.modo_projecao_atual = "MIP"
    fake_win.spin_espessura.value.return_value = 18
    fake_win.overlays_visiveis = False

    plano_ax = vtk.vtkPlane()
    plano_ax.SetOrigin(10.0, 10.0, 14.0)
    plano_ax.SetNormal(0.0, 0.0, 1.0)
    ator_ax = vtk.vtkImageSlice()
    ator_ax.GetProperty().SetColorWindow(600.0)
    ator_ax.GetProperty().SetColorLevel(150.0)

    fake_win.coordenador_navegacao.navegador_2d.planos = {"Axial": plano_ax}
    fake_win.coordenador_navegacao.navegador_2d.atores = {"Axial": ator_ax}

    gl = GerenciadorLayouts(fake_win)
    snap: LayoutStateSnapshot = gl.capturar_estado_visual()

    assert snap.vtk_image is fake_win.vtk_image_ativa
    assert snap.ww_wl == (600.0, 150.0)
    assert snap.planos_origens["Axial"] == (10.0, 10.0, 14.0)
    assert snap.planos_normais["Axial"] == (0.0, 0.0, 1.0)
    assert snap.modo_projecao == "MIP"
    assert snap.espessura_mm == 18.0
    assert snap.overlays_visiveis is False


# ---------------------------------------------------------------------------
# 4. Study Browser, Pílulas Contextuais e Troca de Idioma ao Vivo
# ---------------------------------------------------------------------------


def test_study_browser_agrupamento_e_virtual(qapp: QApplication) -> None:
    browser = StudyBrowserWidget()
    series: List[Dict[str, Any]] = [
        {
            "SeriesID": "s_ct_1",
            "Directory": "/exame",
            "Files": [],
            "Description": "TC CRANIO",
            "Number": "2",
            "Modality": "CT",
            "SliceThickness": "1.0",
            "StudyInstanceUID": "1.2.3.4",
            "StudyDescription": "Cranio Rotina",
            "StudyDate": "20260401",
            "NumFrames": 120,
        },
        {
            "SeriesID": "s_ct_2",
            "Directory": "/exame",
            "Files": [],
            "Description": "ANGIO TC",
            "Number": "3",
            "Modality": "CT",
            "SliceThickness": "0.6",
            "StudyInstanceUID": "1.2.3.4",
            "StudyDescription": "Cranio Rotina",
            "StudyDate": "20260401",
            "NumFrames": 300,
        },
    ]
    browser.popular_series(series)
    assert browser.topLevelItemCount() == 1  # Agrupadas no mesmo estudo
    assert browser.count() == 2
    assert browser.resolver_serie_por_key("s_ct_2") is not None

    # Adiciona série virtual [SUB]
    item_virt = QListWidgetItem("[SUB] Subtração Vascular")
    item_virt.setData(Qt.ItemDataRole.UserRole, {"virtual": True})
    browser.addItem(item_virt)
    assert browser.count() == 3
    assert browser.topLevelItemCount() == 2
    browser.close()


def test_barra_contextual_e_retraducao_live(qapp: QApplication) -> None:
    idioma_original = _tradutor_global.idioma
    try:
        host = QWidget()
        host.resize(900, 600)
        barra = BarraContextualFlutuante(host)
        assert barra.isHidden()

        barra.mostrar_mip("MIP", 20)
        assert not barra.isHidden()
        assert barra.spin_espessura.value() == 20
        assert barra.slider_espessura.value() == 20

        barra.mostrar_semente()
        assert not barra.isHidden()
        assert barra._modo_atual == "semente"

        _tradutor_global.definir_idioma("en")
        barra.retraduzir()
        assert "Cancel" in barra.btn_cancelar_semente.text()
        assert tr("btn_medir") == "Measure ▾"

        _tradutor_global.definir_idioma("pt")
        barra.retraduzir()
        assert "Cancelar" in barra.btn_cancelar_semente.text()
        assert tr("btn_medir") == "Medir ▾"

        barra.ocultar()
        assert barra.isHidden()
        host.close()
    finally:
        _tradutor_global.definir_idioma(idioma_original)


# ---------------------------------------------------------------------------
# 5. Formatadores HUD nos 4 Cantos
# ---------------------------------------------------------------------------


def test_formatadores_hud_4_cantos() -> None:
    tr_normal = formatar_hud_topo_direito({"Modality": "CT", "Description": "ANGIO", "SliceThickness": "0.6"})
    assert "CT · ANGIO" in tr_normal
    assert "Thick: 0.6 mm" in tr_normal

    tr_mip = formatar_hud_topo_direito({"Modality": "CT", "Description": "ANGIO"}, modo_projecao="MIP", espessura_mm=20.0)
    assert "MIP Slab: 20.0 mm" in tr_mip

    bl_ct = formatar_hud_inferior_esquerdo(15, 100, -12.5, 600.0, 150.0, cursor_valor=42.0, modalidade="CT")
    assert "Im 15/100" in bl_ct
    assert "Loc: -12.5 mm" in bl_ct
    assert "42 HU" in bl_ct

    bl_mr = formatar_hud_inferior_esquerdo(5, 24, 3.0, 1200.0, 600.0, cursor_valor=350.0, modalidade="MR")
    assert "350 SI" in bl_mr

    br = formatar_hud_inferior_direito(1.5, sync_ativo=True, modo_esquerdo="Z")
    assert "🔗 SYNC" in br
    assert "[ZOOM]" in br
    assert "Zoom: 1.50x" in br


# ---------------------------------------------------------------------------
# 6. Medições Clínicas: Visibilidade por Normal Real + Elipse ROI (SD, HU/SI, TELA 1)
# ---------------------------------------------------------------------------


def test_elipse_roi_sd_unidade_e_multitelas() -> None:
    vtk_img = _criar_vtk_image_sintetico()
    renderer = vtk.vtkRenderer()
    coord = CoordenadorMedidas()

    # Axial CT (HU)
    el_ct = coord.iniciar_elipse(
        renderer, (10.0, 10.0, 10.0), "Axial", (10.0, 10.0, 10.0), vtk_img, plane_normal=(0.0, 0.0, 1.0), modality="CT"
    )
    coord.atualizar_medida(el_ct, (14.0, 10.0, 10.0))
    assert el_ct.estatisticas["unit"] == "HU"
    assert abs(el_ct.estatisticas["mean"] - 50.0) < 3.0
    assert el_ct.estatisticas["sd"] > 5.0
    caption_ct = el_ct.text_actor.GetCaption()
    assert "SD:" in caption_ct
    assert "HU" in caption_ct

    # Multitelas "TELA 1" em MR (deve usar normal (0,0,1) e exibir SI, não HU)
    el_mr = coord.iniciar_elipse(
        renderer, (10.0, 10.0, 10.0), "TELA 1", (10.0, 10.0, 10.0), vtk_img, plane_normal=(0.0, 0.0, 1.0), modality="MR"
    )
    coord.atualizar_medida(el_mr, (14.0, 10.0, 10.0))
    assert el_mr.estatisticas["unit"] == "SI"
    assert el_mr.estatisticas["pixel_count"] > 10
    caption_mr = el_mr.text_actor.GetCaption()
    assert "SI" in caption_mr
    assert "HU" not in caption_mr

    # Visibilidade por fatia em Axial, TELA 1 e plano oblíquo
    coord.verificar_visibilidade("Axial", (10.0, 10.0, 10.2), (0.0, 0.0, 1.0), tol=0.5)
    assert el_ct.actor.GetVisibility() == 1
    coord.verificar_visibilidade("Axial", (10.0, 10.0, 13.0), (0.0, 0.0, 1.0), tol=0.5)
    assert el_ct.actor.GetVisibility() == 0

    coord.verificar_visibilidade("TELA 1", (10.0, 10.0, 12.0), (0.0, 0.0, 1.0), tol=0.5)
    assert el_mr.actor.GetVisibility() == 0
    coord.verificar_visibilidade("TELA 1", (10.0, 10.0, 10.0), (0.0, 0.0, 1.0), tol=0.5)
    assert el_mr.actor.GetVisibility() == 1

    # Plano oblíquo (45° entre Y e Z)
    n_obl = (0.0, 0.70710678, 0.70710678)
    regua_obl = coord.iniciar_regua(renderer, (10.0, 10.0, 10.0), "Axial", (10.0, 10.0, 10.0), plane_normal=n_obl)
    coord.verificar_visibilidade("Axial", (10.0, 10.0, 10.0), n_obl, tol=0.5)
    assert regua_obl.actor.GetVisibility() == 1
    # Deslocar 2 mm ao longo da normal oblíqua oculta a régua
    coord.verificar_visibilidade("Axial", (10.0, 10.0 + 2.0 * n_obl[1], 10.0 + 2.0 * n_obl[2]), n_obl, tol=0.5)
    assert regua_obl.actor.GetVisibility() == 0


# ---------------------------------------------------------------------------
# 7. Atalhos Clínicos + Guarda de Foco
# ---------------------------------------------------------------------------


def test_atalhos_clinicos_e_guarda_de_foco(qapp: QApplication) -> None:
    fake_win = MagicMock()
    fake_win.overlays_visiveis = True
    fake_win.btn_crosshair.isChecked.return_value = False
    fake_win.btn_regua.isChecked.return_value = False
    fake_win.btn_elipse.isChecked.return_value = False
    fake_win.btn_sync_scroll.isChecked.return_value = False
    fake_win.dock_series.isVisible.return_value = True
    fake_win.gerenciador_ferramentas.cancelar_ferramenta_ativa.return_value = True
    fake_win.gerenciador_layouts.alternar_maximizacao_ativo.return_value = True

    filtro = FiltroTeclado(fake_win)

    # Garante foco fora de widgets de texto
    w_base = QWidget()
    w_base.show()
    w_base.setFocus()
    qapp.processEvents()

    def _enviar(key: Qt.Key, mods: Qt.KeyboardModifier = Qt.KeyboardModifier.NoModifier, text: str = "") -> bool:
        ev = QKeyEvent(QEvent.Type.KeyPress, key, mods, text)
        return filtro.eventFilter(w_base, ev)

    assert _enviar(Qt.Key.Key_1) is True
    fake_win.gerenciador_ferramentas.on_preset_changed.assert_called_with("cerebro")

    assert _enviar(Qt.Key.Key_4) is True
    fake_win.gerenciador_ferramentas.on_preset_changed.assert_called_with("angio_tc")

    assert _enviar(Qt.Key.Key_Z) is True
    fake_win.gerenciador_ferramentas.definir_modo_interacao_esquerdo.assert_called_with("Z")

    assert _enviar(Qt.Key.Key_M) is True
    fake_win.gerenciador_ferramentas.alternar_mip_rapido.assert_called_once()

    assert _enviar(Qt.Key.Key_O) is True
    fake_win.gerenciador_layouts.aplicar_visibilidade_overlays.assert_called_with(False)

    assert _enviar(Qt.Key.Key_R, Qt.KeyboardModifier.ShiftModifier) is True
    fake_win.gerenciador_ferramentas.resetar_camera_ativo.assert_called_with(reset_geral=True)

    assert _enviar(Qt.Key.Key_Space) is True
    fake_win.gerenciador_layouts.alternar_maximizacao_ativo.assert_called_once()

    assert _enviar(Qt.Key.Key_Tab) is True
    fake_win.dock_series.setVisible.assert_called_with(False)

    assert _enviar(Qt.Key.Key_Escape) is True
    fake_win.gerenciador_ferramentas.cancelar_ferramenta_ativa.assert_called_once()

    assert _enviar(Qt.Key.Key_Question, text="?") is True
    fake_win.mostrar_atalhos_clinicos.assert_called_once()

    # Guarda de foco: dentro de QLineEdit ou QSpinBox, nenhum atalho pode ser interceptado!
    fake_win.gerenciador_ferramentas.reset_mock()
    for campo in (QLineEdit(), QSpinBox()):
        campo.show()
        campo.setFocus()
        qapp.processEvents()
        if QApplication.focusWidget() is campo:
            assert filtro.eventFilter(campo, QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_1, Qt.KeyboardModifier.NoModifier, "1")) is False
            assert filtro.eventFilter(campo, QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_M, Qt.KeyboardModifier.NoModifier, "m")) is False
            assert filtro.eventFilter(campo, QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Space, Qt.KeyboardModifier.NoModifier, " ")) is False
        campo.close()

    fake_win.gerenciador_ferramentas.on_preset_changed.assert_not_called()
    fake_win.gerenciador_ferramentas.alternar_mip_rapido.assert_not_called()
    w_base.close()
