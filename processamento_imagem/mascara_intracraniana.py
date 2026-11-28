# -*- coding: utf-8 -*-
"""
Isolamento rápido da cavidade intracraniana (parênquima + líquor ventricular/cisternal)
e recorte pós-registro no espaço físico do paciente (`processamento_imagem/mascara_intracraniana.py`).

Características:
- Importação estritamente lazy de `SimpleITK`.
- Em CT: preserva parênquima e líquor (`-5 a 85 HU` com fechamento morfológico + preenchimento
  de cavidades internas para manter ventrículos e sulcos intactos), excluindo calota óssea
  (`> 110 HU`), seios da face/ar, pescoço e mesa do tomógrafo.
- Em MR: normalização robusta `[p2, p99]` e extração de foreground craniano.
- Gera máscara compactada de recorte (`np.packbits`) na grade exata do paciente para impedir
  qualquer vazamento de rótulos do Atlas sobre osso occipital, clivo, seio esfenoidal ou ar.
"""
from __future__ import annotations

from typing import Any, Optional, Tuple

import numpy as np

from core.atlas_mni_builder import MNI_ORIGIN_RAS, MNI_SPACING_MM
from core.task_runner import CancellationToken
from core.volume_bridge import VolumeGeometry

_MNI_ORIGIN_LPS: Tuple[float, float, float] = (
    -float(MNI_ORIGIN_RAS[0]),
    -float(MNI_ORIGIN_RAS[1]),
    float(MNI_ORIGIN_RAS[2]),
)
_MNI_DIRECTION_LPS: Tuple[float, ...] = (
    -1.0, 0.0, 0.0,
    0.0, -1.0, 0.0,
    0.0, 0.0, 1.0,
)


def mni_array_para_sitk(arr: np.ndarray) -> Any:
    """Converte volume NumPy `(91, 109, 91)` em espaço MNI152 RAS para `SimpleITK.Image` em DICOM LPS."""
    import SimpleITK as sitk

    img = sitk.GetImageFromArray(np.ascontiguousarray(arr))
    img.SetOrigin(_MNI_ORIGIN_LPS)
    img.SetSpacing(MNI_SPACING_MM)
    img.SetDirection(_MNI_DIRECTION_LPS)
    return img


def reamostrar_isotropico(
    sitk_img: Any,
    spacing_mm: float = 2.8,
    *,
    is_label: bool = False,
    default_value: float = 0.0,
) -> Any:
    """Reamostra temporariamente uma imagem 3D SimpleITK para grade isotrópica (`2.5–3.0 mm`)."""
    import SimpleITK as sitk

    iso = float(max(2.0, min(3.5, spacing_mm)))
    new_size = [
        max(8, int(round((float(sz) * float(sp)) / iso)))
        for sz, sp in zip(sitk_img.GetSize(), sitk_img.GetSpacing())
    ]
    interp = sitk.sitkNearestNeighbor if is_label else sitk.sitkLinear
    return sitk.Resample(
        sitk_img, new_size, sitk.Transform(), interp,
        sitk_img.GetOrigin(), (iso, iso, iso), sitk_img.GetDirection(),
        float(default_value), sitk_img.GetPixelID(),
    )


def _coords_z_fisicas_lps(sitk_img: Any, shape_zyx: Tuple[int, int, int]) -> np.ndarray:
    nz, ny, nx = shape_zyx
    oz = float(sitk_img.GetOrigin()[2])
    sx, sy, sz = (float(v) for v in sitk_img.GetSpacing())
    d = sitk_img.GetDirection()
    vx = (np.arange(nx, dtype=np.float32) * sx)[None, None, :]
    vy = (np.arange(ny, dtype=np.float32) * sy)[None, :, None]
    vz = (np.arange(nz, dtype=np.float32) * sz)[:, None, None]
    return np.asarray(oz + float(d[6]) * vx + float(d[7]) * vy + float(d[8]) * vz, dtype=np.float32)


def _maior_componente_conectado(sitk: Any, mask_u8: Any) -> Tuple[Any, int]:
    cc = sitk.ConnectedComponent(mask_u8)
    rel = sitk.RelabelComponent(cc, sortByObjectSize=True)
    largest = sitk.Cast(sitk.Equal(rel, 1), sitk.sitkUInt8)
    stats = sitk.StatisticsImageFilter()
    stats.Execute(largest)
    count = int(round(float(stats.GetSum())))
    del cc, rel, stats
    return largest, count


def isolar_conteudo_intracraniano(
    sitk_patient_iso: Any,
    modality: str = "CT",
    token: Optional[CancellationToken] = None,
) -> Tuple[Any, Any, int]:
    """
    Isola a cavidade intracraniana na grade isotrópica:
    - CT: parênquima + líquor (`-5 a 85 HU`), fechamento + fillhole preservando ventrículos/sulcos
      como marcos internos e bloqueando osso (`> 110 HU`), seios da face/ar, pescoço e mesa.
    - MR: normalização `[p2, p99]` e isolamento morfológico do foreground craniano.
    """
    import SimpleITK as sitk

    if token is not None:
        token.raise_if_cancelled()

    arr = sitk.GetArrayFromImage(sitk_patient_iso).astype(np.float32, copy=False)
    mod = str(modality or "CT").strip().upper()
    wz = _coords_z_fisicas_lps(sitk_patient_iso, (int(arr.shape[0]), int(arr.shape[1]), int(arr.shape[2])))

    if mod == "CT":
        bone = (arr > 300.0) & (arr < 2500.0)
        head_z_keep = np.ones(arr.shape, dtype=bool)
        if int(np.count_nonzero(bone)) >= 64:
            wz_bone = wz[bone]
            z_low, z_vertex = float(np.percentile(wz_bone, 1.0)), float(np.percentile(wz_bone, 99.2))
            if (z_vertex - z_low) > 170.0:
                head_z_keep = wz >= (z_vertex - 155.0)

        raw_mask = sitk.GetImageFromArray(((arr >= -5.0) & (arr <= 85.0) & head_z_keep).astype(np.uint8))
        raw_mask.CopyInformation(sitk_patient_iso)
        eroded = sitk.BinaryErode(raw_mask, (1, 1, 1))
        largest, count = _maior_componente_conectado(sitk, eroded)
        if count >= 150:
            closed = sitk.BinaryMorphologicalClosing(sitk.BinaryDilate(largest, (1, 1, 1)), (1, 1, 1))
            brain_mask = sitk.BinaryFillhole(closed)
            del closed
        else:
            largest, count = _maior_componente_conectado(sitk, raw_mask)
            if count < 100:
                soft = sitk.GetImageFromArray(((arr > -150.0) & (arr < 250.0) & head_z_keep).astype(np.uint8))
                soft.CopyInformation(sitk_patient_iso)
                largest, count = _maior_componente_conectado(sitk, soft)
                del soft
            brain_mask = sitk.BinaryFillhole(largest)
        del raw_mask, eroded, largest

        # Bloqueia estritamente osso (> 110 HU) e seios/ar externos (< -20 HU) após fechamento
        mask_np = (sitk.GetArrayFromImage(brain_mask) > 0) & (arr >= -20.0) & (arr <= 110.0) & head_z_keep
        brain_mask = sitk.GetImageFromArray(mask_np.astype(np.uint8))
        brain_mask.CopyInformation(sitk_patient_iso)

        voxels = int(np.count_nonzero(mask_np))
        norm = np.zeros(arr.shape, dtype=np.float32)
        if voxels > 0:
            norm[mask_np] = 0.15 + 0.85 * np.clip((arr[mask_np] + 5.0) / 90.0, 0.0, 1.0)
        fixed_brain = sitk.GetImageFromArray(norm)
        fixed_brain.CopyInformation(sitk_patient_iso)
        return fixed_brain, brain_mask, voxels

    p_low, p_high = (float(v) for v in np.percentile(arr, [2.0, 99.0]))
    norm_mr = np.clip((arr - p_low) / max(1e-5, p_high - p_low), 0.0, 1.0).astype(np.float32)
    fg = norm_mr > 0.12
    if int(np.count_nonzero(fg)) >= 64:
        wz_fg = wz[fg]
        z_low, z_vertex = float(np.percentile(wz_fg, 1.0)), float(np.percentile(wz_fg, 99.2))
        if (z_vertex - z_low) > 175.0:
            fg &= wz >= (z_vertex - 155.0)

    fg_img = sitk.GetImageFromArray(fg.astype(np.uint8))
    fg_img.CopyInformation(sitk_patient_iso)
    opened = sitk.BinaryMorphologicalOpening(fg_img, (1, 1, 1))
    largest, count = _maior_componente_conectado(sitk, opened)
    if count < 150:
        largest, count = _maior_componente_conectado(sitk, fg_img)
    brain_mask = sitk.BinaryFillhole(largest)
    del fg_img, opened, largest

    mask_np = sitk.GetArrayFromImage(brain_mask) > 0
    voxels = int(np.count_nonzero(mask_np))
    fixed_brain = sitk.GetImageFromArray(np.where(mask_np, np.maximum(norm_mr, 0.12), 0.0).astype(np.float32))
    fixed_brain.CopyInformation(sitk_patient_iso)
    return fixed_brain, brain_mask, voxels


def construir_mascara_recorte_paciente(
    np_array: np.ndarray,
    geometry: VolumeGeometry,
    modality: str,
    brain_mask_iso_sitk: Any,
) -> np.ndarray:
    """
    Constrói máscara binária compactada (`np.packbits`) na grade exata do paciente para recortar
    rótulos pós-registro e impedir vazamento sobre osso (`> 110 HU`), seios da face ou ar.
    """
    import SimpleITK as sitk

    nz, ny, nx = (int(np_array.shape[0]), int(np_array.shape[1]), int(np_array.shape[2]))
    dilated = sitk.BinaryDilate(brain_mask_iso_sitk, (1, 1, 1))
    res = sitk.Resample(
        dilated,
        [nx, ny, nz],
        sitk.Transform(),
        sitk.sitkNearestNeighbor,
        geometry.origin_lps,
        geometry.spacing,
        geometry.direction_lps,
        0,
        sitk.sitkUInt8,
    )
    clip_bool = sitk.GetArrayFromImage(res) > 0
    del dilated, res

    mod = str(modality or "CT").strip().upper()
    if mod == "CT":
        clip_bool &= (np_array >= -45) & (np_array <= 110)
    else:
        sub = np_array[::max(1, nz // 32), ::max(1, ny // 48), ::max(1, nx // 48)].astype(np.float32, copy=False)
        p_low, p_high = (float(v) for v in np.percentile(sub, [2.0, 99.0]))
        thresh = p_low + 0.08 * max(1e-5, p_high - p_low)
        clip_bool &= np_array > thresh

    return np.ascontiguousarray(np.packbits(clip_bool.ravel(order="C")))


def aplicar_recorte_intracraniano(mask_uint8: np.ndarray, clip_packed: Optional[np.ndarray]) -> np.ndarray:
    """Aplica o recorte intracraniano compactado sobre a máscara `uint8` reamostrada no paciente."""
    if clip_packed is None:
        return mask_uint8
    total = int(mask_uint8.size)
    if total == 0:
        return mask_uint8
    clip_bool = np.unpackbits(clip_packed, count=total).reshape(mask_uint8.shape).astype(bool, copy=False)
    out = np.where(clip_bool, mask_uint8, np.uint8(0))
    return np.ascontiguousarray(out, dtype=np.uint8)
