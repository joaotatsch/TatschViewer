# -*- coding: utf-8 -*-
"""
Auditoria rápida de densidade HU central e integridade de fase DICOM.
Centraliza inspeção de escalares VTK/NumPy fora da camada `controladores/`.
"""
from __future__ import annotations

import logging
from typing import Any, Optional

import numpy as np
from vtkmodules.util import numpy_support

logger = logging.getLogger(__name__)


def calcular_densidade_central_hu(vtk_image: Any, raio: int = 5) -> Optional[float]:
    """Calcula a média HU em uma região cúbica central `(2*raio+1)^3` do `vtkImageData`."""
    try:
        scalars = vtk_image.GetPointData().GetScalars()
        if scalars is None:
            return None
        np_arr = numpy_support.vtk_to_numpy(scalars)
        dims = vtk_image.GetDimensions()
        np_vol = np_arr.reshape((dims[2], dims[1], dims[0]))

        cz, cy, cx = dims[2] // 2, dims[1] // 2, dims[0] // 2
        sample = np_vol[
            max(0, cz - raio) : min(dims[2], cz + raio + 1),
            max(0, cy - raio) : min(dims[1], cy + raio + 1),
            max(0, cx - raio) : min(dims[0], cx + raio + 1),
        ]
        if sample.size == 0:
            return None
        return float(np.mean(sample))
    except Exception as exc:
        logger.debug("Erro ao calcular densidade central HU: %s", exc)
        return None


def verificar_integridade_fase(vtk_image: Any, nome_fase_esperada: str, series_id: str) -> Optional[str]:
    """
    Audita a média de Unidades Hounsfield (HU) no centro do volume para detectar
    inconsistências graves (ex: contraste/metal extremo ou ar puro em série marcada como Pré-Contraste).
    """
    media_hu = calcular_densidade_central_hu(vtk_image, raio=10)
    if media_hu is None:
        return None

    if nome_fase_esperada == "Pré-Contraste":
        if media_hu > 250.0:
            return (
                f"ALERTA CLÍNICO: A série '{series_id}' identificada como Pré-Contraste apresenta "
                f"densidade média atipicamente alta no centro ({media_hu:.1f} HU). "
                f"Verifique se esta não é na verdade uma fase contrastada ou arterial."
            )
        if media_hu < -900.0:
            return (
                f"ALERTA DE VOLUME: A série '{series_id}' apresenta densidade média de ar puro "
                f"({media_hu:.1f} HU) no centro. Possível falha de reconstrução ou exame vazio."
            )

    return None
