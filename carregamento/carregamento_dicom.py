# -*- coding: utf-8 -*-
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
import SimpleITK as sitk
from vtkmodules.util import numpy_support

from core.session_cache import (
    enforce_session_cache_quota,
    get_session_volumes_dir,
    sanitize_cache_metadata,
)
from core.utils_profiling import profiler_time
from core.volume_bridge import (
    VolumeGeometry,
    numpy_to_sitk_image,
    numpy_to_vtk_image,
)

logger = logging.getLogger(__name__)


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


class CarregadorDicom:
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
        """Persiste o volume em (prefixo.raw, prefixo.json) de forma assíncrona, atômica e Zero-PHI."""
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

                with open(caminho_tmp, "wb", buffering=1024 * 1024) as f:
                    arr_contig.tofile(f)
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
        """Carrega (prefixo.raw + prefixo.json) via numpy.fromfile e VolumeBridge."""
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
    def _extrair_geometria_multiframe_pydicom(ds: Any) -> Tuple[List[float], List[float], Tuple[float, ...]]:
        """Extrai spacing, origin LPS e direction de um DICOM Enhanced/Multi-frame."""
        spacing = [1.0, 1.0, 1.0]
        origin = [0.0, 0.0, 0.0]
        direction: Tuple[float, ...] = (1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0)

        ps = getattr(ds, "PixelSpacing", None)
        st = getattr(ds, "SpacingBetweenSlices", None) or getattr(ds, "SliceThickness", None)
        ipp = getattr(ds, "ImagePositionPatient", None)
        iop = getattr(ds, "ImageOrientationPatient", None)

        # Tenta extrair de SharedFunctionalGroupsSequence / PerFrameFunctionalGroupsSequence (Enhanced DICOM)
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

    def _carregar_arquivo_unico_ou_multiframe(
        self, caminho: str
    ) -> Tuple[np.ndarray, List[float], Tuple[float, ...], Tuple[float, ...]]:
        """
        Carrega um arquivo DICOM único — suportando Enhanced/Multi-frame (`NumberOfFrames > 1`)
        e single-slice 2D, com fallback via pydicom caso SimpleITK não decodifique todos os frames.
        """
        import pydicom

        ds_hdr = pydicom.dcmread(caminho, stop_before_pixels=True, force=True)
        num_frames = 1
        try:
            nf_raw = getattr(ds_hdr, "NumberOfFrames", 1)
            if nf_raw not in (None, ""):
                num_frames = max(1, int(str(nf_raw).strip()))
        except (TypeError, ValueError):
            num_frames = 1

        try:
            img_sitk = sitk.ReadImage(caminho)
            arr = sitk.GetArrayFromImage(img_sitk)
            if arr.ndim == 2:
                arr = arr[np.newaxis, :, :]
            elif arr.ndim == 4 and arr.shape[-1] in (3, 4):
                # Multi-frame RGB -> luminância escalar para compatibilidade MPR/VTK
                arr = (0.299 * arr[..., 0] + 0.587 * arr[..., 1] + 0.114 * arr[..., 2]).astype(np.int16)
            elif arr.ndim == 3 and arr.shape[-1] in (3, 4) and num_frames == 1:
                # Single-slice RGB -> 2D escalar empilhado em Z=1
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
            logger.warning("SimpleITK falhou em arquivo único/multi-frame (%s); usando fallback pydicom.", exc)

        # Fallback completo via pydicom
        ds = pydicom.dcmread(caminho, force=True)
        arr = np.asarray(ds.pixel_array)
        if arr.ndim == 2:
            arr = arr[np.newaxis, :, :]
        elif arr.ndim == 4 and arr.shape[-1] in (3, 4):
            arr = (0.299 * arr[..., 0] + 0.587 * arr[..., 1] + 0.114 * arr[..., 2]).astype(np.float32)
        elif arr.ndim == 3 and arr.shape[-1] in (3, 4) and num_frames == 1:
            arr = (0.299 * arr[..., 0] + 0.587 * arr[..., 1] + 0.114 * arr[..., 2]).astype(np.float32)[np.newaxis, :, :]

        slope = float(getattr(ds, "RescaleSlope", 1.0) or 1.0)
        intercept = float(getattr(ds, "RescaleIntercept", 0.0) or 0.0)
        if slope != 1.0 or intercept != 0.0:
            arr = arr.astype(np.float32) * slope + intercept

        sp, orig, dir_lps = self._extrair_geometria_multiframe_pydicom(ds)
        return arr, sp, tuple(orig), dir_lps

    @staticmethod
    def _isolar_subgrupo_volumetrico(
        resultados_fatias: List[Tuple[str, Optional[np.ndarray]]]
    ) -> Tuple[List[str], List[np.ndarray]]:
        """
        Em séries heterogêneas (ex.: fatias 512x512 monocromáticas + capturas RGB
        ou dimensões divergentes no mesmo SeriesInstanceUID), isola o subgrupo
        volumétrico 2D monocromático majoritário em vez de abortar o exame.
        """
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

    @profiler_time
    def carregar_serie(
        self,
        diretorio_ou_arquivos: List[str],
        series_id: str = "",
        ignorar_cache: bool = False,
    ) -> Tuple[Any, Any, Any, Dict[str, Any]]:
        if not isinstance(diretorio_ou_arquivos, list) or not diretorio_ou_arquivos:
            raise ValueError("Passe uma lista não-vazia de arquivos DICOM.")

        # ─── FAST PATH: Cache Temporário de Sessão (Zero-PHI) ────────────────
        prefixo = self._caminho_cache_raw(diretorio_ou_arquivos, series_id)
        if not ignorar_cache:
            cache = self.carregar_cache_raw(prefixo)
            if cache is not None:
                vtk_image, np_array, meta = cache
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
                sitk_image = numpy_to_sitk_image(np_array, geom)
                props_hidratadas = self._hidratar_hud_em_ram(
                    diretorio_ou_arquivos[0], meta.get("propriedades", {})
                )
                vtk_image.SeriesInstanceUID = props_hidratadas.get("SeriesInstanceUID", "")
                return vtk_image, sitk_image, np_array, props_hidratadas

        # ─── DEDUPLICAÇÃO 4D ROBUSTA ─────────────────────────────────────────
        arquivos_limpos = list(diretorio_ou_arquivos)
        if len(arquivos_limpos) > 1:
            try:
                import pydicom

                def _ler_tags_dedup(arquivo: str) -> Tuple[int, float, int, bool, str]:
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
                        parts = [p.strip().upper() for p in img_type_str.split("\\")] if img_type_str else []
                        is_magnitude = True
                        if parts:
                            is_mag_part = any(p in ["M", "MAGNITUDE", "ADC", "DWI"] for p in parts) or any(
                                p.startswith("M_") for p in parts
                            )
                            is_phase_or_real = any(
                                p in ["R", "REAL", "P", "PHASE", "I", "IMAGINARY"] for p in parts
                            ) or any(p.startswith("R_") or p.startswith("P_") for p in parts)
                            if is_mag_part and not is_phase_or_real:
                                is_magnitude = True
                            elif is_phase_or_real:
                                is_magnitude = False

                        return (echo_num, z_pos, inst_num, is_magnitude, arquivo)
                    except Exception:
                        return (1, 0.0, 0, True, arquivo)

                entradas: List[Tuple[int, float, int, bool, str]] = []
                with concurrent.futures.ThreadPoolExecutor() as executor:
                    for res in executor.map(_ler_tags_dedup, arquivos_limpos):
                        entradas.append(res)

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
                for echo_num, z_pos, inst_num, is_magnitude, arquivo in entradas:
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

                n_unicos = len(mapa_z)
                logger.debug("[DEDUP 4D] Z únicos=%d / total=%d", n_unicos, len(diretorio_ou_arquivos))

                if n_unicos > 1:
                    arquivos_limpos = [v[1][1] for v in sorted(mapa_z.items(), key=lambda x: x[0])]
                else:
                    entradas_ord = sorted(entradas, key=lambda x: x[2])
                    arquivos_limpos = [e[4] for e in entradas_ord]
            except Exception as exc:
                logger.warning("Falha na deduplicação 4D: %s", exc)

        # ─── DECODIFICAÇÃO DICOM (Multi-frame / Single-slice / Volumétrica) ──
        if len(arquivos_limpos) == 1:
            np_array, spacing, origin, direction = self._carregar_arquivo_unico_ou_multiframe(arquivos_limpos[0])
        else:
            def _ler_fatia(caminho: str) -> Tuple[str, Optional[np.ndarray]]:
                try:
                    r = sitk.ImageFileReader()
                    r.SetFileName(caminho)
                    array = sitk.GetArrayFromImage(r.Execute())
                    if array.ndim == 3 and array.shape[0] == 1:
                        return caminho, array[0]
                    if array.ndim == 4 and array.shape[0] == 1:
                        return caminho, array[0]
                    return caminho, array
                except Exception as exc:
                    logger.warning("Falha ao decodificar fatia '%s': %s", os.path.basename(caminho), exc)
                    return caminho, None

            with concurrent.futures.ThreadPoolExecutor() as executor:
                resultados_fatias = list(executor.map(_ler_fatia, arquivos_limpos))

            arquivos_limpos, fatias = self._isolar_subgrupo_volumetrico(resultados_fatias)
            np_array = np.stack(fatias, axis=0)

            img0 = sitk.ReadImage(arquivos_limpos[0])
            spacing = list(img0.GetSpacing())
            origin = tuple(float(v) for v in img0.GetOrigin())
            direction = tuple(float(v) for v in img0.GetDirection())

            if len(direction) == 4:
                direction = (
                    direction[0], direction[1], 0.0,
                    direction[2], direction[3], 0.0,
                    0.0, 0.0, 1.0,
                )

        # Detecção de modalidade MR
        is_mr = False
        try:
            r_mod = sitk.ImageFileReader()
            r_mod.SetFileName(arquivos_limpos[0])
            r_mod.ReadImageInformation()
            if r_mod.HasMetaDataKey("0008|0060"):
                is_mr = "MR" in r_mod.GetMetaData("0008|0060").strip(" \0").upper()
        except Exception:
            pass

        # Cast seguro com np.clip contra overflow int16
        if not is_mr:
            if np_array.dtype != np.int16:
                np_array = np.clip(np_array, -32768, 32767).astype(np.int16)
        else:
            if np.issubdtype(np_array.dtype, np.floating):
                max_f = float(np_array.max())
                if max_f <= 10.0:
                    np_array = np_array * 1000.0
            if np_array.dtype == np.uint16:
                max_u16 = int(np_array.max())
                if max_u16 <= 32767:
                    np_array = np_array.astype(np.int16)
                else:
                    np_array = (np_array.astype(np.int32) >> 1).astype(np.int16)
            elif np_array.dtype != np.int16:
                np_array = np.clip(np_array, -32768, 32767).astype(np.int16)

        if len(spacing) < 3:
            spacing.extend([1.0] * (3 - len(spacing)))

        # Refinamento de Z-spacing real ao longo da normal para múltiplas fatias
        if len(arquivos_limpos) > 1:
            try:
                r0 = sitk.ImageFileReader()
                r0.SetFileName(arquivos_limpos[0])
                r0.ReadImageInformation()
                if r0.HasMetaDataKey("0020|0032") and r0.HasMetaDataKey("0020|0037"):
                    iop = np.array(r0.GetMetaData("0020|0037").split("\\"), dtype=float)
                    if len(iop) == 6:
                        vetor_normal = np.cross(iop[:3], iop[3:])
                        norm_vn = float(np.linalg.norm(vetor_normal))
                        if norm_vn > 1e-6:
                            vetor_normal = vetor_normal / norm_vn
                        else:
                            vetor_normal = np.array([0.0, 0.0, 1.0])

                        projecoes: List[float] = []
                        for arq in arquivos_limpos:
                            try:
                                r_meta = sitk.ImageFileReader()
                                r_meta.SetFileName(arq)
                                r_meta.ReadImageInformation()
                                if r_meta.HasMetaDataKey("0020|0032"):
                                    ipp_fatia = np.array(r_meta.GetMetaData("0020|0032").split("\\"), dtype=float)
                                    projecoes.append(float(np.dot(ipp_fatia, vetor_normal)))
                            except Exception:
                                pass

                        if len(projecoes) > 1:
                            projecoes.sort()
                            deltas = np.diff(projecoes)
                            deltas_validos = [float(d) for d in deltas if abs(float(d)) > 1e-4]
                            if deltas_validos:
                                z_spacing = float(np.median(deltas_validos))
                                if z_spacing > 0.0:
                                    spacing[2] = z_spacing
            except Exception as exc:
                logger.debug("Fallback de z-spacing mantido: %s", exc)

        if not np_array.flags["C_CONTIGUOUS"]:
            np_array = np.ascontiguousarray(np_array)
        self._buffer_keep_alive = np_array

        geom = VolumeGeometry.create(spacing=spacing, origin_lps=origin, direction_lps=direction)
        vtk_image = numpy_to_vtk_image(np_array, geom)
        sitk_image = numpy_to_sitk_image(np_array, geom)

        propriedades: Dict[str, Any] = {
            "Nome": "Desconhecido",
            "Inst": "",
            "Data": "",
            "Hora": "",
            "SeriesInstanceUID": "",
            "FrameOfReferenceUID": "",
        }
        try:
            r_meta = sitk.ImageFileReader()
            r_meta.SetFileName(arquivos_limpos[0])
            r_meta.ReadImageInformation()
            if r_meta.HasMetaDataKey("0010|0010"):
                propriedades["Nome"] = r_meta.GetMetaData("0010|0010").replace("^", " ").strip()
            if r_meta.HasMetaDataKey("0008|0080"):
                propriedades["Inst"] = r_meta.GetMetaData("0008|0080").strip()
            if r_meta.HasMetaDataKey("0008|0020"):
                propriedades["Data"] = r_meta.GetMetaData("0008|0020").strip()
            if r_meta.HasMetaDataKey("0008|0030"):
                propriedades["Hora"] = r_meta.GetMetaData("0008|0030").strip()
            if r_meta.HasMetaDataKey("0020|000e"):
                propriedades["SeriesInstanceUID"] = r_meta.GetMetaData("0020|000e").strip()
            if r_meta.HasMetaDataKey("0020|0052"):
                propriedades["FrameOfReferenceUID"] = r_meta.GetMetaData("0020|0052").strip()
            if r_meta.HasMetaDataKey("0008|0060"):
                propriedades["Modality"] = r_meta.GetMetaData("0008|0060").strip()

            # Auto-Windowing para RM
            if propriedades.get("Modality") == "MR":
                descricao = r_meta.GetMetaData("0008|103e").strip() if r_meta.HasMetaDataKey("0008|103e") else ""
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
            logger.warning("Erro ao ler metadados complementares da série: %s", exc)

        vtk_image.SeriesInstanceUID = propriedades.get("SeriesInstanceUID", "")

        self.salvar_cache_raw(
            np_array,
            geom.spacing,
            geom.to_vtk_origin_ras(),
            geom.direction_lps,
            propriedades,
            prefixo,
            origin_lps=geom.origin_lps,
        )

        return vtk_image, sitk_image, np_array, propriedades


def is_scout_ou_localizer_ou_secundario(caminho_arquivo: str) -> bool:
    try:
        reader = sitk.ImageFileReader()
        reader.SetFileName(caminho_arquivo)
        reader.ReadImageInformation()
        img_type = reader.GetMetaData("0008|0008").upper() if reader.HasMetaDataKey("0008|0008") else ""
        if "SCOUT" in img_type or "LOCALIZER" in img_type or "SECONDARY" in img_type or "SCREEN SAVE" in img_type:
            return True
        if not reader.HasMetaDataKey("0020|0037") or not reader.HasMetaDataKey("0020|0032"):
            return True
        return False
    except Exception:
        return True


def verificar_integridade_fase(
    vtk_image: Any, nome_fase_esperada: str, uid_solicitado: Optional[str] = None
) -> Optional[str]:
    """
    Extrai uma amostra tridimensional (11x11x11 voxels) do centro do volume,
    calcula a densidade média (HU) e valida se as regras clínicas estão satisfeitas.
    """
    scalars = vtk_image.GetPointData().GetScalars()
    if scalars is None:
        return "[ALERTA CRÍTICO] Nenhum escalar de voxel encontrado no volume VTK!"

    np_array = numpy_support.vtk_to_numpy(scalars)
    dims = vtk_image.GetDimensions()  # (Nx, Ny, Nz)
    np_volume = np_array.reshape((dims[2], dims[1], dims[0]))

    cz, cy, cx = dims[2] // 2, dims[1] // 2, dims[0] // 2
    rz, ry, rx = 5, 5, 5
    sample = np_volume[
        max(0, cz - rz) : min(dims[2], cz + rz + 1),
        max(0, cy - ry) : min(dims[1], cy + ry + 1),
        max(0, cx - rx) : min(dims[0], cx + rx + 1),
    ]

    media_hu = float(np.mean(sample)) if sample.size > 0 else 0.0
    uid_processado = getattr(vtk_image, "SeriesInstanceUID", "")
    if uid_solicitado is None:
        uid_solicitado = getattr(vtk_image, "requested_uid", "")

    uid_sol_clean = uid_solicitado.split("_")[0] if uid_solicitado else ""
    uid_proc_clean = uid_processado.split("_")[0] if uid_processado else ""

    alertas: List[str] = []
    if nome_fase_esperada == "Pré-Contraste" and media_hu > 150.0:
        alertas.append(
            f"Fase esperada é 'Pré-Contraste', mas densidade média estimada do centro é {media_hu:.2f} HU (> 150 HU). Risco de contraste injetado!"
        )
    if uid_sol_clean and uid_proc_clean and uid_sol_clean != uid_proc_clean:
        alertas.append(
            f"UID solicitado na UI ({uid_sol_clean}) diverge do UID processado no DICOM ({uid_proc_clean})!"
        )

    if alertas:
        return "[ALERTA CRÍTICO] " + " | ".join(alertas)
    return None
