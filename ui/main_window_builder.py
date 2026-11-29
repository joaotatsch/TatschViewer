# -*- coding: utf-8 -*-
"""
Facade construtora da interface principal (`UIBuilder`):
coordena tema clínico, área central, toolbar (`ui.toolbar_builder`),
Study Browser lateral e conexões da `BarraContextualFlutuante`.
"""
from __future__ import annotations

from typing import Any

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtWidgets import (
    QDockWidget,
    QHBoxLayout,
    QLabel,
    QToolButton,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from core.protocols import ViewerShellProtocol
from core.utils_profiling import profiler_time
from traducoes import tr
from ui.atlas_sidebar import AtlasEducationalSidebar
from ui.responsive_top_bar import (
    ResponsiveTopBar,  # noqa: F401 (re-export)
    construir_tela_boas_vindas,
    criar_icone_cd,
    novo_botao_acao,
    novo_botao_menu,
    resolver_recurso_icone,
)
from ui.study_browser import StudyBrowserWidget
from ui.textos_e_estilos import QSS_TEMA_CLINICO
from ui.toolbar_builder import construir_toolbar, popular_menu_sobre, retraduzir_toolbar

_resolver_recurso_icone = resolver_recurso_icone


class UIBuilder:
    @staticmethod
    @profiler_time
    def setup_ui(main_window: ViewerShellProtocol) -> None:
        mw: Any = main_window
        mw.setStyleSheet(QSS_TEMA_CLINICO)
        UIBuilder._construir_area_central(mw)
        UIBuilder._construir_toolbar(mw)
        UIBuilder._construir_painel_lateral(mw)
        UIBuilder._construir_painel_atlas(mw)
        UIBuilder._conectar_barra_contextual(mw)

    _criar_icone_cd = staticmethod(criar_icone_cd)
    _novo_botao_menu = staticmethod(novo_botao_menu)
    _novo_botao_acao = staticmethod(novo_botao_acao)
    _construir_toolbar = staticmethod(construir_toolbar)
    _popular_menu_sobre = staticmethod(popular_menu_sobre)

    @staticmethod
    def _construir_area_central(main_window: Any) -> None:
        from exibicao import CoordenadorExibicao

        main_window.coordenador_exibicao = CoordenadorExibicao(main_window)
        main_window.coordenador_exibicao.hide()

        main_window.label_boas_vindas = construir_tela_boas_vindas(main_window)
        main_window.setCentralWidget(main_window.label_boas_vindas)

    @staticmethod
    def _construir_painel_lateral(main_window: Any) -> None:
        main_window.dock_series = QDockWidget(tr("lbl_series_dock"), main_window)
        main_window.dock_series.setFeatures(
            QDockWidget.DockWidgetFeature.DockWidgetMovable | QDockWidget.DockWidgetFeature.DockWidgetClosable
        )
        main_window.dock_series.setAllowedAreas(
            Qt.DockWidgetArea.LeftDockWidgetArea | Qt.DockWidgetArea.RightDockWidgetArea
        )
        main_window.dock_series.setMinimumWidth(235)

        dock_title = QWidget(main_window.dock_series)
        dock_title.setStyleSheet("background-color: #14181f; border-bottom: 1px solid #252c38;")
        lay_title = QHBoxLayout(dock_title)
        lay_title.setContentsMargins(10, 5, 6, 5)
        lay_title.setSpacing(6)

        main_window.lbl_dock_titulo = QLabel(tr("lbl_series_dock"), dock_title)
        main_window.lbl_dock_titulo.setStyleSheet("color: #d8dee9; font-weight: 700; font-size: 12px; border: none;")
        lay_title.addWidget(main_window.lbl_dock_titulo, 1)

        main_window.btn_recolher_dock = QToolButton(dock_title)
        main_window.btn_recolher_dock.setText("«")
        main_window.btn_recolher_dock.setToolTip(tr("tip_recolher_painel"))
        main_window.btn_recolher_dock.setFixedSize(22, 22)
        main_window.btn_recolher_dock.setCursor(Qt.CursorShape.PointingHandCursor)
        main_window.btn_recolher_dock.setStyleSheet(
            "QToolButton { background: transparent; color: #9aa6b8; border: 1px solid transparent; "
            "border-radius: 4px; font-weight: 700; font-size: 13px; }"
            "QToolButton:hover { background: #222936; color: #ffffff; border-color: #3c4b64; }"
        )
        main_window.btn_recolher_dock.clicked.connect(main_window.dock_series.hide)
        lay_title.addWidget(main_window.btn_recolher_dock)
        main_window.dock_series.setTitleBarWidget(dock_title)

        runner = getattr(main_window, "task_runner", None)
        main_window.list_series = StudyBrowserWidget(main_window, task_runner=runner)
        main_window.list_series.itemClicked.connect(main_window.gerenciador_arquivos.carregar_serie_selecionada)
        main_window.list_series.itemDoubleClicked.connect(main_window.gerenciador_arquivos.carregar_serie_selecionada)

        container_lateral = QWidget(main_window)
        layout_lateral = QVBoxLayout(container_lateral)
        layout_lateral.setContentsMargins(4, 4, 4, 4)
        layout_lateral.setSpacing(0)
        layout_lateral.addWidget(main_window.list_series, stretch=1)

        main_window.dock_series.setWidget(container_lateral)
        main_window.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, main_window.dock_series)
        main_window.dock_series.visibilityChanged.connect(
            lambda vis: UIBuilder._on_painel_lateral_alterado(main_window, vis, atualizar_expandir=True)
        )

    @staticmethod
    def _on_painel_lateral_alterado(
        main_window: Any, visivel: bool, *, atualizar_expandir: bool = False
    ) -> None:
        if atualizar_expandir and hasattr(main_window, "btn_expandir_dock"):
            main_window.btn_expandir_dock.setVisible(not visivel)
        QTimer.singleShot(
            0,
            lambda: (
                main_window.gerenciador_layouts.validar_cameras_visiveis(contexto="painel_lateral", render=True)
                if (not getattr(main_window, "_fechando", False) and hasattr(main_window, "gerenciador_layouts"))
                else None
            ),
        )

    @staticmethod
    def _construir_painel_atlas(main_window: Any) -> None:
        """Barra lateral direita recolhível do Atlas Educativo (oculta até ativação sob demanda)."""
        dock = QDockWidget(tr("lbl_atlas_dock"), main_window)
        dock.setFeatures(
            QDockWidget.DockWidgetFeature.DockWidgetMovable | QDockWidget.DockWidgetFeature.DockWidgetClosable
        )
        dock.setAllowedAreas(Qt.DockWidgetArea.RightDockWidgetArea | Qt.DockWidgetArea.LeftDockWidgetArea)
        dock.setMinimumWidth(272)

        title_w = QWidget(dock)
        title_w.setStyleSheet("background-color: #14181f; border-bottom: 1px solid #252c38;")
        lay_t = QHBoxLayout(title_w)
        lay_t.setContentsMargins(10, 5, 6, 5)
        lay_t.setSpacing(6)

        main_window.lbl_dock_atlas_titulo = QLabel(tr("lbl_atlas_dock"), title_w)
        main_window.lbl_dock_atlas_titulo.setStyleSheet(
            "color: #d8dee9; font-weight: 700; font-size: 12px; border: none;"
        )
        lay_t.addWidget(main_window.lbl_dock_atlas_titulo, 1)

        creditos_atlas = (
            "Atlas MNI152 2 mm (uso exclusivamente educacional):\n"
            "• Harvard-Oxford Cortical & Subcortical Atlases (FSL / CMA)\n"
            "• JHU-ICBM-DTI-81 White-Matter Labels (Mori et al.)\n"
            "• Probabilistic Cerebellar Atlas (Diedrichsen et al.)\n"
            "• Clinical Toolbox MNI152 CT (Chris Rorden — BSD-2-Clause)\n"
            "• Digital Brain Arterial Territories (Liu et al. — CC BY-SA 4.0)"
        )
        main_window.btn_info_atlas = QToolButton(title_w)
        main_window.btn_info_atlas.setObjectName("btn_info_atlas")
        main_window.btn_info_atlas.setText("ⓘ")
        main_window.btn_info_atlas.setToolTip(creditos_atlas)
        main_window.btn_info_atlas.setFixedSize(22, 22)
        main_window.btn_info_atlas.setCursor(Qt.CursorShape.PointingHandCursor)
        main_window.btn_info_atlas.setStyleSheet(
            "QToolButton { background: transparent; color: #8fa6c6; border: 1px solid transparent; "
            "border-radius: 4px; font-weight: 700; font-size: 12px; }"
            "QToolButton:hover { background: #222936; color: #7dd3fc; border-color: #3c4b64; }"
        )
        main_window.btn_info_atlas.clicked.connect(
            lambda: QToolTip.showText(
                main_window.btn_info_atlas.mapToGlobal(main_window.btn_info_atlas.rect().bottomLeft()),
                creditos_atlas,
                main_window.btn_info_atlas,
            )
        )
        lay_t.addWidget(main_window.btn_info_atlas)

        main_window.btn_recolher_atlas = QToolButton(title_w)
        main_window.btn_recolher_atlas.setText("»")
        main_window.btn_recolher_atlas.setToolTip(tr("tip_recolher_atlas"))
        main_window.btn_recolher_atlas.setFixedSize(22, 22)
        main_window.btn_recolher_atlas.setCursor(Qt.CursorShape.PointingHandCursor)
        main_window.btn_recolher_atlas.setStyleSheet(
            "QToolButton { background: transparent; color: #9aa6b8; border: 1px solid transparent; "
            "border-radius: 4px; font-weight: 700; font-size: 13px; }"
            "QToolButton:hover { background: #222936; color: #ffffff; border-color: #3c4b64; }"
        )
        main_window.btn_recolher_atlas.clicked.connect(dock.hide)
        lay_t.addWidget(main_window.btn_recolher_atlas)
        dock.setTitleBarWidget(title_w)

        sidebar = AtlasEducationalSidebar(dock)
        ga = getattr(main_window, "gerenciador_atlas", None)
        if ga is not None:
            sidebar.layer_changed.connect(ga.definir_camada)
            sidebar.opacity_changed.connect(ga.definir_opacidade)
            sidebar.offsets_changed.connect(ga.ajustar_offsets)
            sidebar.realign_requested.connect(ga.realinhar_automaticamente)
            sidebar.structure_clicked.connect(ga.on_estrutura_selecionada_painel)
            sidebar.alignment_mode_changed.connect(ga.definir_modo_alinhamento)
            sidebar.cancel_registration_requested.connect(ga.cancelar_registro)
            sidebar.display_mode_changed.connect(ga.definir_modo_exibicao)
            sidebar.isolate_toggled.connect(ga.definir_isolar_selecionada)
            sidebar.overlay_visibility_toggled.connect(ga.definir_visibilidade_overlay)
            sidebar.aspects_hemisphere_changed.connect(ga.aspects.definir_hemisferio)
            sidebar.aspects_region_toggled.connect(ga.aspects.definir_regiao)
            sidebar.aspects_clear_requested.connect(ga.aspects.limpar)

        dock.setWidget(sidebar)
        main_window.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, dock)
        dock.hide()
        dock.visibilityChanged.connect(
            lambda vis: UIBuilder._on_painel_lateral_alterado(main_window, vis, atualizar_expandir=False)
        )
        main_window.dock_atlas = dock
        main_window.atlas_sidebar = sidebar
        main_window.btn_olho_atlas = sidebar.btn_olho_overlay

    @staticmethod
    def _conectar_barra_contextual(main_window: Any) -> None:
        barra = main_window.coordenador_exibicao.barra_contextual
        gf = main_window.gerenciador_ferramentas

        barra.sinal_projecao_alterada.connect(gf.on_projecao_changed)
        barra.sinal_espessura_alterada.connect(lambda _v: gf.on_projecao_changed())
        barra.sinal_cubo_toggled.connect(gf.disseccao.on_box_adjust_toggled)
        barra.sinal_cubo_aplicar.connect(gf.disseccao.on_box_apply_clicked)
        barra.sinal_cubo_reset.connect(gf.disseccao.on_box_reset_clicked)
        barra.sinal_bisturi_toggled.connect(gf.disseccao.on_bisturi_toggled)
        barra.sinal_bisturi_cortar.connect(gf.disseccao.on_bisturi_aplicar_clicked)
        barra.sinal_bisturi_reset.connect(gf.disseccao.on_bisturi_reset_clicked)
        barra.sinal_cancelar_modo.connect(gf.cancelar_ferramenta_ativa)

    @staticmethod
    def retraduzir_ui(main_window: Any) -> None:
        """Atualiza todos os rótulos, menus e tooltips em tempo real."""
        main_window.setWindowTitle(tr("app_title"))

        if hasattr(main_window, "dock_series"):
            main_window.dock_series.setWindowTitle(tr("lbl_series_dock"))
        if hasattr(main_window, "lbl_dock_titulo"):
            main_window.lbl_dock_titulo.setText(tr("lbl_series_dock"))
        if hasattr(main_window, "btn_recolher_dock"):
            main_window.btn_recolher_dock.setToolTip(tr("tip_recolher_painel"))
        if getattr(main_window, "dock_atlas", None) is not None:
            main_window.dock_atlas.setWindowTitle(tr("lbl_atlas_dock"))
        if getattr(main_window, "lbl_dock_atlas_titulo", None) is not None:
            main_window.lbl_dock_atlas_titulo.setText(tr("lbl_atlas_dock"))
        if getattr(main_window, "btn_recolher_atlas", None) is not None:
            main_window.btn_recolher_atlas.setToolTip(tr("tip_recolher_atlas"))

        for attr, chave in (
            ("lbl_boas_vindas_sub", "boas_vindas_subtitulo"),
            ("btn_boas_vindas_abrir", "btn_abrir"),
            ("lbl_boas_vindas_hint", "boas_vindas_atalho_hint"),
        ):
            widget = getattr(main_window, attr, None)
            if widget is not None:
                try:
                    widget.setText(tr(chave))
                except RuntimeError:
                    pass

        retraduzir_toolbar(main_window)

        if hasattr(main_window, "coordenador_exibicao") and hasattr(
            main_window.coordenador_exibicao, "barra_contextual"
        ):
            main_window.coordenador_exibicao.barra_contextual.retraduzir()
