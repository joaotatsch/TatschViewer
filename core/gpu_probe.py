# -*- coding: utf-8 -*-
"""
Sondagem de GPU/OpenGL e detecção de sistemas com gráficos híbridos (NVIDIA Optimus / AMD Switchable).
Isolado em `core/` sem dependências de VTK ou `exibicao/`.
"""
from __future__ import annotations

import ctypes
import ctypes.util
import logging
import os
import sys
from dataclasses import dataclass
from typing import Any, List, Optional, Sequence, Tuple

logger = logging.getLogger(__name__)

PENDING_RENDERER_LABEL: str = "Pendente de contexto OpenGL"
UNKNOWN_RENDERERS = frozenset({"", "desconhecido", "n/a", "unknown", PENDING_RENDERER_LABEL.lower()})

_GL_VENDOR: int = 0x1F00
_GL_RENDERER: int = 0x1F01
_GL_VERSION: int = 0x1F02

SOFTWARE_TOKENS = (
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

DEDICATED_TOKENS = (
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

INTEGRATED_TOKENS = (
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


@dataclass(frozen=True)
class HybridGPUStatus:
    system_gpus: Tuple[str, ...]
    dedicated_gpus: Tuple[str, ...]
    integrated_gpus: Tuple[str, ...]
    is_hybrid_suboptimal: bool
    recommended_gpu: str


def query_gl_strings_from_current_context() -> Tuple[str, str, str]:
    """Lê GL_VENDOR, GL_RENDERER e GL_VERSION do contexto OpenGL ativo via ctypes."""
    try:
        if sys.platform == "win32":
            gl_lib: Any = ctypes.windll.opengl32
        elif sys.platform == "darwin":
            lib_name = ctypes.util.find_library("OpenGL")
            if not lib_name:
                return "Desconhecido", "Desconhecido", "N/A"
            gl_lib = ctypes.CDLL(lib_name)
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
            vendor, renderer, version = query_gl_strings_from_current_context()
            if renderer.lower() in UNKNOWN_RENDERERS:
                return None
            is_direct = not any(t in renderer.lower() for t in SOFTWARE_TOKENS)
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
    Detecta GPUs físicas instaladas no Windows sem dependências externas
    (Registry Display Class — que enxerga GPUs NVIDIA Optimus render-only — + `EnumDisplayDevicesW`).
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
    active_profile: Any,
    system_gpus: Optional[Sequence[str]] = None,
) -> HybridGPUStatus:
    """
    Analisa se o sistema possui GPU dedicada (ex.: NVIDIA Optimus) enquanto o contexto OpenGL
    está executando em GPU integrada ou software fallback.
    """
    gpus = tuple(
        str(g).strip()
        for g in (detect_system_gpus() if system_gpus is None else system_gpus)
        if str(g).strip()
    )
    dedicadas: List[str] = []
    integradas: List[str] = []
    for g in gpus:
        low = g.lower()
        if any(tok in low for tok in DEDICATED_TOKENS):
            dedicadas.append(g)
        elif any(tok in low for tok in INTEGRATED_TOKENS):
            integradas.append(g)

    tier_val = getattr(getattr(active_profile, "tier", None), "value", str(getattr(active_profile, "tier", "")))
    subotimo = bool(dedicadas) and (tier_val != "DEDICATED_GPU")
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
