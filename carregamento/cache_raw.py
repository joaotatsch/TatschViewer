# -*- coding: utf-8 -*-
"""
Cache temporário de sessão em disco (Zero-PHI, gravação em chunks com memoryview)
e hidratação leve de metadados de HUD em RAM.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import threading
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from core.load_profiler import get_load_profiler
from core.session_cache import (
    enforce_session_cache_quota,
    get_session_volumes_dir,
    sanitize_cache_metadata,
)
from core.utils_profiling import profiler_time
from core.volume_bridge import VolumeGeometry, numpy_to_vtk_image

logger = logging.getLogger(__name__)

_CACHE_WRITE_CHUNK_BYTES: int = 4 * 1024 * 1024  # 4 MB por chunk (zero cópia total)


@profiler_time
def caminho_cache_raw(arquivos_limpos: List[str], series_id: str = "") -> str:
    """Deriva um caminho de cache temporário de sessão determinístico."""
    if not arquivos_limpos:
        raise ValueError("Lista de arquivos DICOM vazia.")
    pasta = os.path.dirname(arquivos_limpos[0])
    identificador = (
        f"{series_id}_{pasta}_{len(arquivos_limpos)}_"
        f"{os.path.basename(arquivos_limpos[0])}_{os.path.basename(arquivos_limpos[-1])}"
    )
    serie_hash = hashlib.blake2b(identificador.encode("utf-8"), digest_size=16).hexdigest()
    return os.path.join(get_session_volumes_dir(), serie_hash)


def hidratar_hud_em_ram(caminho_primeiro_arquivo: str, propriedades: Dict[str, Any]) -> Dict[str, Any]:
    """Lê cabeçalho leve em RAM para compor o HUD sem nunca persistir PHI no disco."""
    props = dict(propriedades)
    props.setdefault("Nome", "Desconhecido")
    props.setdefault("Inst", "")
    props.setdefault("Data", "")
    props.setdefault("Hora", "")
    try:
        import pydicom

        ds = pydicom.dcmread(
            caminho_primeiro_arquivo,
            stop_before_pixels=True,
            force=True,
            specific_tags=[
                "PatientName",
                "InstitutionName",
                "StudyDate",
                "StudyTime",
                "Modality",
                "SeriesInstanceUID",
                "FrameOfReferenceUID",
                "SeriesDescription",
            ],
        )
        if getattr(ds, "PatientName", None):
            props["Nome"] = str(ds.PatientName).replace("^", " ").strip()
        if getattr(ds, "InstitutionName", None):
            props["Inst"] = str(ds.InstitutionName).strip()
        if getattr(ds, "StudyDate", None):
            props["Data"] = str(ds.StudyDate).strip()
        if getattr(ds, "StudyTime", None):
            props["Hora"] = str(ds.StudyTime).strip()
        if not props.get("Modality") and getattr(ds, "Modality", None):
            props["Modality"] = str(ds.Modality).strip()
        if not props.get("SeriesInstanceUID") and getattr(ds, "SeriesInstanceUID", None):
            props["SeriesInstanceUID"] = str(ds.SeriesInstanceUID).strip()
        if not props.get("FrameOfReferenceUID") and getattr(ds, "FrameOfReferenceUID", None):
            props["FrameOfReferenceUID"] = str(ds.FrameOfReferenceUID).strip()
        if not props.get("Description") and getattr(ds, "SeriesDescription", None):
            props["Description"] = str(ds.SeriesDescription).strip()
    except Exception as exc:
        logger.debug("Hidratação de HUD em RAM falhou silenciosamente: %s", exc)
    return props


@profiler_time
def salvar_cache_raw_async(
    np_array: Any,
    spacing: Any,
    origin_vtk: Any,
    direction: Any,
    propriedades: Dict[str, Any],
    prefixo: str,
    origin_lps: Optional[Any] = None,
) -> None:
    """Persiste `(prefixo.raw, prefixo.json)` em background de forma atômica, Zero-PHI e em chunks."""
    props_sem_phi = sanitize_cache_metadata(propriedades)
    orig_lps_list = (
        [float(v) for v in origin_lps[:3]]
        if origin_lps is not None and len(origin_lps) >= 3
        else [-float(origin_vtk[0]), -float(origin_vtk[1]), float(origin_vtk[2])]
    )

    def _gravar() -> None:
        caminho_raw = prefixo + ".raw"
        caminho_json = prefixo + ".json"
        caminho_tmp = prefixo + ".tmp"
        profiler = get_load_profiler()
        profiler.mark_background_start("cache_raw_write")
        try:
            os.makedirs(os.path.dirname(prefixo), exist_ok=True)
            arr_contig: Any = np_array if np_array.flags["C_CONTIGUOUS"] else np.ascontiguousarray(np_array)
            dims = (arr_contig.shape[2], arr_contig.shape[1], arr_contig.shape[0])

            mv = memoryview(arr_contig).cast("B")
            total_len = len(mv)
            with open(caminho_tmp, "wb", buffering=1024 * 1024) as f:
                for offset in range(0, total_len, _CACHE_WRITE_CHUNK_BYTES):
                    f.write(mv[offset : offset + _CACHE_WRITE_CHUNK_BYTES])
                f.flush()
                os.fsync(f.fileno())

            os.replace(caminho_tmp, caminho_raw)

            meta = {
                "dims": list(dims),
                "shape": list(arr_contig.shape),
                "dtype": str(arr_contig.dtype),
                "spacing": [float(v) for v in spacing],
                "origin": [float(v) for v in origin_vtk],
                "origin_lps": orig_lps_list,
                "direction": [float(v) for v in direction],
                "propriedades": props_sem_phi,
            }
            with open(caminho_json, "w", encoding="utf-8") as f:
                json.dump(meta, f, indent=2)

            enforce_session_cache_quota()
        except Exception as exc:
            logger.warning("Erro ao salvar cache RAW de sessão: %s", exc)
            if os.path.exists(caminho_tmp):
                try:
                    os.remove(caminho_tmp)
                except OSError:
                    pass
        finally:
            profiler.mark_background_end("cache_raw_write")

    threading.Thread(target=_gravar, name="SessionCacheWriter", daemon=True).start()


def carregar_cache_raw_disco(prefixo: str) -> Optional[Tuple[Any, Any, Dict[str, Any]]]:
    """Carrega `(prefixo.raw + prefixo.json)` via `numpy.fromfile` e `VolumeBridge`."""
    caminho_raw = prefixo + ".raw"
    caminho_json = prefixo + ".json"
    if not (os.path.exists(caminho_raw) and os.path.exists(caminho_json)):
        return None

    try:
        with open(caminho_raw, "r+b"):
            pass
    except (PermissionError, OSError):
        return None

    try:
        with open(caminho_json, "r", encoding="utf-8") as f:
            meta = json.load(f)

        shape = tuple(int(v) for v in meta["shape"])
        np_dtype = np.dtype(meta.get("dtype", "int16"))
        spacing = meta["spacing"]
        origin_vtk = meta["origin"]
        origin_lps = meta.get("origin_lps")
        direction = meta["direction"]

        tamanho_esperado = int(np.prod(shape)) * np_dtype.itemsize
        tamanho_real = os.path.getsize(caminho_raw)
        if tamanho_real != tamanho_esperado:
            raise ValueError(
                f"Tamanho inválido no cache RAW: esperado {tamanho_esperado}B, encontrado {tamanho_real}B"
            )

        np_array = np.fromfile(caminho_raw, dtype=np_dtype)
        if np_array.size == 0:
            raise ValueError("numpy.fromfile retornou array vazio.")

        np_array = np_array.reshape(shape)
        if not np_array.flags["C_CONTIGUOUS"]:
            np_array = np.ascontiguousarray(np_array)
        if isinstance(meta.get("propriedades"), dict):
            meta["propriedades"].setdefault("ScalarDtype", str(np_array.dtype))

        if origin_lps and len(origin_lps) >= 3:
            geom = VolumeGeometry.create(spacing=spacing, origin_lps=origin_lps, direction_lps=direction)
        else:
            geom = VolumeGeometry.from_vtk_origin(spacing=spacing, origin_vtk=origin_vtk, direction_lps=direction)

        vtk_image = numpy_to_vtk_image(np_array, geom)
        return vtk_image, np_array, meta

    except Exception as exc:
        logger.warning("Cache RAW inválido/corrompido (%s); descartando entrada.", exc)
        for sufixo in (".raw", ".json"):
            alvo = prefixo + sufixo
            try:
                if os.path.exists(alvo):
                    os.remove(alvo)
            except OSError:
                pass
        return None
