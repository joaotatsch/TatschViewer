# -*- coding: utf-8 -*-
"""
Módulo de coordenação de navegação tridimensional com perfil adaptativo de hardware
(`HardwareProfile`), mutação in-place das Transfer Functions (zero alocação em MouseMove)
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

        # Transfer functions reutilizáveis (mutadas in-place sem realocar objetos VTK)
        self._opacity_tf: Any = vtkPiecewiseFunction()
        self._color_tf: Any = vtkColorTransferFunction()

    def is_configurado(self) -> bool:
        return self.volume_ator is not None and self.renderizador is not None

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

    def configurar_3d(self, vtk_image: vtkImageData, renderer_3d: vtkRenderer) -> vtkVolume:
        """
        Configura o pipeline de Volume Rendering 3D adaptativo ao hardware (HardwareProfile),
        ativando LOD interativo e mutação in-place de Transfer Functions.
        """
        self.renderizador = renderer_3d

        volume_mapper = vtkSmartVolumeMapper()
        volume_mapper.SetInputData(vtk_image)
        volume_mapper.Update()

        # Detecta e aplica perfil adaptativo (DEDICATED_GPU / INTEGRATED_GPU / SOFTWARE_FALLBACK)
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

        # Aplica preset visual inicial "Atlas Anatômico" (mutação in-place)
        self.aplicar_preset_3d_anatomico()

        # HUD vtkTextActor para metadados
        self.meta_actor = vtkTextActor()
        prop_txt = self.meta_actor.GetTextProperty()
        prop_txt.SetFontFamilyToArial()
        prop_txt.SetFontSize(11)
        prop_txt.BoldOn()
        prop_txt.SetColor(0.7, 0.7, 0.7)
        self.meta_actor.GetPositionCoordinate().SetCoordinateSystemToNormalizedViewport()
        self.meta_actor.GetPositionCoordinate().SetValue(0.02, 0.85)
        renderer_3d.AddViewProp(self.meta_actor)

        # Cubo de orientação anatômico 3D
        cubo = vtkAnnotatedCubeActor()
        cubo.SetXPlusFaceText("R")
        cubo.SetXMinusFaceText("L")
        cubo.SetYPlusFaceText("A")
        cubo.SetYMinusFaceText("P")
        cubo.SetZPlusFaceText("S")
        cubo.SetZMinusFaceText("I")
        cubo.SetFaceTextScale(0.65)
        prop_cubo = cubo.GetCubeProperty()
        prop_cubo.SetColor(0.2, 0.2, 0.2)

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

        # Ferramenta de dissecção (Box Cropping)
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
        if self.renderizador and self.renderizador.GetRenderWindow():
            self.renderizador.GetRenderWindow().Render()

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
        if self.renderizador and self.renderizador.GetRenderWindow():
            self.renderizador.GetRenderWindow().Render()

    def resetar_recorte(self) -> None:
        if self.volume_ator is not None:
            mapper = self.volume_ator.GetMapper()
            if mapper:
                mapper.RemoveAllClippingPlanes()
        if hasattr(self, "crop_widget") and getattr(self, "crop_widget") is not None:
            self.crop_widget.EnabledOff()
        if self.renderizador and self.renderizador.GetRenderWindow():
            self.renderizador.GetRenderWindow().Render()

    def aplicar_preset_3d_anatomico(self) -> None:
        if not self.volume_ator:
            return

        self._opacity_tf.RemoveAllPoints()
        self._opacity_tf.AddPoint(-1000, 0.000)
        self._opacity_tf.AddPoint(-200, 0.000)
        self._opacity_tf.AddPoint(-50, 0.000)
        self._opacity_tf.AddPoint(20, 0.015)
        self._opacity_tf.AddPoint(60, 0.060)
        self._opacity_tf.AddPoint(140, 0.380)
        self._opacity_tf.AddPoint(220, 0.680)
        self._opacity_tf.AddPoint(400, 0.850)
        self._opacity_tf.AddPoint(1000, 0.980)
        self._opacity_tf.AddPoint(3071, 1.000)

        self._color_tf.RemoveAllPoints()
        self._color_tf.AddRGBPoint(-1000, 0.00, 0.00, 0.00)
        self._color_tf.AddRGBPoint(-50, 0.00, 0.00, 0.00)
        self._color_tf.AddRGBPoint(20, 0.55, 0.25, 0.15)
        self._color_tf.AddRGBPoint(60, 0.90, 0.68, 0.55)
        self._color_tf.AddRGBPoint(140, 0.95, 0.28, 0.10)
        self._color_tf.AddRGBPoint(220, 0.92, 0.08, 0.08)
        self._color_tf.AddRGBPoint(400, 0.88, 0.84, 0.72)
        self._color_tf.AddRGBPoint(1000, 0.97, 0.97, 0.93)
        self._color_tf.AddRGBPoint(3071, 1.00, 1.00, 1.00)

        propriedades = self.volume_ator.GetProperty()
        propriedades.SetScalarOpacity(self._opacity_tf)
        propriedades.SetColor(self._color_tf)
        propriedades.ShadeOn()
        propriedades.SetAmbient(0.15)
        propriedades.SetDiffuse(0.9)
        propriedades.SetSpecular(0.5)
        propriedades.SetSpecularPower(60.0)
        self._opacity_tf.Modified()
        self._color_tf.Modified()
        propriedades.Modified()

        if self.renderizador and self.renderizador.GetRenderWindow():
            self.renderizador.GetRenderWindow().Render()

    def aplicar_preset_dsa(self) -> None:
        if not self.volume_ator:
            return

        self._opacity_tf.RemoveAllPoints()
        self._opacity_tf.AddPoint(-1000, 0.0)
        self._opacity_tf.AddPoint(80, 0.0)
        self._opacity_tf.AddPoint(150, 0.5)
        self._opacity_tf.AddPoint(200, 1.0)

        self._color_tf.RemoveAllPoints()
        self._color_tf.AddRGBPoint(-1000, 0.0, 0.0, 0.0)
        self._color_tf.AddRGBPoint(79, 0.0, 0.0, 0.0)
        self._color_tf.AddRGBPoint(80, 0.35, 0.02, 0.05)
        self._color_tf.AddRGBPoint(150, 0.85, 0.05, 0.05)
        self._color_tf.AddRGBPoint(250, 0.95, 0.45, 0.15)
        self._color_tf.AddRGBPoint(300, 1.00, 0.95, 0.95)

        propriedades = self.volume_ator.GetProperty()
        propriedades.SetScalarOpacity(self._opacity_tf)
        propriedades.SetColor(self._color_tf)
        propriedades.ShadeOn()
        propriedades.SetAmbient(0.20)
        propriedades.SetDiffuse(0.85)
        propriedades.SetSpecular(0.6)
        propriedades.SetSpecularPower(50.0)
        self._opacity_tf.Modified()
        self._color_tf.Modified()
        propriedades.Modified()

        if self.renderizador and self.renderizador.GetRenderWindow():
            self.renderizador.GetRenderWindow().Render()

    def aplicar_preset_angio(self) -> None:
        if not self.volume_ator:
            return

        self._opacity_tf.RemoveAllPoints()
        self._opacity_tf.AddPoint(-1024, 0.0)
        self._opacity_tf.AddPoint(120, 0.0)
        self._opacity_tf.AddPoint(150, 0.2)
        self._opacity_tf.AddPoint(200, 0.8)
        self._opacity_tf.AddPoint(400, 1.0)

        self._color_tf.RemoveAllPoints()
        self._color_tf.AddRGBPoint(120, 0.5, 0.0, 0.0)
        self._color_tf.AddRGBPoint(200, 1.0, 0.3, 0.0)
        self._color_tf.AddRGBPoint(400, 1.0, 0.9, 0.5)

        propriedades = self.volume_ator.GetProperty()
        propriedades.SetScalarOpacity(self._opacity_tf)
        propriedades.SetColor(self._color_tf)
        propriedades.ShadeOn()
        propriedades.SetAmbient(0.20)
        propriedades.SetDiffuse(0.85)
        propriedades.SetSpecular(0.6)
        propriedades.SetSpecularPower(50.0)
        self._opacity_tf.Modified()
        self._color_tf.Modified()
        propriedades.Modified()

        if self.renderizador and self.renderizador.GetRenderWindow():
            self.renderizador.GetRenderWindow().Render()

    def atualizar_transfer_functions(
        self,
        ww: float,
        wl: float,
        is_mr: bool = False,
        render: bool = True,
    ) -> None:
        """
        Atualiza as Transfer Functions de opacidade e cor **in-place** (sem alocar novos
        objetos `vtkPiecewiseFunction`/`vtkColorTransferFunction` a cada pixel de arraste).
        """
        if not self.volume_ator:
            return

        self.ww_3d = ww
        self.wl_3d = wl

        min_val = wl - ww / 2.0
        max_val = wl + ww / 2.0
        if max_val <= min_val:
            max_val = min_val + 1.0

        self._opacity_tf.RemoveAllPoints()
        self._color_tf.RemoveAllPoints()

        if is_mr:
            low = min_val + 0.05 * ww
            mid = min_val + 0.40 * ww
            high = min_val + 0.85 * ww

            self._opacity_tf.AddPoint(min_val, 0.00)
            self._opacity_tf.AddPoint(low, 0.00)
            self._opacity_tf.AddPoint(mid, 0.08)
            self._opacity_tf.AddPoint(high, 0.35)
            self._opacity_tf.AddPoint(max_val, 0.55)

            self._color_tf.AddRGBPoint(min_val, 0.00, 0.00, 0.00)
            self._color_tf.AddRGBPoint(low, 0.05, 0.05, 0.05)
            self._color_tf.AddRGBPoint(mid, 0.50, 0.50, 0.50)
            self._color_tf.AddRGBPoint(high, 0.85, 0.85, 0.85)
            self._color_tf.AddRGBPoint(max_val, 1.00, 1.00, 1.00)
        else:
            self._opacity_tf.AddPoint(min_val - 100, 0.00)
            self._opacity_tf.AddPoint(min_val, 0.00)
            self._opacity_tf.AddPoint(min_val + 0.2 * ww, 0.15)
            self._opacity_tf.AddPoint(min_val + 0.5 * ww, 0.50)
            self._opacity_tf.AddPoint(max_val, 0.85)

            self._color_tf.AddRGBPoint(min_val - 100, 0.0, 0.0, 0.0)
            self._color_tf.AddRGBPoint(min_val, 0.45, 0.25, 0.25)
            self._color_tf.AddRGBPoint(min_val + 0.2 * ww, 0.85, 0.65, 0.55)
            self._color_tf.AddRGBPoint(min_val + 0.5 * ww, 0.95, 0.90, 0.80)
            self._color_tf.AddRGBPoint(max_val, 1.0, 1.0, 1.0)

        propriedades = self.volume_ator.GetProperty()
        self._opacity_tf.Modified()
        self._color_tf.Modified()
        propriedades.Modified()

        if render and self.renderizador and self.renderizador.GetRenderWindow():
            self.renderizador.GetRenderWindow().Render()

    def atualizar_metadados_hud(self, texto: str) -> None:
        if self.meta_actor:
            self.meta_actor.SetInput(texto)
            if self.renderizador and self.renderizador.GetRenderWindow():
                self.renderizador.GetRenderWindow().Render()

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
        if self.renderizador and self.renderizador.GetRenderWindow():
            self.renderizador.GetRenderWindow().Render()

    def resetar_camera(self) -> None:
        if self.renderizador:
            self.renderizador.ResetCamera()
            if self.renderizador.GetRenderWindow():
                self.renderizador.GetRenderWindow().Render()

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
                    if cam:
                        cam.SetFocalPoint(cx, cy, cz)
            except RuntimeError:
                pass
