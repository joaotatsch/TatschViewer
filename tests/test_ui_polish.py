# -*- coding: utf-8 -*-
"""
Testes automatizados de regressão do polimento UX/UI clínico:
- Zero warnings `Could not parse stylesheet` durante inicialização, popover de mouse e trocas de layout
- 3 ícones SVG de silhueta de mouse (`mouse_left`, `mouse_middle`, `mouse_right`) sem prefixos `Esq:/Dir:/Meio:`
- Remoção completa das "Dicas de Navegação" e da imagem `icones/tela_boas_vindas.png`
- Sondagem real de OpenGL (`probe_opengl_with_qt` / `detect_hardware_profile`) e detecção de GPU híbrida (NVIDIA Optimus)
- Toolbar responsiva mantendo `Anonimizar` e `⋮` sempre visíveis em janelas não maximizadas (`1100x720`, `1024x700`)
- Mudança direta de `Esq`/`Dir`/`Meio` pela toolbar atualizando `ViewerStore`, JSON e `FiltroEventosDicom`,
  atualização automática ao ativar `Régua`/`Mira`, limpeza de `HU` no `LeaveEvent` e margem de ~10% no 2D
- Study Browser com cabeçalho sem truncar data `DD/MM/AAAA`, agrupamento único e scrollbar escura
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, List, Optional
from unittest.mock import MagicMock

import numpy as np
import pytest
from PyQt6.QtCore import QEvent, QMessageLogContext, QObject, QPoint, QPointF, Qt, QtMsgType, qInstallMessageHandler
from PyQt6.QtWidgets import QApplication, QStatusBar
from vtkmodules.vtkRenderingCore import vtkRenderer

import ui.textos_e_estilos as textos_e_estilos
from core.navigation_bindings import load_navigation_config, preset_config
from core.volume_bridge import VolumeGeometry, numpy_to_vtk_image
from core.vtk_bootstrap import bootstrap_vtk_factories
from exibicao.formatador_hud import calcular_max_chars_hud
from exibicao.hardware_profile import (
    PENDING_RENDERER_LABEL,
    HardwareTier,
    analyze_hybrid_gpu_status,
    build_profile_for_tier,
    detect_hardware_profile,
    detect_system_gpus,
    is_profile_pending,
    set_active_hardware_profile,
)
from exibicao.layout_4_up import Layout4Up
from navegacao.coordenador import CoordenadorNavegacao
from navegacao.filtros_eventos import FiltroEventosDicom
from traducoes import _tradutor_global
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


def test_icones_svg_mouse_remocao_dicas_e_toolbar_responsiva_1100x720(qapp: QApplication) -> None:
    """
    Valida:
    - 3 SVGs reais de mouse (`mouse_left.svg`, `mouse_middle.svg`, `mouse_right.svg`) carregados nos botões
      sem prefixos `Esq:` / `Dir:` / `Meio:` (nem `L:` / `R:` / `M:`)
    - Remoção completa das "Dicas de Navegação" e da imagem `icones/tela_boas_vindas.png`
    - Visibilidade integral de `Anonimizar` e `⋮` com janela não maximizada em `1100x720` e `1024x700`
    """
    from interface import MainWindow

    raiz = Path(__file__).resolve().parent.parent
    # 1. Arquivos SVG de mouse presentes e tela_boas_vindas.png removida
    for nome_svg in ("mouse_left.svg", "mouse_middle.svg", "mouse_right.svg"):
        caminho_svg = raiz / "icones" / nome_svg
        assert caminho_svg.exists(), f"SVG ausente: {caminho_svg}"
        conteudo = caminho_svg.read_text(encoding="utf-8")
        assert "<svg" in conteudo
    assert not (raiz / "icones" / "tela_boas_vindas.png").exists()

    # 2. Ausência de strings/constantes de Dicas de Navegação
    assert not hasattr(textos_e_estilos, "HTML_DICAS_NAVEGACAO")
    assert "tab_dicas" not in _tradutor_global.dicionario
    assert "label_dicas_navegacao" not in _tradutor_global.dicionario
    assert "lbl_dicas_btn" not in _tradutor_global.dicionario

    win: Any = MainWindow()
    try:
        win.store.set_navigation_config(preset_config("ohif"), persist=False)
        assert not hasattr(win, "mostrar_dicas_navegacao")
        assert not hasattr(win, "btn_dicas")

        # 3. Botões de mouse com ícones SVG não-nulos e SEM prefixos Esq:/Dir:/Meio:
        mtg: MouseToolbarGroup = win.mouse_toolbar_group
        for btn in (mtg.btn_esq, mtg.btn_dir, mtg.btn_meio):
            assert not btn.icon().isNull()
            txt = btn.text()
            for pref in ("Esq:", "Dir:", "Meio:", "L:", "R:", "M:"):
                assert not txt.startswith(pref), f"Prefixo textual residual encontrado em '{txt}'"
        assert mtg.btn_esq.text() == "W/L ▾"
        assert mtg.btn_dir.text() == "Zoom ▾"
        assert mtg.btn_meio.text() == "Pan ▾"
        assert "Esquerdo" in mtg.btn_esq.toolTip() or "Left" in mtg.btn_esq.toolTip()
        assert "Direito" in mtg.btn_dir.toolTip() or "Right" in mtg.btn_dir.toolTip()
        assert "Meio" in mtg.btn_meio.toolTip() or "Middle" in mtg.btn_meio.toolTip()

        # 4. Responsividade em janela não maximizada `1100x720` e `1024x700`:
        # `Anonimizar` e `⋮` devem permanecer 100% visíveis e dentro dos limites da janela!
        win.resize(1100, 720)
        win.show()
        qapp.processEvents()

        assert win.btn_anonimizar.isVisible() is True
        assert win.btn_mais.isVisible() is True
        assert win.btn_anonimizar.toolButtonStyle() == Qt.ToolButtonStyle.ToolButtonIconOnly
        assert win.btn_sync_scroll.toolButtonStyle() == Qt.ToolButtonStyle.ToolButtonIconOnly

        pos_anon = win.btn_anonimizar.mapTo(win, QPoint(0, 0))
        pos_mais = win.btn_mais.mapTo(win, QPoint(0, 0))
        assert pos_anon.x() >= 0 and (pos_anon.x() + win.btn_anonimizar.width()) <= win.width()
        assert pos_mais.x() >= 0 and (pos_mais.x() + win.btn_mais.width()) <= win.width()
        assert win.btn_anonimizar.width() > 0 and win.btn_mais.width() >= 32

        # Em 1024x700 também permanecem visíveis dentro da janela
        win.resize(1024, 700)
        qapp.processEvents()
        assert win.btn_anonimizar.isVisible() is True
        assert win.btn_mais.isVisible() is True
        pos_mais_1024 = win.btn_mais.mapTo(win, QPoint(0, 0))
        assert (pos_mais_1024.x() + win.btn_mais.width()) <= win.width()

        # Em 1366x768 restaura modo normal (ícone + texto)
        win.resize(1366, 768)
        qapp.processEvents()
        assert win.btn_anonimizar.toolButtonStyle() == Qt.ToolButtonStyle.ToolButtonTextBesideIcon
        assert win.btn_sync_scroll.toolButtonStyle() == Qt.ToolButtonStyle.ToolButtonTextBesideIcon
    finally:
        for q in win.coordenador_exibicao.widget_layout_ativo.visoes.values():
            try:
                q.interactor.Finalize()
            except Exception:
                pass
        win.close()
        win.deleteLater()
        qapp.processEvents()


def test_hardware_profile_sondagem_opengl_real_e_gpu_hibrida_optimus(qapp: QApplication) -> None:
    """Valida sondagem real de OpenGL via Qt/VTK e detecção de cenário híbrido NVIDIA Optimus."""
    # 1. Reset para pendente e sonda ativamente via Qt offscreen context
    pendente = build_profile_for_tier(
        HardwareTier.INTEGRATED_GPU,
        gl_vendor=PENDING_RENDERER_LABEL,
        gl_renderer=PENDING_RENDERER_LABEL,
        gl_version="N/A",
    )
    set_active_hardware_profile(pendente)
    assert is_profile_pending(pendente) is True

    detectado = detect_hardware_profile(None, force_qt_probe=True)
    # Em ambiente com OpenGL (Windows/desktop), deve sair do estado pendente e retornar renderer real
    assert detectado.gl_renderer != PENDING_RENDERER_LABEL
    assert is_profile_pending(detectado) is False

    # Não deve sobrescrever um perfil real já detectado se receber uma RenderWindow vazia/mock
    rw_vazia = MagicMock()
    rw_vazia.IsDirect.return_value = 0
    rw_vazia.ReportCapabilities.return_value = ""
    preservado = detect_hardware_profile(rw_vazia)
    assert preservado == detectado

    # 2. Detecção de GPUs do sistema (sempre retorna lista segura de strings)
    sys_gpus = detect_system_gpus()
    assert isinstance(sys_gpus, list)

    # 3. Análise de gráficos híbridos (NVIDIA Optimus)
    prof_intel = build_profile_for_tier(
        HardwareTier.INTEGRATED_GPU,
        gl_vendor="Intel",
        gl_renderer="Intel(R) HD Graphics 530",
        gl_version="4.6.0",
    )
    status_optimus = analyze_hybrid_gpu_status(
        prof_intel,
        system_gpus=["Intel(R) HD Graphics 530", "NVIDIA GeForce GTX 960M"],
    )
    assert status_optimus.is_hybrid_suboptimal is True
    assert status_optimus.recommended_gpu == "NVIDIA GeForce GTX 960M"
    assert "NVIDIA GeForce GTX 960M" in status_optimus.dedicated_gpus

    prof_nvidia = build_profile_for_tier(
        HardwareTier.DEDICATED_GPU,
        gl_vendor="NVIDIA Corporation",
        gl_renderer="NVIDIA GeForce GTX 960M/PCIe/SSE2",
        gl_version="4.6.0",
    )
    status_dedicado = analyze_hybrid_gpu_status(
        prof_nvidia,
        system_gpus=["Intel(R) HD Graphics 530", "NVIDIA GeForce GTX 960M"],
    )
    assert status_dedicado.is_hybrid_suboptimal is False

    status_so_intel = analyze_hybrid_gpu_status(
        prof_intel,
        system_gpus=["Intel(R) UHD Graphics 620"],
    )
    assert status_so_intel.is_hybrid_suboptimal is False
    assert status_so_intel.recommended_gpu == ""


def test_toolbar_mouse_primeira_classe_sem_statusbar_e_ferramentas_esquerdo(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    """
    Valida:
    - Mudança direta de `Esq`/`Dir`/`Meio` pela toolbar atualizando `ViewerStore`, JSON e `FiltroEventosDicom`
    - Popover `[🖱️ ▾]` (perfis, roda, modificadores, sensibilidade, inversão, Restaurar Padrão)
    - Atualização automática do botão esquerdo ao ativar `Régua`/`Mira` e restauração no `Esc`
    - Ausência de barra de status inferior e de rodapé redundante no Study Browser
    - Rótulos limpos de `Sync`/`Mira` e menu `⋮` enxuto (4 itens)
    """
    from interface import MainWindow

    win: Any = MainWindow()
    cfg_json = tmp_path / "navigation_bindings.json"
    try:
        win.mouse_toolbar_group._config_path = str(cfg_json)
        win.mouse_toolbar_group.popover._config_path = str(cfg_json)
        win.store.set_navigation_config(preset_config("ohif"), persist=False)

        assert win.findChild(QStatusBar) is None
        assert not hasattr(win, "nav_status_widget")
        assert not hasattr(win, "btn_dicas")
        assert not hasattr(win, "btn_atalhos_rodape")

        assert win.btn_sync_scroll.text() == "Sync"
        assert "🔗" not in win.btn_sync_scroll.text()
        assert win.btn_crosshair.text() in ("Mira", "Crosshair")
        assert "⌖" not in win.btn_crosshair.text()
        assert win.btn_mais.objectName() == "btn_mais_overflow"

        acoes_menu = [a.text() for a in win.menu_mais.actions() if not a.isSeparator()]
        assert len(acoes_menu) == 4
        assert any("Ajuda" in t or "Help" in t for t in acoes_menu)
        assert any("Hardware" in t for t in acoes_menu)
        assert not any("Mouse" in t for t in acoes_menu)

        mtg: MouseToolbarGroup = win.mouse_toolbar_group
        assert mtg.btn_esq.text() == "W/L ▾"
        assert mtg.btn_dir.text() == "Zoom ▾"
        assert mtg.btn_meio.text() == "Pan ▾"

        # Atualização automática da pílula esquerda ao ativar Régua e Mira + restauração no Esc
        win.btn_regua.setChecked(True)
        assert win.store.active_tool == "Regua"
        assert mtg.btn_esq.text() in ("Régua ▾", "Ruler ▾")
        assert bool(mtg.btn_esq.property("toolActive")) is True

        win.btn_crosshair.setChecked(True)
        assert win.store.active_tool == "Crosshair"
        assert mtg.btn_esq.text() in ("Mira ▾", "Crosshair ▾")
        assert bool(mtg.btn_esq.property("toolActive")) is True

        win.gerenciador_ferramentas.cancelar_ferramenta_ativa()
        assert win.store.active_tool == "Normal"
        assert mtg.btn_esq.text() == "W/L ▾"
        assert bool(mtg.btn_esq.property("toolActive")) is False

        win.gerenciador_ferramentas.definir_modo_interacao_esquerdo("Z")
        assert mtg.btn_esq.text() == "Zoom ▾"
        win.gerenciador_ferramentas.definir_modo_interacao_esquerdo("W")
        assert mtg.btn_esq.text() == "W/L ▾"

        # Mudança direta de Esq / Dir / Meio pela toolbar -> ViewerStore + JSON + FiltroEventosDicom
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

        mtg.definir_acao_botao("left_drag", "pan")
        mtg.definir_acao_botao("right_drag", "window_level")
        mtg.definir_acao_botao("middle_drag", "stack_scroll")

        cfg_atual = win.store.get_navigation_config()
        assert cfg_atual.left_drag == "pan"
        assert cfg_atual.right_drag == "window_level"
        assert cfg_atual.middle_drag == "stack_scroll"
        assert mtg.btn_esq.text() == "Pan ▾"
        assert mtg.btn_dir.text() == "W/L ▾"
        assert mtg.btn_meio.text() in ("Fatias ▾", "Scroll ▾")
        assert load_navigation_config(str(cfg_json)) == cfg_atual

        # a) Botão Esquerdo -> Pan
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

        # b) Botão Direito -> W/L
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

        # c) Botão do Meio -> Stack Scroll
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

        # Popover `[🖱️ ▾]`
        pop = mtg.popover
        pop.aplicar_perfil("horos")
        assert win.store.get_navigation_config().profile == "horos"
        assert mtg.btn_dir.text() == "Pan ▾"

        pop.chk_invert_wheel.setChecked(True)
        pop.chk_invert_zoom.setChecked(True)
        pop.slider_wl.setValue(35)
        assert win.store.get_navigation_config().invert_wheel is True
        assert win.store.get_navigation_config().invert_zoom is True
        assert win.store.get_navigation_config().wl_sensitivity == pytest.approx(3.5)

        pop.restaurar_padrao()
        assert win.store.get_navigation_config() == preset_config("ohif")
        assert mtg.btn_esq.text() == "W/L ▾"
        assert mtg.btn_dir.text() == "Zoom ▾"
        assert mtg.btn_meio.text() == "Pan ▾"

        for nome_ic in (
            "open",
            "layout",
            "sync",
            "mouse",
            "mouse_left",
            "mouse_middle",
            "mouse_right",
            "reset",
            "presets",
            "mip",
            "crosshair",
            "reslice",
            "ruler",
            "vascular",
            "anonymize",
        ):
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

        for ator in (tl, tr_act, bl, br, *coord.navegador_2d.bussola_actors[plano].values()):
            tp = ator.GetTextProperty()
            assert tp.GetShadow() == 1
            assert tuple(tp.GetBackgroundColor()) == (0.0, 0.0, 0.0)
            assert tp.GetBackgroundOpacity() == pytest.approx(0.45)

        assert bl.GetVisibility() == 1
        assert br.GetVisibility() == 1
        assert "Im " in (bl.GetInput() or "")
        assert "W:" in (bl.GetInput() or "")
        assert "Zoom:" in (br.GetInput() or "")
        assert tuple(bl.GetPositionCoordinate().GetValue()[:2]) == (12.0, 10.0)
        assert tuple(br.GetPositionCoordinate().GetValue()[:2]) == (-12.0, 10.0)

        max_c = calcular_max_chars_hud(480)
        for linha in (tl.GetInput() or "").splitlines():
            assert len(linha) <= max_c

        cam = coord.navegador_2d.renderers_2d[plano].GetActiveCamera()
        half_ref = half_y if plano == "Axial" else half_z
        assert float(cam.GetParallelScale()) >= half_ref * 1.10 - 1e-4

        cam.SetParallelScale(half_ref * 0.4)
        coord.navegador_2d.resetar_camera_visao(plano)
        assert float(cam.GetParallelScale()) >= half_ref * 1.10 - 1e-4

        assert hasattr(q, "btn_hover_reset")
        assert hasattr(q, "btn_hover_max")
        assert q._hover_controls.isHidden() is True

    assert coord.navegador_2d.top_right_actors["Axial"].GetVisibility() == 1
    assert "CT ·" in (coord.navegador_2d.top_right_actors["Axial"].GetInput() or "")
    for plano_sec in ("Coronal", "Sagital"):
        assert coord.navegador_2d.top_right_actors[plano_sec].GetVisibility() == 0
        assert (coord.navegador_2d.top_right_actors[plano_sec].GetInput() or "") == ""
        assert "Paciente:" not in (coord.navegador_2d.meta_actors[plano_sec].GetInput() or "")
        assert plano_sec.upper() in (coord.navegador_2d.meta_actors[plano_sec].GetInput() or "")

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

    assert browser.topLevelItemCount() == 1
    no_estudo = browser.topLevelItem(0)
    assert no_estudo is not None
    assert no_estudo.childCount() == 3

    header = browser.itemWidget(no_estudo, 0)
    assert isinstance(header, StudyHeaderWidget)
    assert "20/03/2026" in header.lbl_data.text()
    assert "3 séries" in header.lbl_data.text()
    assert "TOMOGRAFIA COMPUTADORIZADA" in header.lbl_titulo.full_text()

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
