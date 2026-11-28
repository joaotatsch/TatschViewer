# -*- coding: utf-8 -*-
"""
Bootstrap explícito das object factories do VTK 9.6 (Windows / OpenGL2).

Substitui `import vtk` / `vtkmodules.all` (que carregam 150+ módulos não utilizados e
~160 MB extras no bundle) pelos módulos exatos de object factory exigidos em runtime:
- `vtkRenderingOpenGL2` (renderers, mappers 2D/3D, shaders OpenGL2)
- `vtkRenderingVolumeOpenGL2` (GPU ray-casting + vtkSmartVolumeMapper)
- `vtkRenderingFreeType` (fontes para HUD 4 cantos, bússola RAS e medições)
- `vtkInteractionStyle` (vtkInteractorStyleImage / TrackballCamera)
- `vtkRenderingUI` (vtkWin32RenderWindowInteractor no VTK 9.3+)
"""
from __future__ import annotations

import logging
from typing import Tuple

logger = logging.getLogger(__name__)

_BOOTSTRAPPED: bool = False

REQUIRED_VTK_FACTORY_MODULES: Tuple[str, ...] = (
    "vtkmodules.vtkRenderingOpenGL2",
    "vtkmodules.vtkRenderingVolumeOpenGL2",
    "vtkmodules.vtkRenderingFreeType",
    "vtkmodules.vtkInteractionStyle",
    "vtkmodules.vtkRenderingUI",
)


def bootstrap_vtk_factories() -> Tuple[str, ...]:
    """
    Registra de forma idempotente todas as object factories OpenGL2/UI/FreeType do VTK.
    Deve ser chamado no startup (antes da criação de qualquer `QVTKRenderWindowInteractor`).
    """
    global _BOOTSTRAPPED
    if _BOOTSTRAPPED:
        return REQUIRED_VTK_FACTORY_MODULES

    # Imports explícitos garantem registro das C++ object factories e visibilidade ao PyInstaller
    import vtkmodules.vtkInteractionStyle  # noqa: F401
    import vtkmodules.vtkRenderingFreeType  # noqa: F401
    import vtkmodules.vtkRenderingOpenGL2  # noqa: F401
    import vtkmodules.vtkRenderingUI  # noqa: F401
    import vtkmodules.vtkRenderingVolumeOpenGL2  # noqa: F401

    _BOOTSTRAPPED = True
    logger.debug("VTK object factories registradas (%d módulos).", len(REQUIRED_VTK_FACTORY_MODULES))
    return REQUIRED_VTK_FACTORY_MODULES


def is_vtk_bootstrapped() -> bool:
    return _BOOTSTRAPPED
