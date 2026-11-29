# -*- coding: utf-8 -*-
"""
Módulo de coordenação de navegação tridimensional com perfil adaptativo de hardware
(`HardwareProfile`), mutação in-place das Transfer Functions (`navegacao.presets_3d`)
e controle de overlays 3D.
"""
from __future__ import annotations

import logging
from typing import Any, Optional

from PyQt6.QtCore import QObject
from vtkmodules.vtkCommonCore import vtkCommand
from vtkmodules.vtkCommonDataModel import vtkImageData, vtkPiecewiseFunction, vtkPlanes
from vtkmodules.vtkInteractionWidgets import (
    vtkBoxRepresentation,
    vtkBoxWidget2,
    vtkOrientationMarkerWidget,
    vtkWidgetEvent,
)
from vtkmodules.vtkRenderingAnnotation import vtkAnnotatedCubeActor
from vtkmodules.vtkRenderingCore import (
    vtkColorTransferFunction,
    vtkRenderer,
    vtkTextActor,
    vtkVolume,
    vtkVolumeProperty,
)
from vtkmodules.vtkRenderingVolumeOpenGL2 import vtkSmartVolumeMapper

from exibicao.hardware_profile import (
    HardwareProfile,
    apply_volume_profile,
    detect_hardware_profile,
)
from navegacao.camera_watchdog import (
    _tamanho_valido_viewport,
    extrair_assinatura_volume,
    validar_e_corrigir_camera_3d,
)
from navegacao.presets_3d import (
    aplicar_tf_anatomico,
    aplicar_tf_angio,
    aplicar_tf_dsa,
    aplicar_tf_mr_anatomico,
    aplicar_tf_mr_tof,
    aplicar_tf_ww_wl,
)

logger = logging.getLogger(__name__)


class Navegador3D(QObject):
    """
    Coordena interações tridimensionais na reconstrução 3D (rotação, pan, zoom,
    cortes de volume e transfer functions adaptativas ao hardware).
    """

    def __init__(self, renderizador_3d: Optional[vtkRenderer] = None) -> None:
        super().__init__()
        self.renderizador: Any = renderizador_3d
        self.volume_ator: Any = None
        self.meta_actor: Any = None
        self.ww_3d: float = 1000.0
        self.wl_3d: float = 400.0
        self.marcador_orientacao: Any = None
        self.hardware_profile: Optional[HardwareProfile] = None
        self._volume_sig_3d: Any = None
        self._init_size_provisional_3d: bool = False

        self._opacity_tf: Any = vtkPiecewiseFunction()
        self._color_tf: Any = vtkColorTransferFunction()

    def is_configurado(self) -> bool:
        return self.volume_ator is not None and self.renderizador is not None

    def _renderizar(self) -> None:
        if self.renderizador and self.renderizador.GetRenderWindow():
            self.renderizador.GetRenderWindow().Render()

    def atualizar_volume(self, novo_vtk_image: vtkImageData) -> None:
        if self.volume_ator:
            mapper = self.volume_ator.GetMapper()
            mapper.SetInputData(novo_vtk_image)
            mapper.Update()

            bounds = novo_vtk_image.GetBounds()
            cx = (bounds[0] + bounds[1]) / 2.0
            cy = (bounds[2] + bounds[3]) / 2.0
            cz = (bounds[4] + bounds[5]) / 2.0

            cam = self.renderizador.GetActiveCamera()
            cam.SetFocalPoint(cx, cy, cz)
            self.renderizador.ResetCamera()
            self.renderizador.ResetCameraClippingRange()
            self.validar_e_corrigir_camera(contexto="troca_serie_3d", forcar_mudanca_volume=True)

    def configurar_3d(self, vtk_image: vtkImageData, renderer_3d: vtkRenderer) -> vtkVolume:
        """Configura o pipeline de Volume Rendering 3D adaptativo ao hardware (HardwareProfile)."""
        self.renderizador = renderer_3d

        volume_mapper = vtkSmartVolumeMapper()
        volume_mapper.SetInputData(vtk_image)
        volume_mapper.Update()

        rw = renderer_3d.GetRenderWindow() if renderer_3d is not None else None
        self.hardware_profile = detect_hardware_profile(rw)
        apply_volume_profile(volume_mapper, renderer_3d, self.hardware_profile)

        propriedades = vtkVolumeProperty()
        propriedades.ShadeOn()
        propriedades.SetInterpolationTypeToLinear()
        propriedades.SetScalarOpacityUnitDistance(0.5)
        propriedades.SetAmbient(0.15)
        propriedades.SetDiffuse(0.9)
        propriedades.SetSpecular(0.5)
        propriedades.SetSpecularPower(60.0)
        propriedades.SetScalarOpacity(self._opacity_tf)
        propriedades.SetColor(self._color_tf)

        volume = vtkVolume()
        volume.SetMapper(volume_mapper)
        volume.SetProperty(propriedades)

        renderer_3d.RemoveAllViewProps()
        renderer_3d.AddViewProp(volume)
        self.volume_ator = volume

        self.aplicar_preset_3d_anatomico()

        self.meta_actor = vtkTextActor()
        prop_txt = self.meta_actor.GetTextProperty()
        prop_txt.SetFontFamilyToArial()
        prop_txt.SetFontSize(11)
        prop_txt.BoldOn()
        prop_txt.SetColor(0.7, 0.7, 0.7)
        self.meta_actor.GetPositionCoordinate().SetCoordinateSystemToNormalizedViewport()
        self.meta_actor.GetPositionCoordinate().SetValue(0.02, 0.85)
        renderer_3d.AddViewProp(self.meta_actor)

        cubo = vtkAnnotatedCubeActor()
        cubo.SetXPlusFaceText("R")
        cubo.SetXMinusFaceText("L")
        cubo.SetYPlusFaceText("A")
        cubo.SetYMinusFaceText("P")
        cubo.SetZPlusFaceText("S")
        cubo.SetZMinusFaceText("I")
        cubo.SetFaceTextScale(0.65)
        cubo.GetCubeProperty().SetColor(0.2, 0.2, 0.2)

        marcador = vtkOrientationMarkerWidget()
        marcador.SetOrientationMarker(cubo)
        self.marcador_orientacao = marcador

        camera = renderer_3d.GetActiveCamera()
        if camera:
            camera.ParallelProjectionOff()
            bounds = vtk_image.GetBounds()
            cx = (bounds[0] + bounds[1]) / 2.0
            cy = (bounds[2] + bounds[3]) / 2.0
            cz = (bounds[4] + bounds[5]) / 2.0
            camera.SetFocalPoint(cx, cy, cz)
            camera.SetPosition(cx, cy + 500, cz)
            camera.SetViewUp(0, 0, 1)

        renderer_3d.ResetCamera()
        renderer_3d.ResetCameraClippingRange()
        self._volume_sig_3d = extrair_assinatura_volume(vtk_image)
        self._init_size_provisional_3d = not _tamanho_valido_viewport(renderer_3d)

        self.crop_widget = vtkBoxWidget2()
        translator = self.crop_widget.GetEventTranslator()
        translator.SetTranslation(vtkCommand.RightButtonPressEvent, vtkWidgetEvent.NoEvent)
        translator.SetTranslation(vtkCommand.RightButtonReleaseEvent, vtkWidgetEvent.NoEvent)

        self.crop_representation = vtkBoxRepresentation()
        self.crop_representation.SetPlaceFactor(1.0)
        self.crop_widget.SetRepresentation(self.crop_representation)
        self.crop_widget.SetRotationEnabled(False)
        self.crop_widget.SetTranslationEnabled(True)
        self.crop_widget.SetScalingEnabled(True)

        return volume

    def inicializar_orientadores(self, interactor: Any) -> None:
        if self.marcador_orientacao:
            self.marcador_orientacao.SetInteractor(interactor)
            self.marcador_orientacao.SetViewport(0.8, 0.0, 1.0, 0.2)
            self.marcador_orientacao.InteractiveOff()
            self.marcador_orientacao.EnabledOn()

        if hasattr(self, "crop_widget") and getattr(self, "crop_widget") is not None:
            self.crop_widget.SetInteractor(interactor)

    def mostrar_caixa_recorte(self, mostrar: bool) -> None:
        if not hasattr(self, "crop_widget") or getattr(self, "crop_widget") is None:
            return
        if mostrar:
            if self.volume_ator is not None:
                self.crop_representation.PlaceWidget(self.volume_ator.GetBounds())
            self.crop_widget.EnabledOn()
        else:
            self.crop_widget.EnabledOff()
        self._renderizar()

    def aplicar_recorte_caixa(self) -> None:
        if not hasattr(self, "crop_representation") or getattr(self, "crop_representation") is None:
            return
        planes = vtkPlanes()
        self.crop_representation.SetInsideOut(True)
        self.crop_representation.GetPlanes(planes)
        if self.volume_ator is not None:
            mapper = self.volume_ator.GetMapper()
            if mapper:
                mapper.SetClippingPlanes(planes)
        if hasattr(self, "crop_widget") and getattr(self, "crop_widget") is not None:
            self.crop_widget.EnabledOff()
        self._renderizar()

    def resetar_recorte(self) -> None:
        if self.volume_ator is not None:
            mapper = self.volume_ator.GetMapper()
            if mapper:
                mapper.RemoveAllClippingPlanes()
        if hasattr(self, "crop_widget") and getattr(self, "crop_widget") is not None:
            self.crop_widget.EnabledOff()
        self._renderizar()

    def aplicar_preset_3d_anatomico(self) -> None:
        if not self.volume_ator:
            return
        aplicar_tf_anatomico(self._opacity_tf, self._color_tf, self.volume_ator.GetProperty())
        self._renderizar()

    def aplicar_preset_dsa(self) -> None:
        if not self.volume_ator:
            return
        aplicar_tf_dsa(self._opacity_tf, self._color_tf, self.volume_ator.GetProperty())
        self._renderizar()

    def aplicar_preset_angio(self) -> None:
        if not self.volume_ator:
            return
        aplicar_tf_angio(self._opacity_tf, self._color_tf, self.volume_ator.GetProperty())
        self._renderizar()

    def aplicar_preset_mr_3d(self, seq_type: str = "GENERIC") -> None:
        """Calibra Transfer Functions 3D de RM (ex.: Angio-RM TOF) usando percentis reais do volume."""
        if not self.volume_ator:
            return
        mapper = self.volume_ator.GetMapper()
        vol_input = mapper.GetInput() if mapper is not None else None
        if vol_input is None:
            return
        if str(seq_type or "").strip().upper() == "TOF":
            aplicar_tf_mr_tof(self._opacity_tf, self._color_tf, self.volume_ator.GetProperty(), vol_input)
        else:
            aplicar_tf_mr_anatomico(
                self._opacity_tf, self._color_tf, self.volume_ator.GetProperty(), vol_input, seq_type=seq_type
            )
        self._renderizar()

    def atualizar_transfer_functions(
        self,
        ww: float,
        wl: float,
        is_mr: bool = False,
        render: bool = True,
    ) -> None:
        """Atualiza as Transfer Functions de opacidade e cor **in-place**."""
        if not self.volume_ator:
            return
        self.ww_3d = ww
        self.wl_3d = wl
        aplicar_tf_ww_wl(self._opacity_tf, self._color_tf, self.volume_ator.GetProperty(), ww, wl, is_mr=is_mr)
        if render:
            self._renderizar()

    def atualizar_metadados_hud(self, texto: str) -> None:
        if self.meta_actor:
            self.meta_actor.SetInput(texto)
            self._renderizar()

    def set_overlays_visiveis(self, visivel: bool) -> None:
        if self.meta_actor is not None:
            self.meta_actor.SetVisibility(bool(visivel))
        if self.marcador_orientacao is not None:
            try:
                if visivel:
                    self.marcador_orientacao.EnabledOn()
                else:
                    self.marcador_orientacao.EnabledOff()
            except Exception:
                pass
        self._renderizar()

    def resetar_camera(self) -> None:
        if self.renderizador:
            self.renderizador.ResetCamera()
            self.renderizador.ResetCameraClippingRange()
            self._init_size_provisional_3d = not _tamanho_valido_viewport(self.renderizador)
            self._renderizar()

    def validar_e_corrigir_camera(self, *, contexto: str = "", forcar_mudanca_volume: bool = False) -> bool:
        return validar_e_corrigir_camera_3d(
            self, contexto=contexto, forcar_mudanca_volume=forcar_mudanca_volume
        )

    def update_volume_data(self, novo_vtk_image: vtkImageData) -> None:
        if self.volume_ator:
            try:
                mapper = self.volume_ator.GetMapper()
                mapper.SetInputData(novo_vtk_image)
                mapper.SetScalarModeToUsePointData()
                mapper.Update()

                bounds = novo_vtk_image.GetBounds()
                cx = (bounds[0] + bounds[1]) / 2.0
                cy = (bounds[2] + bounds[3]) / 2.0
                cz = (bounds[4] + bounds[5]) / 2.0

                if self.renderizador and hasattr(self.renderizador, "GetActiveCamera"):
                    cam = self.renderizador.GetActiveCamera()
                    if cam and self._volume_sig_3d is not None:
                        dx, dy, dz = cx - self._volume_sig_3d.center[0], cy - self._volume_sig_3d.center[1], cz - self._volume_sig_3d.center[2]
                        fp, pos = cam.GetFocalPoint(), cam.GetPosition()
                        cam.SetFocalPoint(fp[0] + dx, fp[1] + dy, fp[2] + dz)
                        cam.SetPosition(pos[0] + dx, pos[1] + dy, pos[2] + dz)
                    elif cam:
                        cam.SetFocalPoint(cx, cy, cz)
                    self.renderizador.ResetCameraClippingRange()
                self.validar_e_corrigir_camera(contexto="troca_serie_3d", forcar_mudanca_volume=True)
            except RuntimeError:
                pass
