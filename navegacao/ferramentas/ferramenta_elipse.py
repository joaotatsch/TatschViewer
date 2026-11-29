# -*- coding: utf-8 -*-
from typing import Any
from PyQt6.QtCore import Qt
from ..ferramentas_base import FerramentaBase


class FerramentaElipse(FerramentaBase):
    def on_mouse_press(self, event: Any, filtro: Any) -> bool:
        if event.button() == Qt.MouseButton.LeftButton:
            dpr = filtro.interactor.devicePixelRatioF()
            x_vtk = event.position().x() * dpr
            y_vtk = (filtro.interactor.height() - event.position().y()) * dpr

            renderer = filtro.interactor.GetRenderWindow().GetRenderers().GetFirstRenderer()
            if renderer:
                filtro.picker.SetTolerance(0.005)
                filtro.picker.Pick(x_vtk, y_vtk, 0.0, renderer)
                pos_world = filtro.picker.GetPickPosition()

                plano = filtro.navegador_2d.planos[filtro.nome_visao]
                origem_plano = plano.GetOrigin()
                normal_plano = plano.GetNormal()
                vol = (
                    filtro.navegador_2d.obter_volume_visao(filtro.nome_visao)
                    if hasattr(filtro.navegador_2d, "obter_volume_visao")
                    else filtro.navegador_2d.volume_ativo
                )

                hud_nav = getattr(filtro.navegador_2d, "hud", None)
                ctx_mapa = (
                    getattr(filtro.navegador_2d, "_contexto_por_visao", None)
                    or getattr(hud_nav, "_contexto_por_visao", None)
                    or {}
                )
                ctx_padrao = (
                    getattr(filtro.navegador_2d, "_contexto_serie", None)
                    or getattr(hud_nav, "_contexto_serie", None)
                    or {}
                )
                ctx_visao = ctx_mapa.get(filtro.nome_visao, ctx_padrao)
                modalidade = str((ctx_visao or {}).get("Modality", "CT") or "CT")

                filtro.arrastando_regua = True
                coord = getattr(filtro, "coordenador", None) or filtro.parent()
                medidas_coord = getattr(coord, "coordenador_medidas", None)
                if medidas_coord is not None:
                    medidas_coord.iniciar_elipse(
                        renderer,
                        pos_world,
                        filtro.nome_visao,
                        origem_plano,
                        vol,
                        plane_normal=normal_plano,
                        modality=modalidade,
                    )
                return True
        return False

    def on_mouse_move(self, event: Any, filtro: Any) -> bool:
        if not event.buttons() & Qt.MouseButton.LeftButton:
            filtro.interactor.setCursor(Qt.CursorShape.CrossCursor)
            return False

        if getattr(filtro, "arrastando_regua", False):
            dpr = filtro.interactor.devicePixelRatioF()
            x_vtk = event.position().x() * dpr
            y_vtk = (filtro.interactor.height() - event.position().y()) * dpr
            renderer = filtro.interactor.GetRenderWindow().GetRenderers().GetFirstRenderer()
            if renderer:
                filtro.picker.SetTolerance(0.005)
                filtro.picker.Pick(x_vtk, y_vtk, 0.0, renderer)
                pos_world = filtro.picker.GetPickPosition()

                coord = getattr(filtro, "coordenador", None) or filtro.parent()
                medidas_coord = getattr(coord, "coordenador_medidas", None)
                if medidas_coord is not None and medidas_coord.medidas:
                    medida_atual = medidas_coord.medidas[-1]
                    medidas_coord.atualizar_medida(medida_atual, pos_world)
                    filtro._renderizar_seguro()
            return True
        return False

    def on_mouse_release(self, event: Any, filtro: Any) -> bool:
        if getattr(filtro, "arrastando_regua", False):
            filtro.arrastando_regua = False
            filtro.interactor.setCursor(Qt.CursorShape.ArrowCursor)
            return True
        return False
