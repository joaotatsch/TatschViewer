# -*- coding: utf-8 -*-
"""
Ferramenta de navegação padrão 2D:
- Sincroniza WW/WL entre os 3 planos MPR (Axial, Coronal, Sagital) durante arraste
  com o botão esquerdo (segurar `Shift` ajusta apenas o viewport individual).
- Suporta modos rápidos do botão esquerdo via atalhos `W` (Janelamento), `Z` (Zoom) e `P` (Pan).
- Exibe leitura em tempo real sob o cursor (`HU` em CT ou `SI` em MR) com throttle de ~80 ms.
"""
from __future__ import annotations

import time
from typing import Any

import vtk
from PyQt6.QtCore import Qt

from ..ferramentas_base import FerramentaBase

_VISOES_MPR = frozenset({"Axial", "Coronal", "Sagital"})


class FerramentaNormal(FerramentaBase):
    def on_mouse_press(self, event: Any, filtro: Any) -> bool:
        if event.button() == Qt.MouseButton.LeftButton:
            # Seleção de medidas existentes
            if hasattr(filtro.parent(), "coordenador_medidas") and filtro.parent().coordenador_medidas.medidas:
                dpr = filtro.interactor.devicePixelRatioF()
                x_vtk = event.position().x() * dpr
                y_vtk = (filtro.interactor.height() - event.position().y()) * dpr
                renderer = filtro.interactor.GetRenderWindow().GetRenderers().GetFirstRenderer()
                if renderer:
                    prop_picker = vtk.vtkPropPicker()
                    prop_picker.PickProp(x_vtk, y_vtk, renderer)
                    prop_hit = prop_picker.GetViewProp()
                    medida_acertada = None
                    for med in filtro.parent().coordenador_medidas.medidas:
                        if prop_hit is med.actor or prop_hit is med.text_actor:
                            medida_acertada = med
                            break
                    if medida_acertada:
                        if filtro.medida_selecionada and filtro.medida_selecionada is not medida_acertada:
                            filtro.medida_selecionada.selecionar(False)
                        filtro.medida_selecionada = medida_acertada
                        medida_acertada.selecionar(True)
                        filtro.interactor.setCursor(Qt.CursorShape.ClosedHandCursor)
                        cell_picker = vtk.vtkCellPicker()
                        cell_picker.Pick(x_vtk, y_vtk, 0.0, renderer)
                        filtro.ultima_posicao_medida = cell_picker.GetPickPosition()
                        filtro.arrastando_medida = True
                        filtro.interactor.GetRenderWindow().Render()
                        return True
                    else:
                        if getattr(filtro, "medida_selecionada", None):
                            filtro.medida_selecionada.selecionar(False)
                            filtro.medida_selecionada = None
                            filtro.interactor.GetRenderWindow().Render()

            # Hit test normal para arrastar linhas de projeção / espessura MIP
            dpr = filtro.interactor.devicePixelRatioF()
            x_vtk = event.position().x() * dpr
            y_vtk = (filtro.interactor.height() - event.position().y()) * dpr
            renderer = filtro.interactor.GetRenderWindow().GetRenderers().GetFirstRenderer()
            if renderer:
                filtro.picker.SetTolerance(0.0)
                filtro.picker.Pick(x_vtk, y_vtk, 0.0, renderer)
                pos = filtro.picker.GetPickPosition()
                filtro.alvo_arraste = filtro._hit_test(pos)
                if filtro.alvo_arraste:
                    filtro.interactor.setCursor(Qt.CursorShape.ClosedHandCursor)
                    return True

            # Interação no fundo: Ctrl = Rotação 2D; senão respeita modo W / Z / P
            filtro.ultimo_pos_x = event.position().x()
            filtro.ultimo_pos_y = event.position().y()
            if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
                filtro.arrastando_rotacao = True
                return True

            modo_esq = str(getattr(filtro, "modo_esquerdo", "W")).upper()
            if modo_esq == "Z":
                filtro.arrastando_zoom = True
                filtro.interactor.setCursor(Qt.CursorShape.SizeVerCursor)
                return True
            if modo_esq == "P":
                filtro.arrastando_pan = True
                filtro.interactor.setCursor(Qt.CursorShape.ClosedHandCursor)
                return True

            filtro.arrastando_janelamento = True
            return True

        return False

    def on_mouse_move(self, event: Any, filtro: Any) -> bool:
        if event.buttons() == Qt.MouseButton.NoButton:
            renderer = filtro.interactor.GetRenderWindow().GetRenderers().GetFirstRenderer()
            dpr = filtro.interactor.devicePixelRatioF()
            x_vtk = event.position().x() * dpr
            y_vtk = (filtro.interactor.height() - event.position().y()) * dpr

            # Hover sobre medidas
            if renderer and hasattr(filtro.parent(), "coordenador_medidas") and filtro.parent().coordenador_medidas.medidas:
                prop_picker = vtk.vtkPropPicker()
                prop_picker.PickProp(x_vtk, y_vtk, renderer)
                prop_hit = prop_picker.GetViewProp()
                for med in filtro.parent().coordenador_medidas.medidas:
                    if prop_hit is med.actor or prop_hit is med.text_actor:
                        filtro.interactor.setCursor(Qt.CursorShape.OpenHandCursor)
                        return False

            if renderer:
                filtro.picker.SetTolerance(0.0)
                filtro.picker.Pick(x_vtk, y_vtk, 0.0, renderer)
                pos = filtro.picker.GetPickPosition()
                alvo = filtro._hit_test(pos)
                if alvo == "Centro":
                    filtro.interactor.setCursor(Qt.CursorShape.SizeAllCursor)
                elif alvo in ["Sagital", "Coronal", "Axial"]:
                    filtro.interactor.setCursor(Qt.CursorShape.OpenHandCursor)
                elif alvo and alvo.startswith("Espessura_"):
                    v_alvo = alvo.split("_")[1]
                    if v_alvo == "Sagital" or (v_alvo == "Coronal" and filtro.nome_visao == "Sagital"):
                        filtro.interactor.setCursor(Qt.CursorShape.SizeHorCursor)
                    else:
                        filtro.interactor.setCursor(Qt.CursorShape.SizeVerCursor)
                else:
                    filtro.interactor.setCursor(Qt.CursorShape.ArrowCursor)

                # Amostragem HU/SI sob o cursor com throttle de 80 ms (baixo custo de CPU)
                agora = time.monotonic()
                if agora - float(getattr(filtro, "_ultimo_hover_hud_ts", 0.0)) >= 0.08:
                    filtro._ultimo_hover_hud_ts = agora
                    nav = filtro.navegador_2d
                    if hasattr(nav, "amostrar_valor_mundo") and hasattr(nav, "atualizar_overlays_viewport"):
                        val = nav.amostrar_valor_mundo(filtro.nome_visao, pos)
                        if val is not None:
                            nav.atualizar_overlays_viewport(filtro.nome_visao, cursor_valor=val)
                            filtro.interactor.GetRenderWindow().Render()
            return False

        # Arrastando medida
        if getattr(filtro, "arrastando_medida", False):
            dpr = filtro.interactor.devicePixelRatioF()
            x_vtk = event.position().x() * dpr
            y_vtk = (filtro.interactor.height() - event.position().y()) * dpr
            renderer = filtro.interactor.GetRenderWindow().GetRenderers().GetFirstRenderer()
            if renderer:
                cell_picker = vtk.vtkCellPicker()
                cell_picker.Pick(x_vtk, y_vtk, 0.0, renderer)
                pos_atual = cell_picker.GetPickPosition()
                filtro.medida_selecionada.mover(
                    pos_atual[0] - filtro.ultima_posicao_medida[0],
                    pos_atual[1] - filtro.ultima_posicao_medida[1],
                    pos_atual[2] - filtro.ultima_posicao_medida[2],
                )
                filtro.ultima_posicao_medida = pos_atual
                filtro.interactor.GetRenderWindow().Render()
            return True

        # Arrastando Hit Target (linhas MIP / planos cruzados)
        if getattr(filtro, "alvo_arraste", None) and event.buttons() & Qt.MouseButton.LeftButton:
            dpr = filtro.interactor.devicePixelRatioF()
            x_vtk = event.position().x() * dpr
            y_vtk = (filtro.interactor.height() - event.position().y()) * dpr
            renderer = filtro.interactor.GetRenderWindow().GetRenderers().GetFirstRenderer()
            if renderer:
                filtro.picker.SetTolerance(0.0)
                filtro.picker.Pick(x_vtk, y_vtk, 0.0, renderer)
                pos = filtro.picker.GetPickPosition()
                cx = filtro.navegador_2d.planos["Sagital"].GetOrigin()[0]
                cy = filtro.navegador_2d.planos["Coronal"].GetOrigin()[1]
                cz = filtro.navegador_2d.planos["Axial"].GetOrigin()[2]
                centros = {"Sagital": cx, "Coronal": cy, "Axial": cz}
                idx_map = {"Sagital": 0, "Coronal": 1, "Axial": 2}

                if filtro.alvo_arraste.startswith("Espessura_"):
                    v_alvo = filtro.alvo_arraste.split("_")[1]
                    proj = filtro.parent().operador_projecao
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
                        if hasattr(filtro.parent(), "operador_projecao") and filtro.parent().operador_projecao:
                            filtro.parent().operador_projecao.atualizar_linhas(nx, ny, nz, p)
                        if hasattr(filtro, "_sincronizar_scrollbars_mpr"):
                            filtro._sincronizar_scrollbars_mpr()
                        if hasattr(filtro.parent(), "operador_crosshair") and filtro.parent().operador_crosshair:
                            filtro.parent().operador_crosshair.atualizar_posicao([nx, ny, nz], p)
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
                        if hasattr(filtro.parent(), "operador_projecao") and filtro.parent().operador_projecao:
                            filtro.parent().operador_projecao.atualizar_linhas(nx, ny, nz, p)
                        if hasattr(filtro, "_sincronizar_scrollbars_mpr"):
                            filtro._sincronizar_scrollbars_mpr()
                        if hasattr(filtro.parent(), "operador_crosshair") and filtro.parent().operador_crosshair:
                            filtro.parent().operador_crosshair.atualizar_posicao([nx, ny, nz], p)
                    if hasattr(filtro.navegador_2d, "atualizar_todos_overlays"):
                        filtro.navegador_2d.atualizar_todos_overlays()
                    filtro._renderizar_seguro()
            return True

        # Janelamento sincronizado nos 3 planos MPR (Shift = individual; TELA 1..6 = individual)
        if getattr(filtro, "arrastando_janelamento", False):
            dx = event.position().x() - filtro.ultimo_pos_x
            dy = event.position().y() - filtro.ultimo_pos_y
            ator = filtro.navegador_2d.atores.get(filtro.nome_visao)
            if ator:
                ww_atual = ator.GetProperty().GetColorWindow()
                wl_atual = ator.GetProperty().GetColorLevel()
                sensibilidade = 2.0
                novo_ww = max(1.0, ww_atual + dx * sensibilidade)
                novo_wl = wl_atual - dy * sensibilidade

                shift_ativo = bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
                if filtro.nome_visao in _VISOES_MPR and not shift_ativo:
                    for v_mpr in ("Axial", "Coronal", "Sagital"):
                        if v_mpr in filtro.navegador_2d.atores:
                            filtro.navegador_2d.atualizar_janelamento(v_mpr, novo_ww, novo_wl)
                    filtro._renderizar_seguro()
                else:
                    filtro.navegador_2d.atualizar_janelamento(filtro.nome_visao, novo_ww, novo_wl)
                    filtro.interactor.GetRenderWindow().Render()

                if filtro.janelamento_callback:
                    filtro.janelamento_callback(novo_ww, novo_wl)
            filtro.ultimo_pos_x = event.position().x()
            filtro.ultimo_pos_y = event.position().y()
            return True

        # Zoom pelo botão esquerdo (atalho Z)
        if getattr(filtro, "arrastando_zoom", False):
            dy = event.position().y() - filtro.ultimo_pos_y
            renderer = filtro.interactor.GetRenderWindow().GetRenderers().GetFirstRenderer()
            if renderer:
                cam = renderer.GetActiveCamera()
                if cam:
                    fator = max(0.25, min(4.0, 1.0 + dy * 0.008))
                    cam.SetParallelScale(max(1.0, cam.GetParallelScale() * fator))
                    renderer.ResetCameraClippingRange()
                    if hasattr(filtro.navegador_2d, "atualizar_overlays_viewport"):
                        filtro.navegador_2d.atualizar_overlays_viewport(filtro.nome_visao)
                    filtro.interactor.GetRenderWindow().Render()
            filtro.ultimo_pos_x = event.position().x()
            filtro.ultimo_pos_y = event.position().y()
            return True

        # Pan pelo botão esquerdo (atalho P)
        if getattr(filtro, "arrastando_pan", False):
            dx = event.position().x() - filtro.ultimo_pos_x
            dy = event.position().y() - filtro.ultimo_pos_y
            renderer = filtro.interactor.GetRenderWindow().GetRenderers().GetFirstRenderer()
            if renderer:
                cam = renderer.GetActiveCamera()
                h = max(1, filtro.interactor.height())
                if cam:
                    mm_por_px = (2.0 * cam.GetParallelScale()) / float(h)
                    pos = cam.GetPosition()
                    foc = cam.GetFocalPoint()
                    up = cam.GetViewUp()
                    proj = (foc[0] - pos[0], foc[1] - pos[1], foc[2] - pos[2])
                    p_mag = max(1e-9, (proj[0] ** 2 + proj[1] ** 2 + proj[2] ** 2) ** 0.5)
                    u_mag = max(1e-9, (up[0] ** 2 + up[1] ** 2 + up[2] ** 2) ** 0.5)
                    pn = (proj[0] / p_mag, proj[1] / p_mag, proj[2] / p_mag)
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
                    cam.SetPosition(pos[0] + delta[0], pos[1] + delta[1], pos[2] + delta[2])
                    cam.SetFocalPoint(foc[0] + delta[0], foc[1] + delta[1], foc[2] + delta[2])
                    renderer.ResetCameraClippingRange()
                    filtro.interactor.GetRenderWindow().Render()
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
                    filtro.interactor.GetRenderWindow().Render()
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

            filtro.arrastando_janelamento = False
            filtro.arrastando_rotacao = False
            filtro.arrastando_zoom = False
            filtro.arrastando_pan = False
            if getattr(filtro, "alvo_arraste", None):
                filtro.alvo_arraste = None
            filtro.interactor.setCursor(Qt.CursorShape.ArrowCursor)
            return True
        return False
