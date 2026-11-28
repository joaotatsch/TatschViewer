# -*- coding: utf-8 -*-
"""
Controlador de cache de séries em RAM (`MemoryBudgetCache` + `buffers_vivos`),
prefetch preditivo em baixa prioridade, drops em quadrantes dinâmicos e aplicação
de metadados/HUD/Hanging Protocols ao concluir carregamento de série.
"""
from __future__ import annotations

import gc
import logging
import time
from typing import Any, Callable, Dict, Optional, Tuple

from PyQt6 import sip
from PyQt6.QtCore import QObject, Qt, QThread, QTimer

from carregamento import CoordenadorCarregamento
from carregamento.threads_carregamento import ThreadCarregamento
from controladores.sincronizacao_exibicao import (
    enriquecer_hud_e_aplicar_protocolo,  # noqa: F401 (re-export)
)
from core.auto_windowing import inferir_janelamento_automatico
from core.io_gate import is_foreground_load_active
from core.load_profiler import get_load_profiler
from core.memory_cache import MemoryBudgetCache
from core.protocols import ViewerShellProtocol, as_qobject
from core.viewer_store import ViewerStore

logger = logging.getLogger(__name__)


def _qt_obj_vivo(obj: Any) -> bool:
    if obj is None:
        return False
    if isinstance(obj, QObject):
        try:
            return not bool(sip.isdeleted(obj))
        except Exception:
            return False
    return True


def _quadrante_ativo_no_layout(main_window: ViewerShellProtocol, quadrante: Any) -> bool:
    """Verifica se `quadrante` (e `label`/`interactor`) segue vivo e pertence ao layout ativo."""
    if not _qt_obj_vivo(quadrante):
        return False
    try:
        if not _qt_obj_vivo(getattr(quadrante, "label", None)) or not _qt_obj_vivo(getattr(quadrante, "interactor", None)):
            return False
    except RuntimeError:
        return False
    coord_exib = getattr(main_window, "coordenador_exibicao", None)
    layout_ativo = getattr(coord_exib, "widget_layout_ativo", None) if coord_exib is not None else None
    if layout_ativo is not None and not _qt_obj_vivo(layout_ativo):
        return False
    visoes = getattr(layout_ativo, "visoes", None) if layout_ativo is not None else None
    if isinstance(visoes, dict) and visoes:
        return any(v is quadrante for v in visoes.values())
    return True


class GerenciadorPrefetchECache:
    """Gerencia cache LRU/MemoryBudget, prefetch preditivo e drops em quadrantes dinâmicos."""

    def __init__(
        self,
        main_window: ViewerShellProtocol,
        store: ViewerStore,
        on_cursor_espera: Callable[[bool], None],
        on_erro_carregamento: Callable[[str], None],
    ) -> None:
        self.main_window, self.store = main_window, store
        self._on_cursor_espera, self._on_erro_carregamento = on_cursor_espera, on_erro_carregamento
        self._prefetch_pending_id: Optional[str] = None
        self._prefetch_timer = QTimer(as_qobject(main_window))
        self._prefetch_timer.setSingleShot(True)
        self._prefetch_timer.timeout.connect(self._disparar_prefetch_agendado)

    def cancelar_prefetch_agendado(self) -> None:
        self._prefetch_pending_id = None
        self._prefetch_timer.stop()

    def agendar_cache_preditivo(self, series_id_atual: str, delay_ms: int = 1200) -> None:
        self._prefetch_pending_id = series_id_atual
        self._prefetch_timer.start(max(100, int(delay_ms)))

    def _disparar_prefetch_agendado(self) -> None:
        sid, self._prefetch_pending_id = self._prefetch_pending_id, None
        if not sid: return
        if is_foreground_load_active():
            self.agendar_cache_preditivo(sid, delay_ms=600); return
        self.iniciar_cache_preditivo(sid)

    def sincronizar_buffers_vivos(self, active_series_id: str = "") -> None:
        buffers = getattr(self.main_window, "buffers_vivos", None)
        if not isinstance(buffers, dict):
            return
        chaves_protegidas = set(getattr(self.main_window, "cache_series", {}).keys())
        if active_series_id:
            chaves_protegidas.add(active_series_id)
        coord_exib = getattr(self.main_window, "coordenador_exibicao", None)
        layout_ativo = getattr(coord_exib, "widget_layout_ativo", None) if coord_exib else None
        for nome_visao in getattr(layout_ativo, "visoes", {}).keys() if layout_ativo else ():
            chaves_protegidas.add(nome_visao)
        for k in list(buffers.keys()):
            if k not in chaves_protegidas:
                buffers.pop(k, None)

    def registrar_cache_serie(
        self, series_id: str, resultado_tupla: Tuple[Any, Any, Any, Dict[str, Any]],
        is_active: bool = False, pin_owner: Optional[str] = None,
    ) -> None:
        cache = getattr(self.main_window, "cache_series", None)
        if isinstance(cache, MemoryBudgetCache):
            np_arr = resultado_tupla[2] if len(resultado_tupla) > 2 else None
            nbytes = int(np_arr.nbytes) if hasattr(np_arr, "nbytes") else None
            cache.put(series_id, resultado_tupla, nbytes=nbytes, pin_owner=pin_owner if pin_owner is not None else ("active" if is_active else None))
        else:
            if not isinstance(cache, dict):
                self.main_window.cache_series = {}
                cache = self.main_window.cache_series
            cache.pop(series_id, None)
            cache[series_id] = resultado_tupla
            while len(cache) > 3:
                oldest_key = next(iter(cache))
                if is_active and oldest_key == series_id and len(cache) > 1:
                    cache[oldest_key] = cache.pop(oldest_key)
                    continue
                del cache[oldest_key]
        self.sincronizar_buffers_vivos(active_series_id=series_id if is_active else "")

    def iniciar_cache_preditivo(self, series_id_atual: str) -> None:
        if is_foreground_load_active() or not getattr(self.main_window, "list_series", None):
            return
        prox_item, total_itens = None, self.main_window.list_series.count()
        for i in range(total_itens):
            dados = self.main_window.list_series.item(i).data(Qt.ItemDataRole.UserRole)
            if dados and dados.get("id") == series_id_atual:
                if i + 1 < total_itens:
                    prox_item = self.main_window.list_series.item(i + 1)
                break
        dados_prox = prox_item.data(Qt.ItemDataRole.UserRole) if prox_item else None
        if not dados_prox:
            return
        prox_id, arquivos = dados_prox.get("id"), dados_prox.get("files")
        if (
            not prox_id or not arquivos
            or prox_id in getattr(self.main_window, "cache_series", {})
            or prox_id in self.main_window.thread_manager.threads_prefetch
        ):
            return
        cache = getattr(self.main_window, "cache_series", None)
        if isinstance(cache, MemoryBudgetCache) and not cache.can_prefetch(estimated_bytes=len(arquivos) * 512 * 512 * 2):
            logger.info("Prefetch adiado para '%s' por orçamento de memória RAM.", prox_id)
            return
        thread = ThreadCarregamento(CoordenadorCarregamento(), arquivos, prox_id, prefetch=True, slice_index=dados_prox.get("slice_index"))
        profiler = get_load_profiler()
        profiler.mark_background_start("prefetch")
        thread.prefetch_concluido.connect(self.on_prefetch_concluido)
        self.main_window.thread_manager.active_threads.append(thread)
        thread.finished.connect(lambda: profiler.mark_background_end("prefetch"))
        thread.finished.connect(lambda t=thread: self.main_window.thread_manager.cleanup_thread(t))
        thread.finished.connect(thread.deleteLater)
        self.main_window.thread_manager.threads_prefetch[prox_id] = thread
        thread.start(QThread.Priority.IdlePriority)

    def on_prefetch_concluido(self, resultado_tupla: Tuple[Any, Any, Any, Dict[str, Any]], series_id: str) -> None:
        vtk_i, sitk_i, np_v, prop_pf = resultado_tupla
        tupla_isolada = (vtk_i, sitk_i, np_v, dict(prop_pf or {}))
        self.registrar_cache_serie(series_id, tupla_isolada, is_active=False)
        self.main_window.thread_manager.threads_prefetch.pop(series_id, None)

    def on_prefetch_promovido(
        self, resultado_tupla: Tuple[Any, Any, Any, Dict[str, Any]], series_id: str,
        on_concluido: Callable[[Tuple[Any, Any, Any, Dict[str, Any]], str], None],
    ) -> None:
        self._on_cursor_espera(False)
        self.on_prefetch_concluido(resultado_tupla, series_id)
        on_concluido(resultado_tupla, series_id)

    def _montar_volume_no_quadrante(
        self, quadrante: Any, series_id: str, resultado_tupla: Tuple[Any, Any, Any, Dict[str, Any]], from_cache: bool,
    ) -> None:
        if not _quadrante_ativo_no_layout(self.main_window, quadrante):
            if series_id and not from_cache: self.registrar_cache_serie(series_id, resultado_tupla, is_active=False)
            return
        try:
            nome_visao = quadrante.label.text()
        except RuntimeError:
            if series_id and not from_cache: self.registrar_cache_serie(series_id, resultado_tupla, is_active=False)
            return
        vtk_image, sitk_image, np_view, prop_dicom = resultado_tupla
        if series_id:
            self.store.set_viewport_series(nome_visao, series_id)
            if from_cache and isinstance(self.main_window.cache_series, MemoryBudgetCache):
                self.main_window.cache_series.pin(series_id, nome_visao)
            elif not from_cache:
                self.registrar_cache_serie(series_id, resultado_tupla, is_active=False, pin_owner=nome_visao)
        if not hasattr(self.main_window, "buffers_vivos"): self.main_window.buffers_vivos = {}
        if getattr(self.main_window, "coordenador_navegacao", None) is None:
            from navegacao import CoordenadorNavegacao

            self.main_window.coordenador_navegacao = CoordenadorNavegacao(as_qobject(self.main_window), viewer_host=self.main_window)
            self.main_window.coordenador_navegacao.inicializar_visualizacao(
                vtk_image, self.main_window.coordenador_exibicao.widget_layout_ativo.visoes,
                janelamento_callback=self.main_window.gerenciador_ferramentas.on_mouse_janelamento_changed,
                espessura_callback=self.main_window.gerenciador_ferramentas.on_mouse_espessura_changed,
            )
            if hasattr(self.main_window.coordenador_navegacao, "navegador_3d"):
                self.main_window.coordenador_navegacao.navegador_3d.atualizar_transfer_functions(500.0, 150.0)
            self.main_window.buffers_vivos[nome_visao] = (sitk_image, np_view, vtk_image)
            return
        try:
            self.main_window.coordenador_navegacao.inicializar_tela_dinamica(
                nome_visao, vtk_image, quadrante,
                self.main_window.gerenciador_ferramentas.on_mouse_janelamento_changed,
                self.main_window.gerenciador_ferramentas.on_mouse_espessura_changed,
            )
            from exibicao.formatador_hud import formatar_texto_hud

            nav2d_dyn = self.main_window.coordenador_navegacao.navegador_2d
            nav2d_dyn.meta_actors[nome_visao].SetInput(formatar_texto_hud(prop_dicom))
            if hasattr(nav2d_dyn, "definir_contexto_serie"): nav2d_dyn.definir_contexto_serie(prop_dicom, visao=nome_visao)
            if "WindowWidth" not in prop_dicom or "WindowCenter" not in prop_dicom:
                dec_q = inferir_janelamento_automatico(prop_dicom)
                if dec_q is not None:
                    prop_dicom["WindowWidth"], prop_dicom["WindowCenter"] = dec_q.window_width, dec_q.window_level
            if "WindowWidth" in prop_dicom and "WindowCenter" in prop_dicom:
                try: nav2d_dyn.atualizar_janelamento(nome_visao, float(prop_dicom["WindowWidth"]), float(prop_dicom["WindowCenter"]))
                except (TypeError, ValueError): pass
            if hasattr(nav2d_dyn, "atualizar_overlays_viewport"): nav2d_dyn.atualizar_overlays_viewport(nome_visao)
            inter = getattr(quadrante, "interactor", None)
            if inter is not None and _qt_obj_vivo(inter) and inter.GetRenderWindow(): inter.GetRenderWindow().Render()
        except RuntimeError:
            logger.debug("Quadrante '%s' destruído durante montagem de '%s'.", nome_visao, series_id)
            return
        self.main_window.buffers_vivos[nome_visao] = (sitk_image, np_view, vtk_image)
        QTimer.singleShot(100, gc.collect)

    def carregar_serie_no_quadrante(self, dados_serie: Dict[str, Any], quadrante: Any) -> None:
        if not _quadrante_ativo_no_layout(self.main_window, quadrante):
            return
        series_id = str(dados_serie.get("id") or "")
        if series_id and series_id in getattr(self.main_window, "cache_series", {}):
            self._montar_volume_no_quadrante(quadrante, series_id, self.main_window.cache_series[series_id], from_cache=True)
            return
        arquivos = dados_serie.get("files")
        if not arquivos:
            return
        thread_isolada = ThreadCarregamento(CoordenadorCarregamento(), arquivos, series_id, slice_index=dados_serie.get("slice_index"))
        self.main_window.thread_manager.threads_isoladas.append(thread_isolada)
        thread_isolada.resultado.connect(lambda res, q=quadrante: self._montar_volume_no_quadrante(q, series_id, res, from_cache=False))
        thread_isolada.erro_carregamento.connect(self._on_erro_carregamento)
        self.main_window.thread_manager.active_threads.append(thread_isolada)
        thread_isolada.finished.connect(lambda t=thread_isolada: self.main_window.thread_manager.cleanup_thread(t))
        thread_isolada.finished.connect(thread_isolada.deleteLater)
        thread_isolada.start()
