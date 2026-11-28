# -*- coding: utf-8 -*-
"""
Ações diretas de navegação 2D configuráveis por mouse (janelamento, zoom, pan,
rolagem de fatias, ajuste de espessura MIP/MinIP/Avg e hit-test de projeção).
"""
from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Tuple

from core.navigation_bindings import MouseNavigationConfig
from core.volume_bridge import obter_scalar_range_rapido


def calcular_sensibilidade_wl_efetiva(
    base_sensitivity: float,
    modalidade: str = "CT",
    dynamic_range: Optional[float] = None,
    ww_atual: float = 2000.0,
) -> Tuple[float, float]:
    """
    Calcula `(sens_por_px, min_ww)`.
    Em `MR`, escala a sensibilidade proporcionalmente ao range dinâmico real do volume
    (ex.: `0–3` em ADC até `0–65000` em RM de 16 bits), mantendo `base_sensitivity / 2.0`
    como fator de ajuste do usuário. Em `CT`, preserva a sensibilidade absoluta em HU/px.
    """
    base = max(0.05, float(base_sensitivity))
    if str(modalidade or "").strip().upper() != "MR":
        return base, 1.0
    rng = float(dynamic_range) if (dynamic_range is not None and dynamic_range > 0.0) else max(1e-6, float(ww_atual))
    sens = max(1e-6, (rng / 300.0) * (base / 2.0))
    min_ww = max(1e-6, rng * 0.005)
    return sens, min_ww


def _obter_contexto_wl_filtro(filtro: Any, ww_atual: float) -> Tuple[str, Optional[float]]:
    nav = getattr(filtro, "navegador_2d", None)
    hud = getattr(nav, "hud", None) if nav is not None else None
    prop: Dict[str, Any] = {}
    if hud is not None:
        prop = (
            getattr(hud, "_contexto_por_visao", {}).get(filtro.nome_visao)
            or getattr(hud, "_contexto_serie", None)
            or {}
        )
    if not prop:
        win = filtro._obter_viewer_host() if hasattr(filtro, "_obter_viewer_host") else None
        prop = getattr(win, "_prop_dicom_ref", None) or {}
    if not prop:
        store = getattr(filtro, "store", None)
        prop = getattr(store, "active_metadata", None) or {}

    mod = str(prop.get("Modality", "CT") or "CT").strip().upper()
    if mod != "MR":
        return mod, None

    dyn_raw = prop.get("MrDynamicRange")
    if dyn_raw not in (None, ""):
        try:
            dyn_f = float(dyn_raw)
            if dyn_f > 0.0:
                return "MR", dyn_f
        except (TypeError, ValueError):
            pass

    vol = nav.obter_volume_visao(filtro.nome_visao) if (nav is not None and hasattr(nav, "obter_volume_visao")) else getattr(nav, "volume_ativo", None)
    if vol is not None:
        try:
            r_min, r_max = obter_scalar_range_rapido(vol)
            span = float(r_max) - float(r_min)
            if span > 0.0:
                return "MR", span
        except Exception:
            pass
    return "MR", max(1e-6, float(ww_atual))


def hit_test_projecao(filtro: Any, pos: Any) -> Optional[str]:
    planos = filtro.navegador_2d.planos
    if "Sagital" not in planos or "Coronal" not in planos or "Axial" not in planos:
        return None
    centros = {
        "Sagital": planos["Sagital"].GetOrigin()[0],
        "Coronal": planos["Coronal"].GetOrigin()[1],
        "Axial": planos["Axial"].GetOrigin()[2],
    }
    idx_map = {"Sagital": 0, "Coronal": 1, "Axial": 2}
    visoes_cruzadas = (
        ["Sagital", "Coronal"] if filtro.nome_visao == "Axial" else
        ["Sagital", "Axial"] if filtro.nome_visao == "Coronal" else
        ["Coronal", "Axial"] if filtro.nome_visao == "Sagital" else []
    )
    if not visoes_cruzadas:
        return None

    coord = filtro.coordenador or filtro.parent()
    proj: Any = getattr(coord, "operador_projecao", None)
    if not proj or proj.modos.get(filtro.nome_visao, "Normal") == "Normal":
        return None

    tol = 5.0
    v1, v2 = visoes_cruzadas[0], visoes_cruzadas[1]
    if abs(pos[idx_map[v1]] - centros[v1]) < tol and abs(pos[idx_map[v2]] - centros[v2]) < tol:
        return "Centro"

    for v_alvo in visoes_cruzadas:
        esp = proj.espessuras.get(v_alvo, 0)
        if esp > 0 and abs(abs(pos[idx_map[v_alvo]] - centros[v_alvo]) - (esp / 2.0)) < tol:
            return "Espessura_" + v_alvo

    for v_alvo in visoes_cruzadas:
        if abs(pos[idx_map[v_alvo]] - centros[v_alvo]) < tol:
            return v_alvo
    return None


def avancar_fatias(filtro: Any, passos: int) -> None:
    if passos == 0:
        return
    parent_obj: Any = filtro.coordenador or filtro.parent()
    nav = filtro.navegador_2d
    plane = nav.planos.get(filtro.nome_visao)
    if plane is None and len(nav.planos) > 0:
        plane = list(nav.planos.values())[0]
    if not plane or not nav.volume_ativo:
        return

    spacing = nav.volume_ativo.GetSpacing()
    normal = plane.GetNormal()
    esp = abs(normal[0] * spacing[0]) + abs(normal[1] * spacing[1]) + abs(normal[2] * spacing[2])
    delta_mm = float(passos) * esp

    vol_visao = nav.obter_volume_visao(filtro.nome_visao) if hasattr(nav, "obter_volume_visao") else nav.volume_ativo
    nav.empurrar_plano_limitado(plane, delta_mm, vol_visao)

    if hasattr(parent_obj, "coordenador_medidas") and parent_obj.coordenador_medidas:
        parent_obj.coordenador_medidas.verificar_visibilidade(
            filtro.nome_visao, plane.GetOrigin(), plane.GetNormal()
        )

    if hasattr(nav, "atualizar_overlays_viewport"):
        nav.atualizar_overlays_viewport(filtro.nome_visao)

    if hasattr(parent_obj, "operador_projecao") and parent_obj.operador_projecao:
        if "Sagital" in nav.planos and "Coronal" in nav.planos and "Axial" in nav.planos:
            parent_obj.operador_projecao.atualizar_linhas(
                nav.planos["Sagital"].GetOrigin()[0],
                nav.planos["Coronal"].GetOrigin()[1],
                nav.planos["Axial"].GetOrigin()[2],
                nav.planos,
            )

    win = filtro._obter_viewer_host()
    visoes_visiveis: List[str] = []
    sync_active = False
    if win and hasattr(win, "coordenador_exibicao") and win.coordenador_exibicao.widget_layout_ativo:
        visoes = win.coordenador_exibicao.widget_layout_ativo.visoes
        visoes_visiveis = list(visoes.keys())
        if filtro.nome_visao in visoes:
            quadrante = visoes[filtro.nome_visao]
            if hasattr(quadrante, "sincronizar_scrollbar") and vol_visao:
                quadrante.sincronizar_scrollbar(plane, vol_visao)
        if hasattr(win, "is_sincronizacao_ativa"):
            sync_active = bool(win.is_sincronizacao_ativa())

    if sync_active:
        for v_nome in visoes_visiveis:
            if v_nome != filtro.nome_visao:
                p_alvo = nav.planos.get(v_nome)
                if p_alvo and hasattr(p_alvo, "Push"):
                    vol_alvo = nav.obter_volume_visao(v_nome) if hasattr(nav, "obter_volume_visao") else nav.volume_ativo
                    nav.empurrar_plano_limitado(p_alvo, delta_mm, vol_alvo)
                    if hasattr(parent_obj, "coordenador_medidas") and parent_obj.coordenador_medidas:
                        parent_obj.coordenador_medidas.verificar_visibilidade(
                            v_nome, p_alvo.GetOrigin(), p_alvo.GetNormal()
                        )
                    if hasattr(nav, "atualizar_overlays_viewport"):
                        nav.atualizar_overlays_viewport(v_nome)

    for visao_nome, rnd in nav.renderers_2d.items():
        if not visoes_visiveis or visao_nome in visoes_visiveis:
            if rnd and rnd.GetRenderWindow():
                try:
                    rnd.ResetCameraClippingRange()
                    filtro._agendar_render(rnd.GetRenderWindow())
                except Exception:
                    pass

    if win is not None and sync_active and hasattr(win, "sincronizar_rolagem_global"):
        win.sincronizar_rolagem_global(parent_obj, filtro.nome_visao, delta_mm)


def executar_janelamento_direto(
    filtro: Any,
    dx: float,
    dy: float,
    cfg: Optional[MouseNavigationConfig] = None,
    shift_individual: bool = False,
) -> None:
    nav_cfg = cfg if cfg is not None else filtro._obter_nav_config()
    ator = filtro.navegador_2d.atores.get(filtro.nome_visao)
    if not ator:
        return
    ww_atual = float(ator.GetProperty().GetColorWindow())
    wl_atual = float(ator.GetProperty().GetColorLevel())
    modalidade, dyn_range = _obter_contexto_wl_filtro(filtro, ww_atual)
    sens, min_ww = calcular_sensibilidade_wl_efetiva(
        float(nav_cfg.wl_sensitivity),
        modalidade=modalidade,
        dynamic_range=dyn_range,
        ww_atual=ww_atual,
    )
    novo_ww = max(min_ww, ww_atual + dx * sens)
    novo_wl = wl_atual - dy * sens

    if filtro.nome_visao in ("Axial", "Coronal", "Sagital") and not shift_individual:
        for v_mpr in ("Axial", "Coronal", "Sagital"):
            if v_mpr in filtro.navegador_2d.atores:
                filtro.navegador_2d.atualizar_janelamento(v_mpr, novo_ww, novo_wl)
        filtro._renderizar_seguro()
    else:
        filtro.navegador_2d.atualizar_janelamento(filtro.nome_visao, novo_ww, novo_wl)
        filtro._agendar_render(filtro.interactor.GetRenderWindow())

    if filtro.janelamento_callback:
        filtro.janelamento_callback(novo_ww, novo_wl)


def executar_zoom_direto(filtro: Any, dy: float, cfg: Optional[MouseNavigationConfig] = None) -> None:
    nav_cfg = cfg if cfg is not None else filtro._obter_nav_config()
    rw = filtro.interactor.GetRenderWindow()
    renderer = rw.GetRenderers().GetFirstRenderer() if rw is not None else None
    if not renderer:
        return
    cam = renderer.GetActiveCamera()
    if not cam:
        return
    sinal = -1.0 if nav_cfg.invert_zoom else 1.0
    fator = max(0.25, min(4.0, 1.0 + (dy * sinal) * float(nav_cfg.zoom_sensitivity)))
    cam.SetParallelScale(max(1.0, float(cam.GetParallelScale()) * fator))
    renderer.ResetCameraClippingRange()
    if hasattr(filtro.navegador_2d, "atualizar_overlays_viewport"):
        filtro.navegador_2d.atualizar_overlays_viewport(filtro.nome_visao)
    filtro._agendar_render(rw)


def executar_zoom_roda(filtro: Any, step: int, cfg: MouseNavigationConfig) -> None:
    rw = filtro.interactor.GetRenderWindow()
    renderer = rw.GetRenderers().GetFirstRenderer() if rw is not None else None
    if not renderer:
        return
    cam = renderer.GetActiveCamera()
    if not cam:
        return
    sinal = -1.0 if cfg.invert_zoom else 1.0
    fator = max(0.5, min(2.0, 1.0 - (float(step) * sinal) * (float(cfg.zoom_sensitivity) * 15.0)))
    cam.SetParallelScale(max(1.0, float(cam.GetParallelScale()) * fator))
    renderer.ResetCameraClippingRange()
    if hasattr(filtro.navegador_2d, "atualizar_overlays_viewport"):
        filtro.navegador_2d.atualizar_overlays_viewport(filtro.nome_visao)
    filtro._agendar_render(rw)


def executar_espessura_roda(filtro: Any, step: int) -> None:
    parent_obj: Any = filtro.coordenador or filtro.parent()
    proj = getattr(parent_obj, "operador_projecao", None)
    if proj is None:
        return
    modo_atual = str(proj.modos.get(filtro.nome_visao, "Normal"))
    esp_atual = float(proj.espessuras.get(filtro.nome_visao, 0.0))
    nova_esp = max(0.0, min(50.0, esp_atual + float(step) * 2.0))
    modo_alvo = "MIP" if (modo_atual == "Normal" and nova_esp > 0.0) else ("Normal" if nova_esp <= 0.0 else modo_atual)
    proj.aplicar_projecao_global(modo_alvo, nova_esp)
    if hasattr(filtro.navegador_2d, "atualizar_projecao_overlay"):
        filtro.navegador_2d.atualizar_projecao_overlay(modo_alvo, nova_esp)
    if filtro.espessura_callback:
        filtro.espessura_callback(nova_esp)
    filtro._renderizar_seguro()


def executar_pan_direto(filtro: Any, dx: float, dy: float) -> None:
    rw = filtro.interactor.GetRenderWindow()
    renderer = rw.GetRenderers().GetFirstRenderer() if rw is not None else None
    if not renderer:
        return
    cam = renderer.GetActiveCamera()
    if not cam:
        return
    h = max(1, int(filtro.interactor.height()))
    mm_por_px = (2.0 * float(cam.GetParallelScale())) / float(h)
    pos_c = cam.GetPosition()
    foc = cam.GetFocalPoint()
    up = cam.GetViewUp()
    proj_v = (foc[0] - pos_c[0], foc[1] - pos_c[1], foc[2] - pos_c[2])
    p_mag = max(1e-9, math.sqrt(proj_v[0] ** 2 + proj_v[1] ** 2 + proj_v[2] ** 2))
    u_mag = max(1e-9, math.sqrt(up[0] ** 2 + up[1] ** 2 + up[2] ** 2))
    pn = (proj_v[0] / p_mag, proj_v[1] / p_mag, proj_v[2] / p_mag)
    un = (up[0] / u_mag, up[1] / u_mag, up[2] / u_mag)
    right = (
        pn[1] * un[2] - pn[2] * un[1],
        pn[2] * un[0] - pn[0] * un[2],
        pn[0] * un[1] - pn[1] * un[0],
    )
    shift_x = -dx * mm_por_px
    shift_y = dy * mm_por_px
    delta = (
        right[0] * shift_x + un[0] * shift_y,
        right[1] * shift_x + un[1] * shift_y,
        right[2] * shift_x + un[2] * shift_y,
    )
    cam.SetPosition(pos_c[0] + delta[0], pos_c[1] + delta[1], pos_c[2] + delta[2])
    cam.SetFocalPoint(foc[0] + delta[0], foc[1] + delta[1], foc[2] + delta[2])
    renderer.ResetCameraClippingRange()
    filtro._agendar_render(rw)


def executar_stack_scroll_direto(filtro: Any, dy: float, cfg: MouseNavigationConfig) -> None:
    filtro._stack_scroll_acum_px += dy
    px_step = max(1.0, float(cfg.stack_scroll_px_per_slice))
    passos = int(filtro._stack_scroll_acum_px / px_step)
    if passos != 0:
        filtro._stack_scroll_acum_px -= passos * px_step
        if cfg.invert_wheel:
            passos = -passos
        avancar_fatias(filtro, passos)


def tratar_roda_mouse_2d(filtro: Any, ev: Any, cfg: MouseNavigationConfig) -> None:
    from PyQt6.QtCore import Qt

    delta = ev.angleDelta().y()
    if delta == 0:
        return
    step = 1 if delta > 0 else -1
    if cfg.invert_wheel:
        step = -step
    mods = ev.modifiers() if hasattr(ev, "modifiers") else Qt.KeyboardModifier.NoModifier
    acao_roda = cfg.resolve_wheel_action(mods)
    if acao_roda == "zoom":
        executar_zoom_roda(filtro, step, cfg)
    elif acao_roda == "slab_thickness":
        executar_espessura_roda(filtro, step)
    else:
        avancar_fatias(filtro, step)


def iniciar_acao_direta_2d(filtro: Any, ev: Any, cfg: MouseNavigationConfig, acao: str) -> None:
    from PyQt6.QtCore import Qt

    mods = ev.modifiers() if hasattr(ev, "modifiers") else Qt.KeyboardModifier.NoModifier
    px, py = float(ev.position().x()), float(ev.position().y())
    filtro._acao_direta_ativa = acao
    filtro._botao_acao_direta = ev.button()
    filtro._press_pos_xy = (px, py)
    filtro.ultimo_pos_x, filtro.ultimo_pos_y = px, py
    filtro._arraste_confirmado = cfg.drag_threshold_px <= 0
    filtro._stack_scroll_acum_px = 0.0
    filtro._acao_direta_shift_individual = (
        bool(mods & Qt.KeyboardModifier.ShiftModifier) and ev.button() != Qt.MouseButton.LeftButton
    )
    filtro.interactor.setCursor(cfg.cursor_for_action(acao))


def mover_acao_direta_2d(filtro: Any, ev: Any, cfg: MouseNavigationConfig) -> None:
    cur_x, cur_y = float(ev.position().x()), float(ev.position().y())
    if not filtro._arraste_confirmado:
        if math.hypot(cur_x - filtro._press_pos_xy[0], cur_y - filtro._press_pos_xy[1]) < float(cfg.drag_threshold_px):
            return
        filtro._arraste_confirmado = True

    dx, dy = cur_x - filtro.ultimo_pos_x, cur_y - filtro.ultimo_pos_y
    filtro.ultimo_pos_x, filtro.ultimo_pos_y = cur_x, cur_y

    if filtro._acao_direta_ativa == "window_level":
        executar_janelamento_direto(filtro, dx, dy, cfg=cfg, shift_individual=filtro._acao_direta_shift_individual)
    elif filtro._acao_direta_ativa == "zoom":
        executar_zoom_direto(filtro, dy, cfg=cfg)
    elif filtro._acao_direta_ativa == "pan":
        executar_pan_direto(filtro, dx, dy)
    elif filtro._acao_direta_ativa == "stack_scroll":
        executar_stack_scroll_direto(filtro, dy, cfg=cfg)


def tentar_clique_atlas_2d(filtro: Any, x_qt: float, y_qt: float) -> bool:
    """Se o Atlas Educativo estiver ativo, resolve clique 2D -> mundo RAS e consulta o atlas."""
    win = filtro._obter_viewer_host() if hasattr(filtro, "_obter_viewer_host") else None
    ga = getattr(win, "gerenciador_atlas", None)
    if ga is None or not getattr(ga, "ativo", False):
        return False
    inter = getattr(filtro, "interactor", None)
    if inter is None:
        return False
    rw = inter.GetRenderWindow()
    renderer = rw.GetRenderers().GetFirstRenderer() if rw is not None else None
    plano = filtro.navegador_2d.planos.get(filtro.nome_visao) if getattr(filtro, "navegador_2d", None) else None
    if renderer is None or plano is None:
        return False
    from navegacao.hit_test_2d import display_to_plane_world

    dpr = float(inter.devicePixelRatioF())
    x_vtk = float(x_qt) * dpr
    y_vtk = (float(inter.height()) - float(y_qt)) * dpr
    pos_w = display_to_plane_world(renderer, x_vtk, y_vtk, plano.GetOrigin(), plano.GetNormal())
    if pos_w is None:
        return False
    return bool(ga.on_clique_mundo(pos_w[0], pos_w[1], pos_w[2], visao=str(filtro.nome_visao)))


def finalizar_acao_direta_2d(filtro: Any) -> None:
    from PyQt6.QtCore import Qt

    if not filtro._arraste_confirmado and filtro._botao_acao_direta == Qt.MouseButton.LeftButton:
        px, py = getattr(filtro, "_press_pos_xy", (0.0, 0.0))
        tentar_clique_atlas_2d(filtro, px, py)
    if (
        filtro._acao_direta_ativa == "zoom"
        and filtro._arraste_confirmado
        and hasattr(filtro.navegador_2d, "atualizar_overlays_viewport")
    ):
        filtro.navegador_2d.atualizar_overlays_viewport(filtro.nome_visao)
    filtro._acao_direta_ativa = None
    filtro._botao_acao_direta = None
    filtro._arraste_confirmado = False
    filtro._stack_scroll_acum_px = 0.0
    filtro.interactor.setCursor(filtro._cursor_padrao_ferramenta())
