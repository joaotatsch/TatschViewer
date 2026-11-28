# -*- coding: utf-8 -*-
"""
Isolamento rápido da cavidade intracraniana com fechamento da base do crânio / forame magno
e recorte pós-registro no espaço físico do paciente (`processamento_imagem/mascara_intracraniana.py`).

Características:
- Importação estritamente lazy de `SimpleITK`.
- Em CT com calota óssea: enclausuramento morfológico 2D fatia-a-fatia dentro da tábua interna +
  detecção anatômica do forame magno, eliminando face, seios da face, rinofaringe e pescoço.
- Normalização CT-to-CT preservando contraste de ventrículos/sulcos/parênquima e tábua interna.
- Recorte `np.packbits` na grade exata do paciente com zero vazamento sobre osso ou abaixo da base.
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


def _eixo_si_volume(sitk_img: Any) -> Tuple[int, float]:
    """Retorna `(axis_zyx, sign)` correspondente à coordenada física Superior-Inferior (Z LPS)."""
    d = sitk_img.GetDirection()
    # Colunas i, j, k contribuem em Z via d[6], d[7], d[8] -> em NumPy (Z,Y,X) são índices (2,1,0)
    z_contribs = ((0, float(d[8])), (1, float(d[7])), (2, float(d[6])))
    best_ax, best_val = max(z_contribs, key=lambda item: abs(item[1]))
    return best_ax, (1.0 if best_val >= 0.0 else -1.0)


def _maior_componente_conectado(sitk: Any, mask_u8: Any) -> Tuple[Any, int]:
    cc = sitk.ConnectedComponent(mask_u8)
    rel = sitk.RelabelComponent(cc, sortByObjectSize=True)
    largest = sitk.Cast(sitk.Equal(rel, 1), sitk.sitkUInt8)
    stats = sitk.StatisticsImageFilter()
    stats.Execute(largest)
    count = int(round(float(stats.GetSum())))
    del cc, rel, stats
    return largest, count


def _detectar_corte_forame_magno(
    cand_bool: np.ndarray, wz: np.ndarray, sitk_img: Any, z_vertex: float
) -> np.ndarray:
    """
    Identifica o estreitamento anatômico do forame magno abaixo da fossa posterior (`z_vertex - 92 mm`)
    e bloqueia qualquer tecido mole inferior (rinofaringe/orofaringe/pescoço).
    """
    axis_si, _sign = _eixo_si_volume(sitk_img)
    sp = sitk_img.GetSpacing()
    voxel_area_mm2 = (float(sp[0]) * float(sp[1]) * float(sp[2])) / max(1.0, float(sp[2 - axis_si]))

    cand_m = np.moveaxis(cand_bool, axis_si, 0)
    wz_m = np.moveaxis(wz, axis_si, 0)
    n_sl = cand_m.shape[0]
    areas = np.array([int(np.count_nonzero(cand_m[k])) * voxel_area_mm2 for k in range(n_sl)], dtype=np.float32)
    z_slice = np.array([float(np.mean(wz_m[k])) for k in range(n_sl)], dtype=np.float32)

    order = np.argsort(z_slice)[::-1]  # vértex (topo) -> base
    max_area = float(np.max(areas)) if areas.size else 0.0
    if max_area <= 0.0:
        return wz >= (z_vertex - 144.0)

    min_seen = max_area
    passed_constriction = False
    z_cut = z_vertex - 144.0
    for idx in order:
        zk = float(z_slice[idx])
        ak = float(areas[idx])
        if zk > (z_vertex - 92.0):
            continue
        if zk < (z_vertex - 148.0):
            z_cut = max(z_cut, zk + 1.0)
            break
        if ak < max(260.0, 0.045 * max_area):
            z_cut = max(z_cut, zk + 1.0)
            break
        if ak < min_seen:
            min_seen = ak
            if ak < 0.28 * max_area:
                passed_constriction = True
        elif passed_constriction and ak > max(900.0, min_seen * 1.45):
            # Expansão súbita após estreitamento -> saiu do forame magno para partes moles cervicais
            z_cut = max(z_cut, zk + 1.0)
            break
    return wz >= z_cut


def mapear_ct_para_registro(
    hu_arr: np.ndarray,
    cavity_mask: np.ndarray,
    *,
    include_inner_table: bool = True,
    halo_mask: Optional[np.ndarray] = None,
) -> np.ndarray:
    """
    Normaliza HU de TC (`float32 [0, 1]`) destacando cavidade intracraniana (`[0.12, 0.72]`:
    ventrículos, líquor, parênquima) e tábua óssea interna/clivo (`[0.76, 1.00]`).
    """
    out = np.zeros(hu_arr.shape, dtype=np.float32)
    cav = np.asarray(cavity_mask, dtype=bool)
    if np.any(cav):
        out[cav] = 0.12 + 0.60 * np.clip((hu_arr[cav] + 15.0) / 100.0, 0.0, 1.0)
    if include_inner_table and halo_mask is not None:
        bone_halo = np.asarray(halo_mask, dtype=bool) & (~cav) & (hu_arr > 110.0) & (hu_arr < 2500.0)
        if np.any(bone_halo):
            out[bone_halo] = 0.76 + 0.24 * np.clip((hu_arr[bone_halo] - 110.0) / 800.0, 0.0, 1.0)
    return out


def _isolar_ct_intracraniano(sitk: Any, sitk_patient_iso: Any, arr: np.ndarray, wz: np.ndarray) -> Tuple[Any, Any, int]:
    bone = (arr > 220.0) & (arr < 2500.0)
    has_skull = int(np.count_nonzero(bone)) >= 120
    head_z_keep = np.ones(arr.shape, dtype=bool)
    z_vertex = float(np.percentile(wz, 99.0))

    if has_skull:
        wz_bone = wz[bone]
        z_low, z_vertex = float(np.percentile(wz_bone, 1.0)), float(np.percentile(wz_bone, 99.2))
        if (z_vertex - z_low) > 155.0:
            head_z_keep = wz >= (z_vertex - 144.0)

    raw_img = sitk.GetImageFromArray(((arr >= -5.0) & (arr <= 84.0) & head_z_keep).astype(np.uint8))
    raw_img.CopyInformation(sitk_patient_iso)

    # Erosão 2 voxels (~5–6 mm) desconecta órbitas, seios da face, couro cabeludo e rinofaringe
    eroded = sitk.BinaryErode(raw_img, (2, 2, 2))
    largest, count = _maior_componente_conectado(sitk, eroded)
    rad = 2
    if count < 180:
        eroded = sitk.BinaryErode(raw_img, (1, 1, 1))
        largest, count = _maior_componente_conectado(sitk, eroded)
        rad = 1

    if count >= 120:
        dil = sitk.BinaryDilate(largest, (rad, rad, rad))
        closed = sitk.BinaryMorphologicalClosing(dil, (1, 1, 1))
        brain_mask = sitk.BinaryFillhole(closed, fullyConnected=True)
        del dil, closed
    else:
        largest, count = _maior_componente_conectado(sitk, raw_img)
        if count < 100:
            soft = sitk.GetImageFromArray(((arr > -150.0) & (arr < 250.0) & head_z_keep).astype(np.uint8))
            soft.CopyInformation(sitk_patient_iso)
            largest, count = _maior_componente_conectado(sitk, soft)
            del soft
        brain_mask = sitk.BinaryFillhole(largest, fullyConnected=True)
    del raw_img, eroded, largest

    mask_np = (sitk.GetArrayFromImage(brain_mask) > 0) & (arr >= -25.0) & (arr <= 110.0) & head_z_keep
    if has_skull and int(np.count_nonzero(mask_np)) >= 120:
        foramen_keep = _detectar_corte_forame_magno(mask_np, wz, sitk_patient_iso, z_vertex)
        mask_np &= foramen_keep
        strict_img = sitk.GetImageFromArray(mask_np.astype(np.uint8))
        strict_img.CopyInformation(sitk_patient_iso)
        largest_s, cnt_s = _maior_componente_conectado(sitk, strict_img)
        if cnt_s >= 120:
            filled_s = sitk.BinaryFillhole(largest_s, fullyConnected=True)
            mask_np = (sitk.GetArrayFromImage(filled_s) > 0) & (arr >= -25.0) & (arr <= 110.0) & foramen_keep
            del filled_s
        del strict_img, largest_s

    brain_mask = sitk.GetImageFromArray(mask_np.astype(np.uint8))
    brain_mask.CopyInformation(sitk_patient_iso)
    halo_np: Optional[np.ndarray] = None
    if has_skull and int(np.count_nonzero(mask_np)) > 0:
        halo_np = sitk.GetArrayFromImage(sitk.BinaryDilate(brain_mask, (2, 2, 2))) > 0

    norm = mapear_ct_para_registro(arr, mask_np, include_inner_table=has_skull, halo_mask=halo_np)
    fixed_brain = sitk.GetImageFromArray(norm)
    fixed_brain.CopyInformation(sitk_patient_iso)
    return fixed_brain, brain_mask, int(np.count_nonzero(mask_np))


def isolar_conteudo_intracraniano(
    sitk_patient_iso: Any,
    modality: str = "CT",
    token: Optional[CancellationToken] = None,
) -> Tuple[Any, Any, int]:
    """
    Isola a cavidade intracraniana na grade isotrópica:
    - CT: enclausuramento ósseo 2D + corte de forame magno + preservação de ventrículos/sulcos.
    - MR: normalização `[p2, p99]` e isolamento morfológico do foreground craniano.
    """
    import SimpleITK as sitk

    if token is not None:
        token.raise_if_cancelled()

    arr = sitk.GetArrayFromImage(sitk_patient_iso).astype(np.float32, copy=False)
    mod = str(modality or "CT").strip().upper()
    wz = _coords_z_fisicas_lps(sitk_patient_iso, (int(arr.shape[0]), int(arr.shape[1]), int(arr.shape[2])))

    if mod == "CT":
        return _isolar_ct_intracraniano(sitk, sitk_patient_iso, arr, wz)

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
    rótulos pós-registro sem dilatar inferiormente abaixo do forame magno e bloqueando osso/ar.
    """
    import SimpleITK as sitk

    nz, ny, nx = (int(np_array.shape[0]), int(np_array.shape[1]), int(np_array.shape[2]))
    axis_si, _sign = _eixo_si_volume(brain_mask_iso_sitk)
    rad = [1, 1, 1]
    rad[2 - axis_si] = 0  # Não dilatar inferior/superior além do corte do forame magno!
    dilated = sitk.BinaryDilate(brain_mask_iso_sitk, tuple(rad))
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
