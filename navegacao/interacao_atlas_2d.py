# -*- coding: utf-8 -*-
"""
Helpers de interação 2D para o Atlas Educativo (`navegacao/interacao_atlas_2d.py`):
- Distinção limpa entre clique curto (`<= 6 px`) e arraste (`> 6 px`) no botão esquerdo.
- Conversão unificada HiDPI (`Qt -> VTK display`) compartilhada por clique e hover.
- Suporte a `Alt + Clique Esquerdo` quando ferramentas geométricas/pontuais estiverem ativas.
- Hover throttled puramente em CPU (`display_to_plane_world`, sem render VTK).
"""
from __future__ import annotations

import math
import time
from typing import Any, Optional, Tuple

from PyQt6.QtCore import Qt

from core.navigation_bindings import MouseNavigationConfig
from navegacao.hit_test_2d import display_to_plane_world

_LIMIAR_TAP_ATLAS_PX: float = 6.0
_LIMIAR_ALT_TAP_PX: float = 6.0


def limiar_tap_atlas_px() -> float:
    """Retorna o deslocamento máximo em pixels lógicos considerado clique curto (*tap*)."""
    return _LIMIAR_TAP_ATLAS_PX


def qt_para_vtk_display_xy(interactor: Any, x_qt: float, y_qt: float) -> Optional[Tuple[float, float]]:
    """Converte posição Qt `(x_qt, y_qt)` para coordenadas físicas de display VTK `(vtk_x, vtk_y)`."""
    if interactor is None:
        return None
    dpr_raw = float(interactor.devicePixelRatioF()) if hasattr(interactor, "devicePixelRatioF") else 1.0
    dpr = dpr_raw if dpr_raw > 0.0 else 1.0
    rw = interactor.GetRenderWindow() if hasattr(interactor, "GetRenderWindow") else None
    rw_h = 0
    if rw is not None and hasattr(rw, "GetSize"):
        try:
            sz = rw.GetSize()
            if sz and int(sz[1]) > 0:
                rw_h = int(sz[1])
        except Exception:
            rw_h = 0
    if rw_h <= 0 and hasattr(interactor, "height"):
        rw_h = int(round(float(interactor.height()) * dpr))
    if rw_h <= 0:
        return None
    return (float(x_qt) * dpr, float(rw_h - 1) - float(y_qt) * dpr)


def atlas_ativo_no_filtro(filtro: Any) -> bool:
    """Retorna `True` quando o Atlas Educativo está ativo e o overlay está visível na tela."""
    win = filtro._obter_viewer_host() if hasattr(filtro, "_obter_viewer_host") else None
    ga = getattr(win, "gerenciador_atlas", None)
    return bool(
        ga is not None
        and getattr(ga, "ativo", False) is True
        and getattr(ga, "overlay_visivel", True) is not False
        and getattr(ga, "_piscar_oculto", False) is not True
    )


def limiar_arraste_atlas_px(filtro: Any, cfg: MouseNavigationConfig) -> float:
    """Garante limiar mínimo de 6 px para distinguir clique curto vs arraste com Atlas visível."""
    base = float(getattr(cfg, "drag_threshold_px", 4))
    return max(_LIMIAR_TAP_ATLAS_PX, base) if atlas_ativo_no_filtro(filtro) else base


def resolver_mundo_no_plano_2d(
    filtro: Any,
    x_qt: float,
    y_qt: float,
) -> Optional[Tuple[float, float, float]]:
    """Converte posição Qt `(x_qt, y_qt)` para coordenada física RAS `(wx, wy, wz)` no plano da fatia."""
    inter = getattr(filtro, "interactor", None)
    if inter is None:
        return None
    rw = inter.GetRenderWindow()
    renderer = rw.GetRenderers().GetFirstRenderer() if rw is not None else None
    plano = filtro.navegador_2d.planos.get(filtro.nome_visao) if getattr(filtro, "navegador_2d", None) else None
    if renderer is None or plano is None:
        return None
    disp = qt_para_vtk_display_xy(inter, x_qt, y_qt)
    if disp is None:
        return None
    return display_to_plane_world(renderer, disp[0], disp[1], plano.GetOrigin(), plano.GetNormal())


def tentar_clique_atlas_2d(filtro: Any, x_qt: float, y_qt: float) -> bool:
    """Se o Atlas Educativo estiver ativo, resolve clique 2D -> mundo RAS e seleciona a estrutura."""
    if not atlas_ativo_no_filtro(filtro):
        return False
    win = filtro._obter_viewer_host() if hasattr(filtro, "_obter_viewer_host") else None
    ga = getattr(win, "gerenciador_atlas", None)
    if ga is None:
        return False
    pos_w = resolver_mundo_no_plano_2d(filtro, x_qt, y_qt)
    if pos_w is None:
        return False
    return bool(ga.on_clique_mundo(pos_w[0], pos_w[1], pos_w[2], visao=str(filtro.nome_visao)))


def atualizar_hover_atlas_2d(
    filtro: Any,
    x_qt: float,
    y_qt: float,
    *,
    min_interval_s: float = 0.08,
) -> bool:
    """Atualiza o indicador discreto de estrutura sob o cursor (throttled, sem re-render VTK)."""
    if not atlas_ativo_no_filtro(filtro):
        return False
    win = filtro._obter_viewer_host() if hasattr(filtro, "_obter_viewer_host") else None
    ga = getattr(win, "gerenciador_atlas", None)
    if ga is None or not hasattr(ga, "on_hover_mundo"):
        return False
    agora = time.monotonic()
    if agora - float(getattr(filtro, "_ultimo_hover_atlas_ts", 0.0)) < float(min_interval_s):
        return False
    filtro._ultimo_hover_atlas_ts = agora
    pos_w = resolver_mundo_no_plano_2d(filtro, x_qt, y_qt)
    if pos_w is None:
        ga.on_hover_mundo(None)
        return False
    ga.on_hover_mundo(pos_w[0], pos_w[1], pos_w[2], visao=str(filtro.nome_visao))
    return True


def limpar_hover_atlas_2d(filtro: Any) -> None:
    """Limpa o indicador de estrutura sob o cursor ao sair do viewport."""
    if not atlas_ativo_no_filtro(filtro):
        return
    win = filtro._obter_viewer_host() if hasattr(filtro, "_obter_viewer_host") else None
    ga = getattr(win, "gerenciador_atlas", None)
    if ga is not None and hasattr(ga, "on_hover_mundo"):
        ga.on_hover_mundo(None)


def tratar_press_alt_atlas(filtro: Any, ev: Any) -> bool:
    """Captura `Alt + Clique Esquerdo` como inspeção direta do Atlas acima de qualquer ferramenta."""
    if ev.button() != Qt.MouseButton.LeftButton:
        return False
    mods = ev.modifiers() if hasattr(ev, "modifiers") else Qt.KeyboardModifier.NoModifier
    if not (mods & Qt.KeyboardModifier.AltModifier) or not atlas_ativo_no_filtro(filtro):
        return False
    filtro._atlas_alt_click_ativo = True
    filtro._press_pos_xy = (float(ev.position().x()), float(ev.position().y()))
    return True


def tratar_release_alt_atlas(filtro: Any, ev: Any) -> bool:
    """Conclui `Alt + Clique Esquerdo` inspecionando o Atlas no release sem acionar régua/ROI."""
    if not getattr(filtro, "_atlas_alt_click_ativo", False):
        return False
    if ev.button() != Qt.MouseButton.LeftButton and ev.buttons() != Qt.MouseButton.NoButton:
        return False
    filtro._atlas_alt_click_ativo = False
    rx, ry = float(ev.position().x()), float(ev.position().y())
    px, py = getattr(filtro, "_press_pos_xy", (rx, ry))
    if math.hypot(rx - px, ry - py) <= _LIMIAR_ALT_TAP_PX:
        tentar_clique_atlas_2d(filtro, rx, ry)
    return True


def iniciar_botao_desativado(filtro: Any, ev: Any) -> None:
    """Captura botão em `'none'` com cursor neutro (sem iniciar W/L, Zoom, Pan ou medição)."""
    filtro._botao_desativado_ativo = ev.button()
    filtro._press_pos_xy = (float(ev.position().x()), float(ev.position().y()))
    inter = getattr(filtro, "interactor", None)
    if inter is not None:
        inter.setCursor(Qt.CursorShape.ArrowCursor)


def finalizar_botao_desativado(filtro: Any, ev: Any) -> bool:
    """Consome release de botão em `'none'`, preservando `atlas_pick` no clique curto esquerdo."""
    btn_ativo = getattr(filtro, "_botao_desativado_ativo", None)
    if btn_ativo is None:
        return False
    if ev.button() != btn_ativo and ev.buttons() != Qt.MouseButton.NoButton:
        return False
    filtro._botao_desativado_ativo = None
    rx, ry = float(ev.position().x()), float(ev.position().y())
    px, py = getattr(filtro, "_press_pos_xy", (rx, ry))
    if btn_ativo == Qt.MouseButton.LeftButton and math.hypot(rx - px, ry - py) <= _LIMIAR_TAP_ATLAS_PX:
        tentar_clique_atlas_2d(filtro, rx, ry)
    inter = getattr(filtro, "interactor", None)
    if inter is not None:
        inter.setCursor(filtro._cursor_padrao_ferramenta() if hasattr(filtro, "_cursor_padrao_ferramenta") else Qt.CursorShape.ArrowCursor)
    return True
