# -*- coding: utf-8 -*-
"""
Módulo de coordenação de navegação bidimensional (MPR) com HUD padronizado
nos 4 cantos (estilo OHIF), leitura HU/SI sob o cursor e reset de câmera.
"""
from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Tuple

from PyQt6.QtCore import QObject
from vtkmodules.vtkCommonDataModel import vtkImageData, vtkPlane
from vtkmodules.vtkCommonTransforms import vtkTransform
from vtkmodules.vtkRenderingCore import vtkCoordinate, vtkImageSlice, vtkTextActor
from vtkmodules.vtkRenderingImage import vtkImageResliceMapper

from exibicao.formatador_hud import (
    calcular_max_chars_hud,
    formatar_hud_inferior_direito,
    formatar_hud_inferior_esquerdo,
    formatar_hud_topo_direito,
    formatar_texto_hud,
    formatar_texto_hud_secundario,
)

# Mapa de eixo dominante para letra anatômica RAS
_EIXOS_RAS = [
    (+1, 0, 0, "R"),  # +X = Right
    (-1, 0, 0, "L"),  # -X = Left
    (0, +1, 0, "A"),  # +Y = Anterior
    (0, -1, 0, "P"),  # -Y = Posterior
    (0, 0, +1, "S"),  # +Z = Superior
    (0, 0, -1, "I"),  # -Z = Inferior
]


def _letra_anatomica(vetor: Tuple[float, float, float]) -> str:
    """Retorna a letra RAS da direção anatômica predominante do vetor dado."""
    vx, vy, vz = vetor
    mag = math.sqrt(vx * vx + vy * vy + vz * vz)
    if mag < 1e-9:
        return "?"
    vx, vy, vz = vx / mag, vy / mag, vz / mag
    melhor_dot = -2.0
    melhor_letra = "?"
    for ax, ay, az, letra in _EIXOS_RAS:
        dot = vx * ax + vy * ay + vz * az
        if dot > melhor_dot:
            melhor_dot = dot
            melhor_letra = letra
    return melhor_letra


def _criar_ator_hud_canto(
    renderer: Any,
    anchor_x: float,
    anchor_y: float,
    offset_x: int,
    offset_y: int,
    align_right: bool = False,
    align_top: bool = False,
    cor: Tuple[float, float, float] = (0.82, 0.86, 0.92),
    font_size: int = 11,
) -> Any:
    """
    Cria um `vtkTextActor` com margem exata em pixels ancorada ao canto normalizado,
    fundo escuro semitransparente discreto e sombra nítida para legibilidade sobre osso branco.
    """
    act = vtkTextActor()
    tp = act.GetTextProperty()
    tp.SetFontFamilyToArial()
    tp.SetFontSize(font_size)
    tp.BoldOn()
    tp.SetColor(*cor)
    tp.ShadowOn()
    tp.SetShadowOffset(1, -1)
    tp.SetBackgroundColor(0.0, 0.0, 0.0)
    tp.SetBackgroundOpacity(0.45)
    if align_right:
        tp.SetJustificationToRight()
    else:
        tp.SetJustificationToLeft()
    if align_top:
        tp.SetVerticalJustificationToTop()
    else:
        tp.SetVerticalJustificationToBottom()

    ref = vtkCoordinate()
    ref.SetCoordinateSystemToNormalizedViewport()
    ref.SetValue(anchor_x, anchor_y)
    pos = act.GetPositionCoordinate()
    pos.SetCoordinateSystemToDisplay()
    pos.SetReferenceCoordinate(ref)
    pos.SetValue(float(offset_x), float(offset_y))
    setattr(act, "_ref_coord", ref)

    renderer.AddViewProp(act)
    return act


def _criar_ator_bussola(
    renderer: Any,
    anchor_x: float,
    anchor_y: float,
    offset_x: int,
    offset_y: int,
    h_align: str,
    v_align: str,
) -> Any:
    act = vtkTextActor()
    act.SetInput("?")
    tp = act.GetTextProperty()
    tp.SetFontFamilyToArial()
    tp.SetFontSize(13)
    tp.BoldOn()
    tp.SetColor(1.0, 0.85, 0.25)
    tp.ShadowOn()
    tp.SetShadowOffset(1, -1)
    tp.SetBackgroundColor(0.0, 0.0, 0.0)
    tp.SetBackgroundOpacity(0.45)
    if h_align == "left":
        tp.SetJustificationToLeft()
    elif h_align == "right":
        tp.SetJustificationToRight()
    else:
        tp.SetJustificationToCentered()
    if v_align == "top":
        tp.SetVerticalJustificationToTop()
    elif v_align == "bottom":
        tp.SetVerticalJustificationToBottom()
    else:
        tp.SetVerticalJustificationToCentered()

    ref = vtkCoordinate()
    ref.SetCoordinateSystemToNormalizedViewport()
    ref.SetValue(anchor_x, anchor_y)
    pos = act.GetPositionCoordinate()
    pos.SetCoordinateSystemToDisplay()
    pos.SetReferenceCoordinate(ref)
    pos.SetValue(float(offset_x), float(offset_y))
    setattr(act, "_ref_coord", ref)

    renderer.AddViewProp(act)
    return act


class Navegador2D(QObject):
    """
    Coordena visualização 2D (MPR e Multitelas), fatiamento vtkImageResliceMapper,
    bússola anatômica RAS e overlays clínicos padronizados nos 4 cantos.
    """

    indicadores: Dict[str, Any]
    meta_actors: Dict[str, Any]
    top_right_actors: Dict[str, Any]
    bottom_left_actors: Dict[str, Any]
    bottom_right_actors: Dict[str, Any]
    bussola_actors: Dict[str, Dict[str, Any]]
    _observadores: List[Tuple[Any, int]]

    def __init__(self) -> None:
        super().__init__()
        self.mappers: Dict[str, Any] = {}
        self.planos: Dict[str, Any] = {}
        self.atores: Dict[str, Any] = {}
        self.volume_ativo: Any = None
        self._volumes_por_visao: Dict[str, Any] = {}
        self.operador_reslice: Any = None
        self.indicadores = {}
        self.meta_actors = {}
        self.top_right_actors = {}
        self.bottom_left_actors = {}
        self.bottom_right_actors = {}
        self.border_actors: Dict[str, Any] = {}
        self.quadrados_atores: Dict[str, Any] = {}
        self.bussola_actors = {}
        self.renderers_2d: Dict[str, Any] = {}
        self._observadores = []

        # Estado clínico para HUD dos 4 cantos
        self._escala_inicial_por_visao: Dict[str, float] = {}
        self._largura_px_por_visao: Dict[str, int] = {}
        self._contexto_serie: Dict[str, Any] = {}
        self._contexto_por_visao: Dict[str, Dict[str, Any]] = {}
        self._cursor_val_por_visao: Dict[str, Optional[float]] = {}
        self._modo_projecao: str = "Normal"
        self._espessura_mm: float = 0.0
        self._sync_ativo: bool = False
        self._overlays_visiveis: bool = True
        self._modo_esquerdo: str = "W"

    def obter_volume_visao(self, visao: str) -> Any:
        return self._volumes_por_visao.get(visao, self.volume_ativo)

    def _instalar_hud_4_cantos(self, nome_plano: str, renderer: Any) -> None:
        # Canto Superior-Esquerdo (Metadados do paciente no principal / série enxuta nos secundários)
        self.meta_actors[nome_plano] = _criar_ator_hud_canto(
            renderer, 0.0, 1.0, +12, -10, align_right=False, align_top=True, cor=(0.76, 0.80, 0.86), font_size=11
        )
        # Canto Superior-Direito (Modalidade, Série, Espessura / Slab — abaixo dos micro-botões de hover)
        self.top_right_actors[nome_plano] = _criar_ator_hud_canto(
            renderer, 1.0, 1.0, -12, -38, align_right=True, align_top=True, cor=(0.68, 0.85, 0.98), font_size=11
        )
        # Canto Inferior-Esquerdo (Im X/N, Loc mm, W/L, valor HU/SI sob o cursor)
        self.bottom_left_actors[nome_plano] = _criar_ator_hud_canto(
            renderer, 0.0, 0.0, +12, +10, align_right=False, align_top=False, cor=(0.86, 0.88, 0.92), font_size=11
        )
        # Canto Inferior-Direito (SYNC 🔗, modo esquerdo e Zoom)
        self.bottom_right_actors[nome_plano] = _criar_ator_hud_canto(
            renderer, 1.0, 0.0, -12, +10, align_right=True, align_top=False, cor=(0.56, 0.86, 1.0), font_size=11
        )

        # Bússola anatômica RAS ancorada com margens exatas em pixels
        self.bussola_actors[nome_plano] = {
            "topo": _criar_ator_bussola(renderer, 0.5, 1.0, 0, -10, "center", "top"),
            "base": _criar_ator_bussola(renderer, 0.5, 0.0, 0, +10, "center", "bottom"),
            "esq": _criar_ator_bussola(renderer, 0.0, 0.5, +10, 0, "left", "center"),
            "dir": _criar_ator_bussola(renderer, 1.0, 0.5, -10, 0, "right", "center"),
        }

        self._aplicar_visibilidade_atores_visao(nome_plano, self._overlays_visiveis)

    def _aplicar_visibilidade_atores_visao(self, nome_plano: str, visivel: bool) -> None:
        for dicionario in (
            self.meta_actors,
            self.bottom_left_actors,
            self.bottom_right_actors,
        ):
            act = dicionario.get(nome_plano)
            if act is not None:
                act.SetVisibility(visivel)
        tr_act = self.top_right_actors.get(nome_plano)
        if tr_act is not None:
            tr_visivel = bool(
                visivel
                and not self._eh_viewport_mpr_secundario(nome_plano)
                and bool(tr_act.GetInput())
            )
            tr_act.SetVisibility(tr_visivel)
        for act_b in self.bussola_actors.get(nome_plano, {}).values():
            act_b.SetVisibility(visivel)

    def _remover_atores_visao(self, nome_plano: str, renderer: Any) -> None:
        if renderer is None:
            return
        for dicionario in (
            self.atores,
            self.meta_actors,
            self.top_right_actors,
            self.bottom_left_actors,
            self.bottom_right_actors,
        ):
            act = dicionario.get(nome_plano)
            if act is not None:
                try:
                    renderer.RemoveActor(act)
                except Exception:
                    pass
        if nome_plano in self.indicadores:
            try:
                renderer.RemoveActor(self.indicadores[nome_plano].text_actor)
            except Exception:
                pass
        for act_b in self.bussola_actors.get(nome_plano, {}).values():
            try:
                renderer.RemoveActor(act_b)
            except Exception:
                pass

    def atualizar_volume(self, novo_vtk_image: vtkImageData) -> None:
        self.volume_ativo = novo_vtk_image
        if self.operador_reslice is not None:
            self.operador_reslice.dados = novo_vtk_image
        center = novo_vtk_image.GetCenter()

        for visao, mapper in self.mappers.items():
            self._volumes_por_visao[visao] = novo_vtk_image
            mapper.SetInputData(novo_vtk_image)
            plane = self.planos[visao]
            plane.SetOrigin(center)
            mapper.SetSlicePlane(plane)
            mapper.Update()

            self._configurar_camera_padrao_visao(visao, novo_vtk_image)
            self.atualizar_overlays_viewport(visao)

    def _configurar_camera_padrao_visao(self, nome_plano: str, vtk_image: vtkImageData) -> None:
        renderer = self.renderers_2d.get(nome_plano)
        if renderer is None:
            return
        cx, cy, cz = vtk_image.GetCenter()
        cam = renderer.GetActiveCamera()
        cam.SetFocalPoint(cx, cy, cz)
        if nome_plano == "Coronal":
            cam.SetPosition(cx, cy + 500, cz)
            cam.SetViewUp(0, 0, 1)
        elif nome_plano == "Sagital":
            cam.SetPosition(cx - 500, cy, cz)
            cam.SetViewUp(0, 0, 1)
        else:
            cam.SetPosition(cx, cy, cz - 500)
            cam.SetViewUp(0, 1, 0)

        cam.ParallelProjectionOn()
        renderer.ResetCamera()
        bounds = vtk_image.GetBounds()
        span_x = max(1.0, bounds[1] - bounds[0])
        span_y = max(1.0, bounds[3] - bounds[2])
        span_z = max(1.0, bounds[5] - bounds[4])
        if nome_plano == "Coronal":
            half_h_mm = span_z / 2.0
            half_w_mm = span_x / 2.0
        elif nome_plano == "Sagital":
            half_h_mm = span_z / 2.0
            half_w_mm = span_y / 2.0
        else:
            half_h_mm = span_y / 2.0
            half_w_mm = span_x / 2.0

        half_fit_mm = max(half_h_mm, half_w_mm)
        rw = renderer.GetRenderWindow()
        if rw is not None:
            try:
                w_px, h_px = rw.GetSize()
                if w_px > 0 and h_px > 0:
                    aspect = float(w_px) / float(h_px)
                    half_fit_mm = max(half_h_mm, half_w_mm / max(0.25, aspect))
            except Exception:
                pass

        # Margem de ~10% para evitar que a calota craniana encoste na bússola ou no HUD inferior
        escala_base = max(1.0, half_fit_mm * 1.10)
        cam.SetParallelScale(escala_base)
        self._escala_inicial_por_visao[nome_plano] = escala_base
        renderer.ResetCameraClippingRange()

    def resetar_camera_visao(self, visao: str) -> None:
        """Restaura enquadramento, orientação e zoom inicial da visão 2D especificada."""
        vol = self.obter_volume_visao(visao)
        if vol is None or visao not in self.renderers_2d:
            return
        plane = self.planos.get(visao)
        if plane is not None:
            if visao == "Coronal":
                plane.SetNormal(0, 1, 0)
            elif visao == "Sagital":
                plane.SetNormal(1, 0, 0)
            else:
                plane.SetNormal(0, 0, 1)
        self._configurar_camera_padrao_visao(visao, vol)
        self.atualizar_bussola()
        self.atualizar_overlays_viewport(visao)

    def configurar_mpr(self, vtk_image: vtkImageData, renderers_2d: Dict[str, Any]) -> Dict[str, Any]:
        """Instancia vtkImageResliceMapper, vtkImageSlice e HUD nos 4 cantos para os renderers 2D."""
        self.volume_ativo = vtk_image

        if self._observadores:
            for renderer, obs_id in self._observadores:
                try:
                    if renderer:
                        renderer.RemoveObserver(obs_id)
                except Exception:
                    pass
        self._observadores = []

        if self.renderers_2d:
            for nome_plano, renderer in self.renderers_2d.items():
                self._remover_atores_visao(nome_plano, renderer)

        self.renderers_2d = renderers_2d

        self.mappers.clear()
        self.planos.clear()
        self.atores.clear()
        self.indicadores.clear()
        self.meta_actors.clear()
        self.top_right_actors.clear()
        self.bottom_left_actors.clear()
        self.bottom_right_actors.clear()
        self.bussola_actors.clear()
        self._escala_inicial_por_visao.clear()
        self._volumes_por_visao.clear()
        self._cursor_val_por_visao.clear()

        from manipulacao_da_imagem.janelamento.janelamento_2d.indicador_janelamento_2d import IndicadorJanelamento2D
        from manipulacao_da_imagem.reslice import OperadorReslice

        self.operador_reslice = OperadorReslice(vtk_image)
        center = vtk_image.GetCenter()
        cx, cy, cz = center

        for nome_plano, renderer in renderers_2d.items():
            self._volumes_por_visao[nome_plano] = vtk_image
            mapper = vtkImageResliceMapper()
            mapper.SetInputData(vtk_image)

            plane = vtkPlane()
            plane.SetOrigin(cx, cy, cz)
            if nome_plano == "Coronal":
                plane.SetNormal(0, 1, 0)
            elif nome_plano == "Sagital":
                plane.SetNormal(1, 0, 0)
            else:
                plane.SetNormal(0, 0, 1)

            mapper.SetSlicePlane(plane)
            self.mappers[nome_plano] = mapper
            self.planos[nome_plano] = plane

            ator = vtkImageSlice()
            ator.SetMapper(mapper)
            ator.GetProperty().SetColorWindow(2000)
            ator.GetProperty().SetColorLevel(400)
            self.atores[nome_plano] = ator
            renderer.AddActor(ator)

            mapper.Update()
            self._configurar_camera_padrao_visao(nome_plano, vtk_image)

            # Mantém IndicadorJanelamento2D oculto (W/L consolidado no canto Inferior-Esquerdo)
            indicador = IndicadorJanelamento2D(renderer)
            indicador.text_actor.SetVisibility(False)
            self.indicadores[nome_plano] = indicador
            indicador.atualizar_valores(2000, 400)

            self._instalar_hud_4_cantos(nome_plano, renderer)
            renderer.ResetCameraClippingRange()

        self.atualizar_bussola()
        self.atualizar_todos_overlays()
        return self.atores

    def adicionar_visao_independente(self, nome_visao: str, vtk_image: vtkImageData, renderer: Any) -> None:
        renderer.RemoveAllViewProps()

        for d in (
            self.mappers,
            self.planos,
            self.atores,
            self.indicadores,
            self.meta_actors,
            self.top_right_actors,
            self.bottom_left_actors,
            self.bottom_right_actors,
            self.bussola_actors,
            self._escala_inicial_por_visao,
            self._cursor_val_por_visao,
        ):
            d.pop(nome_visao, None)

        from manipulacao_da_imagem.janelamento.janelamento_2d.indicador_janelamento_2d import IndicadorJanelamento2D

        self.renderers_2d[nome_visao] = renderer
        self._volumes_por_visao[nome_visao] = vtk_image

        mapper = vtkImageResliceMapper()
        mapper.SetInputData(vtk_image)

        plane = vtkPlane()
        cx, cy, cz = vtk_image.GetCenter()
        plane.SetOrigin(cx, cy, cz)
        plane.SetNormal(0, 0, 1)
        mapper.SetSlicePlane(plane)

        self.mappers[nome_visao] = mapper
        self.planos[nome_visao] = plane

        ator = vtkImageSlice()
        ator.SetMapper(mapper)
        ator.GetProperty().SetColorWindow(2000)
        ator.GetProperty().SetColorLevel(400)
        self.atores[nome_visao] = ator
        renderer.AddActor(ator)

        mapper.Update()
        self._configurar_camera_padrao_visao(nome_visao, vtk_image)

        indicador = IndicadorJanelamento2D(renderer)
        indicador.text_actor.SetVisibility(False)
        self.indicadores[nome_visao] = indicador
        indicador.atualizar_valores(2000, 400)

        self._instalar_hud_4_cantos(nome_visao, renderer)
        renderer.ResetCameraClippingRange()
        self.atualizar_bussola()
        self.atualizar_overlays_viewport(nome_visao)

    def inicializar_orientadores(self, interactor: Any, nome_plano: str) -> None:
        if nome_plano not in self.renderers_2d:
            return
        renderer = self.renderers_2d[nome_plano]
        obs_id = renderer.AddObserver("ModifiedEvent", lambda _obj, _evt: self.atualizar_bussola())
        self._observadores.append((renderer, obs_id))

    def atualizar_bussola(self) -> None:
        for nome_plano, renderer in self.renderers_2d.items():
            if nome_plano not in self.bussola_actors:
                continue

            camera = renderer.GetActiveCamera()
            pos = camera.GetPosition()
            foc = camera.GetFocalPoint()
            up = camera.GetViewUp()

            proj = (foc[0] - pos[0], foc[1] - pos[1], foc[2] - pos[2])
            mag_proj = math.sqrt(proj[0] ** 2 + proj[1] ** 2 + proj[2] ** 2)
            if mag_proj < 1e-9:
                continue
            proj = (proj[0] / mag_proj, proj[1] / mag_proj, proj[2] / mag_proj)

            mag_up = math.sqrt(up[0] ** 2 + up[1] ** 2 + up[2] ** 2)
            if mag_up < 1e-9:
                continue
            up_n = (up[0] / mag_up, up[1] / mag_up, up[2] / mag_up)

            rx = proj[1] * up_n[2] - proj[2] * up_n[1]
            ry = proj[2] * up_n[0] - proj[0] * up_n[2]
            rz = proj[0] * up_n[1] - proj[1] * up_n[0]
            right = (rx, ry, rz)

            bussola = self.bussola_actors[nome_plano]
            bussola["topo"].SetInput(_letra_anatomica(up_n))
            bussola["base"].SetInput(_letra_anatomica((-up_n[0], -up_n[1], -up_n[2])))
            bussola["esq"].SetInput(_letra_anatomica((-right[0], -right[1], -right[2])))
            bussola["dir"].SetInput(_letra_anatomica(right))

    # --- Gerenciamento do HUD clínico nos 4 cantos ---

    def _eh_viewport_mpr_secundario(self, visao: str) -> bool:
        """
        Em modos MPR da mesma série (Axial + Coronal/Sagital), apenas o viewport
        principal (`Axial`) exibe demografia completa; os secundários exibem bloco
        enxuto (plano/série/espessura) evitando repetição e colisão com a bússola.
        """
        return visao in ("Coronal", "Sagital") and "Axial" in self.renderers_2d

    def _obter_max_chars_topo_esquerdo(self, visao: str) -> int:
        largura = int(self._largura_px_por_visao.get(visao, 0) or 0)
        if largura <= 0:
            rnd = self.renderers_2d.get(visao)
            rw = rnd.GetRenderWindow() if rnd is not None else None
            if rw is not None:
                try:
                    sz = rw.GetSize()
                    if sz and sz[0] > 0:
                        largura = int(sz[0])
                except Exception:
                    pass
        return calcular_max_chars_hud(largura)

    def _atualizar_topo_esquerdo_viewport(self, visao: str) -> None:
        meta_act = self.meta_actors.get(visao)
        if meta_act is None:
            return
        prop = self._contexto_por_visao.get(visao, self._contexto_serie)
        if not prop:
            return
        max_chars = self._obter_max_chars_topo_esquerdo(visao)
        if self._eh_viewport_mpr_secundario(visao):
            texto = formatar_texto_hud_secundario(
                prop,
                plano=visao,
                max_chars=max_chars,
                modo_projecao=self._modo_projecao,
                espessura_mm=self._espessura_mm,
            )
        else:
            texto = formatar_texto_hud(prop, max_chars=max_chars)
        meta_act.SetInput(texto)

    def atualizar_largura_viewport(self, visao: str, largura_px: int) -> None:
        """Atualiza o limite de elide (<= 38% da largura) do canto superior esquerdo ao redimensionar."""
        larg = max(0, int(largura_px))
        if larg > 0 and self._largura_px_por_visao.get(visao) != larg:
            self._largura_px_por_visao[visao] = larg
            self._atualizar_topo_esquerdo_viewport(visao)

    def definir_contexto_serie(self, prop_dicom: Dict[str, Any], visao: Optional[str] = None) -> None:
        copia = dict(prop_dicom or {})
        if visao is None:
            self._contexto_serie = copia
            for v in self.renderers_2d.keys():
                self._contexto_por_visao[v] = copia
            self.atualizar_todos_overlays()
        else:
            self._contexto_por_visao[visao] = copia
            self._atualizar_topo_esquerdo_viewport(visao)
            self.atualizar_overlays_viewport(visao)

    def atualizar_projecao_overlay(self, modo: str, espessura_mm: float) -> None:
        self._modo_projecao = modo
        self._espessura_mm = float(espessura_mm)
        self.atualizar_todos_overlays()

    def set_sync_indicador(self, ativo: bool) -> None:
        self._sync_ativo = bool(ativo)
        self.atualizar_todos_overlays()

    def set_modo_esquerdo_indicador(self, modo: str) -> None:
        self._modo_esquerdo = modo.upper()
        self.atualizar_todos_overlays()

    def set_overlays_visiveis(self, visivel: bool) -> None:
        self._overlays_visiveis = bool(visivel)
        for visao in list(self.renderers_2d.keys()):
            self._aplicar_visibilidade_atores_visao(visao, self._overlays_visiveis)

    def _calcular_indice_e_loc(self, visao: str) -> Tuple[int, int, float]:
        plane = self.planos.get(visao)
        vol = self.obter_volume_visao(visao)
        if plane is None or vol is None:
            return 1, 1, 0.0

        bounds = vol.GetBounds()
        dims = vol.GetDimensions()
        nx, ny, nz = plane.GetNormal()
        axis = 0 if abs(nx) > 0.5 else (1 if abs(ny) > 0.5 else 2)
        b_min = bounds[axis * 2]
        b_max = bounds[axis * 2 + 1]
        total = max(1, int(dims[axis]))
        pos = float(plane.GetOrigin()[axis])
        if total > 1 and b_max > b_min:
            idx = int(round((pos - b_min) / (b_max - b_min) * (total - 1))) + 1
        else:
            idx = 1
        idx = max(1, min(idx, total))
        return idx, total, pos

    def _calcular_zoom_fator(self, visao: str) -> float:
        renderer = self.renderers_2d.get(visao)
        if renderer is None:
            return 1.0
        cam = renderer.GetActiveCamera()
        if cam is None:
            return 1.0
        escala_atual = float(cam.GetParallelScale())
        escala_base = float(self._escala_inicial_por_visao.get(visao, escala_atual))
        if escala_atual <= 1e-6:
            return 1.0
        return max(0.05, escala_base / escala_atual)

    def limpar_cursor_viewport(self, visao: str) -> bool:
        """Limpa a leitura residual de HU/SI sob o cursor quando o ponteiro sai do viewport."""
        if self._cursor_val_por_visao.get(visao) is None:
            return False
        self._cursor_val_por_visao[visao] = None
        self.atualizar_overlays_viewport(visao)
        return True

    def atualizar_overlays_viewport(self, visao: str, cursor_valor: Optional[float] = None) -> None:
        if cursor_valor is not None:
            self._cursor_val_por_visao[visao] = cursor_valor
        val_cursor = self._cursor_val_por_visao.get(visao)

        self._atualizar_topo_esquerdo_viewport(visao)

        prop = self._contexto_por_visao.get(visao, self._contexto_serie)
        tr_act = self.top_right_actors.get(visao)
        if tr_act is not None:
            if self._eh_viewport_mpr_secundario(visao):
                # Em Coronal/Sagital (MPR), evita duplicação com o topo-esquerdo e libera o canto para os micro-botões
                tr_act.SetInput("")
                tr_act.SetVisibility(False)
            else:
                texto_tr = formatar_hud_topo_direito(prop, self._modo_projecao, self._espessura_mm)
                tr_act.SetInput(texto_tr)
                tr_act.SetVisibility(bool(self._overlays_visiveis and texto_tr))

        bl_act = self.bottom_left_actors.get(visao)
        if bl_act is not None:
            idx, total, loc_mm = self._calcular_indice_e_loc(visao)
            ator = self.atores.get(visao)
            ww = float(ator.GetProperty().GetColorWindow()) if ator is not None else 2000.0
            wl = float(ator.GetProperty().GetColorLevel()) if ator is not None else 400.0
            mod = str(prop.get("Modality", "CT") or "CT")
            bl_act.SetInput(
                formatar_hud_inferior_esquerdo(
                    indice_fatia=idx,
                    total_fatias=total,
                    loc_mm=loc_mm,
                    ww=ww,
                    wl=wl,
                    cursor_valor=val_cursor,
                    modalidade=mod,
                )
            )

        br_act = self.bottom_right_actors.get(visao)
        if br_act is not None:
            zoom = self._calcular_zoom_fator(visao)
            br_act.SetInput(
                formatar_hud_inferior_direito(
                    zoom_fator=zoom,
                    sync_ativo=self._sync_ativo,
                    modo_esquerdo=self._modo_esquerdo,
                )
            )

    def atualizar_todos_overlays(self) -> None:
        for visao in list(self.renderers_2d.keys()):
            self.atualizar_overlays_viewport(visao)

    def amostrar_valor_mundo(self, visao: str, pos_world: Tuple[float, float, float]) -> Optional[float]:
        """Retorna a intensidade escalar (HU/SI) do voxel sob a coordenada física informada."""
        vol = self.obter_volume_visao(visao)
        if vol is None:
            return None
        try:
            dims = vol.GetDimensions()
            idx = [0.0, 0.0, 0.0]
            vol.TransformPhysicalPointToContinuousIndex(pos_world, idx)
            ix, iy, iz = int(round(idx[0])), int(round(idx[1])), int(round(idx[2]))
            if 0 <= ix < dims[0] and 0 <= iy < dims[1] and 0 <= iz < dims[2]:
                return float(vol.GetScalarComponentAsDouble(ix, iy, iz, 0))
        except Exception:
            return None
        return None

    def empurrar_plano_limitado(self, plane: Any, delta_mm: float, volume: Any = None) -> None:
        vol = volume if volume is not None else self.volume_ativo
        if vol is None:
            plane.Push(delta_mm)
            return

        bounds = vol.GetBounds()
        nx, ny, nz = plane.GetNormal()
        mag = math.sqrt(nx * nx + ny * ny + nz * nz)
        if mag < 1e-9:
            return
        nx, ny, nz = nx / mag, ny / mag, nz / mag

        xs = (bounds[0], bounds[1])
        ys = (bounds[2], bounds[3])
        zs = (bounds[4], bounds[5])
        projs = [x * nx + y * ny + z * nz for x in xs for y in ys for z in zs]
        s_min = min(projs)
        s_max = max(projs)

        ox, oy, oz = plane.GetOrigin()
        s_cur = ox * nx + oy * ny + oz * nz
        s_target = max(s_min, min(s_max, s_cur + delta_mm))
        plane.Push(s_target - s_cur)

    def navegar_fatia(self, visao: str, incremento: int) -> None:
        if visao in self.planos and self.operador_reslice:
            plane = self.planos[visao]
            spacing = self.operador_reslice.dados.GetSpacing()
            normal = plane.GetNormal()
            esp = abs(normal[0] * spacing[0]) + abs(normal[1] * spacing[1]) + abs(normal[2] * spacing[2])
            self.empurrar_plano_limitado(plane, incremento * esp, self.operador_reslice.dados)
            self.atualizar_overlays_viewport(visao)

    def atualizar_janelamento(self, visao: str, ww: float, wl: float) -> None:
        if visao in self.atores:
            ator = self.atores[visao]
            ator.GetProperty().SetColorWindow(ww)
            ator.GetProperty().SetColorLevel(wl)
            if visao in self.indicadores:
                self.indicadores[visao].atualizar_valores(ww, wl)
            self.atualizar_overlays_viewport(visao)

    def aplicar_preset(self, ww: float, wl: float) -> None:
        for visao in list(self.atores.keys()):
            self.atualizar_janelamento(visao, ww, wl)

    def atualizar_metadados_hud(self, texto: str) -> None:
        from exibicao.formatador_hud import elidir_linha_hud

        for visao, actor in self.meta_actors.items():
            if self._contexto_por_visao.get(visao) or self._contexto_serie:
                self._atualizar_topo_esquerdo_viewport(visao)
            else:
                max_c = self._obter_max_chars_topo_esquerdo(visao)
                linhas = [elidir_linha_hud(l, max_c) for l in str(texto or "").splitlines()]
                actor.SetInput("\n".join(linhas))

    def rotacionar_plano(self, visao_base: str, visao_alvo: str, p1: Any, p2: Any) -> None:
        import numpy as np

        plane_base = self.planos[visao_base]
        plane_alvo = self.planos[visao_alvo]
        centro = np.array(plane_base.GetOrigin())

        v1 = np.array(p1) - centro
        v2 = np.array(p2) - centro
        axis = np.array(plane_base.GetNormal())

        cross_prod = np.cross(v1, v2)
        dot_prod = np.dot(v1, v2)
        angle_rad = math.atan2(float(np.dot(axis, cross_prod)), float(dot_prod))
        angle_deg = math.degrees(angle_rad)

        if abs(angle_deg) < 0.1:
            return

        transform = vtkTransform()
        transform.RotateWXYZ(angle_deg, float(axis[0]), float(axis[1]), float(axis[2]))

        new_normal = transform.TransformDoubleVector(plane_alvo.GetNormal())
        plane_alvo.SetNormal(new_normal)

        renderer_alvo = self.renderers_2d[visao_alvo]
        cam_alvo = renderer_alvo.GetActiveCamera()
        new_up = transform.TransformDoubleVector(cam_alvo.GetViewUp())
        cam_alvo.SetPosition(
            float(centro[0]) - new_normal[0] * 500,
            float(centro[1]) - new_normal[1] * 500,
            float(centro[2]) - new_normal[2] * 500,
        )
        cam_alvo.SetViewUp(new_up)
        self.atualizar_bussola()
        self.atualizar_overlays_viewport(visao_alvo)

    def update_volume_data(self, novo_vtk_image: vtkImageData) -> None:
        self.volume_ativo = novo_vtk_image
        if self.operador_reslice is not None:
            self.operador_reslice.dados = novo_vtk_image
        center = novo_vtk_image.GetCenter()

        for visao, mapper in self.mappers.items():
            self._volumes_por_visao[visao] = novo_vtk_image
            mapper.SetInputData(novo_vtk_image)
            plane = self.planos[visao]
            plane.SetOrigin(center)
            mapper.SetSlicePlane(plane)
            try:
                if visao in self.renderers_2d and self.renderers_2d[visao]:
                    cam = self.renderers_2d[visao].GetActiveCamera()
                    if cam:
                        cam.SetFocalPoint(center)
            except RuntimeError:
                continue
        self.atualizar_todos_overlays()
