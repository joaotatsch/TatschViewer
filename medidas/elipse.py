# -*- coding: utf-8 -*-
"""
Ferramenta de ROI circular/elíptica usando o vetor normal real do plano
(funciona em Axial, Coronal, Sagital, Multitelas TELA 1..6 e planos oblíquos).
Calcula Área (mm²), Média, Desvio-Padrão (SD), Mínimo e Máximo em HU (CT) ou SI (MR).
"""
from __future__ import annotations

import math
from typing import Any, Dict, Optional, Tuple

import numpy as np
from vtkmodules.util.numpy_support import vtk_to_numpy
from vtkmodules.vtkFiltersSources import vtkRegularPolygonSource
from vtkmodules.vtkRenderingAnnotation import vtkCaptionActor2D
from vtkmodules.vtkRenderingCore import vtkActor, vtkPolyDataMapper, vtkTextActor


class MedidaElipse:
    def _normal_padrao(self) -> Tuple[float, float, float]:
        if self.view_name == "Coronal":
            return (0.0, 1.0, 0.0)
        if self.view_name == "Sagital":
            return (1.0, 0.0, 0.0)
        return (0.0, 0.0, 1.0)

    def _offset_pos(self, pos: Tuple[float, float, float]) -> Tuple[float, float, float]:
        x, y, z = float(pos[0]), float(pos[1]), float(pos[2])
        if self.view_name == "Axial":
            return (x, y, z - 0.5)
        if self.view_name == "Coronal":
            return (x, y + 0.5, z)
        if self.view_name == "Sagital":
            return (x - 0.5, y, z)
        nx, ny, nz = self.plane_normal
        return (x - 0.5 * nx, y - 0.5 * ny, z - 0.5 * nz)

    def _base_ortonormal(self) -> Tuple[np.ndarray, np.ndarray]:
        n = np.array(self.plane_normal, dtype=np.float64)
        n_mag = float(np.linalg.norm(n))
        n = n / n_mag if n_mag > 1e-9 else np.array([0.0, 0.0, 1.0], dtype=np.float64)
        ref = np.array([1.0, 0.0, 0.0], dtype=np.float64) if abs(float(n[0])) < 0.9 else np.array([0.0, 1.0, 0.0], dtype=np.float64)
        u = np.cross(n, ref)
        u = u / float(np.linalg.norm(u))
        v = np.cross(n, u)
        return u, v

    def __init__(
        self,
        renderer: Any,
        pos1: Tuple[float, float, float],
        view_name: str,
        slice_coord: Tuple[float, float, float],
        vtk_image: Any,
        plane_normal: Optional[Tuple[float, float, float]] = None,
        modality: str = "CT",
    ) -> None:
        self.renderer = renderer
        self.view_name = view_name
        self.slice_coord = (float(slice_coord[0]), float(slice_coord[1]), float(slice_coord[2]))
        self.vtk_image = vtk_image
        self.pos1 = (float(pos1[0]), float(pos1[1]), float(pos1[2]))
        self.modality = str(modality or "CT").strip().upper()
        self.cor_padrao = (0.9, 0.6, 0.1)
        self.estatisticas: Dict[str, Any] = {}

        raw_n = plane_normal if plane_normal is not None else self._normal_padrao()
        mag = math.sqrt(raw_n[0] ** 2 + raw_n[1] ** 2 + raw_n[2] ** 2)
        if mag > 1e-9:
            self.plane_normal: Tuple[float, float, float] = (
                float(raw_n[0]) / mag,
                float(raw_n[1]) / mag,
                float(raw_n[2]) / mag,
            )
        else:
            self.plane_normal = self._normal_padrao()

        self.pos1_off = self._offset_pos(self.pos1)

        self.source = vtkRegularPolygonSource()
        self.source.SetNumberOfSides(50)
        self.source.SetRadius(0.1)
        self.source.SetCenter(self.pos1_off)
        self.source.SetNormal(*self.plane_normal)

        mapper = vtkPolyDataMapper()
        mapper.SetInputConnection(self.source.GetOutputPort())

        self.actor = vtkActor()
        self.actor.SetMapper(mapper)
        self.actor.GetProperty().SetColor(*self.cor_padrao)
        self.actor.GetProperty().SetLineWidth(2.0)
        self.actor.GetProperty().SetRepresentationToWireframe()

        self.text_actor = vtkCaptionActor2D()
        self.text_actor.GetTextActor().SetTextScaleMode(vtkTextActor.TEXT_SCALE_MODE_NONE)
        self.text_actor.SetCaption("Calculando...")
        self.text_actor.SetAttachmentPoint(self.pos1_off)
        self.text_actor.BorderOff()
        self.text_actor.LeaderOff()
        self.text_actor.GetCaptionTextProperty().SetColor(*self.cor_padrao)
        self.text_actor.GetCaptionTextProperty().SetFontSize(13)
        self.text_actor.GetCaptionTextProperty().ShadowOff()

        self.renderer.AddActor(self.actor)
        self.renderer.AddActor(self.text_actor)

    def _unidade(self) -> str:
        return "SI" if self.modality == "MR" else "HU"

    def atualizar_ponto2(self, pos2: Tuple[float, float, float]) -> None:
        pos2_off = self._offset_pos(pos2)
        r = math.sqrt(
            (pos2_off[0] - self.pos1_off[0]) ** 2
            + (pos2_off[1] - self.pos1_off[1]) ** 2
            + (pos2_off[2] - self.pos1_off[2]) ** 2
        )
        if r < 0.5:
            return
        self.source.SetRadius(r)
        self.source.SetNormal(*self.plane_normal)
        self.source.Update()

        u, v = self._base_ortonormal()
        att = np.array(self.pos1_off, dtype=np.float64) + (0.7 * r) * (u + v)
        self.text_actor.SetAttachmentPoint(float(att[0]), float(att[1]), float(att[2]))

        try:
            dims = self.vtk_image.GetDimensions()
            spacing = np.array(self.vtk_image.GetSpacing(), dtype=np.float64)
            origin = np.array(self.vtk_image.GetOrigin(), dtype=np.float64)

            dir_mat = np.eye(3, dtype=np.float64)
            if hasattr(self.vtk_image, "GetDirectionMatrix"):
                dm = self.vtk_image.GetDirectionMatrix()
                if dm is not None:
                    for i in range(3):
                        for j in range(3):
                            dir_mat[i, j] = float(dm.GetElement(i, j))

            pos_sp = spacing[spacing > 0.0]
            min_sp = float(np.min(pos_sp)) if pos_sp.size > 0 else 1.0
            step = max(min_sp * 0.5, (2.0 * r) / 96.0)
            coords = np.arange(-r, r + step * 0.5, step, dtype=np.float64)
            uu, vv = np.meshgrid(coords, coords)
            disk = (uu * uu + vv * vv) <= (r * r + 1e-6)
            du = uu[disk]
            dv = vv[disk]

            center = np.array(self.pos1, dtype=np.float64)
            pts = center[None, :] + du[:, None] * u[None, :] + dv[:, None] * v[None, :]
            ijk = np.rint(((pts - origin[None, :]) @ dir_mat) / spacing[None, :]).astype(np.int64)

            valid = (
                (ijk[:, 0] >= 0)
                & (ijk[:, 0] < dims[0])
                & (ijk[:, 1] >= 0)
                & (ijk[:, 1] < dims[1])
                & (ijk[:, 2] >= 0)
                & (ijk[:, 2] < dims[2])
            )
            ijk_valid = ijk[valid]
            if ijk_valid.size == 0:
                return

            ijk_unique = np.unique(ijk_valid, axis=0)
            vtk_data = self.vtk_image.GetPointData().GetScalars()
            volume_np = vtk_to_numpy(vtk_data).reshape(dims[2], dims[1], dims[0])
            roi = volume_np[ijk_unique[:, 2], ijk_unique[:, 1], ijk_unique[:, 0]].astype(np.float64, copy=False)

            if roi.size > 0:
                area = math.pi * (r ** 2)
                mean_val = float(np.mean(roi))
                sd_val = float(np.std(roi))
                min_val = float(np.min(roi))
                max_val = float(np.max(roi))
                unidade = self._unidade()

                self.estatisticas = {
                    "area_mm2": area,
                    "mean": mean_val,
                    "sd": sd_val,
                    "min": min_val,
                    "max": max_val,
                    "unit": unidade,
                    "pixel_count": int(roi.size),
                }
                texto = (
                    f"Area: {area:.1f} mm²\n"
                    f"Mean: {mean_val:.1f} {unidade} (SD: {sd_val:.1f})\n"
                    f"Min: {min_val:.0f} / Max: {max_val:.0f} {unidade}"
                )
                self.text_actor.SetCaption(texto)
        except Exception:
            self.text_actor.SetCaption("Erro Calc")

    def set_visivel(self, visivel: bool) -> None:
        self.actor.SetVisibility(bool(visivel))
        self.text_actor.SetVisibility(bool(visivel))

    def selecionar(self, selecionado: bool) -> None:
        cor = (1.0, 1.0, 0.0) if selecionado else self.cor_padrao
        self.actor.GetProperty().SetColor(*cor)
        self.text_actor.GetCaptionTextProperty().SetColor(*cor)

    def mover(self, dx: float, dy: float, dz: float) -> None:
        self.pos1 = (self.pos1[0] + dx, self.pos1[1] + dy, self.pos1[2] + dz)
        self.pos1_off = self._offset_pos(self.pos1)
        self.source.SetCenter(self.pos1_off)
        self.source.Update()
        self.slice_coord = (self.slice_coord[0] + dx, self.slice_coord[1] + dy, self.slice_coord[2] + dz)

        r = float(self.source.GetRadius())
        u, _v = self._base_ortonormal()
        novo_p2_virtual = (
            self.pos1[0] + r * float(u[0]),
            self.pos1[1] + r * float(u[1]),
            self.pos1[2] + r * float(u[2]),
        )
        self.atualizar_ponto2(novo_p2_virtual)

    def remover(self) -> None:
        self.renderer.RemoveActor(self.actor)
        self.renderer.RemoveActor(self.text_actor)
