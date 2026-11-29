# -*- coding: utf-8 -*-
"""
Sincronização final de HUD, Hanging Protocol, W/L direto em `vtkImageProperty`,
Camera Watchdog e renderização inicial/pós-layout (`controladores/sincronizacao_exibicao.py`).
"""
from __future__ import annotations

import logging
import time
from typing import TYPE_CHECKING, Any, Dict, Optional, Tuple

from PyQt6 import sip
from PyQt6.QtCore import QObject, QTimer

from controladores.presets_e_camera import atualizar_tooltip_presets, formatar_wl_curto
from core.auto_windowing import inferir_janelamento_automatico
from core.hanging_protocols import HangingProtocolEngine
from core.io_gate import is_foreground_load_active
from core.load_profiler import get_load_profiler
from core.protocols import ViewerShellProtocol, as_qobject
from core.viewer_store import ViewerStore
from exibicao.formatador_hud import formatar_texto_hud
from exibicao.hardware_profile import detect_hardware_profile, get_active_hardware_profile, is_profile_pending

if TYPE_CHECKING:
    from controladores.gerenciador_prefetch import GerenciadorPrefetchECache

logger = logging.getLogger(__name__)


def _qt_vivo(obj: Any) -> bool:
    if obj is None:
        return False
    if isinstance(obj, QObject):
        try:
            return not bool(sip.isdeleted(obj))
        except Exception:
            return False
    return True


def _call_no_render(fn: Any, *args: Any) -> None:
    try:
        fn(*args, render=False)
    except TypeError:
        fn(*args)


def _parar_timer_deferido(main_window: ViewerShellProtocol) -> None:
    tmr_antigo = getattr(main_window, "_deferred_render_timer", None)
    if tmr_antigo is not None:
        try:
            tmr_antigo.stop()
        except Exception:
            pass


def _ler_prop_wl_viewports(nav2d: Any) -> Dict[str, Tuple[float, float]]:
    leituras: Dict[str, Tuple[float, float]] = {}
    if nav2d is None or not hasattr(nav2d, "atores"):
        return leituras
    for plano in ("Axial", "Coronal", "Sagital"):
        ator = nav2d.atores.get(plano)
        if ator is None:
            continue
        try:
            prop = ator.GetProperty()
            leituras[plano] = (float(prop.GetColorWindow()), float(prop.GetColorLevel()))
        except Exception:
            pass
    for plano, ator in nav2d.atores.items():
        if plano in leituras or ator is None:
            continue
        try:
            prop = ator.GetProperty()
            leituras[plano] = (float(prop.GetColorWindow()), float(prop.GetColorLevel()))
        except Exception:
            pass
    return leituras


def _resolver_ww_wl_final(
    main_window: ViewerShellProtocol,
    store: ViewerStore,
    meta_enriquecida: Dict[str, Any],
    protocolo: Any,
    is_mr_ui: bool,
) -> Tuple[float, float, Optional[Tuple[float, float]]]:
    ww_3d, wl_3d = 500.0, 150.0
    ww_wl_final: Optional[Tuple[float, float]] = None

    if meta_enriquecida.get("virtual") and protocolo.default_preset:
        _call_no_render(main_window.gerenciador_ferramentas.aplicar_preset_por_nome, protocolo.default_preset)
        from ui.config_presets import obter_preset_clinico

        p_cfg = obter_preset_clinico(protocolo.default_preset)
        if p_cfg:
            ww_3d, wl_3d = float(p_cfg["ww"]), float(p_cfg["wl"])
            ww_wl_final = (ww_3d, wl_3d)
        return ww_3d, wl_3d, ww_wl_final

    precisa_reinferir = (
        "WindowWidth" not in meta_enriquecida
        or "WindowCenter" not in meta_enriquecida
        or meta_enriquecida.get("AutoWindowSource") in (None, "", "ct_fallback")
    )
    if precisa_reinferir:
        dec_auto = inferir_janelamento_automatico(meta_enriquecida, np_array=getattr(main_window, "_np_view_ref", None))
        if dec_auto is not None:
            meta_enriquecida["WindowWidth"] = dec_auto.window_width
            meta_enriquecida["WindowCenter"] = dec_auto.window_level
            meta_enriquecida["AutoWindowSource"] = dec_auto.source
            if dec_auto.preset_key:
                meta_enriquecida["AutoWindowPreset"] = dec_auto.preset_key

    if "WindowWidth" in meta_enriquecida and "WindowCenter" in meta_enriquecida:
        ww_3d = float(meta_enriquecida["WindowWidth"])
        wl_3d = float(meta_enriquecida["WindowCenter"])
        ww_wl_final = (ww_3d, wl_3d)
        _call_no_render(main_window.gerenciador_ferramentas.aplicar_ww_wl, ww_3d, wl_3d)
        atualizar_tooltip_presets(main_window, f"Auto W/L ({formatar_wl_curto(ww_3d, wl_3d)})")
    elif protocolo.default_preset and not is_mr_ui:
        _call_no_render(main_window.gerenciador_ferramentas.aplicar_preset_por_nome, protocolo.default_preset)
        ww_wl_final = store.get_window_level()
        ww_3d, wl_3d = ww_wl_final
    elif not is_mr_ui:
        _call_no_render(main_window.gerenciador_ferramentas.aplicar_preset_por_nome, "angio_tc")
        ww_wl_final = store.get_window_level()
        ww_3d, wl_3d = ww_wl_final

    return ww_3d, wl_3d, ww_wl_final


def enriquecer_hud_e_aplicar_protocolo(
    main_window: ViewerShellProtocol,
    store: ViewerStore,
    _prefetch: "GerenciadorPrefetchECache",
    prop_dicom: Dict[str, Any],
    series_id: str,
    trace_id: Optional[str] = None,
) -> None:
    """Enriquece HUD, aplica Hanging Protocol, grava W/L real em `vtkImageProperty` e valida câmera."""
    t_hud_ini = time.perf_counter()
    _parar_timer_deferido(main_window)

    series_carregadas = list(getattr(main_window, "series_carregadas", []) or [])
    serie_meta = next((s for s in series_carregadas if s.get("SeriesID") == series_id), None)
    meta_enriquecida: Dict[str, Any] = dict(prop_dicom or {})
    meta_enriquecida.setdefault("SeriesID", series_id)
    if serie_meta is not None:
        for campo in (
            "Description", "Modality", "SliceThickness", "StudyDescription", "Number",
            "ConvolutionKernel", "DiffusionBValue", "EchoNumber", "EchoTime", "TemporalPosition",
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
            main_window.label_boas_vindas.hide()
            main_window.label_boas_vindas.deleteLater()
            main_window.label_boas_vindas = None
    except RuntimeError:
        main_window.label_boas_vindas = None

    main_window.modo_projecao_atual = "Normal"
    if getattr(main_window, "spin_espessura", None) is not None:
        main_window.spin_espessura.blockSignals(True)
        main_window.spin_espessura.setValue(0)
        main_window.spin_espessura.blockSignals(False)
    if hasattr(main_window.coordenador_navegacao, "operador_projecao"):
        main_window.coordenador_navegacao.operador_projecao.aplicar_projecao_global("Normal", 0.0)
    if hasattr(nav2d, "atualizar_projecao_overlay"):
        nav2d.atualizar_projecao_overlay("Normal", 0.0)

    protocolo = HangingProtocolEngine().select_protocol(series_carregadas, meta_enriquecida)
    modo_layout_alvo = protocolo.layout_mode if meta_enriquecida.get("virtual") else "3-up-1plus2"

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

    is_mr_ui = meta_enriquecida.get("Modality", "") == "MR"
    ww_3d, wl_3d, ww_wl_final = _resolver_ww_wl_final(main_window, store, meta_enriquecida, protocolo, is_mr_ui)

    coord_nav_atual = main_window.coordenador_navegacao
    if coord_nav_atual is not None:
        nav2d_atual = getattr(coord_nav_atual, "navegador_2d", None)
        if ww_wl_final is not None and nav2d_atual is not None:
            store.set_window_level(ww_wl_final[0], ww_wl_final[1])
            nav2d_atual.aplicar_preset(ww_wl_final[0], ww_wl_final[1])
        if is_mr_ui:
            seq_mr = str(meta_enriquecida.get("SequenceType", "") or "").upper()
            if seq_mr == "TOF" and hasattr(coord_nav_atual, "definir_preset_3d"):
                coord_nav_atual.definir_preset_3d("mr_tof")
            else:
                if hasattr(coord_nav_atual, "definir_preset_3d"):
                    coord_nav_atual.definir_preset_3d(None)
                if hasattr(coord_nav_atual, "definir_transfer_3d"):
                    coord_nav_atual.definir_transfer_3d(ww_3d, wl_3d, is_mr=True)
        elif protocolo.preset_3d in ("angio", "dsa", "anatomico") and hasattr(coord_nav_atual, "definir_preset_3d"):
            coord_nav_atual.definir_preset_3d(protocolo.preset_3d)
        elif hasattr(coord_nav_atual, "definir_transfer_3d"):
            coord_nav_atual.definir_transfer_3d(ww_3d, wl_3d, is_mr=False)
        if nav2d_atual is not None:
            if hasattr(nav2d_atual, "validar_e_corrigir_camera"):
                nav2d_atual.validar_e_corrigir_camera(contexto="carga_inicial" if primeira_exibicao else "troca_serie")
            if hasattr(nav2d_atual, "atualizar_todos_overlays"):
                nav2d_atual.atualizar_todos_overlays()

    profiler = get_load_profiler()
    if trace_id is not None:
        profiler.record_series_stage(
            trace_id, "vtk_pipeline_setup", (time.perf_counter() - t_hud_ini) * 1000.0,
            f"HUD + layout {modo_layout_alvo} + presets", accumulate=True,
        )

    t_render, n_vp_render = time.perf_counter(), 0
    if hasattr(main_window.coordenador_exibicao.widget_layout_ativo, "visoes"):
        primeiro_visivel, primeiro_rw_renderizado, vtk_ref = None, None, getattr(main_window, "vtk_image_ativa", None)
        for nome_v, quadrante in main_window.coordenador_exibicao.widget_layout_ativo.visoes.items():
            if quadrante.isHidden():
                continue
            if primeiro_visivel is None:
                primeiro_visivel = quadrante
            if vtk_ref is not None and hasattr(quadrante, "sincronizar_scrollbar") and coord_nav_atual is not None:
                plano_q = getattr(coord_nav_atual.navegador_2d, "planos", {}).get(nome_v)
                if plano_q is not None:
                    quadrante.sincronizar_scrollbar(plano_q, vtk_ref)
            interactor = getattr(quadrante, "interactor", None)
            if interactor is not None and interactor.GetRenderWindow():
                rw = interactor.GetRenderWindow()
                rw.Render()
                n_vp_render += 1
                if primeiro_rw_renderizado is None:
                    primeiro_rw_renderizado = rw
        if primeiro_rw_renderizado is not None and is_profile_pending(get_active_hardware_profile()):
            detect_hardware_profile(primeiro_rw_renderizado)
        if primeiro_visivel is not None and hasattr(main_window, "gerenciador_layouts"):
            main_window.gerenciador_layouts.definir_quadrante_ativo(primeiro_visivel)

    props_lidas = _ler_prop_wl_viewports(getattr(coord_nav_atual, "navegador_2d", None))
    logger.info(
        "Exibição %s: série='#%s %s' (ID=%s, Mod=%s, Kernel=%s) | auto_windowing=(%s) -> "
        "vtkImageProperty=[%s]",
        "1ª carga" if primeira_exibicao else "troca",
        meta_enriquecida.get("Number", "?"),
        meta_enriquecida.get("Description", "-"),
        series_id,
        meta_enriquecida.get("Modality", "?"),
        meta_enriquecida.get("ConvolutionKernel", "-"),
        f"W={ww_wl_final[0]:.4g}/L={ww_wl_final[1]:.4g} src={meta_enriquecida.get('AutoWindowSource', '-')}"
        if ww_wl_final else "padrao",
        ", ".join(f"{k}:{v[0]:.4g}/{v[1]:.4g}" for k, v in props_lidas.items()) or "-",
    )

    if trace_id is not None:
        profiler.record_series_stage(
            trace_id, "first_vtk_render", (time.perf_counter() - t_render) * 1000.0,
            f"final render ({n_vp_render} vp visíveis)", accumulate=True,
        )
        profiler.finish_series_load(trace_id, log_summary=True, modality=str(meta_enriquecida.get("Modality", "") or ""))

    list_series_w = getattr(main_window, "list_series", None)
    if not is_foreground_load_active() and list_series_w is not None and hasattr(list_series_w, "iniciar_fila_thumbnails"):
        list_series_w.iniciar_fila_thumbnails(max_concurrent=2)

    def _deferred_sync_and_render() -> None:
        try:
            if not _qt_vivo(main_window) or getattr(main_window, "_fechando", False):
                return
            if store.active_series_id != series_id:
                return
            if hasattr(main_window, "isVisible") and not main_window.isVisible():
                return
            cn = getattr(main_window, "coordenador_navegacao", None)
            lay = getattr(getattr(main_window, "coordenador_exibicao", None), "widget_layout_ativo", None)
            vis = getattr(lay, "visoes", {}) if lay is not None and _qt_vivo(lay) else {}
            if cn is not None and hasattr(cn, "navegador_2d"):
                if ww_wl_final is not None and hasattr(cn.navegador_2d, "aplicar_preset"):
                    cur_w, cur_l = store.get_window_level()
                    if abs(cur_w - ww_wl_final[0]) < 1e-3 and abs(cur_l - ww_wl_final[1]) < 1e-3:
                        cn.navegador_2d.aplicar_preset(ww_wl_final[0], ww_wl_final[1])
                corrigidas = (
                    cn.navegador_2d.validar_e_corrigir_camera(contexto="carga_inicial_deferida")
                    if hasattr(cn.navegador_2d, "validar_e_corrigir_camera") else []
                )
                for nome_v, q in vis.items():
                    if nome_v == "3D" or not _qt_obj_valido(q):
                        continue
                    if primeira_exibicao and nome_v not in corrigidas and hasattr(cn.navegador_2d, "resetar_camera_visao"):
                        cn.navegador_2d.resetar_camera_visao(nome_v)
                    if primeira_exibicao or nome_v in corrigidas:
                        inter = getattr(q, "interactor", None)
                        if inter is not None and _qt_vivo(inter) and inter.GetRenderWindow():
                            inter.GetRenderWindow().Render()
            if cn is not None and hasattr(cn, "navegador_3d") and cn.navegador_3d.volume_ator:
                m3d = cn.navegador_3d.volume_ator.GetMapper()
                if m3d:
                    m3d.Update()
                if hasattr(cn.navegador_3d, "validar_e_corrigir_camera"):
                    cn.navegador_3d.validar_e_corrigir_camera(contexto="carga_inicial_deferida_3d")
            q3d = vis.get("3D")
            if q3d is not None and _qt_obj_valido(q3d):
                i3d = getattr(q3d, "interactor", None)
                if i3d is not None and _qt_vivo(i3d) and i3d.GetRenderWindow():
                    i3d.GetRenderWindow().Render()
        except RuntimeError:
            pass

    tmr_def = QTimer(as_qobject(main_window))
    tmr_def.setSingleShot(True)
    tmr_def.timeout.connect(_deferred_sync_and_render)
    setattr(main_window, "_deferred_render_timer", tmr_def)
    tmr_def.start(0 if primeira_exibicao else 100)


def _qt_obj_valido(q: Any) -> bool:
    return _qt_vivo(q) and bool(q.isVisible())
