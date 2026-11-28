# -*- coding: utf-8 -*-
"""
Construtor da interface principal do TatschViewer 2.0 (ergonomia clínica estilo OHIF):
- Barra superior responsiva (`ResponsiveTopBar`) com container direito fixo mantendo
  `Anonimizar` e `⋮` sempre visíveis mesmo com a janela não maximizada (1024–1280 px).
- Grupo interativo de Navegação por Mouse em primeira classe com 3 ícones SVG dedicados
  (`mouse_left`, `mouse_right`, `mouse_middle`) e popover rápido `[🖱️ ▾]`.
- Seletor unificado de Layout (`1-up`, `3-up 1+2`, `4-up`, `3D`, `1x2`, `1x3`, `2x2`, `2x3`).
- Menu overflow `⋮` enxuto (`Ajuda e Atalhos (?)`, `Diagnóstico de Hardware`, `PT / EN`, `Sobre`).
- Tela inicial limpa sem infográfico pesado e Study Browser ocupando 100% da altura lateral.
"""
from __future__ import annotations

import os
import sys
from typing import Any, List, Optional

from PyQt6.QtCore import QRectF, QSize, Qt
from PyQt6.QtGui import QAction, QBrush, QColor, QIcon, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap
from PyQt6.QtWidgets import (
    QDockWidget,
    QFrame,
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
from ui.mouse_toolbar_group import MouseToolbarGroup
from ui.study_browser import StudyBrowserWidget
from ui.textos_e_estilos import QSS_TEMA_CLINICO
from ui.toolbar_icons import obter_icone_toolbar

_ICON_SIZE = QSize(18, 18)


def _criar_separador_barra(parent: QWidget) -> QFrame:
    sep = QFrame(parent)
    sep.setObjectName("toolbar_vsep")
    sep.setFixedSize(1, 22)
    sep.setStyleSheet("QFrame#toolbar_vsep { background-color: #2b3342; border: none; }")
    return sep


def _resolver_recurso_icone(nome_arquivo: str) -> Optional[str]:
    bases = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        bases.append(str(meipass))
    bases.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    bases.append(os.getcwd())
    for base in bases:
        cand = os.path.join(base, "icones", nome_arquivo)
        if os.path.exists(cand):
            return cand
    return None


class ResponsiveTopBar(QWidget):
    """
    Container responsivo da barra superior:
    - Mantém `Anonimizar` e `⋮` ancorados em um container direito fixo (fora de overflow).
    - Compacta automaticamente botões secundários quando a janela fica estreita (< 1180 px e < 940 px),
      garantindo visibilidade integral de `Anonimizar` e `⋮` em 1024–1280 px sem cortar controles.
    """

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("responsive_top_bar")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setMinimumWidth(200)

        self._nivel_compacto: int = -1
        self._botoes_nivel1: List[QToolButton] = []
        self._botoes_nivel2: List[QToolButton] = []

        self._root_layout = QHBoxLayout(self)
        self._root_layout.setContentsMargins(4, 2, 4, 2)
        self._root_layout.setSpacing(3)

        self.left_container = QWidget(self)
        self.left_container.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.left_layout = QHBoxLayout(self.left_container)
        self.left_layout.setContentsMargins(0, 0, 0, 0)
        self.left_layout.setSpacing(2)
        self._root_layout.addWidget(self.left_container, 0)

        self._root_layout.addStretch(1)

        self.right_container = QWidget(self)
        self.right_container.setObjectName("toolbar_right_fixed")
        self.right_container.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.right_layout = QHBoxLayout(self.right_container)
        self.right_layout.setContentsMargins(4, 0, 0, 0)
        self.right_layout.setSpacing(3)
        self._root_layout.addWidget(self.right_container, 0, Qt.AlignmentFlag.AlignRight)

    def registrar_botoes_responsaveis(
        self,
        nivel1: List[QToolButton],
        nivel2: List[QToolButton],
    ) -> None:
        self._botoes_nivel1 = list(nivel1)
        self._botoes_nivel2 = list(nivel2)
        self.atualizar_densidade(self.width() if self.width() > 200 else 1200)

    def atualizar_densidade(self, largura_px: int) -> None:
        if largura_px <= 0:
            return
        if largura_px < 940:
            nivel = 2
        elif largura_px < 1180:
            nivel = 1
        else:
            nivel = 0

        if nivel == self._nivel_compacto:
            return
        self._nivel_compacto = nivel

        estilo_n1 = (
            Qt.ToolButtonStyle.ToolButtonIconOnly
            if nivel >= 1
            else Qt.ToolButtonStyle.ToolButtonTextBesideIcon
        )
        estilo_n2 = (
            Qt.ToolButtonStyle.ToolButtonIconOnly
            if nivel >= 2
            else Qt.ToolButtonStyle.ToolButtonTextBesideIcon
        )

        for btn in self._botoes_nivel1:
            if not btn.icon().isNull():
                btn.setToolButtonStyle(estilo_n1)
        for btn in self._botoes_nivel2:
            if not btn.icon().isNull():
                btn.setToolButtonStyle(estilo_n2)

    def resizeEvent(self, event: Any) -> None:
        super().resizeEvent(event)
        self.atualizar_densidade(self.width())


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
        caminho_icone = _resolver_recurso_icone("cd_dvd.png")
        if caminho_icone and os.path.exists(caminho_icone):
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
    def _novo_botao_menu(parent: QWidget, texto: str, icone: QIcon, tooltip: str) -> QToolButton:
        btn = QToolButton(parent)
        btn.setText(texto)
        if not icone.isNull():
            btn.setIcon(icone)
            btn.setIconSize(_ICON_SIZE)
            btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        else:
            btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        btn.setToolTip(tooltip)
        btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        return btn

    @staticmethod
    def _novo_botao_acao(
        parent: QWidget,
        texto: str,
        icone: QIcon,
        tooltip: str,
        checkable: bool = False,
    ) -> QToolButton:
        btn = QToolButton(parent)
        btn.setText(texto)
        if not icone.isNull():
            btn.setIcon(icone)
            btn.setIconSize(_ICON_SIZE)
            btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        else:
            btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        btn.setToolTip(tooltip)
        btn.setCheckable(checkable)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        return btn

    @staticmethod
    def _construir_toolbar(main_window: Any) -> None:
        main_window.toolbar = QToolBar("Barra de Ferramentas Principal", main_window)
        main_window.toolbar.setMovable(False)
        main_window.toolbar.setFloatable(False)
        main_window.toolbar.setIconSize(_ICON_SIZE)
        main_window.toolbar.setContentsMargins(0, 0, 0, 0)
        main_window.addToolBar(main_window.toolbar)

        top_bar = ResponsiveTopBar(main_window.toolbar)
        main_window.top_bar_container = top_bar
        main_window.toolbar.addWidget(top_bar)

        # Alias para o SpinBox flutuante dentro da BarraContextualFlutuante (compatibilidade total)
        main_window.spin_espessura = main_window.coordenador_exibicao.barra_contextual.spin_espessura
        main_window.presets_clinicos = PRESETS_CLINICOS

        # Botão discreto `»` para expandir o Study Browser quando recolhido
        main_window.btn_expandir_dock = QToolButton(top_bar.left_container)
        main_window.btn_expandir_dock.setObjectName("btn_expandir_dock")
        main_window.btn_expandir_dock.setText("»")
        main_window.btn_expandir_dock.setToolTip(tr("tip_expandir_painel"))
        main_window.btn_expandir_dock.setFixedWidth(24)
        main_window.btn_expandir_dock.clicked.connect(lambda: main_window.dock_series.show())
        main_window.btn_expandir_dock.hide()

        # --- Grupo 1: Abrir (Pasta DICOM / CD-DVD / ZIP-NRRD) ---
        main_window.btn_abrir_menu = UIBuilder._novo_botao_menu(
            top_bar.left_container, tr("btn_abrir_menu"), obter_icone_toolbar("open"), tr("tip_abrir")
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
            top_bar.left_container, tr("btn_layout_menu"), obter_icone_toolbar("layout"), tr("btn_layout")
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
            top_bar.left_container,
            tr("btn_sync_curto"),
            obter_icone_toolbar("sync"),
            f"{tr('btn_sync')} (S)",
            checkable=True,
        )
        main_window.btn_sync_scroll.setObjectName("btn_sync_scroll")
        main_window.btn_sync_scroll.toggled.connect(main_window.gerenciador_layouts.on_sync_scroll_toggled)

        # --- Grupo 3: Presets + Projeção MIP/MinIP/Avg ---
        main_window.btn_presets = UIBuilder._novo_botao_menu(
            top_bar.left_container, tr("btn_presets_menu"), obter_icone_toolbar("presets"), f"{tr('btn_presets')} (1–6)"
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
            top_bar.left_container, tr("btn_mip_menu"), obter_icone_toolbar("mip"), f"{tr('btn_mip')} (M)"
        )
        main_window.menu_mip = QMenu(main_window.btn_mip)
        for modo in ("Normal", "MIP", "MinIP", "Average"):
            act = main_window.menu_mip.addAction(modo)
            act.triggered.connect(lambda _c=False, m=modo: main_window.gerenciador_ferramentas.on_projecao_changed(m))
        main_window.btn_mip.setMenu(main_window.menu_mip)

        # --- Grupo 4: Navegação por Mouse (Ícones SVG L/R/M + Popover `[🖱️ ▾]`) + Resetar Vista ---
        main_window.mouse_toolbar_group = MouseToolbarGroup(
            main_window.store,
            on_select_left_action=main_window.gerenciador_ferramentas.on_toolbar_left_action_selected,
            parent=top_bar.left_container,
        )

        main_window.btn_reset_vista = QToolButton(top_bar.left_container)
        main_window.btn_reset_vista.setObjectName("btn_reset_vista")
        main_window.btn_reset_vista.setIcon(obter_icone_toolbar("reset"))
        main_window.btn_reset_vista.setIconSize(_ICON_SIZE)
        main_window.btn_reset_vista.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
        main_window.btn_reset_vista.setFixedSize(30, 28)
        main_window.btn_reset_vista.setToolTip(tr("tip_reset_vista"))
        main_window.btn_reset_vista.setCursor(Qt.CursorShape.PointingHandCursor)
        main_window.btn_reset_vista.clicked.connect(
            lambda: main_window.gerenciador_ferramentas.resetar_camera_ativo(reset_geral=False)
        )

        # --- Grupo 5: Ferramentas Clínicas (Mira, Reslice, Medir) ---
        main_window.btn_crosshair = UIBuilder._novo_botao_acao(
            top_bar.left_container,
            tr("btn_crosshair_curto"),
            obter_icone_toolbar("crosshair"),
            f"{tr('btn_crosshair')} (C)",
            checkable=True,
        )
        main_window.btn_crosshair.setObjectName("btn_crosshair")
        main_window.btn_crosshair.toggled.connect(main_window.gerenciador_ferramentas.on_crosshair_toggled)

        main_window.btn_reslice = UIBuilder._novo_botao_acao(
            top_bar.left_container,
            tr("btn_reslice_curto"),
            obter_icone_toolbar("reslice"),
            tr("btn_reslice"),
            checkable=True,
        )
        main_window.btn_reslice.toggled.connect(main_window.gerenciador_ferramentas.on_reslice_toggled)

        main_window.btn_medir = UIBuilder._novo_botao_menu(
            top_bar.left_container,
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
            top_bar.left_container, tr("btn_vascular"), obter_icone_toolbar("vascular"), tr("btn_subtracao")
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

        # --- Container Direito FIXO (fora de overflow): Anonimizar + Menu Overflow `⋮` ---
        main_window.action_anonimizar = QAction(obter_icone_toolbar("anonymize"), tr("btn_anonimizar"), main_window)
        main_window.action_anonimizar.setStatusTip(tr("tip_anonimizar"))
        main_window.action_anonimizar.triggered.connect(main_window.iniciar_exportacao_anonimizada)

        main_window.btn_anonimizar = QToolButton(top_bar.right_container)
        main_window.btn_anonimizar.setObjectName("btn_anonimizar")
        main_window.btn_anonimizar.setDefaultAction(main_window.action_anonimizar)
        main_window.btn_anonimizar.setIconSize(_ICON_SIZE)
        main_window.btn_anonimizar.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        main_window.btn_anonimizar.setToolTip(tr("tip_anonimizar"))
        main_window.btn_anonimizar.setCursor(Qt.CursorShape.PointingHandCursor)

        main_window.btn_mais = QToolButton(top_bar.right_container)
        main_window.btn_mais.setObjectName("btn_mais_overflow")
        main_window.btn_mais.setText(tr("btn_mais"))
        main_window.btn_mais.setToolTip(tr("tip_mais"))
        main_window.btn_mais.setFixedSize(34, 30)
        main_window.btn_mais.setCursor(Qt.CursorShape.PointingHandCursor)
        main_window.btn_mais.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        main_window.menu_mais = QMenu(main_window.btn_mais)

        # Entrada unificada de Ajuda + Atalhos Clínicos + Guia das Ferramentas
        main_window.action_ajuda_unificada = main_window.menu_mais.addAction(tr("menu_ajuda_unificada"))
        main_window.action_ajuda_unificada.triggered.connect(lambda: main_window.mostrar_ajuda_unificada(0))
        main_window.action_atalhos = main_window.action_ajuda_unificada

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

        # --- Montagem responsiva da Barra Superior ---
        left_lay = top_bar.left_layout
        left_lay.addWidget(main_window.btn_expandir_dock)
        left_lay.addWidget(main_window.btn_abrir_menu)
        left_lay.addWidget(_criar_separador_barra(top_bar.left_container))
        left_lay.addWidget(main_window.btn_layout)
        left_lay.addWidget(main_window.btn_sync_scroll)
        left_lay.addWidget(_criar_separador_barra(top_bar.left_container))
        left_lay.addWidget(main_window.btn_presets)
        left_lay.addWidget(main_window.btn_mip)
        left_lay.addWidget(_criar_separador_barra(top_bar.left_container))
        left_lay.addWidget(main_window.mouse_toolbar_group)
        left_lay.addWidget(main_window.btn_reset_vista)
        left_lay.addWidget(_criar_separador_barra(top_bar.left_container))
        left_lay.addWidget(main_window.btn_crosshair)
        left_lay.addWidget(main_window.btn_reslice)
        left_lay.addWidget(main_window.btn_medir)
        left_lay.addWidget(_criar_separador_barra(top_bar.left_container))
        left_lay.addWidget(main_window.btn_subtracao_ossea)

        top_bar.right_layout.addWidget(main_window.btn_anonimizar)
        top_bar.right_layout.addWidget(main_window.btn_mais)

        top_bar.registrar_botoes_responsaveis(
            nivel1=[
                main_window.btn_sync_scroll,
                main_window.btn_crosshair,
                main_window.btn_reslice,
                main_window.btn_anonimizar,
            ],
            nivel2=[
                main_window.btn_abrir_menu,
                main_window.btn_layout,
                main_window.btn_presets,
                main_window.btn_mip,
                main_window.btn_medir,
                main_window.btn_subtracao_ossea,
            ],
        )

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

        # Tela inicial limpa estilo OHIF (sem imagem pesada de Dicas de Navegação)
        boas_vindas = QWidget(main_window)
        boas_vindas.setObjectName("welcome_canvas")
        boas_vindas.setStyleSheet("QWidget#welcome_canvas { background-color: #0d0f12; }")

        lay_bv = QVBoxLayout(boas_vindas)
        lay_bv.setContentsMargins(32, 32, 32, 32)
        lay_bv.setSpacing(12)
        lay_bv.addStretch(1)

        caminho_logo = _resolver_recurso_icone("logo_tatsch.png")
        if caminho_logo and os.path.exists(caminho_logo):
            pix = QPixmap(caminho_logo)
            if not pix.isNull():
                lbl_logo = QLabel(boas_vindas)
                lbl_logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
                lbl_logo.setPixmap(
                    pix.scaled(88, 88, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
                )
                lay_bv.addWidget(lbl_logo)

        lbl_titulo = QLabel("TatschViewer 2.0", boas_vindas)
        lbl_titulo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lbl_titulo.setStyleSheet("color: #e8eef7; font-size: 22px; font-weight: 700;")
        lay_bv.addWidget(lbl_titulo)

        main_window.lbl_boas_vindas_sub = QLabel(tr("boas_vindas_subtitulo"), boas_vindas)
        main_window.lbl_boas_vindas_sub.setAlignment(Qt.AlignmentFlag.AlignCenter)
        main_window.lbl_boas_vindas_sub.setWordWrap(True)
        main_window.lbl_boas_vindas_sub.setStyleSheet("color: #9aa6b8; font-size: 13px;")
        lay_bv.addWidget(main_window.lbl_boas_vindas_sub)

        row_btn = QHBoxLayout()
        row_btn.addStretch(1)
        main_window.btn_boas_vindas_abrir = QPushButton(tr("btn_abrir"), boas_vindas)
        main_window.btn_boas_vindas_abrir.setIcon(obter_icone_toolbar("open"))
        main_window.btn_boas_vindas_abrir.setCursor(Qt.CursorShape.PointingHandCursor)
        main_window.btn_boas_vindas_abrir.setStyleSheet(
            "QPushButton { background-color: #0066aa; color: #ffffff; border: 1px solid #00a8ff; "
            "border-radius: 6px; padding: 8px 18px; font-size: 13px; font-weight: 700; }"
            "QPushButton:hover { background-color: #007acc; }"
        )
        main_window.btn_boas_vindas_abrir.clicked.connect(main_window.abrir_pasta_dialog)
        row_btn.addWidget(main_window.btn_boas_vindas_abrir)
        row_btn.addStretch(1)
        lay_bv.addLayout(row_btn)

        main_window.lbl_boas_vindas_hint = QLabel(tr("boas_vindas_atalho_hint"), boas_vindas)
        main_window.lbl_boas_vindas_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        main_window.lbl_boas_vindas_hint.setWordWrap(True)
        main_window.lbl_boas_vindas_hint.setStyleSheet("color: #6b778c; font-size: 11px; margin-top: 6px;")
        lay_bv.addWidget(main_window.lbl_boas_vindas_hint)

        lay_bv.addStretch(1)

        main_window.label_boas_vindas = boas_vindas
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
        layout_lateral.setSpacing(0)
        layout_lateral.addWidget(main_window.list_series, stretch=1)

        main_window.dock_series.setWidget(container_lateral)
        main_window.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, main_window.dock_series)
        main_window.dock_series.visibilityChanged.connect(
            lambda vis: main_window.btn_expandir_dock.setVisible(not vis)
            if hasattr(main_window, "btn_expandir_dock")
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
        """Atualiza todos os rótulos, menus e tooltips em tempo real."""
        main_window.setWindowTitle(tr("app_title"))

        if hasattr(main_window, "dock_series"):
            main_window.dock_series.setWindowTitle(tr("lbl_series_dock"))
        if hasattr(main_window, "lbl_dock_titulo"):
            main_window.lbl_dock_titulo.setText(tr("lbl_series_dock"))
        if hasattr(main_window, "btn_recolher_dock"):
            main_window.btn_recolher_dock.setToolTip(tr("tip_recolher_painel"))
        if hasattr(main_window, "btn_expandir_dock"):
            main_window.btn_expandir_dock.setToolTip(tr("tip_expandir_painel"))

        if hasattr(main_window, "lbl_boas_vindas_sub") and main_window.lbl_boas_vindas_sub is not None:
            try:
                main_window.lbl_boas_vindas_sub.setText(tr("boas_vindas_subtitulo"))
            except RuntimeError:
                pass
        if hasattr(main_window, "btn_boas_vindas_abrir") and main_window.btn_boas_vindas_abrir is not None:
            try:
                main_window.btn_boas_vindas_abrir.setText(tr("btn_abrir"))
            except RuntimeError:
                pass
        if hasattr(main_window, "lbl_boas_vindas_hint") and main_window.lbl_boas_vindas_hint is not None:
            try:
                main_window.lbl_boas_vindas_hint.setText(tr("boas_vindas_atalho_hint"))
            except RuntimeError:
                pass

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

        if hasattr(main_window, "mouse_toolbar_group") and main_window.mouse_toolbar_group is not None:
            main_window.mouse_toolbar_group.retraduzir()
        if hasattr(main_window, "btn_reset_vista"):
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
        if hasattr(main_window, "action_diag_hw"):
            main_window.action_diag_hw.setText(tr("menu_diag_hw"))
        if hasattr(main_window, "menu_idioma"):
            main_window.menu_idioma.setTitle(tr("btn_idioma"))
        if hasattr(main_window, "menu_sobre"):
            main_window.menu_sobre.setTitle(tr("btn_sobre"))
            UIBuilder._popular_menu_sobre(main_window)

        if hasattr(main_window, "coordenador_exibicao") and hasattr(
            main_window.coordenador_exibicao, "barra_contextual"
        ):
            main_window.coordenador_exibicao.barra_contextual.retraduzir()
