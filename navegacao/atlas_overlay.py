# -*- coding: utf-8 -*-
"""
Renderizador VTK 2D (MPR) e 3D do overlay colorido do Atlas Educativo (`navegacao/atlas_overlay.py`).

Características:
- Zero reamostragem do volume do paciente: posiciona a máscara `uint8` `91×109×91` (~0,9 MB)
  diretamente no espaço RAS do paciente via `SetOrigin` e `SetSpacing`.
- Compartilha o mesmo objeto `vtkPlane` de `Navegador2D.planos` em cada plano MPR,
  acompanhando rolagem de fatias, zoom, pan e reslice oblíquo a 60 FPS sem custo de CPU.
- Interpolação `Nearest` + `vtkLookupTable` RGBA (rótulo 0 transparente; rótulo selecionado
  com destaque luminoso).
- Suporte opcional a overlay 3D translúcido e picking 3D (`pick_world_3d`).
"""
from __future__ import annotations

import logging
from typing import Any, Dict, Optional, Tuple

import numpy as np
from vtkmodules.util import numpy_support
from vtkmodules.vtkCommonCore import VTK_UNSIGNED_CHAR, vtkLookupTable
from vtkmodules.vtkCommonDataModel import vtkImageData, vtkPiecewiseFunction
from vtkmodules.vtkRenderingCore import (
    vtkCellPicker,
    vtkColorTransferFunction,
    vtkImageSlice,
    vtkVolume,
    vtkVolumeProperty,
)
from vtkmodules.vtkRenderingImage import vtkImageResliceMapper, vtkImageStack
from vtkmodules.vtkRenderingVolumeOpenGL2 import vtkSmartVolumeMapper

from core.atlas_catalog import color_lut_for_layer
from core.atlas_engine import AtlasRegistration

logger = logging.getLogger(__name__)


def pick_world_3d(
    interactor: Any,
    x_vtk: float,
    y_vtk: float,
    fallback_bounds: Optional[Tuple[float, float, float, float, float, float]] = None,
) -> Optional[Tuple[float, float, float]]:
    """Resolve clique 3D para coordenadas mundo RAS via `vtkCellPicker` (com fallback seguro)."""
    try:
        rw = interactor.GetRenderWindow() if interactor is not None else None
        renderer = rw.GetRenderers().GetFirstRenderer() if rw is not None else None
        if renderer is None:
            return None
        picker = vtkCellPicker()
        picker.SetTolerance(0.01)
        if picker.Pick(float(x_vtk), float(y_vtk), 0.0, renderer):
            pos = picker.GetPickPosition()
            return (float(pos[0]), float(pos[1]), float(pos[2]))
        if fallback_bounds is not None:
            # Interseção analítica do raio da câmera com o plano focal no centro do volume 3D
            cx = 0.5 * (fallback_bounds[0] + fallback_bounds[1])
            cy = 0.5 * (fallback_bounds[2] + fallback_bounds[3])
            cz = 0.5 * (fallback_bounds[4] + fallback_bounds[5])
            cam = renderer.GetActiveCamera()
            if cam is not None:
                from navegacao.hit_test_2d import display_to_plane_world

                cpos = cam.GetPosition()
                cfoc = cam.GetFocalPoint()
                normal = (cfoc[0] - cpos[0], cfoc[1] - cpos[1], cfoc[2] - cpos[2])
                return display_to_plane_world(renderer, x_vtk, y_vtk, (cx, cy, cz), normal)
    except Exception as exc:
        logger.debug("Picking 3D do Atlas falhou silenciosamente: %s", exc)
    return None


class AtlasOverlayRenderer:
    """Gerencia atores VTK 2D (MPR) e 3D do overlay do Atlas Educativo com ciclo de vida limpo."""

    def __init__(self) -> None:
        self._vtk_mask: Optional[vtkImageData] = None
        self._np_keepalive: Optional[np.ndarray] = None
        self._lut: vtkLookupTable = vtkLookupTable()
        self._mappers_2d: Dict[str, Any] = {}
        self._atores_2d: Dict[str, Any] = {}
        self._renderers_2d: Dict[str, Any] = {}
        self._stacks_2d: Dict[str, Any] = {}
        self._base_atores_2d: Dict[str, Any] = {}
        self._volume_3d: Any = None
        self._renderer_3d: Any = None
        self._opacity: float = 0.42
        self._layer_id: str = "neuro_penfield"
        self._selected_label: Optional[int] = None
        self._base_origin_ras: Optional[Tuple[float, float, float]] = None

    def _atualizar_lut(self) -> None:
        cores = color_lut_for_layer(self._layer_id)
        self._lut.SetNumberOfTableValues(256)
        self._lut.SetRange(0.0, 255.0)
        self._lut.SetTableValue(0, 0.0, 0.0, 0.0, 0.0)
        base_alpha = max(0.0, min(0.90, float(self._opacity)))
        for idx in range(1, 256):
            rgb = cores.get(idx)
            if rgb is None:
                self._lut.SetTableValue(idx, 0.0, 0.0, 0.0, 0.0)
                continue
            r, g, b = rgb[0] / 255.0, rgb[1] / 255.0, rgb[2] / 255.0
            if self._selected_label is None:
                alpha = base_alpha
            elif idx == self._selected_label:
                alpha = min(0.90, max(0.55, base_alpha + 0.30))
            else:
                alpha = base_alpha * 0.35
            self._lut.SetTableValue(idx, r, g, b, alpha)
        self._lut.Build()
        self._lut.Modified()
        for ator in self._atores_2d.values():
            try:
                ator.GetProperty().Modified()
                ator.Modified()
            except Exception:
                pass

    def _construir_vtk_mask(
        self,
        mask_uint8: np.ndarray,
        reg: AtlasRegistration,
        *,
        patient_geometry: Optional[Any] = None,
        manual_offsets_ras: Tuple[float, float, float] = (0.0, 0.0, 0.0),
    ) -> vtkImageData:
        arr = np.ascontiguousarray(mask_uint8, dtype=np.uint8)
        nz, ny, nx = arr.shape
        vtk_arr = numpy_support.numpy_to_vtk(arr.ravel(order="C"), deep=False, array_type=VTK_UNSIGNED_CHAR)
        img = vtkImageData()
        img.SetDimensions(nx, ny, nz)
        if patient_geometry is not None and hasattr(patient_geometry, "to_vtk_origin_ras"):
            base_ox, base_oy, base_oz = patient_geometry.to_vtk_origin_ras()
            self._base_origin_ras = (float(base_ox), float(base_oy), float(base_oz))
            img.SetOrigin(
                base_ox + float(manual_offsets_ras[0]),
                base_oy + float(manual_offsets_ras[1]),
                base_oz + float(manual_offsets_ras[2]),
            )
            img.SetSpacing(*patient_geometry.spacing)
            img.SetDirectionMatrix(patient_geometry.to_vtk_direction_matrix())
        else:
            origin, spacing = reg.overlay_origin_and_spacing_ras()
            self._base_origin_ras = (float(origin[0]), float(origin[1]), float(origin[2]))
            img.SetOrigin(*origin)
            img.SetSpacing(*spacing)
        img.GetPointData().SetScalars(vtk_arr)
        img.ComputeBounds()
        setattr(img, "_np_ref", arr)
        self._np_keepalive = arr
        self._vtk_mask = img
        return img

    def atualizar_deslocamento_manual(self, offset_rl_mm: float, offset_ap_mm: float, offset_si_mm: float) -> bool:
        """Desloca o volume de máscara já projetado sem reamostrar (`< 1 ms`)."""
        if self._vtk_mask is None or self._base_origin_ras is None:
            return False
        bx, by, bz = self._base_origin_ras
        self._vtk_mask.SetOrigin(bx + float(offset_rl_mm), by + float(offset_ap_mm), bz + float(offset_si_mm))
        self._vtk_mask.ComputeBounds()
        self._vtk_mask.Modified()
        for mapper in self._mappers_2d.values():
            mapper.Modified()
        if self._volume_3d is not None and self._volume_3d.GetMapper() is not None:
            self._volume_3d.GetMapper().Modified()
        return True

    def atualizar_dados(
        self,
        mask_uint8: np.ndarray,
        reg: AtlasRegistration,
        layer_id: str,
        *,
        opacity: Optional[float] = None,
        selected_label: Optional[int] = None,
        patient_geometry: Optional[Any] = None,
        manual_offsets_ras: Tuple[float, float, float] = (0.0, 0.0, 0.0),
    ) -> None:
        self._layer_id = layer_id
        if opacity is not None:
            self._opacity = max(0.0, min(0.90, float(opacity)))
        self._selected_label = selected_label
        img = self._construir_vtk_mask(
            mask_uint8,
            reg,
            patient_geometry=patient_geometry,
            manual_offsets_ras=manual_offsets_ras,
        )
        self._atualizar_lut()
        for mapper in self._mappers_2d.values():
            mapper.SetInputData(img)
            mapper.Modified()
        if self._volume_3d is not None:
            m3d = self._volume_3d.GetMapper()
            if m3d is not None:
                m3d.SetInputData(img)
                m3d.Modified()
            self._atualizar_tf_3d()

    def atualizar_aparencia(self, *, opacity: Optional[float] = None, selected_label: Optional[int] = None, atualizar_selecao: bool = False) -> None:
        if opacity is not None:
            self._opacity = max(0.0, min(0.90, float(opacity)))
        if atualizar_selecao:
            self._selected_label = selected_label
        self._atualizar_lut()
        if self._volume_3d is not None:
            self._atualizar_tf_3d()

    def instalar_em_navegador_2d(self, navegador_2d: Any) -> None:
        self.remover_2d()
        if self._vtk_mask is None or navegador_2d is None:
            return
        atores_base = getattr(navegador_2d, "atores", {}) or {}
        for visao, renderer in getattr(navegador_2d, "renderers_2d", {}).items():
            plane = getattr(navegador_2d, "planos", {}).get(visao)
            if renderer is None or plane is None:
                continue
            mapper = vtkImageResliceMapper()
            mapper.SetInputData(self._vtk_mask)
            mapper.SetSlicePlane(plane)
            if hasattr(mapper, "BorderOn"):
                mapper.BorderOn()
            if hasattr(mapper, "BackgroundOff"):
                mapper.BackgroundOff()
            ator = vtkImageSlice()
            ator.SetMapper(mapper)
            prop = ator.GetProperty()
            prop.SetLookupTable(self._lut)
            prop.SetUseLookupTableScalarRange(True)
            prop.SetInterpolationTypeToNearest()
            prop.SetLayerNumber(1)
            if hasattr(prop, "SetBacking"):
                prop.SetBacking(False)
            ator.SetPickable(False)

            base_ator = atores_base.get(visao)
            if base_ator is not None and renderer.HasViewProp(base_ator):
                base_ator.GetProperty().SetLayerNumber(0)
                stack = vtkImageStack()
                stack.AddImage(base_ator)
                stack.AddImage(ator)
                stack.SetActiveLayer(0)
                renderer.RemoveViewProp(base_ator)
                renderer.AddViewProp(stack)
                self._stacks_2d[visao] = stack
                self._base_atores_2d[visao] = base_ator
            else:
                ator.ForceTranslucentOn()
                renderer.AddViewProp(ator)
            try:
                renderer.ResetCameraClippingRange()
            except Exception:
                pass
            self._mappers_2d[visao] = mapper
            self._atores_2d[visao] = ator
            self._renderers_2d[visao] = renderer

    def _atualizar_tf_3d(self) -> None:
        if self._volume_3d is None:
            return
        cores = color_lut_for_layer(self._layer_id)
        ctf = vtkColorTransferFunction()
        otf = vtkPiecewiseFunction()
        ctf.AddRGBPoint(0.0, 0.0, 0.0, 0.0)
        otf.AddPoint(0.0, 0.0)
        otf.AddPoint(0.5, 0.0)
        base_a = max(0.0, min(0.28, self._opacity * 0.32))
        for idx in sorted(cores.keys()):
            r, g, b = (c / 255.0 for c in cores[idx])
            ctf.AddRGBPoint(float(idx) - 0.4, r, g, b)
            ctf.AddRGBPoint(float(idx), r, g, b)
            ctf.AddRGBPoint(float(idx) + 0.4, r, g, b)
            if self._selected_label is None:
                a = base_a
            elif idx == self._selected_label:
                a = min(0.45, max(0.22, self._opacity * 0.55))
            else:
                a = base_a * 0.15
            otf.AddPoint(float(idx) - 0.4, 0.0)
            otf.AddPoint(float(idx), a)
            otf.AddPoint(float(idx) + 0.4, 0.0)
        prop = self._volume_3d.GetProperty()
        prop.SetColor(ctf)
        prop.SetScalarOpacity(otf)

    def instalar_em_navegador_3d(self, navegador_3d: Any) -> None:
        self.remover_3d()
        if self._vtk_mask is None or navegador_3d is None or not navegador_3d.is_configurado():
            return
        renderer_3d = getattr(navegador_3d, "renderizador", None)
        if renderer_3d is None:
            return
        try:
            mapper_3d = vtkSmartVolumeMapper()
            mapper_3d.SetInputData(self._vtk_mask)
            prop_3d = vtkVolumeProperty()
            prop_3d.ShadeOff()
            prop_3d.SetInterpolationTypeToNearest()
            vol_3d = vtkVolume()
            vol_3d.SetMapper(mapper_3d)
            vol_3d.SetProperty(prop_3d)
            vol_3d.SetPickable(False)
            self._volume_3d = vol_3d
            self._renderer_3d = renderer_3d
            self._atualizar_tf_3d()
            renderer_3d.AddViewProp(vol_3d)
        except Exception as exc:
            logger.debug("Overlay 3D do Atlas ignorado: %s", exc)
            self._volume_3d = None
            self._renderer_3d = None

    def remover_2d(self) -> None:
        for visao, ator in list(self._atores_2d.items()):
            rnd = self._renderers_2d.get(visao)
            stack = self._stacks_2d.get(visao)
            base_ator = self._base_atores_2d.get(visao)
            if stack is not None:
                try:
                    stack.RemoveImage(ator)
                    if base_ator is not None:
                        stack.RemoveImage(base_ator)
                    if rnd is not None:
                        rnd.RemoveViewProp(stack)
                        if base_ator is not None and not rnd.HasViewProp(base_ator):
                            rnd.AddViewProp(base_ator)
                except Exception:
                    pass
            elif rnd is not None:
                try:
                    rnd.RemoveViewProp(ator)
                except Exception:
                    pass
        self._mappers_2d.clear()
        self._atores_2d.clear()
        self._renderers_2d.clear()
        self._stacks_2d.clear()
        self._base_atores_2d.clear()

    def remover_3d(self) -> None:
        if self._volume_3d is not None and self._renderer_3d is not None:
            try:
                self._renderer_3d.RemoveViewProp(self._volume_3d)
            except Exception:
                pass
        self._volume_3d = None
        self._renderer_3d = None

    def desinstalar(self) -> None:
        self.remover_2d()
        self.remover_3d()
        self._vtk_mask = None
        self._np_keepalive = None
