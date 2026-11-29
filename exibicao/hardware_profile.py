# -*- coding: utf-8 -*-
"""
Perfil adaptativo de hardware OpenGL/GPU (`HardwareProfile`) e aplicação no pipeline VTK 3D.
Delega sondagem de sistema/OpenGL/Optimus para `core.gpu_probe` (re-exportado para compatibilidade).
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from enum import Enum
from typing import Any, Optional, Tuple

from core.gpu_probe import (
    DEDICATED_TOKENS as _DEDICATED_TOKENS,
    INTEGRATED_TOKENS as _INTEGRATED_TOKENS,
    PENDING_RENDERER_LABEL,
    SOFTWARE_TOKENS as _SOFTWARE_TOKENS,
    UNKNOWN_RENDERERS as _UNKNOWN_RENDERERS,
    HybridGPUStatus,  # noqa: F401 (re-export)
    abrir_configuracoes_graficas_windows,  # noqa: F401 (re-export)
    analyze_hybrid_gpu_status,  # noqa: F401 (re-export)
    detect_system_gpus,  # noqa: F401 (re-export)
    probe_opengl_with_qt,  # noqa: F401 (re-export)
    query_gl_strings_from_current_context as _query_gl_strings_from_current_context,
)

logger = logging.getLogger(__name__)


class HardwareTier(str, Enum):
    DEDICATED_GPU = "DEDICATED_GPU"
    INTEGRATED_GPU = "INTEGRATED_GPU"
    SOFTWARE_FALLBACK = "SOFTWARE_FALLBACK"


@dataclass(frozen=True)
class HardwareProfile:
    tier: HardwareTier
    gl_vendor: str
    gl_renderer: str
    gl_version: str
    is_direct: bool
    sample_distance: float
    use_fxaa: bool
    aa_frames: int
    desired_update_rate: float
    interactive_update_rate: float


def is_profile_pending(profile: Optional[HardwareProfile]) -> bool:
    """Retorna True se ainda não há um renderer OpenGL real detectado."""
    if profile is None:
        return True
    return str(profile.gl_renderer or "").strip().lower() in _UNKNOWN_RENDERERS


def classify_gpu_renderer(
    renderer_str: str,
    vendor_str: str = "",
    gl_version: str = "",
    is_direct: bool = True,
) -> HardwareTier:
    """Classifica o tier de hardware a partir das strings OpenGL reportadas pelo driver."""
    combined = f"{vendor_str} {renderer_str}".lower().strip()
    if not is_direct or not combined:
        return HardwareTier.SOFTWARE_FALLBACK
    if any(tok in combined for tok in _SOFTWARE_TOKENS):
        return HardwareTier.SOFTWARE_FALLBACK
    if any(tok in combined for tok in _DEDICATED_TOKENS):
        return HardwareTier.DEDICATED_GPU
    if any(tok in combined for tok in _INTEGRATED_TOKENS):
        return HardwareTier.INTEGRATED_GPU

    m = re.search(r"(\d+)\.(\d+)", gl_version or "")
    if m and int(m.group(1)) < 3:
        return HardwareTier.SOFTWARE_FALLBACK
    return HardwareTier.INTEGRATED_GPU


def build_profile_for_tier(
    tier: HardwareTier,
    gl_vendor: str = "Desconhecido",
    gl_renderer: str = "Desconhecido",
    gl_version: str = "N/A",
    is_direct: bool = True,
) -> HardwareProfile:
    if tier == HardwareTier.DEDICATED_GPU:
        return HardwareProfile(
            tier=tier,
            gl_vendor=gl_vendor,
            gl_renderer=gl_renderer,
            gl_version=gl_version,
            is_direct=is_direct,
            sample_distance=0.5,
            use_fxaa=True,
            aa_frames=0,
            desired_update_rate=15.0,
            interactive_update_rate=30.0,
        )
    if tier == HardwareTier.INTEGRATED_GPU:
        return HardwareProfile(
            tier=tier,
            gl_vendor=gl_vendor,
            gl_renderer=gl_renderer,
            gl_version=gl_version,
            is_direct=is_direct,
            sample_distance=1.0,
            use_fxaa=False,
            aa_frames=0,
            desired_update_rate=10.0,
            interactive_update_rate=25.0,
        )
    return HardwareProfile(
        tier=HardwareTier.SOFTWARE_FALLBACK,
        gl_vendor=gl_vendor,
        gl_renderer=gl_renderer,
        gl_version=gl_version,
        is_direct=is_direct,
        sample_distance=2.0,
        use_fxaa=False,
        aa_frames=0,
        desired_update_rate=5.0,
        interactive_update_rate=15.0,
    )


def _parse_capabilities_report(report: str) -> Tuple[str, str, str]:
    vendor = "Desconhecido"
    renderer = "Desconhecido"
    version = "N/A"
    for line in (report or "").splitlines():
        low = line.lower()
        if "opengl vendor string:" in low:
            vendor = line.split(":", 1)[1].strip() or vendor
        elif "opengl renderer string:" in low:
            renderer = line.split(":", 1)[1].strip() or renderer
        elif "opengl version string:" in low:
            version = line.split(":", 1)[1].strip() or version
    return vendor, renderer, version


_ACTIVE_PROFILE: Optional[HardwareProfile] = None


def get_active_hardware_profile() -> HardwareProfile:
    global _ACTIVE_PROFILE
    if _ACTIVE_PROFILE is None:
        _ACTIVE_PROFILE = build_profile_for_tier(
            HardwareTier.INTEGRATED_GPU,
            gl_vendor=PENDING_RENDERER_LABEL,
            gl_renderer=PENDING_RENDERER_LABEL,
            gl_version="N/A",
            is_direct=True,
        )
    return _ACTIVE_PROFILE


def set_active_hardware_profile(profile: HardwareProfile) -> None:
    global _ACTIVE_PROFILE
    _ACTIVE_PROFILE = profile


def detect_hardware_profile(
    render_window: Any = None,
    *,
    force_qt_probe: bool = False,
) -> HardwareProfile:
    """Inspeciona capacidades reais de uma `vtkRenderWindow` OpenGL (com fallback Qt offscreen)."""
    vendor = "Desconhecido"
    renderer = "Desconhecido"
    version = "N/A"
    is_direct = True

    if render_window is not None:
        try:
            if hasattr(render_window, "IsDirect"):
                is_direct = bool(render_window.IsDirect())
            report = render_window.ReportCapabilities() if hasattr(render_window, "ReportCapabilities") else ""
            if report:
                vendor, renderer, version = _parse_capabilities_report(str(report))

            if renderer.lower() in _UNKNOWN_RENDERERS and hasattr(render_window, "MakeCurrent"):
                try:
                    render_window.MakeCurrent()
                    report2 = render_window.ReportCapabilities() if hasattr(render_window, "ReportCapabilities") else ""
                    if report2:
                        vendor, renderer, version = _parse_capabilities_report(str(report2))
                    if renderer.lower() in _UNKNOWN_RENDERERS:
                        vendor, renderer, version = _query_gl_strings_from_current_context()
                except Exception:
                    pass

            if renderer.lower() not in _UNKNOWN_RENDERERS:
                if not any(t in renderer.lower() for t in _SOFTWARE_TOKENS):
                    is_direct = True
        except Exception as exc:
            logger.debug("Falha ao consultar capacidades OpenGL da RenderWindow: %s", exc)

    if renderer.lower() in _UNKNOWN_RENDERERS and force_qt_probe:
        probed = probe_opengl_with_qt()
        if probed is not None:
            vendor, renderer, version, is_direct = probed

    if renderer.lower() in _UNKNOWN_RENDERERS and not is_profile_pending(_ACTIVE_PROFILE):
        assert _ACTIVE_PROFILE is not None
        return _ACTIVE_PROFILE

    if renderer.lower() in _UNKNOWN_RENDERERS:
        profile = build_profile_for_tier(
            tier=HardwareTier.INTEGRATED_GPU,
            gl_vendor=PENDING_RENDERER_LABEL,
            gl_renderer=PENDING_RENDERER_LABEL,
            gl_version="N/A",
            is_direct=True,
        )
        set_active_hardware_profile(profile)
        return profile

    tier = classify_gpu_renderer(renderer, vendor, version, is_direct=is_direct)
    profile = build_profile_for_tier(
        tier=tier,
        gl_vendor=vendor,
        gl_renderer=renderer,
        gl_version=version,
        is_direct=is_direct,
    )
    set_active_hardware_profile(profile)
    logger.info(
        "HardwareProfile detectado: tier=%s | vendor='%s' | renderer='%s' | version='%s' | sample=%.1f | fxaa=%s",
        profile.tier.value,
        profile.gl_vendor,
        profile.gl_renderer,
        profile.gl_version,
        profile.sample_distance,
        profile.use_fxaa,
    )
    return profile


def apply_volume_profile(volume_mapper: Any, renderer: Any, profile: HardwareProfile) -> None:
    """Aplica parâmetros adaptativos de ray-casting, LOD interativo e anti-aliasing ao pipeline 3D."""
    try:
        if hasattr(volume_mapper, "SetAutoAdjustSampleDistances"):
            volume_mapper.SetAutoAdjustSampleDistances(True)
        if hasattr(volume_mapper, "SetInteractiveAdjustSampleDistances"):
            volume_mapper.SetInteractiveAdjustSampleDistances(True)
        if hasattr(volume_mapper, "SetSampleDistance"):
            volume_mapper.SetSampleDistance(profile.sample_distance)
        if profile.tier == HardwareTier.SOFTWARE_FALLBACK:
            if hasattr(volume_mapper, "SetRequestedRenderModeToRayCast"):
                volume_mapper.SetRequestedRenderModeToRayCast()
        else:
            if hasattr(volume_mapper, "SetRequestedRenderModeToDefault"):
                volume_mapper.SetRequestedRenderModeToDefault()
    except Exception as exc:
        logger.debug("Aviso ao configurar mapper 3D adaptativo: %s", exc)

    if renderer is not None:
        try:
            if hasattr(renderer, "SetUseFXAA"):
                renderer.SetUseFXAA(bool(profile.use_fxaa))
        except Exception:
            pass
        rw = renderer.GetRenderWindow() if hasattr(renderer, "GetRenderWindow") else None
        if rw is not None:
            try:
                if hasattr(rw, "SetAAFrames"):
                    rw.SetAAFrames(profile.aa_frames)
                if hasattr(rw, "SetDesiredUpdateRate"):
                    rw.SetDesiredUpdateRate(profile.desired_update_rate)
            except Exception:
                pass
