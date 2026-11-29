# -*- coding: utf-8 -*-
from __future__ import annotations

import math
from typing import Any, Optional, Tuple

from vtkmodules.vtkFiltersSources import vtkLineSource
from vtkmodules.vtkRenderingAnnotation import vtkCaptionActor2D
from vtkmodules.vtkRenderingCore import vtkActor, vtkPolyDataMapper, vtkTextActor


class MedidaRegua:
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

    def __init__(
        self,
        renderer: Any,
        pos1: Tuple[float, float, float],
        view_name: str,
        slice_coord: Tuple[float, float, float],
        plane_normal: Optional[Tuple[float, float, float]] = None,
    ) -> None:
        self.renderer = renderer
        self.view_name = view_name
        self.slice_coord = (float(slice_coord[0]), float(slice_coord[1]), float(slice_coord[2]))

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

        self.cor_padrao = (0.2, 0.8, 0.2)
        self._ponto2_atual: Optional[Tuple[float, float, float]] = None

        pos1_off = self._offset_pos(pos1)

        self.source = vtkLineSource()
        self.source.SetPoint1(pos1_off)
        self.source.SetPoint2(pos1_off)

        mapper = vtkPolyDataMapper()
        mapper.SetInputConnection(self.source.GetOutputPort())

        self.actor = vtkActor()
        self.actor.SetMapper(mapper)
        self.actor.GetProperty().SetColor(*self.cor_padrao)
        self.actor.GetProperty().SetLineWidth(2.0)

        self.text_actor = vtkCaptionActor2D()
        self.text_actor.GetTextActor().SetTextScaleMode(vtkTextActor.TEXT_SCALE_MODE_NONE)
        self.text_actor.SetCaption("0.0 mm")
        self.text_actor.SetAttachmentPoint(pos1_off)
        self.text_actor.BorderOff()
        self.text_actor.LeaderOff()
        self.text_actor.GetCaptionTextProperty().SetColor(*self.cor_padrao)
        self.text_actor.GetCaptionTextProperty().SetFontSize(14)
        self.text_actor.GetCaptionTextProperty().ShadowOff()

        self.renderer.AddActor(self.actor)
        self.renderer.AddActor(self.text_actor)

    def atualizar_ponto2(self, pos2: Tuple[float, float, float]) -> None:
        pos2_off = self._offset_pos(pos2)
        self._ponto2_atual = pos2_off
        self.source.SetPoint2(pos2_off)
        self.source.Update()

        p1 = self.source.GetPoint1()
        dist = math.sqrt((pos2_off[0] - p1[0]) ** 2 + (pos2_off[1] - p1[1]) ** 2 + (pos2_off[2] - p1[2]) ** 2)
        meio = ((p1[0] + pos2_off[0]) / 2.0, (p1[1] + pos2_off[1]) / 2.0, (p1[2] + pos2_off[2]) / 2.0)

        self.text_actor.SetAttachmentPoint(meio)
        self.text_actor.SetCaption(f"{dist:.1f} mm")

    def set_visivel(self, visivel: bool) -> None:
        self.actor.SetVisibility(bool(visivel))
        self.text_actor.SetVisibility(bool(visivel))

    def selecionar(self, selecionado: bool) -> None:
        cor = (1.0, 1.0, 0.0) if selecionado else self.cor_padrao
        self.actor.GetProperty().SetColor(*cor)
        self.text_actor.GetCaptionTextProperty().SetColor(*cor)

    def mover(self, dx: float, dy: float, dz: float) -> None:
        p1 = self.source.GetPoint1()
        p2 = self.source.GetPoint2()
        novo_p1 = (p1[0] + dx, p1[1] + dy, p1[2] + dz)
        novo_p2 = (p2[0] + dx, p2[1] + dy, p2[2] + dz)

        self.source.SetPoint1(novo_p1)
        self.source.SetPoint2(novo_p2)
        self.source.Update()

        meio = ((novo_p1[0] + novo_p2[0]) / 2.0, (novo_p1[1] + novo_p2[1]) / 2.0, (novo_p1[2] + novo_p2[2]) / 2.0)
        self.text_actor.SetAttachmentPoint(meio)
        self.slice_coord = (self.slice_coord[0] + dx, self.slice_coord[1] + dy, self.slice_coord[2] + dz)

    def remover(self) -> None:
        self.renderer.RemoveActor(self.actor)
        self.renderer.RemoveActor(self.text_actor)
