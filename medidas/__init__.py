# -*- coding: utf-8 -*-
"""
Coordenador de medições clínicas (Régua linear e Elipse ROI) com controle de visibilidade
por distância perpendicular real ao plano da fatia (suporta Axial, Coronal, Sagital,
Multitelas TELA 1..6 e planos oblíquos do Reslice).
"""
from __future__ import annotations

import math
from typing import Any, List, Optional, Tuple

from .elipse import MedidaElipse
from .regua import MedidaRegua


def _normal_padrao_visao(view_name: str) -> Tuple[float, float, float]:
    if view_name == "Sagital":
        return (1.0, 0.0, 0.0)
    if view_name == "Coronal":
        return (0.0, 1.0, 0.0)
    return (0.0, 0.0, 1.0)


class CoordenadorMedidas:
    def __init__(self) -> None:
        self.medidas: List[Any] = []
        self.medida_ativa: Any = None

    def iniciar_regua(
        self,
        renderer: Any,
        pos_world: Tuple[float, float, float],
        view_name: str,
        origin_plane: Tuple[float, float, float],
        plane_normal: Optional[Tuple[float, float, float]] = None,
    ) -> MedidaRegua:
        self.medida_ativa = MedidaRegua(
            renderer, pos_world, view_name, origin_plane, plane_normal=plane_normal
        )
        self.medidas.append(self.medida_ativa)
        return self.medida_ativa

    def iniciar_elipse(
        self,
        renderer: Any,
        pos_world: Tuple[float, float, float],
        view_name: str,
        origin_plane: Tuple[float, float, float],
        vtk_image: Any,
        plane_normal: Optional[Tuple[float, float, float]] = None,
        modality: str = "CT",
    ) -> MedidaElipse:
        self.medida_ativa = MedidaElipse(
            renderer,
            pos_world,
            view_name,
            origin_plane,
            vtk_image,
            plane_normal=plane_normal,
            modality=modality,
        )
        self.medidas.append(self.medida_ativa)
        return self.medida_ativa

    def atualizar_regua(self, pos_world: Tuple[float, float, float]) -> None:
        if self.medida_ativa:
            self.medida_ativa.atualizar_ponto2(pos_world)

    def atualizar_medida(self, medida: Any, pos_world: Tuple[float, float, float]) -> None:
        if medida:
            medida.atualizar_ponto2(pos_world)

    def finalizar_regua(self) -> None:
        self.medida_ativa = None

    def remover_medida(self, medida: Any) -> None:
        if medida in self.medidas:
            medida.remover()
            self.medidas.remove(medida)

    def limpar_todas(self) -> None:
        for med in list(self.medidas):
            med.remover()
        self.medidas.clear()
        self.medida_ativa = None

    def verificar_visibilidade(
        self,
        view_name: str,
        current_origin: Tuple[float, float, float],
        plane_normal: Optional[Tuple[float, float, float]] = None,
        tol: float = 0.5,
    ) -> None:
        """
        Oculta medições que não pertencem à fatia atual calculando a distância perpendicular
        `|dot(current_origin - med.slice_coord, normal)| <= tol`.
        Funciona para Axial, Coronal, Sagital, TELA 1..6 e planos oblíquos (Reslice).
        """
        for med in self.medidas:
            if med.view_name != view_name:
                continue
            normal = plane_normal or getattr(med, "plane_normal", None) or _normal_padrao_visao(view_name)
            nx, ny, nz = float(normal[0]), float(normal[1]), float(normal[2])
            mag = math.sqrt(nx * nx + ny * ny + nz * nz)
            if mag < 1e-9:
                nx, ny, nz = _normal_padrao_visao(view_name)
            else:
                nx, ny, nz = nx / mag, ny / mag, nz / mag

            dx = float(current_origin[0]) - float(med.slice_coord[0])
            dy = float(current_origin[1]) - float(med.slice_coord[1])
            dz = float(current_origin[2]) - float(med.slice_coord[2])
            dist_perp = abs(dx * nx + dy * ny + dz * nz)
            med.set_visivel(dist_perp <= tol)
