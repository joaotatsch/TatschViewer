# -*- coding: utf-8 -*-
"""
Script reproduzível em tempo de desenvolvimento para baixar/converter atlas neuroanatômicos
e vasculares abertos reais no espaço estereotáxico **MNI152 2 mm** (`91×109×91` `(Z, Y, X)`)
e empacotar o ativo offline `assets/atlas_mni152.npz`.

Não faz parte do bundle de runtime (PyInstaller usa apenas `assets/atlas_mni152.npz`).
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import urllib.request
from pathlib import Path
from typing import Any, Dict, Iterable, Tuple

import numpy as np
import SimpleITK as sitk

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.atlas_catalog import LAYER_ARTERIAL, LAYER_ASPECTS, LAYER_NEURO_PENFIELD, list_layer_structures

MNI_SHAPE_ZYX: Tuple[int, int, int] = (91, 109, 91)
MNI_ORIGIN_RAS: Tuple[float, float, float] = (-90.0, -126.0, -72.0)
MNI_SPACING_MM: Tuple[float, float, float] = (2.0, 2.0, 2.0)
FORAMEN_MAGNUM_Z_MIN_MM: float = -56.0
DEFAULT_OUT_NPZ: Path = ROOT / "assets" / "atlas_mni152.npz"

SOURCES: Dict[str, str] = {
    "scct.nii": "https://raw.githubusercontent.com/neurolabusc/Clinical/master/scct.nii",
    "tpl_t1.nii.gz": "https://templateflow.s3.amazonaws.com/tpl-MNI152NLin6Asym/tpl-MNI152NLin6Asym_res-02_T1w.nii.gz",
    "tpl_brain_mask.nii.gz": "https://templateflow.s3.amazonaws.com/tpl-MNI152NLin6Asym/tpl-MNI152NLin6Asym_res-02_desc-brain_mask.nii.gz",
    "ho_cort_2mm.nii.gz": "https://neurovault.org/media/images/262/HarvardOxford-cort-maxprob-thr25-2mm.nii.gz",
    "ho_sub_2mm.nii.gz": "https://neurovault.org/media/images/262/HarvardOxford-sub-maxprob-thr25-2mm.nii.gz",
    "jhu_2mm.nii.gz": "https://neurovault.org/media/images/264/JHU-ICBM-labels-2mm.nii.gz",
    "cereb_2mm.nii.gz": "https://git.fmrib.ox.ac.uk/fsl/data_atlases/-/raw/master/Cerebellum/Cerebellum-MNIfnirt-maxprob-thr25-2mm.nii.gz",
    "arterial_l1.nii": "https://raw.githubusercontent.com/Chin-Fu-Liu/Arterial_Atlas/main/data/Atlas/ArterialAtlas.nii",
}

ATLAS_ATTRIBUTIONS: Tuple[Dict[str, str], ...] = (
    {"name": "Clinical Toolbox MNI152 CT Template (scct)", "authors": "Chris Rorden et al.", "license": "BSD-2-Clause", "url": "https://github.com/neurolabusc/Clinical"},
    {"name": "TemplateFlow MNI152NLin6Asym (T1w & Brain Mask)", "authors": "Ciric et al. / TemplateFlow", "license": "CC0-1.0", "url": "https://www.templateflow.org/"},
    {"name": "Harvard-Oxford Cortical & Subcortical Structural Atlases", "authors": "CMA / FMRIB (FSL)", "license": "FSL Open Academic", "url": "https://neurovault.org/collections/262/"},
    {"name": "JHU-ICBM-DTI-81 White-Matter Labels", "authors": "Mori et al., Johns Hopkins University (FSL)", "license": "FSL Open Academic", "url": "https://neurovault.org/collections/264/"},
    {"name": "Probabilistic Cerebellar Atlas (MNIfnirt)", "authors": "Diedrichsen et al. (FSL)", "license": "FSL Open Academic", "url": "https://git.fmrib.ox.ac.uk/fsl/data_atlases"},
    {"name": "Digital 3D Brain MRI Arterial Territories Atlas", "authors": "Liu et al., Scientific Data (2023), Johns Hopkins University", "license": "CC BY-SA 4.0", "url": "https://github.com/Chin-Fu-Liu/Arterial_Atlas"},
)


def _canonical_mni_reference() -> sitk.Image:
    """Grid canônico MNI152 2 mm em LPS onde `x_ras = -90 + 2*ix` (Esq < 0, Dir > 0)."""
    ref = sitk.Image((91, 109, 91), sitk.sitkFloat32)
    ref.SetSpacing(MNI_SPACING_MM)
    ref.SetOrigin((-MNI_ORIGIN_RAS[0], -MNI_ORIGIN_RAS[1], MNI_ORIGIN_RAS[2]))
    ref.SetDirection((-1.0, 0.0, 0.0, 0.0, -1.0, 0.0, 0.0, 0.0, 1.0))
    return ref


def download_sources(cache_dir: Path) -> Dict[str, Path]:
    """Baixa as fontes abertas para `cache_dir` (com reuso se já existirem localmente)."""
    cache_dir.mkdir(parents=True, exist_ok=True)
    paths: Dict[str, Path] = {}
    for fname, url in SOURCES.items():
        dst = cache_dir / fname
        if not dst.exists() or dst.stat().st_size == 0:
            print(f"Baixando {fname} de {url} ...")
            req = urllib.request.Request(url, headers={"User-Agent": "TatschViewer-AtlasBuilder/2.0"})
            with urllib.request.urlopen(req, timeout=90) as resp, open(dst, "wb") as fh:
                fh.write(resp.read())
        paths[fname] = dst
    return paths


def _resample_to_canonical(
    path: Path,
    ref: sitk.Image,
    *,
    is_label: bool,
    override_arterial_geom: bool = False,
) -> np.ndarray:
    img = sitk.ReadImage(str(path))
    if override_arterial_geom:
        # `ArterialAtlas.nii` (181x217x181, 1 mm) traz origem (0,0,0) no cabeçalho NIfTI.
        img.SetSpacing((1.0, 1.0, 1.0))
        img.SetOrigin((-90.0, 126.0, -72.0))
        img.SetDirection((1.0, 0.0, 0.0, 0.0, -1.0, 0.0, 0.0, 0.0, 1.0))
    interp = sitk.sitkNearestNeighbor if is_label else sitk.sitkLinear
    out_type = sitk.sitkUInt8 if is_label else sitk.sitkFloat32
    res = sitk.Resample(img, ref, sitk.Transform(), interp, 0.0, out_type)
    return np.ascontiguousarray(sitk.GetArrayFromImage(res))


def _cormack_to_hu(arr: np.ndarray) -> np.ndarray:
    """Converte o template `scct.nii` da escala Cormack (`clinical_c2h.m`) para HU reais."""
    k_dark, k_mid, k_scale = 900.0, 200.0, 10.0
    k_max = k_mid * (k_scale + 1.0)
    img = arr.astype(np.float32, copy=False) - k_dark
    out = img.copy()
    mid = (img > 0.0) & (img <= k_max)
    out[mid] = img[mid] / (k_scale + 1.0)
    high = img > k_max
    out[high] = img[high] - k_max + (k_max / (k_scale + 1.0))
    hu = out + (k_dark - 1024.0)
    return np.clip(np.rint(hu), -1024, 1500).astype(np.int16)


def _dilate_bool(mask: np.ndarray, radius: int = 1) -> np.ndarray:
    img = sitk.GetImageFromArray(mask.astype(np.uint8))
    dil = sitk.BinaryDilate(img, (int(radius), int(radius), int(radius)))
    return sitk.GetArrayFromImage(dil) > 0


def _ras_grids() -> Tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    nz, ny, nx = MNI_SHAPE_ZYX
    ox, oy, oz = MNI_ORIGIN_RAS
    sx, sy, sz = MNI_SPACING_MM
    z = (oz + np.arange(nz, dtype=np.float32) * sz)[:, None, None]
    y = (oy + np.arange(ny, dtype=np.float32) * sy)[None, :, None]
    x = (ox + np.arange(nx, dtype=np.float32) * sx)[None, None, :]
    return x, y, z, np.abs(x)


def _reconstruir_tronco_continuo(
    ho_c: np.ndarray, ho_s: np.ndarray, jhu: np.ndarray, cereb_m: np.ndarray,
    brain_mask: np.ndarray, t1_u8: np.ndarray, thalamus: np.ndarray,
    other_sub: np.ndarray, other_ic: np.ndarray, y: np.ndarray, z: np.ndarray, ax: np.ndarray,
) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """
    Reconstrui o tronco encefálico contínuo sem hiato entre tálamo e ponte integrando
    Harvard-Oxford Brain-Stem, pedúnculos cerebrais (`JHU-ICBM-DTI-81`) e parênquima
    mesencefálico T1w, dividindo Mesencéfalo/Ponte/Bulbo por planos oblíquos anatômicos.
    """
    z_pm = -19.0 - 0.28 * (y + 26.0)
    z_bp = -42.0 - 0.42 * (y + 30.0)
    ho_bs = (ho_s == 8) & (z >= FORAMEN_MAGNUM_Z_MIN_MM)
    cer_ped = np.isin(jhu, (15, 16)) & brain_mask & (z >= z_pm - 2.0) & (z <= 0.0)
    midbrain_env = (
        brain_mask & (ax <= 18.0) & (y >= -40.0) & (y <= -10.0) & (z >= z_pm - 2.0) & (z <= 2.0)
        & (~((ax <= 6.0) & (y > -12.0))) & (~((ax > 14.0) & (y < -28.0)))
        & (~cereb_m) & (~other_sub) & (~other_ic) & (ho_c == 0)
    )
    mid_seed = (ho_bs & (z >= z_pm - 2.0)) | cer_ped | (midbrain_env & (t1_u8 >= 118))
    mid_closed = sitk.GetArrayFromImage(
        sitk.BinaryMorphologicalClosing(sitk.GetImageFromArray(mid_seed.astype(np.uint8)), (1, 1, 1))
    ) > 0
    mid_bridge = mid_closed | (
        midbrain_env & _dilate_bool(thalamus, 1) & (z <= 0.0) & (z >= -6.0) & (y >= -30.0) & (y <= -12.0) & (ax <= 12.0) & (t1_u8 >= 75)
    )
    bs_raw = (ho_bs | (mid_bridge & midbrain_env)) & (~thalamus) & (~other_sub) & (~other_ic) & (z >= FORAMEN_MAGNUM_Z_MIN_MM)
    cc = sitk.RelabelComponent(sitk.ConnectedComponent(sitk.GetImageFromArray(bs_raw.astype(np.uint8))), sortByObjectSize=True)
    bs_clean = sitk.GetArrayFromImage(sitk.Equal(cc, 1)) > 0
    return bs_clean & (z >= z_pm), bs_clean & (z < z_pm) & (z >= z_bp), bs_clean & (z < z_bp)


def _build_neuro_penfield(
    ho_c: np.ndarray,
    ho_s: np.ndarray,
    jhu: np.ndarray,
    cereb: np.ndarray,
    brain_mask: np.ndarray,
    t1_u8: np.ndarray,
) -> np.ndarray:
    _x, y, z, ax = _ras_grids()
    mask = np.zeros(MNI_SHAPE_ZYX, dtype=np.uint8)

    # 1. Tálamo, Núcleos da Base reais (Harvard-Oxford Subcortical, voxel = XML index + 1) e Cerebelo
    cereb_m = (cereb > 0) & brain_mask
    thalamus = np.isin(ho_s, (4, 15)) & brain_mask
    caudate = np.isin(ho_s, (5, 16)) & brain_mask
    putamen = np.isin(ho_s, (6, 17)) & brain_mask
    pallidum = np.isin(ho_s, (7, 18)) & brain_mask
    other_sub = np.isin(ho_s, (3, 5, 6, 7, 9, 10, 11, 14, 16, 17, 18, 19, 20, 21))
    other_ic = np.isin(jhu, (17, 18, 19, 20, 21, 22))

    mesenc, ponte, bulbo = _reconstruir_tronco_continuo(
        ho_c, ho_s, jhu, cereb_m, brain_mask, t1_u8, thalamus, other_sub, other_ic, y, z, ax
    )

    mask[cereb_m] = 18
    mask[mesenc] = 15
    mask[ponte] = 16
    mask[bulbo] = 17
    mask[thalamus] = 14
    mask[caudate] = 8
    mask[putamen] = 9
    mask[pallidum] = 10

    # 3. Cápsula Interna real (JHU-ICBM-DTI-81) + somatotopia de Penfield
    alic = np.isin(jhu, (17, 18)) & brain_mask
    plic = np.isin(jhu, (19, 20)) & brain_mask
    rlic = np.isin(jhu, (21, 22)) & brain_mask
    deep_gm = thalamus | caudate | putamen | pallidum
    wm_or_ic = np.isin(ho_s, (1, 12)) | alic | plic
    genu_bridge = (_dilate_bool(alic, 1) & _dilate_bool(plic, 1)) & wm_or_ic & (~deep_gm)
    genu = genu_bridge | (alic & (y <= 1.0)) | (plic & (y >= -5.0))
    genu &= brain_mask & (~deep_gm)

    mask[alic & (~genu)] = 4
    mask[genu] = 5
    mask[(plic & (~genu)) & (y >= -15.0)] = 6
    mask[((plic & (~genu)) & (y < -15.0)) | (rlic & (y >= -26.0))] = 7

    # 4. Córtex primário real (Harvard-Oxford Cortical) + Homúnculo de Penfield em M1
    v1 = np.isin(ho_c, (24, 47, 48)) & brain_mask
    a1 = (ho_c == 45) & brain_mask
    s1 = (ho_c == 17) & brain_mask
    m1 = (ho_c == 7) & brain_mask

    mask[v1] = 12
    mask[a1] = 13
    mask[s1] = 11

    m1_mi = m1 & (ax <= 18.0) & (z >= 44.0)
    m1_face = m1 & ((z < 36.0) | ((ax > 46.0) & (z < 42.0)))
    m1_ms = m1 & (~m1_mi) & (~m1_face)
    mask[m1_mi] = 1
    mask[m1_ms] = 2
    mask[m1_face] = 3
    return mask


def _build_aspects(
    ho_c: np.ndarray,
    art: np.ndarray,
    neuro: np.ndarray,
    brain_mask: np.ndarray,
) -> np.ndarray:
    _x, y, z, _ax = _ras_grids()
    mask = np.zeros(MNI_SHAPE_ZYX, dtype=np.uint8)

    # Setor cortical da ACM no atlas arterial real (excluindo ínsula)
    acm_art = np.isin(art, (7, 8, 9, 10, 11, 12, 13, 14, 15, 16))
    acm_cort = (ho_c > 0) & (ho_c != 2) & acm_art & brain_mask

    gang = (z >= -16.0) & (z < 18.0)
    supra = (z >= 18.0) & (z <= 58.0)
    mask[acm_cort & gang & (y > 14.0)] = 5
    mask[acm_cort & gang & (y >= -22.0) & (y <= 14.0)] = 6
    mask[acm_cort & gang & (y < -22.0)] = 7
    mask[acm_cort & supra & (y > 14.0)] = 8
    mask[acm_cort & supra & (y >= -22.0) & (y <= 14.0)] = 9
    mask[acm_cort & supra & (y < -22.0)] = 10

    # Fita Insular real (Harvard-Oxford Insular Cortex = 2)
    mask[(ho_c == 2) & brain_mask] = 4
    # Núcleos e Cápsula Interna ASPECTS (C, L, IC)
    mask[neuro == 8] = 1
    mask[np.isin(neuro, (9, 10))] = 2
    mask[np.isin(neuro, (4, 5, 6, 7))] = 3
    return mask


def _build_arterial(
    art: np.ndarray,
    ho_c: np.ndarray,
    ho_s: np.ndarray,
    neuro: np.ndarray,
    brain_mask: np.ndarray,
) -> np.ndarray:
    _x, y, z, ax = _ras_grids()
    mask = np.zeros(MNI_SHAPE_ZYX, dtype=np.uint8)
    valid = brain_mask & (~np.isin(art, (31, 32)))  # exclui ventrículos

    aca = np.isin(art, (1, 2, 3, 4)) & valid
    acm_cort = np.isin(art, (7, 8, 9, 10, 11, 12, 13, 14, 15, 16)) & valid
    acm_lent = np.isin(art, (5, 6)) & valid
    acp = np.isin(art, (17, 18, 19, 20, 21, 22)) & valid
    acha = np.isin(art, (23, 24)) & valid
    vb = np.isin(art, (25, 26)) & valid
    sca = np.isin(art, (27, 28)) & valid
    inf_cb = np.isin(art, (29, 30)) & valid

    mask[aca] = 1
    mask[acm_cort] = 2
    mask[acm_lent] = 3
    mask[acp] = 4
    mask[acha] = 5
    mask[vb] = 6
    mask[sca] = 7

    aica = inf_cb & (((y + 52.0) + 0.45 * (ax - 22.0) + 0.30 * (z + 36.0)) >= 0.0) & (z >= -45.0) & (ax >= 11.0)
    pica = (inf_cb & (~aica)) | ((neuro == 17) & (ax >= 4.0) & (y <= -34.0))
    mask[aica] = 8
    mask[pica] = 9

    # Fronteira hemodinâmica real (Watershed ACA-ACM e ACM-ACP) no parênquima cortical/subcortical
    b_aca_acm = (_dilate_bool(aca, 1) & acm_cort) | (_dilate_bool(acm_cort, 1) & aca)
    b_acm_acp = (_dilate_bool(acm_cort, 1) & acp) | (_dilate_bool(acp, 1) & acm_cort)
    ws_tissue = ((ho_c > 0) | np.isin(ho_s, (1, 12))) & (z >= 0.0) & (~np.isin(neuro, (4, 5, 6, 7, 8, 9, 10, 14)))
    mask[(b_aca_acm | b_acm_acp) & ws_tissue & valid] = 10
    return mask


def _normalize_t1_u8(t1_f32: np.ndarray) -> np.ndarray:
    nz = t1_f32[t1_f32 > 0]
    if nz.size == 0:
        return np.zeros(MNI_SHAPE_ZYX, dtype=np.uint8)
    p1, p99 = (float(v) for v in np.percentile(nz, [1.0, 99.5]))
    scaled = np.clip((t1_f32 - p1) / max(1e-5, p99 - p1), 0.0, 1.0)
    return np.clip(np.rint(scaled * 255.0), 0, 255).astype(np.uint8)


def _center_of_largest_voxel_mm(mask_bin: np.ndarray) -> Tuple[float, float, float]:
    coords = np.argwhere(mask_bin)
    ox, oy, oz = MNI_ORIGIN_RAS
    sx, sy, sz = MNI_SPACING_MM
    pts = np.column_stack([ox + coords[:, 2] * sx, oy + coords[:, 1] * sy, oz + coords[:, 0] * sz])
    mean_pt = pts.mean(axis=0)
    idx_closest = int(np.argmin(np.sum((pts - mean_pt) ** 2, axis=1)))
    p = pts[idx_closest]
    return (round(float(p[0]), 1), round(float(p[1]), 1), round(float(p[2]), 1))


def validate_masks_and_catalog(masks: Dict[str, np.ndarray]) -> None:
    """Confirma que todas as 38 estruturas têm voxels positivos e reporta centroides fora da máscara."""
    _x, _y, _z, _ = _ras_grids()
    ox, oy, oz = MNI_ORIGIN_RAS
    sx, sy, sz = MNI_SPACING_MM
    for layer_id in (LAYER_NEURO_PENFIELD, LAYER_ASPECTS, LAYER_ARTERIAL):
        m = masks[layer_id]
        for st in list_layer_structures(layer_id):
            hit_vox = int(np.count_nonzero(m == st.label_id))
            if hit_vox == 0:
                raise RuntimeError(f"Estrutura vazia após mapeamento real: {layer_id}/{st.code}")
            cx, cy, cz = st.mni_centroid_mm
            pts_check: Iterable[Tuple[float, float, float]] = (
                [( -abs(cx), cy, cz), (abs(cx), cy, cz)] if st.bilateral else [(cx, cy, cz)]
            )
            ok = True
            for px, py, pz in pts_check:
                ix = int(round((px - ox) / sx))
                iy = int(round((py - oy) / sy))
                iz = int(round((pz - oz) / sz))
                if not (0 <= ix < 91 and 0 <= iy < 109 and 0 <= iz < 91) or int(m[iz, iy, ix]) != st.label_id:
                    ok = False
                    break
            if not ok:
                sub = (m == st.label_id) & (_x < 0.0) if st.bilateral else (m == st.label_id)
                if int(np.count_nonzero(sub)) == 0:
                    sub = m == st.label_id
                sug = _center_of_largest_voxel_mm(sub)
                print(f"[CENTROID_UPDATE] {layer_id} {st.code} ({st.mni_centroid_mm}) -> {sug} (voxels={hit_vox})")


def build_atlas_npz(out_path: Path = DEFAULT_OUT_NPZ, cache_dir: Path | None = None) -> Path:
    """Constrói `assets/atlas_mni152.npz` a partir dos atlas abertos reais em espaço MNI152 2 mm."""
    cdir = cache_dir or (Path(tempfile.gettempdir()) / "tatsch_atlas_sources")
    paths = download_sources(cdir)
    ref = _canonical_mni_reference()
    _x, _y, z, _ax = _ras_grids()

    bm_raw = _resample_to_canonical(paths["tpl_brain_mask.nii.gz"], ref, is_label=True) > 0
    brain_mask = bm_raw & (z >= FORAMEN_MAGNUM_Z_MIN_MM)

    ct_hu = _cormack_to_hu(_resample_to_canonical(paths["scct.nii"], ref, is_label=False))
    t1_u8 = _normalize_t1_u8(_resample_to_canonical(paths["tpl_t1.nii.gz"], ref, is_label=False))
    ho_c = _resample_to_canonical(paths["ho_cort_2mm.nii.gz"], ref, is_label=True)
    ho_s = _resample_to_canonical(paths["ho_sub_2mm.nii.gz"], ref, is_label=True)
    jhu = _resample_to_canonical(paths["jhu_2mm.nii.gz"], ref, is_label=True)
    cereb = _resample_to_canonical(paths["cereb_2mm.nii.gz"], ref, is_label=True)
    art = _resample_to_canonical(paths["arterial_l1.nii"], ref, is_label=True, override_arterial_geom=True)

    neuro = _build_neuro_penfield(ho_c, ho_s, jhu, cereb, brain_mask, t1_u8)
    aspects = _build_aspects(ho_c, art, neuro, brain_mask)
    arterial = _build_arterial(art, ho_c, ho_s, neuro, brain_mask)

    masks = {
        LAYER_NEURO_PENFIELD: neuro,
        LAYER_ASPECTS: aspects,
        LAYER_ARTERIAL: arterial,
    }
    validate_masks_and_catalog(masks)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(
        str(out_path),
        neuro_penfield=neuro,
        aspects=aspects,
        arterial=arterial,
        brain_mask=brain_mask.astype(np.uint8),
        ct_template_hu=ct_hu,
        t1_template=t1_u8,
        origin_ras=np.array(MNI_ORIGIN_RAS, dtype=np.float64),
        spacing_mm=np.array(MNI_SPACING_MM, dtype=np.float64),
        atlas_version=np.array("mni152_real_v2"),
        sources_json=np.array(json.dumps(list(ATLAS_ATTRIBUTIONS), ensure_ascii=False)),
    )
    print(f"Gerado {out_path} ({out_path.stat().st_size / 1024:.1f} KB)")
    return out_path


if __name__ == "__main__":
    build_atlas_npz()
