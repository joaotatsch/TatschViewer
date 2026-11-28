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
        self.registrar_cache_serie(series_id, resultado_tupla, is_active=False)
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


def enriquecer_hud_e_aplicar_protocolo(
    main_window: ViewerShellProtocol, store: ViewerStore, prefetch: GerenciadorPrefetchECache,
    prop_dicom: Dict[str, Any], series_id: str, trace_id: Optional[str] = None,
) -> None:
    """Enriquece metadados HUD, limpa tela de boas-vindas, aplica Hanging Protocol, presets 2D/3D e renderiza."""
    t_hud_ini = time.perf_counter()
    from core.hanging_protocols import HangingProtocolEngine
    from exibicao.formatador_hud import formatar_texto_hud
    from exibicao.hardware_profile import detect_hardware_profile, get_active_hardware_profile, is_profile_pending

    series_carregadas = list(getattr(main_window, "series_carregadas", []) or [])
    serie_meta = next((s for s in series_carregadas if s.get("SeriesID") == series_id), None)
    meta_enriquecida: Dict[str, Any] = dict(prop_dicom or {})
    meta_enriquecida.setdefault("SeriesID", series_id)
    if serie_meta is not None:
        for campo in (
            "Description", "Modality", "SliceThickness", "StudyDescription", "Number",
            "DiffusionBValue", "EchoNumber", "EchoTime", "TemporalPosition",
        ):
            if not meta_enriquecida.get(campo) and serie_meta.get(campo) is not None:
                meta_enriquecida[campo] = serie_meta[campo]
    main_window._prop_dicom_ref = meta_enriquecida
    store.set_active_series(series_id, meta_enriquecida)

    if hasattr(main_window, "menu_presets"):
        from ui.toolbar_builder import atualizar_menu_presets_modalidade

        atualizar_menu_presets_modalidade(main_window, str(meta_enriquecida.get("Modality", "CT") or "CT"))

    hud_texto = formatar_texto_hud(meta_enriquecida)
    coord_nav_ini = main_window.coordenador_navegacao
    nav2d = coord_nav_ini.navegador_2d
    nav2d.atualizar_metadados_hud(hud_texto)
    if hasattr(coord_nav_ini, "definir_hud_3d"):
        coord_nav_ini.definir_hud_3d(hud_texto)
    else:
        coord_nav_ini.navegador_3d.atualizar_metadados_hud(hud_texto)
    if hasattr(nav2d, "definir_contexto_serie"):
        nav2d.definir_contexto_serie(meta_enriquecida)

    primeira_exibicao = (
        getattr(main_window, "label_boas_vindas", None) is not None
        or not hasattr(main_window, "centralWidget")
        or main_window.centralWidget() is not main_window.coordenador_exibicao
    )
    try:
        if getattr(main_window, "label_boas_vindas", None) is not None:
            main_window.label_boas_vindas.hide(); main_window.label_boas_vindas.deleteLater()
            main_window.label_boas_vindas = None
    except RuntimeError:
        main_window.label_boas_vindas = None

    main_window.modo_projecao_atual = "Normal"
    if getattr(main_window, "spin_espessura", None) is not None:
        main_window.spin_espessura.blockSignals(True); main_window.spin_espessura.setValue(0); main_window.spin_espessura.blockSignals(False)
    if hasattr(main_window.coordenador_navegacao, "operador_projecao"):
        main_window.coordenador_navegacao.operador_projecao.aplicar_projecao_global("Normal", 0.0)
    if hasattr(nav2d, "atualizar_projecao_overlay"):
        nav2d.atualizar_projecao_overlay("Normal", 0.0)

    protocolo = HangingProtocolEngine().select_protocol(series_carregadas, meta_enriquecida)
    modo_layout_alvo = protocolo.layout_mode if meta_enriquecida.get("virtual") else "3-up-1plus2"

    def _call_no_render(fn: Any, *args: Any) -> None:
        try: fn(*args, render=False)
        except TypeError: fn(*args)

    if hasattr(main_window, "coordenador_exibicao") and hasattr(main_window.coordenador_exibicao, "widget_layout_ativo"):
        main_window.coordenador_exibicao.show()
        if not hasattr(main_window, "centralWidget") or main_window.centralWidget() is not main_window.coordenador_exibicao:
            main_window.setCentralWidget(main_window.coordenador_exibicao)
        if not getattr(main_window, "_layout_explicitamente_escolhido", False):
            logger.info("Hanging Protocol selecionado: %s -> %s", protocolo.id, modo_layout_alvo)
            if modo_layout_alvo in ("1-up", "3-up", "3-up-1plus2", "4-up", "3d"):
                _call_no_render(main_window.gerenciador_layouts.on_visualizacao_changed, modo_layout_alvo)
            else:
                main_window.gerenciador_layouts.alterar_layout_modo(modo_layout_alvo)
            btn_sync = getattr(main_window, "btn_sync_scroll", None)
            if btn_sync is not None and bool(btn_sync.isChecked()) != bool(protocolo.sync_scroll):
                btn_sync.setChecked(protocolo.sync_scroll)
            elif btn_sync is None:
                _call_no_render(main_window.gerenciador_layouts.on_sync_scroll_toggled, protocolo.sync_scroll)

    is_mr_ui, ww_3d, wl_3d = meta_enriquecida.get("Modality", "") == "MR", 500.0, 150.0
    ww_wl_final: Optional[Tuple[float, float]] = None
    if meta_enriquecida.get("virtual") and protocolo.default_preset:
        _call_no_render(main_window.gerenciador_ferramentas.aplicar_preset_por_nome, protocolo.default_preset)
        from ui.config_presets import obter_preset_clinico
        p_cfg = obter_preset_clinico(protocolo.default_preset)
        if p_cfg:
            ww_3d, wl_3d = float(p_cfg["ww"]), float(p_cfg["wl"]); ww_wl_final = (ww_3d, wl_3d)
    else:
        precisa_reinferir = (
            "WindowWidth" not in meta_enriquecida or "WindowCenter" not in meta_enriquecida
            or meta_enriquecida.get("AutoWindowSource") in (None, "", "ct_fallback")
        )
        if precisa_reinferir:
            dec_auto = inferir_janelamento_automatico(meta_enriquecida, np_array=getattr(main_window, "_np_view_ref", None))
            if dec_auto is not None:
                meta_enriquecida["WindowWidth"], meta_enriquecida["WindowCenter"] = dec_auto.window_width, dec_auto.window_level
                meta_enriquecida["AutoWindowSource"] = dec_auto.source
                if dec_auto.preset_key: meta_enriquecida["AutoWindowPreset"] = dec_auto.preset_key
        if "WindowWidth" in meta_enriquecida and "WindowCenter" in meta_enriquecida:
            ww_3d, wl_3d = float(meta_enriquecida["WindowWidth"]), float(meta_enriquecida["WindowCenter"])
            ww_wl_final = (ww_3d, wl_3d)
            _call_no_render(main_window.gerenciador_ferramentas.aplicar_ww_wl, ww_3d, wl_3d)
            from controladores.presets_e_camera import atualizar_tooltip_presets, formatar_wl_curto
            atualizar_tooltip_presets(main_window, f"Auto W/L ({formatar_wl_curto(ww_3d, wl_3d)})")
        elif protocolo.default_preset and not is_mr_ui:
            _call_no_render(main_window.gerenciador_ferramentas.aplicar_preset_por_nome, protocolo.default_preset)
        elif not is_mr_ui:
            _call_no_render(main_window.gerenciador_ferramentas.aplicar_preset_por_nome, "angio_tc")

    coord_nav_atual = main_window.coordenador_navegacao
    if coord_nav_atual is not None:
        if ww_wl_final is not None and hasattr(coord_nav_atual, "navegador_2d"):
            coord_nav_atual.navegador_2d.aplicar_preset(ww_wl_final[0], ww_wl_final[1])
        if is_mr_ui:
            seq_mr = str(meta_enriquecida.get("SequenceType", "") or "").upper()
            if seq_mr == "TOF" and hasattr(coord_nav_atual, "definir_preset_3d"):
                coord_nav_atual.definir_preset_3d("mr_tof")
            else:
                if hasattr(coord_nav_atual, "definir_preset_3d"): coord_nav_atual.definir_preset_3d(None)
                if hasattr(coord_nav_atual, "definir_transfer_3d"): coord_nav_atual.definir_transfer_3d(ww_3d, wl_3d, is_mr=True)
        elif protocolo.preset_3d in ("angio", "dsa", "anatomico") and hasattr(coord_nav_atual, "definir_preset_3d"):
            coord_nav_atual.definir_preset_3d(protocolo.preset_3d)
        elif hasattr(coord_nav_atual, "definir_transfer_3d"):
            coord_nav_atual.definir_transfer_3d(ww_3d, wl_3d, is_mr=False)
        if hasattr(coord_nav_atual, "navegador_2d") and hasattr(coord_nav_atual.navegador_2d, "atualizar_todos_overlays"):
            coord_nav_atual.navegador_2d.atualizar_todos_overlays()

    profiler = get_load_profiler()
    if trace_id is not None:
        profiler.record_series_stage(trace_id, "vtk_pipeline_setup", (time.perf_counter() - t_hud_ini) * 1000.0, f"HUD + layout {modo_layout_alvo} + presets", accumulate=True)

    t_render, n_vp_render = time.perf_counter(), 0
    if hasattr(main_window.coordenador_exibicao.widget_layout_ativo, "visoes"):
        primeiro_visivel, primeiro_rw_renderizado, vtk_ref = None, None, getattr(main_window, "vtk_image_ativa", None)
        for nome_v, quadrante in main_window.coordenador_exibicao.widget_layout_ativo.visoes.items():
            if quadrante.isHidden(): continue
            if primeiro_visivel is None: primeiro_visivel = quadrante
            if vtk_ref is not None and hasattr(quadrante, "sincronizar_scrollbar") and coord_nav_atual is not None:
                plano_q = getattr(coord_nav_atual.navegador_2d, "planos", {}).get(nome_v)
                if plano_q is not None: quadrante.sincronizar_scrollbar(plano_q, vtk_ref)
            interactor = getattr(quadrante, "interactor", None)
            if interactor is not None and interactor.GetRenderWindow():
                rw = interactor.GetRenderWindow(); rw.Render(); n_vp_render += 1
                if primeiro_rw_renderizado is None: primeiro_rw_renderizado = rw
        if primeiro_rw_renderizado is not None and is_profile_pending(get_active_hardware_profile()):
            detect_hardware_profile(primeiro_rw_renderizado)
        if primeiro_visivel is not None and hasattr(main_window, "gerenciador_layouts"):
            main_window.gerenciador_layouts.definir_quadrante_ativo(primeiro_visivel)

    if trace_id is not None:
        profiler.record_series_stage(trace_id, "first_vtk_render", (time.perf_counter() - t_render) * 1000.0, f"final render ({n_vp_render} vp visíveis)", accumulate=True)
        profiler.finish_series_load(trace_id, log_summary=True, modality=str(meta_enriquecida.get("Modality", "") or ""))

    list_series_w = getattr(main_window, "list_series", None)
    if not is_foreground_load_active() and list_series_w is not None and hasattr(list_series_w, "iniciar_fila_thumbnails"):
        list_series_w.iniciar_fila_thumbnails(max_concurrent=2)

    def _deferred_sync_and_render() -> None:
        try:
            if not _qt_obj_vivo(main_window) or getattr(main_window, "_fechando", False):
                return
            if hasattr(main_window, "isVisible") and not main_window.isVisible():
                return
            cn = getattr(main_window, "coordenador_navegacao", None)
            lay = getattr(getattr(main_window, "coordenador_exibicao", None), "widget_layout_ativo", None)
            vis = getattr(lay, "visoes", {}) if lay is not None and _qt_obj_vivo(lay) else {}
            if cn is not None and hasattr(cn, "navegador_2d") and primeira_exibicao:
                if ww_wl_final is not None and hasattr(cn.navegador_2d, "aplicar_preset"):
                    cn.navegador_2d.aplicar_preset(ww_wl_final[0], ww_wl_final[1])
                for nome_v, q in vis.items():
                    if nome_v == "3D" or not _qt_obj_vivo(q) or not q.isVisible(): continue
                    if hasattr(cn.navegador_2d, "resetar_camera_visao"): cn.navegador_2d.resetar_camera_visao(nome_v)
                    inter = getattr(q, "interactor", None)
                    if inter is not None and _qt_obj_vivo(inter) and inter.GetRenderWindow(): inter.GetRenderWindow().Render()
            if cn is not None and hasattr(cn, "navegador_3d") and cn.navegador_3d.volume_ator:
                m3d = cn.navegador_3d.volume_ator.GetMapper()
                if m3d: m3d.Update()
            q3d = vis.get("3D")
            if q3d is not None and _qt_obj_vivo(q3d) and q3d.isVisible():
                i3d = getattr(q3d, "interactor", None)
                if i3d is not None and _qt_obj_vivo(i3d) and i3d.GetRenderWindow(): i3d.GetRenderWindow().Render()
        except RuntimeError:
            pass

    tmr_def = QTimer(as_qobject(main_window))
    tmr_def.setSingleShot(True)
    tmr_def.timeout.connect(_deferred_sync_and_render)
    setattr(main_window, "_deferred_render_timer", tmr_def)
    tmr_def.start(0 if primeira_exibicao else 100)
