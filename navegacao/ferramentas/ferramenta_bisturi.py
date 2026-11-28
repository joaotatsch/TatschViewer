# -*- coding: utf-8 -*-
from typing import Any
from PyQt6.QtCore import Qt
from vtkmodules.vtkCommonCore import vtkPoints
from vtkmodules.vtkCommonDataModel import vtkCellArray, vtkPolyLine
from ..ferramentas_base import FerramentaBase

class FerramentaBisturi(FerramentaBase):
    def on_mouse_press(self, event: Any, filtro: Any) -> bool:
        if event.button() == Qt.MouseButton.LeftButton:
            filtro.arrastando_bisturi = True
            
            dpr = filtro.interactor.devicePixelRatioF()
            x_vtk = event.position().x() * dpr
            y_vtk = (filtro.interactor.height() - event.position().y()) * dpr
            
            filtro.bisturi_pontos = [(x_vtk, y_vtk)]
            
            renderer = filtro.interactor.GetRenderWindow().GetRenderers().GetFirstRenderer()
            if renderer:
                if not renderer.HasViewProp(filtro.bisturi_actor):
                    renderer.AddActor(filtro.bisturi_actor)
            filtro.interactor.GetRenderWindow().Render()
            return True
        return False

    def on_mouse_move(self, event: Any, filtro: Any) -> bool:
        if getattr(filtro, 'arrastando_bisturi', False):
            dpr = filtro.interactor.devicePixelRatioF()
            x_vtk = event.position().x() * dpr
            y_vtk = (filtro.interactor.height() - event.position().y()) * dpr
            
            filtro.bisturi_pontos.append((x_vtk, y_vtk))
            
            pts = vtkPoints()
            polyLine = vtkPolyLine()
            polyLine.GetPointIds().SetNumberOfIds(len(filtro.bisturi_pontos))
            for i, p in enumerate(filtro.bisturi_pontos):
                pts.InsertNextPoint(p[0], p[1], 0.0)
                polyLine.GetPointIds().SetId(i, i)
            
            cells = vtkCellArray()
            cells.InsertNextCell(polyLine)
            
            filtro.bisturi_poly.SetPoints(pts)
            filtro.bisturi_poly.SetLines(cells)
            
            filtro.interactor.GetRenderWindow().Render()
            return True
        return False

    def on_mouse_release(self, event: Any, filtro: Any) -> bool:
        if getattr(filtro, 'arrastando_bisturi', False) and event.button() == Qt.MouseButton.LeftButton:
            filtro.arrastando_bisturi = False
            
            renderer = filtro.interactor.GetRenderWindow().GetRenderers().GetFirstRenderer()
            
            if len(filtro.bisturi_pontos) > 2:
                filtro.bisturi_pontos.append(filtro.bisturi_pontos[0])
                pts = vtkPoints()
                polyLine = vtkPolyLine()
                polyLine.GetPointIds().SetNumberOfIds(len(filtro.bisturi_pontos))
                for i, p in enumerate(filtro.bisturi_pontos):
                    pts.InsertNextPoint(p[0], p[1], 0.0)
                    polyLine.GetPointIds().SetId(i, i)
                cells = vtkCellArray()
                cells.InsertNextCell(polyLine)
                filtro.bisturi_poly.SetPoints(pts)
                filtro.bisturi_poly.SetLines(cells)
                
                coord = getattr(filtro, "coordenador", None) or filtro.parent()
                if coord is not None and hasattr(coord, "pontos_corte"):
                    coord.pontos_corte = filtro.bisturi_pontos
                    coord.renderer_corte = renderer
                    
            filtro.interactor.GetRenderWindow().Render()
            return True
        return False
