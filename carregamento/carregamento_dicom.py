# -*- coding: utf-8 -*-
"""
Facade do Carregador DICOM 1-Pass Zero-Copy (`CarregadorDicom`).
Orquestra `carregamento.cache_raw`, `carregamento.dedup_4d`, `carregamento.decodificador_pixels`
e `carregamento.auditoria_fase` preservando 100% da interface pública e re-exports.
"""
from __future__ import annotations

import os
import time
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from carregamento.auditoria_fase import verificar_integridade_fase  # noqa: F401 (re-export)
from carregamento.cache_raw import (
    caminho_cache_raw,
    carregar_cache_raw_disco,
    hidratar_hud_em_ram,
    salvar_cache_raw_async,
)
from carregamento.decodificador_pixels import (
    carregar_arquivo_unico_ou_multiframe,
    converter_fatia_para_int16 as _converter_fatia_para_int16,
    decodificar_fatia_1pass,
    decodificar_pilha_1pass,
    extrair_geometria_pydicom,
    extrair_propriedades_pydicom,
    isolar_subgrupo_volumetrico,
    normalizar_volume_dtype,
)
from carregamento.dedup_4d import (
    MriSequenceClassifier,  # noqa: F401 (re-export)
    aplicar_auto_window_mr_serie,
    classificar_magnitude as _classificar_magnitude,  # noqa: F401 (re-export)
    deduplicar_fatias_4d,
)
from core.utils_profiling import log_stage_timing, profiler_time
from core.volume_bridge import VolumeBundle, VolumeGeometry


class CarregadorDicom:
    def __init__(self) -> None:
        self._last_used_compressed_fallback: bool = False
        self._last_reused_scan_index: bool = False
        self._buffer_keep_alive: Any = None

    @staticmethod
    def _caminho_cache_raw(arquivos_limpos: List[str], series_id: str = "") -> str:
        return caminho_cache_raw(arquivos_limpos, series_id)

    @staticmethod
    def _hidratar_hud_em_ram(caminho_primeiro_arquivo: str, propriedades: Dict[str, Any]) -> Dict[str, Any]:
        return hidratar_hud_em_ram(caminho_primeiro_arquivo, propriedades)

    @staticmethod
    def _extrair_geometria_pydicom(ds: Any) -> Tuple[List[float], List[float], Tuple[float, ...]]:
        return extrair_geometria_pydicom(ds)

    @staticmethod
    def _extrair_propriedades_pydicom(ds: Any) -> Dict[str, Any]:
        return extrair_propriedades_pydicom(ds)

    @staticmethod
    def _isolar_subgrupo_volumetrico(
        resultados_fatias: List[Tuple[str, Optional[np.ndarray]]]
    ) -> Tuple[List[str], List[np.ndarray]]:
        return isolar_subgrupo_volumetrico(resultados_fatias)

    def _decodificar_fatia_1pass(self, caminho: str) -> Tuple[Optional[np.ndarray], bool]:
        return decodificar_fatia_1pass(caminho)

    def salvar_cache_raw(
        self,
        np_array: Any,
        spacing: Any,
        origin_vtk: Any,
        direction: Any,
        propriedades: Dict[str, Any],
        prefixo: str,
        origin_lps: Optional[Any] = None,
    ) -> None:
        salvar_cache_raw_async(
            np_array, spacing, origin_vtk, direction, propriedades, prefixo, origin_lps=origin_lps
        )

    def carregar_cache_raw(self, prefixo: str) -> Optional[Tuple[Any, Any, Dict[str, Any]]]:
        res = carregar_cache_raw_disco(prefixo)
        if res is not None:
            self._buffer_keep_alive = res[1]
        return res

    @profiler_time
    def carregar_serie(
        self,
        diretorio_ou_arquivos: List[str],
        series_id: str = "",
        ignorar_cache: bool = False,
        slice_index: Optional[Dict[str, Dict[str, Any]]] = None,
    ) -> Tuple[Any, Any, Any, Dict[str, Any]]:
        """Carrega uma série DICOM em 1 passagem (buffer pré-alocado + zero cópia VTK + SimpleITK lazy)."""
        if not isinstance(diretorio_ou_arquivos, list) or not diretorio_ou_arquivos:
            raise ValueError("Passe uma lista não-vazia de arquivos DICOM.")

        self._last_used_compressed_fallback = False
        self._last_reused_scan_index = False

        prefixo = self._caminho_cache_raw(diretorio_ou_arquivos, series_id)
        if not ignorar_cache:
            cache = self.carregar_cache_raw(prefixo)
            if cache is not None:
                _vtk_cached, np_array, meta = cache
                orig_lps = meta.get("origin_lps")
                if orig_lps and len(orig_lps) >= 3:
                    geom = VolumeGeometry.create(
                        spacing=meta["spacing"],
                        origin_lps=orig_lps,
                        direction_lps=meta.get("direction", ()),
                    )
                else:
                    geom = VolumeGeometry.from_vtk_origin(
                        spacing=meta["spacing"],
                        origin_vtk=meta.get("origin", [0.0, 0.0, 0.0]),
                        direction_lps=meta.get("direction", ()),
                    )
                props_hidratadas = self._hidratar_hud_em_ram(
                    diretorio_ou_arquivos[0], meta.get("propriedades", {})
                )
                props_hidratadas.setdefault("ScalarDtype", str(np_array.dtype))
                bundle_cache = VolumeBundle(
                    series_key=series_id or os.path.basename(prefixo),
                    series_uid=str(props_hidratadas.get("SeriesInstanceUID", "")),
                    np_array=np_array,
                    geometry=geom,
                    metadata=props_hidratadas,
                )
                return bundle_cache.vtk_image, bundle_cache, bundle_cache.np_array, props_hidratadas

        t_dedup = time.perf_counter()
        arquivos_limpos, z_pos_por_arquivo, reused = deduplicar_fatias_4d(
            diretorio_ou_arquivos, slice_index=slice_index
        )
        self._last_reused_scan_index = reused
        log_stage_timing(
            "dedup_4d",
            (time.perf_counter() - t_dedup) * 1000.0,
            f"reused_index={reused}, {len(arquivos_limpos)} slices",
        )

        import pydicom

        t_decode = time.perf_counter()
        ds_ref = pydicom.dcmread(arquivos_limpos[0], stop_before_pixels=True, force=True)
        propriedades = extrair_propriedades_pydicom(ds_ref)
        is_mr = propriedades.get("Modality", "") == "MR"

        if len(arquivos_limpos) == 1:
            np_array, spacing, origin, direction, used_fb = carregar_arquivo_unico_ou_multiframe(arquivos_limpos[0])
            self._last_used_compressed_fallback = used_fb
            np_array = normalizar_volume_dtype(np_array, is_mr=is_mr, ds_ref=ds_ref)
        else:
            np_array, spacing, origin, direction, arquivos_limpos, used_fb = decodificar_pilha_1pass(
                arquivos_limpos, ds_ref, is_mr, z_pos_por_arquivo
            )
            self._last_used_compressed_fallback = used_fb

        if len(spacing) < 3:
            spacing.extend([1.0] * (3 - len(spacing)))
        if not np_array.flags["C_CONTIGUOUS"]:
            np_array = np.ascontiguousarray(np_array)
        self._buffer_keep_alive = np_array
        propriedades["ScalarDtype"] = str(np_array.dtype)
        log_stage_timing(
            "decode_pixels",
            (time.perf_counter() - t_decode) * 1000.0,
            f"shape={tuple(np_array.shape)}, dtype={np_array.dtype}, compressed_fb={self._last_used_compressed_fallback}",
        )

        t_win = time.perf_counter()
        aplicar_auto_window_mr_serie(np_array, propriedades)
        log_stage_timing(
            "windowing",
            (time.perf_counter() - t_win) * 1000.0,
            f"modality={propriedades.get('Modality', '')}",
        )

        t_vtk = time.perf_counter()
        geom = VolumeGeometry.create(spacing=spacing, origin_lps=origin, direction_lps=direction)
        bundle = VolumeBundle(
            series_key=series_id or os.path.basename(prefixo),
            series_uid=str(propriedades.get("SeriesInstanceUID", "")),
            np_array=np_array,
            geometry=geom,
            metadata=propriedades,
        )
        vtk_img = bundle.vtk_image
        log_stage_timing(
            "vtk_upload",
            (time.perf_counter() - t_vtk) * 1000.0,
            f"dims={vtk_img.GetDimensions()}",
        )

        self.salvar_cache_raw(
            np_array,
            geom.spacing,
            geom.to_vtk_origin_ras(),
            geom.direction_lps,
            propriedades,
            prefixo,
            origin_lps=geom.origin_lps,
        )

        return vtk_img, bundle, bundle.np_array, propriedades
