# -*- coding: utf-8 -*-
"""
Construtor e retradutor da barra de ferramentas clínica principal do TatschViewer 2.0.
"""
from __future__ import annotations

from typing import Any

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QAction
from PyQt6.QtWidgets import QMenu, QToolBar, QToolButton

from ajuda import GerenciadorAjuda
from traducoes import tr
from ui.config_presets import PRESETS_CLINICOS, PRESETS_MR_CLINICOS
from ui.mouse_toolbar_group import MouseToolbarGroup
from ui.responsive_top_bar import (
    ICON_SIZE,
    ResponsiveTopBar,
    criar_icone_cd,
    criar_separador_barra,
    novo_botao_acao,
    novo_botao_menu,
)
from ui.toolbar_icons import obter_icone_toolbar


def popular_menu_sobre(main_window: Any) -> None:
    main_window.menu_sobre.clear()
    for label, topico in (
        (tr("sobre_intuito_lbl"), "Intuito do Programa"),
        (tr("sobre_autor_lbl"), "Sobre o Autor"),
        (tr("sobre_site_lbl"), "Site Oficial"),
        (tr("sobre_contato_lbl"), "Entre em Contato"),
    ):
        act = main_window.menu_sobre.addAction(label)
        act.triggered.connect(lambda _c=False, t=topico: GerenciadorAjuda.mostrar_sobre(t, main_window))


def atualizar_menu_presets_modalidade(main_window: Any, modalidade: str = "CT") -> None:
    """Adapta o menu `Janela ▾` para presets relativos de RM (MR) ou fixos em HU (CT)."""
    if not hasattr(main_window, "menu_presets") or main_window.menu_presets is None:
        return
    mod = "MR" if str(modalidade or "").strip().upper() == "MR" else "CT"
    main_window._modalidade_presets_ativa = mod
    menu = main_window.menu_presets
    menu.clear()
    main_window._preset_headers = {}

    if mod == "MR":
        hdr = menu.addAction(tr("preset_grupo_mr"))
        hdr.setEnabled(False)
        main_window._preset_headers["preset_grupo_mr"] = hdr
        for chave, dados in PRESETS_MR_CLINICOS.items():
            if chave == "customizado":
                menu.addSeparator()
                rotulo = f"{tr('preset_customizado')}..."
            else:
                atalho = f"[{dados['atalho']}] " if dados.get("atalho") else ""
                rotulo = f"{atalho}{tr(str(dados['tr_key']))}"
            act = menu.addAction(rotulo)
            act.triggered.connect(lambda _c=False, k=chave: main_window.gerenciador_ferramentas.on_preset_changed(k))
        return

    for idx_g, (grupo_id, chave_hdr) in enumerate(
        [("neuro", "preset_grupo_neuro"), ("corpo", "preset_grupo_corpo"), ("outros", "preset_grupo_outros")]
    ):
        if idx_g > 0:
            menu.addSeparator()
        hdr = menu.addAction(tr(chave_hdr))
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
            act = menu.addAction(rotulo)
            act.triggered.connect(
                lambda _c=False, k=chave_preset: main_window.gerenciador_ferramentas.on_preset_changed(k)
            )


def construir_toolbar(main_window: Any) -> None:
    """Constrói a `ResponsiveTopBar` com os grupos clínicos e container direito fixo."""
    main_window.toolbar = QToolBar("Barra de Ferramentas Principal", main_window)
    main_window.toolbar.setMovable(False)
    main_window.toolbar.setFloatable(False)
    main_window.toolbar.setIconSize(ICON_SIZE)
    main_window.toolbar.setContentsMargins(0, 0, 0, 0)
    main_window.addToolBar(main_window.toolbar)

    top_bar = ResponsiveTopBar(main_window.toolbar)
    main_window.top_bar_container = top_bar
    main_window.toolbar.addWidget(top_bar)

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

    # Grupo 1: Abrir (Pasta DICOM / CD-DVD / ZIP-NRRD)
    main_window.btn_abrir_menu = novo_botao_menu(
        top_bar.left_container, tr("btn_abrir_menu"), obter_icone_toolbar("open"), tr("tip_abrir")
    )
    main_window.menu_abrir = QMenu(main_window.btn_abrir_menu)

    main_window.action_abrir = QAction(obter_icone_toolbar("open"), tr("btn_abrir"), main_window)
    main_window.action_abrir.setStatusTip(tr("tip_abrir"))
    main_window.action_abrir.triggered.connect(main_window.abrir_pasta_dialog)

    main_window.action_carregar_cd = QAction(criar_icone_cd(), tr("btn_cd"), main_window)
    main_window.action_carregar_cd.setStatusTip(tr("tip_cd"))
    cd_handler = (
        main_window.gerenciador_cd.carregar_cd_dvd_dialog
        if hasattr(main_window, "gerenciador_cd")
        else main_window.carregar_cd_dvd_dialog
    )
    main_window.action_carregar_cd.triggered.connect(cd_handler)

    main_window.action_abrir_zip = QAction(tr("menu_abrir_zip"), main_window)
    main_window.action_abrir_zip.triggered.connect(main_window.abrir_zip_ou_volume_dialog)

    main_window.menu_abrir.addAction(main_window.action_abrir)
    main_window.menu_abrir.addAction(main_window.action_carregar_cd)
    main_window.menu_abrir.addSeparator()
    main_window.menu_abrir.addAction(main_window.action_abrir_zip)
    main_window.btn_abrir_menu.setMenu(main_window.menu_abrir)

    # Grupo 2: Layout Unificado + Sync Scroll
    main_window.btn_layout = novo_botao_menu(
        top_bar.left_container, tr("btn_layout_menu"), obter_icone_toolbar("layout"), tr("btn_layout")
    )
    main_window.menu_layout = QMenu(main_window.btn_layout)
    main_window._layout_actions = {}

    for chave_tr, modo in [("layout_1up", "1-up"), ("layout_3up", "3-up-1plus2"), ("layout_4up", "4-up"), ("layout_3d", "3d")]:
        act = main_window.menu_layout.addAction(tr(chave_tr))
        act.triggered.connect(lambda _c=False, m=modo: main_window.gerenciador_layouts.on_layout_selecionado(m))
        main_window._layout_actions[chave_tr] = act

    main_window.menu_layout.addSeparator()

    for chave_tr, modo in [("layout_1x2", "1x2"), ("layout_1x3", "1x3"), ("layout_2x2", "2x2"), ("layout_2x3", "2x3")]:
        act = main_window.menu_layout.addAction(tr(chave_tr))
        act.triggered.connect(lambda _c=False, m=modo: main_window.gerenciador_layouts.on_layout_selecionado(m))
        main_window._layout_actions[chave_tr] = act

    main_window.btn_layout.setMenu(main_window.menu_layout)

    main_window.btn_sync_scroll = novo_botao_acao(
        top_bar.left_container, tr("btn_sync_curto"), obter_icone_toolbar("sync"), f"{tr('btn_sync')} (S)", checkable=True
    )
    main_window.btn_sync_scroll.setObjectName("btn_sync_scroll")
    main_window.btn_sync_scroll.toggled.connect(main_window.gerenciador_layouts.on_sync_scroll_toggled)

    # Grupo 3: Presets (dinâmicos CT / RM) + Projeção MIP/MinIP/Avg
    main_window.btn_presets = novo_botao_menu(
        top_bar.left_container, tr("btn_presets_menu"), obter_icone_toolbar("presets"), f"{tr('btn_presets')} (1–6)"
    )
    main_window.menu_presets = QMenu(main_window.btn_presets)
    atualizar_menu_presets_modalidade(main_window, "CT")
    main_window.btn_presets.setMenu(main_window.menu_presets)
    if hasattr(main_window, "store") and hasattr(main_window.store, "active_series_changed"):
        main_window.store.active_series_changed.connect(
            lambda _sid: atualizar_menu_presets_modalidade(
                main_window, str(main_window.store.active_metadata.get("Modality", "CT") or "CT")
            )
        )

    main_window.btn_mip = novo_botao_menu(
        top_bar.left_container, tr("btn_mip_menu"), obter_icone_toolbar("mip"), f"{tr('btn_mip')} (M)"
    )
    main_window.menu_mip = QMenu(main_window.btn_mip)
    for modo in ("Normal", "MIP", "MinIP", "Average"):
        act = main_window.menu_mip.addAction(modo)
        act.triggered.connect(lambda _c=False, m=modo: main_window.gerenciador_ferramentas.on_projecao_changed(m))
    main_window.btn_mip.setMenu(main_window.menu_mip)

    # Grupo 4: Navegação por Mouse + Resetar Vista
    main_window.mouse_toolbar_group = MouseToolbarGroup(
        main_window.store,
        on_select_left_action=main_window.gerenciador_ferramentas.on_toolbar_left_action_selected,
        parent=top_bar.left_container,
    )

    main_window.btn_reset_vista = QToolButton(top_bar.left_container)
    main_window.btn_reset_vista.setObjectName("btn_reset_vista")
    main_window.btn_reset_vista.setIcon(obter_icone_toolbar("reset"))
    main_window.btn_reset_vista.setIconSize(ICON_SIZE)
    main_window.btn_reset_vista.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
    main_window.btn_reset_vista.setFixedSize(30, 28)
    main_window.btn_reset_vista.setToolTip(tr("tip_reset_vista"))
    main_window.btn_reset_vista.setCursor(Qt.CursorShape.PointingHandCursor)
    main_window.btn_reset_vista.clicked.connect(
        lambda: main_window.gerenciador_ferramentas.resetar_camera_ativo(reset_geral=False)
    )

    # Grupo 5: Ferramentas Clínicas (Mira, Reslice, Medir)
    main_window.btn_crosshair = novo_botao_acao(
        top_bar.left_container,
        tr("btn_crosshair_curto"),
        obter_icone_toolbar("crosshair"),
        f"{tr('btn_crosshair')} (C)",
        checkable=True,
    )
    main_window.btn_crosshair.setObjectName("btn_crosshair")
    main_window.btn_crosshair.toggled.connect(
        lambda checked: main_window.gerenciador_ferramentas.alternar_ferramenta_modal("Crosshair", checked)
    )

    main_window.btn_reslice = novo_botao_acao(
        top_bar.left_container, tr("btn_reslice_curto"), obter_icone_toolbar("reslice"), tr("btn_reslice"), checkable=True
    )
    main_window.btn_reslice.toggled.connect(
        lambda checked: main_window.gerenciador_ferramentas.alternar_ferramenta_modal("Reslice", checked)
    )

    main_window.btn_medir = novo_botao_menu(
        top_bar.left_container, tr("btn_medir"), obter_icone_toolbar("ruler"), f"{tr('btn_regua')} (L) / {tr('btn_elipse')} (E)"
    )
    main_window.btn_medir.setCheckable(True)
    main_window.menu_medir = QMenu(main_window.btn_medir)

    main_window.action_regua = QAction(obter_icone_toolbar("ruler"), f"{tr('btn_regua')}  (L)", main_window)
    main_window.action_regua.setCheckable(True)
    main_window.action_regua.toggled.connect(
        lambda checked: main_window.gerenciador_ferramentas.alternar_ferramenta_modal("Regua", checked)
    )

    main_window.action_elipse = QAction(obter_icone_toolbar("ellipse"), f"{tr('btn_elipse')}  (E)", main_window)
    main_window.action_elipse.setCheckable(True)
    main_window.action_elipse.toggled.connect(
        lambda checked: main_window.gerenciador_ferramentas.alternar_ferramenta_modal("Elipse", checked)
    )

    main_window.action_limpar_medidas = QAction(tr("menu_limpar_medidas"), main_window)
    main_window.action_limpar_medidas.triggered.connect(main_window.gerenciador_ferramentas.limpar_todas_medidas)

    main_window.menu_medir.addAction(main_window.action_regua)
    main_window.menu_medir.addAction(main_window.action_elipse)
    main_window.menu_medir.addSeparator()
    main_window.menu_medir.addAction(main_window.action_limpar_medidas)
    main_window.btn_medir.setMenu(main_window.menu_medir)

    main_window.btn_regua = main_window.action_regua
    main_window.btn_elipse = main_window.action_elipse

    # Grupo 6: 3D / Vascular
    main_window.btn_subtracao_ossea = novo_botao_menu(
        top_bar.left_container, tr("btn_vascular"), obter_icone_toolbar("vascular"), tr("btn_subtracao")
    )
    main_window.menu_subtracao = QMenu(main_window.btn_subtracao_ossea)

    main_window.action_subtracao_rapida = QAction(tr("subtracao_rapida"), main_window)
    main_window.action_subtracao_rapida.triggered.connect(main_window.gerenciador_processamento.iniciar_subtracao_rapida)

    main_window.action_subtracao_lenta = QAction(tr("subtracao_lenta"), main_window)
    main_window.action_subtracao_lenta.triggered.connect(main_window.gerenciador_processamento.iniciar_subtracao_lenta)

    main_window.action_disseccao_3d = QAction(obter_icone_toolbar("vascular"), tr("menu_disseccao_3d"), main_window)
    main_window.action_disseccao_3d.triggered.connect(main_window.gerenciador_ferramentas.disseccao.abrir_disseccao_3d)

    main_window.menu_subtracao.addAction(main_window.action_subtracao_rapida)
    main_window.menu_subtracao.addAction(main_window.action_subtracao_lenta)
    main_window.menu_subtracao.addSeparator()
    main_window.menu_subtracao.addAction(main_window.action_disseccao_3d)
    main_window.btn_subtracao_ossea.setMenu(main_window.menu_subtracao)

    main_window.action_caixa_recorte = QAction(tr("disseccao_caixa"), main_window)
    main_window.action_caixa_recorte.setCheckable(True)
    main_window.action_caixa_recorte.triggered.connect(
        main_window.gerenciador_ferramentas.disseccao.on_box_adjust_toggled
    )

    main_window.action_bisturi_desenhar = QAction(tr("bisturi_desenhar"), main_window)
    main_window.action_bisturi_desenhar.setCheckable(True)
    main_window.action_bisturi_desenhar.triggered.connect(
        main_window.gerenciador_ferramentas.disseccao.on_bisturi_toggled
    )

    # Container Direito FIXO: Anonimizar + Overflow `⋮`
    main_window.action_anonimizar = QAction(obter_icone_toolbar("anonymize"), tr("btn_anonimizar"), main_window)
    main_window.action_anonimizar.setStatusTip(tr("tip_anonimizar"))
    main_window.action_anonimizar.triggered.connect(main_window.iniciar_exportacao_anonimizada)

    main_window.btn_anonimizar = QToolButton(top_bar.right_container)
    main_window.btn_anonimizar.setObjectName("btn_anonimizar")
    main_window.btn_anonimizar.setDefaultAction(main_window.action_anonimizar)
    main_window.btn_anonimizar.setIconSize(ICON_SIZE)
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

    main_window.action_ajuda_unificada = main_window.menu_mais.addAction(tr("menu_ajuda_unificada"))
    main_window.action_ajuda_unificada.triggered.connect(lambda: main_window.mostrar_atalhos_clinicos(0))
    main_window.action_atalhos = main_window.action_ajuda_unificada

    main_window.action_diag_hw = main_window.menu_mais.addAction(tr("menu_diag_hw"))
    main_window.action_diag_hw.triggered.connect(main_window.mostrar_diagnostico_hardware)
    main_window.menu_mais.addSeparator()

    main_window.menu_idioma = QMenu(tr("btn_idioma"), main_window.menu_mais)
    main_window.menu_idioma.addAction("🇧🇷 Português").triggered.connect(lambda _c=False: main_window.alterar_idioma("pt"))
    main_window.menu_idioma.addAction("🇺🇸 English").triggered.connect(lambda _c=False: main_window.alterar_idioma("en"))
    main_window.menu_mais.addMenu(main_window.menu_idioma)

    main_window.menu_sobre = QMenu(tr("btn_sobre"), main_window.menu_mais)
    popular_menu_sobre(main_window)
    main_window.menu_mais.addMenu(main_window.menu_sobre)
    main_window.btn_mais.setMenu(main_window.menu_mais)

    left_lay = top_bar.left_layout
    for widget in (
        main_window.btn_expandir_dock,
        main_window.btn_abrir_menu,
        criar_separador_barra(top_bar.left_container),
        main_window.btn_layout,
        main_window.btn_sync_scroll,
        criar_separador_barra(top_bar.left_container),
        main_window.btn_presets,
        main_window.btn_mip,
        criar_separador_barra(top_bar.left_container),
        main_window.mouse_toolbar_group,
        main_window.btn_reset_vista,
        criar_separador_barra(top_bar.left_container),
        main_window.btn_crosshair,
        main_window.btn_reslice,
        main_window.btn_medir,
        criar_separador_barra(top_bar.left_container),
        main_window.btn_subtracao_ossea,
    ):
        left_lay.addWidget(widget)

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


def retraduzir_toolbar(main_window: Any) -> None:
    """Atualiza rótulos e tooltips da toolbar superior em tempo real."""
    for attr, txt_k, tip_k in (
        ("btn_abrir_menu", "btn_abrir_menu", "tip_abrir"),
        ("btn_layout", "btn_layout_menu", "btn_layout"),
        ("btn_reslice", "btn_reslice_curto", "btn_reslice"),
        ("btn_subtracao_ossea", "btn_vascular", "btn_subtracao"),
    ):
        w = getattr(main_window, attr, None)
        if w is not None:
            w.setText(tr(txt_k))
            w.setToolTip(tr(tip_k))

    for attr, txt_k, tip_fmt in (
        ("btn_sync_scroll", "btn_sync_curto", f"{tr('btn_sync')} (S)"),
        ("btn_presets", "btn_presets_menu", f"{tr('btn_presets')} (1–6)"),
        ("btn_mip", "btn_mip_menu", f"{tr('btn_mip')} (M)"),
        ("btn_crosshair", "btn_crosshair_curto", f"{tr('btn_crosshair')} (C)"),
        ("btn_medir", "btn_medir", f"{tr('btn_regua')} (L) / {tr('btn_elipse')} (E)"),
    ):
        w = getattr(main_window, attr, None)
        if w is not None:
            w.setText(tr(txt_k))
            w.setToolTip(tip_fmt)

    for attr, tip_k in (
        ("btn_expandir_dock", "tip_expandir_painel"),
        ("btn_reset_vista", "tip_reset_vista"),
        ("btn_anonimizar", "tip_anonimizar"),
        ("btn_mais", "tip_mais"),
    ):
        w = getattr(main_window, attr, None)
        if w is not None:
            w.setToolTip(tr(tip_k))

    for attr, txt_k, tip_k in (
        ("action_abrir", "btn_abrir", "tip_abrir"),
        ("action_carregar_cd", "btn_cd", "tip_cd"),
        ("action_anonimizar", "btn_anonimizar", "tip_anonimizar"),
    ):
        act = getattr(main_window, attr, None)
        if act is not None:
            act.setText(tr(txt_k))
            act.setStatusTip(tr(tip_k))

    for attr, txt in (
        ("action_abrir_zip", tr("menu_abrir_zip")),
        ("action_regua", f"{tr('btn_regua')}  (L)"),
        ("action_elipse", f"{tr('btn_elipse')}  (E)"),
        ("action_limpar_medidas", tr("menu_limpar_medidas")),
        ("action_subtracao_rapida", tr("subtracao_rapida")),
        ("action_subtracao_lenta", tr("subtracao_lenta")),
        ("action_disseccao_3d", tr("menu_disseccao_3d")),
        ("action_ajuda_unificada", tr("menu_ajuda_unificada")),
        ("action_diag_hw", tr("menu_diag_hw")),
    ):
        act = getattr(main_window, attr, None)
        if act is not None:
            act.setText(txt)

    for chave_tr, act in getattr(main_window, "_layout_actions", {}).items():
        act.setText(tr(chave_tr))

    atualizar_menu_presets_modalidade(main_window, getattr(main_window, "_modalidade_presets_ativa", "CT"))

    if hasattr(main_window, "mouse_toolbar_group") and main_window.mouse_toolbar_group is not None:
        main_window.mouse_toolbar_group.retraduzir()
    if hasattr(main_window, "menu_idioma"):
        main_window.menu_idioma.setTitle(tr("btn_idioma"))
    if hasattr(main_window, "menu_sobre"):
        main_window.menu_sobre.setTitle(tr("btn_sobre"))
        popular_menu_sobre(main_window)
