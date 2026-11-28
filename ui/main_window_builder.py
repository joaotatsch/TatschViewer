# -*- coding: utf-8 -*-
"""
Construtor da interface principal do TatschViewer 2.0 (ergonomia clínica estilo OHIF):
- Toolbar enxuta em 8 grupos limpos com ícones uniformes.
- Seletor unificado de Layout (1-up, 3-up 1+2, 4-up, 3D, 1x2, 1x3, 2x2, 2x3).
- Pílulas contextuais flutuantes para Projeção (MIP/MinIP/Avg + espessura),
  Dissecção 3D (Cubo/Bisturi) e Banner Semente Vascular.
- Study Browser agrupado por Estudo com thumbnails assíncronas e Drag & Drop explícito.
- Retradução em tempo real (PT/EN) sem reinicialização.
"""
from __future__ import annotations

import os
from typing import Any

from PyQt6.QtCore import QRectF, QSize, Qt
from PyQt6.QtGui import QAction, QBrush, QColor, QIcon, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap
from PyQt6.QtWidgets import (
    QDockWidget,
    QHBoxLayout,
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
from ui.study_browser import StudyBrowserWidget
from ui.textos_e_estilos import QSS_TEMA_CLINICO

_ICON_SIZE = QSize(24, 24)


def _icone(nome: str) -> QIcon:
    caminho = os.path.join("icones", nome)
    return QIcon(caminho) if os.path.exists(caminho) else QIcon()


class UIBuilder:
    @staticmethod
    @profiler_time
    def setup_ui(main_window: ViewerShellProtocol) -> None:
        main_window.setStyleSheet(QSS_TEMA_CLINICO)
        UIBuilder._construir_area_central(main_window)
        UIBuilder._construir_toolbar(main_window)
        UIBuilder._construir_painel_lateral(main_window)
        UIBuilder._conectar_barra_contextual(main_window)

    @staticmethod
    def _criar_icone_cd() -> QIcon:
        caminho_icone = os.path.join("icones", "cd_dvd.png")
        if os.path.exists(caminho_icone):
            return QIcon(caminho_icone)

        tamanho = 72
        pixmap = QPixmap(tamanho, tamanho)
        pixmap.fill(Qt.GlobalColor.transparent)

        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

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

        painter.setPen(QPen(QColor("#007acc"), 2.0))
        painter.setBrush(QBrush(grad))
        painter.drawPath(caminho_anel)

        painter.setPen(QPen(QColor("#4a6b82"), 1.5))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawEllipse(QRectF(23, 23, 26, 26))

        pen_reflexo = QPen(QColor(255, 255, 255, 160), 2.5)
        painter.setPen(pen_reflexo)
        painter.drawArc(QRectF(14, 14, 44, 44), 45 * 16, 55 * 16)
        painter.drawArc(QRectF(14, 14, 44, 44), 225 * 16, 55 * 16)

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
    def _construir_toolbar(main_window: Any) -> None:
        sb = main_window.statusBar()
        if sb is not None:
            sb.showMessage(tr("status_pronto"))

        main_window.toolbar = QToolBar("Barra de Ferramentas Principal", main_window)
        main_window.toolbar.setMovable(False)
        main_window.toolbar.setIconSize(_ICON_SIZE)
        main_window.addToolBar(main_window.toolbar)

        # Alias para o SpinBox flutuante dentro da BarraContextualFlutuante (compatibilidade total)
        main_window.spin_espessura = main_window.coordenador_exibicao.barra_contextual.spin_espessura
        main_window.presets_clinicos = PRESETS_CLINICOS

        # --- Grupo 1: Abrir (Pasta DICOM / CD-DVD / ZIP-NRRD) ---
        main_window.btn_abrir_menu = UIBuilder._novo_botao_menu(
            main_window, tr("btn_abrir_menu"), _icone("abrir_pasta.png"), tr("tip_abrir")
        )
        main_window.menu_abrir = QMenu(main_window.btn_abrir_menu)

        main_window.action_abrir = QAction(_icone("abrir_pasta.png"), tr("btn_abrir"), main_window)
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

        # --- Grupo 2: Layout Unificado (1-up, 3-up 1+2, 4-up, 3D, 1x2, 1x3, 2x2, 2x3) ---
        main_window.btn_layout = UIBuilder._novo_botao_menu(
            main_window, tr("btn_layout_menu"), _icone("multiplas_telas.png"), tr("btn_layout")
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

        # --- Grupo 3: Sync Scroll (🔗) ---
        main_window.btn_sync_scroll = QToolButton(main_window)
        main_window.btn_sync_scroll.setObjectName("btn_sync_scroll")
        main_window.btn_sync_scroll.setText(tr("btn_sync_curto"))
        main_window.btn_sync_scroll.setToolTip(f"{tr('btn_sync')} (S)")
        main_window.btn_sync_scroll.setCheckable(True)
        main_window.btn_sync_scroll.toggled.connect(main_window.gerenciador_layouts.on_sync_scroll_toggled)

        # --- Grupo 4: Janelamento / Presets Unificados (fonte única PRESETS_CLINICOS) ---
        main_window.btn_presets = UIBuilder._novo_botao_menu(
            main_window, tr("btn_presets_menu"), _icone("janelamento.png"), f"{tr('btn_presets')} (1–6)"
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

        # --- Grupo 5: Projeção (MIP / MinIP / Average -> abre pílula flutuante) ---
        main_window.btn_mip = UIBuilder._novo_botao_menu(
            main_window, tr("btn_mip_menu"), _icone("MIP.png"), f"{tr('btn_mip')} (M)"
        )
        main_window.menu_mip = QMenu(main_window.btn_mip)
        for modo in ("Normal", "MIP", "MinIP", "Average"):
            act = main_window.menu_mip.addAction(modo)
            act.triggered.connect(lambda _c=False, m=modo: main_window.gerenciador_ferramentas.on_projecao_changed(m))
        main_window.btn_mip.setMenu(main_window.menu_mip)

        # --- Grupo 6: Navegação Avançada (Crosshair + Reslice) ---
        main_window.btn_crosshair = QToolButton(main_window)
        main_window.btn_crosshair.setObjectName("btn_crosshair")
        main_window.btn_crosshair.setText(tr("btn_crosshair_curto"))
        main_window.btn_crosshair.setToolTip(f"{tr('btn_crosshair')} (C)")
        main_window.btn_crosshair.setCheckable(True)
        main_window.btn_crosshair.toggled.connect(main_window.gerenciador_ferramentas.on_crosshair_toggled)

        main_window.btn_reslice = QToolButton(main_window)
        main_window.btn_reslice.setText(tr("btn_reslice_curto"))
        main_window.btn_reslice.setIcon(_icone("reslice.png"))
        main_window.btn_reslice.setIconSize(_ICON_SIZE)
        main_window.btn_reslice.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        main_window.btn_reslice.setToolTip(tr("btn_reslice"))
        main_window.btn_reslice.setCheckable(True)
        main_window.btn_reslice.toggled.connect(main_window.gerenciador_ferramentas.on_reslice_toggled)

        # --- Grupo 7: Medições (Régua L, Elipse ROI E, Limpar) ---
        main_window.btn_medir = UIBuilder._novo_botao_menu(
            main_window, tr("btn_medir"), _icone("regua.png"), f"{tr('btn_regua')} (L) / {tr('btn_elipse')} (E)"
        )
        main_window.menu_medir = QMenu(main_window.btn_medir)

        main_window.action_regua = QAction(_icone("regua.png"), f"{tr('btn_regua')}  (L)", main_window)
        main_window.action_regua.setCheckable(True)
        main_window.action_regua.toggled.connect(main_window.gerenciador_ferramentas.on_regua_toggled)

        main_window.action_elipse = QAction(_icone("elipse.png"), f"{tr('btn_elipse')}  (E)", main_window)
        main_window.action_elipse.setCheckable(True)
        main_window.action_elipse.toggled.connect(main_window.gerenciador_ferramentas.on_elipse_toggled)

        main_window.action_limpar_medidas = QAction(tr("menu_limpar_medidas"), main_window)
        main_window.action_limpar_medidas.triggered.connect(main_window.gerenciador_ferramentas.limpar_todas_medidas)

        main_window.menu_medir.addAction(main_window.action_regua)
        main_window.menu_medir.addAction(main_window.action_elipse)
        main_window.menu_medir.addSeparator()
        main_window.menu_medir.addAction(main_window.action_limpar_medidas)
        main_window.btn_medir.setMenu(main_window.menu_medir)

        # Aliases retrocompatíveis (QAction suporta isChecked/setChecked/toggled)
        main_window.btn_regua = main_window.action_regua
        main_window.btn_elipse = main_window.action_elipse

        # --- Grupo 8: 3D / Vascular (Subtração Rápida, DSA Lenta, Dissecção 3D flutuante) ---
        main_window.btn_subtracao_ossea = UIBuilder._novo_botao_menu(
            main_window, tr("btn_vascular"), _icone("subtracao_ossea.png"), tr("btn_subtracao")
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

        main_window.action_disseccao_3d = QAction(_icone("disseccao.png"), tr("menu_disseccao_3d"), main_window)
        main_window.action_disseccao_3d.triggered.connect(main_window.gerenciador_ferramentas.abrir_disseccao_3d)

        main_window.menu_subtracao.addAction(main_window.action_subtracao_rapida)
        main_window.menu_subtracao.addAction(main_window.action_subtracao_lenta)
        main_window.menu_subtracao.addSeparator()
        main_window.menu_subtracao.addAction(main_window.action_disseccao_3d)
        main_window.btn_subtracao_ossea.setMenu(main_window.menu_subtracao)

        # Actions internas sincronizadas com a pílula de Dissecção 3D (compatibilidade com GerenciadorFerramentas)
        main_window.action_caixa_recorte = QAction(tr("disseccao_caixa"), main_window)
        main_window.action_caixa_recorte.setCheckable(True)
        main_window.action_caixa_recorte.triggered.connect(main_window.gerenciador_ferramentas.on_box_adjust_toggled)

        main_window.action_bisturi_desenhar = QAction(tr("bisturi_desenhar"), main_window)
        main_window.action_bisturi_desenhar.setCheckable(True)
        main_window.action_bisturi_desenhar.triggered.connect(main_window.gerenciador_ferramentas.on_bisturi_toggled)

        # --- Direita: Anonimizar + Overflow ⋮ (Atalhos, Dicas, Ajuda, Idioma, Sobre) ---
        main_window.action_anonimizar = QAction(_icone("anonimizar.png"), tr("btn_anonimizar"), main_window)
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

        main_window.action_atalhos = main_window.menu_mais.addAction(tr("btn_atalhos"))
        main_window.action_atalhos.triggered.connect(main_window.mostrar_atalhos_clinicos)

        main_window.action_config_mouse = main_window.menu_mais.addAction(tr("menu_config_mouse"))
        main_window.action_config_mouse.triggered.connect(main_window.mostrar_configuracao_navegacao)

        main_window.action_dicas = main_window.menu_mais.addAction(tr("lbl_dicas_btn"))
        main_window.action_dicas.triggered.connect(main_window.mostrar_dicas_navegacao)

        main_window.action_diag_hw = main_window.menu_mais.addAction(tr("menu_diag_hw"))
        main_window.action_diag_hw.triggered.connect(main_window.mostrar_diagnostico_hardware)

        main_window.menu_mais.addSeparator()

        # Submenu Ajuda
        main_window.menu_ajuda = QMenu(tr("btn_ajuda"), main_window.menu_mais)
        UIBuilder._popular_menu_ajuda(main_window)
        main_window.menu_mais.addMenu(main_window.menu_ajuda)

        # Submenu Idioma (troca ao vivo)
        main_window.menu_idioma = QMenu(tr("btn_idioma"), main_window.menu_mais)
        action_pt = main_window.menu_idioma.addAction("🇧🇷 Português")
        action_pt.triggered.connect(lambda _c=False: main_window.alterar_idioma("pt"))
        action_en = main_window.menu_idioma.addAction("🇺🇸 English")
        action_en.triggered.connect(lambda _c=False: main_window.alterar_idioma("en"))
        main_window.menu_mais.addMenu(main_window.menu_idioma)

        # Submenu Sobre
        main_window.menu_sobre = QMenu(tr("btn_sobre"), main_window.menu_mais)
        UIBuilder._popular_menu_sobre(main_window)
        main_window.menu_mais.addMenu(main_window.menu_sobre)

        main_window.btn_mais.setMenu(main_window.menu_mais)

        # --- Montagem enxuta da Toolbar (8 grupos + direita) ---
        main_window.toolbar.addWidget(main_window.btn_abrir_menu)
        main_window.toolbar.addSeparator()
        main_window.toolbar.addWidget(main_window.btn_layout)
        main_window.toolbar.addWidget(main_window.btn_sync_scroll)
        main_window.toolbar.addSeparator()
        main_window.toolbar.addWidget(main_window.btn_presets)
        main_window.toolbar.addWidget(main_window.btn_mip)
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
    def _popular_menu_ajuda(main_window: Any) -> None:
        main_window.menu_ajuda.clear()
        topicos_diretos = [
            (tr("ajuda_abrir_lbl"), "Abrindo arquivos DICOM"),
            (tr("ajuda_anonimizador_lbl"), "Anonimizador"),
            (tr("ajuda_multitelas_lbl"), "Usando múltiplas telas"),
            (tr("ajuda_sync_lbl"), "Botão de Sincronizar (Toggle)"),
            (tr("ajuda_janela_lbl"), "Janelamento"),
            (tr("ajuda_mip_lbl"), "MIP, MinIP e Average"),
            (tr("ajuda_reslice_lbl"), "Reslice"),
            (tr("ajuda_crosshair_lbl"), "Crosshair (Mira)"),
            (tr("ajuda_regua_lbl"), "Régua"),
            (tr("ajuda_elipse_lbl"), "Elipse (ROI)"),
        ]
        for label, topico in topicos_diretos:
            act = main_window.menu_ajuda.addAction(label)
            act.triggered.connect(lambda _c=False, t=topico: GerenciadorAjuda.mostrar_ajuda(t, main_window))

        main_window.menu_ajuda.addSeparator()

        sub_menu = QMenu(tr("btn_subtracao"), main_window.menu_ajuda)
        a_rap = sub_menu.addAction(tr("subtracao_rapida"))
        a_rap.triggered.connect(
            lambda _c=False: GerenciadorAjuda.mostrar_ajuda("Subtração Óssea > Rápida", main_window)
        )
        a_len = sub_menu.addAction(tr("subtracao_lenta"))
        a_len.triggered.connect(
            lambda _c=False: GerenciadorAjuda.mostrar_ajuda("Subtração Óssea > Lenta", main_window)
        )
        main_window.menu_ajuda.addMenu(sub_menu)

        dis_menu = QMenu(tr("btn_disseccao"), main_window.menu_ajuda)
        a_cub = dis_menu.addAction(tr("disseccao_cubo"))
        a_cub.triggered.connect(
            lambda _c=False: GerenciadorAjuda.mostrar_ajuda("Dissecção > Cubo de Interesse", main_window)
        )
        a_bis = dis_menu.addAction(tr("disseccao_bisturi"))
        a_bis.triggered.connect(
            lambda _c=False: GerenciadorAjuda.mostrar_ajuda("Dissecção > Bisturi de Mão livre", main_window)
        )
        main_window.menu_ajuda.addMenu(dis_menu)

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
        main_window.dock_series.setMinimumWidth(230)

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

        main_window.btn_dicas = QPushButton(tr("lbl_dicas_btn"), container_lateral)
        main_window.btn_dicas.clicked.connect(main_window.mostrar_dicas_navegacao)
        rodape.addWidget(main_window.btn_dicas, stretch=1)

        main_window.btn_atalhos_rodape = QPushButton("?", container_lateral)
        main_window.btn_atalhos_rodape.setFixedWidth(30)
        main_window.btn_atalhos_rodape.setToolTip(tr("btn_atalhos"))
        main_window.btn_atalhos_rodape.clicked.connect(main_window.mostrar_atalhos_clinicos)
        rodape.addWidget(main_window.btn_atalhos_rodape)

        layout_lateral.addLayout(rodape)

        main_window.dock_series.setWidget(container_lateral)
        main_window.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, main_window.dock_series)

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
        """Atualiza todos os rótulos, menus e tooltips da UI em tempo real (sem reiniciar)."""
        main_window.setWindowTitle(tr("app_title"))

        if hasattr(main_window, "dock_series"):
            main_window.dock_series.setWindowTitle(tr("lbl_series_dock"))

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
        if hasattr(main_window, "action_atalhos"):
            main_window.action_atalhos.setText(tr("btn_atalhos"))
        if hasattr(main_window, "action_config_mouse"):
            main_window.action_config_mouse.setText(tr("menu_config_mouse"))
        if hasattr(main_window, "action_dicas"):
            main_window.action_dicas.setText(tr("lbl_dicas_btn"))
        if hasattr(main_window, "action_diag_hw"):
            main_window.action_diag_hw.setText(tr("menu_diag_hw"))
        if hasattr(main_window, "menu_ajuda"):
            main_window.menu_ajuda.setTitle(tr("btn_ajuda"))
            UIBuilder._popular_menu_ajuda(main_window)
        if hasattr(main_window, "menu_idioma"):
            main_window.menu_idioma.setTitle(tr("btn_idioma"))
        if hasattr(main_window, "menu_sobre"):
            main_window.menu_sobre.setTitle(tr("btn_sobre"))
            UIBuilder._popular_menu_sobre(main_window)

        if hasattr(main_window, "btn_dicas"):
            main_window.btn_dicas.setText(tr("lbl_dicas_btn"))
        if hasattr(main_window, "btn_atalhos_rodape"):
            main_window.btn_atalhos_rodape.setToolTip(tr("btn_atalhos"))

        if hasattr(main_window, "coordenador_exibicao") and hasattr(
            main_window.coordenador_exibicao, "barra_contextual"
        ):
            main_window.coordenador_exibicao.barra_contextual.retraduzir()
