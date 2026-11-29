# -*- coding: utf-8 -*-
"""
Facade do Carregador DICOM 1-Pass Zero-Copy (`CarregadorDicom`).
Orquestra `carregamento.cache_raw`, `carregamento.dedup_4d`, `carregamento.decodificador_pixels`
e `carregamento.auditoria_fase` com telemetria ponta a ponta (`LoadProfiler`).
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
    aplicar_auto_window_mr_serie,  # noqa: F401 (re-export)
    classificar_magnitude as _classificar_magnitude,  # noqa: F401 (re-export)
    deduplicar_fatias_4d,
)
from core.auto_windowing import aplicar_auto_windowing_serie
from core.load_profiler import get_load_profiler, transfer_syntax_label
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
        trace_id: Optional[str] = None,
        is_prefetch: bool = False,
    ) -> Tuple[Any, Any, Any, Dict[str, Any]]:
        """Carrega uma série DICOM em 1 passagem (buffer pré-alocado + zero cópia VTK + SimpleITK lazy)."""
        if not isinstance(diretorio_ou_arquivos, list) or not diretorio_ou_arquivos:
            raise ValueError("Passe uma lista não-vazia de arquivos DICOM.")

        self._last_used_compressed_fallback = False
        self._last_reused_scan_index = False

        profiler = get_load_profiler()
        owns_trace = (trace_id is None) and (not is_prefetch)
        tid = profiler.begin_series_load(series_id or "serie") if owns_trace else (trace_id or "")

        prefixo = self._caminho_cache_raw(diretorio_ou_arquivos, series_id)
        t_cache = time.perf_counter()
        if not ignorar_cache:
            cache = self.carregar_cache_raw(prefixo)
            if cache is not None:
                cache_ms = (time.perf_counter() - t_cache) * 1000.0
                _vtk_cached, np_array, meta = cache
                t_bridge = time.perf_counter()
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
                if (
                    "WindowWidth" not in props_hidratadas
                    or "WindowCenter" not in props_hidratadas
                    or not props_hidratadas.get("AutoWindowSource")
                ):
                    aplicar_auto_windowing_serie(np_array, props_hidratadas)
                bundle_cache = VolumeBundle(
                    series_key=series_id or os.path.basename(prefixo),
                    series_uid=str(props_hidratadas.get("SeriesInstanceUID", "")),
                    np_array=np_array,
                    geometry=geom,
                    metadata=props_hidratadas,
                )
                vtk_img_cache = bundle_cache.vtk_image
                bridge_ms = (time.perf_counter() - t_bridge) * 1000.0

                nbytes = int(np_array.nbytes)
                mb_s = (nbytes / (1024.0 * 1024.0)) / max(1e-6, cache_ms / 1000.0)
                shape_t = tuple(int(x) for x in np_array.shape)
                n_sl = int(shape_t[0]) if shape_t else 1
                profiler.record_series_stage(
                    tid,
                    "cache_lookup",
                    cache_ms,
                    f"session disk cache hit (cache_raw, {mb_s:.1f} MB/s)",
                    cache_status="disk_cache_hit",
                    modality=str(props_hidratadas.get("Modality", "") or ""),
                )
                profiler.record_series_stage(
                    tid,
                    "pixel_decode",
                    0.0,
                    f"path=cache_raw | {n_sl} fatias | {np_array.dtype}",
                    decode_path="cache_raw",
                    transfer_syntax_name="Session Disk Cache (.raw)",
                    num_slices=n_sl,
                    shape=shape_t,
                    dtype=str(np_array.dtype),
                    bytes_decoded=nbytes,
                    mb_per_sec=mb_s,
                )
                profiler.record_series_stage(
                    tid,
                    "volume_bridge_and_wl",
                    bridge_ms,
                    f"VolumeBundle + HUD RAM ({np_array.dtype})",
                )
                if owns_trace:
                    profiler.finish_series_load(tid, log_summary=True)
                return vtk_img_cache, bundle_cache, bundle_cache.np_array, props_hidratadas

        cache_miss_ms = (time.perf_counter() - t_cache) * 1000.0
        profiler.record_series_stage(
            tid,
            "cache_lookup",
            cache_miss_ms,
            "bypass (ignorar_cache)" if ignorar_cache else "cold load (miss)",
            cache_status="cold",
        )

        t_dedup = time.perf_counter()
        arquivos_limpos, z_pos_por_arquivo, reused = deduplicar_fatias_4d(
            diretorio_ou_arquivos, slice_index=slice_index
        )
        self._last_reused_scan_index = reused
        dedup_only_ms = (time.perf_counter() - t_dedup) * 1000.0
        log_stage_timing(
            "dedup_4d",
            dedup_only_ms,
            f"reused_index={reused}, {len(arquivos_limpos)} slices",
        )

        import pydicom

        ds_ref = pydicom.dcmread(arquivos_limpos[0], stop_before_pixels=True, force=True, defer_size="1 KB")
        ds_rep = ds_ref
        if len(arquivos_limpos) > 1:
            arq_central = arquivos_limpos[len(arquivos_limpos) // 2]
            try:
                ds_rep = pydicom.dcmread(arq_central, stop_before_pixels=True, force=True, defer_size="1 KB")
            except Exception:
                ds_rep = ds_ref
        propriedades = extrair_propriedades_pydicom(ds_ref)
        if ds_rep is not ds_ref:
            props_rep = extrair_propriedades_pydicom(ds_rep)
            for k_rep, v_rep in props_rep.items():
                if v_rep not in (None, "", []):
                    propriedades[k_rep] = v_rep
        is_mr = propriedades.get("Modality", "") == "MR"
        tsuid_raw = str(getattr(getattr(ds_ref, "file_meta", None), "TransferSyntaxUID", "") or "").strip()
        tsuid_label = transfer_syntax_label(tsuid_raw)
        dedup_meta_ms = (time.perf_counter() - t_dedup) * 1000.0
        profiler.record_series_stage(
            tid,
            "dedup_and_meta",
            dedup_meta_ms,
            f"reused_index={reused}, {len(arquivos_limpos)} fatias, {tsuid_label}",
            modality=str(propriedades.get("Modality", "") or ""),
            transfer_syntax_uid=tsuid_raw,
            transfer_syntax_name=tsuid_label,
        )

        t_decode = time.perf_counter()
        decode_stats: Dict[str, Any] = {}
        if len(arquivos_limpos) == 1:
            np_array, spacing, origin, direction, used_fb = carregar_arquivo_unico_ou_multiframe(
                arquivos_limpos[0], decode_stats=decode_stats
            )
            self._last_used_compressed_fallback = used_fb
            np_array = normalizar_volume_dtype(np_array, is_mr=is_mr, ds_ref=ds_ref)
        else:
            np_array, spacing, origin, direction, arquivos_limpos, used_fb = decodificar_pilha_1pass(
                arquivos_limpos,
                ds_ref,
                is_mr,
                z_pos_por_arquivo,
                decode_stats=decode_stats,
                is_prefetch=is_prefetch,
            )
            self._last_used_compressed_fallback = used_fb

        if len(spacing) < 3:
            spacing.extend([1.0] * (3 - len(spacing)))
        if not np_array.flags["C_CONTIGUOUS"]:
            np_array = np.ascontiguousarray(np_array)
        self._buffer_keep_alive = np_array
        propriedades["ScalarDtype"] = str(np_array.dtype)
        decode_ms = (time.perf_counter() - t_decode) * 1000.0

        decode_path = str(decode_stats.get("decode_path") or ("sitk_fallback" if used_fb else "fast_path_buffer"))
        nbytes_dec = int(np_array.nbytes)
        mb_per_sec = (nbytes_dec / (1024.0 * 1024.0)) / max(1e-6, decode_ms / 1000.0)
        shape_vol = tuple(int(x) for x in np_array.shape)
        n_slices_vol = int(shape_vol[0]) if shape_vol else 1
        log_stage_timing(
            "decode_pixels",
            decode_ms,
            f"path={decode_path}, shape={shape_vol}, dtype={np_array.dtype}, {mb_per_sec:.1f} MB/s",
        )
        profiler.record_series_stage(
            tid,
            "pixel_decode",
            decode_ms,
            f"path={decode_path} | {mb_per_sec:.1f} MB/s | {n_slices_vol} fatias | {np_array.dtype} | {tsuid_label}",
            decode_path=decode_path,
            transfer_syntax_uid=tsuid_raw,
            transfer_syntax_name=tsuid_label,
            num_slices=n_slices_vol,
            shape=shape_vol,
            dtype=str(np_array.dtype),
            bytes_decoded=nbytes_dec,
            mb_per_sec=mb_per_sec,
        )

        t_win = time.perf_counter()
        aplicar_auto_windowing_serie(np_array, propriedades)
        win_ms = (time.perf_counter() - t_win) * 1000.0
        log_stage_timing("windowing", win_ms, f"modality={propriedades.get('Modality', '')}, src={propriedades.get('AutoWindowSource', '')}")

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
        vtk_ms = (time.perf_counter() - t_vtk) * 1000.0
        log_stage_timing("vtk_upload", vtk_ms, f"dims={vtk_img.GetDimensions()}")

        profiler.record_series_stage(
            tid,
            "volume_bridge_and_wl",
            win_ms + vtk_ms,
            f"windowing={win_ms:.1f} ms + bridge={vtk_ms:.1f} ms ({propriedades.get('Modality', '') or 'N/A'})",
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

        if owns_trace:
            profiler.finish_series_load(tid, log_summary=True)

        return vtk_img, bundle, bundle.np_array, propriedades
