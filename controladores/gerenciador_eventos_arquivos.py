# -*- coding: utf-8 -*-
from __future__ import annotations

import gc
import logging
import os
from typing import Any, Dict, List, Optional, Tuple

from PyQt6.QtCore import QObject, Qt, QThread, QTimer, pyqtSignal

from carregamento import CoordenadorCarregamento
from carregamento.controlador_arquivos import ControladorArquivos
from carregamento.threads_carregamento import ThreadCarregamento
from controladores.utils_disco import detectar_unidades_opticas
from core.memory_cache import MemoryBudgetCache
from core.protocols import ViewerShellProtocol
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
    def __init__(
        self,
        main_window: ViewerShellProtocol,
        store: Optional[ViewerStore] = None,
    ) -> None:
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

    def _obter_task_runner(self) -> TaskRunner:
        runner = getattr(self.main_window, "task_runner", None)
        if isinstance(runner, TaskRunner):
            return runner
        if self._fallback_runner is None:
            self._fallback_runner = TaskRunner(self)
        return self._fallback_runner

    def cancelar_operacao_atual(self) -> None:
        """Cancela cooperativamente a tarefa de I/O em execução (scan, ZIP, exportação)."""
        self._cancelar_operacao = True
        if self._active_task is not None:
            self._active_task.cancel()

    def detectar_unidades_cd(self) -> List[str]:
        """Detecta unidades ópticas (CD/DVD) ou mídias com DICOMDIR montadas no sistema."""
        return detectar_unidades_opticas()

    def _iniciar_carregamento_primeira_serie(self, series: List[Dict[str, Any]], msg_status: str) -> None:
        self._popular_lista_series(series)
        self.sinal_status_mensagem.emit(msg_status)

        primeira_serie_id = series[0]["SeriesID"]
        coordenador = CoordenadorCarregamento()

        self.main_window.thread_carregamento = ThreadCarregamento(
            coordenador, series[0]["Files"], primeira_serie_id, slice_index=series[0].get("SliceIndex")
        )
        self.main_window.thread_carregamento.resultado.connect(
            lambda res, sid=primeira_serie_id: self.on_carregamento_concluido(res, sid)
        )
        self.main_window.thread_carregamento.erro_carregamento.connect(self.on_carregamento_erro)
        self.main_window.thread_manager.active_threads.append(self.main_window.thread_carregamento)
        self.main_window.thread_carregamento.finished.connect(
            lambda t=self.main_window.thread_carregamento: self.main_window.thread_manager.cleanup_thread(t)
        )
        self.main_window.thread_carregamento.finished.connect(self.main_window.thread_carregamento.deleteLater)
        self.main_window.thread_carregamento.start()

    def carregar_diretorio_dicom(self, diretorio: str) -> None:
        if not diretorio:
            return

        self._cancelar_operacao = False
        self.sinal_status_mensagem.emit(f"Escaneando diretório: {diretorio}...")
        self.sinal_progresso_escanear.emit(0, 100)

        def _worker_scan(ctx: TaskContext) -> List[Dict[str, Any]]:
            def _cb(atual: int, total: int) -> bool:
                if ctx.is_cancelled:
                    return False
                return ctx.report_progress(atual, max(1, total))

            series = self.controlador_arquivos.escanear_dicom(diretorio, progress_callback=_cb)
            ctx.check_cancelled()
            return series

        handle = self._obter_task_runner().submit(_worker_scan, name="scan_dicom_dir")
        self._active_task = handle

        def _on_ok(series: Any) -> None:
            self._active_task = None
            self.sinal_fim_progresso.emit()
            if not series:
                self.sinal_status_mensagem.emit("Nenhuma série DICOM válida encontrada no diretório.")
                return
            self.main_window.diretorio_ativo = diretorio
            self.main_window.series_carregadas = series
            self.store.set_series_list(diretorio, series)
            self._iniciar_carregamento_primeira_serie(series, "Carregando série DICOM em alta velocidade...")

        def _on_cancel() -> None:
            self._active_task = None
            self.sinal_fim_progresso.emit()
            self.sinal_status_mensagem.emit("Escaneamento cancelado pelo usuário.")

        def _on_err(msg: str) -> None:
            self._active_task = None
            self.sinal_fim_progresso.emit()
            logger.error("Erro ao analisar diretório DICOM: %s", msg)
            self.sinal_status_mensagem.emit(f"Erro ao analisar diretório DICOM: {msg}")
            self.sinal_erro.emit("Erro ao Escanear Pasta DICOM", msg)

        handle.signals.progress.connect(lambda atual, total, _m: self.sinal_progresso_escanear.emit(atual, total))
        handle.signals.finished.connect(_on_ok)
        handle.signals.cancelled.connect(_on_cancel)
        handle.signals.error.connect(_on_err)

    def carregar_arquivo_zip(self, caminho_zip: str) -> None:
        if not caminho_zip or not os.path.exists(caminho_zip):
            return

        self._cancelar_operacao = False
        self.sinal_status_mensagem.emit(f"Extraindo e escaneando arquivo ZIP: {caminho_zip}...")
        self.sinal_progresso_escanear.emit(0, 100)

        def _worker_zip(ctx: TaskContext) -> Tuple[List[Dict[str, Any]], Any]:
            def _cb(atual: int, total: int) -> bool:
                if ctx.is_cancelled:
                    return False
                return ctx.report_progress(atual, max(1, total))

            res = self.controlador_arquivos.descompactar_zip(
                caminho_zip,
                progress_callback=_cb,
                check_cancel=lambda: ctx.is_cancelled,
            )
            ctx.check_cancelled()
            return res

        handle = self._obter_task_runner().submit(_worker_zip, name="extract_zip")
        self._active_task = handle

        def _on_ok(resultado: Any) -> None:
            self._active_task = None
            self.sinal_fim_progresso.emit()
            series, temp_dir = resultado
            if not series or not temp_dir:
                self.sinal_status_mensagem.emit("Nenhuma série DICOM válida encontrada no arquivo ZIP.")
                return

            if not hasattr(self.main_window, "temp_dirs"):
                self.main_window.temp_dirs = []
            self.main_window.temp_dirs.append(temp_dir)

            self.main_window.diretorio_ativo = temp_dir.name
            self.main_window.series_carregadas = series
            self.sinal_cursor_espera.emit(True)
            self._iniciar_carregamento_primeira_serie(series, "Carregando série DICOM extraída do ZIP...")

        def _on_cancel() -> None:
            self._active_task = None
            self.sinal_fim_progresso.emit()
            self.sinal_status_mensagem.emit("Extração do arquivo ZIP cancelada pelo usuário.")

        def _on_err(msg: str) -> None:
            self._active_task = None
            self.sinal_fim_progresso.emit()
            logger.error("Erro ao carregar ZIP: %s", msg)
            self.sinal_status_mensagem.emit(f"Erro ao carregar arquivo ZIP: {msg}")
            self.sinal_erro.emit("Erro no Carregamento de ZIP", msg)

        handle.signals.progress.connect(lambda atual, total, _m: self.sinal_progresso_escanear.emit(atual, total))
        handle.signals.finished.connect(_on_ok)
        handle.signals.cancelled.connect(_on_cancel)
        handle.signals.error.connect(_on_err)

    def carregar_arquivo_nrrd(self, caminho_nrrd: str) -> None:
        if not caminho_nrrd or not os.path.exists(caminho_nrrd):
            return

        self.sinal_status_mensagem.emit(f"Carregando volume: {caminho_nrrd}...")
        self.sinal_cursor_espera.emit(True)

        def _worker_nrrd(ctx: TaskContext) -> Any:
            ctx.check_cancelled()
            return self.controlador_arquivos.carregar_nrrd(caminho_nrrd)

        handle = self._obter_task_runner().submit(_worker_nrrd, name="load_nrrd")
        self._active_task = handle

        def _on_ok(sitk_img: Any) -> None:
            self._active_task = None
            self.sinal_cursor_espera.emit(False)
            self.main_window.gerenciador_processamento.on_subtracao_concluida(sitk_img)
            self.sinal_status_mensagem.emit(f"Volume carregado com sucesso: {caminho_nrrd}")

        def _on_cancel() -> None:
            self._active_task = None
            self.sinal_cursor_espera.emit(False)
            self.sinal_status_mensagem.emit("Carregamento de volume cancelado.")

        def _on_err(msg: str) -> None:
            self._active_task = None
            self.sinal_cursor_espera.emit(False)
            logger.error("Erro ao carregar volume NRRD/NIfTI: %s", msg)
            self.sinal_status_mensagem.emit(f"Erro ao carregar volume: {msg}")
            self.sinal_erro.emit("Erro ao Carregar Volume", msg)

        handle.signals.finished.connect(_on_ok)
        handle.signals.cancelled.connect(_on_cancel)
        handle.signals.error.connect(_on_err)

    def _popular_lista_series(self, series: List[Dict[str, Any]]) -> None:
        if hasattr(self.main_window, "popular_lista_series_ui"):
            self.main_window.popular_lista_series_ui(series)

    def anonimizar_e_exportar(
        self,
        series_alvo: List[Dict[str, Any]],
        diretorio_destino: str,
        exportar_todas: bool,
        preservar_uids: bool = False,
    ) -> None:
        total_arquivos = sum(len(s["Files"]) for s in series_alvo if s and "Files" in s)
        if total_arquivos == 0:
            self.sinal_status_mensagem.emit("Nenhum arquivo DICOM encontrado para anonimizar.")
            return

        self._cancelar_operacao = False
        diretorio_ativo = getattr(self.main_window, "diretorio_ativo", "")
        self.sinal_progresso_exportar.emit(0, total_arquivos)

        def _worker_anon(ctx: TaskContext) -> bool:
            def _progress_cb(valor: int) -> None:
                ctx.report_progress(valor, total_arquivos)

            sucesso = self.controlador_arquivos.anonimizar_e_exportar(
                series_alvo=series_alvo,
                diretorio_ativo=diretorio_ativo,
                diretorio_destino=diretorio_destino,
                exportar_todas=exportar_todas,
                progress_callback=_progress_cb,
                check_canceled=lambda: ctx.is_cancelled,
                preservar_uids=preservar_uids,
            )
            if ctx.is_cancelled:
                raise TaskCancelledError("Anonimização cancelada.")
            return sucesso

        handle = self._obter_task_runner().submit(_worker_anon, name="anonymize_ps315")
        self._active_task = handle

        def _on_ok(sucesso: Any) -> None:
            self._active_task = None
            self.sinal_fim_progresso.emit()
            if sucesso:
                self.sinal_status_mensagem.emit(f"Anonimização PS3.15 concluída com sucesso em: {diretorio_destino}")
            else:
                self.sinal_status_mensagem.emit("Falha parcial ao anonimizar os arquivos.")

        def _on_cancel() -> None:
            self._active_task = None
            self.sinal_fim_progresso.emit()
            self.sinal_status_mensagem.emit("Anonimização cancelada pelo usuário.")

        def _on_err(msg: str) -> None:
            self._active_task = None
            self.sinal_fim_progresso.emit()
            logger.error("Erro na anonimização assíncrona: %s", msg)
            self.sinal_status_mensagem.emit(f"Erro no processo de anonimização: {msg}")
            self.sinal_erro.emit("Erro de Anonimização", msg)

        handle.signals.progress.connect(lambda atual, total, _m: self.sinal_progresso_exportar.emit(atual, total))
        handle.signals.finished.connect(_on_ok)
        handle.signals.cancelled.connect(_on_cancel)
        handle.signals.error.connect(_on_err)

    def _sincronizar_buffers_vivos(self, active_series_id: str = "") -> None:
        """
        Mantém `buffers_vivos` estritamente alinhado ao LRU `cache_series` e às
        telas dinâmicas visíveis, eliminando o vazamento contínuo de RAM.
        """
        buffers = getattr(self.main_window, "buffers_vivos", None)
        if not isinstance(buffers, dict):
            return

        chaves_protegidas = set(getattr(self.main_window, "cache_series", {}).keys())
        if active_series_id:
            chaves_protegidas.add(active_series_id)

        coord_exib = getattr(self.main_window, "coordenador_exibicao", None)
        layout_ativo = getattr(coord_exib, "widget_layout_ativo", None) if coord_exib else None
        visoes = getattr(layout_ativo, "visoes", {}) if layout_ativo else {}
        for nome_visao in visoes.keys():
            chaves_protegidas.add(nome_visao)

        for k in list(buffers.keys()):
            if k not in chaves_protegidas:
                buffers.pop(k, None)

    def _registrar_cache_serie(
        self,
        series_id: str,
        resultado_tupla: Tuple[Any, Any, Any, Dict[str, Any]],
        is_active: bool = False,
        pin_owner: Optional[str] = None,
    ) -> None:
        cache = getattr(self.main_window, "cache_series", None)
        if isinstance(cache, MemoryBudgetCache):
            np_arr = resultado_tupla[2] if len(resultado_tupla) > 2 else None
            nbytes = int(np_arr.nbytes) if hasattr(np_arr, "nbytes") else None
            owner = pin_owner if pin_owner is not None else ("active" if is_active else None)
            cache.put(series_id, resultado_tupla, nbytes=nbytes, pin_owner=owner)
        else:
            if not isinstance(cache, dict):
                self.main_window.cache_series = {}
                cache = self.main_window.cache_series
            if series_id in cache:
                del cache[series_id]
            cache[series_id] = resultado_tupla
            while len(cache) > 3:
                oldest_key = next(iter(cache))
                if is_active and oldest_key == series_id and len(cache) > 1:
                    val = cache.pop(oldest_key)
                    cache[oldest_key] = val
                    continue
                del cache[oldest_key]

        self._sincronizar_buffers_vivos(active_series_id=series_id if is_active else "")

    def on_carregamento_erro(self, msg: str) -> None:
        self.sinal_cursor_espera.emit(False)
        logger.error("Falha no carregamento de série DICOM: %s", msg)
        self.sinal_erro.emit("Aviso de Carregamento", f"Falha ao carregar a série:\n{msg}")
        self.sinal_status_mensagem.emit("Erro durante carregamento multithread.")

    def on_carregamento_concluido(
        self, resultado_tupla: Tuple[Any, Any, Any, Dict[str, Any]], series_id: str
    ) -> None:
        self.sinal_cursor_espera.emit(False)
        vtk_image, sitk_image, np_view, prop_dicom = resultado_tupla

        self.main_window._sitk_img_ref = sitk_image
        self.main_window._np_view_ref = np_view
        self.main_window.vtk_image_ativa = vtk_image
        self.main_window._prop_dicom_ref = prop_dicom

        if not hasattr(self.main_window, "buffers_vivos"):
            self.main_window.buffers_vivos = {}
        self.main_window.buffers_vivos[series_id] = (sitk_image, np_view, vtk_image)

        try:
            from carregamento.carregamento_dicom import verificar_integridade_fase
            from vtkmodules.util import numpy_support
            import numpy as np

            is_mr = prop_dicom.get("Modality", "") == "MR"

            if is_mr:
                log_auditoria = f"Série: {series_id} | Ressonância (MR) detectada."
                logger.info(log_auditoria)
                self.sinal_status_mensagem.emit(log_auditoria)
            else:
                scalars = vtk_image.GetPointData().GetScalars()
                media_hu = 0.0
                if scalars is not None:
                    np_arr = numpy_support.vtk_to_numpy(scalars)
                    dims = vtk_image.GetDimensions()
                    np_vol = np_arr.reshape((dims[2], dims[1], dims[0]))
                    cz, cy, cx = dims[2] // 2, dims[1] // 2, dims[0] // 2
                    rz, ry, rx = 5, 5, 5
                    sample = np_vol[
                        max(0, cz - rz) : min(dims[2], cz + rz + 1),
                        max(0, cy - ry) : min(dims[1], cy + ry + 1),
                        max(0, cx - rx) : min(dims[0], cx + rx + 1),
                    ]
                    if sample.size > 0:
                        media_hu = float(np.mean(sample))

                log_auditoria = f"Série: {series_id} | Densidade central estimada: {media_hu:.2f} HU"
                logger.info(log_auditoria)
                self.sinal_status_mensagem.emit(log_auditoria)

                nome_fase_esperada = "Pré-Contraste" if "_PRE" in series_id or "PRE" in series_id.upper() else "Outra"
                alerta = verificar_integridade_fase(vtk_image, nome_fase_esperada, series_id)
                if alerta:
                    logger.warning(alerta)
                    self.sinal_status_mensagem.emit(f"⚠️ {alerta}")
                    self.sinal_erro.emit("Alerta de Auditoria Médica", alerta)
        except Exception as exc:
            logger.debug("Auditoria rápida de fase ignorada: %s", exc)

        if hasattr(self.main_window, "coordenador_navegacao") and self.main_window.coordenador_navegacao is not None:
            coord_nav = self.main_window.coordenador_navegacao
            if hasattr(coord_nav, "volume_original_bisturi"):
                delattr(coord_nav, "volume_original_bisturi")
            if hasattr(coord_nav, "limpar_bisturi_todas_telas"):
                coord_nav.limpar_bisturi_todas_telas(render=False)
            else:
                coord_nav.pontos_corte = []
                coord_nav.renderer_corte = None
            if hasattr(coord_nav, "atualizar_volume_referencia"):
                coord_nav.atualizar_volume_referencia(vtk_image)
            if hasattr(coord_nav, "coordenador_medidas") and coord_nav.coordenador_medidas:
                for med in list(coord_nav.coordenador_medidas.medidas):
                    coord_nav.coordenador_medidas.remover_medida(med)

            coord_nav.navegador_2d.update_volume_data(vtk_image)
            coord_nav.navegador_3d.update_volume_data(vtk_image)

            if hasattr(coord_nav, "operador_projecao"):
                coord_nav.operador_projecao.bounds = vtk_image.GetBounds()
        else:
            from core.protocols import as_qobject
            from navegacao import CoordenadorNavegacao

            self.main_window.coordenador_navegacao = CoordenadorNavegacao(
                as_qobject(self.main_window), viewer_host=self.main_window
            )
            self.main_window.coordenador_navegacao.inicializar_visualizacao(
                vtk_image,
                self.main_window.coordenador_exibicao.widget_layout_ativo.visoes,
                janelamento_callback=self.main_window.gerenciador_ferramentas.on_mouse_janelamento_changed,
                espessura_callback=self.main_window.gerenciador_ferramentas.on_mouse_espessura_changed,
            )

        from exibicao.formatador_hud import formatar_texto_hud
        from core.hanging_protocols import HangingProtocolEngine

        # Enriquece metadados da série ativa com informações de descrição/espessura do scanner
        series_carregadas = list(getattr(self.main_window, "series_carregadas", []) or [])
        serie_meta = next((s for s in series_carregadas if s.get("SeriesID") == series_id), None)
        meta_enriquecida: Dict[str, Any] = dict(prop_dicom or {})
        meta_enriquecida.setdefault("SeriesID", series_id)
        if serie_meta is not None:
            for campo in ("Description", "Modality", "SliceThickness", "StudyDescription", "Number"):
                if campo not in meta_enriquecida or not meta_enriquecida.get(campo):
                    if serie_meta.get(campo):
                        meta_enriquecida[campo] = serie_meta[campo]
        self.main_window._prop_dicom_ref = meta_enriquecida
        self.store.set_active_series(series_id, meta_enriquecida)

        hud_texto = formatar_texto_hud(meta_enriquecida)
        coord_nav_ini = self.main_window.coordenador_navegacao
        nav2d = coord_nav_ini.navegador_2d
        nav2d.atualizar_metadados_hud(hud_texto)
        if hasattr(coord_nav_ini, "definir_hud_3d"):
            coord_nav_ini.definir_hud_3d(hud_texto)
        else:
            coord_nav_ini.navegador_3d.atualizar_metadados_hud(hud_texto)
        if hasattr(nav2d, "definir_contexto_serie"):
            nav2d.definir_contexto_serie(meta_enriquecida)

        try:
            if hasattr(self.main_window, "label_boas_vindas") and self.main_window.label_boas_vindas is not None:
                self.main_window.label_boas_vindas.hide()
                self.main_window.label_boas_vindas.deleteLater()
                self.main_window.label_boas_vindas = None
        except RuntimeError:
            self.main_window.label_boas_vindas = None

        if hasattr(self.main_window, "coordenador_exibicao"):
            self.main_window.coordenador_exibicao.show()

        self.main_window.modo_projecao_atual = "Normal"
        if hasattr(self.main_window, "spin_espessura") and self.main_window.spin_espessura is not None:
            self.main_window.spin_espessura.blockSignals(True)
            self.main_window.spin_espessura.setValue(0)
            self.main_window.spin_espessura.blockSignals(False)
        if hasattr(self.main_window.coordenador_navegacao, "operador_projecao"):
            self.main_window.coordenador_navegacao.operador_projecao.aplicar_projecao_global("Normal", 0.0)
        if hasattr(nav2d, "atualizar_projecao_overlay"):
            nav2d.atualizar_projecao_overlay("Normal", 0.0)

        protocolo = HangingProtocolEngine().select_protocol(series_carregadas, meta_enriquecida)

        if hasattr(self.main_window, "coordenador_exibicao") and hasattr(
            self.main_window.coordenador_exibicao, "widget_layout_ativo"
        ):
            self.main_window.coordenador_exibicao.show()
            self.main_window.setCentralWidget(self.main_window.coordenador_exibicao)

            if not getattr(self.main_window, "_layout_explicitamente_escolhido", False):
                logger.info("Hanging Protocol selecionado: %s -> %s", protocolo.id, protocolo.layout_mode)
                if protocolo.layout_mode in ("1-up", "3-up", "4-up", "3d"):
                    self.main_window.gerenciador_layouts.on_visualizacao_changed(protocolo.layout_mode)
                else:
                    self.main_window.gerenciador_layouts.alterar_layout_modo(protocolo.layout_mode)

                # Sincronização automática (ex.: RM multiparamétrica 2x2)
                if hasattr(self.main_window, "btn_sync_scroll") and self.main_window.btn_sync_scroll is not None:
                    self.main_window.btn_sync_scroll.setChecked(protocolo.sync_scroll)
                else:
                    self.main_window.gerenciador_layouts.on_sync_scroll_toggled(protocolo.sync_scroll)

                # Em RM 2x2, preenche os demais quadrantes com sequências diagnósticas prioritárias
                if protocolo.layout_mode == "2x2" and len(series_carregadas) >= 2:
                    layout_dyn = self.main_window.coordenador_exibicao.widget_layout_ativo
                    visoes_dyn = list(getattr(layout_dyn, "visoes", {}).values())
                    selecionadas = HangingProtocolEngine.select_series_for_multiview(
                        series_carregadas, max_slots=len(visoes_dyn)
                    )
                    outras = [s for s in selecionadas if s.get("SeriesID") != series_id]
                    for quad_alvo, serie_extra in zip(visoes_dyn[1:], outras):
                        dados_extra = {
                            "id": serie_extra.get("SeriesID"),
                            "dir": serie_extra.get("Directory"),
                            "files": serie_extra.get("Files", []),
                        }
                        self.carregar_serie_no_quadrante(dados_extra, quad_alvo)

        modalidade = meta_enriquecida.get("Modality", "")
        is_mr_ui = modalidade == "MR"
        ww_3d, wl_3d = 500.0, 150.0
        if protocolo.default_preset and not is_mr_ui:
            self.main_window.gerenciador_ferramentas.aplicar_preset_por_nome(protocolo.default_preset)
            from ui.config_presets import obter_preset_clinico

            p_cfg = obter_preset_clinico(protocolo.default_preset)
            if p_cfg:
                ww_3d, wl_3d = float(p_cfg["ww"]), float(p_cfg["wl"])
        elif "WindowWidth" in meta_enriquecida and "WindowCenter" in meta_enriquecida:
            ww_3d = float(meta_enriquecida["WindowWidth"])
            wl_3d = float(meta_enriquecida["WindowCenter"])
            QTimer.singleShot(
                200, lambda w=ww_3d, l=wl_3d: self.main_window.gerenciador_ferramentas.aplicar_ww_wl(w, l)
            )
        elif not is_mr_ui:
            self.main_window.gerenciador_ferramentas.aplicar_preset_por_nome("angio_tc")

        coord_nav_atual = self.main_window.coordenador_navegacao
        if coord_nav_atual is not None:
            if protocolo.preset_3d in ("angio", "dsa", "anatomico"):
                if hasattr(coord_nav_atual, "definir_preset_3d"):
                    coord_nav_atual.definir_preset_3d(protocolo.preset_3d)
                elif hasattr(coord_nav_atual, "navegador_3d") and coord_nav_atual.navegador_3d:
                    if protocolo.preset_3d == "angio":
                        coord_nav_atual.navegador_3d.aplicar_preset_angio()
                    elif protocolo.preset_3d == "dsa":
                        coord_nav_atual.navegador_3d.aplicar_preset_dsa()
                    elif protocolo.preset_3d == "anatomico":
                        coord_nav_atual.navegador_3d.aplicar_preset_3d_anatomico()
            else:
                if hasattr(coord_nav_atual, "definir_transfer_3d"):
                    coord_nav_atual.definir_transfer_3d(ww_3d, wl_3d, is_mr=is_mr_ui)
                elif hasattr(coord_nav_atual, "navegador_3d") and coord_nav_atual.navegador_3d:
                    coord_nav_atual.navegador_3d.atualizar_transfer_functions(ww_3d, wl_3d, is_mr=is_mr_ui)

        if coord_nav_atual is not None and hasattr(coord_nav_atual, "navegador_2d"):
            if hasattr(coord_nav_atual.navegador_2d, "atualizar_todos_overlays"):
                coord_nav_atual.navegador_2d.atualizar_todos_overlays()

        if hasattr(self.main_window.coordenador_exibicao.widget_layout_ativo, "visoes"):
            from exibicao.hardware_profile import (
                detect_hardware_profile,
                get_active_hardware_profile,
                is_profile_pending,
            )

            primeiro_visivel = None
            primeiro_rw_renderizado = None
            for _visao_nome, quadrante in self.main_window.coordenador_exibicao.widget_layout_ativo.visoes.items():
                if not quadrante.isHidden() and primeiro_visivel is None:
                    primeiro_visivel = quadrante
                interactor = getattr(quadrante, "interactor", None)
                if interactor is not None and interactor.GetRenderWindow():
                    rw = interactor.GetRenderWindow()
                    rw.Render()
                    if not quadrante.isHidden() and primeiro_rw_renderizado is None:
                        primeiro_rw_renderizado = rw
            if primeiro_rw_renderizado is not None and is_profile_pending(get_active_hardware_profile()):
                detect_hardware_profile(primeiro_rw_renderizado)
            if primeiro_visivel is not None and hasattr(self.main_window, "gerenciador_layouts"):
                self.main_window.gerenciador_layouts.definir_quadrante_ativo(primeiro_visivel)

        dim = vtk_image.GetDimensions()
        info_msg = f"Série carregada: {series_id} | Resolução: {dim[0]}x{dim[1]}x{dim[2]}"
        self.sinal_status_mensagem.emit(info_msg)

        def _deferred_update_3d() -> None:
            if hasattr(self.main_window, "coordenador_navegacao") and hasattr(
                self.main_window.coordenador_navegacao, "navegador_3d"
            ):
                if self.main_window.coordenador_navegacao.navegador_3d.volume_ator:
                    mapper_3d = self.main_window.coordenador_navegacao.navegador_3d.volume_ator.GetMapper()
                    if mapper_3d:
                        mapper_3d.Update()
            if hasattr(self.main_window, "coordenador_exibicao") and hasattr(
                self.main_window.coordenador_exibicao, "widget_layout_ativo"
            ):
                if hasattr(self.main_window.coordenador_exibicao.widget_layout_ativo, "visoes"):
                    if "3D" in self.main_window.coordenador_exibicao.widget_layout_ativo.visoes:
                        quad_3d = self.main_window.coordenador_exibicao.widget_layout_ativo.visoes["3D"]
                        inter_3d = getattr(quad_3d, "interactor", None)
                        if inter_3d is not None and inter_3d.GetRenderWindow():
                            inter_3d.GetRenderWindow().Render()

        QTimer.singleShot(100, _deferred_update_3d)

        self._registrar_cache_serie(series_id, resultado_tupla, is_active=True)
        self._iniciar_cache_preditivo(series_id)

    def carregar_serie_selecionada(self, item: Any) -> None:
        if not item or not hasattr(self.main_window, "series_carregadas") or not self.main_window.series_carregadas:
            return

        dados = item.data(Qt.ItemDataRole.UserRole)
        if not dados or not isinstance(dados, dict):
            return

        if hasattr(self.main_window, "coordenador_exibicao") and hasattr(
            self.main_window.coordenador_exibicao, "widget_layout_ativo"
        ):
            class_name = type(self.main_window.coordenador_exibicao.widget_layout_ativo).__name__
            if class_name == "LayoutDinamico":
                self.main_window._layout_explicitamente_escolhido = False
                if hasattr(self.main_window, "gerenciador_layouts"):
                    self.main_window.gerenciador_layouts.on_layout_selecionado("MPR")
                    self.main_window.gerenciador_layouts.on_visualizacao_changed("1-up")

        if dados.get("virtual"):
            self.sinal_status_mensagem.emit("Carregando Série Virtual instantaneamente...")
            self.main_window.gerenciador_processamento.on_subtracao_concluida(dados["sitk_image"])

            nome_serie = item.text()
            if "[SUB]" in nome_serie:
                if hasattr(self.main_window, "coordenador_navegacao") and hasattr(
                    self.main_window.coordenador_navegacao, "navegador_3d"
                ):
                    self.main_window.coordenador_navegacao.navegador_3d.aplicar_preset_angio()
            return

        series_id = dados.get("id")
        diretorio_serie = dados.get("dir")

        if not series_id or not diretorio_serie:
            self.sinal_status_mensagem.emit("Erro: Dados da série inválidos no item.")
            return

        if series_id in getattr(self.main_window, "cache_series", {}):
            self.sinal_status_mensagem.emit("⚡ Série em CACHE! Troca instantânea.")
            self.on_carregamento_concluido(self.main_window.cache_series[series_id], series_id)
            return

        if series_id in self.main_window.thread_manager.threads_prefetch:
            thread_bg = self.main_window.thread_manager.threads_prefetch[series_id]
            if thread_bg.isRunning():
                thread_bg.setPriority(QThread.Priority.HighPriority)
                self.sinal_status_mensagem.emit("🔄 Acelerando carregamento em background...")
                self.sinal_cursor_espera.emit(True)

                try:
                    thread_bg.prefetch_concluido.disconnect()
                except (TypeError, RuntimeError):
                    pass
                thread_bg.prefetch_concluido.connect(
                    lambda res, sid=series_id: self._on_prefetch_promovido(res, sid)
                )
                return

        self.sinal_status_mensagem.emit("Carregando série...")
        self.sinal_cursor_espera.emit(True)

        if hasattr(self.main_window, "coordenador_navegacao") and self.main_window.coordenador_navegacao is not None:
            if hasattr(self.main_window.coordenador_navegacao, "navegador_2d"):
                self.main_window.coordenador_navegacao.navegador_2d.atualizar_metadados_hud(
                    "CARREGANDO SÉRIE ALTA RESOLUÇÃO..."
                )
            if hasattr(self.main_window.coordenador_navegacao, "navegador_3d"):
                self.main_window.coordenador_navegacao.navegador_3d.atualizar_metadados_hud(
                    "CARREGANDO SÉRIE ALTA RESOLUÇÃO..."
                )

        coordenador = CoordenadorCarregamento()
        arquivos = list(dados.get("files") or [])
        if not arquivos:
            self.sinal_cursor_espera.emit(False)
            self.sinal_status_mensagem.emit("Erro: Lista de arquivos da série vazia.")
            return
        self.main_window.thread_carregamento = ThreadCarregamento(coordenador, arquivos, series_id, slice_index=dados.get("slice_index"))
        self.main_window.thread_carregamento.resultado.connect(
            lambda res, sid=series_id: self.on_carregamento_concluido(res, sid)
        )
        self.main_window.thread_carregamento.erro_carregamento.connect(self.on_carregamento_erro)
        self.main_window.thread_manager.active_threads.append(self.main_window.thread_carregamento)
        self.main_window.thread_carregamento.finished.connect(
            lambda t=self.main_window.thread_carregamento: self.main_window.thread_manager.cleanup_thread(t)
        )
        self.main_window.thread_carregamento.finished.connect(self.main_window.thread_carregamento.deleteLater)
        self.main_window.thread_carregamento.start()

    def _iniciar_cache_preditivo(self, series_id_atual: str) -> None:
        if not hasattr(self.main_window, "list_series") or self.main_window.list_series is None:
            return

        prox_item = None
        for i in range(self.main_window.list_series.count()):
            item = self.main_window.list_series.item(i)
            dados = item.data(Qt.ItemDataRole.UserRole)
            if dados and dados.get("id") == series_id_atual:
                if i + 1 < self.main_window.list_series.count():
                    prox_item = self.main_window.list_series.item(i + 1)
                break

        if not prox_item:
            return

        dados_prox = prox_item.data(Qt.ItemDataRole.UserRole)
        if not dados_prox:
            return

        prox_id = dados_prox.get("id")
        arquivos = dados_prox.get("files")

        if not prox_id or not arquivos:
            return
        if prox_id in getattr(self.main_window, "cache_series", {}):
            return
        if prox_id in self.main_window.thread_manager.threads_prefetch:
            return

        cache = getattr(self.main_window, "cache_series", None)
        if isinstance(cache, MemoryBudgetCache):
            est_bytes = len(arquivos) * 512 * 512 * 2
            if not cache.can_prefetch(estimated_bytes=est_bytes):
                logger.info("Prefetch adiado para '%s' por orçamento de memória RAM.", prox_id)
                return

        coordenador = CoordenadorCarregamento()
        thread = ThreadCarregamento(
            coordenador, arquivos, prox_id, prefetch=True, slice_index=dados_prox.get("slice_index")
        )
        thread.prefetch_concluido.connect(self._on_prefetch_concluido)
        self.main_window.thread_manager.active_threads.append(thread)
        thread.finished.connect(lambda t=thread: self.main_window.thread_manager.cleanup_thread(t))
        thread.finished.connect(thread.deleteLater)

        self.main_window.thread_manager.threads_prefetch[prox_id] = thread
        thread.start(QThread.Priority.IdlePriority)

    def _on_prefetch_concluido(
        self, resultado_tupla: Tuple[Any, Any, Any, Dict[str, Any]], series_id: str
    ) -> None:
        self._registrar_cache_serie(series_id, resultado_tupla, is_active=False)
        self.main_window.thread_manager.threads_prefetch.pop(series_id, None)

    def _on_prefetch_promovido(
        self, resultado_tupla: Tuple[Any, Any, Any, Dict[str, Any]], series_id: str
    ) -> None:
        self.sinal_cursor_espera.emit(False)
        self._on_prefetch_concluido(resultado_tupla, series_id)
        self.on_carregamento_concluido(resultado_tupla, series_id)

    def carregar_serie_no_quadrante(self, dados_serie: Dict[str, Any], quadrante: Any) -> None:
        series_id = str(dados_serie.get("id") or "")

        if series_id and series_id in getattr(self.main_window, "cache_series", {}):
            tupla = self.main_window.cache_series[series_id]
            vtk_image = tupla[0]
            prop_dicom = tupla[3]
            nome_visao = quadrante.label.text()
            self.store.set_viewport_series(nome_visao, series_id)
            if isinstance(self.main_window.cache_series, MemoryBudgetCache):
                self.main_window.cache_series.pin(series_id, nome_visao)

            if getattr(self.main_window, "coordenador_navegacao", None) is None:
                from core.protocols import as_qobject
                from navegacao import CoordenadorNavegacao

                self.main_window.coordenador_navegacao = CoordenadorNavegacao(
                    as_qobject(self.main_window), viewer_host=self.main_window
                )
                self.main_window.coordenador_navegacao.inicializar_visualizacao(
                    vtk_image,
                    self.main_window.coordenador_exibicao.widget_layout_ativo.visoes,
                    janelamento_callback=self.main_window.gerenciador_ferramentas.on_mouse_janelamento_changed,
                    espessura_callback=self.main_window.gerenciador_ferramentas.on_mouse_espessura_changed,
                )
                if hasattr(self.main_window.coordenador_navegacao, "navegador_3d"):
                    self.main_window.coordenador_navegacao.navegador_3d.atualizar_transfer_functions(500.0, 150.0)

                if not hasattr(self.main_window, "buffers_vivos"):
                    self.main_window.buffers_vivos = {}
                self.main_window.buffers_vivos[nome_visao] = (tupla[1], tupla[2], vtk_image)
                return

            self.main_window.coordenador_navegacao.inicializar_tela_dinamica(
                nome_visao,
                vtk_image,
                quadrante,
                self.main_window.gerenciador_ferramentas.on_mouse_janelamento_changed,
                self.main_window.gerenciador_ferramentas.on_mouse_espessura_changed,
            )

            from exibicao.formatador_hud import formatar_texto_hud

            nav2d_dyn = self.main_window.coordenador_navegacao.navegador_2d
            nav2d_dyn.meta_actors[nome_visao].SetInput(formatar_texto_hud(prop_dicom))
            if hasattr(nav2d_dyn, "definir_contexto_serie"):
                nav2d_dyn.definir_contexto_serie(prop_dicom, visao=nome_visao)
            if hasattr(nav2d_dyn, "atualizar_overlays_viewport"):
                nav2d_dyn.atualizar_overlays_viewport(nome_visao)

            if not hasattr(self.main_window, "buffers_vivos"):
                self.main_window.buffers_vivos = {}
            self.main_window.buffers_vivos[nome_visao] = (tupla[1], tupla[2], vtk_image)

            QTimer.singleShot(100, gc.collect)
            return

        arquivos = dados_serie.get("files")
        if not arquivos:
            return

        coordenador = CoordenadorCarregamento()
        thread_isolada = ThreadCarregamento(coordenador, arquivos, series_id, slice_index=dados_serie.get("slice_index"))
        self.main_window.thread_manager.threads_isoladas.append(thread_isolada)

        def on_loaded(res: Tuple[Any, Any, Any, Dict[str, Any]], q: Any = quadrante) -> None:
            nome_visao = q.label.text()
            vtk_image, sitk_image, np_view, prop_dicom = res
            if series_id:
                self.store.set_viewport_series(nome_visao, series_id)
                self._registrar_cache_serie(series_id, res, is_active=False, pin_owner=nome_visao)

            if getattr(self.main_window, "coordenador_navegacao", None) is None:
                from core.protocols import as_qobject
                from navegacao import CoordenadorNavegacao

                self.main_window.coordenador_navegacao = CoordenadorNavegacao(
                    as_qobject(self.main_window), viewer_host=self.main_window
                )
                self.main_window.coordenador_navegacao.inicializar_visualizacao(
                    vtk_image,
                    self.main_window.coordenador_exibicao.widget_layout_ativo.visoes,
                    janelamento_callback=self.main_window.gerenciador_ferramentas.on_mouse_janelamento_changed,
                    espessura_callback=self.main_window.gerenciador_ferramentas.on_mouse_espessura_changed,
                )
                if hasattr(self.main_window.coordenador_navegacao, "navegador_3d"):
                    self.main_window.coordenador_navegacao.navegador_3d.atualizar_transfer_functions(500.0, 150.0)

                if not hasattr(self.main_window, "buffers_vivos"):
                    self.main_window.buffers_vivos = {}
                self.main_window.buffers_vivos[nome_visao] = (sitk_image, np_view, vtk_image)
                return

            self.main_window.coordenador_navegacao.inicializar_tela_dinamica(
                nome_visao,
                vtk_image,
                q,
                self.main_window.gerenciador_ferramentas.on_mouse_janelamento_changed,
                self.main_window.gerenciador_ferramentas.on_mouse_espessura_changed,
            )

            from exibicao.formatador_hud import formatar_texto_hud

            nav2d_dyn = self.main_window.coordenador_navegacao.navegador_2d
            nav2d_dyn.meta_actors[nome_visao].SetInput(formatar_texto_hud(prop_dicom))
            if hasattr(nav2d_dyn, "definir_contexto_serie"):
                nav2d_dyn.definir_contexto_serie(prop_dicom, visao=nome_visao)
            if hasattr(nav2d_dyn, "atualizar_overlays_viewport"):
                nav2d_dyn.atualizar_overlays_viewport(nome_visao)

            if not hasattr(self.main_window, "buffers_vivos"):
                self.main_window.buffers_vivos = {}
            self.main_window.buffers_vivos[nome_visao] = (sitk_image, np_view, vtk_image)

            QTimer.singleShot(100, gc.collect)

        thread_isolada.resultado.connect(on_loaded)
        thread_isolada.erro_carregamento.connect(self.on_carregamento_erro)
        self.main_window.thread_manager.active_threads.append(thread_isolada)
        thread_isolada.finished.connect(
            lambda t=thread_isolada: self.main_window.thread_manager.cleanup_thread(t)
        )
        thread_isolada.finished.connect(thread_isolada.deleteLater)
        thread_isolada.start()
