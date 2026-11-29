# -*- coding: utf-8 -*-
from __future__ import annotations

import concurrent.futures
import hashlib
import json
import logging
import os
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

import numpy as np
import pydicom
from pydicom.tag import Tag

from carregamento.fast_dicom_io import ler_meta_dicom_rapido
from carregamento.mr_series_split import (
    TAG_B_VALUE_STD,
    TAG_GE_B_VALUE,
    TAG_PHILIPS_B_VALUE,
    TAG_SIEMENS_B_VALUE,
    dividir_subseries_mr,
    extrair_b_value,
    extrair_echo_time,
    extrair_temporal_pos,
)
from core.load_profiler import get_load_profiler
from core.session_cache import get_session_index_dir
from core.utils_profiling import log_stage_timing, profiler_time

logger = logging.getLogger(__name__)

_MODALIDADES_2D_SINGLE_SLICE = frozenset({"CR", "DX", "MG", "XA", "RF", "DR"})
_INDEX_SCHEMA_VERSION = 3

# Pré-resolvido como `Tag` uma única vez para que `pydicom.dcmread(..., specific_tags=...)`
# pule cabeçalhos privados gigantes (ex.: Siemens CSA 0029,1010) via `seek()` em 1 passagem.
SCAN_SPECIFIC_TAGS: Tuple[Any, ...] = (
    Tag(0x0008, 0x0005),  # SpecificCharacterSet
    Tag(0x0008, 0x0008),  # ImageType
    Tag(0x0008, 0x0020),  # StudyDate
    Tag(0x0008, 0x0060),  # Modality
    Tag(0x0008, 0x1030),  # StudyDescription
    Tag(0x0008, 0x103E),  # SeriesDescription
    Tag(0x0018, 0x0050),  # SliceThickness
    Tag(0x0018, 0x0081),  # EchoTime
    Tag(0x0018, 0x0086),  # EchoNumbers
    Tag(0x0018, 0x0088),  # SpacingBetweenSlices
    Tag(0x0018, 0x1030),  # ProtocolName
    Tag(0x0018, 0x1210),  # ConvolutionKernel
    Tag(*TAG_B_VALUE_STD),      # (0018, 9087) DiffusionBValue
    Tag(*TAG_SIEMENS_B_VALUE),  # (0019, 100C) Siemens b-value
    Tag(0x0020, 0x000D),  # StudyInstanceUID
    Tag(0x0020, 0x000E),  # SeriesInstanceUID
    Tag(0x0020, 0x0011),  # SeriesNumber
    Tag(0x0020, 0x0013),  # InstanceNumber
    Tag(0x0020, 0x0032),  # ImagePositionPatient
    Tag(0x0020, 0x0037),  # ImageOrientationPatient
    Tag(0x0020, 0x0052),  # FrameOfReferenceUID
    Tag(0x0020, 0x0100),  # TemporalPositionIdentifier
    Tag(0x0020, 0x0105),  # NumberOfTemporalPositions
    Tag(0x0028, 0x0002),  # SamplesPerPixel
    Tag(0x0028, 0x0008),  # NumberOfFrames
    Tag(0x0028, 0x0010),  # Rows
    Tag(0x0028, 0x0011),  # Columns
    Tag(0x0028, 0x0030),  # PixelSpacing
    Tag(*TAG_GE_B_VALUE),       # (0043, 1039) GE b-value
    Tag(*TAG_PHILIPS_B_VALUE),  # (2001, 1003) Philips b-value
)


def _parse_int_safe(val: Any, default: int = 0) -> int:
    try:
        if val in (None, ""):
            return default
        return int(str(val).strip())
    except (TypeError, ValueError):
        return default


@profiler_time
def _ler_meta_rapido(caminho: str) -> Optional[Dict[str, Any]]:
    fast_meta = ler_meta_dicom_rapido(caminho)
    if fast_meta is not None:
        fast_meta["_fast_bin"] = True
        return fast_meta
    try:
        ds = pydicom.dcmread(
            caminho,
            stop_before_pixels=True,
            force=True,
            defer_size="1 KB",
            specific_tags=list(SCAN_SPECIFIC_TAGS),
        )
        uid = getattr(ds, "SeriesInstanceUID", "")
        if not uid:
            return None

        desc = getattr(ds, "SeriesDescription", "Sem Descrição")
        num = str(getattr(ds, "SeriesNumber", "N/A"))
        img_type = getattr(ds, "ImageType", "")

        if isinstance(img_type, (list, tuple, pydicom.multival.MultiValue)):
            img_type_str = "\\".join(map(str, img_type))
        else:
            img_type_str = str(img_type) if img_type is not None else ""

        proto = getattr(ds, "ProtocolName", "")
        kern_raw = getattr(ds, "ConvolutionKernel", "")
        if isinstance(kern_raw, (list, tuple, pydicom.multival.MultiValue)):
            kernel = "\\".join(str(k).strip() for k in kern_raw if str(k).strip())
        else:
            kernel = str(kern_raw or "").strip()
        modality = str(getattr(ds, "Modality", "") or "").strip().upper()
        num_frames = _parse_int_safe(getattr(ds, "NumberOfFrames", 1), default=1)
        rows = _parse_int_safe(getattr(ds, "Rows", 0), default=0)
        cols = _parse_int_safe(getattr(ds, "Columns", 0), default=0)
        samples_per_pixel = _parse_int_safe(getattr(ds, "SamplesPerPixel", 1), default=1)
        frame_uid = str(getattr(ds, "FrameOfReferenceUID", "") or "").strip()
        study_uid = str(getattr(ds, "StudyInstanceUID", "") or "").strip()
        study_desc = str(getattr(ds, "StudyDescription", "") or "").strip()
        study_date = str(getattr(ds, "StudyDate", "") or "").strip()
        slice_thick_raw = getattr(ds, "SliceThickness", None)
        slice_thick = ""
        if slice_thick_raw not in (None, ""):
            try:
                slice_thick = f"{float(slice_thick_raw):.1f}"
            except (TypeError, ValueError):
                slice_thick = str(slice_thick_raw).strip()

        iop = getattr(ds, "ImageOrientationPatient", None)
        ipp = getattr(ds, "ImagePositionPatient", None)

        if iop is not None and len(iop) == 6:
            iop_tuple: Tuple[float, ...] = tuple(np.round(np.array(iop, dtype=float), 3))
        else:
            iop_tuple = ()

        if ipp is not None and len(ipp) == 3:
            ipp_arr = np.array(ipp, dtype=float)
        else:
            ipp_arr = np.array([0.0, 0.0, 0.0])

        is_scout = "SCOUT" in img_type_str.upper() or "LOCALIZER" in img_type_str.upper()
        inst_num = _parse_int_safe(getattr(ds, "InstanceNumber", 0), default=0)
        echo_num = _parse_int_safe(getattr(ds, "EchoNumbers", 1), default=1)
        b_value = extrair_b_value(ds) if modality == "MR" else None
        echo_time = extrair_echo_time(ds) if modality == "MR" else None
        temporal_pos = extrair_temporal_pos(ds) if modality == "MR" else None

        parts_type = [p.strip().upper() for p in img_type_str.split("\\")] if img_type_str else []
        is_mag = True
        if parts_type:
            is_mag_p = any(p in ["M", "MAGNITUDE", "ADC", "DWI"] for p in parts_type) or any(
                p.startswith("M_") for p in parts_type
            )
            is_ph_p = any(p in ["R", "REAL", "P", "PHASE", "I", "IMAGINARY"] for p in parts_type) or any(
                p.startswith("R_") or p.startswith("P_") for p in parts_type
            )
            if is_mag_p and not is_ph_p:
                is_mag = True
            elif is_ph_p:
                is_mag = False

        z_pos = float(ipp_arr[2])
        if iop_tuple and len(iop_tuple) == 6:
            n_vec = np.cross(iop_tuple[:3], iop_tuple[3:])
            n_norm = float(np.linalg.norm(n_vec))
            if n_norm > 1e-6:
                z_pos = float(np.dot(ipp_arr, n_vec / n_norm))

        return {
            "file": caminho,
            "uid": str(uid),
            "desc": str(desc).strip(),
            "num": str(num).strip(),
            "iop": iop_tuple,
            "ipp": ipp_arr,
            "z_pos": z_pos,
            "inst": inst_num,
            "echo": echo_num,
            "echo_time": echo_time,
            "b_value": b_value,
            "temporal_pos": temporal_pos,
            "is_mag": is_mag,
            "scout": is_scout,
            "proto": str(proto).strip(),
            "kernel": kernel,
            "modality": modality,
            "num_frames": max(1, num_frames),
            "rows": rows,
            "cols": cols,
            "samples_per_pixel": max(1, samples_per_pixel),
            "frame_uid": frame_uid,
            "study_uid": study_uid,
            "study_desc": study_desc,
            "study_date": study_date,
            "slice_thickness": slice_thick,
        }
    except Exception:
        return None


@profiler_time
def _listar_arquivos_recursivo(caminho_pasta: str) -> List[str]:
    arquivos: List[str] = []
    pilha = [caminho_pasta]
    while pilha:
        pasta_atual = pilha.pop()
        try:
            for entry in os.scandir(pasta_atual):
                if entry.is_file():
                    if not entry.name.lower().endswith(".zip"):
                        arquivos.append(entry.path)
                elif entry.is_dir(follow_symlinks=False):
                    pilha.append(entry.path)
        except (PermissionError, FileNotFoundError):
            continue
    return arquivos


class CarregadorPastasDicom:
    def __init__(self) -> None:
        self.last_scan_trace_id: Optional[str] = None

    @staticmethod
    def _obter_caminho_cache(caminho_pasta: str) -> str:
        dir_cache = get_session_index_dir()
        hash_nome = hashlib.blake2b(caminho_pasta.encode("utf-8"), digest_size=16).hexdigest()
        return os.path.join(dir_cache, f"{hash_nome}.json")

    @profiler_time
    def escanear_pasta(
        self,
        caminho_pasta: str,
        progress_callback: Optional[Callable[[int, int], bool]] = None,
    ) -> List[Dict[str, Any]]:
        profiler = get_load_profiler()
        trace_id = profiler.begin_scan()
        self.last_scan_trace_id = trace_id
        t0 = time.perf_counter()

        t_walk = time.perf_counter()
        arquivos = _listar_arquivos_recursivo(caminho_pasta)
        walk_ms = (time.perf_counter() - t_walk) * 1000.0
        profiler.record_scan_stage(trace_id, "fs_walk", walk_ms, f"{len(arquivos)} arquivos", files_count=len(arquivos))

        caminho_cache = self._obter_caminho_cache(caminho_pasta)
        if os.path.exists(caminho_cache):
            t_cache = time.perf_counter()
            try:
                with open(caminho_cache, "r", encoding="utf-8") as f:
                    dados = json.load(f)
                if (
                    dados.get("schema_version") == _INDEX_SCHEMA_VERSION
                    and dados.get("qtd_arquivos") == len(arquivos)
                ):
                    series_cache: List[Dict[str, Any]] = list(dados.get("series", []))
                    cache_ms = (time.perf_counter() - t_cache) * 1000.0
                    profiler.record_scan_stage(trace_id, "header_scan", 0.0, "index_cache_hit", index_cache_hit=True, workers=0)
                    profiler.record_scan_stage(
                        trace_id, "grouping_sort", cache_ms, f"{len(series_cache)} séries (cache índice)",
                        series_count=len(series_cache),
                    )
                    profiler.finish_scan(
                        trace_id, log_summary=True, files_count=len(arquivos),
                        series_count=len(series_cache), index_cache_hit=True, workers=0,
                    )
                    log_stage_timing(
                        "scan",
                        (time.perf_counter() - t0) * 1000.0,
                        f"cache_hit, {len(arquivos)} files -> {len(series_cache)} series",
                    )
                    return series_cache
            except Exception as exc:
                logger.warning("Erro ao ler cache de índice DICOM: %s", exc)

        grupos: Dict[Tuple[str, Any, bool], List[Dict[str, Any]]] = {}

        t_hdr = time.perf_counter()
        n_workers = min(8, max(4, os.cpu_count() or 4))
        fast_bin_hits = 0
        with concurrent.futures.ThreadPoolExecutor(max_workers=n_workers) as executor:
            futures = [executor.submit(_ler_meta_rapido, f) for f in arquivos]
            total = len(futures)
            processados = 0
            for future in concurrent.futures.as_completed(futures):
                try:
                    res = future.result()
                except concurrent.futures.CancelledError:
                    continue

                processados += 1
                if res:
                    if res.pop("_fast_bin", False):
                        fast_bin_hits += 1
                    grupos.setdefault((res["uid"], res["iop"], res["scout"]), []).append(res)
                if progress_callback and processados % 25 == 0:
                    if not progress_callback(processados, total):
                        for f_item in futures:
                            f_item.cancel()
                        return []
            if progress_callback:
                progress_callback(total, total)
        hdr_ms = (time.perf_counter() - t_hdr) * 1000.0
        avg_ms = hdr_ms / max(1, len(arquivos))
        profiler.record_scan_stage(
            trace_id,
            "header_scan",
            hdr_ms,
            f"{len(arquivos)} arq · {avg_ms:.2f} ms/arq · {n_workers} workers · bin={fast_bin_hits}/{len(arquivos)}",
            workers=n_workers,
            index_cache_hit=False,
        )

        t_grp = time.perf_counter()
        series_encontradas: List[Dict[str, Any]] = []
        for chave, itens_grupo in grupos.items():
            uid, iop, is_scout = chave
            item0_g = itens_grupo[0]
            eh_multiframe = any(int(x.get("num_frames", 1)) > 1 for x in itens_grupo)
            eh_modalidade_2d = item0_g.get("modality", "") in _MODALIDADES_2D_SINGLE_SLICE
            eh_mr = item0_g.get("modality", "") == "MR"

            if len(itens_grupo) < 2 and not eh_multiframe and not eh_modalidade_2d:
                continue

            subgrupos = (
                dividir_subseries_mr(itens_grupo)
                if (eh_mr and not is_scout and not eh_multiframe)
                else [("", "", {}, itens_grupo)]
            )

            for suf_sub_id, suf_sub_desc, meta_extra, itens in subgrupos:
                item0 = itens[0]
                if iop and len(iop) == 6:
                    normal = np.cross(iop[:3], iop[3:])
                    norm_val = float(np.linalg.norm(normal))
                    if norm_val > 1e-6:
                        normal = normal / norm_val
                        itens.sort(key=lambda x: float(np.dot(x["ipp"], normal)))
                    else:
                        logger.warning("IOP degenerado (norma < 1e-6) na série %s; mantendo ordenação de entrada.", uid)

                arquivos_limpos = [x["file"] for x in itens]
                desc = item0["desc"]
                proto = item0.get("proto", "")
                desc_upper = desc.upper()
                proto_upper = proto.upper()

                sufixo_fase = ""
                for keyword in ["ARTERIAL", "VENOSA", "PRE"]:
                    if keyword in desc_upper or keyword in proto_upper:
                        sufixo_fase = f"_{keyword}"
                        break

                iop_hash = hashlib.blake2b(repr(iop).encode("utf-8"), digest_size=4).hexdigest()
                s_id = f"{uid}_SCOUT" if is_scout else f"{uid}_{iop_hash}{sufixo_fase}{suf_sub_id}"
                desc_exibicao = desc + (" - SCOUT" if is_scout else suf_sub_desc)
                total_frames = sum(int(x.get("num_frames", 1)) for x in itens)

                slice_index: Dict[str, Dict[str, Any]] = {
                    str(x["file"]): {
                        "echo": int(x.get("echo", 1)),
                        "echo_time": x.get("echo_time"),
                        "b_value": x.get("b_value"),
                        "temporal_pos": x.get("temporal_pos"),
                        "z_pos": float(x.get("z_pos", 0.0)),
                        "inst": int(x.get("inst", 0)),
                        "is_mag": bool(x.get("is_mag", True)),
                        "rows": int(x.get("rows", 0)),
                        "cols": int(x.get("cols", 0)),
                        "spp": int(x.get("samples_per_pixel", 1)),
                    }
                    for x in itens
                }

                entrada_serie: Dict[str, Any] = {
                    "SeriesID": s_id,
                    "Files": arquivos_limpos,
                    "SliceIndex": slice_index,
                    "Directory": os.path.dirname(arquivos_limpos[0]),
                    "Description": desc_exibicao,
                    "Number": item0["num"],
                    "Modality": item0.get("modality", ""),
                    "NumFrames": total_frames,
                    "IsMultiFrame": eh_multiframe,
                    "FrameOfReferenceUID": item0.get("frame_uid", ""),
                    "StudyInstanceUID": item0.get("study_uid", ""),
                    "StudyDescription": item0.get("study_desc", ""),
                    "StudyDate": item0.get("study_date", ""),
                    "SliceThickness": item0.get("slice_thickness", ""),
                    "ConvolutionKernel": item0.get("kernel", ""),
                }
                entrada_serie.update(meta_extra)
                series_encontradas.append(entrada_serie)

        series_encontradas.sort(key=lambda x: x["Description"])

        try:
            with open(caminho_cache, "w", encoding="utf-8") as f:
                json.dump(
                    {
                        "schema_version": _INDEX_SCHEMA_VERSION,
                        "qtd_arquivos": len(arquivos),
                        "series": series_encontradas,
                    },
                    f,
                    indent=2,
                )
        except Exception as exc:
            logger.warning("Erro ao salvar cache de índice DICOM: %s", exc)

        grp_ms = (time.perf_counter() - t_grp) * 1000.0
        profiler.record_scan_stage(
            trace_id,
            "grouping_sort",
            grp_ms,
            f"{len(series_encontradas)} séries",
            series_count=len(series_encontradas),
        )
        profiler.finish_scan(
            trace_id,
            log_summary=True,
            files_count=len(arquivos),
            series_count=len(series_encontradas),
            workers=n_workers,
            index_cache_hit=False,
        )
        log_stage_timing(
            "scan",
            (time.perf_counter() - t0) * 1000.0,
            f"{len(arquivos)} files -> {len(series_encontradas)} series",
        )
        return series_encontradas
