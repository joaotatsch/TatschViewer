# -*- coding: utf-8 -*-
from __future__ import annotations

from typing import Any, Sequence, Tuple
from PyQt6.QtCore import Qt
from vtkmodules.vtkCommonCore import vtkPoints
from vtkmodules.vtkCommonDataModel import vtkCellArray, vtkPolyLine
from ..ferramentas_base import FerramentaBase


def _atualizar_poligono_bisturi(filtro: Any, pontos: Sequence[Tuple[float, float]]) -> None:
    pts = vtkPoints()
    cells = vtkCellArray()
    if pontos:
        poly_line = vtkPolyLine()
        poly_line.GetPointIds().SetNumberOfIds(len(pontos))
        for i, p in enumerate(pontos):
            pts.InsertNextPoint(float(p[0]), float(p[1]), 0.0)
            poly_line.GetPointIds().SetId(i, i)
        cells.InsertNextCell(poly_line)
    filtro.bisturi_poly.SetPoints(pts)
    filtro.bisturi_poly.SetLines(cells)
    filtro.bisturi_poly.Modified()


class FerramentaBisturi(FerramentaBase):
    def on_exit(self, filtro: Any) -> None:
        filtro.arrastando_bisturi = False

    def on_mouse_press(self, event: Any, filtro: Any) -> bool:
        if event.button() == Qt.MouseButton.LeftButton:
            # Remove eventual contorno pendente de outro viewport antes de iniciar um novo traço
            coord = getattr(filtro, "coordenador", None) or filtro.parent()
            if coord is not None and hasattr(coord, "filtros_eventos"):
                for outro in coord.filtros_eventos.values():
                    if outro is not filtro and hasattr(outro, "limpar_bisturi_tela"):
                        outro.limpar_bisturi_tela(render=True)

            filtro.arrastando_bisturi = True

            dpr = filtro.interactor.devicePixelRatioF()
            x_vtk = event.position().x() * dpr
            y_vtk = (filtro.interactor.height() - event.position().y()) * dpr

            filtro.bisturi_pontos = [(x_vtk, y_vtk)]
            _atualizar_poligono_bisturi(filtro, filtro.bisturi_pontos)

            rw = filtro.interactor.GetRenderWindow()
            renderer = rw.GetRenderers().GetFirstRenderer() if rw is not None else None
            if renderer is not None:
                if not renderer.HasViewProp(filtro.bisturi_actor):
                    renderer.AddActor(filtro.bisturi_actor)
            if rw is not None:
                rw.Render()
            return True
        return False

    def on_mouse_move(self, event: Any, filtro: Any) -> bool:
        if getattr(filtro, "arrastando_bisturi", False):
            dpr = filtro.interactor.devicePixelRatioF()
            x_vtk = event.position().x() * dpr
            y_vtk = (filtro.interactor.height() - event.position().y()) * dpr

            filtro.bisturi_pontos.append((x_vtk, y_vtk))
            _atualizar_poligono_bisturi(filtro, filtro.bisturi_pontos)

            rw = filtro.interactor.GetRenderWindow()
            if rw is not None:
                rw.Render()
            return True
        return False

    def on_mouse_release(self, event: Any, filtro: Any) -> bool:
        if getattr(filtro, "arrastando_bisturi", False) and event.button() == Qt.MouseButton.LeftButton:
            filtro.arrastando_bisturi = False

            rw = filtro.interactor.GetRenderWindow()
            renderer = rw.GetRenderers().GetFirstRenderer() if rw is not None else None

            if len(filtro.bisturi_pontos) > 2:
                filtro.bisturi_pontos.append(filtro.bisturi_pontos[0])
                _atualizar_poligono_bisturi(filtro, filtro.bisturi_pontos)

                coord = getattr(filtro, "coordenador", None) or filtro.parent()
                if coord is not None and hasattr(coord, "pontos_corte"):
                    coord.pontos_corte = list(filtro.bisturi_pontos)
                    coord.renderer_corte = renderer

                if rw is not None:
                    rw.Render()
            elif hasattr(filtro, "limpar_bisturi_tela"):
                filtro.limpar_bisturi_tela(render=True)
            return True
        return False
