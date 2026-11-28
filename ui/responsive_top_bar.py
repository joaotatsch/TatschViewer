# -*- coding: utf-8 -*-
"""
Componentes estruturais da janela principal:
- `ResponsiveTopBar`: barra superior responsiva com container direito fixo (`Anonimizar` + `⋮`).
- Fábrica de botões/separadores da toolbar e resolução de recursos em `icones/`.
- `construir_tela_boas_vindas`: tela inicial limpa estilo OHIF.
"""
from __future__ import annotations

import os
import sys
from typing import Any, List, Optional

from PyQt6.QtCore import QRectF, QSize, Qt
from PyQt6.QtGui import QBrush, QColor, QIcon, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap
from PyQt6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from traducoes import tr
from ui.toolbar_icons import obter_icone_toolbar

ICON_SIZE = QSize(18, 18)


def criar_separador_barra(parent: QWidget) -> QFrame:
    sep = QFrame(parent)
    sep.setObjectName("toolbar_vsep")
    sep.setFixedSize(1, 22)
    sep.setStyleSheet("QFrame#toolbar_vsep { background-color: #2b3342; border: none; }")
    return sep


def resolver_recurso_icone(nome_arquivo: str) -> Optional[str]:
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


def criar_icone_cd() -> QIcon:
    caminho_icone = resolver_recurso_icone("cd_dvd.png")
    if caminho_icone and os.path.exists(caminho_icone):
        return QIcon(caminho_icone)

    tamanho = 40
    pixmap = QPixmap(tamanho, tamanho)
    pixmap.fill(Qt.GlobalColor.transparent)

    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.scale(tamanho / 72.0, tamanho / 72.0)

    caminho_disco = QPainterPath()
    caminho_disco.addEllipse(QRectF(6, 6, 60, 60))
    caminho_furo = QPainterPath()
    caminho_furo.addEllipse(QRectF(29, 29, 14, 14))
    caminho_anel = caminho_disco.subtracted(caminho_furo)

    grad = QLinearGradient(6, 6, 66, 66)
    grad.setColorAt(0.0, QColor("#d8e6f3"))
    grad.setColorAt(0.35, QColor("#7ab8e6"))
    grad.setColorAt(0.5, QColor("#f0f6fc"))
    grad.setColorAt(0.65, QColor("#007acc"))
    grad.setColorAt(1.0, QColor("#a8c6df"))

    painter.setPen(QPen(QColor("#00a8ff"), 2.2))
    painter.setBrush(QBrush(grad))
    painter.drawPath(caminho_anel)

    painter.setPen(QPen(QColor("#4a6b82"), 1.6))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawEllipse(QRectF(23, 23, 26, 26))
    painter.end()
    return QIcon(pixmap)


def novo_botao_menu(parent: QWidget, texto: str, icone: QIcon, tooltip: str) -> QToolButton:
    btn = QToolButton(parent)
    btn.setText(texto)
    if not icone.isNull():
        btn.setIcon(icone)
        btn.setIconSize(ICON_SIZE)
        btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
    else:
        btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
    btn.setToolTip(tooltip)
    btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
    btn.setCursor(Qt.CursorShape.PointingHandCursor)
    return btn


def novo_botao_acao(
    parent: QWidget,
    texto: str,
    icone: QIcon,
    tooltip: str,
    checkable: bool = False,
) -> QToolButton:
    btn = QToolButton(parent)
    btn.setText(texto)
    if not icone.isNull():
        btn.setIcon(icone)
        btn.setIconSize(ICON_SIZE)
        btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
    else:
        btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
    btn.setToolTip(tooltip)
    btn.setCheckable(checkable)
    btn.setCursor(Qt.CursorShape.PointingHandCursor)
    return btn


class ResponsiveTopBar(QWidget):
    """
    Container responsivo da barra superior:
    - Mantém `Anonimizar` e `⋮` ancorados em um container direito fixo (fora de overflow).
    - Compacta automaticamente botões secundários quando a janela fica estreita (< 1180 px e < 940 px),
      garantindo visibilidade integral de `Anonimizar` e `⋮` em 1024–1280 px sem cortar controles.
    """

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("responsive_top_bar")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setMinimumWidth(200)

        self._nivel_compacto: int = -1
        self._botoes_nivel1: List[QToolButton] = []
        self._botoes_nivel2: List[QToolButton] = []

        self._root_layout = QHBoxLayout(self)
        self._root_layout.setContentsMargins(4, 2, 4, 2)
        self._root_layout.setSpacing(3)

        self.left_container = QWidget(self)
        self.left_container.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.left_layout = QHBoxLayout(self.left_container)
        self.left_layout.setContentsMargins(0, 0, 0, 0)
        self.left_layout.setSpacing(2)
        self._root_layout.addWidget(self.left_container, 0)

        self._root_layout.addStretch(1)

        self.right_container = QWidget(self)
        self.right_container.setObjectName("toolbar_right_fixed")
        self.right_container.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.right_layout = QHBoxLayout(self.right_container)
        self.right_layout.setContentsMargins(4, 0, 0, 0)
        self.right_layout.setSpacing(3)
        self._root_layout.addWidget(self.right_container, 0, Qt.AlignmentFlag.AlignRight)

    def registrar_botoes_responsaveis(
        self,
        nivel1: List[QToolButton],
        nivel2: List[QToolButton],
    ) -> None:
        self._botoes_nivel1 = list(nivel1)
        self._botoes_nivel2 = list(nivel2)
        self.atualizar_densidade(self.width() if self.width() > 200 else 1200)

    def atualizar_densidade(self, largura_px: int) -> None:
        if largura_px <= 0:
            return
        if largura_px < 960:
            nivel = 2
        elif largura_px < 1260:
            nivel = 1
        else:
            nivel = 0

        if nivel == self._nivel_compacto:
            return
        self._nivel_compacto = nivel

        estilo_n1 = (
            Qt.ToolButtonStyle.ToolButtonIconOnly
            if nivel >= 1
            else Qt.ToolButtonStyle.ToolButtonTextBesideIcon
        )
        estilo_n2 = (
            Qt.ToolButtonStyle.ToolButtonIconOnly
            if nivel >= 2
            else Qt.ToolButtonStyle.ToolButtonTextBesideIcon
        )

        for btn in self._botoes_nivel1:
            if not btn.icon().isNull():
                btn.setToolButtonStyle(estilo_n1)
        for btn in self._botoes_nivel2:
            if not btn.icon().isNull():
                btn.setToolButtonStyle(estilo_n2)

    def resizeEvent(self, event: Any) -> None:
        super().resizeEvent(event)
        self.atualizar_densidade(self.width())


def construir_tela_boas_vindas(main_window: Any) -> QWidget:
    """Constrói a tela inicial limpa estilo OHIF."""
    boas_vindas = QWidget(main_window)
    boas_vindas.setObjectName("welcome_canvas")
    boas_vindas.setStyleSheet("QWidget#welcome_canvas { background-color: #0d0f12; }")

    lay_bv = QVBoxLayout(boas_vindas)
    lay_bv.setContentsMargins(32, 32, 32, 32)
    lay_bv.setSpacing(12)
    lay_bv.addStretch(1)

    caminho_logo = resolver_recurso_icone("logo_tatsch.png")
    if caminho_logo and os.path.exists(caminho_logo):
        pix = QPixmap(caminho_logo)
        if not pix.isNull():
            lbl_logo = QLabel(boas_vindas)
            lbl_logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
            lbl_logo.setPixmap(
                pix.scaled(88, 88, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
            )
            lay_bv.addWidget(lbl_logo)

    lbl_titulo = QLabel("TatschViewer 2.0", boas_vindas)
    lbl_titulo.setAlignment(Qt.AlignmentFlag.AlignCenter)
    lbl_titulo.setStyleSheet("color: #e8eef7; font-size: 22px; font-weight: 700;")
    lay_bv.addWidget(lbl_titulo)

    main_window.lbl_boas_vindas_sub = QLabel(tr("boas_vindas_subtitulo"), boas_vindas)
    main_window.lbl_boas_vindas_sub.setAlignment(Qt.AlignmentFlag.AlignCenter)
    main_window.lbl_boas_vindas_sub.setWordWrap(True)
    main_window.lbl_boas_vindas_sub.setStyleSheet("color: #9aa6b8; font-size: 13px;")
    lay_bv.addWidget(main_window.lbl_boas_vindas_sub)

    row_btn = QHBoxLayout()
    row_btn.addStretch(1)
    main_window.btn_boas_vindas_abrir = QPushButton(tr("btn_abrir"), boas_vindas)
    main_window.btn_boas_vindas_abrir.setIcon(obter_icone_toolbar("open"))
    main_window.btn_boas_vindas_abrir.setCursor(Qt.CursorShape.PointingHandCursor)
    main_window.btn_boas_vindas_abrir.setStyleSheet(
        "QPushButton { background-color: #0066aa; color: #ffffff; border: 1px solid #00a8ff; "
        "border-radius: 6px; padding: 8px 18px; font-size: 13px; font-weight: 700; }"
        "QPushButton:hover { background-color: #007acc; }"
    )
    main_window.btn_boas_vindas_abrir.clicked.connect(main_window.abrir_pasta_dialog)
    row_btn.addWidget(main_window.btn_boas_vindas_abrir)
    row_btn.addStretch(1)
    lay_bv.addLayout(row_btn)

    main_window.lbl_boas_vindas_hint = QLabel(tr("boas_vindas_atalho_hint"), boas_vindas)
    main_window.lbl_boas_vindas_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
    main_window.lbl_boas_vindas_hint.setWordWrap(True)
    main_window.lbl_boas_vindas_hint.setStyleSheet("color: #6b778c; font-size: 11px; margin-top: 6px;")
    lay_bv.addWidget(main_window.lbl_boas_vindas_hint)

    lay_bv.addStretch(1)
    return boas_vindas
