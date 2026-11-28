# -*- coding: utf-8 -*-
"""
Perfil adaptativo de hardware OpenGL/GPU (`HardwareProfile`) para PCs corporativos
e notebooks com gráficos híbridos (ex.: Intel + NVIDIA Optimus / AMD Switchable).

Classifica o ambiente gráfico real em 3 níveis:
- `DEDICATED_GPU`: GPU dedicada (NVIDIA/AMD RX/Pro/Arc) -> SampleDistance 0.5, FXAA ativo.
- `INTEGRATED_GPU`: GPU integrada (Intel UHD/Iris Xe, Vega, VMs) -> SampleDistance 1.0, sem FXAA.
- `SOFTWARE_FALLBACK`: Mesa llvmpipe / GDI Generic / RDP sem OpenGL direto -> SampleDistance 2.0, raycast seguro.
Em todos os níveis, desativa `SetAAFrames(8)` (acumulação legada de 8 passes) e habilita LOD interativo.
"""
from __future__ import annotations

import ctypes
import logging
import os
import re
import sys
from dataclasses import dataclass
from enum import Enum
from typing import Any, List, Optional, Sequence, Tuple

logger = logging.getLogger(__name__)

PENDING_RENDERER_LABEL: str = "Pendente de contexto OpenGL"
_UNKNOWN_RENDERERS = frozenset({"", "desconhecido", "n/a", "unknown", PENDING_RENDERER_LABEL.lower()})

_GL_VENDOR: int = 0x1F00
_GL_RENDERER: int = 0x1F01
_GL_VERSION: int = 0x1F02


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


@dataclass(frozen=True)
class HybridGPUStatus:
    system_gpus: Tuple[str, ...]
    dedicated_gpus: Tuple[str, ...]
    integrated_gpus: Tuple[str, ...]
    is_hybrid_suboptimal: bool
    recommended_gpu: str


_SOFTWARE_TOKENS = (
    "llvmpipe",
    "softpipe",
    "swrast",
    "swiftshader",
    "gdi generic",
    "microsoft basic render",
    "microsoft basic display",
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

_IGNORED_DISPLAY_ADAPTERS = (
    "microsoft basic display",
    "microsoft basic render",
    "remote display",
    "mirror driver",
    "citrix",
    "rdpdd",
)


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


def _query_gl_strings_from_current_context() -> Tuple[str, str, str]:
    """Lê GL_VENDOR, GL_RENDERER e GL_VERSION do contexto OpenGL ativo via ctypes."""
    try:
        if sys.platform == "win32":
            gl_lib: Any = ctypes.windll.opengl32
        elif sys.platform == "darwin":
            gl_lib = ctypes.CDLL("/System/Library/Frameworks/OpenGL.framework/OpenGL")
        else:
            gl_lib = ctypes.CDLL("libGL.so.1")

        gl_get_string = gl_lib.glGetString
        gl_get_string.restype = ctypes.c_char_p
        gl_get_string.argtypes = [ctypes.c_uint]

        raw_v = gl_get_string(_GL_VENDOR)
        raw_r = gl_get_string(_GL_RENDERER)
        raw_ver = gl_get_string(_GL_VERSION)

        vendor = raw_v.decode("utf-8", errors="replace").strip() if raw_v else "Desconhecido"
        renderer = raw_r.decode("utf-8", errors="replace").strip() if raw_r else "Desconhecido"
        version = raw_ver.decode("utf-8", errors="replace").strip() if raw_ver else "N/A"
        return vendor, renderer, version
    except Exception as exc:
        logger.debug("glGetString indisponível no contexto atual: %s", exc)
        return "Desconhecido", "Desconhecido", "N/A"


def probe_opengl_with_qt() -> Optional[Tuple[str, str, str, bool]]:
    """
    Cria um `QOffscreenSurface` + `QOpenGLContext` temporário para sondar o driver OpenGL real
    mesmo antes de qualquer exame ou viewport VTK ser renderizado.
    """
    try:
        from PyQt6.QtGui import QOffscreenSurface, QOpenGLContext
        from PyQt6.QtWidgets import QApplication

        if QApplication.instance() is None:
            return None

        ctx = QOpenGLContext()
        if not ctx.create():
            return None
        surface = QOffscreenSurface()
        surface.setFormat(ctx.format())
        surface.create()
        try:
            if not surface.isValid() or not ctx.makeCurrent(surface):
                return None
            vendor, renderer, version = _query_gl_strings_from_current_context()
            if renderer.lower() in _UNKNOWN_RENDERERS:
                return None
            is_direct = not any(t in renderer.lower() for t in _SOFTWARE_TOKENS)
            return vendor, renderer, version, is_direct
        finally:
            try:
                ctx.doneCurrent()
            except Exception:
                pass
            try:
                surface.destroy()
            except Exception:
                pass
    except Exception as exc:
        logger.debug("Sondagem OpenGL via QOffscreenSurface falhou: %s", exc)
        return None


def detect_system_gpus() -> List[str]:
    """
    Detecta as GPUs físicas instaladas no Windows sem dependências externas
    (combinando Registry Display Class — que enxerga GPUs NVIDIA Optimus render-only —
    e `EnumDisplayDevicesW`). Em outros SOs retorna lista vazia de forma segura.
    """
    if sys.platform != "win32":
        return []

    encontradas: List[str] = []
    vistas: set[str] = set()

    def _adicionar(nome: str) -> None:
        limpo = str(nome or "").strip()
        low = limpo.lower()
        if not limpo or low in vistas:
            return
        if any(tok in low for tok in _IGNORED_DISPLAY_ADAPTERS):
            return
        vistas.add(low)
        encontradas.append(limpo)

    # 1. Registry Display Class (`{4d36e968-e325-11ce-bfc1-08002be10318}`) — detecta GPUs dedicadas Optimus!
    try:
        import winreg

        chave_classe = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, chave_classe) as base_key:
            for idx in range(32):
                try:
                    sub_nome = winreg.EnumKey(base_key, idx)
                except OSError:
                    break
                if not sub_nome.isdigit():
                    continue
                try:
                    with winreg.OpenKey(base_key, sub_nome) as sub_key:
                        desc, _ = winreg.QueryValueEx(sub_key, "DriverDesc")
                        _adicionar(str(desc))
                except OSError:
                    continue
    except Exception as exc:
        logger.debug("Falha ao enumerar GPUs via winreg: %s", exc)

    # 2. Complemento via `user32.EnumDisplayDevicesW` (adaptadores com saídas ativas)
    try:

        class _DISPLAY_DEVICEW(ctypes.Structure):
            _fields_ = [
                ("cb", ctypes.c_uint32),
                ("DeviceName", ctypes.c_wchar * 32),
                ("DeviceString", ctypes.c_wchar * 128),
                ("StateFlags", ctypes.c_uint32),
                ("DeviceID", ctypes.c_wchar * 128),
                ("DeviceKey", ctypes.c_wchar * 128),
            ]

        enum_fn = ctypes.windll.user32.EnumDisplayDevicesW
        enum_fn.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.POINTER(_DISPLAY_DEVICEW), ctypes.c_uint32]
        enum_fn.restype = ctypes.c_int

        for dev_num in range(32):
            dd = _DISPLAY_DEVICEW()
            dd.cb = ctypes.sizeof(_DISPLAY_DEVICEW)
            if not enum_fn(None, dev_num, ctypes.byref(dd), 0):
                break
            _adicionar(dd.DeviceString)
    except Exception as exc:
        logger.debug("Falha ao enumerar GPUs via EnumDisplayDevicesW: %s", exc)

    return encontradas


def analyze_hybrid_gpu_status(
    active_profile: HardwareProfile,
    system_gpus: Optional[Sequence[str]] = None,
) -> HybridGPUStatus:
    """
    Analisa se o sistema possui GPU dedicada (ex.: NVIDIA Optimus) enquanto o contexto OpenGL
    está executando em GPU integrada ou software fallback.
    """
    gpus = tuple(str(g).strip() for g in (detect_system_gpus() if system_gpus is None else system_gpus) if str(g).strip())
    dedicadas: List[str] = []
    integradas: List[str] = []
    for g in gpus:
        low = g.lower()
        if any(tok in low for tok in _DEDICATED_TOKENS):
            dedicadas.append(g)
        elif any(tok in low for tok in _INTEGRATED_TOKENS):
            integradas.append(g)

    subotimo = bool(dedicadas) and (active_profile.tier != HardwareTier.DEDICATED_GPU)
    recomendada = dedicadas[0] if dedicadas else ""
    return HybridGPUStatus(
        system_gpus=gpus,
        dedicated_gpus=tuple(dedicadas),
        integrated_gpus=tuple(integradas),
        is_hybrid_suboptimal=subotimo,
        recommended_gpu=recomendada,
    )


def abrir_configuracoes_graficas_windows() -> bool:
    """Abre diretamente a página de Configurações Gráficas do Windows (Alto Desempenho / Optimus)."""
    if sys.platform != "win32":
        return False
    try:
        os.startfile("ms-settings:display-advancedgraphics")  # type: ignore[attr-defined]
        return True
    except Exception as exc:
        logger.warning("Não foi possível abrir Configurações Gráficas do Windows: %s", exc)
        return False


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
    """
    Inspeciona capacidades reais de uma `vtkRenderWindow` OpenGL (e opcionalmente sonda via
    `QOffscreenSurface` + `QOpenGLContext` quando nenhum viewport ainda foi renderizado)
    e armazena o perfil ativo.
    """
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

            # Se a janela ainda não estava current, tenta MakeCurrent + nova leitura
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

    # Nunca sobrescreve um perfil real já detectado com um fallback "Desconhecido"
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
                    rw.SetAAFrames(profile.aa_frames)  # 0: desativa acumulação legada de 8 passes
                if hasattr(rw, "SetDesiredUpdateRate"):
                    rw.SetDesiredUpdateRate(profile.desired_update_rate)
            except Exception:
                pass
