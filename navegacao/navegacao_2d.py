# -*- coding: utf-8 -*-
"""
Motor de navegação bidimensional (MPR e Multitelas): planos vtkPlane, fatiamento
`vtkImageResliceMapper`, configuração de renderização por modalidade (`CT` vs `MR`),
enquadramento com margem clínica e leitura de intensidade.
Delega HUD dos 4 cantos e bússola RAS para `GerenciadorHud2D` (`navegacao.hud_2d`).
"""
from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Tuple

from PyQt6.QtCore import QObject
from vtkmodules.vtkCommonDataModel import vtkImageData, vtkPlane
from vtkmodules.vtkCommonTransforms import vtkTransform
from vtkmodules.vtkImagingCore import vtkImageInterpolator
from vtkmodules.vtkRenderingCore import vtkImageSlice
from vtkmodules.vtkRenderingImage import vtkImageResliceMapper

from core.volume_bridge import obter_scalar_range_rapido
from exibicao.hardware_profile import HardwareTier, get_active_hardware_profile
from navegacao.camera_watchdog import (
    configurar_camera_padrao_visao as _configurar_camera_padrao_visao,
    extrair_assinatura_volume,
    validar_e_corrigir_camera_2d,
)
from navegacao.hud_2d import GerenciadorHud2D


def configurar_renderizacao_2d_modalidade(
    mapper: Any,
    ator: Any,
    vtk_image: Any,
    modalidade: str = "CT",
    hardware_profile: Any = None,
) -> None:
    """
    Configura `OutValue`, fundo fora do FOV e qualidade de interpolação 2D:
    - Em `MR`: `OutValue = min(0.0, min_serie)` (sem bordas cinzas de `-1024`) e interpolação
      Cúbica (ou Linear em `SOFTWARE_FALLBACK`) para reduzir pixelização em matrizes 256×256.
    - Em `CT`: `OutValue = -1024.0` e interpolação Linear.
    """
    is_mr = str(modalidade or "").strip().upper() == "MR"
    interp = vtkImageInterpolator()
    if is_mr:
        r_min = 0.0
        if vtk_image is not None:
            try:
                r_min = float(obter_scalar_range_rapido(vtk_image)[0])
            except Exception:
                r_min = 0.0
        interp.SetOutValue(min(0.0, r_min))
        prof = hardware_profile if hardware_profile is not None else get_active_hardware_profile()
        if getattr(prof, "tier", HardwareTier.INTEGRATED_GPU) != HardwareTier.SOFTWARE_FALLBACK:
            interp.SetInterpolationModeToCubic()
            ator.GetProperty().SetInterpolationTypeToCubic()
        else:
            interp.SetInterpolationModeToLinear()
            ator.GetProperty().SetInterpolationTypeToLinear()
    else:
        interp.SetOutValue(-1024.0)
        interp.SetInterpolationModeToLinear()
        ator.GetProperty().SetInterpolationTypeToLinear()

    if hasattr(mapper, "BackgroundOff"):
        mapper.BackgroundOff()
    if hasattr(mapper, "SetInterpolator"):
        mapper.SetInterpolator(interp)


def _wl_inicial_de_volume_ou_ctx(vtk_image: Any, ctx: Dict[str, Any]) -> Tuple[float, float]:
    for src in (ctx, getattr(getattr(vtk_image, "_volume_bundle", None), "metadata", None)):
        if isinstance(src, dict) and "WindowWidth" in src and "WindowCenter" in src:
            try:
                ww, wl = float(src["WindowWidth"]), float(src["WindowCenter"])
                if ww > 0.0:
                    return ww, wl
            except (TypeError, ValueError):
                pass
    return 2000.0, 400.0


def _modalidade_de_volume_ou_ctx(vtk_image: Any, ctx: Dict[str, Any]) -> str:
    mod = str(ctx.get("Modality", "") or "").strip().upper()
    if mod:
        return mod
    bundle = getattr(vtk_image, "_volume_bundle", None)
    if bundle is not None and isinstance(getattr(bundle, "metadata", None), dict):
        return str(bundle.metadata.get("Modality", "CT") or "CT").strip().upper()
    return "CT"


class Navegador2D(QObject):
    """Coordena visualização 2D (MPR/Multitelas), reslice, câmera, HU/SI e delega HUD para `self.hud`."""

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
        self.border_actors: Dict[str, Any] = {}
        self.quadrados_atores: Dict[str, Any] = {}
        self.renderers_2d: Dict[str, Any] = {}
        self._observadores = []
        self._escala_inicial_por_visao: Dict[str, float] = {}
        self._render_cfg_por_visao: Dict[str, Tuple[int, str]] = {}
        self._volume_sig_por_visao: Dict[str, Any] = {}
        self._init_size_provisional: Dict[str, bool] = {}

        self.hud = GerenciadorHud2D(self)
        self.meta_actors = self.hud.meta_actors
        self.top_right_actors = self.hud.top_right_actors
        self.bottom_left_actors = self.hud.bottom_left_actors
        self.bottom_right_actors = self.hud.bottom_right_actors
        self.bussola_actors = self.hud.bussola_actors

        self.atualizar_bussola = self.hud.atualizar_bussola
        self.atualizar_largura_viewport = self.hud.atualizar_largura_viewport
        self.atualizar_projecao_overlay = self.hud.atualizar_projecao_overlay
        self.set_sync_indicador = self.hud.set_sync_indicador
        self.set_modo_esquerdo_indicador = self.hud.set_modo_esquerdo_indicador
        self.set_overlays_visiveis = self.hud.set_overlays_visiveis
        self.limpar_cursor_viewport = self.hud.limpar_cursor_viewport
        self.atualizar_overlays_viewport = self.hud.atualizar_overlays_viewport
        self.atualizar_todos_overlays = self.hud.atualizar_todos_overlays
        self.atualizar_metadados_hud = self.hud.atualizar_metadados_hud

    def definir_contexto_serie(self, prop_dicom: Dict[str, Any], visao: Optional[str] = None) -> None:
        """Atualiza contexto de série no HUD e recalibra `OutValue`/interpolação 2D (CT vs MR)."""
        self.hud.definir_contexto_serie(prop_dicom, visao=visao)
        mod = str((prop_dicom or {}).get("Modality", "CT") or "CT").strip().upper()
        alvos = [visao] if visao is not None else list(self.mappers.keys())
        for nome_v in alvos:
            if nome_v in self.mappers and nome_v in self.atores:
                vol = self.obter_volume_visao(nome_v)
                chave_cfg = (id(vol), mod)
                if self._render_cfg_por_visao.get(nome_v) != chave_cfg:
                    configurar_renderizacao_2d_modalidade(
                        self.mappers[nome_v], self.atores[nome_v], vol, modalidade=mod
                    )
                    self._render_cfg_por_visao[nome_v] = chave_cfg

    def obter_volume_visao(self, visao: str) -> Any:
        return self._volumes_por_visao.get(visao, self.volume_ativo)

    def _remover_atores_visao(self, nome_plano: str, renderer: Any) -> None:
        if renderer is None:
            return
        act = self.atores.get(nome_plano)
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
        self.hud.remover_atores_visao(nome_plano, renderer)

    def _montar_visao_2d(self, nome_plano: str, vtk_image: vtkImageData, renderer: Any) -> None:
        from manipulacao_da_imagem.janelamento.janelamento_2d.indicador_janelamento_2d import IndicadorJanelamento2D

        self._volumes_por_visao[nome_plano] = vtk_image
        mapper = vtkImageResliceMapper()
        mapper.SetInputData(vtk_image)
        cx, cy, cz = vtk_image.GetCenter()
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
        ctx = self.hud._contexto_por_visao.get(nome_plano, self.hud._contexto_serie)
        ww_ini, wl_ini = _wl_inicial_de_volume_ou_ctx(vtk_image, ctx)
        ator.GetProperty().SetColorWindow(ww_ini)
        ator.GetProperty().SetColorLevel(wl_ini)
        mod_inicial = _modalidade_de_volume_ou_ctx(vtk_image, ctx)
        configurar_renderizacao_2d_modalidade(mapper, ator, vtk_image, modalidade=mod_inicial)
        self._render_cfg_por_visao[nome_plano] = (id(vtk_image), mod_inicial)
        self.atores[nome_plano] = ator
        renderer.AddActor(ator)

        mapper.Update()
        _configurar_camera_padrao_visao(
            self.renderers_2d, self._escala_inicial_por_visao, nome_plano, vtk_image, init_provisional_map=self._init_size_provisional
        )
        self._volume_sig_por_visao[nome_plano] = extrair_assinatura_volume(vtk_image, ctx)
        indicador = IndicadorJanelamento2D(renderer)
        indicador.text_actor.SetVisibility(False)
        self.indicadores[nome_plano] = indicador
        indicador.atualizar_valores(ww_ini, wl_ini)
        self.hud.instalar_hud_4_cantos(nome_plano, renderer)
        renderer.ResetCameraClippingRange()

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
            if visao in self.atores:
                ctx = self.hud._contexto_por_visao.get(visao, self.hud._contexto_serie)
                configurar_renderizacao_2d_modalidade(
                    mapper, self.atores[visao], novo_vtk_image, modalidade=_modalidade_de_volume_ou_ctx(novo_vtk_image, ctx)
                )
            mapper.Update()
            _configurar_camera_padrao_visao(
                self.renderers_2d, self._escala_inicial_por_visao, visao, novo_vtk_image, init_provisional_map=self._init_size_provisional
            )
            self._volume_sig_por_visao[visao] = extrair_assinatura_volume(
                novo_vtk_image, self.hud._contexto_por_visao.get(visao, self.hud._contexto_serie)
            )
            self.hud.atualizar_overlays_viewport(visao)

    def resetar_camera_visao(self, visao: str) -> None:
        vol = self.obter_volume_visao(visao)
        if vol is None or visao not in self.renderers_2d:
            return
        plane = self.planos.get(visao)
        if plane is not None:
            plane.SetNormal((0, 1, 0) if visao == "Coronal" else ((1, 0, 0) if visao == "Sagital" else (0, 0, 1)))
        _configurar_camera_padrao_visao(
            self.renderers_2d, self._escala_inicial_por_visao, visao, vol, init_provisional_map=self._init_size_provisional
        )
        self._volume_sig_por_visao[visao] = extrair_assinatura_volume(
            vol, self.hud._contexto_por_visao.get(visao, self.hud._contexto_serie)
        )
        self.hud.atualizar_bussola(); self.hud.atualizar_overlays_viewport(visao)

    def validar_e_corrigir_camera(
        self, visao: Optional[str] = None, *, contexto: str = "", forcar_mudanca_volume: bool = False
    ) -> List[str]:
        return validar_e_corrigir_camera_2d(self, visao=visao, contexto=contexto, forcar_mudanca_volume=forcar_mudanca_volume)

    def configurar_mpr(self, vtk_image: vtkImageData, renderers_2d: Dict[str, Any]) -> Dict[str, Any]:
        """Instancia `vtkImageResliceMapper`, `vtkImageSlice` e HUD nos 4 cantos para os renderers 2D."""
        self.volume_ativo = vtk_image
        for renderer, obs_id in self._observadores:
            try:
                if renderer:
                    renderer.RemoveObserver(obs_id)
            except Exception:
                pass
        self._observadores = []
        for nome_plano, renderer in self.renderers_2d.items():
            self._remover_atores_visao(nome_plano, renderer)

        self.renderers_2d = renderers_2d
        for d in (
            self.mappers, self.planos, self.atores, self.indicadores,
            self._escala_inicial_por_visao, self._volumes_por_visao, self._render_cfg_por_visao,
            self._volume_sig_por_visao, self._init_size_provisional,
        ):
            d.clear()
        self.hud.limpar_atores_dicionarios()

        from manipulacao_da_imagem.reslice import OperadorReslice

        self.operador_reslice = OperadorReslice(vtk_image)
        for nome_plano, renderer in renderers_2d.items():
            self._montar_visao_2d(nome_plano, vtk_image, renderer)

        self.hud.atualizar_bussola()
        self.hud.atualizar_todos_overlays()
        return self.atores

    def adicionar_visao_independente(self, nome_visao: str, vtk_image: vtkImageData, renderer: Any) -> None:
        renderer.RemoveAllViewProps()
        for d in (
            self.mappers, self.planos, self.atores, self.indicadores,
            self._escala_inicial_por_visao, self._volume_sig_por_visao, self._init_size_provisional,
        ):
            d.pop(nome_visao, None)
        self.hud.pop_visao(nome_visao)
        self.renderers_2d[nome_visao] = renderer
        self._montar_visao_2d(nome_visao, vtk_image, renderer)
        self.hud.atualizar_bussola()
        self.hud.atualizar_overlays_viewport(nome_visao)

    def inicializar_orientadores(self, interactor: Any, nome_plano: str) -> None:
        if nome_plano not in self.renderers_2d:
            return
        renderer = self.renderers_2d[nome_plano]
        obs_id = renderer.AddObserver("ModifiedEvent", lambda _obj, _evt: self.hud.atualizar_bussola())
        self._observadores.append((renderer, obs_id))

    def amostrar_valor_mundo(self, visao: str, pos_world: Tuple[float, float, float]) -> Optional[float]:
        """Retorna a intensidade escalar (HU/SI/ADC) do voxel sob a coordenada física informada."""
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
        projs = [
            x * nx + y * ny + z * nz
            for x in (bounds[0], bounds[1])
            for y in (bounds[2], bounds[3])
            for z in (bounds[4], bounds[5])
        ]
        s_min, s_max = min(projs), max(projs)
        ox, oy, oz = plane.GetOrigin()
        s_cur = ox * nx + oy * ny + oz * nz
        plane.Push(max(s_min, min(s_max, s_cur + delta_mm)) - s_cur)

    def navegar_fatia(self, visao: str, incremento: int) -> None:
        if visao in self.planos and self.operador_reslice:
            plane = self.planos[visao]
            spacing = self.operador_reslice.dados.GetSpacing()
            normal = plane.GetNormal()
            esp = abs(normal[0] * spacing[0]) + abs(normal[1] * spacing[1]) + abs(normal[2] * spacing[2])
            self.empurrar_plano_limitado(plane, incremento * esp, self.operador_reslice.dados)
            self.hud.atualizar_overlays_viewport(visao)

    def atualizar_janelamento(self, visao: str, ww: float, wl: float) -> None:
        if visao in self.atores:
            ator = self.atores[visao]
            prop = ator.GetProperty()
            prop.SetColorWindow(float(ww))
            prop.SetColorLevel(float(wl))
            prop.Modified()
            ator.Modified()
            if visao in self.mappers:
                self.mappers[visao].Modified()
            if visao in self.indicadores:
                self.indicadores[visao].atualizar_valores(ww, wl)
            self.hud.atualizar_overlays_viewport(visao)

    def aplicar_preset(self, ww: float, wl: float) -> None:
        for visao in list(self.atores.keys()):
            self.atualizar_janelamento(visao, ww, wl)

    def rotacionar_plano(self, visao_base: str, visao_alvo: str, p1: Any, p2: Any) -> None:
        import numpy as np

        plane_base, plane_alvo = self.planos[visao_base], self.planos[visao_alvo]
        centro = np.array(plane_base.GetOrigin())
        v1, v2, axis = np.array(p1) - centro, np.array(p2) - centro, np.array(plane_base.GetNormal())
        angle_deg = math.degrees(math.atan2(float(np.dot(axis, np.cross(v1, v2))), float(np.dot(v1, v2))))
        if abs(angle_deg) < 0.1:
            return
        transform = vtkTransform()
        transform.RotateWXYZ(angle_deg, float(axis[0]), float(axis[1]), float(axis[2]))
        new_normal = transform.TransformDoubleVector(plane_alvo.GetNormal())
        plane_alvo.SetNormal(new_normal)
        cam_alvo = self.renderers_2d[visao_alvo].GetActiveCamera()
        new_up = transform.TransformDoubleVector(cam_alvo.GetViewUp())
        cam_alvo.SetPosition(
            float(centro[0]) - new_normal[0] * 500,
            float(centro[1]) - new_normal[1] * 500,
            float(centro[2]) - new_normal[2] * 500,
        )
        cam_alvo.SetViewUp(new_up)
        self.hud.atualizar_bussola()
        self.hud.atualizar_overlays_viewport(visao_alvo)

    def update_volume_data(self, novo_vtk_image: vtkImageData) -> None:
        self.volume_ativo = novo_vtk_image
        if self.operador_reslice is not None:
            self.operador_reslice.dados = novo_vtk_image
        center = novo_vtk_image.GetCenter()
        for visao, mapper in self.mappers.items():
            prev_sig = self._volume_sig_por_visao.get(visao)
            self._volumes_por_visao[visao] = novo_vtk_image
            mapper.SetInputData(novo_vtk_image)
            plane = self.planos[visao]
            plane.SetOrigin(center)
            mapper.SetSlicePlane(plane)
            try:
                rnd = self.renderers_2d.get(visao)
                if rnd is not None:
                    cam = rnd.GetActiveCamera()
                    if cam is not None and prev_sig is not None:
                        dx, dy, dz = (center[i] - prev_sig.center[i] for i in range(3))
                        fp, pos = cam.GetFocalPoint(), cam.GetPosition()
                        cam.SetFocalPoint(fp[0] + dx, fp[1] + dy, fp[2] + dz)
                        cam.SetPosition(pos[0] + dx, pos[1] + dy, pos[2] + dz)
                    elif cam is not None:
                        cam.SetFocalPoint(center)
                    rnd.ResetCameraClippingRange()
            except RuntimeError:
                continue
        self.validar_e_corrigir_camera(contexto="troca_serie", forcar_mudanca_volume=True)
        self.hud.atualizar_todos_overlays()
