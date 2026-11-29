# -*- coding: utf-8 -*-
import logging
import time
import numpy as np
from vtkmodules.vtkCommonCore import vtkPoints
from vtkmodules.vtkCommonDataModel import vtkCellArray, vtkImageData, vtkPolyData, vtkPolygon
from vtkmodules.vtkFiltersModeling import vtkLinearExtrusionFilter
from vtkmodules.vtkImagingStencil import vtkImageStencil, vtkPolyDataToImageStencil

logger = logging.getLogger(__name__)


class OperadorBisturi:
    def __init__(self, volume_original):
        self.volume_original = volume_original

    def preparar_geometria_corte(self, pontos_tela, renderer):
        """
        Projeta os pontos de tela na câmera ativa (deve rodar na main thread / contexto do renderer)
        e retorna a malha fechada (vtkPolyData) extrudada pronta para rasterização em worker CPU.
        """
        if len(pontos_tela) < 3:
            return None

        bounds = self.volume_original.GetBounds()
        diag = np.sqrt(
            (bounds[1] - bounds[0]) ** 2
            + (bounds[3] - bounds[2]) ** 2
            + (bounds[5] - bounds[4]) ** 2
        )
        origin = np.array(self.volume_original.GetOrigin())

        mat = self.volume_original.GetDirectionMatrix()
        M = np.array([
            [mat.GetElement(0, 0), mat.GetElement(0, 1), mat.GetElement(0, 2)],
            [mat.GetElement(1, 0), mat.GetElement(1, 1), mat.GetElement(1, 2)],
            [mat.GetElement(2, 0), mat.GetElement(2, 1), mat.GetElement(2, 2)],
        ])
        M_inv = np.linalg.pinv(M)

        step = max(1, len(pontos_tela) // 60)
        pts_reduzidos = pontos_tela[::step]
        if pts_reduzidos[-1] != pontos_tela[-1]:
            pts_reduzidos.append(pontos_tela[-1])

        camera = renderer.GetActiveCamera()
        focal_point = np.array(camera.GetFocalPoint())
        pos = np.array(camera.GetPosition())

        cam_dir = focal_point - pos
        norm = np.linalg.norm(cam_dir)
        dir_norm_real = cam_dir / norm if norm > 0 else np.array([0.0, 0.0, -1.0])

        dir_norm_fake = M_inv.dot(dir_norm_real)
        norm_fake = np.linalg.norm(dir_norm_fake)
        dir_norm_fake = dir_norm_fake / norm_fake if norm_fake > 0 else np.array([0.0, 0.0, -1.0])

        renderer.SetWorldPoint(focal_point[0], focal_point[1], focal_point[2], 1.0)
        renderer.WorldToDisplay()
        z_display = renderer.GetDisplayPoint()[2]

        points = vtkPoints()
        polygon = vtkPolygon()
        polygon.GetPointIds().SetNumberOfIds(len(pts_reduzidos))
        recuo = dir_norm_fake * diag

        for i, (x, y) in enumerate(pts_reduzidos):
            renderer.SetDisplayPoint(x, y, z_display)
            renderer.DisplayToWorld()
            wp = renderer.GetWorldPoint()
            p_real = np.array([wp[0] / wp[3], wp[1] / wp[3], wp[2] / wp[3]])
            p_fake = M_inv.dot(p_real - origin) + origin
            p_recuado = p_fake - recuo
            points.InsertNextPoint(p_recuado)
            polygon.GetPointIds().SetId(i, i)

        polygons = vtkCellArray()
        polygons.InsertNextCell(polygon)

        poly_data = vtkPolyData()
        poly_data.SetPoints(points)
        poly_data.SetPolys(polygons)

        extruder = vtkLinearExtrusionFilter()
        extruder.SetInputData(poly_data)
        extruder.SetExtrusionTypeToVectorExtrusion()
        extruder.SetVector(dir_norm_fake)
        extruder.SetScaleFactor(diag * 2.5)
        extruder.CappingOn()
        extruder.Update()

        malha = vtkPolyData()
        malha.DeepCopy(extruder.GetOutput())
        return malha

    def aplicar_stencil_extrudado(self, malha_extrudada, manter_interior, background_value=-1024):
        """Rasteriza o stencil e aplica o corte no volume (thread-safe em CPU pura)."""
        if malha_extrudada is None:
            return self.volume_original

        t0 = time.perf_counter()
        origin = self.volume_original.GetOrigin()
        spacing = self.volume_original.GetSpacing()
        extent = self.volume_original.GetExtent()

        stencil_gen = vtkPolyDataToImageStencil()
        stencil_gen.SetInputData(malha_extrudada)
        stencil_gen.SetOutputOrigin(origin)
        stencil_gen.SetOutputSpacing(spacing)
        stencil_gen.SetOutputWholeExtent(extent)
        stencil_gen.Update()

        stencil = vtkImageStencil()
        stencil.SetInputData(self.volume_original)
        stencil.SetStencilConnection(stencil_gen.GetOutputPort())
        stencil.SetBackgroundValue(background_value)
        if manter_interior:
            stencil.ReverseStencilOff()
        else:
            stencil.ReverseStencilOn()
        stencil.Update()

        novo_volume = vtkImageData()
        novo_volume.DeepCopy(stencil.GetOutput())
        logger.debug("Bisturi 3D rasterizado e aplicado em %.3fs", time.perf_counter() - t0)
        return novo_volume

    def cortar(self, pontos_tela, renderer, manter_interior, background_value=-1024):
        if len(pontos_tela) < 3:
            return self.volume_original
        malha = self.preparar_geometria_corte(pontos_tela, renderer)
        return self.aplicar_stencil_extrudado(malha, manter_interior, background_value=background_value)
