# -*- coding: utf-8 -*-
"""
Perfil adaptativo de hardware OpenGL/GPU (`HardwareProfile`) para PCs corporativos.

Classifica o ambiente gráfico real em 3 níveis:
- `DEDICATED_GPU`: GPU dedicada (NVIDIA/AMD RX/Pro/Arc) -> SampleDistance 0.5, FXAA ativo.
- `INTEGRATED_GPU`: GPU integrada (Intel UHD/Iris Xe, Vega, VMs) -> SampleDistance 1.0, sem FXAA.
- `SOFTWARE_FALLBACK`: Mesa llvmpipe / GDI Generic / RDP sem OpenGL direto -> SampleDistance 2.0, raycast seguro.
Em todos os níveis, desativa `SetAAFrames(8)` (acumulação legada de 8 passes) e habilita LOD interativo.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from enum import Enum
from typing import Any, Optional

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


_SOFTWARE_TOKENS = (
    "llvmpipe",
    "softpipe",
    "swrast",
    "swiftshader",
    "gdi generic",
    "microsoft basic render",
    "warp",
    "mesa offscreen",
    "software",
)

_DEDICATED_TOKENS = (
    "nvidia",
    "geforce",
    "rtx",
    "gtx",
    "quadro",
    "tesla",
    "radeon rx",
    "radeon pro",
    "radeon(tm) rx",
    "firepro",
    "intel(r) arc",
    "arc a",
)

_INTEGRATED_TOKENS = (
    "intel",
    "uhd",
    "iris",
    "hd graphics",
    "vega",
    "radeon graphics",
    "radeon(tm) graphics",
    "apple",
    "vmware",
    "virtualbox",
    "parallels",
)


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

    # Fallback conservador para drivers desconhecidos com OpenGL direto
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


def _parse_capabilities_report(report: str) -> tuple[str, str, str]:
    vendor = "Desconhecido"
    renderer = "Desconhecido"
    version = "N/A"
    for line in (report or "").splitlines():
        low = line.lower()
        if "opengl vendor string:" in low:
            vendor = line.split(":", 1)[1].strip()
        elif "opengl renderer string:" in low:
            renderer = line.split(":", 1)[1].strip()
        elif "opengl version string:" in low:
            version = line.split(":", 1)[1].strip()
    return vendor, renderer, version


_ACTIVE_PROFILE: Optional[HardwareProfile] = None


def get_active_hardware_profile() -> HardwareProfile:
    global _ACTIVE_PROFILE
    if _ACTIVE_PROFILE is None:
        _ACTIVE_PROFILE = build_profile_for_tier(
            HardwareTier.INTEGRATED_GPU,
            gl_vendor="Pendente de contexto OpenGL",
            gl_renderer="Pendente de contexto OpenGL",
            gl_version="N/A",
            is_direct=True,
        )
    return _ACTIVE_PROFILE


def set_active_hardware_profile(profile: HardwareProfile) -> None:
    global _ACTIVE_PROFILE
    _ACTIVE_PROFILE = profile


def detect_hardware_profile(render_window: Any = None) -> HardwareProfile:
    """Inspeciona capacidades reais de uma `vtkRenderWindow` OpenGL e armazena o perfil ativo."""
    vendor = "Desconhecido"
    renderer = "Desconhecido"
    version = "N/A"
    is_direct = True

    if render_window is not None:
        try:
            if hasattr(render_window, "IsDirect"):
                direct_val = render_window.IsDirect()
                # Em janelas ainda não mapeadas, IsDirect pode retornar 0 antes de MakeCurrent;
                # checa também ReportCapabilities antes de concluir software fallback.
                is_direct = bool(direct_val)
            report = render_window.ReportCapabilities() if hasattr(render_window, "ReportCapabilities") else ""
            if report:
                vendor, renderer, version = _parse_capabilities_report(str(report))
                if renderer != "Desconhecido" and not any(t in renderer.lower() for t in _SOFTWARE_TOKENS):
                    is_direct = True
        except Exception as exc:
            logger.debug("Falha ao consultar capacidades OpenGL da RenderWindow: %s", exc)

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
        "HardwareProfile detectado: tier=%s | renderer='%s' | version='%s' | sample=%.1f | fxaa=%s",
        profile.tier.value,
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
                    rw.SetAAFrames(profile.aa_frames)  # 0: desativa acumulação legada de 8 passes
                if hasattr(rw, "SetDesiredUpdateRate"):
                    rw.SetDesiredUpdateRate(profile.desired_update_rate)
            except Exception:
                pass
