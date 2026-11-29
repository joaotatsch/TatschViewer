# -*- coding: utf-8 -*-
"""
Shell principal (`MainWindow`) do TatschViewer 2.0.
Delega UI para `ui/` (`UIBuilder`, `dialogs_clinicos`), ingestão CD/DVD para `GerenciadorCD`,
arquivos para `GerenciadorEventosArquivos`, processamento para `GerenciadorProcessamento`,
ferramentas para `GerenciadorFerramentas` e layouts para `GerenciadorLayouts`.
"""
from __future__ import annotations

import atexit
import os
import sys
from typing import Any, Dict, List, Optional

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtWidgets import QApplication, QFileDialog, QMainWindow, QMessageBox, QProgressDialog

import traducoes
from carregamento.threads_copia_cd import ThreadCopiarCD
from controladores.gerenciador_atlas import GerenciadorAtlas
from controladores.gerenciador_cd import GerenciadorCD
from controladores.gerenciador_eventos_arquivos import GerenciadorEventosArquivos
from controladores.gerenciador_eventos_teclado import FiltroTeclado
from controladores.gerenciador_ferramentas import GerenciadorFerramentas
from controladores.gerenciador_layouts import GerenciadorLayouts
from controladores.gerenciador_processamento import GerenciadorProcessamento
from core.memory_cache import MemoryBudgetCache
from core.navigation_bindings import load_navigation_config
from core.render_scheduler import RenderScheduler
from core.session_cache import cleanup_current_session_cache, cleanup_orphan_session_caches
from core.task_runner import TaskRunner
from core.thread_manager import ThreadManager
from core.utils_profiling import profiler_time
from core.viewer_store import ViewerStore
from core.vtk_bootstrap import bootstrap_vtk_factories
from traducoes import tr
from ui.dialogs_clinicos import (
    confirmar_exportacao_anonimizada_dialog,
    mostrar_ajuda_unificada_dialog,
    mostrar_diagnostico_hardware_dialog,
)
from ui.main_window_builder import UIBuilder
from ui.textos_e_estilos import QSS_TEMA_CLINICO, aplicar_barra_titulo_escura_windows


def _sondar_hardware_ativo(window: "MainWindow") -> Any:
    """Sonda OpenGL no primeiro viewport VTK visível ou via fallback QOffscreenSurface."""
    from exibicao.hardware_profile import (
        detect_hardware_profile,
        get_active_hardware_profile,
        is_profile_pending,
    )

    prof = get_active_hardware_profile()
    if not is_profile_pending(prof):
        return prof

    coord_exib = getattr(window, "coordenador_exibicao", None)
    lay = getattr(coord_exib, "widget_layout_ativo", None) if coord_exib is not None else None
    for quad in getattr(lay, "visoes", {}).values():
        if not quad.isHidden() and getattr(quad, "interactor", None) is not None:
            rw = quad.interactor.GetRenderWindow()
            if rw is not None:
                prof = detect_hardware_profile(rw)
                if not is_profile_pending(prof):
                    return prof

    return detect_hardware_profile(None, force_qt_probe=True)


def _atualizar_dialogo_progresso(
    window: "MainWindow",
    titulo: str,
    mensagem: str,
    atual: int,
    total: int,
) -> None:
    if total <= 0:
        dlg = getattr(window, "progresso_dialog", None)
        if dlg is not None:
            window.progresso_dialog = None
            try:
                dlg.canceled.disconnect()
            except Exception:
                pass
            try:
                dlg.blockSignals(True)
                dlg.reset()  # interrompe o forceTimer interno de 4s do QProgressDialog no Qt6
                dlg.hide()
                dlg.close()
                dlg.setParent(None)
                dlg.deleteLater()
            except RuntimeError:
                pass
            try:
                window.activateWindow()
            except Exception:
                pass
        return

    if getattr(window, "progresso_dialog", None) is None:
        if atual >= total:
            return
        dlg = QProgressDialog(mensagem, "Cancelar", 0, max(1, total), window)
        dlg.setWindowTitle(titulo)
        dlg.setMinimumDuration(0)
        dlg.setWindowModality(Qt.WindowModality.WindowModal)
        dlg.setAutoClose(False)
        dlg.setAutoReset(False)
        dlg.canceled.connect(window.gerenciador_arquivos.cancelar_operacao_atual)
        dlg.show()
        window.progresso_dialog = dlg

    dlg = window.progresso_dialog
    if dlg is not None:
        dlg.setMaximum(max(1, total))
        dlg.setValue(min(atual, max(1, total)))


class MainWindow(QMainWindow):
    """Shell fino da janela principal: inicialização de estado, ciclo de vida e delegação."""

    coordenador_exibicao: Any = None
    dock_series: Any = None
    dock_atlas: Any = None
    atlas_sidebar: Any = None
    btn_atlas: Any = None
    spin_espessura: Any = None
    btn_presets: Any = None
    btn_crosshair: Any = None
    btn_regua: Any = None
    btn_elipse: Any = None
    btn_reslice: Any = None
    btn_sync_scroll: Any = None
    btn_subtracao_ossea: Any = None
    action_caixa_recorte: Any = None
    action_bisturi_desenhar: Any = None
    label_boas_vindas: Any = None
    progresso_dsa: Any = None
    thread_carregamento: Any = None
    thread_dsa: Any = None
    thread_semente_dsa: Any = None
    _layout_explicitamente_escolhido: bool = False
    temp_dirs: List[Any]

    @profiler_time
    def __init__(self) -> None:
        super().__init__()
        bootstrap_vtk_factories()
        try:
            import pyi_splash  # type: ignore

            if pyi_splash.is_alive():
                pyi_splash.update_text("Carregando Interface...")
                pyi_splash.close()
        except (ImportError, RuntimeError):
            pass

        self.temp_dirs = []

        self.setWindowTitle("TatschViewer - Visualizador DICOM Avançado")
        self.resize(1200, 800)
        self.setAcceptDrops(True)

        self.store = ViewerStore(self, navigation_config=load_navigation_config())
        self.store.status_message_changed.connect(self.on_status_mensagem)
        self.render_scheduler = RenderScheduler(interval_ms=16, parent=self)
        self.thread_manager = ThreadManager(self)
        self.task_runner = TaskRunner(self)

        self.gerenciador_arquivos = GerenciadorEventosArquivos(self, store=self.store)
        self.gerenciador_processamento = GerenciadorProcessamento(self, store=self.store)
        self.gerenciador_ferramentas = GerenciadorFerramentas(self, store=self.store)
        self.gerenciador_layouts = GerenciadorLayouts(self, store=self.store)
        self.gerenciador_cd = GerenciadorCD(self)
        self.gerenciador_atlas = GerenciadorAtlas(self)

        self.active_quadrante: Any = None
        self.filtro_teclado = FiltroTeclado(self, store=self.store)
        app = QApplication.instance()
        if app is not None:
            app.installEventFilter(self.filtro_teclado)
        else:
            self.installEventFilter(self.filtro_teclado)

        self.diretorio_ativo: str = ""
        self.series_carregadas: List[Dict[str, Any]] = []
        self._sitk_img_ref: Any = None
        self._np_view_ref: Any = None
        self.vtk_image_ativa: Any = None
        self._prop_dicom_ref: Optional[Dict[str, Any]] = None
        self.modo_projecao_atual: str = "Normal"
        self.ultima_espessura_mip: int = 20
        self.overlays_visiveis: bool = True
        self.modo_interacao_esquerdo: str = "W"
        self.coordenador_navegacao: Any = None
        self.memory_cache = MemoryBudgetCache()
        self.cache_series: Any = self.memory_cache
        self.buffers_vivos: Dict[str, Any] = {}
        self.diretorios_temporarios_cd: List[str] = []
        self.thread_copia_cd: Optional[ThreadCopiarCD] = None
        self.progresso_cd_dialog: Optional[QProgressDialog] = None
        self.progresso_dialog: Optional[QProgressDialog] = None
        self.list_series: Any = None
        self._ultima_mensagem_status: str = ""
        self._hw_probe_agendado: bool = False
        self._hw_probe_timer: Optional[QTimer] = None
        self._cursor_espera_ativo: bool = False
        self._fechando: bool = False

        cleanup_orphan_session_caches()
        atexit.register(self.gerenciador_cd.limpar_diretorios_temporarios)
        atexit.register(cleanup_current_session_cache)

        UIBuilder.setup_ui(self)
        self.gerenciador_arquivos.sinal_progresso_escanear.connect(
            lambda a, t: _atualizar_dialogo_progresso(self, "Escaneando Pasta", "Analisando cabeçalhos DICOM...", a, t)
        )
        self.gerenciador_arquivos.sinal_progresso_exportar.connect(
            lambda a, t: _atualizar_dialogo_progresso(self, "Processando", "Lendo e anonimizando do disco...", a, t)
        )
        self.gerenciador_arquivos.sinal_fim_progresso.connect(
            lambda: _atualizar_dialogo_progresso(self, "", "", 0, 0)
        )
        self.gerenciador_arquivos.sinal_status_mensagem.connect(self.on_status_mensagem)
        self.gerenciador_arquivos.sinal_erro.connect(lambda t, m: QMessageBox.warning(self, t, m))
        self.gerenciador_arquivos.sinal_cursor_espera.connect(self.on_cursor_espera)

    def alterar_idioma(self, idioma: str) -> None:
        traducoes._tradutor_global.definir_idioma(idioma)
        UIBuilder.retraduzir_ui(self)
        self.on_status_mensagem(tr("msg_idioma_aplicado"))

    def closeEvent(self, event: Any) -> None:
        self._fechando = True
        if self._hw_probe_timer is not None:
            self._hw_probe_timer.stop()
        tmr_def = getattr(self, "_deferred_render_timer", None)
        if tmr_def is not None:
            tmr_def.stop()
        if hasattr(self, "render_scheduler") and self.render_scheduler is not None:
            self.render_scheduler.cancel_all()
        coord = getattr(self, "coordenador_navegacao", None)
        if coord is not None and getattr(coord, "render_scheduler", None) is not None:
            coord.render_scheduler.cancel_all()
        self.gerenciador_cd.cancelar_se_ativo()
        if hasattr(self, "task_runner") and self.task_runner is not None:
            self.task_runner.shutdown(timeout_ms=3000)
        self.thread_manager.close_all()
        self.gerenciador_cd.limpar_diretorios_temporarios()
        cleanup_current_session_cache()
        event.accept()

    def showEvent(self, event: Any) -> None:
        super().showEvent(event)
        aplicar_barra_titulo_escura_windows(self)
        top_bar = getattr(self, "top_bar_container", None)
        if top_bar is not None and hasattr(top_bar, "atualizar_densidade"):
            top_bar.atualizar_densidade(self.width())
        if not self._hw_probe_agendado:
            self._hw_probe_agendado = True
            tmr = QTimer(self)
            tmr.setSingleShot(True)
            tmr.timeout.connect(
                lambda: None if (self._fechando or self.isHidden()) else _sondar_hardware_ativo(self)
            )
            self._hw_probe_timer = tmr
            tmr.start(120)

    def resizeEvent(self, event: Any) -> None:
        super().resizeEvent(event)
        top_bar = getattr(self, "top_bar_container", None)
        if top_bar is not None and hasattr(top_bar, "atualizar_densidade"):
            top_bar.atualizar_densidade(self.width())

    def on_status_mensagem(self, msg: str) -> None:
        self._ultima_mensagem_status = str(msg or "")

    def on_cursor_espera(self, espera: bool) -> None:
        if espera and not self._cursor_espera_ativo:
            self._cursor_espera_ativo = True
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        elif not espera and self._cursor_espera_ativo:
            self._cursor_espera_ativo = False
            QApplication.restoreOverrideCursor()

    def mostrar_atalhos_clinicos(self, aba_inicial: int = 0) -> None:
        mostrar_ajuda_unificada_dialog(
            self,
            aba_inicial=aba_inicial,
            on_abrir_config_mouse=self.mostrar_configuracao_navegacao,
        )

    mostrar_ajuda_unificada = mostrar_atalhos_clinicos

    def mostrar_configuracao_navegacao(self) -> None:
        from ui.navigation_settings_dialog import NavigationSettingsDialog

        NavigationSettingsDialog(self.store, parent=self).exec()

    def mostrar_diagnostico_hardware(self) -> None:
        from exibicao.hardware_profile import (
            abrir_configuracoes_graficas_windows,
            analyze_hybrid_gpu_status,
            detect_system_gpus,
        )

        prof = _sondar_hardware_ativo(self)
        hybrid = analyze_hybrid_gpu_status(prof, detect_system_gpus())
        cache_ativo = self.cache_series if isinstance(self.cache_series, MemoryBudgetCache) else self.memory_cache
        coord_nav = getattr(self, "coordenador_navegacao", None)
        sched_ativo = getattr(coord_nav, "render_scheduler", None) or self.render_scheduler
        mostrar_diagnostico_hardware_dialog(
            self,
            prof=prof,
            hybrid=hybrid,
            cache_stats=cache_ativo.stats(),
            sched_stats=sched_ativo.stats(),
            on_abrir_config_grafica=abrir_configuracoes_graficas_windows,
        )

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

    def iniciar_exportacao_anonimizada(self) -> None:
        item = self.list_series.currentItem()
        if not item:
            self.on_status_mensagem("Nenhuma série carregada para anonimizar.")
            return
        if not self.series_carregadas:
            self.on_status_mensagem("Erro: Séries não localizadas.")
            return

        dados = item.data(Qt.ItemDataRole.UserRole)
        if isinstance(dados, dict) and dados.get("virtual"):
            QMessageBox.warning(
                self,
                "Aviso",
                "Séries virtuais processadas em RAM não podem ser anonimizadas/exportadas por este módulo.",
            )
            return

        series_id = dados["id"] if isinstance(dados, dict) else dados
        serie_ativa = next((s for s in self.series_carregadas if s["SeriesID"] == series_id), None)

        escolha = confirmar_exportacao_anonimizada_dialog(self)
        if escolha is None:
            return
        exportar_todas, preservar_uids = escolha

        diretorio_destino = QFileDialog.getExistingDirectory(
            self, "Selecionar Diretório de Destino para Anonimização"
        )
        if not diretorio_destino:
            return

        series_alvo = self.series_carregadas if exportar_todas else ([serie_ativa] if serie_ativa is not None else [])
        self.gerenciador_arquivos.anonimizar_e_exportar(
            series_alvo, diretorio_destino, exportar_todas, preservar_uids=preservar_uids
        )

    def popular_lista_series_ui(self, series: List[Dict[str, Any]]) -> None:
        self.list_series.popular_series(series)

    def on_progresso_copia_cd(self, atual: int, total: int) -> None:
        if getattr(self, "progresso_cd_dialog", None) is None:
            return
        self.gerenciador_cd.on_progresso_copia_cd(atual, total)

    def dragEnterEvent(self, event: Any) -> None:
        if event.mimeData().hasUrls():
            for url in event.mimeData().urls():
                path = url.toLocalFile()
                if os.path.isdir(path) or path.lower().endswith((".zip", ".nrrd", ".nii.gz")):
                    event.acceptProposedAction()
                    return
        event.ignore()

    def dropEvent(self, event: Any) -> None:
        if event.mimeData().hasUrls():
            for url in event.mimeData().urls():
                path = url.toLocalFile()
                if os.path.isdir(path):
                    self.on_status_mensagem(f"Diretório arrastado detectado: {path}")
                    self.gerenciador_arquivos.carregar_diretorio_dicom(path)
                    break
                if path.lower().endswith(".zip"):
                    self.on_status_mensagem(f"Arquivo ZIP arrastado detectado: {path}")
                    self.gerenciador_arquivos.carregar_arquivo_zip(path)
                    break
                if path.lower().endswith((".nrrd", ".nii.gz")):
                    self.on_status_mensagem(f"Volume Médico arrastado detectado: {path}")
                    self.gerenciador_arquivos.carregar_arquivo_nrrd(path)
                    break
            event.acceptProposedAction()

    def is_sincronizacao_ativa(self) -> bool:
        return bool(self.gerenciador_layouts.is_sincronizacao_ativa())

    def sincronizar_rolagem_global(self, coordenador_origem: Any, nome_visao: str, delta_mm: float) -> None:
        self.gerenciador_layouts.sincronizar_rolagem_global(coordenador_origem, nome_visao, delta_mm)


if __name__ == "__main__":
    app = QApplication(sys.argv)
    app.setStyleSheet(QSS_TEMA_CLINICO)
    window = MainWindow()
    window.show()
    sys.exit(app.exec())
