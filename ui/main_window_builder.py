# -*- coding: utf-8 -*-
"""
Construtor da interface principal do TatschViewer 2.0 (ergonomia clínica estilo OHIF):
- Toolbar com ícones vetoriais uniformes de alto contraste, controles diretos de modo
  ativo (`W/L`, `Zoom`, `Pan`) e botão rápido de `Resetar Vista (↺)`.
- Seletor unificado de Layout (`1-up`, `3-up 1+2`, `4-up`, `3D`, `1x2`, `1x3`, `2x2`, `2x3`).
- Menu overflow `⋮` enxuto com entrada unificada `Ajuda e Atalhos (?)`, `Configurar Mouse`,
  `Diagnóstico de Hardware`, `PT / EN` e `Sobre`.
- Barra de status clínica (~26 px) exibindo perfil e comandos de mouse ativos ao vivo.
- Study Browser com botão discreto `«` / `»` para recolher/expandir pelo mouse.
"""
from __future__ import annotations

import os
from typing import Any

from PyQt6.QtCore import QRectF, QSize, Qt
from PyQt6.QtGui import QAction, QBrush, QColor, QIcon, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap
from PyQt6.QtWidgets import (
    QDockWidget,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QSizePolicy,
    QToolBar,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ajuda import GerenciadorAjuda
from core.protocols import ViewerShellProtocol
from core.utils_profiling import profiler_time
from traducoes import tr
from ui.config_presets import PRESETS_CLINICOS
from ui.custom_widgets import LabelImagemResponsiva
from ui.navigation_status_bar import NavigationStatusWidget
from ui.study_browser import StudyBrowserWidget
from ui.textos_e_estilos import QSS_TEMA_CLINICO
from ui.toolbar_icons import obter_icone_toolbar

_ICON_SIZE = QSize(20, 20)


class UIBuilder:
    @staticmethod
    @profiler_time
    def setup_ui(main_window: ViewerShellProtocol) -> None:
        main_window.setStyleSheet(QSS_TEMA_CLINICO)
        UIBuilder._construir_area_central(main_window)
        UIBuilder._construir_toolbar(main_window)
        UIBuilder._construir_painel_lateral(main_window)
        UIBuilder._construir_barra_status_clinica(main_window)
        UIBuilder._conectar_barra_contextual(main_window)

    @staticmethod
    def _criar_icone_cd() -> QIcon:
        caminho_icone = os.path.join("icones", "cd_dvd.png")
        if os.path.exists(caminho_icone):
            return QIcon(caminho_icone)

        tamanho = 40
        pixmap = QPixmap(tamanho, tamanho)
        pixmap.fill(Qt.GlobalColor.transparent)

        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.scale(tamanho / 72.0, tamanho / 72.0)

        caminho_disco = QPainterPath()
        caminho_disco.addEllipse(QRectF(6, 6, 60, 60))
        caminho_furo = QPainterPath()
        caminho_furo.addEllipse(QRectF(29, 29, 14, 14))
        caminho_anel = caminho_disco.subtracted(caminho_furo)

        grad = QLinearGradient(6, 6, 66, 66)
        grad.setColorAt(0.0, QColor("#d8e6f3"))
        grad.setColorAt(0.35, QColor("#7ab8e6"))
        grad.setColorAt(0.5, QColor("#f0f6fc"))
        grad.setColorAt(0.65, QColor("#007acc"))
        grad.setColorAt(1.0, QColor("#a8c6df"))

        painter.setPen(QPen(QColor("#00a8ff"), 2.2))
        painter.setBrush(QBrush(grad))
        painter.drawPath(caminho_anel)

        painter.setPen(QPen(QColor("#4a6b82"), 1.6))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawEllipse(QRectF(23, 23, 26, 26))
        painter.end()
        return QIcon(pixmap)

    @staticmethod
    def _novo_botao_menu(main_window: Any, texto: str, icone: QIcon, tooltip: str) -> QToolButton:
        btn = QToolButton(main_window)
        btn.setText(texto)
        if not icone.isNull():
            btn.setIcon(icone)
            btn.setIconSize(_ICON_SIZE)
            btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        else:
            btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        btn.setToolTip(tooltip)
        btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        return btn

    @staticmethod
    def _novo_botao_acao(
        main_window: Any,
        texto: str,
        icone: QIcon,
        tooltip: str,
        checkable: bool = False,
    ) -> QToolButton:
        btn = QToolButton(main_window)
        btn.setText(texto)
        if not icone.isNull():
            btn.setIcon(icone)
            btn.setIconSize(_ICON_SIZE)
            btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        else:
            btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        btn.setToolTip(tooltip)
        btn.setCheckable(checkable)
        return btn

    @staticmethod
    def _construir_toolbar(main_window: Any) -> None:
        main_window.toolbar = QToolBar("Barra de Ferramentas Principal", main_window)
        main_window.toolbar.setMovable(False)
        main_window.toolbar.setIconSize(_ICON_SIZE)
        main_window.addToolBar(main_window.toolbar)

        # Alias para o SpinBox flutuante dentro da BarraContextualFlutuante (compatibilidade total)
        main_window.spin_espessura = main_window.coordenador_exibicao.barra_contextual.spin_espessura
        main_window.presets_clinicos = PRESETS_CLINICOS

        # Botão discreto `»` para expandir o Study Browser quando recolhido
        main_window.btn_expandir_dock = QToolButton(main_window)
        main_window.btn_expandir_dock.setObjectName("btn_expandir_dock")
        main_window.btn_expandir_dock.setText("»")
        main_window.btn_expandir_dock.setToolTip(tr("tip_expandir_painel"))
        main_window.btn_expandir_dock.setFixedWidth(26)
        main_window.btn_expandir_dock.clicked.connect(lambda: main_window.dock_series.show())

        # --- Grupo 1: Abrir (Pasta DICOM / CD-DVD / ZIP-NRRD) ---
        main_window.btn_abrir_menu = UIBuilder._novo_botao_menu(
            main_window, tr("btn_abrir_menu"), obter_icone_toolbar("open"), tr("tip_abrir")
        )
        main_window.menu_abrir = QMenu(main_window.btn_abrir_menu)

        main_window.action_abrir = QAction(obter_icone_toolbar("open"), tr("btn_abrir"), main_window)
        main_window.action_abrir.setStatusTip(tr("tip_abrir"))
        main_window.action_abrir.triggered.connect(main_window.abrir_pasta_dialog)

        main_window.action_carregar_cd = QAction(UIBuilder._criar_icone_cd(), tr("btn_cd"), main_window)
        main_window.action_carregar_cd.setStatusTip(tr("tip_cd"))
        main_window.action_carregar_cd.triggered.connect(main_window.carregar_cd_dvd_dialog)

        main_window.action_abrir_zip = QAction(tr("menu_abrir_zip"), main_window)
        main_window.action_abrir_zip.triggered.connect(main_window.abrir_zip_ou_volume_dialog)

        main_window.menu_abrir.addAction(main_window.action_abrir)
        main_window.menu_abrir.addAction(main_window.action_carregar_cd)
        main_window.menu_abrir.addSeparator()
        main_window.menu_abrir.addAction(main_window.action_abrir_zip)
        main_window.btn_abrir_menu.setMenu(main_window.menu_abrir)

        # --- Grupo 2: Layout Unificado + Sync Scroll ---
        main_window.btn_layout = UIBuilder._novo_botao_menu(
            main_window, tr("btn_layout_menu"), obter_icone_toolbar("layout"), tr("btn_layout")
        )
        main_window.menu_layout = QMenu(main_window.btn_layout)
        main_window._layout_actions = {}

        for chave_tr, modo in [
            ("layout_1up", "1-up"),
            ("layout_3up", "3-up"),
            ("layout_4up", "4-up"),
            ("layout_3d", "3d"),
        ]:
            act = main_window.menu_layout.addAction(tr(chave_tr))
            act.triggered.connect(lambda _c=False, m=modo: main_window.gerenciador_layouts.on_layout_selecionado(m))
            main_window._layout_actions[chave_tr] = act

        main_window.menu_layout.addSeparator()

        for chave_tr, modo in [
            ("layout_1x2", "1x2"),
            ("layout_1x3", "1x3"),
            ("layout_2x2", "2x2"),
            ("layout_2x3", "2x3"),
        ]:
            act = main_window.menu_layout.addAction(tr(chave_tr))
            act.triggered.connect(lambda _c=False, m=modo: main_window.gerenciador_layouts.on_layout_selecionado(m))
            main_window._layout_actions[chave_tr] = act

        main_window.btn_layout.setMenu(main_window.menu_layout)

        main_window.btn_sync_scroll = UIBuilder._novo_botao_acao(
            main_window, tr("btn_sync_curto"), obter_icone_toolbar("sync"), f"{tr('btn_sync')} (S)", checkable=True
        )
        main_window.btn_sync_scroll.setObjectName("btn_sync_scroll")
        main_window.btn_sync_scroll.toggled.connect(main_window.gerenciador_layouts.on_sync_scroll_toggled)

        # --- Grupo 3: Presets + Projeção MIP/MinIP/Avg ---
        main_window.btn_presets = UIBuilder._novo_botao_menu(
            main_window, tr("btn_presets_menu"), obter_icone_toolbar("presets"), f"{tr('btn_presets')} (1–6)"
        )
        main_window.menu_presets = QMenu(main_window.btn_presets)
        main_window._preset_headers = {}

        grupos_ordem = [
            ("neuro", "preset_grupo_neuro"),
            ("corpo", "preset_grupo_corpo"),
            ("outros", "preset_grupo_outros"),
        ]
        for idx_g, (grupo_id, chave_hdr) in enumerate(grupos_ordem):
            if idx_g > 0:
                main_window.menu_presets.addSeparator()
            hdr = main_window.menu_presets.addAction(tr(chave_hdr))
            hdr.setEnabled(False)
            main_window._preset_headers[chave_hdr] = hdr
            for chave_preset, dados in PRESETS_CLINICOS.items():
                if dados.get("grupo") != grupo_id:
                    continue
                if chave_preset == "customizado":
                    rotulo = f"{dados['nome']}..."
                else:
                    atalho = f"[{dados['atalho']}] " if dados.get("atalho") else ""
                    rotulo = f"{atalho}{dados['nome']} (W:{dados['ww']} / L:{dados['wl']})"
                act = main_window.menu_presets.addAction(rotulo)
                act.triggered.connect(
                    lambda _c=False, k=chave_preset: main_window.gerenciador_ferramentas.on_preset_changed(k)
                )

        main_window.btn_presets.setMenu(main_window.menu_presets)

        main_window.btn_mip = UIBuilder._novo_botao_menu(
            main_window, tr("btn_mip_menu"), obter_icone_toolbar("mip"), f"{tr('btn_mip')} (M)"
        )
        main_window.menu_mip = QMenu(main_window.btn_mip)
        for modo in ("Normal", "MIP", "MinIP", "Average"):
            act = main_window.menu_mip.addAction(modo)
            act.triggered.connect(lambda _c=False, m=modo: main_window.gerenciador_ferramentas.on_projecao_changed(m))
        main_window.btn_mip.setMenu(main_window.menu_mip)

        # --- Grupo 4: Modos Diretos de Navegação (W/L, Zoom, Pan) + Resetar Vista (↺) ---
        main_window.btn_modo_wl = UIBuilder._novo_botao_acao(
            main_window, tr("btn_modo_wl"), obter_icone_toolbar("wl"), tr("tip_modo_wl"), checkable=True
        )
        main_window.btn_modo_wl.setChecked(True)
        main_window.btn_modo_wl.clicked.connect(
            lambda: main_window.gerenciador_ferramentas.definir_modo_interacao_esquerdo("W")
        )

        main_window.btn_modo_zoom = UIBuilder._novo_botao_acao(
            main_window, tr("btn_modo_zoom"), obter_icone_toolbar("zoom"), tr("tip_modo_zoom"), checkable=True
        )
        main_window.btn_modo_zoom.clicked.connect(
            lambda: main_window.gerenciador_ferramentas.definir_modo_interacao_esquerdo("Z")
        )

        main_window.btn_modo_pan = UIBuilder._novo_botao_acao(
            main_window, tr("btn_modo_pan"), obter_icone_toolbar("pan"), tr("tip_modo_pan"), checkable=True
        )
        main_window.btn_modo_pan.clicked.connect(
            lambda: main_window.gerenciador_ferramentas.definir_modo_interacao_esquerdo("P")
        )

        main_window.btn_reset_vista = UIBuilder._novo_botao_acao(
            main_window, tr("btn_reset_vista"), obter_icone_toolbar("reset"), tr("tip_reset_vista"), checkable=False
        )
        main_window.btn_reset_vista.clicked.connect(
            lambda: main_window.gerenciador_ferramentas.resetar_camera_ativo(reset_geral=False)
        )

        # --- Grupo 5: Ferramentas Clínicas (Mira, Reslice, Medir) ---
        main_window.btn_crosshair = UIBuilder._novo_botao_acao(
            main_window,
            tr("btn_crosshair_curto"),
            obter_icone_toolbar("crosshair"),
            f"{tr('btn_crosshair')} (C)",
            checkable=True,
        )
        main_window.btn_crosshair.setObjectName("btn_crosshair")
        main_window.btn_crosshair.toggled.connect(main_window.gerenciador_ferramentas.on_crosshair_toggled)

        main_window.btn_reslice = UIBuilder._novo_botao_acao(
            main_window,
            tr("btn_reslice_curto"),
            obter_icone_toolbar("reslice"),
            tr("btn_reslice"),
            checkable=True,
        )
        main_window.btn_reslice.toggled.connect(main_window.gerenciador_ferramentas.on_reslice_toggled)

        main_window.btn_medir = UIBuilder._novo_botao_menu(
            main_window,
            tr("btn_medir"),
            obter_icone_toolbar("ruler"),
            f"{tr('btn_regua')} (L) / {tr('btn_elipse')} (E)",
        )
        main_window.btn_medir.setCheckable(True)
        main_window.menu_medir = QMenu(main_window.btn_medir)

        main_window.action_regua = QAction(obter_icone_toolbar("ruler"), f"{tr('btn_regua')}  (L)", main_window)
        main_window.action_regua.setCheckable(True)
        main_window.action_regua.toggled.connect(main_window.gerenciador_ferramentas.on_regua_toggled)

        main_window.action_elipse = QAction(obter_icone_toolbar("ellipse"), f"{tr('btn_elipse')}  (E)", main_window)
        main_window.action_elipse.setCheckable(True)
        main_window.action_elipse.toggled.connect(main_window.gerenciador_ferramentas.on_elipse_toggled)

        main_window.action_limpar_medidas = QAction(tr("menu_limpar_medidas"), main_window)
        main_window.action_limpar_medidas.triggered.connect(main_window.gerenciador_ferramentas.limpar_todas_medidas)

        main_window.menu_medir.addAction(main_window.action_regua)
        main_window.menu_medir.addAction(main_window.action_elipse)
        main_window.menu_medir.addSeparator()
        main_window.menu_medir.addAction(main_window.action_limpar_medidas)
        main_window.btn_medir.setMenu(main_window.menu_medir)

        main_window.btn_regua = main_window.action_regua
        main_window.btn_elipse = main_window.action_elipse

        # --- Grupo 6: 3D / Vascular ---
        main_window.btn_subtracao_ossea = UIBuilder._novo_botao_menu(
            main_window, tr("btn_vascular"), obter_icone_toolbar("vascular"), tr("btn_subtracao")
        )
        main_window.menu_subtracao = QMenu(main_window.btn_subtracao_ossea)

        main_window.action_subtracao_rapida = QAction(tr("subtracao_rapida"), main_window)
        main_window.action_subtracao_rapida.triggered.connect(
            main_window.gerenciador_processamento.iniciar_subtracao_rapida
        )

        main_window.action_subtracao_lenta = QAction(tr("subtracao_lenta"), main_window)
        main_window.action_subtracao_lenta.triggered.connect(
            main_window.gerenciador_processamento.iniciar_subtracao_lenta
        )

        main_window.action_disseccao_3d = QAction(obter_icone_toolbar("vascular"), tr("menu_disseccao_3d"), main_window)
        main_window.action_disseccao_3d.triggered.connect(main_window.gerenciador_ferramentas.abrir_disseccao_3d)

        main_window.menu_subtracao.addAction(main_window.action_subtracao_rapida)
        main_window.menu_subtracao.addAction(main_window.action_subtracao_lenta)
        main_window.menu_subtracao.addSeparator()
        main_window.menu_subtracao.addAction(main_window.action_disseccao_3d)
        main_window.btn_subtracao_ossea.setMenu(main_window.menu_subtracao)

        main_window.action_caixa_recorte = QAction(tr("disseccao_caixa"), main_window)
        main_window.action_caixa_recorte.setCheckable(True)
        main_window.action_caixa_recorte.triggered.connect(main_window.gerenciador_ferramentas.on_box_adjust_toggled)

        main_window.action_bisturi_desenhar = QAction(tr("bisturi_desenhar"), main_window)
        main_window.action_bisturi_desenhar.setCheckable(True)
        main_window.action_bisturi_desenhar.triggered.connect(main_window.gerenciador_ferramentas.on_bisturi_toggled)

        # --- Direita: Anonimizar + Menu Overflow `⋮` Enxuto ---
        main_window.action_anonimizar = QAction(obter_icone_toolbar("anonymize"), tr("btn_anonimizar"), main_window)
        main_window.action_anonimizar.setStatusTip(tr("tip_anonimizar"))
        main_window.action_anonimizar.triggered.connect(main_window.iniciar_exportacao_anonimizada)

        main_window.btn_anonimizar = QToolButton(main_window)
        main_window.btn_anonimizar.setDefaultAction(main_window.action_anonimizar)
        main_window.btn_anonimizar.setIconSize(_ICON_SIZE)
        main_window.btn_anonimizar.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        main_window.btn_anonimizar.setToolTip(tr("tip_anonimizar"))

        main_window.btn_mais = QToolButton(main_window)
        main_window.btn_mais.setText(tr("btn_mais"))
        main_window.btn_mais.setToolTip(tr("tip_mais"))
        main_window.btn_mais.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        main_window.menu_mais = QMenu(main_window.btn_mais)

        # Entrada unificada de Ajuda + Atalhos Clínicos + Dicas de Navegação
        main_window.action_ajuda_unificada = main_window.menu_mais.addAction(tr("menu_ajuda_unificada"))
        main_window.action_ajuda_unificada.triggered.connect(lambda: main_window.mostrar_ajuda_unificada(0))
        main_window.action_atalhos = main_window.action_ajuda_unificada

        main_window.action_config_mouse = main_window.menu_mais.addAction(tr("menu_config_mouse"))
        main_window.action_config_mouse.triggered.connect(main_window.mostrar_configuracao_navegacao)

        main_window.action_diag_hw = main_window.menu_mais.addAction(tr("menu_diag_hw"))
        main_window.action_diag_hw.triggered.connect(main_window.mostrar_diagnostico_hardware)

        main_window.menu_mais.addSeparator()

        main_window.menu_idioma = QMenu(tr("btn_idioma"), main_window.menu_mais)
        action_pt = main_window.menu_idioma.addAction("🇧🇷 Português")
        action_pt.triggered.connect(lambda _c=False: main_window.alterar_idioma("pt"))
        action_en = main_window.menu_idioma.addAction("🇺🇸 English")
        action_en.triggered.connect(lambda _c=False: main_window.alterar_idioma("en"))
        main_window.menu_mais.addMenu(main_window.menu_idioma)

        main_window.menu_sobre = QMenu(tr("btn_sobre"), main_window.menu_mais)
        UIBuilder._popular_menu_sobre(main_window)
        main_window.menu_mais.addMenu(main_window.menu_sobre)

        main_window.btn_mais.setMenu(main_window.menu_mais)

        # --- Montagem enxuta da Toolbar ---
        main_window._action_expandir_dock = main_window.toolbar.addWidget(main_window.btn_expandir_dock)
        main_window._action_expandir_dock.setVisible(False)

        main_window.toolbar.addWidget(main_window.btn_abrir_menu)
        main_window.toolbar.addSeparator()
        main_window.toolbar.addWidget(main_window.btn_layout)
        main_window.toolbar.addWidget(main_window.btn_sync_scroll)
        main_window.toolbar.addSeparator()
        main_window.toolbar.addWidget(main_window.btn_presets)
        main_window.toolbar.addWidget(main_window.btn_mip)
        main_window.toolbar.addSeparator()
        main_window.toolbar.addWidget(main_window.btn_modo_wl)
        main_window.toolbar.addWidget(main_window.btn_modo_zoom)
        main_window.toolbar.addWidget(main_window.btn_modo_pan)
        main_window.toolbar.addWidget(main_window.btn_reset_vista)
        main_window.toolbar.addSeparator()
        main_window.toolbar.addWidget(main_window.btn_crosshair)
        main_window.toolbar.addWidget(main_window.btn_reslice)
        main_window.toolbar.addWidget(main_window.btn_medir)
        main_window.toolbar.addSeparator()
        main_window.toolbar.addWidget(main_window.btn_subtracao_ossea)

        spacer = QWidget(main_window)
        spacer.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        main_window.toolbar.addWidget(spacer)

        main_window.toolbar.addWidget(main_window.btn_anonimizar)
        main_window.toolbar.addWidget(main_window.btn_mais)

    @staticmethod
    def _construir_barra_status_clinica(main_window: Any) -> None:
        sb = main_window.statusBar()
        if sb is None:
            return
        sb.setFixedHeight(26)
        sb.setSizeGripEnabled(False)
        sb.showMessage(tr("status_pronto"))

        nav_widget = NavigationStatusWidget(
            main_window.store,
            on_open_settings=main_window.mostrar_configuracao_navegacao,
            parent=sb,
        )
        sb.addPermanentWidget(nav_widget)
        main_window.nav_status_widget = nav_widget

    @staticmethod
    def _popular_menu_sobre(main_window: Any) -> None:
        main_window.menu_sobre.clear()
        sobre_acoes = [
            (tr("sobre_intuito_lbl"), "Intuito do Programa"),
            (tr("sobre_autor_lbl"), "Sobre o Autor"),
            (tr("sobre_site_lbl"), "Site Oficial"),
            (tr("sobre_contato_lbl"), "Entre em Contato"),
        ]
        for label, topico in sobre_acoes:
            act = main_window.menu_sobre.addAction(label)
            act.triggered.connect(lambda _c=False, t=topico: GerenciadorAjuda.mostrar_sobre(t, main_window))

    @staticmethod
    def _construir_area_central(main_window: Any) -> None:
        from exibicao import CoordenadorExibicao

        main_window.coordenador_exibicao = CoordenadorExibicao(main_window)
        main_window.coordenador_exibicao.hide()

        imagem_boas_vindas = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "icones", "tela_boas_vindas.png"
        )
        main_window.label_boas_vindas = LabelImagemResponsiva(main_window, imagem_boas_vindas)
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

        # Barra de título personalizada com botão discreto `«` para recolher via mouse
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
        main_window.list_series.itemDoubleClicked.connect(main_window.gerenciador_arquivos.carregar_serie_selecionada)

        container_lateral = QWidget(main_window)
        layout_lateral = QVBoxLayout(container_lateral)
        layout_lateral.setContentsMargins(4, 4, 4, 4)
        layout_lateral.setSpacing(4)
        layout_lateral.addWidget(main_window.list_series, stretch=1)

        rodape = QHBoxLayout()
        rodape.setContentsMargins(0, 0, 0, 0)
        rodape.setSpacing(4)

        main_window.btn_dicas = QPushButton(tr("menu_ajuda_unificada"), container_lateral)
        main_window.btn_dicas.clicked.connect(lambda: main_window.mostrar_ajuda_unificada(1))
        rodape.addWidget(main_window.btn_dicas, stretch=1)

        main_window.btn_atalhos_rodape = QPushButton("?", container_lateral)
        main_window.btn_atalhos_rodape.setFixedWidth(30)
        main_window.btn_atalhos_rodape.setToolTip(tr("btn_atalhos"))
        main_window.btn_atalhos_rodape.clicked.connect(main_window.mostrar_atalhos_clinicos)
        rodape.addWidget(main_window.btn_atalhos_rodape)

        layout_lateral.addLayout(rodape)

        main_window.dock_series.setWidget(container_lateral)
        main_window.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, main_window.dock_series)
        main_window.dock_series.visibilityChanged.connect(
            lambda vis: main_window._action_expandir_dock.setVisible(not vis)
            if hasattr(main_window, "_action_expandir_dock")
            else None
        )

    @staticmethod
    def _conectar_barra_contextual(main_window: Any) -> None:
        barra = main_window.coordenador_exibicao.barra_contextual
        gf = main_window.gerenciador_ferramentas

        barra.sinal_projecao_alterada.connect(gf.on_projecao_changed)
        barra.sinal_espessura_alterada.connect(lambda _v: gf.on_projecao_changed())
        barra.sinal_cubo_toggled.connect(gf.on_box_adjust_toggled)
        barra.sinal_cubo_aplicar.connect(gf.on_box_apply_clicked)
        barra.sinal_cubo_reset.connect(gf.on_box_reset_clicked)
        barra.sinal_bisturi_toggled.connect(gf.on_bisturi_toggled)
        barra.sinal_bisturi_cortar.connect(gf.on_bisturi_aplicar_clicked)
        barra.sinal_bisturi_reset.connect(gf.on_bisturi_reset_clicked)
        barra.sinal_cancelar_modo.connect(gf.cancelar_ferramenta_ativa)

    @staticmethod
    def retraduzir_ui(main_window: Any) -> None:
        """Atualiza todos os rótulos, menus, tooltips e barra de status em tempo real."""
        main_window.setWindowTitle(tr("app_title"))

        if hasattr(main_window, "dock_series"):
            main_window.dock_series.setWindowTitle(tr("lbl_series_dock"))
        if hasattr(main_window, "lbl_dock_titulo"):
            main_window.lbl_dock_titulo.setText(tr("lbl_series_dock"))
        if hasattr(main_window, "btn_recolher_dock"):
            main_window.btn_recolher_dock.setToolTip(tr("tip_recolher_painel"))
        if hasattr(main_window, "btn_expandir_dock"):
            main_window.btn_expandir_dock.setToolTip(tr("tip_expandir_painel"))

        if hasattr(main_window, "btn_abrir_menu"):
            main_window.btn_abrir_menu.setText(tr("btn_abrir_menu"))
            main_window.btn_abrir_menu.setToolTip(tr("tip_abrir"))
        if hasattr(main_window, "action_abrir"):
            main_window.action_abrir.setText(tr("btn_abrir"))
            main_window.action_abrir.setStatusTip(tr("tip_abrir"))
        if hasattr(main_window, "action_carregar_cd"):
            main_window.action_carregar_cd.setText(tr("btn_cd"))
            main_window.action_carregar_cd.setStatusTip(tr("tip_cd"))
        if hasattr(main_window, "action_abrir_zip"):
            main_window.action_abrir_zip.setText(tr("menu_abrir_zip"))

        if hasattr(main_window, "btn_layout"):
            main_window.btn_layout.setText(tr("btn_layout_menu"))
            main_window.btn_layout.setToolTip(tr("btn_layout"))
        for chave_tr, act in getattr(main_window, "_layout_actions", {}).items():
            act.setText(tr(chave_tr))

        if hasattr(main_window, "btn_sync_scroll"):
            main_window.btn_sync_scroll.setText(tr("btn_sync_curto"))
            main_window.btn_sync_scroll.setToolTip(f"{tr('btn_sync')} (S)")

        if hasattr(main_window, "btn_presets"):
            main_window.btn_presets.setText(tr("btn_presets_menu"))
            main_window.btn_presets.setToolTip(f"{tr('btn_presets')} (1–6)")
        for chave_hdr, hdr in getattr(main_window, "_preset_headers", {}).items():
            hdr.setText(tr(chave_hdr))

        if hasattr(main_window, "btn_mip"):
            main_window.btn_mip.setText(tr("btn_mip_menu"))
            main_window.btn_mip.setToolTip(f"{tr('btn_mip')} (M)")

        if hasattr(main_window, "btn_modo_wl"):
            main_window.btn_modo_wl.setText(tr("btn_modo_wl"))
            main_window.btn_modo_wl.setToolTip(tr("tip_modo_wl"))
        if hasattr(main_window, "btn_modo_zoom"):
            main_window.btn_modo_zoom.setText(tr("btn_modo_zoom"))
            main_window.btn_modo_zoom.setToolTip(tr("tip_modo_zoom"))
        if hasattr(main_window, "btn_modo_pan"):
            main_window.btn_modo_pan.setText(tr("btn_modo_pan"))
            main_window.btn_modo_pan.setToolTip(tr("tip_modo_pan"))
        if hasattr(main_window, "btn_reset_vista"):
            main_window.btn_reset_vista.setText(tr("btn_reset_vista"))
            main_window.btn_reset_vista.setToolTip(tr("tip_reset_vista"))

        if hasattr(main_window, "btn_crosshair"):
            main_window.btn_crosshair.setText(tr("btn_crosshair_curto"))
            main_window.btn_crosshair.setToolTip(f"{tr('btn_crosshair')} (C)")
        if hasattr(main_window, "btn_reslice"):
            main_window.btn_reslice.setText(tr("btn_reslice_curto"))
            main_window.btn_reslice.setToolTip(tr("btn_reslice"))

        if hasattr(main_window, "btn_medir"):
            main_window.btn_medir.setText(tr("btn_medir"))
            main_window.btn_medir.setToolTip(f"{tr('btn_regua')} (L) / {tr('btn_elipse')} (E)")
        if hasattr(main_window, "action_regua"):
            main_window.action_regua.setText(f"{tr('btn_regua')}  (L)")
        if hasattr(main_window, "action_elipse"):
            main_window.action_elipse.setText(f"{tr('btn_elipse')}  (E)")
        if hasattr(main_window, "action_limpar_medidas"):
            main_window.action_limpar_medidas.setText(tr("menu_limpar_medidas"))

        if hasattr(main_window, "btn_subtracao_ossea"):
            main_window.btn_subtracao_ossea.setText(tr("btn_vascular"))
            main_window.btn_subtracao_ossea.setToolTip(tr("btn_subtracao"))
        if hasattr(main_window, "action_subtracao_rapida"):
            main_window.action_subtracao_rapida.setText(tr("subtracao_rapida"))
        if hasattr(main_window, "action_subtracao_lenta"):
            main_window.action_subtracao_lenta.setText(tr("subtracao_lenta"))
        if hasattr(main_window, "action_disseccao_3d"):
            main_window.action_disseccao_3d.setText(tr("menu_disseccao_3d"))

        if hasattr(main_window, "action_anonimizar"):
            main_window.action_anonimizar.setText(tr("btn_anonimizar"))
            main_window.action_anonimizar.setStatusTip(tr("tip_anonimizar"))
        if hasattr(main_window, "btn_anonimizar"):
            main_window.btn_anonimizar.setToolTip(tr("tip_anonimizar"))

        if hasattr(main_window, "btn_mais"):
            main_window.btn_mais.setToolTip(tr("tip_mais"))
        if hasattr(main_window, "action_ajuda_unificada"):
            main_window.action_ajuda_unificada.setText(tr("menu_ajuda_unificada"))
        if hasattr(main_window, "action_config_mouse"):
            main_window.action_config_mouse.setText(tr("menu_config_mouse"))
        if hasattr(main_window, "action_diag_hw"):
            main_window.action_diag_hw.setText(tr("menu_diag_hw"))
        if hasattr(main_window, "menu_idioma"):
            main_window.menu_idioma.setTitle(tr("btn_idioma"))
        if hasattr(main_window, "menu_sobre"):
            main_window.menu_sobre.setTitle(tr("btn_sobre"))
            UIBuilder._popular_menu_sobre(main_window)

        if hasattr(main_window, "btn_dicas"):
            main_window.btn_dicas.setText(tr("menu_ajuda_unificada"))
        if hasattr(main_window, "btn_atalhos_rodape"):
            main_window.btn_atalhos_rodape.setToolTip(tr("btn_atalhos"))

        if hasattr(main_window, "nav_status_widget") and main_window.nav_status_widget is not None:
            main_window.nav_status_widget.retraduzir()

        if hasattr(main_window, "coordenador_exibicao") and hasattr(
            main_window.coordenador_exibicao, "barra_contextual"
        ):
            main_window.coordenador_exibicao.barra_contextual.retraduzir()
