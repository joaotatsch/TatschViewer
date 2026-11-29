# -*- coding: utf-8 -*-
"""
Carregador sob demanda das máscaras 3D `uint8` e templates reais do Atlas Educativo
no espaço estereotáxico padrão **MNI152 2 mm** (`91×109×91` em ordem `(Z, Y, X)`,
origem RAS `(-90, -126, -72)`, espaçamento `(2.0, 2.0, 2.0)` mm).

Fontes abertas reais empacotadas offline em `assets/atlas_mni152.npz` (gerado por
`scripts/build_mni152_atlas.py`):
- Clinical Toolbox MNI152 CT Template (`scct`, Chris Rorden — BSD-2-Clause)
- TemplateFlow `MNI152NLin6Asym` T1w e máscara encefálica (CC0)
- Harvard-Oxford Cortical & Subcortical Structural Atlases (FSL / CMA)
- JHU-ICBM-DTI-81 White-Matter Labels (Mori et al. / FSL)
- Probabilistic Cerebellar Atlas (`Cerebellum-MNIfnirt`, Diedrichsen et al. / FSL)
- Digital 3D Brain MRI Arterial Territories Atlas (Liu et al., *Sci. Data* 2023 — CC BY-SA 4.0)
"""
from __future__ import annotations

import json
import logging
import os
import sys
from typing import Any, Dict, Optional, Tuple

import numpy as np

from core.atlas_catalog import LAYER_ARTERIAL, LAYER_ASPECTS, LAYER_NEURO_PENFIELD

logger = logging.getLogger(__name__)

# Grade canônica MNI152 2 mm em ordem NumPy (Z, Y, X) — exatamente 91x109x91 voxels
MNI_SHAPE_ZYX: Tuple[int, int, int] = (91, 109, 91)
MNI_ORIGIN_RAS: Tuple[float, float, float] = (-90.0, -126.0, -72.0)
MNI_SPACING_MM: Tuple[float, float, float] = (2.0, 2.0, 2.0)

# Caixa encefálica canônica MNI152 (mm RAS) alinhada ao envelope real do encéfalo (z >= -56 mm)
MNI_BRAIN_BOUNDS_RAS: Tuple[float, float, float, float, float, float] = (
    -70.0, 70.0,    # X: L -> R (140 mm)
    -104.0, 72.0,   # Y: P -> A (176 mm)
    -56.0, 78.0,    # Z: I -> S (134 mm, até forame magno)
)

_ATLAS_REL_PATH: Tuple[str, ...] = ("assets", "atlas_mni152.npz")
_ATLAS_CACHE: Optional[Dict[str, np.ndarray]] = None
_BUNDLE_CACHE: Optional[Dict[str, Any]] = None
_TEMPLATE_CACHE: Dict[str, np.ndarray] = {}


def resolver_caminho_atlas_npz() -> Optional[str]:
    """Localiza `assets/atlas_mni152.npz` tanto em desenvolvimento quanto no PyInstaller."""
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


def _carregar_bundle_npz() -> Dict[str, Any]:
    global _BUNDLE_CACHE
    if _BUNDLE_CACHE is not None:
        return _BUNDLE_CACHE

    caminho = resolver_caminho_atlas_npz()
    if caminho is None:
        raise FileNotFoundError(
            "Arquivo offline 'assets/atlas_mni152.npz' não encontrado. "
            "Execute 'python scripts/build_mni152_atlas.py' para gerá-lo."
        )

    with np.load(caminho, allow_pickle=False) as data:
        required = (
            LAYER_NEURO_PENFIELD,
            LAYER_ASPECTS,
            LAYER_ARTERIAL,
            "brain_mask",
            "ct_template_hu",
            "t1_template",
        )
        missing = [k for k in required if k not in data]
        if missing:
            raise ValueError(f"Atlas '{caminho}' incompleto; chaves ausentes: {missing}")

        bundle: Dict[str, Any] = {
            LAYER_NEURO_PENFIELD: np.ascontiguousarray(data[LAYER_NEURO_PENFIELD], dtype=np.uint8),
            LAYER_ASPECTS: np.ascontiguousarray(data[LAYER_ASPECTS], dtype=np.uint8),
            LAYER_ARTERIAL: np.ascontiguousarray(data[LAYER_ARTERIAL], dtype=np.uint8),
            "brain_mask": np.ascontiguousarray(data["brain_mask"], dtype=np.uint8),
            "ct_template_hu": np.ascontiguousarray(data["ct_template_hu"], dtype=np.int16),
            "t1_template": np.ascontiguousarray(data["t1_template"], dtype=np.uint8),
            "atlas_version": str(data["atlas_version"].item()) if "atlas_version" in data else "mni152_real_v2",
            "sources": json.loads(str(data["sources_json"].item())) if "sources_json" in data else [],
        }

    for k in (LAYER_NEURO_PENFIELD, LAYER_ASPECTS, LAYER_ARTERIAL, "brain_mask", "ct_template_hu", "t1_template"):
        if bundle[k].shape != MNI_SHAPE_ZYX:
            raise ValueError(f"Dimensão inválida para '{k}' em '{caminho}': {bundle[k].shape}")

    _BUNDLE_CACHE = bundle
    logger.info("Atlas MNI152 real (%s) carregado sob demanda de '%s'.", bundle["atlas_version"], os.path.basename(caminho))
    return _BUNDLE_CACHE


def carregar_mascaras_mni152() -> Dict[str, np.ndarray]:
    """Carrega as 3 máscaras `uint8` reais do espaço MNI152 2 mm sob demanda."""
    global _ATLAS_CACHE
    if _ATLAS_CACHE is not None:
        return _ATLAS_CACHE
    bundle = _carregar_bundle_npz()
    _ATLAS_CACHE = {
        LAYER_NEURO_PENFIELD: bundle[LAYER_NEURO_PENFIELD],
        LAYER_ASPECTS: bundle[LAYER_ASPECTS],
        LAYER_ARTERIAL: bundle[LAYER_ARTERIAL],
    }
    return _ATLAS_CACHE


def carregar_brain_mask_mni152() -> np.ndarray:
    """Retorna a máscara encefálica real MNI152 2 mm (`uint8`, recortada acima do forame magno)."""
    mask: np.ndarray = _carregar_bundle_npz()["brain_mask"]
    return mask


def carregar_template_ct_hu_mni152() -> np.ndarray:
    """Retorna o template CT real MNI152 2 mm calibrado em HU (`int16`)."""
    ct: np.ndarray = _carregar_bundle_npz()["ct_template_hu"]
    return ct


def carregar_template_t1_mni152() -> np.ndarray:
    """Retorna o template T1w real MNI152 2 mm normalizado (`uint8`)."""
    t1: np.ndarray = _carregar_bundle_npz()["t1_template"]
    return t1


def carregar_metadados_atlas_mni152() -> Dict[str, Any]:
    """Retorna versão e atribuições/licenças das fontes abertas empacotadas no `.npz`."""
    b = _carregar_bundle_npz()
    return {"atlas_version": b["atlas_version"], "sources": list(b["sources"])}


def gerar_template_intracraniano_mni152(modality: str = "CT") -> np.ndarray:
    """
    Retorna o template intracraniano real `float32` (`91×109×91`) normalizado para `[0, 1]`
    no espaço MNI152 2 mm (CT real calibrado ou T1 real para RM).
    """
    mod = "MR" if str(modality or "CT").strip().upper() == "MR" else "CT"
    cached = _TEMPLATE_CACHE.get(mod)
    if cached is not None:
        return cached

    bm = carregar_brain_mask_mni152() > 0
    tpl = np.zeros(MNI_SHAPE_ZYX, dtype=np.float32)
    if mod == "MR":
        t1 = carregar_template_t1_mni152().astype(np.float32) / 255.0
        tpl[bm] = np.maximum(0.12, t1[bm])
    else:
        ct = carregar_template_ct_hu_mni152().astype(np.float32)
        tpl[bm] = 0.12 + 0.60 * np.clip((ct[bm] + 15.0) / 100.0, 0.0, 1.0)

    out = np.ascontiguousarray(tpl, dtype=np.float32)
    _TEMPLATE_CACHE[mod] = out
    return out


def limpar_cache_atlas_mni() -> None:
    """Libera o cache em memória das máscaras e templates (útil para testes e economia de RAM)."""
    global _ATLAS_CACHE, _BUNDLE_CACHE
    _ATLAS_CACHE = None
    _BUNDLE_CACHE = None
    _TEMPLATE_CACHE.clear()
