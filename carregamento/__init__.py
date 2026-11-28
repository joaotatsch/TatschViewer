# -*- coding: utf-8 -*-
"""
Módulo principal para coordenação de carregamento de arquivos DICOM (SimpleITK lazy).
"""
from __future__ import annotations

import logging
from typing import Any, Callable, Dict, List, Optional, Tuple

from .carregamento_dicom import CarregadorDicom
from .carregamento_pastas_dicom import CarregadorPastasDicom

logger = logging.getLogger(__name__)


class CoordenadorCarregamento:
    """Coordena o escaneamento de pastas e o carregamento 1-pass zero-copy de séries DICOM."""

    def __init__(self) -> None:
        self.carregador_dicom = CarregadorDicom()
        self.carregador_pastas = CarregadorPastasDicom()

    def escanear_diretorio(
        self,
        caminho_diretorio: str,
        progress_callback: Optional[Callable[[int, int], bool]] = None,
    ) -> List[Dict[str, Any]]:
        return self.carregador_pastas.escanear_pasta(caminho_diretorio, progress_callback)

    def carregar_serie(
        self,
        caminho_serie: List[str],
        series_id: str = "",
        ignorar_cache: bool = False,
        slice_index: Optional[Dict[str, Dict[str, Any]]] = None,
        trace_id: Optional[str] = None,
        is_prefetch: bool = False,
    ) -> Tuple[Any, Any, Any, Dict[str, Any]]:
        uid_solicitado = series_id.split("_")[0] if series_id else ""

        vtk_image, bundle_ou_sitk, np_array, propriedades = self.carregador_dicom.carregar_serie(
            caminho_serie,
            series_id,
            ignorar_cache,
            slice_index=slice_index,
            trace_id=trace_id,
            is_prefetch=is_prefetch,
        )

        uid_processado = propriedades.get("SeriesInstanceUID", "")
        if not ignorar_cache and uid_solicitado and uid_processado and uid_processado != uid_solicitado:
            logger.warning(
                "[FORCE-RELOAD] UID processado (%s) diverge do solicitado (%s). Forçando bypass do cache.",
                uid_processado,
                uid_solicitado,
            )
            vtk_image, bundle_ou_sitk, np_array, propriedades = self.carregador_dicom.carregar_serie(
                caminho_serie,
                series_id,
                ignorar_cache=True,
                slice_index=slice_index,
                trace_id=trace_id,
                is_prefetch=is_prefetch,
            )

        vtk_image.SeriesInstanceUID = propriedades.get("SeriesInstanceUID", "")
        vtk_image.requested_uid = series_id

        return vtk_image, bundle_ou_sitk, np_array, propriedades
