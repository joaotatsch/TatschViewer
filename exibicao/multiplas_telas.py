# -*- coding: utf-8 -*-
"""
Layout dinâmico para comparação lado a lado (`1x2`, `1x3`, `2x2`, `2x3`)
com criação e inicialização **lazy** de contextos OpenGL (só cria e inicializa
as telas efetivamente visíveis na grade selecionada).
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

    def _garantir_qtd_telas(self, total_necessario: int) -> None:
        """Cria sob demanda apenas os quadrantes necessários (evita 6 contextos OpenGL ociosos)."""
        alvo = min(6, max(1, total_necessario))
        while len(self.todas_telas) < alvo:
            idx = len(self.todas_telas) + 1
            nome_tela = f"TELA {idx}"
            tela = QuadranteVisualizador(nome_tela, self)
            tela.hide()
            filtro = FiltroDuploClique(self, tela)
            tela.interactor.installEventFilter(filtro)
            self.filtros.append(filtro)
            self.todas_telas.append(tela)

    def configurar_grade(self, linhas: int, colunas: int) -> None:
        self._linhas = linhas
        self._colunas = colunas
        self.quadrante_maximizado = None

        total_necessario = min(6, linhas * colunas)
        self._garantir_qtd_telas(total_necessario)

        for tela in self.todas_telas:
            tela.hide()
            self.layout_grade.removeWidget(tela)

        self.visoes = {}
        idx_tela = 0

        for r in range(linhas):
            self.layout_grade.setRowStretch(r, 1)
            for c in range(colunas):
                self.layout_grade.setColumnStretch(c, 1)
                if idx_tela < len(self.todas_telas) and idx_tela < total_necessario:
                    tela = self.todas_telas[idx_tela]
                    self.layout_grade.addWidget(tela, r, c)
                    tela.show()
                    tela.garantir_interactor_inicializado()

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
            quadrante.garantir_interactor_inicializado()
            self.quadrante_maximizado = quadrante
        else:
            self.configurar_grade(self._linhas, self._colunas)
