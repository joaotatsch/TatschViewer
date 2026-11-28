# -*- coding: utf-8 -*-
"""
Controlador de eventos de arquivos (scan DICOM, extração ZIP, NRRD/NIfTI, anonimização PS3.15
e troca de série principal). Delega cache, prefetch e drops em quadrantes a `GerenciadorPrefetchECache`
e instrumenta sensores ponta a ponta no `LoadProfiler`.
"""
from __future__ import annotations

import logging
import os
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

from PyQt6.QtCore import QObject, Qt, QThread, pyqtSignal

from carregamento import CoordenadorCarregamento
from carregamento.controlador_arquivos import ControladorArquivos
from carregamento.threads_carregamento import ThreadCarregamento
from controladores.gerenciador_prefetch import (
    GerenciadorPrefetchECache,
    enriquecer_hud_e_aplicar_protocolo,
)
from controladores.utils_disco import detectar_unidades_opticas
from core.io_gate import acquire_foreground_load, release_foreground_load
from core.load_profiler import get_load_profiler
from core.protocols import ViewerShellProtocol, as_qobject
from core.study_grouping import selecionar_serie_inicial_preferencial
from core.task_runner import TaskCancelledError, TaskContext, TaskHandle, TaskRunner
from core.utils_profiling import profiler_time
from core.viewer_store import ViewerStore

logger = logging.getLogger(__name__)


class GerenciadorEventosArquivos(QObject):
    sinal_progresso_escanear = pyqtSignal(int, int)
    sinal_progresso_exportar = pyqtSignal(int, int)
    sinal_status_mensagem = pyqtSignal(str)
    sinal_erro = pyqtSignal(str, str)
    sinal_fim_progresso = pyqtSignal()
    sinal_cursor_espera = pyqtSignal(bool)

    @profiler_time
    def __init__(self, main_window: ViewerShellProtocol, store: Optional[ViewerStore] = None) -> None:
        super().__init__(main_window if isinstance(main_window, QObject) else None)
        self.main_window: ViewerShellProtocol = main_window
        store_attr = getattr(main_window, "store", None)
        self.store: ViewerStore = store if store is not None else (
            store_attr if isinstance(store_attr, ViewerStore) else ViewerStore()
        )
        self.controlador_arquivos = ControladorArquivos(main_window)
        self._cancelar_operacao: bool = False
        self._active_task: Optional[TaskHandle] = None
        self._fallback_runner: Optional[TaskRunner] = None
        self._fg_load_token: Optional[int] = None
        self._ultimo_clique_serie: Tuple[str, float] = ("", 0.0)
        self._series_id_carregando: str = ""
        self.prefetch = GerenciadorPrefetchECache(
            main_window=main_window, store=self.store,
            on_cursor_espera=self.sinal_cursor_espera.emit, on_erro_carregamento=self.on_carregamento_erro,
        )

    def _obter_task_runner(self) -> TaskRunner:
        runner = getattr(self.main_window, "task_runner", None)
        if isinstance(runner, TaskRunner):
            return runner
        if self._fallback_runner is None:
            self._fallback_runner = TaskRunner(self)
        return self._fallback_runner

    def _submeter_tarefa_io(
        self, worker: Callable[[TaskContext], Any], *, nome: str, on_ok: Callable[[Any], None],
        msg_cancel: str, titulo_erro: str, prefixo_erro: str,
        progresso_signal: Optional[Any] = None, usar_cursor_espera: bool = False,
    ) -> None:
        finalizado = [False]

        def _finalizar_ui() -> None:
            if finalizado[0]:
                return
            finalizado[0] = True
            self._active_task = None
            (self.sinal_cursor_espera.emit(False) if usar_cursor_espera else self.sinal_fim_progresso.emit())

        def _prog(atual: int, total: int, _m: str) -> None:
            if not finalizado[0] and progresso_signal is not None:
                progresso_signal.emit(atual, total)

        def _ok(res: Any) -> None:
            _finalizar_ui(); on_ok(res)

        def _cancel() -> None:
            _finalizar_ui(); self.sinal_status_mensagem.emit(msg_cancel)

        def _err(msg: str) -> None:
            _finalizar_ui(); logger.error("%s: %s", prefixo_erro, msg)
            self.sinal_status_mensagem.emit(f"{prefixo_erro}: {msg}"); self.sinal_erro.emit(titulo_erro, msg)

        self._active_task = self._obter_task_runner().submit(
            worker, name=nome, on_progress=_prog if progresso_signal is not None else None,
            on_finished=_ok, on_cancelled=_cancel, on_error=_err,
        )

    def cancelar_operacao_atual(self) -> None:
        self._cancelar_operacao = True
        if self._active_task is not None:
            self._active_task.cancel()

    def detectar_unidades_cd(self) -> List[str]:
        return detectar_unidades_opticas()

    def _iniciar_carga_foreground(self) -> None:
        self.prefetch.cancelar_prefetch_agendado()
        ls = getattr(self.main_window, "list_series", None)
        if ls is not None and hasattr(ls, "pausar_fila_thumbnails"):
            ls.pausar_fila_thumbnails()
        if self._fg_load_token is not None:
            release_foreground_load(self._fg_load_token)
        self._fg_load_token = acquire_foreground_load()

    def _finalizar_carga_foreground(self) -> None:
        tok, self._fg_load_token = self._fg_load_token, None
        release_foreground_load(tok)

    def _iniciar_thread_carregamento(
        self, arquivos: List[str], series_id: str, slice_index: Optional[Dict[str, Dict[str, Any]]] = None,
    ) -> None:
        self._iniciar_carga_foreground()
        self._series_id_carregando = series_id
        trace_id = get_load_profiler().begin_series_load(series_id)
        thread = ThreadCarregamento(CoordenadorCarregamento(), arquivos, series_id, slice_index=slice_index, trace_id=trace_id)
        self.main_window.thread_carregamento = thread
        thread.resultado.connect(lambda res, sid=series_id, tid=trace_id: self.on_carregamento_concluido(res, sid, trace_id=tid))
        thread.erro_carregamento.connect(self.on_carregamento_erro)
        self.main_window.thread_manager.active_threads.append(thread)
        thread.finished.connect(lambda t=thread: self.main_window.thread_manager.cleanup_thread(t))
        thread.finished.connect(thread.deleteLater)
        thread.start()

    def _iniciar_carregamento_primeira_serie(self, series: List[Dict[str, Any]], msg_status: str) -> None:
        self.main_window._layout_explicitamente_escolhido = self.store.layout_explicitly_chosen = False
        serie_ini = selecionar_serie_inicial_preferencial(series)
        if hasattr(self.main_window, "popular_lista_series_ui"):
            t_ui = time.perf_counter()
            self.main_window.popular_lista_series_ui(series)
            ui_ms = (time.perf_counter() - t_ui) * 1000.0
            ls = getattr(self.main_window, "list_series", None)
            if ls is not None and hasattr(ls, "selecionar_serie_por_id"):
                ls.selecionar_serie_por_id(str(serie_ini["SeriesID"]))
            profiler = get_load_profiler()
            scan_tid = profiler.get_last_scan_id()
            if scan_tid is not None:
                profiler.record_scan_stage(scan_tid, "ui_populate_browser", ui_ms, f"{len(series)} cards")
                profiler.finish_scan(scan_tid, log_summary=True, series_count=len(series))
        self.sinal_status_mensagem.emit(msg_status)
        self._iniciar_thread_carregamento(serie_ini["Files"], serie_ini["SeriesID"], slice_index=serie_ini.get("SliceIndex"))

    def carregar_diretorio_dicom(self, diretorio: str) -> None:
        if not diretorio:
            return
        self._cancelar_operacao = False
        self.sinal_status_mensagem.emit(f"Escaneando diretório: {diretorio}...")
        self.sinal_progresso_escanear.emit(0, 100)

        def _worker(ctx: TaskContext) -> List[Dict[str, Any]]:
            series = self.controlador_arquivos.escanear_dicom(
                diretorio, progress_callback=lambda a, t: False if ctx.is_cancelled else ctx.report_progress(a, max(1, t)),
            )
            ctx.check_cancelled()
            return series

        def _on_ok(series: Any) -> None:
            if not series:
                self.sinal_status_mensagem.emit("Nenhuma série DICOM válida encontrada no diretório."); return
            self.main_window.diretorio_ativo, self.main_window.series_carregadas = diretorio, series
            self.store.set_series_list(diretorio, series)
            self._iniciar_carregamento_primeira_serie(series, "Carregando série DICOM em alta velocidade...")

        self._submeter_tarefa_io(
            _worker, nome="scan_dicom_dir", on_ok=_on_ok,
            msg_cancel="Escaneamento cancelado pelo usuário.", titulo_erro="Erro ao Escanear Pasta DICOM",
            prefixo_erro="Erro ao analisar diretório DICOM", progresso_signal=self.sinal_progresso_escanear,
        )

    def carregar_arquivo_zip(self, caminho_zip: str) -> None:
        if not caminho_zip or not os.path.exists(caminho_zip): return
        self._cancelar_operacao = False
        self.sinal_status_mensagem.emit(f"Extraindo e escaneando arquivo ZIP: {caminho_zip}...")
        self.sinal_progresso_escanear.emit(0, 100)

        def _worker(ctx: TaskContext) -> Tuple[List[Dict[str, Any]], Any]:
            res = self.controlador_arquivos.descompactar_zip(
                caminho_zip, progress_callback=lambda a, t: False if ctx.is_cancelled else ctx.report_progress(a, max(1, t)),
                check_cancel=lambda: ctx.is_cancelled,
            )
            ctx.check_cancelled(); return res

        def _on_ok(resultado: Any) -> None:
            series, temp_dir = resultado
            if not series or not temp_dir:
                self.sinal_status_mensagem.emit("Nenhuma série DICOM válida encontrada no arquivo ZIP."); return
            if not hasattr(self.main_window, "temp_dirs"): self.main_window.temp_dirs = []
            self.main_window.temp_dirs.append(temp_dir)
            self.main_window.diretorio_ativo, self.main_window.series_carregadas = temp_dir.name, series
            self.sinal_cursor_espera.emit(True)
            self._iniciar_carregamento_primeira_serie(series, "Carregando série DICOM extraída do ZIP...")

        self._submeter_tarefa_io(
            _worker, nome="extract_zip", on_ok=_on_ok,
            msg_cancel="Extração do arquivo ZIP cancelada pelo usuário.", titulo_erro="Erro no Carregamento de ZIP",
            prefixo_erro="Erro ao carregar arquivo ZIP", progresso_signal=self.sinal_progresso_escanear,
        )

    def carregar_arquivo_nrrd(self, caminho_nrrd: str) -> None:
        if not caminho_nrrd or not os.path.exists(caminho_nrrd): return
        self.sinal_status_mensagem.emit(f"Carregando volume: {caminho_nrrd}...")
        self.sinal_cursor_espera.emit(True)

        def _worker(ctx: TaskContext) -> Any:
            ctx.check_cancelled(); return self.controlador_arquivos.carregar_nrrd(caminho_nrrd)

        def _on_ok(sitk_img: Any) -> None:
            self.main_window.gerenciador_processamento.on_subtracao_concluida(sitk_img)
            self.sinal_status_mensagem.emit(f"Volume carregado com sucesso: {caminho_nrrd}")

        self._submeter_tarefa_io(
            _worker, nome="load_nrrd", on_ok=_on_ok, msg_cancel="Carregamento de volume cancelado.",
            titulo_erro="Erro ao Carregar Volume", prefixo_erro="Erro ao carregar volume", usar_cursor_espera=True,
        )

    def anonimizar_e_exportar(
        self, series_alvo: List[Dict[str, Any]], diretorio_destino: str,
        exportar_todas: bool, preservar_uids: bool = False,
    ) -> None:
        total_arquivos = sum(len(s["Files"]) for s in series_alvo if s and "Files" in s)
        if total_arquivos == 0:
            self.sinal_status_mensagem.emit("Nenhum arquivo DICOM encontrado para anonimizar."); return
        self._cancelar_operacao = False
        diretorio_ativo = getattr(self.main_window, "diretorio_ativo", "")
        self.sinal_progresso_exportar.emit(0, total_arquivos)

        def _worker(ctx: TaskContext) -> bool:
            def _prog(v: int) -> None: ctx.report_progress(v, total_arquivos)

            sucesso = self.controlador_arquivos.anonimizar_e_exportar(
                series_alvo=series_alvo, diretorio_ativo=diretorio_ativo,
                diretorio_destino=diretorio_destino, exportar_todas=exportar_todas,
                progress_callback=_prog, check_canceled=lambda: ctx.is_cancelled, preservar_uids=preservar_uids,
            )
            if ctx.is_cancelled: raise TaskCancelledError("Anonimização cancelada.")
            return sucesso

        self._submeter_tarefa_io(
            _worker, nome="anonymize_ps315",
            on_ok=lambda ok: self.sinal_status_mensagem.emit(
                f"Anonimização PS3.15 concluída com sucesso em: {diretorio_destino}" if ok else "Falha parcial ao anonimizar os arquivos."
            ),
            msg_cancel="Anonimização cancelada pelo usuário.", titulo_erro="Erro de Anonimização",
            prefixo_erro="Erro no processo de anonimização", progresso_signal=self.sinal_progresso_exportar,
        )

    def _registrar_cache_serie(
        self, series_id: str, resultado_tupla: Tuple[Any, Any, Any, Dict[str, Any]],
        is_active: bool = False, pin_owner: Optional[str] = None,
    ) -> None:
        self.prefetch.registrar_cache_serie(series_id, resultado_tupla, is_active=is_active, pin_owner=pin_owner)

    def carregar_serie_no_quadrante(self, dados_serie: Dict[str, Any], quadrante: Any) -> None:
        self.prefetch.carregar_serie_no_quadrante(dados_serie, quadrante)

    def on_carregamento_erro(self, msg: str) -> None:
        self._series_id_carregando = ""
        self._finalizar_carga_foreground()
        self.sinal_cursor_espera.emit(False)
        logger.error("Falha no carregamento de série DICOM: %s", msg)
        self.sinal_erro.emit("Aviso de Carregamento", f"Falha ao carregar a série:\n{msg}")
        self.sinal_status_mensagem.emit("Erro durante carregamento multithread.")

    def _auditar_fase_carregada(self, vtk_image: Any, prop_dicom: Dict[str, Any], series_id: str) -> None:
        try:
            from carregamento.auditoria_fase import calcular_densidade_central_hu, verificar_integridade_fase

            if prop_dicom.get("Modality", "") == "MR":
                msg = f"Série: {series_id} | Ressonância (MR) detectada."
                logger.info(msg); self.sinal_status_mensagem.emit(msg); return
            media_hu = calcular_densidade_central_hu(vtk_image, raio=5) or 0.0
            msg = f"Série: {series_id} | Densidade central estimada: {media_hu:.2f} HU"
            logger.info(msg); self.sinal_status_mensagem.emit(msg)
            nome_fase = "Pré-Contraste" if "PRE" in series_id.upper() else "Outra"
            alerta = verificar_integridade_fase(vtk_image, nome_fase, series_id)
            if alerta:
                logger.warning(alerta); self.sinal_status_mensagem.emit(f"⚠️ {alerta}")
                self.sinal_erro.emit("Alerta de Auditoria Médica", alerta)
        except Exception as exc:
            logger.debug("Auditoria rápida de fase ignorada: %s", exc)

    def on_carregamento_concluido(
        self, resultado_tupla: Tuple[Any, Any, Any, Dict[str, Any]], series_id: str, trace_id: Optional[str] = None,
    ) -> None:
        self._series_id_carregando = ""
        profiler = get_load_profiler()
        if trace_id is not None: profiler.mark_main_thread_entered(trace_id)

        self.sinal_cursor_espera.emit(False)
        vtk_image, sitk_image, np_view, prop_dicom = resultado_tupla
        self.main_window._sitk_img_ref, self.main_window._np_view_ref = sitk_image, np_view
        self.main_window.vtk_image_ativa, self.main_window._prop_dicom_ref = vtk_image, prop_dicom
        if not hasattr(self.main_window, "buffers_vivos"): self.main_window.buffers_vivos = {}
        self.main_window.buffers_vivos[series_id] = (sitk_image, np_view, vtk_image)

        t_setup = time.perf_counter()
        self._auditar_fase_carregada(vtk_image, prop_dicom, series_id)

        if getattr(self.main_window, "coordenador_navegacao", None) is not None:
            coord_nav = self.main_window.coordenador_navegacao
            if hasattr(coord_nav, "volume_original_bisturi"): delattr(coord_nav, "volume_original_bisturi")
            if hasattr(coord_nav, "limpar_bisturi_todas_telas"): coord_nav.limpar_bisturi_todas_telas(render=False)
            else: coord_nav.pontos_corte, coord_nav.renderer_corte = [], None
            if hasattr(coord_nav, "atualizar_volume_referencia"): coord_nav.atualizar_volume_referencia(vtk_image)
            if getattr(coord_nav, "coordenador_medidas", None):
                for med in list(coord_nav.coordenador_medidas.medidas): coord_nav.coordenador_medidas.remover_medida(med)
            coord_nav.navegador_2d.update_volume_data(vtk_image)
            coord_nav.navegador_3d.update_volume_data(vtk_image)
            if hasattr(coord_nav, "operador_projecao"): coord_nav.operador_projecao.bounds = vtk_image.GetBounds()
            if trace_id is not None:
                profiler.record_series_stage(trace_id, "vtk_pipeline_setup", (time.perf_counter() - t_setup) * 1000.0, "update_volume_data + audit", accumulate=True)
        else:
            from navegacao import CoordenadorNavegacao

            if trace_id is not None:
                profiler.record_series_stage(trace_id, "vtk_pipeline_setup", (time.perf_counter() - t_setup) * 1000.0, "audit", accumulate=True)
            ce = getattr(self.main_window, "coordenador_exibicao", None)
            if ce is not None:
                ce.show()
                if hasattr(self.main_window, "centralWidget") and hasattr(self.main_window, "setCentralWidget") and self.main_window.centralWidget() is not ce:
                    self.main_window.setCentralWidget(ce)
            self.main_window.coordenador_navegacao = CoordenadorNavegacao(as_qobject(self.main_window), viewer_host=self.main_window)
            self.main_window.coordenador_navegacao.inicializar_visualizacao(
                vtk_image, self.main_window.coordenador_exibicao.widget_layout_ativo.visoes,
                janelamento_callback=self.main_window.gerenciador_ferramentas.on_mouse_janelamento_changed,
                espessura_callback=self.main_window.gerenciador_ferramentas.on_mouse_espessura_changed,
                trace_id=trace_id, render_inicial=False,
            )

        try:
            enriquecer_hud_e_aplicar_protocolo(self.main_window, self.store, self.prefetch, prop_dicom, series_id, trace_id=trace_id)
        finally:
            self._finalizar_carga_foreground()

        list_w = getattr(self.main_window, "list_series", None)
        if list_w is not None and hasattr(list_w, "iniciar_fila_thumbnails"):
            list_w.iniciar_fila_thumbnails(max_concurrent=2)

        dim = vtk_image.GetDimensions()
        self.sinal_status_mensagem.emit(f"Série carregada: {series_id} | Resolução: {dim[0]}x{dim[1]}x{dim[2]}")
        ga = getattr(self.main_window, "gerenciador_atlas", None)
        if ga is not None and getattr(ga, "ativo", False): ga.on_volume_alterado()
        self.prefetch.registrar_cache_serie(series_id, resultado_tupla, is_active=True)
        self.prefetch.agendar_cache_preditivo(series_id, delay_ms=1200)

    def carregar_serie_selecionada(self, item: Any) -> None:
        if not item or not getattr(self.main_window, "series_carregadas", None):
            return
        dados = item.data(Qt.ItemDataRole.UserRole)
        if not isinstance(dados, dict):
            return

        lay_ativo = getattr(getattr(self.main_window, "coordenador_exibicao", None), "widget_layout_ativo", None)
        if type(lay_ativo).__name__ == "LayoutDinamico":
            self.main_window._layout_explicitamente_escolhido = False
            if hasattr(self.main_window, "gerenciador_layouts"):
                self.main_window.gerenciador_layouts.alterar_layout_modo("3-up-1plus2")

        if dados.get("virtual"):
            self.sinal_status_mensagem.emit("Carregando Série Virtual instantaneamente...")
            self.main_window.gerenciador_processamento.on_subtracao_concluida(dados["sitk_image"])
            if "[SUB]" in item.text() and getattr(self.main_window, "coordenador_navegacao", None):
                self.main_window.coordenador_navegacao.navegador_3d.aplicar_preset_angio()
            return

        series_id, diretorio_serie = dados.get("id"), dados.get("dir")
        if not series_id or not diretorio_serie:
            self.sinal_status_mensagem.emit("Erro: Dados da série inválidos no item.")
            return
        agora = time.monotonic()
        th_cur = getattr(self.main_window, "thread_carregamento", None)
        if series_id == self._series_id_carregando and th_cur is not None and th_cur.isRunning(): return
        if series_id == self.store.active_series_id and (agora - self._ultimo_clique_serie[1]) < 0.45 and self._ultimo_clique_serie[0] == series_id: return
        self._ultimo_clique_serie = (str(series_id), agora)
        tmr_def = getattr(self.main_window, "_deferred_render_timer", None)
        if tmr_def is not None:
            try: tmr_def.stop()
            except Exception: pass

        if series_id in getattr(self.main_window, "cache_series", {}):
            self.sinal_status_mensagem.emit("⚡ Série em CACHE! Troca instantânea.")
            res_ram = self.main_window.cache_series[series_id]
            profiler = get_load_profiler()
            tid_ram = profiler.begin_series_load(
                series_id, modality=str((res_ram[3] or {}).get("Modality", "") if len(res_ram) > 3 else ""), cache_status="ram_hit",
            )
            np_r: Any = res_ram[2] if len(res_ram) > 2 else None
            shape_r = tuple(int(x) for x in np_r.shape) if (np_r is not None and hasattr(np_r, "shape")) else ()
            profiler.record_series_stage(tid_ram, "cache_lookup", 0.0, "RAM cache hit", cache_status="ram_hit")
            profiler.record_series_stage(
                tid_ram, "pixel_decode", 0.0, "path=ram_cache", decode_path="ram_cache",
                num_slices=int(shape_r[0]) if shape_r else 1, shape=shape_r, dtype=str(getattr(np_r, "dtype", "")),
            )
            self.on_carregamento_concluido(res_ram, series_id, trace_id=tid_ram)
            return

        if series_id in self.main_window.thread_manager.threads_prefetch:
            thread_bg = self.main_window.thread_manager.threads_prefetch[series_id]
            if thread_bg.isRunning():
                self._iniciar_carga_foreground()
                thread_bg.setPriority(QThread.Priority.HighPriority)
                self.sinal_status_mensagem.emit("🔄 Acelerando carregamento em background...")
                self.sinal_cursor_espera.emit(True)
                try:
                    thread_bg.prefetch_concluido.disconnect()
                except (TypeError, RuntimeError):
                    pass
                tid_pf = get_load_profiler().begin_series_load(series_id, cache_status="prefetch_promoted")
                thread_bg.prefetch_concluido.connect(
                    lambda res, sid=series_id, tid=tid_pf: self.prefetch.on_prefetch_promovido(
                        res, sid, lambda r, s: self.on_carregamento_concluido(r, s, trace_id=tid)
                    )
                )
                return

        self.sinal_status_mensagem.emit("Carregando série...")
        self.sinal_cursor_espera.emit(True)
        cn = getattr(self.main_window, "coordenador_navegacao", None)
        if cn is not None:
            for attr_nav in ("navegador_2d", "navegador_3d"):
                if hasattr(cn, attr_nav):
                    getattr(cn, attr_nav).atualizar_metadados_hud("CARREGANDO SÉRIE ALTA RESOLUÇÃO...")

        arquivos = list(dados.get("files") or [])
        if not arquivos:
            self.sinal_cursor_espera.emit(False); self.sinal_status_mensagem.emit("Erro: Lista de arquivos da série vazia.")
            return
        self._iniciar_thread_carregamento(arquivos, series_id, slice_index=dados.get("slice_index"))
