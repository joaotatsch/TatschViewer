# -*- coding: utf-8 -*-
"""
Watchdog automático de saúde de câmera 2D/3D (`navegacao/camera_watchdog.py`).

Detecta e corrige anomalias de câmera (`FocalPoint` fora dos `bounds`, `ParallelScale`
degenerado/desproporcional, `ClippingRange` inválido ou recortando o plano, inicialização
com widget em tamanho zero/provisório e mudança de `FrameOfReferenceUID` / origem / FOV)
sem nunca resetar zoom ou pan legítimos do usuário na mesma série.
"""
from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

_MIN_VALID_VIEWPORT_PX: int = 50


@dataclass(frozen=True)
class VolumeCameraSignature:
    bounds: Tuple[float, float, float, float, float, float]
    center: Tuple[float, float, float]
    diagonal: float
    dims: Tuple[int, int, int]
    frame_of_reference_uid: str
    series_uid: str


def extrair_assinatura_volume(
    vtk_image: Any,
    prop_dicom: Optional[Dict[str, Any]] = None,
) -> Optional[VolumeCameraSignature]:
    """Extrai assinatura geométrica imutável e UIDs de referência de um `vtkImageData`."""
    if vtk_image is None:
        return None
    try:
        b = vtk_image.GetBounds()
        bounds = (float(b[0]), float(b[1]), float(b[2]), float(b[3]), float(b[4]), float(b[5]))
        d = vtk_image.GetDimensions()
        dims = (int(d[0]), int(d[1]), int(d[2]))
    except Exception:
        return None

    dx = max(0.0, bounds[1] - bounds[0])
    dy = max(0.0, bounds[3] - bounds[2])
    dz = max(0.0, bounds[5] - bounds[4])
    diagonal = max(1.0, math.sqrt(dx * dx + dy * dy + dz * dz))
    center = (
        (bounds[0] + bounds[1]) / 2.0,
        (bounds[2] + bounds[3]) / 2.0,
        (bounds[4] + bounds[5]) / 2.0,
    )

    meta = prop_dicom if isinstance(prop_dicom, dict) else {}
    if not meta:
        bundle = getattr(vtk_image, "_volume_bundle", None)
        b_meta = getattr(bundle, "metadata", None) if bundle is not None else None
        if isinstance(b_meta, dict):
            meta = b_meta

    for_uid = str(meta.get("FrameOfReferenceUID", "") or "").strip()
    ser_uid = str(meta.get("SeriesInstanceUID", "") or "").strip()
    return VolumeCameraSignature(
        bounds=bounds,
        center=center,
        diagonal=diagonal,
        dims=dims,
        frame_of_reference_uid=for_uid,
        series_uid=ser_uid,
    )


def mudanca_geometria_significativa(
    prev: Optional[VolumeCameraSignature],
    cur: Optional[VolumeCameraSignature],
) -> Optional[str]:
    """Retorna motivo descritivo se houve mudança relevante de FoR/origem/FOV/dimensões."""
    if prev is None or cur is None:
        return None

    if (
        prev.frame_of_reference_uid
        and cur.frame_of_reference_uid
        and prev.frame_of_reference_uid != cur.frame_of_reference_uid
    ):
        return "frame_of_reference_uid_alterado"

    dcx = cur.center[0] - prev.center[0]
    dcy = cur.center[1] - prev.center[1]
    dcz = cur.center[2] - prev.center[2]
    dist_center = math.sqrt(dcx * dcx + dcy * dcy + dcz * dcz)
    if dist_center > 0.20 * max(1.0, prev.diagonal):
        return f"centro_deslocado({dist_center:.1f}mm)"

    ratio_diag = cur.diagonal / max(1e-3, prev.diagonal)
    if ratio_diag < 0.75 or ratio_diag > 1.33:
        return f"fov_alterado(diag_ratio={ratio_diag:.2f})"

    for axis_idx in range(3):
        prev_span = prev.bounds[axis_idx * 2 + 1] - prev.bounds[axis_idx * 2]
        cur_span = cur.bounds[axis_idx * 2 + 1] - cur.bounds[axis_idx * 2]
        if prev_span > 1.0 and cur_span > 1.0:
            span_ratio = cur_span / prev_span
            if span_ratio < 0.65 or span_ratio > 1.35:
                return f"fov_alterado(eixo={axis_idx},ratio={span_ratio:.2f})"

    for axis_idx in range(3):
        if prev.dims[axis_idx] > 1 and cur.dims[axis_idx] > 1:
            dim_ratio = float(cur.dims[axis_idx]) / float(prev.dims[axis_idx])
            if dim_ratio < 0.65 or dim_ratio > 1.54:
                return f"dimensoes_alteradas(eixo={axis_idx},ratio={dim_ratio:.2f})"

    return None


def _tamanho_render_window(renderer: Any) -> Optional[Tuple[int, int]]:
    if renderer is None or not hasattr(renderer, "GetRenderWindow"):
        return None
    rw = renderer.GetRenderWindow()
    if rw is None:
        return None
    try:
        sz = rw.GetSize()
        return int(sz[0]), int(sz[1])
    except Exception:
        return None


def _tamanho_valido_viewport(renderer: Any) -> bool:
    sz = _tamanho_render_window(renderer)
    return sz is not None and sz[0] > _MIN_VALID_VIEWPORT_PX and sz[1] > _MIN_VALID_VIEWPORT_PX


def configurar_camera_padrao_visao(
    renderers_2d: Dict[str, Any],
    escala_inicial: Dict[str, float],
    nome_plano: str,
    vtk_image: Any,
    *,
    init_provisional_map: Optional[Dict[str, bool]] = None,
) -> None:
    """Enquadra câmera ortogonal 2D com margem de respiro de 10% e `ResetCameraClippingRange()`."""
    renderer = renderers_2d.get(nome_plano)
    if renderer is None:
        return
    cx, cy, cz = vtk_image.GetCenter()
    cam = renderer.GetActiveCamera()
    cam.SetFocalPoint(cx, cy, cz)
    if nome_plano == "Coronal":
        cam.SetPosition(cx, cy + 500, cz)
        cam.SetViewUp(0, 0, 1)
    elif nome_plano == "Sagital":
        cam.SetPosition(cx - 500, cy, cz)
        cam.SetViewUp(0, 0, 1)
    else:
        cam.SetPosition(cx, cy, cz - 500)
        cam.SetViewUp(0, 1, 0)

    cam.ParallelProjectionOn()
    renderer.ResetCamera()
    bounds = vtk_image.GetBounds()
    span_x = max(1.0, bounds[1] - bounds[0])
    span_y = max(1.0, bounds[3] - bounds[2])
    span_z = max(1.0, bounds[5] - bounds[4])
    if nome_plano == "Coronal":
        half_h_mm, half_w_mm = span_z / 2.0, span_x / 2.0
    elif nome_plano == "Sagital":
        half_h_mm, half_w_mm = span_z / 2.0, span_y / 2.0
    else:
        half_h_mm, half_w_mm = span_y / 2.0, span_x / 2.0

    half_fit_mm = max(half_h_mm, half_w_mm)
    sz = _tamanho_render_window(renderer)
    provisional = True
    if sz is not None and sz[0] > 0 and sz[1] > 0:
        half_fit_mm = max(half_h_mm, half_w_mm / max(0.25, float(sz[0]) / float(sz[1])))
        provisional = not (sz[0] > _MIN_VALID_VIEWPORT_PX and sz[1] > _MIN_VALID_VIEWPORT_PX)
    if init_provisional_map is not None:
        init_provisional_map[nome_plano] = provisional

    escala_base = max(1.0, half_fit_mm * 1.10)
    cam.SetParallelScale(escala_base)
    escala_inicial[nome_plano] = escala_base
    renderer.ResetCameraClippingRange()


def _todos_finitos(vals: Tuple[float, ...]) -> bool:
    return all(math.isfinite(float(v)) for v in vals)


def diagnosticar_camera_2d(
    renderer: Any,
    vtk_image: Any,
    *,
    prev_sig: Optional[VolumeCameraSignature] = None,
    cur_sig: Optional[VolumeCameraSignature] = None,
    init_provisional: bool = False,
    verificar_mudanca_volume: bool = False,
) -> List[str]:
    """Diagnostica anomalias de câmera 2D sem modificar zoom/pan legítimos na mesma série."""
    motivos: List[str] = []
    if renderer is None or vtk_image is None:
        return motivos

    if verificar_mudanca_volume:
        motivo_vol = mudanca_geometria_significativa(prev_sig, cur_sig)
        if motivo_vol:
            motivos.append(motivo_vol)

    if init_provisional and _tamanho_valido_viewport(renderer):
        motivos.append("geometria_inicial_provisoria_resolvida")

    cam = renderer.GetActiveCamera() if hasattr(renderer, "GetActiveCamera") else None
    if cam is None:
        motivos.append("camera_ausente")
        return motivos

    sig = cur_sig or extrair_assinatura_volume(vtk_image)
    if sig is None:
        return motivos
    diag = max(1.0, sig.diagonal)
    b = sig.bounds
    tol = max(15.0, 0.25 * diag)

    fp = cam.GetFocalPoint()
    fp_t = (float(fp[0]), float(fp[1]), float(fp[2]))
    if not _todos_finitos(fp_t):
        motivos.append("focal_point_nao_finito")
    elif (
        fp_t[0] < b[0] - tol or fp_t[0] > b[1] + tol
        or fp_t[1] < b[2] - tol or fp_t[1] > b[3] + tol
        or fp_t[2] < b[4] - tol or fp_t[2] > b[5] + tol
    ):
        motivos.append("focal_point_fora_dos_bounds")

    ps = float(cam.GetParallelScale())
    if not math.isfinite(ps) or ps <= 0.0:
        motivos.append("parallel_scale_invalido")
    elif ps < 0.05 * diag or ps > 4.0 * diag:
        motivos.append(f"parallel_scale_fora_faixa({ps:.2f})")

    pos = cam.GetPosition()
    pos_t = (float(pos[0]), float(pos[1]), float(pos[2]))
    vup = cam.GetViewUp()
    vup_t = (float(vup[0]), float(vup[1]), float(vup[2]))
    if not _todos_finitos(pos_t) or not _todos_finitos(vup_t):
        motivos.append("camera_vetor_nao_finito")
        return motivos

    dist = math.sqrt(
        (pos_t[0] - fp_t[0]) ** 2 + (pos_t[1] - fp_t[1]) ** 2 + (pos_t[2] - fp_t[2]) ** 2
    )
    if dist < 1e-3:
        motivos.append("distancia_camera_degenerada")
    vup_norm = math.sqrt(vup_t[0] ** 2 + vup_t[1] ** 2 + vup_t[2] ** 2)
    if vup_norm < 1e-3:
        motivos.append("view_up_degenerado")

    clip = cam.GetClippingRange()
    near, far = float(clip[0]), float(clip[1])
    if not (math.isfinite(near) and math.isfinite(far)) or near <= 0.0 or far <= near:
        motivos.append("clipping_range_invalido")
    elif dist < near or dist > far:
        motivos.append(f"clipping_range_nao_engloba(dist={dist:.1f},near={near:.1f},far={far:.1f})")

    return motivos


def validar_e_corrigir_camera_2d(
    nav2d: Any,
    visao: Optional[str] = None,
    *,
    contexto: str = "",
    forcar_mudanca_volume: bool = False,
) -> List[str]:
    """Executa watchdog 2D em uma ou todas as visões, resetando apenas visões anômalas."""
    renderers = getattr(nav2d, "renderers_2d", {}) or {}
    alvos = [visao] if visao is not None else list(renderers.keys())
    sig_map: Dict[str, Optional[VolumeCameraSignature]] = getattr(nav2d, "_volume_sig_por_visao", {})
    prov_map: Dict[str, bool] = getattr(nav2d, "_init_size_provisional", {})
    corrigidas: List[str] = []

    for v in alvos:
        renderer = renderers.get(v)
        vol = nav2d.obter_volume_visao(v) if hasattr(nav2d, "obter_volume_visao") else None
        if renderer is None or vol is None:
            continue
        prev_sig = sig_map.get(v)
        cur_sig = extrair_assinatura_volume(vol)
        motivos = diagnosticar_camera_2d(
            renderer,
            vol,
            prev_sig=prev_sig,
            cur_sig=cur_sig,
            init_provisional=bool(prov_map.get(v, False)),
            verificar_mudanca_volume=bool(forcar_mudanca_volume or prev_sig is not None),
        )
        if cur_sig is not None:
            sig_map[v] = cur_sig
        if motivos:
            logger.debug(
                "CameraWatchdog 2D [%s] auto-reset em '%s': %s",
                contexto or "auto",
                v,
                ", ".join(motivos),
            )
            if hasattr(nav2d, "resetar_camera_visao"):
                nav2d.resetar_camera_visao(v)
            corrigidas.append(v)

    return corrigidas


def _diagnosticar_camera_3d(
    renderer: Any,
    vtk_image: Any,
    *,
    prev_sig: Optional[VolumeCameraSignature] = None,
    cur_sig: Optional[VolumeCameraSignature] = None,
    init_provisional: bool = False,
    verificar_mudanca_volume: bool = False,
) -> List[str]:
    motivos: List[str] = []
    if renderer is None or vtk_image is None:
        return motivos
    if verificar_mudanca_volume:
        motivo_vol = mudanca_geometria_significativa(prev_sig, cur_sig)
        if motivo_vol:
            motivos.append(motivo_vol)
    if init_provisional and _tamanho_valido_viewport(renderer):
        motivos.append("geometria_inicial_provisoria_resolvida")

    cam = renderer.GetActiveCamera() if hasattr(renderer, "GetActiveCamera") else None
    if cam is None:
        return motivos + ["camera_3d_ausente"]

    sig = cur_sig or extrair_assinatura_volume(vtk_image)
    if sig is None:
        return motivos
    diag = max(1.0, sig.diagonal)
    b = sig.bounds
    tol = max(20.0, 0.50 * diag)

    fp = cam.GetFocalPoint()
    fp_t = (float(fp[0]), float(fp[1]), float(fp[2]))
    if not _todos_finitos(fp_t):
        motivos.append("focal_point_3d_nao_finito")
    elif (
        fp_t[0] < b[0] - tol or fp_t[0] > b[1] + tol
        or fp_t[1] < b[2] - tol or fp_t[1] > b[3] + tol
        or fp_t[2] < b[4] - tol or fp_t[2] > b[5] + tol
    ):
        motivos.append("focal_point_3d_fora_dos_bounds")

    pos = cam.GetPosition()
    pos_t = (float(pos[0]), float(pos[1]), float(pos[2]))
    vup = cam.GetViewUp()
    vup_t = (float(vup[0]), float(vup[1]), float(vup[2]))
    if not _todos_finitos(pos_t) or not _todos_finitos(vup_t):
        return motivos + ["camera_3d_vetor_nao_finito"]

    dist = math.sqrt((pos_t[0] - fp_t[0]) ** 2 + (pos_t[1] - fp_t[1]) ** 2 + (pos_t[2] - fp_t[2]) ** 2)
    if dist < 0.05 * diag or dist > 25.0 * diag:
        motivos.append(f"distancia_camera_3d_fora_faixa({dist:.1f})")
    if math.sqrt(vup_t[0] ** 2 + vup_t[1] ** 2 + vup_t[2] ** 2) < 1e-3:
        motivos.append("view_up_3d_degenerado")

    angle = float(cam.GetViewAngle())
    if not math.isfinite(angle) or angle < 1.0 or angle > 120.0:
        motivos.append(f"view_angle_3d_invalido({angle:.1f})")

    clip = cam.GetClippingRange()
    near, far = float(clip[0]), float(clip[1])
    if not (math.isfinite(near) and math.isfinite(far)) or near <= 0.0 or far <= near:
        motivos.append("clipping_range_3d_invalido")
    elif dist < near or dist > far:
        motivos.append(f"clipping_range_3d_nao_engloba(dist={dist:.1f},near={near:.1f},far={far:.1f})")

    return motivos


def validar_e_corrigir_camera_3d(
    nav3d: Any,
    *,
    contexto: str = "",
    forcar_mudanca_volume: bool = False,
) -> bool:
    """Executa watchdog leve de câmera 3D, resetando apenas se houver anomalia ou troca de geometria."""
    if not hasattr(nav3d, "is_configurado") or not nav3d.is_configurado():
        return False
    mapper = nav3d.volume_ator.GetMapper() if getattr(nav3d, "volume_ator", None) is not None else None
    vol = mapper.GetInput() if mapper is not None else None
    renderer = getattr(nav3d, "renderizador", None)
    if vol is None or renderer is None:
        return False

    prev_sig: Optional[VolumeCameraSignature] = getattr(nav3d, "_volume_sig_3d", None)
    cur_sig = extrair_assinatura_volume(vol)
    init_prov = bool(getattr(nav3d, "_init_size_provisional_3d", False))
    motivos = _diagnosticar_camera_3d(
        renderer,
        vol,
        prev_sig=prev_sig,
        cur_sig=cur_sig,
        init_provisional=init_prov,
        verificar_mudanca_volume=bool(forcar_mudanca_volume or prev_sig is not None),
    )
    if cur_sig is not None:
        nav3d._volume_sig_3d = cur_sig
    if not motivos:
        return False

    logger.debug("CameraWatchdog 3D [%s] auto-reset: %s", contexto or "auto", ", ".join(motivos))
    cam = renderer.GetActiveCamera() if hasattr(renderer, "GetActiveCamera") else None
    if cam is not None and cur_sig is not None:
        cx, cy, cz = cur_sig.center
        cam.ParallelProjectionOff()
        cam.SetFocalPoint(cx, cy, cz)
        cam.SetPosition(cx, cy + max(500.0, 2.2 * cur_sig.diagonal), cz)
        cam.SetViewUp(0, 0, 1)
    if hasattr(renderer, "ResetCamera"):
        renderer.ResetCamera()
    if hasattr(renderer, "ResetCameraClippingRange"):
        renderer.ResetCameraClippingRange()
    nav3d._init_size_provisional_3d = not _tamanho_valido_viewport(renderer)
    return True
