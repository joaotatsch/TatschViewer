# -*- coding: utf-8 -*-
"""
Validação espacial e clínica prévia ao Registro 3D / Subtração Digital (DSA Lenta).

Impede execução de registro rígido sobre pares incompatíveis (ex.: CT vs MR,
volumes sem sobreposição espacial, geometria degenerada) e gera avisos clínicos
quando o FrameOfReferenceUID difere ou a sobreposição é apenas parcial.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

import numpy as np


@dataclass(frozen=True)
class PrecheckResult:
    ok: bool
    errors: List[str]
    warnings: List[str]
    overlap_ratio: float


def _bbox_fisico_lps(img: Any) -> Tuple[np.ndarray, np.ndarray]:
    sz = img.GetSize()
    corners = [
        img.TransformIndexToPhysicalPoint((x, y, z))
        for x in (0, max(0, sz[0] - 1))
        for y in (0, max(0, sz[1] - 1))
        for z in (0, max(0, sz[2] - 1))
    ]
    pts = np.asarray(corners, dtype=float)
    return pts.min(axis=0), pts.max(axis=0)


def validate_dsa_pair(
    img_pre: Any,
    meta_pre: Optional[Dict[str, Any]],
    img_angio: Any,
    meta_angio: Optional[Dict[str, Any]],
    min_overlap: float = 0.30,
) -> PrecheckResult:
    """Valida pré-condições clínicas e geométricas de um par (Pré-Contraste, Angio-TC)."""
    errors: List[str] = []
    warnings: List[str] = []
    overlap_ratio: float = 0.0

    m_pre = meta_pre or {}
    m_angio = meta_angio or {}

    if img_pre is None or img_angio is None:
        return PrecheckResult(
            ok=False,
            errors=["Uma ou ambas as imagens para DSA estão ausentes."],
            warnings=[],
            overlap_ratio=0.0,
        )

    # 1. Dimensões 3D
    if img_pre.GetDimension() != 3 or img_angio.GetDimension() != 3:
        errors.append("Ambas as séries selecionadas para DSA precisam ser volumes 3D.")
    else:
        sz_pre = img_pre.GetSize()
        sz_ang = img_angio.GetSize()
        if min(sz_pre[0], sz_pre[1], sz_ang[0], sz_ang[1]) < 4 or min(sz_pre[2], sz_ang[2]) < 2:
            errors.append("Resolução volumétrica insuficiente para registro rígido 3D.")

    # 2. Modalidade (DSA Lenta por HU requer par CT)
    mod_pre = str(m_pre.get("Modality", "CT") or "CT").strip().upper()
    mod_ang = str(m_angio.get("Modality", "CT") or "CT").strip().upper()
    if mod_pre != "CT" or mod_ang != "CT":
        errors.append(
            f"A Subtração Lenta (DSA) suporta apenas pares de Tomografia (CT). "
            f"Detectado: Pré={mod_pre}, Angio={mod_ang}."
        )

    # 3. Geometria válida (Spacing positivo e matriz Direction invertível)
    for rotulo, img in (("Pré-Contraste", img_pre), ("Angio-TC", img_angio)):
        spacing = img.GetSpacing()
        if any(float(s) <= 0.0 for s in spacing[:3]):
            errors.append(f"Spacing inválido (<= 0 mm) na série {rotulo}: {spacing}.")
        direction = img.GetDirection()
        if len(direction) == 9:
            mat = np.asarray(direction, dtype=float).reshape((3, 3))
            if abs(float(np.linalg.det(mat))) < 1e-4:
                errors.append(f"Matriz de direção (IOP) degenerada na série {rotulo}.")

    # 4. Sobreposição física dos bounding boxes em espaço LPS
    if not errors:
        lo1, hi1 = _bbox_fisico_lps(img_pre)
        lo2, hi2 = _bbox_fisico_lps(img_angio)

        inter = np.maximum(0.0, np.minimum(hi1, hi2) - np.maximum(lo1, lo2))
        vol_inter = float(np.prod(inter))
        vol_pre = float(np.prod(np.maximum(0.0, hi1 - lo1)))
        vol_ang = float(np.prod(np.maximum(0.0, hi2 - lo2)))
        vol_min = min(vol_pre, vol_ang)
        overlap_ratio = (vol_inter / vol_min) if vol_min > 0.0 else 0.0

        if overlap_ratio < min_overlap:
            errors.append(
                f"Sobreposição espacial insuficiente ({overlap_ratio * 100:.0f}% < {min_overlap * 100:.0f}%). "
                "Verifique se ambas as séries cobrem a mesma região anatômica."
            )
        elif overlap_ratio < 0.70:
            warnings.append(
                f"Sobreposição parcial entre as fases ({overlap_ratio * 100:.0f}%): "
                "as extremidades podem sofrer corte no resampling."
            )

    # 5. Aviso clínico de FrameOfReferenceUID divergente
    for_pre = str(m_pre.get("FrameOfReferenceUID", "") or "").strip()
    for_ang = str(m_angio.get("FrameOfReferenceUID", "") or "").strip()
    if for_pre and for_ang and for_pre != for_ang:
        warnings.append(
            "FrameOfReferenceUID diferente entre as fases (o paciente pode ter se reposicionado entre as aquisições)."
        )

    return PrecheckResult(
        ok=(len(errors) == 0),
        errors=errors,
        warnings=warnings,
        overlap_ratio=overlap_ratio,
    )
