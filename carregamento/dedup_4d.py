# -*- coding: utf-8 -*-
"""
Deduplicação 4D (multi-eco, fase/magnitude, pulos artificiais em Z), classificação de sequências
de RM (`MriSequenceClassifier`) e auto-windowing estatístico para séries MR.
"""
from __future__ import annotations

import concurrent.futures
import io
import logging
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from core.utils_profiling import profiler_time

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
        if "dwi" in desc or "b1000" in desc or "b0" in desc or "difus" in desc:
            return "DWI"
        if "flair" in desc or "stir" in desc:
            return "FLAIR"
        if "t2" in desc or "ffe" in desc or "tse" in desc:
            return "T2"
        if "t1" in desc or "mprage" in desc:
            return "T1"
        if "pha" in desc or "phase" in desc or "fase" in desc:
            return "PHASE"
        return "GENERIC"


def classificar_magnitude(img_type_str: str) -> bool:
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


def deduplicar_fatias_4d(
    arquivos: List[str],
    slice_index: Optional[Dict[str, Dict[str, Any]]] = None,
) -> Tuple[List[str], Dict[str, float], bool]:
    """
    Deduplica fatias 4D (multi-eco, Magnitude vs Fase/Real, duplicatas na mesma coordenada Z
    e pulos artificiais de volumes empilhados), reusando `slice_index` quando disponível.
    Retorna `(arquivos_limpos, z_pos_por_arquivo, reused_scan_index)`.
    """
    arquivos_limpos = list(arquivos)
    z_pos_por_arquivo: Dict[str, float] = {}
    reused_scan_index = False

    if len(arquivos_limpos) <= 1:
        return arquivos_limpos, z_pos_por_arquivo, reused_scan_index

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
                tags = [
                    "EchoNumbers",
                    "ImagePositionPatient",
                    "ImageOrientationPatient",
                    "InstanceNumber",
                    "ImageType",
                ]
                try:
                    with open(arquivo, "rb") as f:
                        chunk = f.read(4096)
                    ds = pydicom.dcmread(io.BytesIO(chunk), stop_before_pixels=True, force=True, specific_tags=tags)
                    if (
                        getattr(ds, "ImagePositionPatient", None) is None
                        or getattr(ds, "InstanceNumber", None) is None
                        or getattr(ds, "ImageOrientationPatient", None) is None
                    ):
                        raise ValueError("Tags essenciais ausentes nos primeiros 4KB.")
                except Exception:
                    ds = pydicom.dcmread(arquivo, stop_before_pixels=True, force=True, specific_tags=tags)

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
                        z_pos = (float(ipp[0]) * nx + float(ipp[1]) * ny + float(ipp[2]) * nz) / norm_n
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
                return (echo_num, z_pos, inst_num, classificar_magnitude(img_type_str), arquivo)
            except Exception:
                return (1, 0.0, 0, True, arquivo)

        if slice_index is not None and all(a in slice_index for a in arquivos_limpos):
            reused_scan_index = True
            entradas = [_ler_tags_dedup(a) for a in arquivos_limpos]
        else:
            with concurrent.futures.ThreadPoolExecutor() as executor:
                entradas = list(executor.map(_ler_tags_dedup, arquivos_limpos))

        for _e, zp, _ins, _mag, arq in entradas:
            z_pos_por_arquivo[arq] = zp

        n_total = len(entradas)
        if any(e[3] for e in entradas) and any(not e[3] for e in entradas):
            entradas = [e for e in entradas if e[3]]
            logger.info("[DEDUP IMAGETYPE] Mantendo Magnitude: %d de %d.", len(entradas), n_total)

        ecos_detectados = {e[0] for e in entradas}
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
            arquivos_limpos = [e[4] for e in sorted(entradas, key=lambda x: x[2])]
    except Exception as exc:
        logger.warning("Falha na deduplicação 4D: %s", exc)

    return arquivos_limpos, z_pos_por_arquivo, reused_scan_index


def aplicar_auto_window_mr_serie(np_array: np.ndarray, propriedades: Dict[str, Any]) -> None:
    """Estima WindowCenter/WindowWidth para sequências MR diretamente do volume em RAM."""
    if propriedades.get("Modality") != "MR":
        return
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
