# -*- coding: utf-8 -*-
"""
Diálogos clínicos reutilizáveis da camada `ui/`:
- Ajuda Unificada (Atalhos Clínicos + Guia das Ferramentas)
- Diagnóstico de Hardware & Desempenho (GPU/OpenGL + Cache RAM + RenderScheduler +
  aba Telemetria de Carregamento Zero-PHI com destaque de gargalos e cópia em 1 clique)
- Seletor de Fases para Subtração Óssea Lenta (DSA Registration)
- Confirmação de Exportação Anonimizada (DICOM PS3.15)
"""
from __future__ import annotations

import html as html_lib
import sys
from typing import Any, Callable, Dict, List, Optional, Tuple

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtWidgets import (
    QApplication,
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

from core.load_profiler import LoadProfiler, LoadTrace, get_load_profiler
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


def _renderizar_tabela_trace_html(trc: LoadTrace) -> str:
    total = trc.effective_total_ms()
    denom = total if total > 1e-6 else 1.0
    gargalo = trc.bottleneck_stage()

    resumo_itens: List[str] = []
    if trc.kind == "scan":
        if "files_count" in trc.meta:
            resumo_itens.append(f"<b>Arquivos:</b> {trc.meta['files_count']}")
        if "series_count" in trc.meta:
            resumo_itens.append(f"<b>Séries:</b> {trc.meta['series_count']}")
        if "workers" in trc.meta:
            resumo_itens.append(f"<b>Workers:</b> {trc.meta['workers']}")
        if trc.meta.get("index_cache_hit"):
            resumo_itens.append("<b>Cache Índice:</b> HIT")
    else:
        if trc.meta.get("cache_status"):
            resumo_itens.append(f"<b>Cache:</b> {html_lib.escape(str(trc.meta['cache_status']))}")
        if trc.meta.get("decode_path"):
            resumo_itens.append(f"<b>Decode:</b> <code>{html_lib.escape(str(trc.meta['decode_path']))}</code>")
        if trc.meta.get("transfer_syntax_name"):
            resumo_itens.append(f"<b>TSUID:</b> {html_lib.escape(str(trc.meta['transfer_syntax_name']))}")
        if trc.meta.get("mb_per_sec") is not None:
            resumo_itens.append(f"<b>Taxa:</b> {float(trc.meta['mb_per_sec']):.1f} MB/s")
        bg = trc.meta.get("background_overlap") or tuple(sorted(trc.background_overlap))
        bg_txt = html_lib.escape(", ".join(bg)) if bg else "nenhum"
        resumo_itens.append(f"<b>Overlap BG:</b> {bg_txt}")

    linhas_rows: List[str] = []
    for st in trc.ordered_stages():
        pct = min(100.0, (st.duration_ms / denom) * 100.0)
        is_top = gargalo is not None and st.name == gargalo.name and st.duration_ms > 0.0
        row_style = (
            "background-color:rgba(245, 158, 11, 0.22); color:#fde68a; font-weight:700;"
            if is_top
            else "border-bottom:1px solid #1f2735;"
        )
        badge = " <span style='color:#fbbf24;'>◀ GARGALO</span>" if is_top else ""
        det = html_lib.escape(st.detail)
        linhas_rows.append(
            f"<tr style='{row_style}'>"
            f"<td style='padding:4px 6px;'><code>{html_lib.escape(st.name)}</code></td>"
            f"<td align='right' style='padding:4px 6px;'>{st.duration_ms:.1f} ms</td>"
            f"<td align='right' style='padding:4px 6px;'>{pct:.1f}%</td>"
            f"<td style='padding:4px 6px;'>{det}{badge}</td>"
            "</tr>"
        )

    titulo = html_lib.escape(f"[{trc.timestamp_str}] {trc.label}")
    resumo_html = (
        f"<div style='color:#9fb3c8; font-size:11px; margin:2px 0 6px 0;'>{' · '.join(resumo_itens)}</div>"
        if resumo_itens
        else ""
    )
    return (
        "<div style='margin-bottom:14px; padding:8px 10px; background-color:#121720; "
        "border:1px solid #263143; border-radius:6px;'>"
        f"<div style='color:#7dd3fc; font-weight:700; font-size:12px;'>{titulo} — "
        f"<span style='color:#ffffff;'>Total: {total:.1f} ms</span></div>"
        f"{resumo_html}"
        "<table width='100%' cellspacing='0' cellpadding='3' style='border-collapse:collapse; font-size:11px;'>"
        "<tr style='background-color:#1a2230; color:#cbd5e1;'>"
        "<th align='left' style='padding:4px 6px;'>Etapa</th>"
        "<th align='right' style='padding:4px 6px;'>Tempo</th>"
        "<th align='right' style='padding:4px 6px;'>% Total</th>"
        "<th align='left' style='padding:4px 6px;'>Detalhes</th>"
        "</tr>"
        + "".join(linhas_rows)
        + "</table></div>"
    )


def _construir_html_telemetria(profiler: LoadProfiler) -> str:
    scans = profiler.get_scan_traces()
    series = profiler.get_series_traces()
    if not scans and not series:
        return (
            "<h3 style='color:#00a8ff; margin-bottom:6px;'>Telemetria de Carregamento (Sem PHI)</h3>"
            "<p style='color:#9aa6b8;'>Nenhum scan de pasta ou carregamento de série registrado nesta sessão.<br/>"
            "Abra uma pasta DICOM e reabra este diagnóstico para inspecionar o tempo exato por etapa "
            "e identificar o gargalo principal.</p>"
        )

    partes: List[str] = [
        "<h3 style='color:#00a8ff; margin-bottom:6px;'>Telemetria de Carregamento — Gargalos Reais (Sem PHI)</h3>"
    ]
    if scans:
        partes.append("<h4 style='color:#e2e8f0; margin:8px 0 6px 0;'>Último Scan de Pasta</h4>")
        partes.append(_renderizar_tabela_trace_html(scans[-1]))
    if series:
        partes.append(
            f"<h4 style='color:#e2e8f0; margin:10px 0 6px 0;'>Últimas Séries Carregadas ({len(series)})</h4>"
        )
        for trc in reversed(series):
            partes.append(_renderizar_tabela_trace_html(trc))
    return "".join(partes)


def construir_diagnostico_hardware_dialog(
    parent: Optional[QWidget],
    prof: Any,
    hybrid: Any,
    cache_stats: Any,
    sched_stats: Any,
    on_abrir_config_grafica: Optional[Callable[[], Any]] = None,
    load_profiler: Optional[LoadProfiler] = None,
) -> QDialog:
    """Constrói diálogo com abas de Hardware/GPU e Telemetria de Carregamento (Zero-PHI)."""
    profiler = load_profiler if load_profiler is not None else get_load_profiler()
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

    html_hw = (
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
    dialog_any: Any = dialog
    dialog.setWindowTitle(tr("lbl_diag_hw_titulo"))
    dialog.resize(760, 520)
    dialog.setStyleSheet(QSS_DIALOGO_CLINICO)
    aplicar_barra_titulo_escura_windows(dialog)
    layout = QVBoxLayout(dialog)

    tabs = QTabWidget(dialog)
    dialog_any.tabs = tabs

    # Aba 1: Hardware & GPU
    tab_hw = QWidget(tabs)
    lay_hw = QVBoxLayout(tab_hw)
    lbl = QLabel(html_hw, tab_hw)
    lbl.setWordWrap(True)
    lbl.setTextFormat(Qt.TextFormat.RichText)
    lay_hw.addWidget(lbl, 1)
    tabs.addTab(tab_hw, tr("tab_diag_hw"))

    # Aba 2: Telemetria de Carregamento (Gargalos)
    tab_tel = QWidget(tabs)
    tab_tel.setObjectName("tab_telemetria_carregamento")
    lay_tel = QVBoxLayout(tab_tel)
    visor_tel = QTextBrowser(tab_tel)
    visor_tel.setStyleSheet("background-color:#0e1218; color:#e4e8ef; border:1px solid #2b3342; padding:8px;")
    visor_tel.setHtml(_construir_html_telemetria(profiler))
    lay_tel.addWidget(visor_tel, 1)
    dialog_any.visor_telemetria = visor_tel
    tabs.addTab(tab_tel, tr("tab_diag_telemetria"))

    layout.addWidget(tabs, 1)

    rodape = QHBoxLayout()
    btn_copiar = QPushButton(tr("btn_copiar_relatorio_telemetria"), dialog)
    btn_copiar.setObjectName("btn_copiar_relatorio_telemetria")

    def _copiar_relatorio() -> None:
        texto = profiler.format_report_text()
        dialog_any.relatorio_texto_plano = texto
        cb = QApplication.clipboard()
        if cb is not None:
            cb.setText(texto)
        btn_copiar.setText(tr("btn_relatorio_copiado"))

        def _restaurar_lbl() -> None:
            try:
                btn_copiar.setText(tr("btn_copiar_relatorio_telemetria"))
            except RuntimeError:
                pass

        QTimer.singleShot(1800, _restaurar_lbl)

    btn_copiar.clicked.connect(_copiar_relatorio)
    dialog_any.btn_copiar_relatorio = btn_copiar
    dialog_any.relatorio_texto_plano = profiler.format_report_text()
    rodape.addWidget(btn_copiar)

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
    return dialog


def mostrar_diagnostico_hardware_dialog(
    parent: Optional[QWidget],
    prof: Any,
    hybrid: Any,
    cache_stats: Any,
    sched_stats: Any,
    on_abrir_config_grafica: Optional[Callable[[], Any]] = None,
    load_profiler: Optional[LoadProfiler] = None,
) -> None:
    """Exibe relatório de GPU/OpenGL, alerta NVIDIA Optimus, cache RAM, RenderScheduler e Telemetria."""
    dialog = construir_diagnostico_hardware_dialog(
        parent,
        prof=prof,
        hybrid=hybrid,
        cache_stats=cache_stats,
        sched_stats=sched_stats,
        on_abrir_config_grafica=on_abrir_config_grafica,
        load_profiler=load_profiler,
    )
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
