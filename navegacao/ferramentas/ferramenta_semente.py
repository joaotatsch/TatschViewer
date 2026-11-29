# -*- coding: utf-8 -*-
from typing import Any
from PyQt6.QtCore import Qt
from vtkmodules.vtkFiltersSources import vtkSphereSource
from vtkmodules.vtkRenderingCore import vtkActor, vtkPolyDataMapper
from ..ferramentas_base import FerramentaBase

class FerramentaSemente(FerramentaBase):
    def on_mouse_press(self, event: Any, filtro: Any) -> bool:
        if event.button() == Qt.MouseButton.LeftButton:
            dpr = filtro.interactor.devicePixelRatioF()
            x_vtk = event.position().x() * dpr
            y_vtk = (filtro.interactor.height() - event.position().y()) * dpr
            renderer = filtro.interactor.GetRenderWindow().GetRenderers().GetFirstRenderer()
            if renderer:
                filtro.picker.SetTolerance(0.0)
                filtro.picker.Pick(x_vtk, y_vtk, 0.0, renderer)
                pos = filtro.picker.GetPickPosition()
                
                # Conversão matemática imaculada VTK -> Index (Voxel)
                idx = [0.0, 0.0, 0.0]
                filtro.navegador_2d.volume_ativo.TransformPhysicalPointToContinuousIndex(pos, idx)
                ix, iy, iz = int(round(idx[0])), int(round(idx[1])), int(round(idx[2]))
                
                dims = filtro.navegador_2d.volume_ativo.GetDimensions()
                if 0 <= ix < dims[0] and 0 <= iy < dims[1] and 0 <= iz < dims[2]:
                    # Desenha a esfera tática
                    sphere = vtkSphereSource()
                    sphere.SetCenter(pos)
                    sphere.SetRadius(3.0)
                    mapper = vtkPolyDataMapper()
                    mapper.SetInputConnection(sphere.GetOutputPort())
                    actor = vtkActor()
                    actor.SetMapper(mapper)
                    actor.GetProperty().SetColor(0.0, 1.0, 0.0)
                    renderer.AddActor(actor)
                    filtro.interactor.GetRenderWindow().Render()
                    
                    coord = getattr(filtro, "coordenador", None) or filtro.parent()
                    if coord is not None and hasattr(coord, 'adicionar_semente'):
                        coord.adicionar_semente([ix, iy, iz], actor)
            return True
        return False

    def on_mouse_move(self, event: Any, filtro: Any) -> bool:
        filtro.interactor.setCursor(Qt.CursorShape.CrossCursor)
        return True

class FerramentaSementeDSA(FerramentaBase):
    def on_mouse_press(self, event: Any, filtro: Any) -> bool:
        if event.button() == Qt.MouseButton.LeftButton:
            dpr = filtro.interactor.devicePixelRatioF()
            x_vtk = event.position().x() * dpr
            y_vtk = (filtro.interactor.height() - event.position().y()) * dpr
            renderer = filtro.interactor.GetRenderWindow().GetRenderers().GetFirstRenderer()
            if renderer:
                filtro.picker.SetTolerance(0.0)
                filtro.picker.Pick(x_vtk, y_vtk, 0.0, renderer)
                pos_world = filtro.picker.GetPickPosition()
                
                coord = getattr(filtro, "coordenador", None) or filtro.parent()
                main_window = getattr(filtro, "viewer_host", None) or getattr(coord, "viewer_host", None)
                vtk_img = filtro.navegador_2d.volume_ativo

                if main_window and vtk_img:
                    try:
                        idx = [0.0, 0.0, 0.0]
                        vtk_img.TransformPhysicalPointToContinuousIndex(pos_world, idx)
                        ix, iy, iz = int(round(idx[0])), int(round(idx[1])), int(round(idx[2]))
                        dims = vtk_img.GetDimensions()
                        if not (0 <= ix < dims[0] and 0 <= iy < dims[1] and 0 <= iz < dims[2]):
                            if hasattr(main_window, "on_status_mensagem"):
                                main_window.on_status_mensagem("Clique fora dos limites do volume. Clique dentro do vaso na imagem.")
                            return True
                        index_itk = (ix, iy, iz)
                        main_window.gerenciador_processamento.iniciar_subtracao_semente(index_itk)
                    except Exception as e:
                        if hasattr(main_window, "on_status_mensagem"):
                            main_window.on_status_mensagem(f"Erro ao converter semente: {str(e)}")

                # Reseta a ferramenta em todos os filtros 2D para evitar estado parcial
                store = getattr(main_window, "store", None) if main_window else None
                if store is not None and hasattr(store, "set_active_tool"):
                    store.set_active_tool("Normal")
                if coord and hasattr(coord, "filtros_eventos"):
                    for f in coord.filtros_eventos.values():
                        if hasattr(f, "ferramenta_ativa"):
                            f.ferramenta_ativa = "Normal"
                        if hasattr(f, "interactor") and f.interactor:
                            f.interactor.setCursor(Qt.CursorShape.ArrowCursor)
                else:
                    filtro.ferramenta_atual = filtro.ferramentas.get("Normal", filtro.ferramenta_atual)
                    filtro.interactor.setCursor(Qt.CursorShape.ArrowCursor)
                return True
        return False

    def on_mouse_move(self, event: Any, filtro: Any) -> bool:
        filtro.interactor.setCursor(Qt.CursorShape.CrossCursor)
        return False
