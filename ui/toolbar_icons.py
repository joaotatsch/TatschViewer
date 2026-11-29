# -*- coding: utf-8 -*-
"""
Ícones vetoriais monocromáticos/tintados nítidos para a toolbar clínica (HiDPI 2x).

Garante contraste uniforme sobre o fundo escuro `#14181f` e escala idêntica (20×20)
em todos os botões, eliminando ícones PNG de baixo contraste (como o antigo `Layout`).
"""
from __future__ import annotations

import os
import sys
from typing import Any, Callable, Dict, Optional

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QBrush, QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap

_ICON_CACHE: Dict[str, QIcon] = {}
_SVG_RENDERER_CACHE: Dict[str, Any] = {}


def _resolver_caminho_icone(nome_arquivo: str) -> Optional[str]:
    """Localiza arquivo de ícone em `icones/` tanto em execução local quanto no bundle PyInstaller."""
    bases = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        bases.append(str(meipass))
    bases.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    bases.append(os.getcwd())
    for base in bases:
        cand = os.path.join(base, "icones", nome_arquivo)
        if os.path.exists(cand):
            return cand
    return None


def _render_svg_file(svg_filename: str, size: int = 44) -> Optional[QIcon]:
    """Renderiza um ícone SVG real em pixmap HiDPI 2x via `QtSvg`, com fallback seguro."""
    caminho = _resolver_caminho_icone(svg_filename)
    if not caminho:
        return None
    try:
        from PyQt6.QtSvg import QSvgRenderer

        renderer = QSvgRenderer(caminho)
        if not renderer.isValid():
            return None
        pix = QPixmap(size, size)
        pix.fill(Qt.GlobalColor.transparent)
        p = QPainter(pix)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        renderer.render(p, QRectF(0, 0, float(size), float(size)))
        p.end()
        return QIcon(pix)
    except Exception:
        return None


def _render_icon(draw_fn: Callable[[QPainter, QColor, QColor], None], size: int = 44) -> QIcon:
    pix = QPixmap(size, size)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.scale(size / 24.0, size / 24.0)
    fg = QColor("#dbe4f0")
    accent = QColor("#00a8ff")
    draw_fn(p, fg, accent)
    p.end()
    return QIcon(pix)


def _pen(color: QColor, width: float = 1.9) -> QPen:
    pen = QPen(color, width)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    return pen


def _draw_open(p: QPainter, fg: QColor, accent: QColor) -> None:
    p.setPen(_pen(fg, 1.8))
    p.setBrush(Qt.BrushStyle.NoBrush)
    path = QPainterPath()
    path.moveTo(3, 7)
    path.lineTo(3, 18.5)
    path.quadTo(3, 20, 4.5, 20)
    path.lineTo(19.5, 20)
    path.quadTo(21, 20, 21, 18.5)
    path.lineTo(21, 9)
    path.quadTo(21, 7.5, 19.5, 7.5)
    path.lineTo(11.5, 7.5)
    path.lineTo(9.5, 5.2)
    path.lineTo(4.5, 5.2)
    path.quadTo(3, 5.2, 3, 7)
    p.drawPath(path)
    p.setPen(_pen(accent, 1.7))
    p.drawLine(QPointF(7.5, 13.5), QPointF(16.5, 13.5))


def _draw_layout(p: QPainter, fg: QColor, accent: QColor) -> None:
    # Grade 1+2 assimétrica de alto contraste (representa visualmente o layout clínico)
    p.setPen(_pen(fg, 1.8))
    p.setBrush(QBrush(QColor(0, 168, 255, 55)))
    p.drawRoundedRect(QRectF(3.2, 3.5, 8.2, 17.0), 1.8, 1.8)
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawRoundedRect(QRectF(13.2, 3.5, 7.6, 7.6), 1.8, 1.8)
    p.setPen(_pen(accent, 1.8))
    p.drawRoundedRect(QRectF(13.2, 12.9, 7.6, 7.6), 1.8, 1.8)


def _draw_sync(p: QPainter, fg: QColor, accent: QColor) -> None:
    p.setPen(_pen(fg, 1.9))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawRoundedRect(QRectF(3.0, 9.0, 9.0, 6.0), 3.0, 3.0)
    p.setPen(_pen(accent, 1.9))
    p.drawRoundedRect(QRectF(12.0, 9.0, 9.0, 6.0), 3.0, 3.0)
    p.setPen(_pen(fg, 1.8))
    p.drawLine(QPointF(9.0, 12.0), QPointF(15.0, 12.0))


def _draw_wl(p: QPainter, fg: QColor, accent: QColor) -> None:
    # Círculo clássico metade preenchido (Contraste / Window-Level)
    p.setPen(_pen(fg, 1.9))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawEllipse(QRectF(4.0, 4.0, 16.0, 16.0))
    path = QPainterPath()
    path.moveTo(12.0, 4.0)
    path.arcTo(QRectF(4.0, 4.0, 16.0, 16.0), 90, 180)
    path.closeSubpath()
    p.setBrush(QBrush(accent))
    p.setPen(Qt.PenStyle.NoPen)
    p.drawPath(path)


def _draw_zoom(p: QPainter, fg: QColor, accent: QColor) -> None:
    p.setPen(_pen(fg, 1.9))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawEllipse(QRectF(4.2, 4.2, 11.6, 11.6))
    p.drawLine(QPointF(14.3, 14.3), QPointF(19.8, 19.8))
    p.setPen(_pen(accent, 1.7))
    p.drawLine(QPointF(7.4, 10.0), QPointF(12.6, 10.0))
    p.drawLine(QPointF(10.0, 7.4), QPointF(10.0, 12.6))


def _draw_pan(p: QPainter, fg: QColor, accent: QColor) -> None:
    p.setPen(_pen(fg, 1.8))
    p.drawLine(QPointF(12.0, 3.8), QPointF(12.0, 20.2))
    p.drawLine(QPointF(3.8, 12.0), QPointF(20.2, 12.0))
    p.setPen(_pen(accent, 1.8))
    # Pontas de seta nas 4 direções
    for pts in (
        [(9.5, 6.3), (12.0, 3.8), (14.5, 6.3)],
        [(9.5, 17.7), (12.0, 20.2), (14.5, 17.7)],
        [(6.3, 9.5), (3.8, 12.0), (6.3, 14.5)],
        [(17.7, 9.5), (20.2, 12.0), (17.7, 14.5)],
    ):
        p.drawLine(QPointF(*pts[0]), QPointF(*pts[1]))
        p.drawLine(QPointF(*pts[1]), QPointF(*pts[2]))


def _draw_reset(p: QPainter, fg: QColor, accent: QColor) -> None:
    p.setPen(_pen(fg, 1.9))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawArc(QRectF(4.5, 4.5, 15.0, 15.0), 40 * 16, 285 * 16)
    p.setPen(_pen(accent, 2.0))
    p.drawLine(QPointF(4.6, 5.2), QPointF(4.6, 9.8))
    p.drawLine(QPointF(4.6, 9.8), QPointF(9.2, 9.8))


def _draw_presets(p: QPainter, fg: QColor, accent: QColor) -> None:
    p.setPen(_pen(fg, 1.8))
    for y in (6.5, 12.0, 17.5):
        p.drawLine(QPointF(4.0, y), QPointF(20.0, y))
    p.setPen(_pen(accent, 1.8))
    p.setBrush(QBrush(QColor("#14181f")))
    p.drawEllipse(QPointF(8.5, 6.5), 2.1, 2.1)
    p.drawEllipse(QPointF(15.5, 12.0), 2.1, 2.1)
    p.drawEllipse(QPointF(10.5, 17.5), 2.1, 2.1)


def _draw_mip(p: QPainter, fg: QColor, accent: QColor) -> None:
    p.setPen(_pen(fg, 1.7))
    p.setBrush(Qt.BrushStyle.NoBrush)
    for dy, col in ((0.0, accent), (4.5, fg), (9.0, fg)):
        p.setPen(_pen(col, 1.7))
        path = QPainterPath()
        path.moveTo(12.0, 4.0 + dy)
        path.lineTo(20.0, 7.6 + dy)
        path.lineTo(12.0, 11.2 + dy)
        path.lineTo(4.0, 7.6 + dy)
        path.closeSubpath()
        p.drawPath(path)


def _draw_crosshair(p: QPainter, fg: QColor, accent: QColor) -> None:
    p.setPen(_pen(fg, 1.8))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawEllipse(QRectF(5.5, 5.5, 13.0, 13.0))
    p.setPen(_pen(accent, 1.8))
    p.drawLine(QPointF(12.0, 2.8), QPointF(12.0, 8.2))
    p.drawLine(QPointF(12.0, 15.8), QPointF(12.0, 21.2))
    p.drawLine(QPointF(2.8, 12.0), QPointF(8.2, 12.0))
    p.drawLine(QPointF(15.8, 12.0), QPointF(21.2, 12.0))


def _draw_reslice(p: QPainter, fg: QColor, accent: QColor) -> None:
    p.setPen(_pen(fg, 1.8))
    p.drawLine(QPointF(4.0, 18.0), QPointF(20.0, 6.0))
    p.setPen(_pen(accent, 1.8))
    p.drawLine(QPointF(6.0, 4.0), QPointF(18.0, 20.0))
    p.setBrush(QBrush(accent))
    p.drawEllipse(QPointF(12.0, 12.0), 2.0, 2.0)


def _draw_ruler(p: QPainter, fg: QColor, accent: QColor) -> None:
    p.setPen(_pen(fg, 1.8))
    p.drawLine(QPointF(4.5, 19.5), QPointF(19.5, 4.5))
    p.setPen(_pen(accent, 1.8))
    p.drawLine(QPointF(3.5, 16.5), QPointF(7.5, 20.5))
    p.drawLine(QPointF(16.5, 3.5), QPointF(20.5, 7.5))
    p.setPen(_pen(fg, 1.5))
    p.drawLine(QPointF(9.0, 12.0), QPointF(11.0, 14.0))
    p.drawLine(QPointF(12.0, 9.0), QPointF(14.0, 11.0))


def _draw_ellipse(p: QPainter, fg: QColor, accent: QColor) -> None:
    p.setPen(_pen(fg, 1.8))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawEllipse(QRectF(4.0, 6.0, 16.0, 12.0))
    p.setPen(_pen(accent, 1.6))
    p.drawPoint(QPointF(12.0, 12.0))
    p.drawEllipse(QPointF(12.0, 12.0), 1.5, 1.5)


def _draw_vascular(p: QPainter, fg: QColor, accent: QColor) -> None:
    # Cubo 3D estilizado
    p.setPen(_pen(fg, 1.7))
    p.setBrush(Qt.BrushStyle.NoBrush)
    top = QPainterPath()
    top.moveTo(12, 3.5)
    top.lineTo(19.5, 7.5)
    top.lineTo(12, 11.5)
    top.lineTo(4.5, 7.5)
    top.closeSubpath()
    p.drawPath(top)
    p.drawLine(QPointF(4.5, 7.5), QPointF(4.5, 16.5))
    p.drawLine(QPointF(4.5, 16.5), QPointF(12, 20.5))
    p.drawLine(QPointF(12, 20.5), QPointF(19.5, 16.5))
    p.drawLine(QPointF(19.5, 16.5), QPointF(19.5, 7.5))
    p.setPen(_pen(accent, 1.8))
    p.drawLine(QPointF(12, 11.5), QPointF(12, 20.5))


def _draw_anonymize(p: QPainter, fg: QColor, accent: QColor) -> None:
    p.setPen(_pen(fg, 1.8))
    p.setBrush(Qt.BrushStyle.NoBrush)
    shield = QPainterPath()
    shield.moveTo(12.0, 3.5)
    shield.lineTo(19.0, 6.2)
    shield.lineTo(19.0, 12.2)
    shield.quadTo(19.0, 17.8, 12.0, 20.5)
    shield.quadTo(5.0, 17.8, 5.0, 12.2)
    shield.lineTo(5.0, 6.2)
    shield.closeSubpath()
    p.drawPath(shield)
    p.setPen(_pen(accent, 2.0))
    p.drawLine(QPointF(8.6, 12.2), QPointF(11.0, 14.6))
    p.drawLine(QPointF(11.0, 14.6), QPointF(15.6, 9.6))


def _draw_mouse(p: QPainter, fg: QColor, accent: QColor) -> None:
    # Ícone vetorial limpo de mouse clínico com roda destacada em azul
    p.setPen(_pen(fg, 1.8))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawRoundedRect(QRectF(6.2, 3.4, 11.6, 17.2), 5.6, 5.6)
    p.drawLine(QPointF(6.4, 10.2), QPointF(17.6, 10.2))
    p.drawLine(QPointF(12.0, 3.6), QPointF(12.0, 10.0))
    p.setPen(_pen(accent, 2.2))
    p.drawLine(QPointF(12.0, 5.8), QPointF(12.0, 8.6))


def _draw_mouse_button(p: QPainter, fg: QColor, highlight: QColor, lado: str) -> None:
    """Fallback QPainter equivalente aos SVGs `icones/mouse_{left,middle,right}.svg`."""
    body = QPainterPath()
    body.addRoundedRect(QRectF(5.0, 2.5, 14.0, 19.0), 7.0, 7.0)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QBrush(QColor("#18212e")))
    p.drawPath(body)

    if lado in ("left", "right"):
        p.save()
        p.setClipPath(body)
        p.setBrush(QBrush(highlight))
        rx = 5.0 if lado == "left" else 12.0
        p.drawRect(QRectF(rx, 2.5, 7.0, 9.0))
        p.restore()

    p.setPen(_pen(fg, 1.5))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawLine(QPointF(12.0, 2.5), QPointF(12.0, 11.5))
    p.drawLine(QPointF(5.0, 11.5), QPointF(19.0, 11.5))
    p.setPen(_pen(fg, 1.7))
    p.drawPath(body)

    if lado == "middle":
        p.setPen(_pen(QColor("#ecfdf5"), 1.2))
        p.setBrush(QBrush(highlight))
        p.drawRoundedRect(QRectF(9.8, 4.5, 4.4, 6.2), 2.2, 2.2)
    else:
        p.setPen(_pen(fg, 1.2))
        p.setBrush(QBrush(QColor("#0f1520")))
        p.drawRoundedRect(QRectF(10.7, 5.2, 2.6, 4.6), 1.3, 1.3)


def _draw_mouse_left(p: QPainter, fg: QColor, _accent: QColor) -> None:
    _draw_mouse_button(p, fg, QColor("#00a8ff"), "left")


def _draw_mouse_middle(p: QPainter, fg: QColor, _accent: QColor) -> None:
    _draw_mouse_button(p, fg, QColor("#10b981"), "middle")


def _draw_mouse_right(p: QPainter, fg: QColor, _accent: QColor) -> None:
    _draw_mouse_button(p, fg, QColor("#f59e0b"), "right")


def _draw_atlas(p: QPainter, _fg: QColor, _accent: QColor) -> None:
    # Fallback colorido multi-lobo em caso de ausência do SVG
    lobos = [
        ("#38bdf8", QRectF(4.0, 5.0, 8.0, 8.5)),
        ("#a855f7", QRectF(11.5, 4.5, 8.5, 7.5)),
        ("#f59e0b", QRectF(4.8, 12.2, 8.8, 6.2)),
        ("#10b981", QRectF(13.0, 11.2, 7.2, 6.4)),
        ("#f43f5e", QRectF(11.8, 16.6, 6.2, 4.4)),
    ]
    p.setPen(_pen(QColor("#0f172a"), 1.2))
    for cor, rect in lobos:
        p.setBrush(QBrush(QColor(cor)))
        p.drawRoundedRect(rect, 3.0, 3.0)


def _draw_eye(p: QPainter, fg: QColor, accent: QColor) -> None:
    p.setPen(_pen(fg, 1.8))
    p.setBrush(Qt.BrushStyle.NoBrush)
    path = QPainterPath()
    path.moveTo(2.8, 12.0)
    path.quadTo(12.0, 4.2, 21.2, 12.0)
    path.quadTo(12.0, 19.8, 2.8, 12.0)
    p.drawPath(path)
    p.setPen(_pen(accent, 1.8))
    p.setBrush(QBrush(accent))
    p.drawEllipse(QPointF(12.0, 12.0), 2.8, 2.8)


def _draw_eye_off(p: QPainter, fg: QColor, _accent: QColor) -> None:
    p.setPen(_pen(QColor("#94a3b8"), 1.8))
    p.setBrush(Qt.BrushStyle.NoBrush)
    path = QPainterPath()
    path.moveTo(2.8, 12.0)
    path.quadTo(12.0, 4.2, 21.2, 12.0)
    path.quadTo(12.0, 19.8, 2.8, 12.0)
    p.drawPath(path)
    p.setPen(_pen(QColor("#f43f5e"), 2.0))
    p.drawLine(QPointF(4.2, 19.5), QPointF(19.8, 4.5))


_SVG_FILES: Dict[str, str] = {
    "mouse_left": "mouse_left.svg",
    "mouse_middle": "mouse_middle.svg",
    "mouse_right": "mouse_right.svg",
    "atlas": "atlas_brain.svg",
}
_SVG_SIZES: Dict[str, int] = {"atlas": 64}

_DRAWERS: Dict[str, Callable[[QPainter, QColor, QColor], None]] = {
    "open": _draw_open,
    "layout": _draw_layout,
    "sync": _draw_sync,
    "wl": _draw_wl,
    "zoom": _draw_zoom,
    "pan": _draw_pan,
    "reset": _draw_reset,
    "presets": _draw_presets,
    "mip": _draw_mip,
    "crosshair": _draw_crosshair,
    "reslice": _draw_reslice,
    "ruler": _draw_ruler,
    "ellipse": _draw_ellipse,
    "vascular": _draw_vascular,
    "anonymize": _draw_anonymize,
    "mouse": _draw_mouse,
    "mouse_left": _draw_mouse_left,
    "mouse_middle": _draw_mouse_middle,
    "mouse_right": _draw_mouse_right,
    "atlas": _draw_atlas,
    "eye": _draw_eye,
    "eye_off": _draw_eye_off,
}


def obter_svg_renderer_toolbar(nome: str) -> Optional[Any]:
    """Retorna um `QSvgRenderer` cacheado e vivo para renderização vetorial nítida em qualquer DPI."""
    from PyQt6 import sip

    cached = _SVG_RENDERER_CACHE.get(nome)
    if cached is not None:
        try:
            if not sip.isdeleted(cached):
                return cached
        except Exception:
            pass
        _SVG_RENDERER_CACHE.pop(nome, None)
    svg_name = _SVG_FILES.get(nome)
    if svg_name is None:
        return None
    caminho = _resolver_caminho_icone(svg_name)
    if not caminho:
        return None
    try:
        from PyQt6.QtCore import QCoreApplication
        from PyQt6.QtSvg import QSvgRenderer

        renderer = QSvgRenderer(caminho, QCoreApplication.instance())
        if renderer.isValid():
            _SVG_RENDERER_CACHE[nome] = renderer
            return renderer
    except Exception:
        return None
    return None


def obter_icone_toolbar(nome: str) -> QIcon:
    """Retorna um `QIcon` vetorial nítido e cacheado (SVG quando disponível, com fallback QPainter)."""
    if nome not in _ICON_CACHE:
        sz = _SVG_SIZES.get(nome, 44)
        svg_name = _SVG_FILES.get(nome)
        if svg_name is not None:
            svg_icon = _render_svg_file(svg_name, size=sz)
            if svg_icon is not None and not svg_icon.isNull():
                _ICON_CACHE[nome] = svg_icon
                return _ICON_CACHE[nome]
        drawer = _DRAWERS.get(nome)
        if drawer is None:
            return QIcon()
        _ICON_CACHE[nome] = _render_icon(drawer, size=sz)
    return _ICON_CACHE[nome]
