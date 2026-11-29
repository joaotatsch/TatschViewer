# -*- coding: utf-8 -*-
"""
Testes automatizados do polimento da toolbar e evolução didática do Atlas Educativo:
1. Toolbar: ícones +20% (`22×22`), altura `44–48 px`, SVG cérebro colorido, `Atlas` +50% (`32×32`)
   em negrito com rótulo fixo mesmo em `1100×720` e `1024×700`, `Anonimizar` e `⋮` visíveis.
2. Atlas: modo `Preenchido` vs `Contorno`, toggle `Isolar selecionada` e piscar rápido (`Olho`,
   tecla `A`, segurar/soltar `Espaço`) preservando registro, offsets e seleção.
3. Prática interativa do ASPECTS (`10/10` -> `8/10`, hemisfério D/E, clique viewport/painel, `Limpar`).
4. Suavização visual 2D (`< 2 ms`/fatia em MNI) preservando máscara `uint8` de picking intacta,
   e campo `Déficit / Síndrome Típica` em 100% do catálogo.
5. Expansor `Ajuste fino manual ▾` recolhido por padrão com indicador discreto de offset ativo.
"""
from __future__ import annotations

import time
from pathlib import Path
from typing import Any, List, Optional

import numpy as np
import pytest
from PyQt6.QtCore import QEvent, QMessageLogContext, QPoint, QSize, Qt, QtMsgType, qInstallMessageHandler
from PyQt6.QtGui import QImage, QKeyEvent
from PyQt6.QtWidgets import QApplication

from core.aspects_score import ASPECTS_REGIONS, HEMISPHERE_LEFT, HEMISPHERE_RIGHT, AspectsScoreState
from core.atlas_catalog import (
    DISPLAY_MODE_CONTOUR,
    DISPLAY_MODE_FILLED,
    LAYER_ARTERIAL,
    LAYER_ASPECTS,
    LAYER_NEURO_PENFIELD,
    list_layer_structures,
)
from core.atlas_engine import AtlasEngine
from core.atlas_mni_builder import MNI_BRAIN_BOUNDS_RAS, carregar_mascaras_mni152
from core.atlas_visual import (
    construir_tabela_rgba,
    filtrar_hemisferio_mni,
    renderizar_fatia_overlay_rgba,
)
from core.vtk_bootstrap import bootstrap_vtk_factories
from navegacao.atlas_overlay import AtlasOverlayRenderer
from ui.responsive_top_bar import ATLAS_ICON_SIZE, ICON_SIZE
from ui.toolbar_icons import obter_icone_toolbar


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    bootstrap_vtk_factories()
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    assert isinstance(app, QApplication)
    return app


def test_toolbar_icones_20pct_atlas_cerebro_colorido_e_rotulo_fixo(qapp: QApplication) -> None:
    """Valida ícones +20%, altura 44–48 px, cérebro SVG colorido, Atlas +50% e proteção em 1100×720."""
    from interface import MainWindow

    assert ICON_SIZE == QSize(22, 22)
    assert ATLAS_ICON_SIZE == QSize(32, 32)

    svg_path = Path(__file__).resolve().parent.parent / "icones" / "atlas_brain.svg"
    assert svg_path.exists()
    svg_txt = svg_path.read_text(encoding="utf-8")
    for cor_hex in ("#38bdf8", "#a855f7", "#f59e0b", "#10b981", "#f43f5e"):
        assert cor_hex in svg_txt

    ic_atlas = obter_icone_toolbar("atlas")
    assert not ic_atlas.isNull()
    img = ic_atlas.pixmap(32, 32).toImage().convertToFormat(QImage.Format.Format_RGBA8888)
    ptr = img.constBits()
    assert ptr is not None
    arr = np.asarray(ptr.asarray(img.sizeInBytes()), dtype=np.uint8).reshape(img.height(), img.width(), 4)
    # Verifica que há múltiplas cores distintas (não monocromático)
    non_bg = arr[arr[:, :, 3] > 128][:, :3]
    unique_colors = np.unique(non_bg // 32, axis=0)
    assert len(unique_colors) >= 5

    mensagens: List[str] = []

    def _handler(_mt: QtMsgType, _ctx: QMessageLogContext, msg: Optional[str]) -> None:
        mensagens.append(str(msg or ""))

    anterior = qInstallMessageHandler(_handler)
    win: Any = MainWindow()
    try:
        assert 44 <= win.top_bar_container.height() <= 48
        assert win.btn_sync_scroll.iconSize() == QSize(22, 22)
        assert win.btn_zoom.iconSize() == QSize(22, 22)
        assert win.btn_atlas.iconSize() == QSize(32, 32)
        assert win.btn_atlas.text() == "Atlas"
        assert "font-weight: 700" in win.btn_atlas.styleSheet()

        for w, h in ((1366, 768), (1100, 720), (1024, 700)):
            win.resize(w, h)
            win.show()
            qapp.processEvents()
            assert win.btn_atlas.toolButtonStyle() == Qt.ToolButtonStyle.ToolButtonTextBesideIcon
            assert win.btn_atlas.text() == "Atlas"
            assert win.btn_atlas.isVisible() is True
            assert win.btn_anonimizar.isVisible() is True
            assert win.btn_mais.isVisible() is True
            p_anon = win.btn_anonimizar.mapTo(win, QPoint(0, 0))
            p_mais = win.btn_mais.mapTo(win, QPoint(0, 0))
            assert p_anon.x() >= 0 and (p_anon.x() + win.btn_anonimizar.width()) <= win.width()
            assert p_mais.x() >= 0 and (p_mais.x() + win.btn_mais.width()) <= win.width()
    finally:
        for q in win.coordenador_exibicao.widget_layout_ativo.visoes.values():
            try:
                q.interactor.Finalize()
            except Exception:
                pass
        win.close()
        win.deleteLater()
        qapp.processEvents()
        qInstallMessageHandler(anterior)

    erros_qss = [m for m in mensagens if "Could not parse stylesheet" in m or "Unknown property" in m]
    assert erros_qss == []


def test_atlas_contorno_isolar_suavizacao_e_picking_exato() -> None:
    """Valida modo Contorno, Isolar selecionada, suavização 2D < 2 ms e picking byte-a-byte intacto."""
    masks = carregar_mascaras_mni152()
    mask_aspects = masks[LAYER_ASPECTS]
    mask_snapshot = mask_aspects.copy()

    # Escolhe fatia axial ganglionar com múltiplas regiões
    iz = 39
    sl_2d = mask_aspects[iz]
    assert np.any(sl_2d == 6) and np.any(sl_2d == 4)

    # 1. Modo Preenchido vs Contorno
    lut_fill = construir_tabela_rgba(LAYER_ASPECTS, 0.45, display_mode=DISPLAY_MODE_FILLED)
    lut_cont = construir_tabela_rgba(LAYER_ASPECTS, 0.45, display_mode=DISPLAY_MODE_CONTOUR)

    rgba_fill = renderizar_fatia_overlay_rgba(sl_2d, lut_fill, display_mode=DISPLAY_MODE_FILLED, smooth=True)
    rgba_cont = renderizar_fatia_overlay_rgba(sl_2d, lut_cont, display_mode=DISPLAY_MODE_CONTOUR, smooth=True)

    # No contorno, pontos profundos do interior (>= 2 px 8-conectados da borda) ficam ocos (alpha == 0)
    def _erodir_8(m: np.ndarray) -> np.ndarray:
        res = np.zeros_like(m, dtype=bool)
        res[1:-1, 1:-1] = (
            m[:-2, :-2] & m[:-2, 1:-1] & m[:-2, 2:]
            & m[1:-1, :-2] & m[1:-1, 1:-1] & m[1:-1, 2:]
            & m[2:, :-2] & m[2:, 1:-1] & m[2:, 2:]
        )
        return res

    interior = _erodir_8(_erodir_8(sl_2d == 6))
    if np.any(interior):
        assert int(np.max(rgba_cont[:, :, 3][interior])) == 0
        assert int(np.min(rgba_fill[:, :, 3][interior])) > 0
    assert int(np.count_nonzero(rgba_cont[:, :, 3] > 150)) > 10

    # 2. Suavização gera valores alfa intermediários e roda em < 2 ms/fatia em MNI
    alphas_unicos = set(np.unique(rgba_fill[:, :, 3]).tolist())
    assert len(alphas_unicos) > 3  # 0, interior e franja anti-aliased

    t0 = time.perf_counter()
    for _ in range(20):
        renderizar_fatia_overlay_rgba(sl_2d, lut_fill, display_mode=DISPLAY_MODE_FILLED, smooth=True)
    ms_per_slice = (time.perf_counter() - t0) * 50.0
    assert ms_per_slice < 2.0, f"Suavização acima de 2 ms/fatia: {ms_per_slice:.2f} ms"

    # 3. Isolar selecionada zera demais rótulos na LUT e no overlay RGBA
    lut_iso = construir_tabela_rgba(
        LAYER_ASPECTS, 0.50, selected_label=6, isolate_selected=True, display_mode=DISPLAY_MODE_FILLED,
    )
    assert int(lut_iso[6, 3]) > 100
    assert int(lut_iso[4, 3]) == 0
    rgba_iso = renderizar_fatia_overlay_rgba(sl_2d, lut_iso, display_mode=DISPLAY_MODE_FILLED, smooth=False)
    assert int(np.max(rgba_iso[:, :, 3][sl_2d == 4])) == 0
    assert int(np.min(rgba_iso[:, :, 3][sl_2d == 6])) > 100

    # 4. Filtro de hemisfério e renderizador preservam a máscara uint8 original intacta para picking
    _ = filtrar_hemisferio_mni(mask_aspects, HEMISPHERE_RIGHT)
    eng = AtlasEngine()
    overlay = AtlasOverlayRenderer()
    overlay.atualizar_dados(
        mask_aspects, eng.registration, LAYER_ASPECTS,
        opacity=0.45, selected_label=6, display_mode=DISPLAY_MODE_CONTOUR, isolate_selected=True,
    )
    np.testing.assert_array_equal(mask_aspects, mask_snapshot)


def test_catalogo_100pct_deficit_tipico_e_painel_clinico(qapp: QApplication) -> None:
    """100% das 38 estruturas têm `typical_deficit` não vazio e exibido no card clínico."""
    total = 0
    for layer_id in (LAYER_NEURO_PENFIELD, LAYER_ASPECTS, LAYER_ARTERIAL):
        for st in list_layer_structures(layer_id):
            total += 1
            assert st.typical_deficit.strip(), f"Sem typical_deficit: {layer_id}/{st.code}"
    assert total == 38

    from ui.atlas_sidebar import AtlasEducationalSidebar

    sidebar = AtlasEducationalSidebar()
    try:
        # Expansor de ajuste fino inicia recolhido e mostra indicador se offset != 0
        assert sidebar.btn_ajuste_fino.isChecked() is False
        assert sidebar.box_ajuste_fino.isHidden() is True
        assert sidebar.lbl_offset_indicador.isHidden() is True

        sidebar.spin_ap.setValue(4.0)
        assert sidebar.lbl_offset_indicador.isHidden() is False
        sidebar.btn_ajuste_fino.setChecked(True)
        assert sidebar.box_ajuste_fino.isHidden() is False
        sidebar.btn_realinhar.click()
        assert sidebar.lbl_offset_indicador.isHidden() is True

        # Exibe Wallenberg em Bulbo e verifica seção Déficit / Síndrome Típica
        bulbo = [s for s in list_layer_structures(LAYER_NEURO_PENFIELD) if s.code == "BULBO"][0]
        sidebar.exibir_estrutura(bulbo, hemisphere="Linha Média")
        assert "Wallenberg" in sidebar.lbl_deficit.text()
    finally:
        sidebar.close()


def test_aspects_escore_dinamico_olho_e_atalhos_a_espaco(qapp: QApplication) -> None:
    """Valida escore ASPECTS 10/10 -> 8/10, troca de hemisfério, Limpar, Olho e atalhos A / Espaço."""
    state = AspectsScoreState()
    assert state.score == 10 and state.score_text == "ASPECTS: 10/10"
    state.toggle_region("I")
    state.toggle_region("M2")
    assert state.score == 8 and state.score_text == "ASPECTS: 8/10"
    state.set_hemisphere(HEMISPHERE_RIGHT)
    assert state.score == 10
    state.set_hemisphere(HEMISPHERE_LEFT)
    assert state.score == 8
    state.clear()
    assert state.score == 10

    from interface import MainWindow

    win: Any = MainWindow()
    try:
        win.resize(1366, 768)
        win.btn_atlas.setChecked(True)
        qapp.processEvents()

        ga = win.gerenciador_atlas
        sidebar = win.atlas_sidebar
        ga._engine.registrar_volume(None, MNI_BRAIN_BOUNDS_RAS, modality="CT")

        # 1. Painel ASPECTS aparece apenas quando camada ASPECTS está ativa
        assert sidebar.aspects_panel.isHidden() is True
        sidebar.definir_camada_ativa(LAYER_ASPECTS, emitir=True)
        assert sidebar.aspects_panel.isHidden() is False
        assert sidebar.aspects_panel.lbl_aspects_score.text() == "ASPECTS: 10/10"

        # 2. Marcar 2 regiões no painel -> 8/10 e destaque na LUT do overlay
        sidebar.aspects_panel.region_buttons["I"].setChecked(True)
        sidebar.aspects_panel.region_buttons["M2"].setChecked(True)
        assert sidebar.aspects_panel.lbl_aspects_score.text() == "ASPECTS: 8/10"
        assert ga.aspects.state.score == 8
        assert set(ga.aspects.state.affected_regions) == {"I", "M2"}
        assert ga._overlay._lut_rgba_np[4][0] == 239  # destaque vermelho
        assert ga._overlay._lut_rgba_np[6][0] == 239

        # Clique no viewport sobre M1 (-40, 40, 0) no hemisfério esquerdo -> marca M1 -> 7/10
        assert ga.on_clique_mundo(-40.0, 40.0, 0.0, visao="Axial") is True
        assert sidebar.aspects_panel.lbl_aspects_score.text() == "ASPECTS: 7/10"

        # Troca de hemisfério para Direito -> 10/10 independente; botão Limpar zera
        sidebar.aspects_panel.btn_hemi_direito.click()
        assert sidebar.aspects_panel.lbl_aspects_score.text() == "ASPECTS: 10/10"
        sidebar.aspects_panel.region_buttons["C"].setChecked(True)
        assert sidebar.aspects_panel.lbl_aspects_score.text() == "ASPECTS: 9/10"
        sidebar.aspects_panel.btn_limpar_aspects.click()
        assert sidebar.aspects_panel.lbl_aspects_score.text() == "ASPECTS: 10/10"

        # 3. Alternar Contorno + Isolar selecionada
        sidebar.btn_modo_contorno.click()
        assert ga.display_mode == DISPLAY_MODE_CONTOUR
        sidebar.btn_isolar_selecionada.setChecked(True)
        assert ga.isolate_selected is True

        # 4. Piscar rápido via botão Olho, tecla A e segurar/soltar Espaço sem perder seleção/camada
        sel_antes = ga._selected_label
        win.btn_olho_atlas.click()
        assert ga.overlay_visivel is False
        assert ga._overlay._overlay_visible is False
        win.btn_olho_atlas.click()
        assert ga.overlay_visivel is True
        assert ga._overlay._overlay_visible is True

        # Tecla A alterna visibilidade do overlay
        assert win.filtro_teclado.eventFilter(
            win, QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_A, Qt.KeyboardModifier.NoModifier, "a"),
        ) is True
        assert ga.overlay_visivel is False
        assert win.btn_olho_atlas.isChecked() is False
        assert win.filtro_teclado.eventFilter(
            win, QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_A, Qt.KeyboardModifier.NoModifier, "a"),
        ) is True
        assert ga.overlay_visivel is True
        assert win.btn_olho_atlas.isChecked() is True

        # Segurar Espaço oculta temporariamente; soltar Espaço restaura mantendo tudo intacto
        assert win.filtro_teclado.eventFilter(
            win, QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Space, Qt.KeyboardModifier.NoModifier, " "),
        ) is True
        assert ga._overlay._overlay_visible is False
        assert ga.overlay_visivel is True
        assert win.filtro_teclado.eventFilter(
            win, QKeyEvent(QEvent.Type.KeyRelease, Qt.Key.Key_Space, Qt.KeyboardModifier.NoModifier, " "),
        ) is True
        assert ga._overlay._overlay_visible is True
        assert ga._selected_label == sel_antes
        assert ga.layer_id == LAYER_ASPECTS
        assert len(ASPECTS_REGIONS) == 10
    finally:
        for q in win.coordenador_exibicao.widget_layout_ativo.visoes.values():
            try:
                q.interactor.Finalize()
            except Exception:
                pass
        win.close()
        win.deleteLater()
        qapp.processEvents()
