# -*- coding: utf-8 -*-
import sys
import os
import ctypes
import atexit
import traceback
from typing import Any, Dict, List, Optional
from PyQt6.QtWidgets import (
    QMainWindow, QApplication, QMessageBox, QFileDialog, QInputDialog,
    QProgressDialog, QDialog, QVBoxLayout, QLabel, QDialogButtonBox,
    QListWidgetItem, QCheckBox,
)
from PyQt6.QtCore import Qt

from traducoes import tr
import traducoes
from ui.main_window_builder import UIBuilder
from core.thread_manager import ThreadManager
from core.task_runner import TaskRunner
from core.memory_cache import MemoryBudgetCache
from core.render_scheduler import RenderScheduler
from core.viewer_store import ViewerStore
from core.vtk_bootstrap import bootstrap_vtk_factories
from controladores.gerenciador_eventos_arquivos import GerenciadorEventosArquivos
from controladores.gerenciador_processamento import GerenciadorProcessamento
from controladores.gerenciador_ferramentas import GerenciadorFerramentas
from controladores.gerenciador_layouts import GerenciadorLayouts
from controladores.gerenciador_eventos_teclado import FiltroTeclado
from controladores.utils_disco import remover_diretorio_seguro
from carregamento.threads_copia_cd import ThreadCopiarCD
from core.session_cache import cleanup_current_session_cache, cleanup_orphan_session_caches
from core.utils_profiling import profiler_time

class MainWindow(QMainWindow):
    """
    Controlador Principal e Orquestrador de Alto Nível do TatschViewer.
    Após a refatoração, esta classe delega as responsabilidades de UI,
    processamento, eventos e gerenciamento de layout para controladores especializados.
    """
    @profiler_time
    def __init__(self):
        super().__init__()
        bootstrap_vtk_factories()
        try:
            import pyi_splash
            if pyi_splash.is_alive():
                pyi_splash.update_text('Carregando Interface...')
                pyi_splash.close()
        except (ImportError, RuntimeError):
            pass

        self.setWindowTitle("TatschViewer - Visualizador DICOM Avançado")
        self.resize(1200, 800)
        self.setAcceptDrops(True)

        # Inicializa store central (carregando mapeamento de mouse salvo) e gerenciadores com injeção explícita
        from core.navigation_bindings import load_navigation_config

        self.store = ViewerStore(self, navigation_config=load_navigation_config())
        self.store.status_message_changed.connect(self.on_status_mensagem)
        self.render_scheduler = RenderScheduler(interval_ms=16, parent=self)
        self.thread_manager = ThreadManager(self)
        self.task_runner = TaskRunner(self)
        self.gerenciador_arquivos = GerenciadorEventosArquivos(self, store=self.store)
        self.gerenciador_processamento = GerenciadorProcessamento(self, store=self.store)
        self.gerenciador_ferramentas = GerenciadorFerramentas(self, store=self.store)
        self.gerenciador_layouts = GerenciadorLayouts(self, store=self.store)

        # Referências a instâncias de volume e cache
        self.active_quadrante = None
        self.filtro_teclado = FiltroTeclado(self, store=self.store)
        app = QApplication.instance()
        if app:
            app.installEventFilter(self.filtro_teclado)
        else:
            self.installEventFilter(self.filtro_teclado)
        
        self.diretorio_ativo = ""
        self.series_carregadas = []
        self._sitk_img_ref = None
        self._np_view_ref = None
        self.vtk_image_ativa = None
        self._prop_dicom_ref = None
        self.modo_projecao_atual = "Normal"
        self.ultima_espessura_mip: int = 20
        self.overlays_visiveis: bool = True
        self.modo_interacao_esquerdo: str = "W"
        self.coordenador_navegacao = None
        self.memory_cache = MemoryBudgetCache()
        self.cache_series: Any = self.memory_cache
        self.buffers_vivos: Dict[str, Any] = {}
        self.diretorios_temporarios_cd: List[str] = []
        self.thread_copia_cd: Optional[ThreadCopiarCD] = None
        self.progresso_cd_dialog: Optional[QProgressDialog] = None
        self.progresso_dialog: Optional[QProgressDialog] = None
        self.list_series: Any = None
        cleanup_orphan_session_caches()
        atexit.register(self.limpar_diretorios_temporarios_cd)
        atexit.register(cleanup_current_session_cache)

        # Constrói a interface delegando ao UIBuilder
        UIBuilder.setup_ui(self)
        self.conectar_sinais_arquivos()

    def alterar_idioma(self, idioma: str) -> None:
        traducoes._tradutor_global.definir_idioma(idioma)
        UIBuilder.retraduzir_ui(self)
        self.on_status_mensagem(tr("msg_idioma_aplicado"))

    def limpar_diretorios_temporarios_cd(self) -> None:
        for temp_dir in list(getattr(self, "diretorios_temporarios_cd", [])):
            remover_diretorio_seguro(temp_dir)
        if hasattr(self, "diretorios_temporarios_cd"):
            self.diretorios_temporarios_cd.clear()

    def closeEvent(self, event):
        if hasattr(self, "render_scheduler") and self.render_scheduler is not None:
            self.render_scheduler.cancel_all()
        coord = getattr(self, "coordenador_navegacao", None)
        if coord is not None and getattr(coord, "render_scheduler", None) is not None:
            coord.render_scheduler.cancel_all()
        t_cd = getattr(self, "thread_copia_cd", None)
        if t_cd is not None and t_cd.isRunning():
            t_cd.cancelar()
        if hasattr(self, "task_runner") and self.task_runner is not None:
            self.task_runner.shutdown(timeout_ms=3000)
        self.thread_manager.close_all()
        self.limpar_diretorios_temporarios_cd()
        cleanup_current_session_cache()
        event.accept()

    def conectar_sinais_arquivos(self):
        self.gerenciador_arquivos.sinal_progresso_escanear.connect(self.on_progresso_escanear)
        self.gerenciador_arquivos.sinal_progresso_exportar.connect(self.on_progresso_exportar)
        self.gerenciador_arquivos.sinal_status_mensagem.connect(self.on_status_mensagem)
        self.gerenciador_arquivos.sinal_erro.connect(self.on_erro)
        self.gerenciador_arquivos.sinal_fim_progresso.connect(self.on_fim_progresso)
        self.gerenciador_arquivos.sinal_cursor_espera.connect(self.on_cursor_espera)

    def on_progresso_escanear(self, atual, total):
        if not hasattr(self, 'progresso_dialog') or self.progresso_dialog is None:
            dlg = QProgressDialog("Analisando cabeçalhos DICOM...", "Cancelar", 0, max(1, total), self)
            dlg.setWindowTitle("Escaneando Pasta")
            dlg.setWindowModality(Qt.WindowModality.WindowModal)
            dlg.setAutoClose(False)
            dlg.setAutoReset(False)
            dlg.canceled.connect(self.gerenciador_arquivos.cancelar_operacao_atual)
            dlg.show()
            self.progresso_dialog = dlg

        dlg = self.progresso_dialog
        if dlg is None:
            return
        dlg.setMaximum(max(1, total))
        dlg.setValue(atual)

    def on_progresso_exportar(self, atual, total):
        if not hasattr(self, 'progresso_dialog') or self.progresso_dialog is None:
            dlg = QProgressDialog("Lendo e anonimizando do disco...", "Cancelar", 0, max(1, total), self)
            dlg.setWindowTitle("Processando")
            dlg.setWindowModality(Qt.WindowModality.WindowModal)
            dlg.setAutoClose(False)
            dlg.setAutoReset(False)
            dlg.canceled.connect(self.gerenciador_arquivos.cancelar_operacao_atual)
            dlg.show()
            self.progresso_dialog = dlg

        dlg = self.progresso_dialog
        if dlg is None:
            return
        dlg.setMaximum(max(1, total))
        dlg.setValue(atual)

    def on_fim_progresso(self):
        dlg = getattr(self, 'progresso_dialog', None)
        if dlg is not None:
            try:
                dlg.canceled.disconnect()
            except Exception:
                pass
            dlg.close()
            self.progresso_dialog = None

    def on_status_mensagem(self, msg: str) -> None:
        self._ultima_mensagem_status = str(msg or "")

    def on_erro(self, titulo, msg):
        QMessageBox.warning(self, titulo, msg)

    def on_cursor_espera(self, espera):
        if espera:
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        else:
            QApplication.restoreOverrideCursor()

    def showEvent(self, event: Any) -> None:
        super().showEvent(event)
        from PyQt6.QtCore import QTimer
        from ui.textos_e_estilos import aplicar_barra_titulo_escura_windows

        aplicar_barra_titulo_escura_windows(self)
        top_bar = getattr(self, "top_bar_container", None)
        if top_bar is not None and hasattr(top_bar, "atualizar_densidade"):
            top_bar.atualizar_densidade(self.width())
        if not getattr(self, "_hw_probe_agendado", False):
            self._hw_probe_agendado = True
            QTimer.singleShot(120, self._sondar_hardware_pos_show)

    def _sondar_hardware_pos_show(self) -> None:
        if self.isHidden():
            return
        try:
            self._sondar_hardware_ativo()
        except Exception:
            pass

    def resizeEvent(self, event: Any) -> None:
        super().resizeEvent(event)
        top_bar = getattr(self, "top_bar_container", None)
        if top_bar is not None and hasattr(top_bar, "atualizar_densidade"):
            top_bar.atualizar_densidade(self.width())

    def mostrar_ajuda_unificada(self, aba_inicial: int = 0) -> None:
        from PyQt6.QtWidgets import (
            QHBoxLayout,
            QListWidget,
            QPushButton,
            QScrollArea,
            QTabWidget,
            QTextBrowser,
            QWidget,
        )
        from ui.textos_e_estilos import QSS_DIALOGO_CLINICO, aplicar_barra_titulo_escura_windows

        dialog = QDialog(self)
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
        btn_mouse = QPushButton(tr("menu_config_mouse"), dialog)
        btn_mouse.clicked.connect(lambda: (dialog.accept(), self.mostrar_configuracao_navegacao()))
        rodape.addWidget(btn_mouse)
        rodape.addStretch(1)

        button_box = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok)
        button_box.accepted.connect(dialog.accept)
        rodape.addWidget(button_box)
        layout.addLayout(rodape)
        dialog.exec()

    def mostrar_configuracao_navegacao(self) -> None:
        from ui.navigation_settings_dialog import NavigationSettingsDialog

        dialog = NavigationSettingsDialog(self.store, parent=self)
        dialog.exec()

    def mostrar_atalhos_clinicos(self) -> None:
        self.mostrar_ajuda_unificada(aba_inicial=0)

    def _sondar_hardware_ativo(self) -> Any:
        from exibicao.hardware_profile import (
            detect_hardware_profile,
            get_active_hardware_profile,
            is_profile_pending,
        )

        prof = get_active_hardware_profile()
        if not is_profile_pending(prof):
            return prof

        # 1. Tenta ler do primeiro viewport VTK visível com RenderWindow ativo
        coord_exib = getattr(self, "coordenador_exibicao", None)
        lay = getattr(coord_exib, "widget_layout_ativo", None) if coord_exib is not None else None
        for quad in getattr(lay, "visoes", {}).values():
            if not quad.isHidden() and getattr(quad, "interactor", None) is not None:
                rw = quad.interactor.GetRenderWindow()
                if rw is not None:
                    prof = detect_hardware_profile(rw)
                    if not is_profile_pending(prof):
                        return prof

        # 2. Fallback ativo via QOffscreenSurface + QOpenGLContext (funciona antes de abrir um exame!)
        return detect_hardware_profile(None, force_qt_probe=True)

    def mostrar_diagnostico_hardware(self) -> None:
        from PyQt6.QtWidgets import QHBoxLayout, QPushButton
        from exibicao.hardware_profile import (
            abrir_configuracoes_graficas_windows,
            analyze_hybrid_gpu_status,
            detect_system_gpus,
        )
        from ui.textos_e_estilos import QSS_DIALOGO_CLINICO, aplicar_barra_titulo_escura_windows

        prof = self._sondar_hardware_ativo()
        system_gpus = detect_system_gpus()
        hybrid = analyze_hybrid_gpu_status(prof, system_gpus)

        cache_ativo = self.cache_series if isinstance(self.cache_series, MemoryBudgetCache) else self.memory_cache
        cache_stats = cache_ativo.stats()
        coord_nav = getattr(self, "coordenador_navegacao", None)
        sched_ativo = getattr(coord_nav, "render_scheduler", None) or self.render_scheduler
        sched_stats = sched_ativo.stats()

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

        dialog = QDialog(self)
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
        if hybrid.is_hybrid_suboptimal and sys.platform == "win32":
            btn_gfx = QPushButton(tr("btn_abrir_config_grafica_win"), dialog)
            btn_gfx.setStyleSheet(
                "QPushButton { background-color: #b45309; color: #ffffff; border: 1px solid #f59e0b; "
                "border-radius: 5px; padding: 6px 12px; font-weight: 700; }"
                "QPushButton:hover { background-color: #d97706; }"
            )
            btn_gfx.clicked.connect(abrir_configuracoes_graficas_windows)
            rodape.addWidget(btn_gfx)
        rodape.addStretch(1)
        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok)
        btns.accepted.connect(dialog.accept)
        rodape.addWidget(btns)
        layout.addLayout(rodape)
        dialog.exec()

    def abrir_pasta_dialog(self) -> None:
        diretorio = QFileDialog.getExistingDirectory(self, "Selecionar Pasta de Série DICOM")
        if diretorio:
            self.gerenciador_arquivos.carregar_diretorio_dicom(diretorio)

    def abrir_zip_ou_volume_dialog(self) -> None:
        caminho, _ = QFileDialog.getOpenFileName(
            self,
            tr("menu_abrir_zip"),
            "",
            "Exames / Volumes (*.zip *.nrrd *.nii *.nii.gz);;Todos os Arquivos (*.*)",
        )
        if not caminho:
            return
        if caminho.lower().endswith(".zip"):
            self.gerenciador_arquivos.carregar_arquivo_zip(caminho)
        else:
            self.gerenciador_arquivos.carregar_arquivo_nrrd(caminho)

    def carregar_cd_dvd_dialog(self) -> None:
        unidades = self.gerenciador_arquivos.detectar_unidades_cd()
        caminho_origem = ""

        if len(unidades) == 1:
            caminho_origem = unidades[0]
        elif len(unidades) > 1:
            escolha, ok = QInputDialog.getItem(
                self,
                "Selecionar Unidade de CD/DVD",
                "Múltiplas unidades ópticas detectadas. Selecione a unidade:",
                unidades,
                0,
                False,
            )
            if ok and escolha:
                caminho_origem = escolha
        else:
            caminho_origem = QFileDialog.getExistingDirectory(
                self,
                "Nenhuma Unidade Óptica Detectada — Selecione a Unidade ou Pasta do CD/DVD",
            )

        if caminho_origem:
            self.iniciar_copia_cd(caminho_origem)

    def iniciar_copia_cd(self, caminho_origem: str) -> None:
        self._fechar_dialogo_cd()
        self.on_status_mensagem(f"Copiando arquivos do CD/DVD ({caminho_origem}) para buffer local...")

        self.progresso_cd_dialog = QProgressDialog(
            "Copiando arquivos do CD/DVD para buffer local (SSD/RAM)...",
            "Cancelar",
            0,
            100,
            self,
        )
        self.progresso_cd_dialog.setWindowTitle("Carregando Exame de CD/DVD")
        self.progresso_cd_dialog.setWindowModality(Qt.WindowModality.WindowModal)
        self.progresso_cd_dialog.setAutoClose(False)
        self.progresso_cd_dialog.setAutoReset(False)
        self.progresso_cd_dialog.setMinimumDuration(0)
        self.progresso_cd_dialog.setValue(0)
        self.progresso_cd_dialog.show()

        thread_cd = ThreadCopiarCD(caminho_origem, self)
        self.thread_copia_cd = thread_cd
        self.thread_manager.active_threads.append(thread_cd)

        self.progresso_cd_dialog.canceled.connect(thread_cd.cancelar)
        thread_cd.progresso.connect(self.on_progresso_copia_cd)
        thread_cd.concluido.connect(self.on_copia_cd_concluida)
        thread_cd.erro.connect(self.on_erro_copia_cd)
        thread_cd.cancelado.connect(self.on_copia_cd_cancelada)
        thread_cd.finished.connect(lambda t=thread_cd: self.thread_manager.cleanup_thread(t))
        thread_cd.finished.connect(thread_cd.deleteLater)
        thread_cd.start()

    def _fechar_dialogo_cd(self) -> None:
        dlg = getattr(self, "progresso_cd_dialog", None)
        if dlg is not None:
            try:
                dlg.canceled.disconnect()
            except Exception:
                pass
            dlg.close()
            self.progresso_cd_dialog = None

    def on_progresso_copia_cd(self, atual: int, total: int) -> None:
        dlg = self.progresso_cd_dialog
        if dlg is not None:
            dlg.setMaximum(max(1, total))
            dlg.setLabelText(
                f"Copiando arquivos do CD/DVD para buffer local ({atual}/{total})..."
            )
            dlg.setValue(atual)

    def on_copia_cd_concluida(self, temp_dir_path: str) -> None:
        self._fechar_dialogo_cd()
        if temp_dir_path not in self.diretorios_temporarios_cd:
            self.diretorios_temporarios_cd.append(temp_dir_path)
        self.on_status_mensagem("Cópia do CD/DVD concluída. Iniciando leitura DICOM local...")
        self.gerenciador_arquivos.carregar_diretorio_dicom(temp_dir_path)

    def on_erro_copia_cd(self, msg_erro: str) -> None:
        self._fechar_dialogo_cd()
        self.on_status_mensagem("Falha ao copiar exame do CD/DVD.")
        self.on_erro("Erro no Carregamento de CD/DVD", msg_erro)

    def on_copia_cd_cancelada(self) -> None:
        self._fechar_dialogo_cd()
        self.on_status_mensagem("Cópia do CD/DVD cancelada pelo usuário.")

    def iniciar_exportacao_anonimizada(self):
        item = self.list_series.currentItem()
        if not item:
            self.on_status_mensagem("Nenhuma série carregada para anonimizar.")
            return
            
        if not hasattr(self, "series_carregadas") or not self.series_carregadas:
            self.on_status_mensagem("Erro: Séries não localizadas.")
            return

        dados = item.data(Qt.ItemDataRole.UserRole)
        if isinstance(dados, dict) and dados.get("virtual"):
            QMessageBox.warning(
                self,
                "Aviso",
                "Séries virtuais processadas em RAM não podem ser anonimizadas/exportadas por este módulo."
            )
            return

        series_id = dados["id"] if isinstance(dados, dict) else dados
        serie_ativa = next((s for s in self.series_carregadas if s["SeriesID"] == series_id), None)

        msg_box = QMessageBox(self)
        msg_box.setWindowTitle("Exportar Séries Anonimizadas (DICOM PS3.15)")
        msg_box.setText("Deseja anonimizar apenas a série ativa ou TODAS as séries deste diretório?")
        msg_box.setIcon(QMessageBox.Icon.Question)
        chk_preservar_uids = QCheckBox("Preservar UIDs originais (padrão desmarcado: regenerar UIDs PS3.15)")
        chk_preservar_uids.setChecked(False)
        msg_box.setCheckBox(chk_preservar_uids)
        btn_ativa = msg_box.addButton("Apenas Série Ativa", QMessageBox.ButtonRole.ActionRole)
        btn_todas = msg_box.addButton("Todas as Séries", QMessageBox.ButtonRole.ActionRole)
        btn_cancelar = msg_box.addButton("Cancelar", QMessageBox.ButtonRole.RejectRole)
        msg_box.exec()

        escolha = msg_box.clickedButton()
        if escolha == btn_cancelar:
            return

        exportar_todas = (escolha == btn_todas)
        preservar_uids = chk_preservar_uids.isChecked()

        diretorio_destino = QFileDialog.getExistingDirectory(
            self, 
            "Selecionar Diretório de Destino para Anonimização"
        )
        if not diretorio_destino:
            return

        series_alvo = self.series_carregadas if exportar_todas else ([serie_ativa] if serie_ativa is not None else [])
        self.gerenciador_arquivos.anonimizar_e_exportar(
            series_alvo,
            diretorio_destino,
            exportar_todas,
            preservar_uids=preservar_uids,
        )

    def popular_lista_series_ui(self, series: List[Dict[str, Any]]) -> None:
        if hasattr(self.list_series, "popular_series"):
            self.list_series.popular_series(series)
            return

        self.list_series.clear()
        for s in series:
            s_id = s["SeriesID"]
            num_slices = len(s["Files"])
            desc_serie = s.get("Description", "Desconhecida")
            num_serie = s.get("Number", "N/A")
            if len(desc_serie) > 25:
                desc_serie = desc_serie[:22] + "..."
            texto_item = f"Série {num_serie}: {desc_serie} ({num_slices} fatias)"
            item = QListWidgetItem(texto_item)
            item.setData(Qt.ItemDataRole.UserRole, {"id": s_id, "dir": s["Directory"], "files": s["Files"]})
            item.setToolTip(
                f"ID Completo: {s_id}\nDescrição: {s.get('Description', 'N/A')}\n"
                f"Número: {num_serie}\nFatias: {num_slices}\nDiretório: {s['Directory']}"
            )
            self.list_series.addItem(item)

        if self.list_series.count() > 0:
            self.list_series.setCurrentRow(0)

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            urls = event.mimeData().urls()
            for url in urls:
                path = url.toLocalFile()
                if os.path.isdir(path) or path.lower().endswith((".zip", ".nrrd", ".nii.gz")):
                    event.acceptProposedAction()
                    return
        event.ignore()

    def dropEvent(self, event):
        if event.mimeData().hasUrls():
            urls = event.mimeData().urls()
            for url in urls:
                path = url.toLocalFile()
                if os.path.isdir(path):
                    self.on_status_mensagem(f"Diretório arrastado detectado: {path}")
                    self.gerenciador_arquivos.carregar_diretorio_dicom(path)
                    break
                elif path.lower().endswith(".zip"):
                    self.on_status_mensagem(f"Arquivo ZIP arrastado detectado: {path}")
                    self.gerenciador_arquivos.carregar_arquivo_zip(path)
                    break
                elif path.lower().endswith((".nrrd", ".nii.gz")):
                    self.on_status_mensagem(f"Volume Médico arrastado detectado: {path}")
                    self.gerenciador_arquivos.carregar_arquivo_nrrd(path)
                    break
            event.acceptProposedAction()

    def is_sincronizacao_ativa(self) -> bool:
        if hasattr(self, 'gerenciador_layouts') and self.gerenciador_layouts:
            return self.gerenciador_layouts.is_sincronizacao_ativa()
        return False

    def sincronizar_rolagem_global(self, coordenador_origem, nome_visao, delta_mm):
        if hasattr(self, 'gerenciador_layouts') and self.gerenciador_layouts:
            self.gerenciador_layouts.sincronizar_rolagem_global(coordenador_origem, nome_visao, delta_mm)

if __name__ == "__main__":
    if sys.platform == "win32":
        try:
            myappid = 'tatsch.viewer.dicom.1_5'
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(myappid)
        except Exception:
            pass

    app = QApplication(sys.argv)
    
    css_global = """
        QMessageBox {
            background-color: #1a1a1a;
            color: #e0e0e0;
        }
        QMessageBox QLabel {
            color: #e0e0e0;
        }
        QMessageBox QPushButton {
            background-color: #2d2d2d;
            color: #e0e0e0;
            border: 1px solid #3d3d3d;
            border-radius: 4px;
            padding: 4px 12px;
        }
        QMessageBox QPushButton:hover {
            background-color: #3d3d3d;
        }
    """
    app.setStyleSheet(css_global)
    
    window = MainWindow()
    window.show()
    sys.exit(app.exec())
