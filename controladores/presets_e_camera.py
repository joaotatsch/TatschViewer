# -*- coding: utf-8 -*-
"""
Helpers coesos de aplicação de presets clínicos (CT em HU e RM relativos ao histograma)
e reset de câmera 2D/3D delegados por `GerenciadorFerramentas`.
"""
from __future__ import annotations

import logging
from typing import Any, Callable

from core.protocols import ViewerShellProtocol
from core.viewer_store import ViewerStore
from processamento_imagem.windowing_mr import calcular_preset_mr_relativo
from traducoes import tr
from ui.config_presets import is_preset_mr, obter_preset_clinico, obter_preset_mr

logger = logging.getLogger(__name__)


def formatar_wl_curto(ww: float, wl: float) -> str:
    if abs(ww) < 0.05:
        return f"W:{ww:.4f} / L:{wl:.4f}"
    if abs(ww) < 10.0:
        return f"W:{ww:.3f} / L:{wl:.3f}"
    return f"W:{int(round(ww))} / L:{int(round(wl))}"


def atualizar_tooltip_presets(main_window: ViewerShellProtocol, linha: str) -> None:
    btn = getattr(main_window, "btn_presets", None)
    if btn is None:
        return
    if hasattr(btn, "set_extra_tooltip_line"):
        btn.set_extra_tooltip_line(linha)
    else:
        btn.setToolTip(linha)


def aplicar_preset_clinico_ou_mr(
    main_window: ViewerShellProtocol,
    store: ViewerStore,
    chave_preset: Any,
    aplicar_ww_wl_fn: Callable[[float, float], None],
) -> None:
    """Aplica preset de CT (HU fixos) ou RM (percentis relativos do foreground)."""
    try:
        if not isinstance(chave_preset, str):
            return
        prop = getattr(main_window, "_prop_dicom_ref", None) or store.active_metadata or {}
        is_mr = isinstance(prop, dict) and str(prop.get("Modality", "") or "").strip().upper() == "MR"

        if chave_preset == "customizado":
            atualizar_tooltip_presets(main_window, f"Preset: {tr('preset_customizado')}")
            return

        if is_preset_mr(chave_preset) or is_mr:
            chave_mr = chave_preset if is_preset_mr(chave_preset) else "mr_auto"
            dados_mr = obter_preset_mr(chave_mr) or {"nome": "Auto RM", "tr_key": "preset_mr_auto"}
            vol_ref = getattr(main_window, "_np_view_ref", None)
            if vol_ref is None:
                vol_ref = getattr(main_window, "vtk_image_ativa", None)
            res_mr = calcular_preset_mr_relativo(
                vol_ref,
                chave_mr,
                descricao=str(prop.get("Description", "") if isinstance(prop, dict) else ""),
                metadata=prop if isinstance(prop, dict) else None,
            )
            if res_mr is None:
                return
            ww, wl = res_mr
            nome = str(tr(str(dados_mr.get("tr_key", "preset_mr_auto"))))
            wl_str = formatar_wl_curto(ww, wl)
            atualizar_tooltip_presets(main_window, f"Preset RM: {nome} ({wl_str})")
            aplicar_ww_wl_fn(ww, wl)
            coord_nav = getattr(main_window, "coordenador_navegacao", None)
            if coord_nav is not None:
                if chave_mr == "mr_tof" and hasattr(coord_nav, "definir_preset_3d"):
                    coord_nav.definir_preset_3d("mr_tof")
                elif hasattr(coord_nav, "definir_transfer_3d"):
                    coord_nav.definir_transfer_3d(ww, wl, is_mr=True)
            store.set_status_message(f"Preset RM aplicado: {nome} ({wl_str})")
            return

        preset = obter_preset_clinico(chave_preset)
        if preset is None:
            return
        ww, wl, nome = float(preset["ww"]), float(preset["wl"]), str(preset["nome"])
        atualizar_tooltip_presets(main_window, f"Preset: {nome} (W:{int(ww)} / L:{int(wl)})")
        aplicar_ww_wl_fn(ww, wl)
        store.set_status_message(f"Preset aplicado: {nome} (W: {int(ww)} / L: {int(wl)})")
    except Exception:
        logger.exception("Falha ao aplicar preset '%s'", chave_preset)
        store.set_status_message("Falha ao aplicar preset em múltiplas telas.")


def resetar_camera_viewport(
    main_window: ViewerShellProtocol,
    store: ViewerStore,
    *,
    reset_geral: bool,
    aplicar_ww_wl_fn: Callable[[float, float], None],
    on_preset_fn: Callable[[Any], None],
    renderizar_fn: Callable[[bool], None],
) -> None:
    """Reseta câmera do viewport focado (`R`) ou câmeras + janelamento globais (`Shift+R`)."""
    coord_nav = getattr(main_window, "coordenador_navegacao", None)
    if coord_nav is None:
        return
    nav2d, nav3d = getattr(coord_nav, "navegador_2d", None), getattr(coord_nav, "navegador_3d", None)

    if reset_geral:
        if nav2d is not None and hasattr(nav2d, "resetar_camera_visao"):
            for visao in list(nav2d.renderers_2d.keys()):
                nav2d.resetar_camera_visao(visao)
        if nav3d is not None and hasattr(nav3d, "resetar_camera"):
            nav3d.resetar_camera()
        prop = getattr(main_window, "_prop_dicom_ref", None) or {}
        if "WindowWidth" in prop and "WindowCenter" in prop:
            try:
                aplicar_ww_wl_fn(float(prop["WindowWidth"]), float(prop["WindowCenter"]))
            except (ValueError, TypeError):
                pass
        else:
            on_preset_fn("mr_auto" if prop.get("Modality", "") == "MR" else "cerebro")
        renderizar_fn(False)
        store.set_status_message("Reset geral aplicado (câmeras + janelamento).")
        return

    quad = getattr(main_window, "active_quadrante", None)
    if quad is None:
        coord_exib = getattr(main_window, "coordenador_exibicao", None)
        visoes = getattr(getattr(coord_exib, "widget_layout_ativo", None), "visoes", {}) if coord_exib else {}
        quad = next((q for q in visoes.values() if not q.isHidden()), None)
    if quad is None:
        return

    nome_raw = str(getattr(quad, "nome", ""))
    if "3D" in nome_raw.upper():
        if nav3d is not None and hasattr(nav3d, "resetar_camera"):
            nav3d.resetar_camera()
        store.set_status_message("Câmera 3D resetada.")
        return

    if nav2d is not None and hasattr(nav2d, "resetar_camera_visao"):
        chave = nome_raw if nome_raw in nav2d.renderers_2d else nome_raw.capitalize()
        if chave not in nav2d.renderers_2d and nav2d.renderers_2d:
            chave = next(iter(nav2d.renderers_2d.keys()))
        nav2d.resetar_camera_visao(chave)
        renderizar_fn(True)
        store.set_status_message(f"Câmera do viewport {chave} resetada.")
