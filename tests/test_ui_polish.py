# -*- coding: utf-8 -*-
"""
Testes automatizados de regressão do polimento UX/UI clínico e controle de mouse em primeira classe:
- Zero warnings `Could not parse stylesheet` durante inicialização, popover de mouse e trocas de layout
- Grupo interativo de Navegação por Mouse na toolbar (`Esq`/`Dir`/`Meio` + popover `[🖱️ ▾]`),
  persistência em `navigation_bindings.json`, propagação ao vivo em `ViewerStore` e `FiltroEventosDicom`,
  e atualização automática da pílula `Esq` ao ativar `Régua`/`Mira`
- Remoção da barra de status inferior e do rodapé redundante do Study Browser, rótulos limpos (`Sync`/`Mira`),
  menu `⋮` enxuto e toolbar cabendo confortavelmente em 1366×768
- HUD 3-up com fundo semitransparente + sombra, sem duplicação no topo-direito de Coronal/Sagital,
  limpeza de `HU` no `QEvent.Type.Leave`, e enquadramento 2D com margem de ~10%
- Study Browser com cabeçalho sem truncar data `DD/MM/AAAA`, agrupamento único e scrollbar escura
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, List, Optional
from unittest.mock import MagicMock

import numpy as np
import pytest
from PyQt6.QtCore import QEvent, QMessageLogContext, QObject, QPointF, Qt, QtMsgType, qInstallMessageHandler
from PyQt6.QtWidgets import QApplication, QStatusBar
from vtkmodules.vtkRenderingCore import vtkRenderer

from core.navigation_bindings import load_navigation_config, preset_config
from core.viewer_store import ViewerStore
from core.volume_bridge import VolumeGeometry, numpy_to_vtk_image
from core.vtk_bootstrap import bootstrap_vtk_factories
from exibicao.formatador_hud import calcular_max_chars_hud
from exibicao.layout_4_up import Layout4Up
from navegacao.coordenador import CoordenadorNavegacao
from navegacao.filtros_eventos import FiltroEventosDicom
from ui.mouse_toolbar_group import MouseToolbarGroup
from ui.study_browser import StudyBrowserWidget, StudyHeaderWidget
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


class _StubInteractor(QObject):
    def __init__(self, height: int = 400) -> None:
        super().__init__()
        self._height = height
        self.renderer = vtkRenderer()
        self.render_window = MagicMock()
        self.render_window.GetSize.return_value = (400, height)
        col = MagicMock()
        col.GetFirstRenderer.return_value = self.renderer
        self.render_window.GetRenderers.return_value = col
        self.cursor: Any = Qt.CursorShape.ArrowCursor

    def GetRenderWindow(self) -> Any:
        return self.render_window

    def SetInteractorStyle(self, _style: Any) -> None:
        pass

    def Disable(self) -> None:
        pass

    def setMouseTracking(self, _enable: bool) -> None:
        pass

    def setCursor(self, cursor: Any) -> None:
        self.cursor = cursor

    def devicePixelRatioF(self) -> float:
        return 1.0

    def height(self) -> int:
        return self._height

    def installEventFilter(self, _obj: Any) -> None:
        pass

    def removeEventFilter(self, _obj: Any) -> None:
        pass


def test_zero_qt_stylesheet_warnings_na_mainwindow_e_troca_de_layouts(qapp: QApplication) -> None:
    """Instala `qInstallMessageHandler` e garante zero `Could not parse stylesheet` em toda a UI."""
    from interface import MainWindow

    mensagens: List[str] = []

    def _handler(_msg_type: QtMsgType, _ctx: QMessageLogContext, message: Optional[str]) -> None:
        mensagens.append(str(message or ""))

    anterior = qInstallMessageHandler(_handler)
    win: Any = None
    try:
        win = MainWindow()
        win.resize(1366, 768)
        qapp.processEvents()

        # Popover de mouse também não pode emitir erros de QSS
        win.mouse_toolbar_group.popover.sincronizar_com_config(win.store.get_navigation_config())
        qapp.processEvents()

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


def test_toolbar_mouse_primeira_classe_sem_statusbar_e_ferramentas_esquerdo(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    """
    Valida:
    - Mudança direta de `Esq`/`Dir`/`Meio` pela toolbar atualizando `ViewerStore`, JSON e `FiltroEventosDicom`
    - Popover `[🖱️ ▾]` (perfis, roda, modificadores, sensibilidade, inversão, Restaurar Padrão)
    - Atualização automática da pílula `Esq` ao ativar `Régua`/`Mira` e restauração no `Esc`
    - Ausência de barra de status inferior e de rodapé redundante no Study Browser
    - Rótulos limpos de `Sync`/`Mira` (sem Unicode duplicado), botão `⋮` e largura <= 1366px
    """
    from interface import MainWindow

    win: Any = MainWindow()
    cfg_json = tmp_path / "navigation_bindings.json"
    try:
        # Redireciona persistência para tmp_path para não sujar o AppData real durante testes
        win.mouse_toolbar_group._config_path = str(cfg_json)
        win.mouse_toolbar_group.popover._config_path = str(cfg_json)
        win.store.set_navigation_config(preset_config("ohif"), persist=False)

        # 1. Sem barra de status inferior e sem faixa redundante de ajuda no rodapé do Study Browser
        assert win.findChild(QStatusBar) is None
        assert not hasattr(win, "nav_status_widget")
        assert not hasattr(win, "btn_dicas")
        assert not hasattr(win, "btn_atalhos_rodape")

        # 2. Toolbar enxuta: rótulos limpos de Sync e Mira (sem emoji/símbolo Unicode duplicado)
        assert win.btn_sync_scroll.text() == "Sync"
        assert "🔗" not in win.btn_sync_scroll.text()
        assert win.btn_crosshair.text() in ("Mira", "Crosshair")
        assert "⌖" not in win.btn_crosshair.text()
        assert win.btn_mais.objectName() == "btn_mais_overflow"
        assert win.btn_mais.width() >= 32
        assert win.toolbar.sizeHint().width() <= 1366

        # Menu `⋮` enxuto (sem entrada redundante de Configurar Mouse): Ajuda + Hardware + Idioma + Sobre
        acoes_menu = [a.text() for a in win.menu_mais.actions() if not a.isSeparator()]
        assert len(acoes_menu) == 4
        assert any("Ajuda" in t or "Help" in t for t in acoes_menu)
        assert any("Hardware" in t for t in acoes_menu)
        assert not any("Mouse" in t for t in acoes_menu)

        # 3. Pílulas iniciais refletem perfil OHIF: Esq: W/L · Dir: Zoom · Meio: Pan
        mtg: MouseToolbarGroup = win.mouse_toolbar_group
        assert "W/L" in mtg.btn_esq.text()
        assert "Zoom" in mtg.btn_dir.text()
        assert "Pan" in mtg.btn_meio.text()

        # 4. Atualização automática da pílula `Esq` ao ativar Régua e Mira + restauração no Esc
        win.btn_regua.setChecked(True)
        assert win.store.active_tool == "Regua"
        assert "Régua" in mtg.btn_esq.text() or "Ruler" in mtg.btn_esq.text()
        assert bool(mtg.btn_esq.property("toolActive")) is True

        win.btn_crosshair.setChecked(True)
        assert win.store.active_tool == "Crosshair"
        assert "Mira" in mtg.btn_esq.text() or "Crosshair" in mtg.btn_esq.text()
        assert bool(mtg.btn_esq.property("toolActive")) is True

        win.gerenciador_ferramentas.cancelar_ferramenta_ativa()
        assert win.store.active_tool == "Normal"
        assert "W/L" in mtg.btn_esq.text()
        assert bool(mtg.btn_esq.property("toolActive")) is False

        # Atalhos W / Z / P refletem imediatamente na pílula `Esq`
        win.gerenciador_ferramentas.definir_modo_interacao_esquerdo("Z")
        assert "Zoom" in mtg.btn_esq.text()
        win.gerenciador_ferramentas.definir_modo_interacao_esquerdo("W")
        assert "W/L" in mtg.btn_esq.text()

        # 5. Mudança direta de Esq / Dir / Meio pela toolbar -> ViewerStore + JSON + FiltroEventosDicom
        arr = np.full((16, 32, 32), 200, dtype=np.int16)
        vol = numpy_to_vtk_image(arr, VolumeGeometry.create((1.0, 1.0, 2.0), (0, 0, 0), (1, 0, 0, 0, 1, 0, 0, 0, 1)))
        inter = _StubInteractor()
        coord = CoordenadorNavegacao(viewer_host=win)
        coord.navegador_2d.configurar_mpr(vol, {"Axial": inter.renderer})
        filtro = FiltroEventosDicom(
            "Axial",
            coord.navegador_2d,
            inter,
            coordenador=coord,
            viewer_host=win,
            store=win.store,
        )
        coord.filtros_eventos["Axial"] = filtro
        win.coordenador_navegacao = coord

        # Muda Esq -> Pan, Dir -> W/L, Meio -> Navegar Fatias diretamente pela toolbar
        mtg.definir_acao_botao("left_drag", "pan")
        mtg.definir_acao_botao("right_drag", "window_level")
        mtg.definir_acao_botao("middle_drag", "stack_scroll")

        cfg_atual = win.store.get_navigation_config()
        assert cfg_atual.left_drag == "pan"
        assert cfg_atual.right_drag == "window_level"
        assert cfg_atual.middle_drag == "stack_scroll"
        assert "Pan" in mtg.btn_esq.text()
        assert "W/L" in mtg.btn_dir.text()
        assert "Fatias" in mtg.btn_meio.text() or "Scroll" in mtg.btn_meio.text()
        assert load_navigation_config(str(cfg_json)) == cfg_atual

        # Verifica efeito imediato no FiltroEventosDicom:
        # a) Botão Esquerdo -> Pan move posição da câmera
        cam = inter.renderer.GetActiveCamera()
        pos_antes = tuple(cam.GetPosition())
        assert filtro.eventFilter(
            inter, _StubMouseEvent(QEvent.Type.MouseButtonPress, 100, 100, Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton)
        ) is True
        assert filtro.eventFilter(
            inter, _StubMouseEvent(QEvent.Type.MouseMove, 140, 120, Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton)
        ) is True
        assert tuple(cam.GetPosition()) != pos_antes
        filtro.eventFilter(
            inter, _StubMouseEvent(QEvent.Type.MouseButtonRelease, 140, 120, Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton)
        )

        # b) Botão Direito -> W/L altera WW
        ww_antes = float(coord.navegador_2d.atores["Axial"].GetProperty().GetColorWindow())
        assert filtro.eventFilter(
            inter, _StubMouseEvent(QEvent.Type.MouseButtonPress, 100, 100, Qt.MouseButton.RightButton, Qt.MouseButton.RightButton)
        ) is True
        assert filtro.eventFilter(
            inter, _StubMouseEvent(QEvent.Type.MouseMove, 140, 100, Qt.MouseButton.NoButton, Qt.MouseButton.RightButton)
        ) is True
        assert float(coord.navegador_2d.atores["Axial"].GetProperty().GetColorWindow()) > ww_antes
        filtro.eventFilter(
            inter, _StubMouseEvent(QEvent.Type.MouseButtonRelease, 140, 100, Qt.MouseButton.RightButton, Qt.MouseButton.NoButton)
        )

        # c) Botão do Meio -> Stack Scroll avança fatia
        z_antes = float(coord.navegador_2d.planos["Axial"].GetOrigin()[2])
        assert filtro.eventFilter(
            inter, _StubMouseEvent(QEvent.Type.MouseButtonPress, 100, 100, Qt.MouseButton.MiddleButton, Qt.MouseButton.MiddleButton)
        ) is True
        assert filtro.eventFilter(
            inter, _StubMouseEvent(QEvent.Type.MouseMove, 100, 130, Qt.MouseButton.NoButton, Qt.MouseButton.MiddleButton)
        ) is True
        assert float(coord.navegador_2d.planos["Axial"].GetOrigin()[2]) != pytest.approx(z_antes)
        filtro.eventFilter(
            inter, _StubMouseEvent(QEvent.Type.MouseButtonRelease, 100, 130, Qt.MouseButton.MiddleButton, Qt.MouseButton.NoButton)
        )

        # 6. Popover `[🖱️ ▾]`: perfil em 1 clique + inversão + slider + Restaurar Padrão
        pop = mtg.popover
        pop.aplicar_perfil("horos")
        assert win.store.get_navigation_config().profile == "horos"
        assert "Pan" in mtg.btn_dir.text()

        pop.chk_invert_wheel.setChecked(True)
        pop.chk_invert_zoom.setChecked(True)
        pop.slider_wl.setValue(35)
        assert win.store.get_navigation_config().invert_wheel is True
        assert win.store.get_navigation_config().invert_zoom is True
        assert win.store.get_navigation_config().wl_sensitivity == pytest.approx(3.5)

        pop.restaurar_padrao()
        assert win.store.get_navigation_config() == preset_config("ohif")
        assert "W/L" in mtg.btn_esq.text()
        assert "Zoom" in mtg.btn_dir.text()
        assert "Pan" in mtg.btn_meio.text()

        # Ícones vetoriais (incluindo novo ícone `mouse`) e helper DWM
        for nome_ic in ("open", "layout", "sync", "mouse", "reset", "presets", "mip", "crosshair", "reslice", "ruler", "vascular", "anonymize"):
            assert not obter_icone_toolbar(nome_ic).isNull()
        assert isinstance(aplicar_barra_titulo_escura_windows(win), bool)
    finally:
        for q in win.coordenador_exibicao.widget_layout_ativo.visoes.values():
            try:
                q.interactor.Finalize()
            except Exception:
                pass
        win.close()
        win.deleteLater()
        qapp.processEvents()


def test_consistencia_hud_3up_contraste_leave_hu_e_enquadramento_10pct(qapp: QApplication) -> None:
    """
    Garante:
    - Fundo escuro semitransparente (`BackgroundOpacity == 0.45`) e sombra nos textos de HUD e bússola
    - Canto superior direito livre nos viewports secundários (`Coronal` e `Sagital`) do 3-up
    - Limpeza automática de `HU` ao disparar `QEvent.Type.Leave` no viewport
    - Margem de ~10% (`parallel_scale >= half_h_mm * 1.10`) no enquadramento inicial e no `Reset`
    """
    lay = Layout4Up()
    lay.resize(1200, 760)
    lay.aplicar_modo_visualizacao("3-up")
    qapp.processEvents()

    # Volume 200x200x160 mm (spacing 2mm, dims 100x100x80 -> spans ~198, 198, 158 mm)
    arr = np.full((80, 100, 100), 180, dtype=np.int16)
    vol = numpy_to_vtk_image(arr, VolumeGeometry.create((2.0, 2.0, 2.0), (0, 0, 0), (1, 0, 0, 0, 1, 0, 0, 0, 1)))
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

    bounds = vol.GetBounds()
    half_y = (bounds[3] - bounds[2]) / 2.0
    half_z = (bounds[5] - bounds[4]) / 2.0

    for plano in ("Axial", "Coronal", "Sagital"):
        coord.navegador_2d.atualizar_largura_viewport(plano, 480)
        q = lay.visoes[plano]
        bl = coord.navegador_2d.bottom_left_actors[plano]
        br = coord.navegador_2d.bottom_right_actors[plano]
        tl = coord.navegador_2d.meta_actors[plano]
        tr_act = coord.navegador_2d.top_right_actors[plano]

        # Contraste sobre osso branco: fundo semitransparente 0.45 + sombra em HUD e bússola
        for ator in (tl, tr_act, bl, br, *coord.navegador_2d.bussola_actors[plano].values()):
            tp = ator.GetTextProperty()
            assert tp.GetShadow() == 1
            assert tuple(tp.GetBackgroundColor()) == (0.0, 0.0, 0.0)
            assert tp.GetBackgroundOpacity() == pytest.approx(0.45)

        # HUD inferior visível e consistente nos 3 planos
        assert bl.GetVisibility() == 1
        assert br.GetVisibility() == 1
        assert "Im " in (bl.GetInput() or "")
        assert "W:" in (bl.GetInput() or "")
        assert "Zoom:" in (br.GetInput() or "")
        assert tuple(bl.GetPositionCoordinate().GetValue()[:2]) == (12.0, 10.0)
        assert tuple(br.GetPositionCoordinate().GetValue()[:2]) == (-12.0, 10.0)

        # Anti-colisão com a bússola superior (<= 38% largura)
        max_c = calcular_max_chars_hud(480)
        for linha in (tl.GetInput() or "").splitlines():
            assert len(linha) <= max_c

        # Margem de ~10% no enquadramento 2D inicial e após Reset
        cam = coord.navegador_2d.renderers_2d[plano].GetActiveCamera()
        half_ref = half_y if plano == "Axial" else half_z
        assert float(cam.GetParallelScale()) >= half_ref * 1.10 - 1e-4

        cam.SetParallelScale(half_ref * 0.4)
        coord.navegador_2d.resetar_camera_visao(plano)
        assert float(cam.GetParallelScale()) >= half_ref * 1.10 - 1e-4

        # Micro-botões de hover ocultos por padrão
        assert hasattr(q, "btn_hover_reset")
        assert hasattr(q, "btn_hover_max")
        assert q._hover_controls.isHidden() is True

    # Axial mantém topo-direito populado e visível; Coronal e Sagital deixam topo-direito livre (sem duplicação)
    assert coord.navegador_2d.top_right_actors["Axial"].GetVisibility() == 1
    assert "CT ·" in (coord.navegador_2d.top_right_actors["Axial"].GetInput() or "")
    for plano_sec in ("Coronal", "Sagital"):
        assert coord.navegador_2d.top_right_actors[plano_sec].GetVisibility() == 0
        assert (coord.navegador_2d.top_right_actors[plano_sec].GetInput() or "") == ""
        assert "Paciente:" not in (coord.navegador_2d.meta_actors[plano_sec].GetInput() or "")
        assert plano_sec.upper() in (coord.navegador_2d.meta_actors[plano_sec].GetInput() or "")

    # Limpeza automática de HU no QEvent.Type.Leave do viewport
    coord.navegador_2d.atualizar_overlays_viewport("Axial", cursor_valor=345.0)
    assert "345 HU" in (coord.navegador_2d.bottom_left_actors["Axial"].GetInput() or "")

    filtro_ax = coord.filtros_eventos["Axial"]
    filtro_ax.eventFilter(filtro_ax.interactor, QEvent(QEvent.Type.Leave))
    assert "HU" not in (coord.navegador_2d.bottom_left_actors["Axial"].GetInput() or "")

    coord.render_scheduler.cancel_all()
    for q in lay.visoes.values():
        q.interactor.Finalize()
    lay.close()


def test_study_browser_agrupamento_sem_divisao_data_completa_e_scrollbar(qapp: QApplication) -> None:
    """Garante cabeçalho com data completa (`DD/MM/AAAA`) sem truncamento, estudo único e scrollbar escura."""
    browser = StudyBrowserWidget()
    browser.resize(235, 500)
    series_mistas = [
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
        {
            "SeriesID": "s_2",
            "Files": [],
            "Directory": r"D:\Exames\Pac1\SER002",
            "Description": "Brain 5mm",
            "Number": "2",
            "Modality": "CT",
            "NumFrames": 36,
            "StudyInstanceUID": "1.2.840.9999",
            "StudyDescription": "TOMOGRAFIA COMPUTADORIZADA DE CRANIO E ANGIOTC ARTERIAL COMPLETA",
            "StudyDate": "20260320",
            "SliceThickness": "5.0",
        },
    ]

    browser.popular_series(series_mistas)
    qapp.processEvents()

    # Apenas 1 nó raiz de estudo (zero divisão acima/abaixo de 'Estudo DICOM')
    assert browser.topLevelItemCount() == 1
    no_estudo = browser.topLevelItem(0)
    assert no_estudo is not None
    assert no_estudo.childCount() == 3

    # Cabeçalho do estudo mantém data completa (`20/03/2026`) em subtítulo próprio sem truncamento
    header = browser.itemWidget(no_estudo, 0)
    assert isinstance(header, StudyHeaderWidget)
    assert "20/03/2026" in header.lbl_data.text()
    assert "3 séries" in header.lbl_data.text()
    assert "TOMOGRAFIA COMPUTADORIZADA" in header.lbl_titulo.full_text()

    # Ordenação numérica das séries: #1, #2, #3 + cards compactos (62px) + badge sobre thumbnail
    assert "#1" in browser._cards_by_key["s_1"].lbl_desc.text()
    assert "#2" in browser._cards_by_key["s_2"].lbl_desc.text()
    assert "#3" in browser._cards_by_key["s_3"].lbl_desc.text()

    child0 = no_estudo.child(0)
    assert child0 is not None
    assert child0.sizeHint(0).height() == 62
    assert browser._cards_by_key["s_2"].lbl_badge.parentWidget() is browser._cards_by_key["s_2"]._thumb_box
    vbar = browser.verticalScrollBar()
    assert vbar is not None
    assert "#14171d" in vbar.styleSheet()
    browser.close()
