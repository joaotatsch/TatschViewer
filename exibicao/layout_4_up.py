# -*- coding: utf-8 -*-
"""
Coordenador de modos de exibição MPR (`Layout4Up`: `1-up`, `3-up` 1+2 assimétrico, `4-up` e `3D`).
Re-exporta `QuadranteVisualizador` e `FiltroDuploClique` de `exibicao.quadrante_visualizador`.
"""
from __future__ import annotations

from typing import Dict, List, Optional

from PyQt6.QtWidgets import QGridLayout, QWidget

from exibicao.quadrante_visualizador import (
    FiltroDuploClique,  # noqa: F401 (re-export)
    QuadranteVisualizador,  # noqa: F401 (re-export)
)


class Layout4Up(QWidget):
    """
    Coordenador de modos MPR:
    - `1-up`: Axial em tela cheia
    - `3-up`: Assimétrico 1+2 (Axial 50% esquerdo inteiro + Coronal/Sagital empilhados à direita)
    - `4-up`: Grade 2x2 (Axial, 3D, Coronal, Sagital)
    - `3d`: Reconstrução 3D em tela cheia
    """

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.layout_grade = QGridLayout(self)
        self.layout_grade.setContentsMargins(2, 2, 2, 2)
        self.layout_grade.setSpacing(4)

        self.visoes: Dict[str, QuadranteVisualizador] = {}
        self.quadrante_maximizado: Optional[QuadranteVisualizador] = None
        self.modo_atual: str = "3-up-1plus2"
        self.filtros: List[FiltroDuploClique] = []
        self.inicializar_telas()

    def inicializar_telas(self) -> None:
        self.visoes["Axial"] = QuadranteVisualizador("AXIAL", self)
        self.visoes["Sagital"] = QuadranteVisualizador("SAGITAL", self)
        self.visoes["Coronal"] = QuadranteVisualizador("CORONAL", self)
        self.visoes["3D"] = QuadranteVisualizador("3D RECONSTRUCTION", self)

        # Inicia em 3-up-1plus2 (Ax, Sag e Cor) mantendo o viewport 3D oculto e estritamente lazy
        self._posicionar_grade_3up()
        self.visoes["3D"].hide()

        for visao in self.visoes.values():
            filtro = FiltroDuploClique(self, visao)
            visao.interactor.installEventFilter(filtro)
            self.filtros.append(filtro)

    def _limpar_grade(self) -> None:
        for v in self.visoes.values():
            self.layout_grade.removeWidget(v)

    def _posicionar_grade_3up(self) -> None:
        self._limpar_grade()
        self.layout_grade.addWidget(self.visoes["Axial"], 0, 0, 2, 1)
        self.layout_grade.addWidget(self.visoes["Coronal"], 0, 1, 1, 1)
        self.layout_grade.addWidget(self.visoes["Sagital"], 1, 1, 1, 1)
        self.layout_grade.setRowStretch(0, 1)
        self.layout_grade.setRowStretch(1, 1)
        self.layout_grade.setColumnStretch(0, 1)
        self.layout_grade.setColumnStretch(1, 1)

    def _posicionar_grade_padrao(self) -> None:
        self._limpar_grade()
        self.layout_grade.addWidget(self.visoes["Axial"], 0, 0)
        self.layout_grade.addWidget(self.visoes["3D"], 0, 1)
        self.layout_grade.addWidget(self.visoes["Coronal"], 1, 0)
        self.layout_grade.addWidget(self.visoes["Sagital"], 1, 1)
        self.layout_grade.setRowStretch(0, 1)
        self.layout_grade.setRowStretch(1, 1)
        self.layout_grade.setColumnStretch(0, 1)
        self.layout_grade.setColumnStretch(1, 1)

    def alternar_maximizacao(self, quadrante: QuadranteVisualizador) -> None:
        if self.quadrante_maximizado is None:
            self._limpar_grade()
            for v in self.visoes.values():
                if v is not quadrante:
                    v.hide()
            self.layout_grade.addWidget(quadrante, 0, 0, 2, 2)
            quadrante.show()
            quadrante.garantir_interactor_inicializado()
            self.layout_grade.setRowStretch(0, 1)
            self.layout_grade.setRowStretch(1, 0)
            self.layout_grade.setColumnStretch(0, 1)
            self.layout_grade.setColumnStretch(1, 0)
            self.quadrante_maximizado = quadrante
        else:
            self.quadrante_maximizado = None
            self.aplicar_modo_visualizacao(self.modo_atual)

    def aplicar_modo_visualizacao(self, modo: str) -> None:
        modo_norm = "4-up" if modo not in ("1-up", "3-up", "3-up-1plus2", "3d") else modo
        if self.quadrante_maximizado is None and self.modo_atual == modo_norm:
            esperados = (
                ("Axial",) if modo_norm == "1-up" else
                ("Axial", "Coronal", "Sagital") if modo_norm in ("3-up", "3-up-1plus2") else
                ("3D",) if modo_norm == "3d" else
                ("Axial", "Coronal", "Sagital", "3D")
            )
            if all(not self.visoes[k].isHidden() for k in esperados) and all(
                self.visoes[k].isHidden() for k in self.visoes if k not in esperados
            ):
                for k in esperados:
                    self.visoes[k].garantir_interactor_inicializado()
                return

        self.quadrante_maximizado = None
        self.modo_atual = modo_norm
        self._limpar_grade()

        if modo == "1-up":
            self.layout_grade.addWidget(self.visoes["Axial"], 0, 0, 2, 2)
            self.visoes["Axial"].show()
            self.visoes["Axial"].garantir_interactor_inicializado()
            self.visoes["Sagital"].hide()
            self.visoes["Coronal"].hide()
            self.visoes["3D"].hide()
            self.layout_grade.setRowStretch(0, 1)
            self.layout_grade.setRowStretch(1, 0)
            self.layout_grade.setColumnStretch(0, 1)
            self.layout_grade.setColumnStretch(1, 0)

        elif modo in ("3-up", "3-up-1plus2"):
            self._posicionar_grade_3up()
            self.visoes["Axial"].show()
            self.visoes["Coronal"].show()
            self.visoes["Sagital"].show()
            self.visoes["Axial"].garantir_interactor_inicializado()
            self.visoes["Coronal"].garantir_interactor_inicializado()
            self.visoes["Sagital"].garantir_interactor_inicializado()
            self.visoes["3D"].hide()

        elif modo == "3d":
            self.layout_grade.addWidget(self.visoes["3D"], 0, 0, 2, 2)
            self.visoes["Axial"].hide()
            self.visoes["Sagital"].hide()
            self.visoes["Coronal"].hide()
            self.visoes["3D"].show()
            self.visoes["3D"].garantir_interactor_inicializado()
            self.layout_grade.setRowStretch(0, 1)
            self.layout_grade.setRowStretch(1, 0)
            self.layout_grade.setColumnStretch(0, 1)
            self.layout_grade.setColumnStretch(1, 0)

        else:  # "4-up"
            self.modo_atual = "4-up"
            self._posicionar_grade_padrao()
            for q in self.visoes.values():
                q.show()
                q.garantir_interactor_inicializado()
