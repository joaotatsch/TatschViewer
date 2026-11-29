# -*- coding: utf-8 -*-
import math
from typing import Any
from PyQt6.QtCore import Qt
from ..ferramentas_base import FerramentaBase
from ..interacao_atlas_2d import limiar_tap_atlas_px, qt_para_vtk_display_xy, tentar_clique_atlas_2d


class FerramentaCrosshair(FerramentaBase):
    def _atualizar_cruz_2d(self, event: Any, filtro: Any) -> None:
        disp = qt_para_vtk_display_xy(filtro.interactor, event.position().x(), event.position().y())
        if disp is None:
            return
        renderer = filtro.interactor.GetRenderWindow().GetRenderers().GetFirstRenderer()
        if not renderer:
            return
        filtro.picker.SetTolerance(0.0)
        filtro.picker.Pick(disp[0], disp[1], 0.0, renderer)
        pos = filtro.picker.GetPickPosition()

        coord = getattr(filtro, "coordenador", None) or filtro.parent()
        if coord is not None and hasattr(coord, "operador_crosshair") and coord.operador_crosshair:
            planos = filtro.navegador_2d.planos
            coord.operador_crosshair.atualizar_posicao(pos, planos)
            if "Sagital" in planos and "Coronal" in planos and "Axial" in planos:
                nx = planos["Sagital"].GetOrigin()[0]
                ny = planos["Coronal"].GetOrigin()[1]
                nz = planos["Axial"].GetOrigin()[2]
                if hasattr(coord, "operador_projecao") and coord.operador_projecao:
                    coord.operador_projecao.atualizar_linhas(nx, ny, nz, planos)
            filtro._renderizar_seguro()

    def on_mouse_press(self, event: Any, filtro: Any) -> bool:
        if event.button() == Qt.MouseButton.LeftButton:
            filtro.arrastando_crosshair = True
            filtro._crosshair_press_xy = (float(event.position().x()), float(event.position().y()))
            filtro._crosshair_dragged = False
            filtro._crosshair_left_btn = getattr(filtro, "_botao_ferramenta_ativa", Qt.MouseButton.LeftButton) in (
                None,
                Qt.MouseButton.LeftButton,
            )
            self._atualizar_cruz_2d(event, filtro)
            return True
        return False

    def on_mouse_move(self, event: Any, filtro: Any) -> bool:
        if getattr(filtro, "arrastando_crosshair", False):
            px, py = getattr(filtro, "_crosshair_press_xy", (float(event.position().x()), float(event.position().y())))
            if math.hypot(float(event.position().x()) - px, float(event.position().y()) - py) > limiar_tap_atlas_px():
                filtro._crosshair_dragged = True
            self._atualizar_cruz_2d(event, filtro)
            return True
        return False

    def on_mouse_release(self, event: Any, filtro: Any) -> bool:
        if getattr(filtro, "arrastando_crosshair", False):
            filtro.arrastando_crosshair = False
            rx, ry = float(event.position().x()), float(event.position().y())
            px, py = getattr(filtro, "_crosshair_press_xy", (rx, ry))
            if (
                getattr(filtro, "_crosshair_left_btn", True)
                and not getattr(filtro, "_crosshair_dragged", False)
                and math.hypot(rx - px, ry - py) <= limiar_tap_atlas_px()
            ):
                tentar_clique_atlas_2d(filtro, rx, ry)
            filtro._crosshair_dragged = False
            return True
        return False
