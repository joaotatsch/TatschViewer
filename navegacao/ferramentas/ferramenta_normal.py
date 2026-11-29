# -*- coding: utf-8 -*-
"""
Ferramenta de navegação padrão 2D:
- Hit-test analítico 2D em coordenadas de tela (CPU puro — ZERO vtkPropPicker/vtkCellPicker no hover).
- Sincroniza WW/WL entre os 3 planos MPR (Axial, Coronal, Sagital) durante arraste
  (segurar `Shift` ajusta apenas o viewport individual).
- Suporta modos rápidos do botão esquerdo (`W`, `Z`, `P`) e renderização coalescida a 60 Hz.
- Exibe leitura em tempo real sob o cursor (`HU` em CT ou `SI` em MR) via interseção analítica
  raio-plano com throttle de ~100 ms.
"""
from __future__ import annotations

import math
import time
from typing import Any, Optional

from PyQt6.QtCore import Qt
from vtkmodules.vtkRenderingCore import vtkCellPicker

from ..ferramentas_base import FerramentaBase
from ..hit_test_2d import display_to_plane_world, hit_test_medidas_2d, world_to_display_xy
from ..interacao_atlas_2d import (
    atlas_ativo_no_filtro,
    limiar_tap_atlas_px,
    qt_para_vtk_display_xy,
    tentar_clique_atlas_2d,
)

_VISOES_MPR = frozenset({"Axial", "Coronal", "Sagital"})


def _agendar_ou_renderizar(filtro: Any, render_window: Any) -> None:
    if render_window is None:
        return
    coord = getattr(filtro, "coordenador", None) or filtro.parent()
    sched = getattr(coord, "render_scheduler", None)
    if sched is not None:
        sched.request_render(render_window)
    else:
        render_window.Render()


class FerramentaNormal(FerramentaBase):
    def _pos_mundo_no_plano(self, event: Any, filtro: Any, renderer: Any) -> Optional[tuple[float, float, float]]:
        disp = qt_para_vtk_display_xy(filtro.interactor, event.position().x(), event.position().y())
        plano = filtro.navegador_2d.planos.get(filtro.nome_visao)
        if disp is None or plano is None:
            return None
        return display_to_plane_world(renderer, disp[0], disp[1], plano.GetOrigin(), plano.GetNormal())

    def on_mouse_press(self, event: Any, filtro: Any) -> bool:
        if event.button() == Qt.MouseButton.LeftButton:
            coord = getattr(filtro, "coordenador", None) or filtro.parent()
            disp = qt_para_vtk_display_xy(filtro.interactor, event.position().x(), event.position().y())
            if disp is None:
                return False
            x_vtk, y_vtk = disp
            renderer = filtro.interactor.GetRenderWindow().GetRenderers().GetFirstRenderer()

            # 1. Seleção analítica de medidas existentes (zero OpenGL PickProp!)
            cm = getattr(coord, "coordenador_medidas", None)
            if renderer and cm is not None and cm.medidas:
                medida_acertada = hit_test_medidas_2d(
                    (x_vtk, y_vtk),
                    cm.medidas,
                    filtro.nome_visao,
                    lambda pt: world_to_display_xy(renderer, pt),
                    tol_px=10.0,
                )
                if medida_acertada is not None:
                    if filtro.medida_selecionada and filtro.medida_selecionada is not medida_acertada:
                        filtro.medida_selecionada.selecionar(False)
                    filtro.medida_selecionada = medida_acertada
                    medida_acertada.selecionar(True)
                    filtro.interactor.setCursor(Qt.CursorShape.ClosedHandCursor)
                    pos_w = self._pos_mundo_no_plano(event, filtro, renderer)
                    if pos_w is not None:
                        filtro.ultima_posicao_medida = pos_w
                    else:
                        cell_picker = vtkCellPicker()
                        cell_picker.Pick(x_vtk, y_vtk, 0.0, renderer)
                        filtro.ultima_posicao_medida = cell_picker.GetPickPosition()
                    filtro.arrastando_medida = True
                    _agendar_ou_renderizar(filtro, filtro.interactor.GetRenderWindow())
                    return True
                elif getattr(filtro, "medida_selecionada", None):
                    filtro.medida_selecionada.selecionar(False)
                    filtro.medida_selecionada = None
                    _agendar_ou_renderizar(filtro, filtro.interactor.GetRenderWindow())

            # 2. Hit test analítico para linhas de projeção MIP/slab (somente se projeção != Normal)
            proj = getattr(coord, "operador_projecao", None)
            if renderer and proj is not None and proj.modos.get(filtro.nome_visao, "Normal") != "Normal":
                pos = self._pos_mundo_no_plano(event, filtro, renderer)
                if pos is not None:
                    filtro.alvo_arraste = filtro._hit_test(pos)
                    if filtro.alvo_arraste:
                        filtro.interactor.setCursor(Qt.CursorShape.ClosedHandCursor)
                        return True

            # 3. Interação no fundo: Ctrl = Rotação 2D; senão respeita modo W / Z / P (com guarda de 4 px para Atlas)
            filtro.ultimo_pos_x = event.position().x()
            filtro.ultimo_pos_y = event.position().y()
            filtro._normal_press_xy = (float(filtro.ultimo_pos_x), float(filtro.ultimo_pos_y))
            filtro._normal_drag_confirmado = not atlas_ativo_no_filtro(filtro)
            if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
                filtro.arrastando_rotacao = True
                filtro._normal_drag_confirmado = True
                return True

            modo_esq = str(getattr(filtro, "modo_esquerdo", "W")).upper()
            if modo_esq == "Z":
                filtro.arrastando_zoom = True
                if filtro._normal_drag_confirmado:
                    filtro.interactor.setCursor(Qt.CursorShape.SizeVerCursor)
                return True
            if modo_esq == "P":
                filtro.arrastando_pan = True
                if filtro._normal_drag_confirmado:
                    filtro.interactor.setCursor(Qt.CursorShape.ClosedHandCursor)
                return True

            filtro.arrastando_janelamento = True
            return True

        return False

    def on_mouse_move(self, event: Any, filtro: Any) -> bool:
        coord = getattr(filtro, "coordenador", None) or filtro.parent()

        if event.buttons() == Qt.MouseButton.NoButton:
            renderer = filtro.interactor.GetRenderWindow().GetRenderers().GetFirstRenderer()
            if not renderer:
                return False
            dpr = filtro.interactor.devicePixelRatioF()
            x_vtk = event.position().x() * dpr
            y_vtk = (filtro.interactor.height() - event.position().y()) * dpr

            # Hover analítico 2D sobre medidas (CPU puro, zero OpenGL picking!)
            cm = getattr(coord, "coordenador_medidas", None)
            if cm is not None and cm.medidas:
                hit_med = hit_test_medidas_2d(
                    (x_vtk, y_vtk),
                    cm.medidas,
                    filtro.nome_visao,
                    lambda pt: world_to_display_xy(renderer, pt),
                    tol_px=10.0,
                )
                if hit_med is not None:
                    filtro.interactor.setCursor(Qt.CursorShape.OpenHandCursor)
                    return False

            # Hover analítico sobre linhas MIP (somente quando MIP/MinIP/Avg estiver ativo!)
            proj = getattr(coord, "operador_projecao", None)
            linhas_visiveis = proj is not None and proj.modos.get(filtro.nome_visao, "Normal") != "Normal"
            pos_world: Optional[tuple[float, float, float]] = None

            if linhas_visiveis:
                pos_world = self._pos_mundo_no_plano(event, filtro, renderer)
                alvo = filtro._hit_test(pos_world) if pos_world is not None else None
                if alvo == "Centro":
                    filtro.interactor.setCursor(Qt.CursorShape.SizeAllCursor)
                elif alvo in ("Sagital", "Coronal", "Axial"):
                    filtro.interactor.setCursor(Qt.CursorShape.OpenHandCursor)
                elif alvo and alvo.startswith("Espessura_"):
                    v_alvo = alvo.split("_")[1]
                    if v_alvo == "Sagital" or (v_alvo == "Coronal" and filtro.nome_visao == "Sagital"):
                        filtro.interactor.setCursor(Qt.CursorShape.SizeHorCursor)
                    else:
                        filtro.interactor.setCursor(Qt.CursorShape.SizeVerCursor)
                else:
                    filtro.interactor.setCursor(Qt.CursorShape.ArrowCursor)
            else:
                filtro.interactor.setCursor(Qt.CursorShape.ArrowCursor)

            # Leitura HU/SI sob o cursor com throttle de 100 ms em CPU puro (interseção raio-plano)
            agora = time.monotonic()
            if agora - float(getattr(filtro, "_ultimo_hover_hud_ts", 0.0)) >= 0.10:
                filtro._ultimo_hover_hud_ts = agora
                if pos_world is None:
                    pos_world = self._pos_mundo_no_plano(event, filtro, renderer)
                nav = filtro.navegador_2d
                if pos_world is not None and hasattr(nav, "amostrar_valor_mundo") and hasattr(nav, "atualizar_overlays_viewport"):
                    val = nav.amostrar_valor_mundo(filtro.nome_visao, pos_world)
                    if val is not None:
                        nav.atualizar_overlays_viewport(filtro.nome_visao, cursor_valor=val)
                        _agendar_ou_renderizar(filtro, filtro.interactor.GetRenderWindow())
            return False

        # Arrastando medida (interseção raio-plano em CPU)
        if getattr(filtro, "arrastando_medida", False):
            renderer = filtro.interactor.GetRenderWindow().GetRenderers().GetFirstRenderer()
            if renderer:
                pos_atual = self._pos_mundo_no_plano(event, filtro, renderer)
                if pos_atual is not None and filtro.ultima_posicao_medida is not None:
                    filtro.medida_selecionada.mover(
                        pos_atual[0] - filtro.ultima_posicao_medida[0],
                        pos_atual[1] - filtro.ultima_posicao_medida[1],
                        pos_atual[2] - filtro.ultima_posicao_medida[2],
                    )
                    filtro.ultima_posicao_medida = pos_atual
                    _agendar_ou_renderizar(filtro, filtro.interactor.GetRenderWindow())
            return True

        # Arrastando Hit Target (linhas MIP / planos cruzados)
        if getattr(filtro, "alvo_arraste", None) and event.buttons() & Qt.MouseButton.LeftButton:
            renderer = filtro.interactor.GetRenderWindow().GetRenderers().GetFirstRenderer()
            if renderer:
                pos = self._pos_mundo_no_plano(event, filtro, renderer)
                if pos is None:
                    return True
                cx = filtro.navegador_2d.planos["Sagital"].GetOrigin()[0]
                cy = filtro.navegador_2d.planos["Coronal"].GetOrigin()[1]
                cz = filtro.navegador_2d.planos["Axial"].GetOrigin()[2]
                centros = {"Sagital": cx, "Coronal": cy, "Axial": cz}
                idx_map = {"Sagital": 0, "Coronal": 1, "Axial": 2}

                if filtro.alvo_arraste.startswith("Espessura_"):
                    v_alvo = filtro.alvo_arraste.split("_")[1]
                    proj = getattr(coord, "operador_projecao", None)
                    if proj:
                        nova_esp = abs(pos[idx_map[v_alvo]] - centros[v_alvo]) * 2.0
                        proj.aplicar_projecao_individual(v_alvo, proj.modos[v_alvo], nova_esp)
                        if filtro.espessura_callback:
                            filtro.espessura_callback(nova_esp)
                        filtro._renderizar_seguro()
                elif filtro.alvo_arraste == "Centro":
                    visoes_cruzadas = []
                    if filtro.nome_visao == "Axial":
                        visoes_cruzadas = ["Sagital", "Coronal"]
                    elif filtro.nome_visao == "Coronal":
                        visoes_cruzadas = ["Sagital", "Axial"]
                    elif filtro.nome_visao == "Sagital":
                        visoes_cruzadas = ["Coronal", "Axial"]
                    v1, v2 = visoes_cruzadas[0], visoes_cruzadas[1]
                    plano1 = filtro.navegador_2d.planos[v1]
                    plano2 = filtro.navegador_2d.planos[v2]
                    origem1 = list(plano1.GetOrigin())
                    origem2 = list(plano2.GetOrigin())
                    origem1[idx_map[v1]] = pos[idx_map[v1]]
                    origem2[idx_map[v2]] = pos[idx_map[v2]]
                    plano1.SetOrigin(origem1)
                    plano2.SetOrigin(origem2)
                    p = filtro.navegador_2d.planos
                    if "Sagital" in p and "Coronal" in p and "Axial" in p:
                        nx = p["Sagital"].GetOrigin()[0]
                        ny = p["Coronal"].GetOrigin()[1]
                        nz = p["Axial"].GetOrigin()[2]
                        if getattr(coord, "operador_projecao", None):
                            coord.operador_projecao.atualizar_linhas(nx, ny, nz, p)
                        if hasattr(filtro, "_sincronizar_scrollbars_mpr"):
                            filtro._sincronizar_scrollbars_mpr()
                        if getattr(coord, "operador_crosshair", None):
                            coord.operador_crosshair.atualizar_posicao([nx, ny, nz], p)
                    if hasattr(filtro.navegador_2d, "atualizar_todos_overlays"):
                        filtro.navegador_2d.atualizar_todos_overlays()
                    filtro._renderizar_seguro()
                else:
                    v_arrastada = filtro.alvo_arraste
                    plano = filtro.navegador_2d.planos[v_arrastada]
                    origem = list(plano.GetOrigin())
                    origem[idx_map[v_arrastada]] = pos[idx_map[v_arrastada]]
                    plano.SetOrigin(origem)
                    p = filtro.navegador_2d.planos
                    if "Sagital" in p and "Coronal" in p and "Axial" in p:
                        nx = p["Sagital"].GetOrigin()[0]
                        ny = p["Coronal"].GetOrigin()[1]
                        nz = p["Axial"].GetOrigin()[2]
                        if getattr(coord, "operador_projecao", None):
                            coord.operador_projecao.atualizar_linhas(nx, ny, nz, p)
                        if hasattr(filtro, "_sincronizar_scrollbars_mpr"):
                            filtro._sincronizar_scrollbars_mpr()
                        if getattr(coord, "operador_crosshair", None):
                            coord.operador_crosshair.atualizar_posicao([nx, ny, nz], p)
                    if hasattr(filtro.navegador_2d, "atualizar_todos_overlays"):
                        filtro.navegador_2d.atualizar_todos_overlays()
                    filtro._renderizar_seguro()
            return True

        # Guarda clique curto (<= 6 px) quando o Atlas está ativo: não altera W/L, Zoom nem Pan antes do arraste
        if any(getattr(filtro, f, False) for f in ("arrastando_janelamento", "arrastando_zoom", "arrastando_pan")):
            if not getattr(filtro, "_normal_drag_confirmado", True):
                px, py = getattr(filtro, "_normal_press_xy", (0.0, 0.0))
                if math.hypot(float(event.position().x()) - px, float(event.position().y()) - py) <= limiar_tap_atlas_px():
                    return True
                filtro._normal_drag_confirmado = True
                filtro.ultimo_pos_x, filtro.ultimo_pos_y = px, py
                if getattr(filtro, "arrastando_zoom", False):
                    filtro.interactor.setCursor(Qt.CursorShape.SizeVerCursor)
                elif getattr(filtro, "arrastando_pan", False):
                    filtro.interactor.setCursor(Qt.CursorShape.ClosedHandCursor)

        # Janelamento sincronizado nos 3 planos MPR (Shift = individual; coalescido a 60 Hz)
        if getattr(filtro, "arrastando_janelamento", False):
            dx = event.position().x() - filtro.ultimo_pos_x
            dy = event.position().y() - filtro.ultimo_pos_y
            shift_ativo = bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
            if hasattr(filtro, "_executar_janelamento_direto"):
                filtro._executar_janelamento_direto(dx, dy, shift_individual=shift_ativo)
            else:
                ator = filtro.navegador_2d.atores.get(filtro.nome_visao)
                if ator:
                    ww_atual = ator.GetProperty().GetColorWindow()
                    wl_atual = ator.GetProperty().GetColorLevel()
                    novo_ww = max(1.0, ww_atual + dx * 2.0)
                    novo_wl = wl_atual - dy * 2.0
                    if filtro.nome_visao in _VISOES_MPR and not shift_ativo:
                        for v_mpr in ("Axial", "Coronal", "Sagital"):
                            if v_mpr in filtro.navegador_2d.atores:
                                filtro.navegador_2d.atualizar_janelamento(v_mpr, novo_ww, novo_wl)
                        filtro._renderizar_seguro()
                    else:
                        filtro.navegador_2d.atualizar_janelamento(filtro.nome_visao, novo_ww, novo_wl)
                        _agendar_ou_renderizar(filtro, filtro.interactor.GetRenderWindow())
                    if filtro.janelamento_callback:
                        filtro.janelamento_callback(novo_ww, novo_wl)
            filtro.ultimo_pos_x = event.position().x()
            filtro.ultimo_pos_y = event.position().y()
            return True

        # Zoom pelo botão esquerdo (atalho Z)
        if getattr(filtro, "arrastando_zoom", False):
            dy = event.position().y() - filtro.ultimo_pos_y
            if hasattr(filtro, "_executar_zoom_direto"):
                filtro._executar_zoom_direto(dy)
            else:
                renderer = filtro.interactor.GetRenderWindow().GetRenderers().GetFirstRenderer()
                if renderer:
                    cam = renderer.GetActiveCamera()
                    if cam:
                        fator = max(0.25, min(4.0, 1.0 + dy * 0.008))
                        cam.SetParallelScale(max(1.0, cam.GetParallelScale() * fator))
                        renderer.ResetCameraClippingRange()
                        if hasattr(filtro.navegador_2d, "atualizar_overlays_viewport"):
                            filtro.navegador_2d.atualizar_overlays_viewport(filtro.nome_visao)
                        _agendar_ou_renderizar(filtro, filtro.interactor.GetRenderWindow())
            filtro.ultimo_pos_x = event.position().x()
            filtro.ultimo_pos_y = event.position().y()
            return True

        # Pan pelo botão esquerdo (atalho P)
        if getattr(filtro, "arrastando_pan", False):
            dx = event.position().x() - filtro.ultimo_pos_x
            dy = event.position().y() - filtro.ultimo_pos_y
            if hasattr(filtro, "_executar_pan_direto"):
                filtro._executar_pan_direto(dx, dy)
            else:
                renderer = filtro.interactor.GetRenderWindow().GetRenderers().GetFirstRenderer()
                if renderer:
                    cam = renderer.GetActiveCamera()
                    h = max(1, filtro.interactor.height())
                    if cam:
                        mm_por_px = (2.0 * cam.GetParallelScale()) / float(h)
                        pos_c = cam.GetPosition()
                        foc = cam.GetFocalPoint()
                        up = cam.GetViewUp()
                        proj_v = (foc[0] - pos_c[0], foc[1] - pos_c[1], foc[2] - pos_c[2])
                        p_mag = max(1e-9, (proj_v[0] ** 2 + proj_v[1] ** 2 + proj_v[2] ** 2) ** 0.5)
                        u_mag = max(1e-9, (up[0] ** 2 + up[1] ** 2 + up[2] ** 2) ** 0.5)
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
                        _agendar_ou_renderizar(filtro, filtro.interactor.GetRenderWindow())
            filtro.ultimo_pos_x = event.position().x()
            filtro.ultimo_pos_y = event.position().y()
            return True

        # Rotação 2D (Ctrl + Left)
        if getattr(filtro, "arrastando_rotacao", False):
            dx = event.position().x() - filtro.ultimo_pos_x
            renderer = filtro.interactor.GetRenderWindow().GetRenderers().GetFirstRenderer()
            if renderer:
                camera = renderer.GetActiveCamera()
                if camera:
                    camera.Roll(dx * 0.5)
                    filtro.navegador_2d.atualizar_bussola()
                    _agendar_ou_renderizar(filtro, filtro.interactor.GetRenderWindow())
            filtro.ultimo_pos_x = event.position().x()
            filtro.ultimo_pos_y = event.position().y()
            return True

        return False

    def on_mouse_release(self, event: Any, filtro: Any) -> bool:
        if event.button() == Qt.MouseButton.LeftButton:
            if getattr(filtro, "arrastando_medida", False):
                filtro.arrastando_medida = False
                filtro.ultima_posicao_medida = None
                filtro.interactor.setCursor(Qt.CursorShape.OpenHandCursor)
                return True

            px, py = getattr(filtro, "_normal_press_xy", (-1e9, -1e9))
            rx, ry = float(event.position().x()), float(event.position().y())
            drag_confirmado = getattr(filtro, "_normal_drag_confirmado", True)
            if (not drag_confirmado or math.hypot(rx - px, ry - py) <= limiar_tap_atlas_px()) and not getattr(filtro, "alvo_arraste", None):
                tentar_clique_atlas_2d(filtro, rx, ry)
            filtro._normal_drag_confirmado = False
            filtro.arrastando_janelamento = False
            filtro.arrastando_rotacao = False
            filtro.arrastando_zoom = False
            filtro.arrastando_pan = False
            if getattr(filtro, "alvo_arraste", None):
                filtro.alvo_arraste = None
            filtro.interactor.setCursor(Qt.CursorShape.ArrowCursor)
            return True
        return False
