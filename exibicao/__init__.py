# -*- coding: utf-8 -*-
"""
Módulo de exibição do arquivo DICOM.
Orquestra Layout4Up (1-up / 3-up 1+2 / 4-up / 3D), LayoutDinamico (1x2..2x3)
e a BarraContextualFlutuante ancorada no topo dos viewports.
"""
from __future__ import annotations

from typing import Any, Optional

from PyQt6.QtWidgets import QVBoxLayout, QWidget

from ui.contextual_bars import BarraContextualFlutuante


class CoordenadorExibicao(QWidget):
    """
    Coordenador principal de layouts e barra contextual flutuante.
    """

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.layout_principal = QVBoxLayout(self)
        self.layout_principal.setContentsMargins(0, 0, 0, 0)
        self.layout_principal.setSpacing(0)

        from .layout_4_up import Layout4Up

        self.widget_layout_ativo: Any = Layout4Up(self)
        self.layout_principal.addWidget(self.widget_layout_ativo)

        # Barra/Pílula contextual flutuante sobre o topo dos viewports
        self.barra_contextual = BarraContextualFlutuante(self)
        self.barra_contextual.raise_()

    def resizeEvent(self, event: Any) -> None:
        super().resizeEvent(event)
        if hasattr(self, "barra_contextual") and self.barra_contextual is not None:
            self.barra_contextual.reposicionar()

    def definir_layout(self, tipo_layout: str) -> None:
        win: Any = self.window()
        if win is not None:
            sched_win = getattr(win, "render_scheduler", None)
            if sched_win is not None and hasattr(sched_win, "cancel_all"):
                sched_win.cancel_all()
            coord_nav = getattr(win, "coordenador_navegacao", None)
            sched_nav = getattr(coord_nav, "render_scheduler", None) if coord_nav is not None else None
            if sched_nav is not None and hasattr(sched_nav, "cancel_all"):
                sched_nav.cancel_all()

        if hasattr(self, "widget_layout_ativo") and self.widget_layout_ativo is not None:
            for q in getattr(self.widget_layout_ativo, "visoes", {}).values():
                inter = getattr(q, "interactor", None)
                if inter is not None:
                    try:
                        inter.Finalize()
                    except Exception:
                        pass
            self.layout_principal.removeWidget(self.widget_layout_ativo)
            self.widget_layout_ativo.deleteLater()
            self.widget_layout_ativo = None

        if tipo_layout in ("MPR", "Normal", "4-Up", "4-up", "3-up", "3-up-1plus2", "1-up", "3d"):
            from .layout_4_up import Layout4Up

            self.widget_layout_ativo = Layout4Up(self)
            if tipo_layout in ("1-up", "3-up", "3-up-1plus2", "4-up", "3d"):
                self.widget_layout_ativo.aplicar_modo_visualizacao(tipo_layout)
        elif tipo_layout in ("1x2", "1x3", "2x2", "2x3"):
            from .multiplas_telas import LayoutDinamico

            self.widget_layout_ativo = LayoutDinamico(self)
            linhas, colunas = map(int, tipo_layout.split("x"))
            self.widget_layout_ativo.configurar_grade(linhas, colunas)

        if self.widget_layout_ativo is not None:
            self.layout_principal.addWidget(self.widget_layout_ativo)

        if hasattr(self, "barra_contextual") and self.barra_contextual is not None:
            self.barra_contextual.raise_()
            self.barra_contextual.reposicionar()
