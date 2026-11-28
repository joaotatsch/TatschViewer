# -*- coding: utf-8 -*-
"""
Controlador de Dissecção 3D (Caixa de Recorte / Cubo e Bisturi 3D) integrado à
`BarraContextualFlutuante` e à inicialização lazy do viewport 3D.
"""
from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)


class GerenciadorDisseccao3D:
    """Coordena os modos Cubo de Recorte e Bisturi 3D delegando VTK para `navegacao.disseccao_3d`."""

    def __init__(self, ferramentas: Any) -> None:
        self._gf: Any = ferramentas

    @property
    def _mw(self) -> Any:
        return self._gf.main_window

    def _obter_barra_contextual(self) -> Any:
        coord_exib = getattr(self._mw, "coordenador_exibicao", None)
        return getattr(coord_exib, "barra_contextual", None) if coord_exib else None

    def abrir_disseccao_3d(self) -> None:
        coord_nav = getattr(self._mw, "coordenador_navegacao", None)
        if coord_nav is not None and hasattr(coord_nav, "garantir_3d_inicializado"):
            coord_nav.garantir_3d_inicializado()
        barra = self._obter_barra_contextual()
        if barra is not None:
            cubo = bool(
                hasattr(self._mw, "action_caixa_recorte") and self._mw.action_caixa_recorte.isChecked()
            )
            bist = bool(
                hasattr(self._mw, "action_bisturi_desenhar") and self._mw.action_bisturi_desenhar.isChecked()
            )
            barra.mostrar_disseccao(cubo_ativo=cubo, bisturi_ativo=bist)

    def on_box_adjust_toggled(self, checked: bool) -> None:
        try:
            from navegacao.disseccao_3d import sincronizar_crop_widgets_2d

            if checked:
                self._gf._desativar_outras_ferramentas("action_caixa_recorte")
                self._gf._ativar_ferramenta_no_store("CropBox")
            else:
                self._gf._restaurar_ferramenta_normal_no_store()

            if hasattr(self._mw, "action_caixa_recorte"):
                self._mw.action_caixa_recorte.blockSignals(True)
                self._mw.action_caixa_recorte.setChecked(checked)
                self._mw.action_caixa_recorte.blockSignals(False)

            barra = self._obter_barra_contextual()
            if barra is not None and hasattr(barra, "btn_cubo"):
                barra.btn_cubo.blockSignals(True)
                barra.btn_cubo.setChecked(checked)
                barra.btn_cubo.blockSignals(False)

            nav = getattr(self._mw, "coordenador_navegacao", None)
            if nav is None:
                return
            if checked and hasattr(nav, "garantir_3d_inicializado"):
                nav.garantir_3d_inicializado()

            if hasattr(nav, "filtros_eventos"):
                for filtro in nav.filtros_eventos.values():
                    if hasattr(filtro, "ferramenta_ativa"):
                        if checked:
                            filtro.ferramenta_ativa = "CropBox"
                        elif filtro.ferramenta_ativa == "CropBox":
                            filtro.ferramenta_ativa = "Normal"

            layout_ativo = getattr(self._mw.coordenador_exibicao, "widget_layout_ativo", None)
            visoes = getattr(layout_ativo, "visoes", {}) if layout_ativo else {}

            def renderizar_todas_as_telas(_obj: Any, _event: Any) -> None:
                for visao in visoes.values():
                    if hasattr(visao, "interactor") and visao.interactor and visao.interactor.GetRenderWindow():
                        visao.interactor.GetRenderWindow().Render()

            sincronizar_crop_widgets_2d(nav, visoes, checked, renderizar_todas_as_telas)
        except Exception:
            logger.exception("Erro ao ajustar caixa de recorte 3D")

    def on_box_apply_clicked(self) -> None:
        try:
            nav = getattr(self._mw, "coordenador_navegacao", None)
            if nav is None:
                return
            if hasattr(nav, "navegador_3d") and nav.navegador_3d is not None:
                if hasattr(nav.navegador_3d, "aplicar_recorte_caixa"):
                    nav.navegador_3d.aplicar_recorte_caixa()
            self.on_box_adjust_toggled(False)
        except Exception:
            logger.exception("Erro ao aplicar recorte da caixa 3D")

    def on_box_reset_clicked(self) -> None:
        try:
            nav = getattr(self._mw, "coordenador_navegacao", None)
            if nav is None:
                return
            if hasattr(nav, "navegador_3d") and nav.navegador_3d is not None:
                if hasattr(nav.navegador_3d, "resetar_recorte"):
                    nav.navegador_3d.resetar_recorte()
            self.on_box_adjust_toggled(False)
        except Exception:
            logger.exception("Erro ao resetar recorte da caixa 3D")

    def on_bisturi_toggled(self, checked: bool) -> None:
        try:
            if checked:
                self._gf._desativar_outras_ferramentas("action_bisturi_desenhar")
                self._gf._ativar_ferramenta_no_store("Bisturi")
            else:
                self._gf._restaurar_ferramenta_normal_no_store()

            if hasattr(self._mw, "action_bisturi_desenhar"):
                self._mw.action_bisturi_desenhar.blockSignals(True)
                self._mw.action_bisturi_desenhar.setChecked(checked)
                self._mw.action_bisturi_desenhar.blockSignals(False)

            barra = self._obter_barra_contextual()
            if barra is not None and hasattr(barra, "btn_bisturi"):
                barra.btn_bisturi.blockSignals(True)
                barra.btn_bisturi.setChecked(checked)
                barra.btn_bisturi.blockSignals(False)

            nav = getattr(self._mw, "coordenador_navegacao", None)
            if nav is None:
                return
            if checked and hasattr(nav, "garantir_3d_inicializado"):
                nav.garantir_3d_inicializado()

            if hasattr(nav, "filtros_eventos"):
                for filtro in nav.filtros_eventos.values():
                    if hasattr(filtro, "ferramenta_ativa"):
                        if checked:
                            filtro.ferramenta_ativa = "Bisturi"
                        elif filtro.ferramenta_ativa == "Bisturi":
                            filtro.ferramenta_ativa = "Normal"
                            if hasattr(filtro, "limpar_bisturi_tela"):
                                filtro.limpar_bisturi_tela(render=True)
            if not checked and hasattr(nav, "limpar_bisturi_todas_telas"):
                nav.limpar_bisturi_todas_telas(render=True)
        except Exception:
            logger.exception("Erro ao alternar bisturi 3D")

    def on_bisturi_aplicar_clicked(self, cortar_fora: bool = False) -> None:
        try:
            nav = getattr(self._mw, "coordenador_navegacao", None)
            if nav is None:
                return
            if hasattr(nav, "garantir_3d_inicializado"):
                nav.garantir_3d_inicializado()
            if hasattr(nav, "aplicar_bisturi"):
                nav.aplicar_bisturi(cortar_fora)
            self.on_bisturi_toggled(False)
        except Exception:
            logger.exception("Erro ao aplicar corte do bisturi 3D")

    def on_bisturi_reset_clicked(self) -> None:
        try:
            nav = getattr(self._mw, "coordenador_navegacao", None)
            if nav is None:
                return
            if hasattr(nav, "resetar_bisturi"):
                nav.resetar_bisturi()
        except Exception:
            logger.exception("Erro ao resetar bisturi 3D")
