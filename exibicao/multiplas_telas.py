# -*- coding: utf-8 -*-
"""
Layout dinâmico para comparação lado a lado (`1x2`, `1x3`, `2x2`, `2x3`)
com inicialização correta dos interactors VTK e suporte a duplo-clique/maximização.
"""
from __future__ import annotations

from typing import Dict, List, Optional

from PyQt6.QtWidgets import QGridLayout, QWidget

from exibicao.layout_4_up import FiltroDuploClique, QuadranteVisualizador


class LayoutDinamico(QWidget):
    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.layout_grade = QGridLayout(self)
        self.layout_grade.setContentsMargins(2, 2, 2, 2)
        self.layout_grade.setSpacing(3)

        self.todas_telas: List[QuadranteVisualizador] = []
        self.filtros: List[FiltroDuploClique] = []
        self.visoes: Dict[str, QuadranteVisualizador] = {}
        self.quadrante_maximizado: Optional[QuadranteVisualizador] = None
        self._linhas: int = 1
        self._colunas: int = 2

        for i in range(1, 7):
            nome_tela = f"TELA {i}"
            tela = QuadranteVisualizador(nome_tela, self)
            tela.hide()
            tela.interactor.Initialize()
            filtro = FiltroDuploClique(self, tela)
            tela.interactor.installEventFilter(filtro)
            self.filtros.append(filtro)
            self.todas_telas.append(tela)

    def configurar_grade(self, linhas: int, colunas: int) -> None:
        self._linhas = linhas
        self._colunas = colunas
        self.quadrante_maximizado = None

        for tela in self.todas_telas:
            tela.hide()
            self.layout_grade.removeWidget(tela)

        self.visoes = {}
        total_necessario = linhas * colunas
        idx_tela = 0

        for r in range(linhas):
            self.layout_grade.setRowStretch(r, 1)
            for c in range(colunas):
                self.layout_grade.setColumnStretch(c, 1)
                if idx_tela < len(self.todas_telas) and idx_tela < total_necessario:
                    tela = self.todas_telas[idx_tela]
                    self.layout_grade.addWidget(tela, r, c)
                    tela.show()

                    if tela.renderer.GetActors().GetNumberOfItems() == 0:
                        tela.renderer.RemoveAllViewProps()
                        tela.interactor.GetRenderWindow().Render()

                    nome = f"TELA {idx_tela + 1}"
                    self.visoes[nome] = tela
                    idx_tela += 1

    def alternar_maximizacao(self, quadrante: QuadranteVisualizador) -> None:
        if self.quadrante_maximizado is None:
            for tela in self.visoes.values():
                if tela is not quadrante:
                    tela.hide()
            self.layout_grade.removeWidget(quadrante)
            self.layout_grade.addWidget(quadrante, 0, 0, self._linhas, self._colunas)
            quadrante.show()
            self.quadrante_maximizado = quadrante
        else:
            self.configurar_grade(self._linhas, self._colunas)
