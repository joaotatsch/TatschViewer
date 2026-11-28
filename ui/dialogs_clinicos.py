# -*- coding: utf-8 -*-
"""
Diálogos clínicos reutilizáveis da camada `ui/`:
- Ajuda Unificada (Atalhos Clínicos + Guia das Ferramentas)
- Diagnóstico de Hardware & Desempenho (GPU/OpenGL + Cache RAM + RenderScheduler)
- Seletor de Fases para Subtração Óssea Lenta (DSA Registration)
- Confirmação de Exportação Anonimizada (DICOM PS3.15)
"""
from __future__ import annotations

import sys
from typing import Any, Callable, Dict, List, Optional, Tuple

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QTabWidget,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from traducoes import tr
from ui.textos_e_estilos import QSS_DIALOGO_CLINICO, aplicar_barra_titulo_escura_windows


def mostrar_ajuda_unificada_dialog(
    parent: Optional[QWidget],
    aba_inicial: int = 0,
    on_abrir_config_mouse: Optional[Callable[[], None]] = None,
) -> None:
    """Exibe diálogo unificado com abas de Atalhos Clínicos (?) e Guia das Ferramentas."""
    dialog = QDialog(parent)
    dialog.setWindowTitle(tr("menu_ajuda_unificada"))
    dialog.resize(740, 540)
    dialog.setStyleSheet(QSS_DIALOGO_CLINICO)
    aplicar_barra_titulo_escura_windows(dialog)

    layout = QVBoxLayout(dialog)
    tabs = QTabWidget(dialog)

    # Aba 1: Atalhos Clínicos (?)
    tab_atalhos = QWidget(tabs)
    lay_at = QVBoxLayout(tab_atalhos)
    scroll_at = QScrollArea(tab_atalhos)
    scroll_at.setWidgetResizable(True)
    lbl_at = QLabel(tr("html_atalhos_clinicos"))
    lbl_at.setWordWrap(True)
    lbl_at.setTextFormat(Qt.TextFormat.RichText)
    lbl_at.setContentsMargins(10, 8, 10, 8)
    scroll_at.setWidget(lbl_at)
    lay_at.addWidget(scroll_at)
    tabs.addTab(tab_atalhos, tr("tab_atalhos"))

    # Aba 2: Guia das Ferramentas
    tab_guia = QWidget(tabs)
    lay_gu = QHBoxLayout(tab_guia)
    lista_topicos = QListWidget(tab_guia)
    lista_topicos.setFixedWidth(215)
    visor_topico = QTextBrowser(tab_guia)
    visor_topico.setStyleSheet("background-color:#11151b; color:#e4e8ef; border:1px solid #2b3342; padding:8px;")

    topicos = [
        (tr("ajuda_abrir_lbl"), tr("ajuda_abrir_val")),
        (tr("ajuda_anonimizador_lbl"), tr("ajuda_anonimizador_val")),
        (tr("ajuda_multitelas_lbl"), tr("ajuda_multitelas_val")),
        (tr("ajuda_sync_lbl"), tr("ajuda_sync_val")),
        (tr("ajuda_janela_lbl"), tr("ajuda_janela_val")),
        (tr("ajuda_mip_lbl"), tr("ajuda_mip_val")),
        (tr("ajuda_reslice_lbl"), tr("ajuda_reslice_val")),
        (tr("ajuda_crosshair_lbl"), tr("ajuda_crosshair_val")),
        (tr("ajuda_regua_lbl"), tr("ajuda_regua_val")),
        (tr("ajuda_elipse_lbl"), tr("ajuda_elipse_val")),
        (tr("ajuda_subtracao_rapida_lbl"), tr("ajuda_subtracao_rapida_val")),
        (tr("ajuda_subtracao_lenta_lbl"), tr("ajuda_subtracao_lenta_val")),
        (tr("ajuda_disseccao_cubo_lbl"), tr("ajuda_disseccao_cubo_val")),
        (tr("ajuda_disseccao_bisturi_lbl"), tr("ajuda_disseccao_bisturi_val")),
    ]
    for titulo, _desc in topicos:
        lista_topicos.addItem(titulo)

    def _mostrar_topico(row: int) -> None:
        if 0 <= row < len(topicos):
            t_lbl, t_val = topicos[row]
            visor_topico.setHtml(f"<h3 style='color:#00a8ff;'>{t_lbl}</h3><p style='line-height:1.55;'>{t_val}</p>")

    lista_topicos.currentRowChanged.connect(_mostrar_topico)
    lista_topicos.setCurrentRow(0)
    lay_gu.addWidget(lista_topicos)
    lay_gu.addWidget(visor_topico, 1)
    tabs.addTab(tab_guia, tr("tab_guia_ferramentas"))

    if 0 <= aba_inicial < tabs.count():
        tabs.setCurrentIndex(aba_inicial)
    layout.addWidget(tabs, 1)

    rodape = QHBoxLayout()
    if on_abrir_config_mouse is not None:
        cb_mouse = on_abrir_config_mouse

        def _abrir_mouse() -> None:
            dialog.accept()
            cb_mouse()

        btn_mouse = QPushButton(tr("menu_config_mouse"), dialog)
        btn_mouse.clicked.connect(_abrir_mouse)
        rodape.addWidget(btn_mouse)
    rodape.addStretch(1)

    button_box = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok)
    button_box.accepted.connect(dialog.accept)
    rodape.addWidget(button_box)
    layout.addLayout(rodape)
    dialog.exec()


def mostrar_diagnostico_hardware_dialog(
    parent: Optional[QWidget],
    prof: Any,
    hybrid: Any,
    cache_stats: Any,
    sched_stats: Any,
    on_abrir_config_grafica: Optional[Callable[[], Any]] = None,
) -> None:
    """Exibe relatório de GPU/OpenGL, alerta NVIDIA Optimus, cache RAM e RenderScheduler."""
    used_mb = cache_stats.used_bytes / (1024 * 1024)
    max_mb = cache_stats.max_bytes / (1024 * 1024)
    sys_free_gb = cache_stats.system_available_bytes / (1024 * 1024 * 1024)
    cache_detalhe = (
        f"{used_mb:.1f} MB / {max_mb:.0f} MB ({cache_stats.entries} série(s), {cache_stats.pinned_count} pinada(s))"
        if cache_stats.entries > 0
        else f"0.0 MB / {max_mb:.0f} MB (nenhuma série em RAM)"
    )
    gpus_str = " · ".join(hybrid.system_gpus) if hybrid.system_gpus else prof.gl_renderer

    aviso_optimus_html = ""
    if hybrid.is_hybrid_suboptimal:
        aviso_optimus_html = (
            "<div style='margin-top:10px; padding:10px 12px; background-color:rgba(245, 158, 11, 0.14); "
            "border:1px solid #f59e0b; border-radius:6px; color:#fde68a; font-size:12px;'>"
            f"<b>⚠️ Gráficos Híbridos (NVIDIA Optimus / Switchable):</b> GPU dedicada <b>{hybrid.recommended_gpu}</b> "
            "detectada no sistema, mas o contexto OpenGL está rodando na GPU integrada.<br/>"
            "Para máximo desempenho em reconstrução 3D e volume rendering, abra as "
            "<b>Configurações Gráficas do Windows</b> e defina <code>TatschViewer.exe</code> como "
            "<b>Alto Desempenho</b>."
            "</div>"
        )

    html = (
        "<h3 style='color:#00a8ff; margin-bottom:6px;'>Diagnóstico de Hardware &amp; Desempenho</h3>"
        "<table width='100%' cellpadding='5' style='border-collapse:collapse; font-size:12px;'>"
        f"<tr><td><b>Perfil Ativo (Tier):</b></td><td><b>{prof.tier.value}</b></td></tr>"
        f"<tr><td><b>GPU Ativa (OpenGL):</b></td><td>{prof.gl_renderer}</td></tr>"
        f"<tr><td><b>GPUs Detectadas no Sistema:</b></td><td>{gpus_str}</td></tr>"
        f"<tr><td><b>Vendor / Versão OpenGL:</b></td><td>{prof.gl_vendor} ({prof.gl_version})</td></tr>"
        f"<tr><td><b>Direct Rendering:</b></td><td>{'Sim' if prof.is_direct else 'Não (Software Fallback)'}</td></tr>"
        f"<tr><td><b>3D SampleDistance / FXAA / AAFrames:</b></td><td>{prof.sample_distance} · FXAA={'On' if prof.use_fxaa else 'Off'} · AAFrames={prof.aa_frames}</td></tr>"
        "<tr><td colspan='2'><hr style='border:1px solid #2b3342;'/></td></tr>"
        f"<tr><td><b>MemoryBudgetCache (RAM):</b></td><td>{cache_detalhe}</td></tr>"
        f"<tr><td><b>RAM Livre no Sistema:</b></td><td>{sys_free_gb:.2f} GB</td></tr>"
        f"<tr><td><b>RenderScheduler (60 Hz):</b></td><td>{sched_stats.requests} req · {sched_stats.renders_executed} renders · {sched_stats.coalesced_saves} coalescidos</td></tr>"
        "</table>"
        + aviso_optimus_html
    )

    dialog = QDialog(parent)
    dialog.setWindowTitle(tr("lbl_diag_hw_titulo"))
    dialog.resize(620, 440 if hybrid.is_hybrid_suboptimal else 370)
    dialog.setStyleSheet(QSS_DIALOGO_CLINICO)
    aplicar_barra_titulo_escura_windows(dialog)
    layout = QVBoxLayout(dialog)
    lbl = QLabel(html)
    lbl.setWordWrap(True)
    lbl.setTextFormat(Qt.TextFormat.RichText)
    layout.addWidget(lbl, 1)

    rodape = QHBoxLayout()
    if hybrid.is_hybrid_suboptimal and sys.platform == "win32" and on_abrir_config_grafica is not None:
        btn_gfx = QPushButton(tr("btn_abrir_config_grafica_win"), dialog)
        btn_gfx.setStyleSheet(
            "QPushButton { background-color: #b45309; color: #ffffff; border: 1px solid #f59e0b; "
            "border-radius: 5px; padding: 6px 12px; font-weight: 700; }"
            "QPushButton:hover { background-color: #d97706; }"
        )
        btn_gfx.clicked.connect(on_abrir_config_grafica)
        rodape.addWidget(btn_gfx)
    rodape.addStretch(1)
    btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok)
    btns.accepted.connect(dialog.accept)
    rodape.addWidget(btns)
    layout.addLayout(rodape)
    dialog.exec()


def selecionar_fases_dsa_dialog(
    parent: Optional[QWidget],
    series_carregadas: List[Dict[str, Any]],
) -> Optional[Tuple[Dict[str, Any], Dict[str, Any]]]:
    """Solicita ao usuário o par (Fase Angio-TC, Fase Pré-Contraste) para Subtração Óssea Lenta."""
    dialog = QDialog(parent)
    dialog.setWindowTitle("Subtração Óssea Lenta (Registration)")
    dialog.setMinimumWidth(400)
    dialog.setStyleSheet(QSS_DIALOGO_CLINICO)
    aplicar_barra_titulo_escura_windows(dialog)
    layout = QVBoxLayout(dialog)

    layout.addWidget(QLabel("Selecione a Fase Angio-TC (Com Contraste):"))
    combo_angio = QComboBox(dialog)
    layout.addWidget(combo_angio)

    layout.addWidget(QLabel("Selecione a Fase Pré-Contraste (Sem Contraste):"))
    combo_sem_contraste = QComboBox(dialog)
    layout.addWidget(combo_sem_contraste)

    for s in series_carregadas:
        s_id = s.get("SeriesID")
        dir_serie = s.get("Directory")
        num_slices = len(s.get("Files", []))
        desc_serie = s.get("Description", "Desconhecida")
        num_serie = s.get("Number", "N/A")

        texto_item = f"Série {num_serie}: {desc_serie} ({num_slices} fatias)"
        dados_serie: Dict[str, Any] = {
            "id": s_id,
            "dir": dir_serie,
            "files": s.get("Files", []),
            "modality": s.get("Modality", ""),
            "frame_uid": s.get("FrameOfReferenceUID", ""),
        }
        combo_angio.addItem(texto_item, userData=dados_serie)
        combo_sem_contraste.addItem(texto_item, userData=dados_serie)

    btn_box = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
    btn_box.accepted.connect(dialog.accept)
    btn_box.rejected.connect(dialog.reject)
    layout.addWidget(btn_box)

    if dialog.exec() != QDialog.DialogCode.Accepted:
        return None
    return combo_angio.currentData(), combo_sem_contraste.currentData()


def confirmar_exportacao_anonimizada_dialog(parent: Optional[QWidget]) -> Optional[Tuple[bool, bool]]:
    """
    Exibe confirmação de exportação DICOM PS3.15 e retorna `(exportar_todas, preservar_uids)`
    ou `None` se o usuário cancelar.
    """
    msg_box = QMessageBox(parent)
    msg_box.setWindowTitle("Exportar Séries Anonimizadas (DICOM PS3.15)")
    msg_box.setText("Deseja anonimizar apenas a série ativa ou TODAS as séries deste diretório?")
    msg_box.setIcon(QMessageBox.Icon.Question)
    chk_preservar_uids = QCheckBox("Preservar UIDs originais (padrão desmarcado: regenerar UIDs PS3.15)")
    chk_preservar_uids.setChecked(False)
    msg_box.setCheckBox(chk_preservar_uids)
    msg_box.addButton("Apenas Série Ativa", QMessageBox.ButtonRole.ActionRole)
    btn_todas = msg_box.addButton("Todas as Séries", QMessageBox.ButtonRole.ActionRole)
    btn_cancelar = msg_box.addButton("Cancelar", QMessageBox.ButtonRole.RejectRole)
    msg_box.exec()

    escolha = msg_box.clickedButton()
    if escolha == btn_cancelar or escolha is None:
        return None
    return (escolha == btn_todas), chk_preservar_uids.isChecked()
