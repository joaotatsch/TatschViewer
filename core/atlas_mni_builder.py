# -*- coding: utf-8 -*-
"""
Gerador reproduzível e carregador sob demanda das máscaras 3D `uint8` do Atlas Educativo
no espaço estereotáxico padrão **MNI152 2 mm** (`91×109×91` em ordem `(Z, Y, X)`,
origem RAS `(-90, -126, -72)`, espaçamento `(2.0, 2.0, 2.0)` mm).

Referências estereotáxicas abertas/públicas:
- ICBM152 / MNI152 2mm space (Harvard-Oxford Cortical & Subcortical / AAL landmarks)
- Territórios arteriais cerebrais de Tatu et al. / MNI152 vascular templates
- Mapa ASPECTS padronizado nos níveis ganglionar e supraganglionar (Barber et al.)
"""
from __future__ import annotations

import logging
import os
import sys
from typing import Dict, Optional, Tuple

import numpy as np

from core.atlas_catalog import LAYER_ARTERIAL, LAYER_ASPECTS, LAYER_NEURO_PENFIELD

logger = logging.getLogger(__name__)

# Grade canônica MNI152 2 mm em ordem NumPy (Z, Y, X) — exatamente 91x109x91 voxels
MNI_SHAPE_ZYX: Tuple[int, int, int] = (91, 109, 91)
MNI_ORIGIN_RAS: Tuple[float, float, float] = (-90.0, -126.0, -72.0)
MNI_SPACING_MM: Tuple[float, float, float] = (2.0, 2.0, 2.0)

# Caixa encefálica canônica MNI152 (mm RAS) alinhada ao envelope exato das máscaras (136×172×138 mm)
MNI_BRAIN_BOUNDS_RAS: Tuple[float, float, float, float, float, float] = (
    -68.0, 68.0,    # X: L -> R (136 mm)
    -100.0, 72.0,   # Y: P -> A (172 mm)
    -60.0, 78.0,    # Z: I -> S (138 mm)
)

_ATLAS_REL_PATH: Tuple[str, ...] = ("assets", "atlas", "mni152_atlas_v1.npz")
_ATLAS_CACHE: Optional[Dict[str, np.ndarray]] = None
_MNI_TEMPLATE_CACHE: Optional[np.ndarray] = None


def resolver_caminho_atlas_npz() -> Optional[str]:
    """Localiza `assets/atlas/mni152_atlas_v1.npz` tanto em desenvolvimento quanto no PyInstaller."""
    bases = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        bases.append(str(meipass))
    bases.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    bases.append(os.getcwd())
    for base in bases:
        cand = os.path.join(base, *_ATLAS_REL_PATH)
        if os.path.exists(cand):
            return cand
    return None


def _ellipsoid(
    ax: np.ndarray, y: np.ndarray, z: np.ndarray,
    cx: float, cy: float, cz: float, rx: float, ry: float, rz: float,
) -> np.ndarray:
    res: np.ndarray = ((ax - cx) / rx) ** 2 + ((y - cy) / ry) ** 2 + ((z - cz) / rz) ** 2 <= 1.0
    return res


def _build_brain_envelopes(
    ax: np.ndarray, y: np.ndarray, z: np.ndarray
) -> Tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Cria envelopes estereotáxicos MNI152 de encéfalo supratentorial, córtex, tronco e cerebelo."""
    # Envelope hemisférico cerebral (dois hemisférios levemente separados pela fissura inter-hemisférica)
    cerebrum = _ellipsoid(ax, y, z, 0.0, -14.0, 12.0, 69.0, 86.0, 66.0) & (z >= -22.0)
    # Exclui fossa posterior inferior para o cérebro (tentório inclinado de y=-36,z=-14 até y=-96,z=-12)
    tentorium_z = -14.0 + 0.06 * (y + 50.0)
    supratentorial = cerebrum & ((y > -32.0) | (z >= tentorium_z))
    # Corta base frontal/temporal realista
    supratentorial &= ~((y > 12.0) & (z < -16.0))
    supratentorial &= ~((y <= 12.0) & (y > -36.0) & (ax < 18.0) & (z < -10.0))

    # Casca cortical externa (~14 mm de espessura)
    inner_wm = _ellipsoid(ax, y, z, 0.0, -14.0, 12.0, 54.0, 71.0, 52.0)
    cortex_shell = supratentorial & (~inner_wm | (ax <= 12.0))

    # Tronco encefálico (mesencéfalo + ponte + bulbo)
    midbrain = _ellipsoid(ax, y, z, 0.0, -22.0, -12.0, 15.0, 11.0, 9.0)
    pons = _ellipsoid(ax, y, z, 0.0, -24.0, -30.0, 18.0, 13.0, 11.0)
    medulla = _ellipsoid(ax, y, z, 0.0, -34.0, -49.0, 10.5, 9.5, 11.0)
    brainstem = midbrain | pons | medulla

    # Cerebelo (bilateral + vérmis na fossa posterior)
    cerebellum = (
        (_ellipsoid(ax, y, z, 26.0, -62.0, -34.0, 29.0, 25.0, 22.0)
         | _ellipsoid(ax, y, z, 0.0, -58.0, -30.0, 14.0, 20.0, 18.0))
        & ~brainstem
        & (z <= -10.0)
        & (y <= -32.0)
    )
    return supratentorial, cortex_shell, brainstem, cerebellum


def _build_neuro_penfield_mask(
    ax: np.ndarray, y: np.ndarray, z: np.ndarray,
    supratentorial: np.ndarray, cortex_shell: np.ndarray, cerebellum: np.ndarray,
) -> np.ndarray:
    mask = np.zeros(MNI_SHAPE_ZYX, dtype=np.uint8)

    # Tronco e Cerebelo (labels 15..18)
    mask[cerebellum] = 18
    mask[_ellipsoid(ax, y, z, 0.0, -34.0, -49.0, 10.5, 9.5, 11.0)] = 17  # Bulbo
    mask[_ellipsoid(ax, y, z, 0.0, -24.0, -30.0, 18.0, 13.0, 11.0)] = 16  # Ponte
    mask[_ellipsoid(ax, y, z, 0.0, -22.0, -12.0, 15.0, 11.0, 9.0)] = 15   # Mesencéfalo

    # Tálamo (14) e Núcleos da Base (8 Caudado, 9 Putâmen, 10 Globo Pálido)
    thalamus = _ellipsoid(ax, y, z, 11.5, -18.0, 7.0, 8.5, 13.5, 9.0) & (ax >= 3.0)
    caudate = (
        _ellipsoid(ax, y, z, 13.0, 13.0, 9.0, 6.0, 10.5, 10.0)
        | _ellipsoid(ax, y, z, 14.0, -4.0, 18.0, 4.5, 14.0, 5.5)
    ) & (ax >= 6.0)
    putamen = _ellipsoid(ax, y, z, 27.0, 0.0, 2.0, 6.5, 15.5, 10.5)
    globus_pallidus = _ellipsoid(ax, y, z, 18.5, -2.0, -1.5, 5.0, 8.0, 6.5)

    mask[thalamus] = 14
    mask[caudate] = 8
    mask[putamen] = 9
    mask[globus_pallidus] = 10

    # Cápsula Interna com somatotopia estilo Homúnculo de Penfield (4..7)
    ic_z = (z >= -4.0) & (z <= 17.0)
    ic_ant = ic_z & (ax >= 13.0) & (ax <= 23.0) & (y >= 3.0) & (y <= 21.0) & ~caudate & ~putamen & ~globus_pallidus
    ic_genu = ic_z & (ax >= 11.0) & (ax <= 20.0) & (y >= -4.0) & (y < 3.0) & ~caudate & ~globus_pallidus & ~thalamus
    ic_post_ms = ic_z & (ax >= 16.0) & (ax <= 25.0) & (y >= -14.0) & (y < -4.0) & ~thalamus & ~putamen & ~globus_pallidus
    ic_post_mi = ic_z & (ax >= 18.0) & (ax <= 27.0) & (y >= -25.0) & (y < -14.0) & ~thalamus & ~putamen
    mask[ic_ant] = 4
    mask[ic_genu] = 5
    mask[ic_post_ms] = 6
    mask[ic_post_mi] = 7

    # Áreas Corticais Primárias: V1 (12), A1 (13), S1 (11) e M1 Penfield (1..3)
    v1 = supratentorial & (ax <= 20.0) & (y >= -100.0) & (y <= -68.0) & (z >= -10.0) & (z <= 20.0)
    a1 = supratentorial & (ax >= 36.0) & (ax <= 62.0) & (y >= -32.0) & (y <= -10.0) & (z >= 2.0) & (z <= 16.0)
    mask[v1] = 12
    mask[a1] = 13

    # Sulco central estereotáxico inclinado: y_cs(z) ≈ -28 + 0.42 * (64 - z) -> mais anterior em z baixo
    y_cs = -26.0 + 0.42 * (64.0 - z)
    s1 = cortex_shell & (z >= 18.0) & (y >= y_cs - 15.0) & (y < y_cs)
    m1_band = cortex_shell & (z >= 16.0) & (y >= y_cs) & (y <= y_cs + 15.0)
    mask[s1] = 11
    mask[m1_band & (ax <= 16.0) & (z >= 46.0)] = 1                     # M1 MI/Tronco (paracentral)
    mask[m1_band & (ax > 16.0) & (ax <= 46.0) & (z >= 40.0)] = 2       # M1 MS/Mão (hand knob)
    mask[m1_band & (ax > 42.0) & (z >= 16.0) & (z < 46.0)] = 3         # M1 Face/Orofaringe

    return mask


def _build_aspects_mask(
    ax: np.ndarray, y: np.ndarray, z: np.ndarray,
    supratentorial: np.ndarray, cortex_shell: np.ndarray, neuro_mask: np.ndarray,
) -> np.ndarray:
    mask = np.zeros(MNI_SHAPE_ZYX, dtype=np.uint8)

    # Território cortical ACM lateral (exclui faixa medial da ACA e occipital medial da ACP)
    acm_cort = cortex_shell & (ax >= 22.0) & (y >= -64.0) & (y <= 56.0)
    gang_z = (z >= -6.0) & (z < 18.0)
    supra_z = (z >= 18.0) & (z <= 52.0)

    # Corticais M1-M3 (nível ganglionar) e M4-M6 (supraganglionar)
    mask[acm_cort & gang_z & (y > 16.0)] = 5                 # M1
    mask[acm_cort & gang_z & (y >= -22.0) & (y <= 16.0)] = 6  # M2
    mask[acm_cort & gang_z & (y < -22.0)] = 7                # M3
    mask[acm_cort & supra_z & (y > 16.0)] = 8                # M4
    mask[acm_cort & supra_z & (y >= -22.0) & (y <= 16.0)] = 9  # M5
    mask[acm_cort & supra_z & (y < -22.0)] = 10              # M6

    # Fita Insular (4 = I)
    insula = supratentorial & (ax >= 32.0) & (ax <= 44.0) & (y >= -18.0) & (y <= 22.0) & (z >= -8.0) & (z <= 18.0)
    mask[insula] = 4

    # Subcorticais ASPECTS: C (1), L (2), IC (3)
    mask[neuro_mask == 8] = 1                                       # Caudado (C)
    mask[(neuro_mask == 9) | (neuro_mask == 10)] = 2                # Lentiforme (L)
    mask[np.isin(neuro_mask, (4, 5, 6, 7))] = 3                     # Cápsula Interna (IC)
    return mask


def _build_arterial_mask(
    ax: np.ndarray, y: np.ndarray, z: np.ndarray,
    supratentorial: np.ndarray, brainstem: np.ndarray, cerebellum: np.ndarray, neuro_mask: np.ndarray,
) -> np.ndarray:
    mask = np.zeros(MNI_SHAPE_ZYX, dtype=np.uint8)

    # 1. Supratentorial base: ACM cortical (2), ACA medial (1), ACP posterior/medial-temporal/tálamo (4)
    mask[supratentorial] = 2
    aca_zone = supratentorial & (
        ((ax <= 22.0) & (y >= -46.0))
        | ((ax <= 26.0) & (y >= 24.0) & (z >= -12.0))
        | ((ax <= 20.0) & (y >= -58.0) & (z >= 36.0))
    )
    acp_zone = supratentorial & (
        (y <= -58.0)
        | ((y <= -38.0) & (ax <= 36.0) & (z <= 22.0))
        | ((y <= -8.0) & (ax <= 32.0) & (z <= -4.0))
    )
    mask[aca_zone] = 1
    mask[acp_zone] = 4

    # 2. Zonas Limítrofes / Watershed (10): faixas de transição ACA-ACM e ACM-ACP
    ws_aca_acm = supratentorial & (ax >= 19.0) & (ax <= 27.0) & (y >= -48.0) & (y <= 34.0) & (z >= 26.0)
    ws_acm_acp = supratentorial & (y >= -64.0) & (y <= -52.0) & (ax >= 22.0) & (z >= 0.0) & (z <= 48.0)
    mask[ws_aca_acm | ws_acm_acp] = 10

    # 3. Ramos profundos: Lenticuloestriados da ACM (3), Coroideia Anterior (5), Tálamo -> ACP (4)
    mask[np.isin(neuro_mask, (4, 5, 6, 8, 9))] = 3
    mask[(neuro_mask == 7) | (neuro_mask == 10)] = 5
    mask[neuro_mask == 14] = 4

    # 4. Fossa posterior: Vertebrobasilar/Pontinas (6), SCA (7), AICA (8), PICA (9)
    mask[brainstem] = 6
    mask[cerebellum & (z >= -26.0)] = 7                                           # SCA (superior)
    mask[cerebellum & (z < -26.0) & (z >= -40.0) & (y >= -54.0)] = 8              # AICA (anterolateral)
    mask[cerebellum & ((z < -40.0) | ((z < -26.0) & (y < -54.0)))] = 9            # PICA (posteroinferior)
    # Bulbo dorsolateral -> PICA (Síndrome de Wallenberg)
    mask[(neuro_mask == 17) & (ax >= 4.0) & (y <= -34.0)] = 9
    return mask


def gerar_mascaras_mni152() -> Dict[str, np.ndarray]:
    """Gera as 3 máscaras 3D `uint8` no espaço MNI152 2 mm (`91×109×91`)."""
    nz, ny, nx = MNI_SHAPE_ZYX
    ox, oy, oz = MNI_ORIGIN_RAS
    sx, sy, sz = MNI_SPACING_MM
    z_coords = (oz + np.arange(nz, dtype=np.float32) * sz)[:, None, None]
    y_coords = (oy + np.arange(ny, dtype=np.float32) * sy)[None, :, None]
    x_coords = (ox + np.arange(nx, dtype=np.float32) * sx)[None, None, :]
    ax = np.abs(x_coords)

    supratentorial, cortex_shell, brainstem, cerebellum = _build_brain_envelopes(ax, y_coords, z_coords)
    neuro_mask = _build_neuro_penfield_mask(ax, y_coords, z_coords, supratentorial, cortex_shell, cerebellum)
    aspects_mask = _build_aspects_mask(ax, y_coords, z_coords, supratentorial, cortex_shell, neuro_mask)
    arterial_mask = _build_arterial_mask(ax, y_coords, z_coords, supratentorial, brainstem, cerebellum, neuro_mask)

    return {
        LAYER_NEURO_PENFIELD: neuro_mask,
        LAYER_ASPECTS: aspects_mask,
        LAYER_ARTERIAL: arterial_mask,
    }


def salvar_atlas_mni152_npz(caminho_destino: str) -> str:
    """Gera e salva o arquivo compacto `mni152_atlas_v1.npz`."""
    mascaras = gerar_mascaras_mni152()
    os.makedirs(os.path.dirname(os.path.abspath(caminho_destino)), exist_ok=True)
    np.savez_compressed(
        caminho_destino,
        neuro_penfield=mascaras[LAYER_NEURO_PENFIELD],
        aspects=mascaras[LAYER_ASPECTS],
        arterial=mascaras[LAYER_ARTERIAL],
        origin_ras=np.array(MNI_ORIGIN_RAS, dtype=np.float64),
        spacing_mm=np.array(MNI_SPACING_MM, dtype=np.float64),
    )
    return caminho_destino


def carregar_mascaras_mni152() -> Dict[str, np.ndarray]:
    """
    Carrega as 3 máscaras `uint8` **sob demanda** (com cache em memória após a 1ª ativação).
    Lê `assets/atlas/mni152_atlas_v1.npz` quando presente; gera em RAM como fallback seguro.
    """
    global _ATLAS_CACHE
    if _ATLAS_CACHE is not None:
        return _ATLAS_CACHE

    caminho = resolver_caminho_atlas_npz()
    if caminho is not None:
        try:
            with np.load(caminho) as data:
                loaded = {
                    LAYER_NEURO_PENFIELD: np.ascontiguousarray(data[LAYER_NEURO_PENFIELD], dtype=np.uint8),
                    LAYER_ASPECTS: np.ascontiguousarray(data[LAYER_ASPECTS], dtype=np.uint8),
                    LAYER_ARTERIAL: np.ascontiguousarray(data[LAYER_ARTERIAL], dtype=np.uint8),
                }
            if all(arr.shape == MNI_SHAPE_ZYX for arr in loaded.values()):
                _ATLAS_CACHE = loaded
                logger.info("Atlas MNI152 carregado sob demanda de '%s'.", os.path.basename(caminho))
                return _ATLAS_CACHE
        except Exception as exc:
            logger.warning("Falha ao carregar '%s' (%s); regenerando máscaras em RAM.", caminho, exc)

    _ATLAS_CACHE = gerar_mascaras_mni152()
    logger.info("Atlas MNI152 gerado sob demanda em RAM.")
    return _ATLAS_CACHE


def gerar_template_intracraniano_mni152() -> np.ndarray:
    """
    Constrói e cacheia sob demanda um template encefálico `float32` (`91×109×91`) no espaço
    MNI152 2 mm com contraste de parênquima, córtex, núcleos da base, ventrículos, tronco
    e cerebelo para registro por Informação Mútua (CT e MR).
    """
    global _MNI_TEMPLATE_CACHE
    if _MNI_TEMPLATE_CACHE is not None:
        return _MNI_TEMPLATE_CACHE

    nz, ny, nx = MNI_SHAPE_ZYX
    ox, oy, oz = MNI_ORIGIN_RAS
    sx, sy, sz = MNI_SPACING_MM
    z = (oz + np.arange(nz, dtype=np.float32) * sz)[:, None, None]
    y = (oy + np.arange(ny, dtype=np.float32) * sy)[None, :, None]
    x = (ox + np.arange(nx, dtype=np.float32) * sx)[None, None, :]
    ax = np.abs(x)

    supratentorial, cortex_shell, brainstem, cerebellum = _build_brain_envelopes(ax, y, z)
    tpl = np.zeros(MNI_SHAPE_ZYX, dtype=np.float32)
    tpl[supratentorial] = 0.56
    tpl[cortex_shell] = 0.78
    tpl[brainstem] = 0.62
    tpl[cerebellum] = 0.70

    deep = (
        _ellipsoid(ax, y, z, 11.5, -18.0, 7.0, 8.5, 13.5, 9.0)
        | _ellipsoid(ax, y, z, 24.0, 0.0, 2.0, 8.5, 15.0, 10.0)
        | _ellipsoid(ax, y, z, 13.0, 13.0, 9.0, 6.0, 10.5, 10.0)
    ) & supratentorial
    tpl[deep] = 0.71

    vent = _ellipsoid(ax, y, z, 10.5, -10.0, 14.0, 7.5, 25.0, 9.0) & (ax >= 2.0) & supratentorial
    tpl[vent] = 0.18
    falx = supratentorial & (ax <= 2.5) & (z >= 14.0) & (y >= -75.0) & (y <= 55.0)
    tpl[falx] = np.minimum(tpl[falx], 0.34)

    _MNI_TEMPLATE_CACHE = np.ascontiguousarray(tpl, dtype=np.float32)
    return _MNI_TEMPLATE_CACHE


def limpar_cache_atlas_mni() -> None:
    """Libera o cache em memória das máscaras e template (útil para testes e economia de RAM)."""
    global _ATLAS_CACHE, _MNI_TEMPLATE_CACHE
    _ATLAS_CACHE = None
    _MNI_TEMPLATE_CACHE = None
