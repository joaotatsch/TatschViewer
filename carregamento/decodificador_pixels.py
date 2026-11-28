# -*- coding: utf-8 -*-
"""
Decodificação 1-pass de pixels DICOM para buffer pré-alocado (`int16` em CT; `float32` /
`uint16` / `int32` / `int16` preservando precisão em RM/ADC/Philips ScaleSlope),
fast-path via `np.frombuffer` para sintaxes Little Endian sem compressão e fallback
comprimido via SimpleITK/GDCM.
"""
from __future__ import annotations

import concurrent.futures
import logging
import os
import threading
from collections import Counter
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from carregamento.fast_dicom_io import decodificar_fatia_raw_fast
from carregamento.mr_dtype_rescale import (
    DECODE_SPECIFIC_TAGS,
    aplicar_rescale_array as _aplicar_rescale_array,
    converter_fatia_para_dtype,
    converter_fatia_para_int16,  # noqa: F401 (re-export)
    decodificar_fatia_uncompressed_fast,
    escolher_dtype_volume,
    normalizar_volume_dtype,
    requer_promocao_dtype as _requer_promocao_dtype,
)
from carregamento.mr_series_split import extrair_b_value, extrair_echo_time, extrair_temporal_pos
from core.io_gate import wait_while_foreground_busy

logger = logging.getLogger(__name__)


def extrair_geometria_pydicom(ds: Any) -> Tuple[List[float], List[float], Tuple[float, ...]]:
    """Extrai spacing, origin LPS e direction 3x3 de um Dataset pydicom (2D, 3D ou Enhanced)."""
    spacing, origin = [1.0, 1.0, 1.0], [0.0, 0.0, 0.0]
    direction: Tuple[float, ...] = (1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0)

    ps = getattr(ds, "PixelSpacing", None)
    st = getattr(ds, "SpacingBetweenSlices", None) or getattr(ds, "SliceThickness", None)
    ipp, iop = getattr(ds, "ImagePositionPatient", None), getattr(ds, "ImageOrientationPatient", None)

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
        rx, ry, rz, cx, cy, cz = (float(v) for v in iop)
        r_vec, c_vec = np.array([rx, ry, rz], dtype=float), np.array([cx, cy, cz], dtype=float)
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


def extrair_propriedades_pydicom(ds: Any) -> Dict[str, Any]:
    props: Dict[str, Any] = {
        "Nome": "Desconhecido", "Inst": "", "Data": "", "Hora": "",
        "SeriesInstanceUID": "", "FrameOfReferenceUID": "",
    }
    if getattr(ds, "PatientName", None):
        props["Nome"] = str(ds.PatientName).replace("^", " ").strip()
    for attr, chave in (
        ("InstitutionName", "Inst"), ("StudyDate", "Data"), ("StudyTime", "Hora"),
        ("SeriesInstanceUID", "SeriesInstanceUID"), ("FrameOfReferenceUID", "FrameOfReferenceUID"),
        ("SeriesDescription", "Description"), ("ProtocolName", "ProtocolName"),
    ):
        val = getattr(ds, attr, None)
        if val:
            props[chave] = str(val).strip()
    if getattr(ds, "Modality", None):
        props["Modality"] = str(ds.Modality).strip().upper()
    for tag_w in ("WindowWidth", "WindowCenter"):
        w_val = getattr(ds, tag_w, None)
        if w_val not in (None, ""):
            try:
                props[tag_w] = float(w_val[0] if hasattr(w_val, "__iter__") and not isinstance(w_val, str) else w_val)
            except (TypeError, ValueError, IndexError):
                pass
    for fn, chave in ((extrair_b_value, "DiffusionBValue"), (extrair_echo_time, "EchoTime"), (extrair_temporal_pos, "TemporalPosition")):
        v = fn(ds)
        if v is not None:
            props[chave] = v
    return props


def decodificar_fatia_sitk_fallback(caminho: str) -> Optional[np.ndarray]:
    """Fallback transparente via SimpleITK/GDCM para sintaxes comprimidas (JPEG/JPEG2000/RLE)."""
    try:
        import SimpleITK as sitk

        r = sitk.ImageFileReader()
        r.SetFileName(caminho)
        array: np.ndarray = np.asarray(sitk.GetArrayFromImage(r.Execute()))
        if array.ndim in (3, 4) and array.shape[0] == 1:
            out_sl: np.ndarray = array[0]
            return out_sl
        return array
    except Exception as exc:
        logger.warning("Fallback SimpleITK falhou em '%s': %s", os.path.basename(caminho), exc)
        return None


def decodificar_fatia_1pass(
    caminho: str, out: Optional[np.ndarray] = None, *,
    decode_stats: Optional[Dict[str, Any]] = None, is_mr: Optional[bool] = None, try_raw_fast: bool = True,
) -> Tuple[Optional[np.ndarray], bool]:
    """Decodifica 1 fatia DICOM via fast-path binário `readinto` ou fallback pydicom/SimpleITK."""
    if try_raw_fast:
        raw_fast = decodificar_fatia_raw_fast(caminho, out=out, is_mr=is_mr)
        if raw_fast is not None:
            if decode_stats is not None:
                decode_stats["path"] = "fast_path_buffer"
            return raw_fast, False

    import pydicom

    try:
        ds = pydicom.dcmread(caminho, force=True, defer_size="1 KB", specific_tags=list(DECODE_SPECIFIC_TAGS))
        tsuid = getattr(getattr(ds, "file_meta", None), "TransferSyntaxUID", None)
        is_compressed = bool(getattr(tsuid, "is_compressed", False))
        mr_flag = bool(is_mr) if is_mr is not None else (str(getattr(ds, "Modality", "") or "").strip().upper() == "MR")

        if not is_compressed:
            fast = decodificar_fatia_uncompressed_fast(ds, is_mr=mr_flag, out=out)
            if fast is not None:
                if decode_stats is not None:
                    decode_stats["path"] = "fast_path_buffer"
                return fast, False
        try:
            raw = np.asarray(ds.pixel_array)
            if decode_stats is not None:
                decode_stats["path"] = "pydicom_compressed" if is_compressed else "pydicom_pixel_array"
        except Exception as exc_dec:
            if is_compressed:
                logger.debug("TransferSyntax comprimida (%s) em '%s'; fallback SimpleITK/GDCM: %s", tsuid, os.path.basename(caminho), exc_dec)
            if decode_stats is not None:
                decode_stats["path"] = "sitk_fallback"
            return decodificar_fatia_sitk_fallback(caminho), True

        if raw.ndim == 3 and raw.shape[0] == 1:
            raw = raw[0]
        if raw.ndim == 2:
            raw = _aplicar_rescale_array(raw, ds, is_mr=mr_flag)
        return raw, False
    except Exception:
        if decode_stats is not None:
            decode_stats["path"] = "sitk_fallback"
        return decodificar_fatia_sitk_fallback(caminho), True


def carregar_arquivo_unico_ou_multiframe(
    caminho: str, *, decode_stats: Optional[Dict[str, Any]] = None,
) -> Tuple[np.ndarray, List[float], Tuple[float, ...], Tuple[float, ...], bool]:
    """Carrega DICOM único (Enhanced/Multi-frame ou single-slice 2D) com fallback comprimido."""
    import pydicom

    ds_hdr = pydicom.dcmread(caminho, stop_before_pixels=True, force=True)
    is_mr = str(getattr(ds_hdr, "Modality", "") or "").strip().upper() == "MR"
    num_frames = 1
    try:
        nf_raw = getattr(ds_hdr, "NumberOfFrames", 1)
        if nf_raw not in (None, ""):
            num_frames = max(1, int(str(nf_raw).strip()))
    except (TypeError, ValueError):
        num_frames = 1

    tsuid = getattr(getattr(ds_hdr, "file_meta", None), "TransferSyntaxUID", None)
    is_compressed = bool(getattr(tsuid, "is_compressed", False))

    if not is_compressed:
        try:
            ds = pydicom.dcmread(caminho, force=True)
            fast = decodificar_fatia_uncompressed_fast(ds, is_mr=is_mr) if num_frames == 1 else None
            if fast is not None:
                sp, orig, dir_lps = extrair_geometria_pydicom(ds)
                if decode_stats is not None:
                    decode_stats["decode_path"] = "fast_path_buffer"
                return fast[np.newaxis, :, :], sp, tuple(orig), dir_lps, False
            arr = _normalizar_multiframe_array(np.asarray(ds.pixel_array), num_frames, dtype_rgb=np.float32)
            if arr.ndim == 3 and (num_frames == 1 or arr.shape[0] == num_frames):
                arr = _aplicar_rescale_array(arr, ds, is_mr=is_mr)
                sp, orig, dir_lps = extrair_geometria_pydicom(ds)
                if decode_stats is not None:
                    decode_stats["decode_path"] = "multiframe" if num_frames > 1 else "pydicom_pixel_array"
                return arr, sp, tuple(orig), dir_lps, False
        except Exception as exc:
            logger.debug("Fallback SimpleITK acionado para arquivo único/multi-frame: %s", exc)

    try:
        import SimpleITK as sitk

        img_sitk = sitk.ReadImage(caminho)
        arr = _normalizar_multiframe_array(sitk.GetArrayFromImage(img_sitk), num_frames, dtype_rgb=np.int16)
        if arr.ndim == 3 and (num_frames == 1 or arr.shape[0] == num_frames):
            spacing, origin, direction = list(img_sitk.GetSpacing()), tuple(float(v) for v in img_sitk.GetOrigin()), tuple(float(v) for v in img_sitk.GetDirection())
            if len(spacing) < 3:
                spacing.extend([1.0] * (3 - len(spacing)))
            if len(origin) < 3:
                origin = origin + (0.0,) * (3 - len(origin))
            if len(direction) == 4:
                direction = (direction[0], direction[1], 0.0, direction[2], direction[3], 0.0, 0.0, 0.0, 1.0)
            if decode_stats is not None:
                decode_stats["decode_path"] = "multiframe" if num_frames > 1 else "sitk_fallback"
            return arr, spacing, origin, direction, True
    except Exception as exc:
        logger.warning("SimpleITK falhou em arquivo único/multi-frame (%s); usando pydicom.", exc)

    ds = pydicom.dcmread(caminho, force=True)
    arr = _aplicar_rescale_array(_normalizar_multiframe_array(np.asarray(ds.pixel_array), num_frames, dtype_rgb=np.float32), ds, is_mr=is_mr)
    sp, orig, dir_lps = extrair_geometria_pydicom(ds)
    if decode_stats is not None:
        decode_stats["decode_path"] = "multiframe" if num_frames > 1 else ("pydicom_compressed" if is_compressed else "pydicom_pixel_array")
    return arr, sp, tuple(orig), dir_lps, True


def _normalizar_multiframe_array(arr: np.ndarray, num_frames: int, dtype_rgb: Any) -> np.ndarray:
    if arr.ndim == 2:
        return arr[np.newaxis, :, :]
    if arr.ndim == 4 and arr.shape[-1] in (3, 4):
        out4: np.ndarray = (0.299 * arr[..., 0] + 0.587 * arr[..., 1] + 0.114 * arr[..., 2]).astype(dtype_rgb)
        return out4
    if arr.ndim == 3 and arr.shape[-1] in (3, 4) and num_frames == 1:
        gray: np.ndarray = (0.299 * arr[..., 0] + 0.587 * arr[..., 1] + 0.114 * arr[..., 2]).astype(dtype_rgb)
        return gray[np.newaxis, :, :]
    return arr


def isolar_subgrupo_volumetrico(
    resultados_fatias: List[Tuple[str, Optional[np.ndarray]]]
) -> Tuple[List[str], List[np.ndarray]]:
    """Isola subgrupo volumétrico 2D majoritário em séries heterogêneas com RGB/dimensões mistas."""
    validas_2d: List[Tuple[str, np.ndarray]] = []
    fallback_rgb: List[Tuple[str, np.ndarray]] = []
    ignoradas_erro = 0
    for caminho, arr in resultados_fatias:
        if arr is None or arr.size == 0:
            ignoradas_erro += 1
        elif arr.ndim == 2:
            validas_2d.append((caminho, arr))
        elif arr.ndim == 3 and arr.shape[-1] in (3, 4):
            fallback_rgb.append((caminho, arr))
        else:
            ignoradas_erro += 1
    if validas_2d:
        shape_principal, qtd_principal = Counter(arr.shape for _, arr in validas_2d).most_common(1)[0]
        filtradas = [(c, a) for c, a in validas_2d if a.shape == shape_principal]
        descartadas = (len(validas_2d) - qtd_principal) + len(fallback_rgb) + ignoradas_erro
        if descartadas > 0:
            logger.warning("Série heterogênea: isolado shape=%s (%d fatias); %d ignorada(s).", shape_principal, qtd_principal, descartadas)
        return [c for c, _ in filtradas], [a for _, a in filtradas]
    if fallback_rgb:
        shape_rgb, _ = Counter(arr.shape for _, arr in fallback_rgb).most_common(1)[0]
        filtradas_rgb = [
            (c, (0.299 * a[..., 0] + 0.587 * a[..., 1] + 0.114 * a[..., 2]).astype(np.int16))
            for c, a in fallback_rgb if a.shape == shape_rgb
        ]
        return [c for c, _ in filtradas_rgb], [a for _, a in filtradas_rgb]
    raise ValueError("Nenhuma fatia DICOM válida pôde ser decodificada para a série solicitada.")


def decodificar_pilha_1pass(
    arquivos_limpos: List[str], ds_ref: Any, is_mr: bool, z_pos_por_arquivo: Dict[str, float],
    *, decode_stats: Optional[Dict[str, Any]] = None, is_prefetch: bool = False,
) -> Tuple[np.ndarray, List[float], Tuple[float, ...], Tuple[float, ...], List[str], bool]:
    """Lê fatias em 1 passagem em buffer pré-alocado preservando dtype preciso (`float32`/`uint16`/`int32`) em RM."""
    import pydicom

    used_compressed, path_counts, fb_lock, n_slices = False, Counter[str](), threading.Lock(), len(arquivos_limpos)
    ref_tsuid = getattr(getattr(ds_ref, "file_meta", None), "TransferSyntaxUID", None)
    try_raw_fast = not bool(getattr(ref_tsuid, "is_compressed", False))
    n_workers = 2 if is_prefetch else min(6, max(2, (os.cpu_count() or 4) // 2))

    def _dec(arq: str, out_buf: Optional[np.ndarray] = None) -> Tuple[Optional[np.ndarray], bool]:
        if is_prefetch:
            wait_while_foreground_busy()
        st: Dict[str, Any] = {}
        arr_r, fb_r = decodificar_fatia_1pass(arq, out=out_buf, decode_stats=st, is_mr=is_mr, try_raw_fast=try_raw_fast)
        with fb_lock:
            path_counts[str(st.get("path") or ("sitk_fallback" if fb_r else "fast_path_buffer"))] += 1
        return arr_r, fb_r

    fatia0, fb0 = _dec(arquivos_limpos[0])
    used_compressed = used_compressed or fb0
    mid_idx = n_slices // 2 if n_slices > 2 else -1
    fatia_mid: Optional[np.ndarray] = None
    if mid_idx > 0:
        fatia_mid, fb_mid = _dec(arquivos_limpos[mid_idx])
        used_compressed = used_compressed or fb_mid

    spacing_ref, origin_ref, direction = extrair_geometria_pydicom(ds_ref)
    spacing, origin = list(spacing_ref), tuple(origin_ref)

    if fatia0 is not None and fatia0.ndim == 2 and fatia0.size > 0:
        rows0, cols0 = int(fatia0.shape[0]), int(fatia0.shape[1])
        amostras_dtype = [fatia0]
        if fatia_mid is not None and fatia_mid.ndim == 2 and fatia_mid.shape == (rows0, cols0):
            amostras_dtype.append(fatia_mid)
        target_dtype = escolher_dtype_volume(amostras_dtype, is_mr=is_mr, ds_ref=ds_ref)

        volume_pre = np.empty((n_slices, rows0, cols0), dtype=target_dtype)
        volume_pre[0] = converter_fatia_para_dtype(fatia0, target_dtype)
        valid_mask = np.zeros(n_slices, dtype=bool)
        valid_mask[0] = True
        mismatches: List[Tuple[int, str, Optional[np.ndarray]]] = []
        promoted: List[Tuple[int, np.ndarray]] = []

        if mid_idx > 0:
            if fatia_mid is not None and fatia_mid.ndim == 2 and fatia_mid.shape == (rows0, cols0):
                volume_pre[mid_idx] = converter_fatia_para_dtype(fatia_mid, target_dtype)
                valid_mask[mid_idx] = True
            else:
                mismatches.append((mid_idx, arquivos_limpos[mid_idx], fatia_mid))

        restantes = [(i, a) for i, a in enumerate(arquivos_limpos) if i not in (0, mid_idx)]

        def _preencher_fatia(idx_arq: Tuple[int, str]) -> None:
            nonlocal used_compressed
            idx, arq = idx_arq
            dst_slice = volume_pre[idx]
            arr_sl, used_fb = _dec(arq, out_buf=dst_slice)
            if used_fb:
                with fb_lock:
                    used_compressed = True
            if arr_sl is dst_slice:
                valid_mask[idx] = True
                return
            if arr_sl is not None and arr_sl.ndim == 2 and arr_sl.shape == (rows0, cols0):
                if _requer_promocao_dtype(arr_sl, target_dtype, is_mr=is_mr):
                    with fb_lock:
                        promoted.append((idx, arr_sl))
                else:
                    volume_pre[idx] = converter_fatia_para_dtype(arr_sl, target_dtype)
                    valid_mask[idx] = True
            else:
                with fb_lock:
                    mismatches.append((idx, arq, arr_sl))

        if restantes:
            with concurrent.futures.ThreadPoolExecutor(max_workers=n_workers) as executor:
                list(executor.map(_preencher_fatia, restantes))

        if promoted:
            novo_dtype = escolher_dtype_volume([volume_pre[valid_mask], *(a for _, a in promoted)], is_mr=True)
            volume_pre = volume_pre.astype(novo_dtype, copy=True)
            for idx_p, arr_p in promoted:
                volume_pre[idx_p] = converter_fatia_para_dtype(arr_p, novo_dtype)
                valid_mask[idx_p] = True

        if not mismatches:
            np_array = volume_pre
        else:
            n_valid = int(np.sum(valid_mask))
            if n_valid >= len(mismatches):
                arquivos_limpos = [a for i, a in enumerate(arquivos_limpos) if valid_mask[i]]
                np_array = np.ascontiguousarray(volume_pre[valid_mask])
            else:
                resultados_all: List[Tuple[str, Optional[np.ndarray]]] = [
                    (arquivos_limpos[i], volume_pre[i]) for i in range(n_slices) if valid_mask[i]
                ] + [(arq, arr) for _i, arq, arr in mismatches]
                arquivos_limpos, fatias_iso = isolar_subgrupo_volumetrico(resultados_all)
                np_array = np.ascontiguousarray(normalizar_volume_dtype(np.stack(fatias_iso, axis=0), is_mr=is_mr))
                ds_ref = pydicom.dcmread(arquivos_limpos[0], stop_before_pixels=True, force=True)
                sp_n, orig_n, direction = extrair_geometria_pydicom(ds_ref)
                spacing, origin = list(sp_n), tuple(orig_n)
    else:
        def _ler_fallback(arq: str) -> Tuple[str, Optional[np.ndarray]]:
            nonlocal used_compressed
            arr_sl, used_fb = _dec(arq)
            if used_fb:
                with fb_lock:
                    used_compressed = True
            return arq, arr_sl

        with concurrent.futures.ThreadPoolExecutor(max_workers=n_workers) as executor:
            resultados_fb = list(executor.map(_ler_fallback, arquivos_limpos))
        arquivos_limpos, fatias_fb = isolar_subgrupo_volumetrico(resultados_fb)
        np_array = np.ascontiguousarray(normalizar_volume_dtype(np.stack(fatias_fb, axis=0), is_mr=is_mr))
        ds_ref = pydicom.dcmread(arquivos_limpos[0], stop_before_pixels=True, force=True)
        sp_n, orig_n, direction = extrair_geometria_pydicom(ds_ref)
        spacing, origin = list(sp_n), tuple(orig_n)

    if decode_stats is not None:
        dom = path_counts.most_common(1)[0][0] if path_counts else ("sitk_fallback" if used_compressed else "fast_path_buffer")
        decode_stats["decode_path"] = dom
        decode_stats["path_counts"] = dict(path_counts)

    projecoes = [z_pos_por_arquivo[a] for a in arquivos_limpos if a in z_pos_por_arquivo]
    if len(projecoes) > 1:
        projecoes.sort()
        deltas_validos = [float(d) for d in np.diff(projecoes) if abs(float(d)) > 1e-4]
        if deltas_validos:
            z_sp = float(np.median(deltas_validos))
            if z_sp > 0.0:
                spacing[2] = z_sp

    return np_array, spacing, origin, direction, arquivos_limpos, used_compressed
