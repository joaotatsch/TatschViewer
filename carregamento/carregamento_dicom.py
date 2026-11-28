# -*- coding: utf-8 -*-
"""
Carregador DICOM 1-Pass Zero-Copy com:
- Reuso do índice técnico coletado no escaneamento (evita reler tags 3–4 vezes por fatia).
- Leitura em 1 passagem diretamente para buffer pré-alocado `np.empty((Z, Y, X), dtype=np.int16)`.
- Fallback automático transparente via SimpleITK para sintaxes comprimidas
  (JPEG Lossless, JPEG 2000, JPEG Baseline, RLE) quando necessário.
- Materialização `SimpleITK` estritamente lazy via `VolumeBundle` (economia de ~500 MB/série).
- Gravação do cache temporário de sessão (Zero-PHI) em chunks com `memoryview` (zero `.tobytes()`).
"""
from __future__ import annotations

import concurrent.futures
import hashlib
import io
import json
import logging
import os
import threading
from collections import Counter
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
from vtkmodules.util import numpy_support

from core.session_cache import (
    enforce_session_cache_quota,
    get_session_volumes_dir,
    sanitize_cache_metadata,
)
from core.utils_profiling import profiler_time
from core.volume_bridge import (
    VolumeBundle,
    VolumeGeometry,
    numpy_to_vtk_image,
)

logger = logging.getLogger(__name__)

_CACHE_WRITE_CHUNK_BYTES: int = 4 * 1024 * 1024  # 4 MB por chunk (zero cópia total)


class MriSequenceClassifier:
    """Classifica a sequência de RM com base na descrição da série DICOM."""

    @staticmethod
    @profiler_time
    def classificar(descricao: str) -> str:
        if not descricao:
            return "GENERIC"
        desc = descricao.lower()
        if "adc" in desc:
            return "ADC"
        elif "dwi" in desc or "b1000" in desc or "b0" in desc or "difus" in desc:
            return "DWI"
        elif "flair" in desc or "stir" in desc:
            return "FLAIR"
        elif "t2" in desc or "ffe" in desc or "tse" in desc:
            return "T2"
        elif "t1" in desc or "mprage" in desc:
            return "T1"
        elif "pha" in desc or "phase" in desc or "fase" in desc:
            return "PHASE"
        return "GENERIC"


def _classificar_magnitude(img_type_str: str) -> bool:
    parts = [p.strip().upper() for p in img_type_str.split("\\")] if img_type_str else []
    if not parts:
        return True
    is_mag_part = any(p in ["M", "MAGNITUDE", "ADC", "DWI"] for p in parts) or any(
        p.startswith("M_") for p in parts
    )
    is_phase_or_real = any(
        p in ["R", "REAL", "P", "PHASE", "I", "IMAGINARY"] for p in parts
    ) or any(p.startswith("R_") or p.startswith("P_") for p in parts)
    if is_mag_part and not is_phase_or_real:
        return True
    if is_phase_or_real:
        return False
    return True


def _converter_fatia_para_int16(
    arr: np.ndarray,
    is_mr: bool,
    scale_mr_float: bool = False,
    shift_mr_u16: bool = False,
) -> np.ndarray:
    """Converte fatia 2D escalar para int16 com np.clip seguro contra overflow."""
    if not is_mr:
        if arr.dtype == np.int16:
            return arr
        out: np.ndarray = np.clip(arr, -32768, 32767).astype(np.int16, copy=False)
        return out

    if np.issubdtype(arr.dtype, np.floating):
        work = arr * 1000.0 if scale_mr_float else arr
        out = np.clip(work, -32768, 32767).astype(np.int16)
        return out
    if arr.dtype == np.uint16:
        if shift_mr_u16:
            out = (arr.astype(np.int32) >> 1).astype(np.int16)
            return out
        out = np.clip(arr, 0, 32767).astype(np.int16)
        return out
    if arr.dtype == np.int16:
        return arr
    out = np.clip(arr, -32768, 32767).astype(np.int16)
    return out


class CarregadorDicom:
    def __init__(self) -> None:
        self._last_used_compressed_fallback: bool = False
        self._last_reused_scan_index: bool = False
        self._buffer_keep_alive: Any = None

    @staticmethod
    @profiler_time
    def _caminho_cache_raw(arquivos_limpos: List[str], series_id: str = "") -> str:
        """Deriva um caminho de cache temporário de sessão determinístico."""
        if not arquivos_limpos:
            raise ValueError("Lista de arquivos DICOM vazia.")
        pasta = os.path.dirname(arquivos_limpos[0])
        identificador = (
            f"{series_id}_{pasta}_{len(arquivos_limpos)}_"
            f"{os.path.basename(arquivos_limpos[0])}_{os.path.basename(arquivos_limpos[-1])}"
        )
        serie_hash = hashlib.blake2b(identificador.encode("utf-8"), digest_size=16).hexdigest()
        dir_cache = get_session_volumes_dir()
        return os.path.join(dir_cache, serie_hash)

    @staticmethod
    def _hidratar_hud_em_ram(caminho_primeiro_arquivo: str, propriedades: Dict[str, Any]) -> Dict[str, Any]:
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
        """
        Persiste o volume em `(prefixo.raw, prefixo.json)` de forma assíncrona, atômica,
        Zero-PHI e em chunks usando `memoryview` (zero alocação `.tobytes()`).
        """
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
            try:
                os.makedirs(os.path.dirname(prefixo), exist_ok=True)
                arr_contig: Any = np_array if np_array.flags["C_CONTIGUOUS"] else np.ascontiguousarray(np_array)
                dims = (arr_contig.shape[2], arr_contig.shape[1], arr_contig.shape[0])

                # Gravação zero-copy em chunks de 4 MB via memoryview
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

        threading.Thread(target=_gravar, name="SessionCacheWriter", daemon=True).start()

    def carregar_cache_raw(self, prefixo: str) -> Optional[Tuple[Any, Any, Dict[str, Any]]]:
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

            self._buffer_keep_alive = np_array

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

    @staticmethod
    def _extrair_geometria_pydicom(ds: Any) -> Tuple[List[float], List[float], Tuple[float, ...]]:
        """Extrai spacing, origin LPS e direction 3x3 de um Dataset pydicom (2D, 3D ou Enhanced)."""
        spacing = [1.0, 1.0, 1.0]
        origin = [0.0, 0.0, 0.0]
        direction: Tuple[float, ...] = (1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0)

        ps = getattr(ds, "PixelSpacing", None)
        st = getattr(ds, "SpacingBetweenSlices", None) or getattr(ds, "SliceThickness", None)
        ipp = getattr(ds, "ImagePositionPatient", None)
        iop = getattr(ds, "ImageOrientationPatient", None)

        shared_seq = getattr(ds, "SharedFunctionalGroupsSequence", None)
        if shared_seq and len(shared_seq) > 0:
            fg = shared_seq[0]
            pm = getattr(fg, "PixelMeasuresSequence", None)
            if pm and len(pm) > 0:
                ps = getattr(pm[0], "PixelSpacing", ps)
                st = getattr(pm[0], "SpacingBetweenSlices", None) or getattr(pm[0], "SliceThickness", st)
            po = getattr(fg, "PlaneOrientationSequence", None)
            if po and len(po) > 0:
                iop = getattr(po[0], "ImageOrientationPatient", iop)

        per_frame = getattr(ds, "PerFrameFunctionalGroupsSequence", None)
        ipps_frames: List[np.ndarray] = []
        if per_frame and len(per_frame) > 0:
            for fg in per_frame:
                pp = getattr(fg, "PlanePositionSequence", None)
                if pp and len(pp) > 0:
                    pos = getattr(pp[0], "ImagePositionPatient", None)
                    if pos is not None and len(pos) >= 3:
                        ipps_frames.append(np.array([float(pos[0]), float(pos[1]), float(pos[2])], dtype=float))
            if ipps_frames:
                ipp = ipps_frames[0]

        if ps is not None and len(ps) >= 2:
            spacing[0] = float(ps[1]) if float(ps[1]) > 0 else 1.0
            spacing[1] = float(ps[0]) if float(ps[0]) > 0 else 1.0
        if st is not None:
            try:
                st_f = float(st)
                if st_f > 0:
                    spacing[2] = st_f
            except (TypeError, ValueError):
                pass
        if ipp is not None and len(ipp) >= 3:
            origin = [float(ipp[0]), float(ipp[1]), float(ipp[2])]
        if iop is not None and len(iop) == 6:
            rx, ry, rz, cx, cy, cz = [float(v) for v in iop]
            r_vec = np.array([rx, ry, rz], dtype=float)
            c_vec = np.array([cx, cy, cz], dtype=float)
            n_vec = np.cross(r_vec, c_vec)
            norm_n = float(np.linalg.norm(n_vec))
            if norm_n > 1e-6:
                n_vec = n_vec / norm_n
                direction = (
                    float(r_vec[0]), float(c_vec[0]), float(n_vec[0]),
                    float(r_vec[1]), float(c_vec[1]), float(n_vec[1]),
                    float(r_vec[2]), float(c_vec[2]), float(n_vec[2]),
                )
                if len(ipps_frames) >= 2:
                    projs = sorted(float(np.dot(p, n_vec)) for p in ipps_frames)
                    deltas = [d for d in np.diff(projs) if abs(d) > 1e-4]
                    if deltas:
                        spacing[2] = float(np.median(deltas))

        return spacing, origin, direction

    def _decodificar_fatia_sitk_fallback(self, caminho: str) -> Optional[np.ndarray]:
        """Fallback transparente via SimpleITK/GDCM para sintaxes comprimidas (JPEG/JPEG2000/RLE)."""
        try:
            import SimpleITK as sitk

            r = sitk.ImageFileReader()
            r.SetFileName(caminho)
            array: np.ndarray = np.asarray(sitk.GetArrayFromImage(r.Execute()))
            if array.ndim == 3 and array.shape[0] == 1:
                out_sl: np.ndarray = array[0]
                return out_sl
            if array.ndim == 4 and array.shape[0] == 1:
                out_sl4: np.ndarray = array[0]
                return out_sl4
            return array
        except Exception as exc:
            logger.warning("Fallback SimpleITK falhou em '%s': %s", os.path.basename(caminho), exc)
            return None

    def _decodificar_fatia_1pass(self, caminho: str) -> Tuple[Optional[np.ndarray], bool]:
        """
        Decodifica 1 fatia DICOM em passagem única via pydicom com RescaleSlope/Intercept.
        Para sintaxes comprimidas sem plugin Python, recorre transparentemente ao SimpleITK/GDCM.
        """
        import pydicom

        try:
            ds = pydicom.dcmread(caminho, force=True)
            tsuid = getattr(getattr(ds, "file_meta", None), "TransferSyntaxUID", None)
            is_compressed = bool(getattr(tsuid, "is_compressed", False))

            try:
                raw = np.asarray(ds.pixel_array)
                used_fallback = False
            except Exception as exc_dec:
                if is_compressed:
                    logger.debug(
                        "TransferSyntax comprimida (%s) em '%s'; usando fallback SimpleITK/GDCM: %s",
                        tsuid,
                        os.path.basename(caminho),
                        exc_dec,
                    )
                arr_fb = self._decodificar_fatia_sitk_fallback(caminho)
                return arr_fb, True

            if raw.ndim == 3 and raw.shape[0] == 1:
                raw = raw[0]

            # Aplica RescaleSlope / RescaleIntercept em fatias monocromáticas 2D
            if raw.ndim == 2:
                slope_raw = getattr(ds, "RescaleSlope", None)
                intercept_raw = getattr(ds, "RescaleIntercept", None)
                slope = float(slope_raw) if slope_raw not in (None, "") else 1.0
                intercept = float(intercept_raw) if intercept_raw not in (None, "") else 0.0
                if slope != 1.0 or intercept != 0.0:
                    raw = raw.astype(np.float32) * slope + intercept

            return raw, used_fallback
        except Exception:
            arr_fb = self._decodificar_fatia_sitk_fallback(caminho)
            return arr_fb, True

    def _carregar_arquivo_unico_ou_multiframe(
        self, caminho: str
    ) -> Tuple[np.ndarray, List[float], Tuple[float, ...], Tuple[float, ...]]:
        """Carrega DICOM único (Enhanced/Multi-frame ou single-slice 2D) com fallback comprimido."""
        import pydicom

        ds_hdr = pydicom.dcmread(caminho, stop_before_pixels=True, force=True)
        num_frames = 1
        try:
            nf_raw = getattr(ds_hdr, "NumberOfFrames", 1)
            if nf_raw not in (None, ""):
                num_frames = max(1, int(str(nf_raw).strip()))
        except (TypeError, ValueError):
            num_frames = 1

        tsuid = getattr(getattr(ds_hdr, "file_meta", None), "TransferSyntaxUID", None)
        is_compressed = bool(getattr(tsuid, "is_compressed", False))

        # Caminho rápido 1-pass via pydicom para Enhanced / single-slice não comprimido (sem importar SimpleITK)
        if not is_compressed:
            try:
                ds = pydicom.dcmread(caminho, force=True)
                arr = np.asarray(ds.pixel_array)
                if arr.ndim == 2:
                    arr = arr[np.newaxis, :, :]
                elif arr.ndim == 4 and arr.shape[-1] in (3, 4):
                    arr = (0.299 * arr[..., 0] + 0.587 * arr[..., 1] + 0.114 * arr[..., 2]).astype(np.float32)
                elif arr.ndim == 3 and arr.shape[-1] in (3, 4) and num_frames == 1:
                    arr = (0.299 * arr[..., 0] + 0.587 * arr[..., 1] + 0.114 * arr[..., 2]).astype(np.float32)[
                        np.newaxis, :, :
                    ]

                if arr.ndim == 3 and (num_frames == 1 or arr.shape[0] == num_frames):
                    slope = float(getattr(ds, "RescaleSlope", 1.0) or 1.0)
                    intercept = float(getattr(ds, "RescaleIntercept", 0.0) or 0.0)
                    if slope != 1.0 or intercept != 0.0:
                        arr = arr.astype(np.float32) * slope + intercept
                    sp, orig, dir_lps = self._extrair_geometria_pydicom(ds)
                    return arr, sp, tuple(orig), dir_lps
            except Exception as exc:
                logger.debug("Fallback SimpleITK acionado para arquivo único/multi-frame: %s", exc)

        # Fallback completo via SimpleITK (comprimido: JPEG Lossless / JPEG2000 / RLE)
        self._last_used_compressed_fallback = True
        try:
            import SimpleITK as sitk

            img_sitk = sitk.ReadImage(caminho)
            arr = sitk.GetArrayFromImage(img_sitk)
            if arr.ndim == 2:
                arr = arr[np.newaxis, :, :]
            elif arr.ndim == 4 and arr.shape[-1] in (3, 4):
                arr = (0.299 * arr[..., 0] + 0.587 * arr[..., 1] + 0.114 * arr[..., 2]).astype(np.int16)
            elif arr.ndim == 3 and arr.shape[-1] in (3, 4) and num_frames == 1:
                gray = (0.299 * arr[..., 0] + 0.587 * arr[..., 1] + 0.114 * arr[..., 2]).astype(np.int16)
                arr = gray[np.newaxis, :, :]

            if arr.ndim == 3 and (num_frames == 1 or arr.shape[0] == num_frames):
                spacing = list(img_sitk.GetSpacing())
                origin = tuple(float(v) for v in img_sitk.GetOrigin())
                direction = tuple(float(v) for v in img_sitk.GetDirection())
                if len(spacing) < 3:
                    spacing.extend([1.0] * (3 - len(spacing)))
                if len(origin) < 3:
                    origin = origin + (0.0,) * (3 - len(origin))
                if len(direction) == 4:
                    direction = (
                        direction[0], direction[1], 0.0,
                        direction[2], direction[3], 0.0,
                        0.0, 0.0, 1.0,
                    )
                return arr, spacing, origin, direction
        except Exception as exc:
            logger.warning("SimpleITK falhou em arquivo único/multi-frame (%s); usando pydicom.", exc)

        ds = pydicom.dcmread(caminho, force=True)
        arr = np.asarray(ds.pixel_array)
        if arr.ndim == 2:
            arr = arr[np.newaxis, :, :]
        elif arr.ndim == 4 and arr.shape[-1] in (3, 4):
            arr = (0.299 * arr[..., 0] + 0.587 * arr[..., 1] + 0.114 * arr[..., 2]).astype(np.float32)
        elif arr.ndim == 3 and arr.shape[-1] in (3, 4) and num_frames == 1:
            arr = (0.299 * arr[..., 0] + 0.587 * arr[..., 1] + 0.114 * arr[..., 2]).astype(np.float32)[
                np.newaxis, :, :
            ]
        slope = float(getattr(ds, "RescaleSlope", 1.0) or 1.0)
        intercept = float(getattr(ds, "RescaleIntercept", 0.0) or 0.0)
        if slope != 1.0 or intercept != 0.0:
            arr = arr.astype(np.float32) * slope + intercept
        sp, orig, dir_lps = self._extrair_geometria_pydicom(ds)
        return arr, sp, tuple(orig), dir_lps

    @staticmethod
    def _isolar_subgrupo_volumetrico(
        resultados_fatias: List[Tuple[str, Optional[np.ndarray]]]
    ) -> Tuple[List[str], List[np.ndarray]]:
        """Isola subgrupo volumétrico 2D majoritário em séries heterogêneas com RGB/dimensões mistas."""
        validas_2d: List[Tuple[str, np.ndarray]] = []
        fallback_rgb: List[Tuple[str, np.ndarray]] = []
        ignoradas_erro = 0

        for caminho, arr in resultados_fatias:
            if arr is None or arr.size == 0:
                ignoradas_erro += 1
                continue
            if arr.ndim == 2:
                validas_2d.append((caminho, arr))
            elif arr.ndim == 3 and arr.shape[-1] in (3, 4):
                fallback_rgb.append((caminho, arr))
            else:
                ignoradas_erro += 1

        if validas_2d:
            contagem_shapes = Counter(arr.shape for _, arr in validas_2d)
            shape_principal, qtd_principal = contagem_shapes.most_common(1)[0]
            filtradas = [(c, a) for c, a in validas_2d if a.shape == shape_principal]
            descartadas = (len(validas_2d) - qtd_principal) + len(fallback_rgb) + ignoradas_erro
            if descartadas > 0:
                logger.warning(
                    "Série heterogênea detectada: isolado subgrupo volumétrico principal shape=%s (%d fatias); "
                    "%d fatia(s) incompatível(is)/RGB ignorada(s).",
                    shape_principal,
                    qtd_principal,
                    descartadas,
                )
            return [c for c, _ in filtradas], [a for _, a in filtradas]

        if fallback_rgb:
            contagem_rgb = Counter(arr.shape for _, arr in fallback_rgb)
            shape_rgb, _ = contagem_rgb.most_common(1)[0]
            filtradas_rgb = [
                (c, (0.299 * a[..., 0] + 0.587 * a[..., 1] + 0.114 * a[..., 2]).astype(np.int16))
                for c, a in fallback_rgb
                if a.shape == shape_rgb
            ]
            logger.warning(
                "Série composta apenas por imagens RGB (%s); convertida para escala de cinza.",
                shape_rgb,
            )
            return [c for c, _ in filtradas_rgb], [a for _, a in filtradas_rgb]

        raise ValueError("Nenhuma fatia DICOM válida pôde ser decodificada para a série solicitada.")

    @staticmethod
    def _extrair_propriedades_pydicom(ds: Any) -> Dict[str, Any]:
        props: Dict[str, Any] = {
            "Nome": "Desconhecido",
            "Inst": "",
            "Data": "",
            "Hora": "",
            "SeriesInstanceUID": "",
            "FrameOfReferenceUID": "",
        }
        if getattr(ds, "PatientName", None):
            props["Nome"] = str(ds.PatientName).replace("^", " ").strip()
        if getattr(ds, "InstitutionName", None):
            props["Inst"] = str(ds.InstitutionName).strip()
        if getattr(ds, "StudyDate", None):
            props["Data"] = str(ds.StudyDate).strip()
        if getattr(ds, "StudyTime", None):
            props["Hora"] = str(ds.StudyTime).strip()
        if getattr(ds, "SeriesInstanceUID", None):
            props["SeriesInstanceUID"] = str(ds.SeriesInstanceUID).strip()
        if getattr(ds, "FrameOfReferenceUID", None):
            props["FrameOfReferenceUID"] = str(ds.FrameOfReferenceUID).strip()
        if getattr(ds, "Modality", None):
            props["Modality"] = str(ds.Modality).strip().upper()
        if getattr(ds, "SeriesDescription", None):
            props["Description"] = str(ds.SeriesDescription).strip()
        return props

    @profiler_time
    def carregar_serie(
        self,
        diretorio_ou_arquivos: List[str],
        series_id: str = "",
        ignorar_cache: bool = False,
        slice_index: Optional[Dict[str, Dict[str, Any]]] = None,
    ) -> Tuple[Any, Any, Any, Dict[str, Any]]:
        """
        Carrega uma série DICOM em 1 passagem (buffer pré-alocado + zero cópia VTK + SimpleITK lazy).
        Retorna `(vtk_image, volume_bundle, np_array, propriedades)` onde `volume_bundle`
        expõe `GetSpacing/GetOrigin/GetDirection/GetSize` sem alocar ITK e materializa
        `sitk.Image` apenas sob demanda via `.as_sitk()`.
        """
        if not isinstance(diretorio_ou_arquivos, list) or not diretorio_ou_arquivos:
            raise ValueError("Passe uma lista não-vazia de arquivos DICOM.")

        self._last_used_compressed_fallback = False
        self._last_reused_scan_index = False

        # ─── FAST PATH: Cache Temporário de Sessão (Zero-PHI + SimpleITK Lazy) ───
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
                bundle_cache = VolumeBundle(
                    series_key=series_id or os.path.basename(prefixo),
                    series_uid=str(props_hidratadas.get("SeriesInstanceUID", "")),
                    np_array=np_array,
                    geometry=geom,
                    metadata=props_hidratadas,
                )
                return bundle_cache.vtk_image, bundle_cache, bundle_cache.np_array, props_hidratadas

        # ─── DEDUPLICAÇÃO 4D (REUSANDO ÍNDICE DO SCAN QUANDO DISPONÍVEL) ─────
        arquivos_limpos = list(diretorio_ou_arquivos)
        z_pos_por_arquivo: Dict[str, float] = {}

        if len(arquivos_limpos) > 1:
            try:
                import pydicom

                def _ler_tags_dedup(arquivo: str) -> Tuple[int, float, int, bool, str]:
                    if slice_index is not None and arquivo in slice_index:
                        info = slice_index[arquivo]
                        return (
                            int(info.get("echo", 1)),
                            float(info.get("z_pos", 0.0)),
                            int(info.get("inst", 0)),
                            bool(info.get("is_mag", True)),
                            arquivo,
                        )
                    try:
                        try:
                            with open(arquivo, "rb") as f:
                                chunk = f.read(4096)
                            ds = pydicom.dcmread(
                                io.BytesIO(chunk),
                                stop_before_pixels=True,
                                force=True,
                                specific_tags=[
                                    "EchoNumbers",
                                    "ImagePositionPatient",
                                    "ImageOrientationPatient",
                                    "InstanceNumber",
                                    "ImageType",
                                ],
                            )
                            if (
                                getattr(ds, "ImagePositionPatient", None) is None
                                or getattr(ds, "InstanceNumber", None) is None
                                or getattr(ds, "ImageOrientationPatient", None) is None
                            ):
                                raise ValueError("Tags essenciais ausentes nos primeiros 4KB.")
                        except Exception:
                            ds = pydicom.dcmread(
                                arquivo,
                                stop_before_pixels=True,
                                force=True,
                                specific_tags=[
                                    "EchoNumbers",
                                    "ImagePositionPatient",
                                    "ImageOrientationPatient",
                                    "InstanceNumber",
                                    "ImageType",
                                ],
                            )

                        echo_val = getattr(ds, "EchoNumbers", 1)
                        echo_num = int(echo_val) if echo_val not in (None, "") else 1

                        z_pos = 0.0
                        ipp = getattr(ds, "ImagePositionPatient", None)
                        iop = getattr(ds, "ImageOrientationPatient", None)

                        if ipp is not None and len(ipp) >= 3 and iop is not None and len(iop) >= 6:
                            nx = float(iop[1]) * float(iop[5]) - float(iop[2]) * float(iop[4])
                            ny = float(iop[2]) * float(iop[3]) - float(iop[0]) * float(iop[5])
                            nz = float(iop[0]) * float(iop[4]) - float(iop[1]) * float(iop[3])
                            norm_n = float(np.sqrt(nx * nx + ny * ny + nz * nz))
                            if norm_n > 1e-6:
                                z_pos = (
                                    float(ipp[0]) * nx + float(ipp[1]) * ny + float(ipp[2]) * nz
                                ) / norm_n
                            else:
                                z_pos = float(ipp[2])
                        elif ipp is not None and len(ipp) >= 3:
                            z_pos = float(ipp[2])

                        inst_val = getattr(ds, "InstanceNumber", 0)
                        inst_num = int(inst_val) if inst_val not in (None, "") else 0

                        img_type = getattr(ds, "ImageType", "")
                        img_type_str = (
                            "\\".join(map(str, img_type))
                            if isinstance(img_type, (list, tuple, pydicom.multival.MultiValue))
                            else str(img_type)
                        )
                        is_magnitude = _classificar_magnitude(img_type_str)
                        return (echo_num, z_pos, inst_num, is_magnitude, arquivo)
                    except Exception:
                        return (1, 0.0, 0, True, arquivo)

                if slice_index is not None and all(a in slice_index for a in arquivos_limpos):
                    self._last_reused_scan_index = True
                    entradas = [_ler_tags_dedup(a) for a in arquivos_limpos]
                else:
                    entradas = []
                    with concurrent.futures.ThreadPoolExecutor() as executor:
                        for res in executor.map(_ler_tags_dedup, arquivos_limpos):
                            entradas.append(res)

                for _e, zp, _ins, _mag, arq in entradas:
                    z_pos_por_arquivo[arq] = zp

                n_total = len(entradas)
                tem_magnitude = any(e[3] for e in entradas)
                tem_outros = any(not e[3] for e in entradas)
                if tem_magnitude and tem_outros:
                    entradas = [e for e in entradas if e[3]]
                    logger.info("[DEDUP IMAGETYPE] Mantendo Magnitude: %d de %d.", len(entradas), n_total)

                ecos_detectados = set(e[0] for e in entradas)
                if len(ecos_detectados) > 1:
                    eco_primario = min(ecos_detectados)
                    entradas = [e for e in entradas if e[0] == eco_primario]
                    logger.info(
                        "[DEDUP ECHO] %d ecos -> mantendo eco=%d (%d de %d).",
                        len(ecos_detectados),
                        eco_primario,
                        len(entradas),
                        n_total,
                    )

                entradas.sort(key=lambda x: (x[2], x[4]))
                mapa_z: Dict[float, Tuple[int, str]] = {}
                for _echo_num, z_pos, inst_num, _is_magnitude, arquivo in entradas:
                    z_key = round(z_pos, 4)
                    if z_key not in mapa_z:
                        mapa_z[z_key] = (inst_num, arquivo)

                z_keys = sorted(mapa_z.keys())
                if len(z_keys) > 1:
                    diffs = [z_keys[i] - z_keys[i - 1] for i in range(1, len(z_keys))]
                    mediana = sorted(diffs)[len(diffs) // 2]
                    limite_pulo = max(mediana * 5, 50.0)
                    z_validos = [z_keys[0]]
                    for i in range(1, len(z_keys)):
                        if z_keys[i] - z_keys[i - 1] > limite_pulo:
                            logger.info(
                                "[DEDUP GAP] Pulo artificial em Z (%.2f -> %.2f); truncando stacked volume.",
                                z_keys[i - 1],
                                z_keys[i],
                            )
                            break
                        z_validos.append(z_keys[i])
                    mapa_z = {k: mapa_z[k] for k in z_validos}

                if len(mapa_z) > 1:
                    arquivos_limpos = [v[1][1] for v in sorted(mapa_z.items(), key=lambda x: x[0])]
                else:
                    entradas_ord = sorted(entradas, key=lambda x: x[2])
                    arquivos_limpos = [e[4] for e in entradas_ord]
            except Exception as exc:
                logger.warning("Falha na deduplicação 4D: %s", exc)

        # ─── METADADOS E GEOMETRIA A PARTIR DA FATIA 0 (1 ÚNICA LEITURA) ─────
        import pydicom

        ds_ref = pydicom.dcmread(arquivos_limpos[0], stop_before_pixels=True, force=True)
        propriedades = self._extrair_propriedades_pydicom(ds_ref)
        is_mr = propriedades.get("Modality", "") == "MR"

        # ─── DECODIFICAÇÃO 1-PASS PARA BUFFER PRÉ-ALOCADO (ZERO np.stack) ────
        if len(arquivos_limpos) == 1:
            np_array, spacing, origin, direction = self._carregar_arquivo_unico_ou_multiframe(arquivos_limpos[0])
            scale_mr_float = bool(is_mr and np.issubdtype(np_array.dtype, np.floating) and float(np_array.max()) <= 10.0)
            shift_mr_u16 = bool(is_mr and np_array.dtype == np.uint16 and int(np_array.max()) > 32767)
            np_array = _converter_fatia_para_int16(
                np_array, is_mr=is_mr, scale_mr_float=scale_mr_float, shift_mr_u16=shift_mr_u16
            )
        else:
            # Decodifica fatia 0 primeiro para dimensionar o buffer pré-alocado exato
            fatia0, fb0 = self._decodificar_fatia_1pass(arquivos_limpos[0])
            if fb0:
                self._last_used_compressed_fallback = True

            spacing_ref, origin_ref, direction = self._extrair_geometria_pydicom(ds_ref)
            spacing = list(spacing_ref)
            origin = tuple(origin_ref)

            if fatia0 is not None and fatia0.ndim == 2 and fatia0.size > 0:
                rows0, cols0 = int(fatia0.shape[0]), int(fatia0.shape[1])
                scale_mr_float = bool(is_mr and np.issubdtype(fatia0.dtype, np.floating) and float(fatia0.max()) <= 10.0)
                shift_mr_u16 = bool(is_mr and fatia0.dtype == np.uint16 and int(fatia0.max()) > 32767)

                # Alocação única C-contígua: elimina lista de fatias e np.stack!
                n_slices = len(arquivos_limpos)
                volume_pre = np.empty((n_slices, rows0, cols0), dtype=np.int16)
                volume_pre[0] = _converter_fatia_para_int16(
                    fatia0, is_mr=is_mr, scale_mr_float=scale_mr_float, shift_mr_u16=shift_mr_u16
                )
                valid_mask = np.zeros(n_slices, dtype=bool)
                valid_mask[0] = True
                mismatches: List[Tuple[int, str, Optional[np.ndarray]]] = []
                fb_lock = threading.Lock()

                def _preencher_fatia(idx_arq: Tuple[int, str]) -> None:
                    idx, arq = idx_arq
                    arr_sl, used_fb = self._decodificar_fatia_1pass(arq)
                    if used_fb:
                        with fb_lock:
                            self._last_used_compressed_fallback = True
                    if arr_sl is not None and arr_sl.ndim == 2 and arr_sl.shape == (rows0, cols0):
                        volume_pre[idx] = _converter_fatia_para_int16(
                            arr_sl, is_mr=is_mr, scale_mr_float=scale_mr_float, shift_mr_u16=shift_mr_u16
                        )
                        valid_mask[idx] = True
                    else:
                        with fb_lock:
                            mismatches.append((idx, arq, arr_sl))

                with concurrent.futures.ThreadPoolExecutor() as executor:
                    list(executor.map(_preencher_fatia, enumerate(arquivos_limpos[1:], start=1)))

                if not mismatches:
                    np_array = volume_pre
                else:
                    # Série heterogênea (ex.: captura RGB intrusa misturada no mesmo SeriesInstanceUID)
                    n_valid = int(np.sum(valid_mask))
                    if n_valid >= len(mismatches):
                        logger.warning(
                            "Série heterogênea detectada (1-pass): mantidas %d fatias (%dx%d); "
                            "%d fatia(s) incompatível(is)/RGB ignorada(s).",
                            n_valid,
                            rows0,
                            cols0,
                            len(mismatches),
                        )
                        arquivos_limpos = [a for i, a in enumerate(arquivos_limpos) if valid_mask[i]]
                        np_array = np.ascontiguousarray(volume_pre[valid_mask])
                    else:
                        # Caso raro onde a fatia 0 era o intruso: recai para isolamento majoritário
                        resultados_all: List[Tuple[str, Optional[np.ndarray]]] = [
                            (arquivos_limpos[i], volume_pre[i]) for i in range(n_slices) if valid_mask[i]
                        ] + [(arq, arr) for _i, arq, arr in mismatches]
                        arquivos_limpos, fatias_iso = self._isolar_subgrupo_volumetrico(resultados_all)
                        np_array = np.ascontiguousarray(
                            _converter_fatia_para_int16(np.stack(fatias_iso, axis=0), is_mr=is_mr)
                        )
                        ds_ref = pydicom.dcmread(arquivos_limpos[0], stop_before_pixels=True, force=True)
                        sp_n, orig_n, direction = self._extrair_geometria_pydicom(ds_ref)
                        spacing, origin = list(sp_n), tuple(orig_n)
            else:
                # Fatia 0 inválida/RGB: fallback seguro por isolamento majoritário
                def _ler_fallback(arq: str) -> Tuple[str, Optional[np.ndarray]]:
                    arr_sl, used_fb = self._decodificar_fatia_1pass(arq)
                    if used_fb:
                        self._last_used_compressed_fallback = True
                    return arq, arr_sl

                with concurrent.futures.ThreadPoolExecutor() as executor:
                    resultados_fb = list(executor.map(_ler_fallback, arquivos_limpos))
                arquivos_limpos, fatias_fb = self._isolar_subgrupo_volumetrico(resultados_fb)
                np_array = np.ascontiguousarray(
                    _converter_fatia_para_int16(np.stack(fatias_fb, axis=0), is_mr=is_mr)
                )
                ds_ref = pydicom.dcmread(arquivos_limpos[0], stop_before_pixels=True, force=True)
                sp_n, orig_n, direction = self._extrair_geometria_pydicom(ds_ref)
                spacing, origin = list(sp_n), tuple(orig_n)

            # Z-spacing real calculado em 0 leituras extras a partir de z_pos já coletado!
            projecoes = [z_pos_por_arquivo[a] for a in arquivos_limpos if a in z_pos_por_arquivo]
            if len(projecoes) > 1:
                projecoes.sort()
                deltas_validos = [float(d) for d in np.diff(projecoes) if abs(float(d)) > 1e-4]
                if deltas_validos:
                    z_sp = float(np.median(deltas_validos))
                    if z_sp > 0.0:
                        spacing[2] = z_sp

        if len(spacing) < 3:
            spacing.extend([1.0] * (3 - len(spacing)))

        if not np_array.flags["C_CONTIGUOUS"]:
            np_array = np.ascontiguousarray(np_array)
        self._buffer_keep_alive = np_array

        # Auto-Windowing para RM (sem reabrir arquivo no disco)
        if propriedades.get("Modality") == "MR":
            try:
                descricao = str(propriedades.get("Description", ""))
                seq_type = MriSequenceClassifier.classificar(descricao)
                propriedades["SequenceType"] = seq_type
                logger.info("MR Auto-Windowing: seq=%s, desc='%s'", seq_type, descricao)

                if seq_type == "PHASE":
                    arr_tecido = np_array
                else:
                    try:
                        limiar = max(50, int(np.percentile(np_array, 10)))
                        arr_tecido = np_array[np_array > limiar]
                        if arr_tecido.size < 100:
                            arr_tecido = np_array
                    except Exception:
                        arr_tecido = np_array

                pcts = {
                    "T1": (1, 99),
                    "T2": (2, 95),
                    "FLAIR": (2, 96),
                    "DWI": (1, 99),
                    "ADC": (2, 98),
                    "PHASE": (2, 98),
                    "GENERIC": (2, 98),
                }
                p_lo, p_hi = pcts.get(seq_type, (2, 98))
                p_min = float(np.percentile(arr_tecido, p_lo))
                p_max = float(np.percentile(arr_tecido, p_hi))
                ww_calc = max(1.0, p_max - p_min)
                propriedades["WindowCenter"] = float((p_min + p_max) / 2.0)
                propriedades["WindowWidth"] = ww_calc
            except Exception as exc:
                logger.warning("Erro no Auto-Windowing MR: %s", exc)

        geom = VolumeGeometry.create(spacing=spacing, origin_lps=origin, direction_lps=direction)
        bundle = VolumeBundle(
            series_key=series_id or os.path.basename(prefixo),
            series_uid=str(propriedades.get("SeriesInstanceUID", "")),
            np_array=np_array,
            geometry=geom,
            metadata=propriedades,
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

        return bundle.vtk_image, bundle, bundle.np_array, propriedades


def verificar_integridade_fase(vtk_image: Any, nome_fase_esperada: str, series_id: str) -> Optional[str]:
    """
    Audita a média de Unidades Hounsfield (HU) no centro do volume para detectar
    inconsistências graves (ex: contraste/metal extremo ou ar puro em série marcada como Pré-Contraste).
    """
    try:
        scalars = vtk_image.GetPointData().GetScalars()
        if scalars is None:
            return None
        np_arr = numpy_support.vtk_to_numpy(scalars)
        dims = vtk_image.GetDimensions()
        np_vol = np_arr.reshape((dims[2], dims[1], dims[0]))

        cz, cy, cx = dims[2] // 2, dims[1] // 2, dims[0] // 2
        rz, ry, rx = 10, 10, 10

        sample = np_vol[
            max(0, cz - rz) : min(dims[2], cz + rz + 1),
            max(0, cy - ry) : min(dims[1], cy + ry + 1),
            max(0, cx - rx) : min(dims[0], cx + rx + 1),
        ]

        if sample.size == 0:
            return None

        media_hu = float(np.mean(sample))

        if nome_fase_esperada == "Pré-Contraste":
            if media_hu > 250.0:
                return (
                    f"ALERTA CLÍNICO: A série '{series_id}' identificada como Pré-Contraste apresenta "
                    f"densidade média atipicamente alta no centro ({media_hu:.1f} HU). "
                    f"Verifique se esta não é na verdade uma fase contrastada ou arterial."
                )
            elif media_hu < -900.0:
                return (
                    f"ALERTA DE VOLUME: A série '{series_id}' apresenta densidade média de ar puro "
                    f"({media_hu:.1f} HU) no centro. Possível falha de reconstrução ou exame vazio."
                )

        return None
    except Exception as exc:
        logger.debug("Erro na verificação de integridade de fase: %s", exc)
        return None
