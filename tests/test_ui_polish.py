# -*- coding: utf-8 -*-
"""
Testes automatizados de regressão do pacote de polimento UX/UI clínico:
- Zero warnings `Could not parse stylesheet` durante inicialização da MainWindow e trocas de layout
- Barra de status clínica de navegação (perfil rápido + resumo ao vivo) e modos diretos da toolbar
- Consistência dos 4 cantos de HUD nos 3 planos do layout `3-up (1+2)`, anti-colisão com a bússola
  superior (`<= 38%` largura) e micro-botões de hover nos viewports
- Agrupamento unificado de estudos no `StudyBrowserWidget` (sem divisão acima/abaixo de `"Estudo DICOM"`),
  cards compactos com badge na thumbnail e scrollbar escura
- Helper `aplicar_barra_titulo_escura_windows` seguro em qualquer ambiente
"""
from __future__ import annotations

from typing import Any, List, Optional

import numpy as np
import pytest
from PyQt6.QtCore import QMessageLogContext, QtMsgType, qInstallMessageHandler
from PyQt6.QtWidgets import QApplication

from core.navigation_bindings import preset_config
from core.volume_bridge import VolumeGeometry, numpy_to_vtk_image
from core.vtk_bootstrap import bootstrap_vtk_factories
from exibicao.formatador_hud import calcular_max_chars_hud
from exibicao.layout_4_up import Layout4Up
from navegacao.coordenador import CoordenadorNavegacao
from ui.study_browser import StudyBrowserWidget
from ui.textos_e_estilos import aplicar_barra_titulo_escura_windows
from ui.toolbar_icons import obter_icone_toolbar


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    bootstrap_vtk_factories()
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    assert isinstance(app, QApplication)
    return app


def test_zero_qt_stylesheet_warnings_na_mainwindow_e_troca_de_layouts(qapp: QApplication) -> None:
    """Instala `qInstallMessageHandler` e garante zero `Could not parse stylesheet` na inicialização e layouts."""
    from interface import MainWindow

    mensagens: List[str] = []

    def _handler(_msg_type: QtMsgType, _ctx: QMessageLogContext, message: Optional[str]) -> None:
        mensagens.append(str(message or ""))

    anterior = qInstallMessageHandler(_handler)
    win: Any = None
    try:
        win = MainWindow()
        win.resize(1280, 760)
        qapp.processEvents()

        # Testa troca por todos os layouts MPR e dinâmicos
        for modo in ("1-up", "3-up", "4-up", "1x2", "2x2", "3-up"):
            win.gerenciador_layouts.alterar_layout_modo(modo)
            qapp.processEvents()
    finally:
        if win is not None:
            lay = getattr(win.coordenador_exibicao, "widget_layout_ativo", None)
            if lay is not None and hasattr(lay, "visoes"):
                for q in lay.visoes.values():
                    if hasattr(q, "interactor"):
                        try:
                            q.interactor.Finalize()
                        except Exception:
                            pass
            win.close()
            win.deleteLater()
            qapp.processEvents()
        qInstallMessageHandler(anterior)

    erros_qss = [m for m in mensagens if "Could not parse stylesheet" in m]
    assert erros_qss == [], f"Warnings de stylesheet detectados: {erros_qss}"


def test_barra_status_navegacao_toolbar_modos_e_menu_enxuto(qapp: QApplication) -> None:
    """Valida barra de status clínica (~26 px), botões W/L/Zoom/Pan/Reset e menu `⋮` unificado."""
    from interface import MainWindow

    win: Any = MainWindow()
    try:
        sb = win.statusBar()
        assert sb is not None
        assert sb.maximumHeight() <= 26
        assert hasattr(win, "nav_status_widget")
        assert "OHIF" in win.nav_status_widget.btn_perfil.text()
        assert "Zoom" in win.nav_status_widget.lbl_resumo.text()

        # Troca de perfil via ViewerStore atualiza pílula e resumo ao vivo
        win.store.set_navigation_config(preset_config("radiant"), persist=False)
        assert "RadiAnt" in win.nav_status_widget.btn_perfil.text()
        assert "W/L" in win.nav_status_widget.lbl_resumo.text()

        win.store.set_navigation_config(preset_config("notebook"), persist=False)
        assert "Notebook" in win.nav_status_widget.btn_perfil.text()
        assert "Dir: W/L" in win.nav_status_widget.lbl_resumo.text() or "R: W/L" in win.nav_status_widget.lbl_resumo.text()

        # Modos diretos da toolbar (W/L, Zoom, Pan, Reset) com exclusividade visual
        assert win.btn_modo_wl.isChecked() is True
        assert win.btn_modo_zoom.isChecked() is False
        assert win.btn_modo_pan.isChecked() is False
        assert hasattr(win, "btn_reset_vista")

        win.gerenciador_ferramentas.definir_modo_interacao_esquerdo("Z")
        assert win.btn_modo_wl.isChecked() is False
        assert win.btn_modo_zoom.isChecked() is True
        assert win.btn_modo_pan.isChecked() is False

        # Ativar Mira desmarca modos normais; Esc restaura destaque do modo esquerdo ativo (Z)
        win.btn_crosshair.setChecked(True)
        assert win.btn_modo_zoom.isChecked() is False
        win.gerenciador_ferramentas.cancelar_ferramenta_ativa()
        assert win.btn_crosshair.isChecked() is False
        assert win.btn_modo_zoom.isChecked() is True

        # Menu `⋮` enxuto: 1 entrada unificada de ajuda + Mouse + HW + Idioma + Sobre
        acoes_menu = [a.text() for a in win.menu_mais.actions() if not a.isSeparator()]
        assert len(acoes_menu) == 5
        assert any("Ajuda" in t or "Help" in t for t in acoes_menu)
        assert any("Mouse" in t for t in acoes_menu)
        assert any("Hardware" in t for t in acoes_menu)

        # Ícones vetoriais uniformes válidos (incluindo Layout de alto contraste)
        for nome_ic in ("open", "layout", "sync", "wl", "zoom", "pan", "reset", "presets", "mip", "crosshair", "reslice", "ruler", "vascular", "anonymize"):
            assert not obter_icone_toolbar(nome_ic).isNull()

        # Botão `«` / `»` do painel lateral
        assert hasattr(win, "btn_recolher_dock")
        assert hasattr(win, "btn_expandir_dock")

        # Helper nativo Windows dark titlebar executa sem erro
        res_dwm = aplicar_barra_titulo_escura_windows(win)
        assert isinstance(res_dwm, bool)
    finally:
        for q in win.coordenador_exibicao.widget_layout_ativo.visoes.values():
            try:
                q.interactor.Finalize()
            except Exception:
                pass
        win.close()
        win.deleteLater()
        qapp.processEvents()


def test_consistencia_hud_3up_e_anti_colisao_bussola(qapp: QApplication) -> None:
    """Garante HUD inferior consistente em Axial/Coronal/Sagital no 3-up e zero colisão com bússola."""
    lay = Layout4Up()
    lay.resize(1200, 760)
    lay.aplicar_modo_visualizacao("3-up")
    qapp.processEvents()

    arr = np.full((16, 32, 32), 180, dtype=np.int16)
    vol = numpy_to_vtk_image(arr, VolumeGeometry.create((1.0, 1.0, 2.0), (0, 0, 0), (1, 0, 0, 0, 1, 0, 0, 0, 1)))
    coord = CoordenadorNavegacao()
    coord.inicializar_visualizacao(vol, lay.visoes)

    prop_longa = {
        "Nome": "MARIA APARECIDA DOS SANTOS OLIVEIRA CAVALCANTI",
        "Inst": "HOSPITAL UNIVERSITARIO REGIONAL DE ALTA COMPLEXIDADE CLINICA",
        "Data": "20260315",
        "Hora": "143022",
        "Modality": "CT",
        "Description": "ANGIOTC ARTERIAS INTRACRANIANAS 0.625MM",
        "SliceThickness": "0.625",
        "Number": "3",
    }
    coord.navegador_2d.definir_contexto_serie(prop_longa)

    for plano in ("Axial", "Coronal", "Sagital"):
        coord.navegador_2d.atualizar_largura_viewport(plano, 480)
        q = lay.visoes[plano]
        bl = coord.navegador_2d.bottom_left_actors[plano]
        br = coord.navegador_2d.bottom_right_actors[plano]
        tl = coord.navegador_2d.meta_actors[plano]
        tr_act = coord.navegador_2d.top_right_actors[plano]

        # Todos os 3 planos têm HUD inferior visível, populado e com margem fixa exata (+12/+10 e -12/+10)
        assert bl.GetVisibility() == 1
        assert br.GetVisibility() == 1
        assert "Im " in (bl.GetInput() or "")
        assert "W:" in (bl.GetInput() or "")
        assert "Zoom:" in (br.GetInput() or "")
        assert tuple(bl.GetPositionCoordinate().GetValue()[:2]) == (12.0, 10.0)
        assert tuple(br.GetPositionCoordinate().GetValue()[:2]) == (-12.0, 10.0)
        assert tuple(tr_act.GetPositionCoordinate().GetValue()[:2]) == (-12.0, -38.0)

        # Texto do canto superior esquerdo respeita limite <= 38% da largura (não invade a bússola central!)
        max_c = calcular_max_chars_hud(480)
        for linha in (tl.GetInput() or "").splitlines():
            assert len(linha) <= max_c

        # Micro-botões de hover presentes e ocultos por padrão
        assert hasattr(q, "btn_hover_reset")
        assert hasattr(q, "btn_hover_max")
        assert q._hover_controls.isHidden() is True

    # Em MPR da mesma série, demografia completa só no Axial; Coronal/Sagital exibem bloco enxuto
    assert "Paciente:" in (coord.navegador_2d.meta_actors["Axial"].GetInput() or "")
    assert "Paciente:" not in (coord.navegador_2d.meta_actors["Coronal"].GetInput() or "")
    assert "CORONAL" in (coord.navegador_2d.meta_actors["Coronal"].GetInput() or "")
    assert "Paciente:" not in (coord.navegador_2d.meta_actors["Sagital"].GetInput() or "")
    assert "SAGITAL" in (coord.navegador_2d.meta_actors["Sagital"].GetInput() or "")

    for q in lay.visoes.values():
        q.interactor.Finalize()
    lay.close()


def test_study_browser_agrupamento_sem_divisao_cards_compactos_e_scrollbar(qapp: QApplication) -> None:
    """Garante que séries do mesmo estudo nunca fiquem divididas acima/abaixo de 'Estudo DICOM'."""
    browser = StudyBrowserWidget()
    series_mistas = [
        # Série sem StudyDescription e em subpasta 2 (antes dividiria ou nomearia como Estudo DICOM)
        {
            "SeriesID": "s_3",
            "Files": [],
            "Directory": r"D:\Exames\Pac1\SER003",
            "Description": "Bone 1mm",
            "Number": "3",
            "Modality": "CT",
            "NumFrames": 180,
            "StudyInstanceUID": " 1.2.840.9999 ",
            "StudyDescription": "",
            "StudyDate": "",
            "SliceThickness": "1.0",
        },
        # Série órfã sem StudyInstanceUID (ex.: captura/reformatada) dentro do mesmo exame
        {
            "SeriesID": "s_1",
            "Files": [],
            "Directory": r"D:\Exames\Pac1\SER001",
            "Description": "Scout Localizer",
            "Number": "1",
            "Modality": "CT",
            "NumFrames": 2,
            "StudyInstanceUID": "",
            "StudyDescription": "",
            "StudyDate": "",
            "SliceThickness": "5.0",
        },
        # Série com StudyDescription e StudyDate preenchidos
        {
            "SeriesID": "s_2",
            "Files": [],
            "Directory": r"D:\Exames\Pac1\SER002",
            "Description": "Brain 5mm",
            "Number": "2",
            "Modality": "CT",
            "NumFrames": 36,
            "StudyInstanceUID": "1.2.840.9999",
            "StudyDescription": "TC CRANIO SEM CONTRASTE",
            "StudyDate": "20260320",
            "SliceThickness": "5.0",
        },
    ]

    browser.popular_series(series_mistas)

    # Deve existir APENAS 1 nó raiz de estudo (zero divisão acima/abaixo de 'Estudo DICOM')
    assert browser.topLevelItemCount() == 1
    no_estudo = browser.topLevelItem(0)
    assert no_estudo is not None
    assert "TC CRANIO SEM CONTRASTE" in no_estudo.text(0)
    assert "20/03/2026" in no_estudo.text(0)
    assert no_estudo.childCount() == 3

    # Ordenação numérica das séries dentro do estudo: #1, #2, #3
    assert "#1" in browser._cards_by_key["s_1"].lbl_desc.text()
    assert "#2" in browser._cards_by_key["s_2"].lbl_desc.text()
    assert "#3" in browser._cards_by_key["s_3"].lbl_desc.text()

    # Cards compactos (62px) com badge posicionada sobre a thumbnail + scrollbar escura aplicada
    child0 = no_estudo.child(0)
    assert child0 is not None
    assert child0.sizeHint(0).height() == 62
    assert browser._cards_by_key["s_2"].lbl_badge.parentWidget() is browser._cards_by_key["s_2"]._thumb_box
    vbar = browser.verticalScrollBar()
    assert vbar is not None
    assert "#14171d" in vbar.styleSheet()
    browser.close()
