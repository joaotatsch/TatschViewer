# -*- coding: utf-8 -*-
"""
Gerenciador do HUD clínico nos 4 cantos (estilo OHIF) e bússola anatômica RAS dos viewports 2D.
Separado de `Navegador2D` para manter o motor MPR focado em planos, câmera e reslice.
"""
from __future__ import annotations

import math
from typing import Any, Dict, Optional, Tuple

from vtkmodules.vtkRenderingCore import vtkCoordinate, vtkTextActor

from exibicao.formatador_hud import (
    calcular_max_chars_hud,
    elidir_linha_hud,
    formatar_hud_inferior_direito,
    formatar_hud_inferior_esquerdo,
    formatar_hud_topo_direito,
    formatar_texto_hud,
    formatar_texto_hud_secundario,
)

_EIXOS_RAS = [
    (+1, 0, 0, "R"),
    (-1, 0, 0, "L"),
    (0, +1, 0, "A"),
    (0, -1, 0, "P"),
    (0, 0, +1, "S"),
    (0, 0, -1, "I"),
]


def letra_anatomica(vetor: Tuple[float, float, float]) -> str:
    """Retorna a letra RAS da direção anatômica predominante do vetor dado."""
    vx, vy, vz = vetor
    mag = math.sqrt(vx * vx + vy * vy + vz * vz)
    if mag < 1e-9:
        return "?"
    vx, vy, vz = vx / mag, vy / mag, vz / mag
    melhor_dot = -2.0
    melhor_letra = "?"
    for ax, ay, az, letra in _EIXOS_RAS:
        dot = vx * ax + vy * ay + vz * az
        if dot > melhor_dot:
            melhor_dot = dot
            melhor_letra = letra
    return melhor_letra


def criar_ator_hud_canto(
    renderer: Any,
    anchor_x: float,
    anchor_y: float,
    offset_x: int,
    offset_y: int,
    align_right: bool = False,
    align_top: bool = False,
    cor: Tuple[float, float, float] = (0.82, 0.86, 0.92),
    font_size: int = 11,
) -> Any:
    """Cria `vtkTextActor` com margem exata em pixels, fundo semitransparente e sombra nítida."""
    act = vtkTextActor()
    tp = act.GetTextProperty()
    tp.SetFontFamilyToArial()
    tp.SetFontSize(font_size)
    tp.BoldOn()
    tp.SetColor(*cor)
    tp.ShadowOn()
    tp.SetShadowOffset(1, -1)
    tp.SetBackgroundColor(0.0, 0.0, 0.0)
    tp.SetBackgroundOpacity(0.45)
    if align_right:
        tp.SetJustificationToRight()
    else:
        tp.SetJustificationToLeft()
    if align_top:
        tp.SetVerticalJustificationToTop()
    else:
        tp.SetVerticalJustificationToBottom()

    ref = vtkCoordinate()
    ref.SetCoordinateSystemToNormalizedViewport()
    ref.SetValue(anchor_x, anchor_y)
    pos = act.GetPositionCoordinate()
    pos.SetCoordinateSystemToDisplay()
    pos.SetReferenceCoordinate(ref)
    pos.SetValue(float(offset_x), float(offset_y))
    setattr(act, "_ref_coord", ref)

    renderer.AddViewProp(act)
    return act


def criar_ator_bussola(
    renderer: Any,
    anchor_x: float,
    anchor_y: float,
    offset_x: int,
    offset_y: int,
    h_align: str,
    v_align: str,
) -> Any:
    act = vtkTextActor()
    act.SetInput("?")
    tp = act.GetTextProperty()
    tp.SetFontFamilyToArial()
    tp.SetFontSize(13)
    tp.BoldOn()
    tp.SetColor(1.0, 0.85, 0.25)
    tp.ShadowOn()
    tp.SetShadowOffset(1, -1)
    tp.SetBackgroundColor(0.0, 0.0, 0.0)
    tp.SetBackgroundOpacity(0.45)
    if h_align == "left":
        tp.SetJustificationToLeft()
    elif h_align == "right":
        tp.SetJustificationToRight()
    else:
        tp.SetJustificationToCentered()
    if v_align == "top":
        tp.SetVerticalJustificationToTop()
    elif v_align == "bottom":
        tp.SetVerticalJustificationToBottom()
    else:
        tp.SetVerticalJustificationToCentered()

    ref = vtkCoordinate()
    ref.SetCoordinateSystemToNormalizedViewport()
    ref.SetValue(anchor_x, anchor_y)
    pos = act.GetPositionCoordinate()
    pos.SetCoordinateSystemToDisplay()
    pos.SetReferenceCoordinate(ref)
    pos.SetValue(float(offset_x), float(offset_y))
    setattr(act, "_ref_coord", ref)

    renderer.AddViewProp(act)
    return act


class GerenciadorHud2D:
    """Mantém e atualiza os atores de texto dos 4 cantos e a bússola anatômica RAS."""

    def __init__(self, nav: Any) -> None:
        self._nav: Any = nav
        self.meta_actors: Dict[str, Any] = {}
        self.top_right_actors: Dict[str, Any] = {}
        self.bottom_left_actors: Dict[str, Any] = {}
        self.bottom_right_actors: Dict[str, Any] = {}
        self.bussola_actors: Dict[str, Dict[str, Any]] = {}

        self._largura_px_por_visao: Dict[str, int] = {}
        self._contexto_serie: Dict[str, Any] = {}
        self._contexto_por_visao: Dict[str, Dict[str, Any]] = {}
        self._cursor_val_por_visao: Dict[str, Optional[float]] = {}
        self._modo_projecao: str = "Normal"
        self._espessura_mm: float = 0.0
        self._sync_ativo: bool = False
        self._overlays_visiveis: bool = True
        self._modo_esquerdo: str = "W"

    def limpar_atores_dicionarios(self) -> None:
        self.meta_actors.clear()
        self.top_right_actors.clear()
        self.bottom_left_actors.clear()
        self.bottom_right_actors.clear()
        self.bussola_actors.clear()
        self._cursor_val_por_visao.clear()

    def pop_visao(self, nome_visao: str) -> None:
        for d in (
            self.meta_actors,
            self.top_right_actors,
            self.bottom_left_actors,
            self.bottom_right_actors,
            self.bussola_actors,
            self._cursor_val_por_visao,
        ):
            d.pop(nome_visao, None)

    def instalar_hud_4_cantos(self, nome_plano: str, renderer: Any) -> None:
        self.meta_actors[nome_plano] = criar_ator_hud_canto(
            renderer, 0.0, 1.0, +12, -10, align_right=False, align_top=True, cor=(0.76, 0.80, 0.86), font_size=11
        )
        self.top_right_actors[nome_plano] = criar_ator_hud_canto(
            renderer, 1.0, 1.0, -12, -38, align_right=True, align_top=True, cor=(0.68, 0.85, 0.98), font_size=11
        )
        self.bottom_left_actors[nome_plano] = criar_ator_hud_canto(
            renderer, 0.0, 0.0, +12, +18, align_right=False, align_top=False, cor=(0.86, 0.88, 0.92), font_size=11
        )
        self.bottom_right_actors[nome_plano] = criar_ator_hud_canto(
            renderer, 1.0, 0.0, -12, +18, align_right=True, align_top=False, cor=(0.56, 0.86, 1.0), font_size=11
        )
        self.bussola_actors[nome_plano] = {
            "topo": criar_ator_bussola(renderer, 0.5, 1.0, 0, -10, "center", "top"),
            "base": criar_ator_bussola(renderer, 0.5, 0.0, 0, +18, "center", "bottom"),
            "esq": criar_ator_bussola(renderer, 0.0, 0.5, +10, 0, "left", "center"),
            "dir": criar_ator_bussola(renderer, 1.0, 0.5, -10, 0, "right", "center"),
        }
        self.aplicar_visibilidade_visao(nome_plano, self._overlays_visiveis)

    def _eh_viewport_mpr_secundario(self, visao: str) -> bool:
        return visao in ("Coronal", "Sagital") and "Axial" in self._nav.renderers_2d

    def aplicar_visibilidade_visao(self, nome_plano: str, visivel: bool) -> None:
        for dicionario in (self.meta_actors, self.bottom_left_actors, self.bottom_right_actors):
            act = dicionario.get(nome_plano)
            if act is not None:
                act.SetVisibility(visivel)
        tr_act = self.top_right_actors.get(nome_plano)
        if tr_act is not None:
            tr_visivel = bool(visivel and not self._eh_viewport_mpr_secundario(nome_plano) and bool(tr_act.GetInput()))
            tr_act.SetVisibility(tr_visivel)
        for act_b in self.bussola_actors.get(nome_plano, {}).values():
            act_b.SetVisibility(visivel)

    def remover_atores_visao(self, nome_plano: str, renderer: Any) -> None:
        if renderer is None:
            return
        for dicionario in (
            self.meta_actors,
            self.top_right_actors,
            self.bottom_left_actors,
            self.bottom_right_actors,
        ):
            act = dicionario.get(nome_plano)
            if act is not None:
                try:
                    renderer.RemoveActor(act)
                except Exception:
                    pass
        for act_b in self.bussola_actors.get(nome_plano, {}).values():
            try:
                renderer.RemoveActor(act_b)
            except Exception:
                pass

    def atualizar_bussola(self) -> None:
        for nome_plano, renderer in self._nav.renderers_2d.items():
            if nome_plano not in self.bussola_actors:
                continue
            camera = renderer.GetActiveCamera()
            pos = camera.GetPosition()
            foc = camera.GetFocalPoint()
            up = camera.GetViewUp()

            proj = (foc[0] - pos[0], foc[1] - pos[1], foc[2] - pos[2])
            mag_proj = math.sqrt(proj[0] ** 2 + proj[1] ** 2 + proj[2] ** 2)
            if mag_proj < 1e-9:
                continue
            proj = (proj[0] / mag_proj, proj[1] / mag_proj, proj[2] / mag_proj)

            mag_up = math.sqrt(up[0] ** 2 + up[1] ** 2 + up[2] ** 2)
            if mag_up < 1e-9:
                continue
            up_n = (up[0] / mag_up, up[1] / mag_up, up[2] / mag_up)

            right = (
                proj[1] * up_n[2] - proj[2] * up_n[1],
                proj[2] * up_n[0] - proj[0] * up_n[2],
                proj[0] * up_n[1] - proj[1] * up_n[0],
            )
            bussola = self.bussola_actors[nome_plano]
            bussola["topo"].SetInput(letra_anatomica(up_n))
            bussola["base"].SetInput(letra_anatomica((-up_n[0], -up_n[1], -up_n[2])))
            bussola["esq"].SetInput(letra_anatomica((-right[0], -right[1], -right[2])))
            bussola["dir"].SetInput(letra_anatomica(right))

    def _obter_max_chars_topo_esquerdo(self, visao: str) -> int:
        largura = int(self._largura_px_por_visao.get(visao, 0) or 0)
        if largura <= 0:
            rnd = self._nav.renderers_2d.get(visao)
            rw = rnd.GetRenderWindow() if rnd is not None else None
            if rw is not None:
                try:
                    sz = rw.GetSize()
                    if sz and sz[0] > 0:
                        largura = int(sz[0])
                except Exception:
                    pass
        return calcular_max_chars_hud(largura)

    def _atualizar_topo_esquerdo_viewport(self, visao: str) -> None:
        meta_act = self.meta_actors.get(visao)
        if meta_act is None:
            return
        prop = self._contexto_por_visao.get(visao, self._contexto_serie)
        if not prop:
            return
        max_chars = self._obter_max_chars_topo_esquerdo(visao)
        if self._eh_viewport_mpr_secundario(visao):
            texto = formatar_texto_hud_secundario(
                prop,
                plano=visao,
                max_chars=max_chars,
                modo_projecao=self._modo_projecao,
                espessura_mm=self._espessura_mm,
            )
        else:
            texto = formatar_texto_hud(prop, max_chars=max_chars)
        meta_act.SetInput(texto)

    def atualizar_largura_viewport(self, visao: str, largura_px: int) -> None:
        larg = max(0, int(largura_px))
        if larg > 0 and self._largura_px_por_visao.get(visao) != larg:
            self._largura_px_por_visao[visao] = larg
            self._atualizar_topo_esquerdo_viewport(visao)

    def definir_contexto_serie(self, prop_dicom: Dict[str, Any], visao: Optional[str] = None) -> None:
        copia = dict(prop_dicom or {})
        if visao is None:
            self._contexto_serie = copia
            for v in self._nav.renderers_2d.keys():
                self._contexto_por_visao[v] = copia
            self.atualizar_todos_overlays()
        else:
            self._contexto_por_visao[visao] = copia
            self._atualizar_topo_esquerdo_viewport(visao)
            self.atualizar_overlays_viewport(visao)

    def atualizar_projecao_overlay(self, modo: str, espessura_mm: float) -> None:
        self._modo_projecao = modo
        self._espessura_mm = float(espessura_mm)
        self.atualizar_todos_overlays()

    def set_sync_indicador(self, ativo: bool) -> None:
        self._sync_ativo = bool(ativo)
        self.atualizar_todos_overlays()

    def set_modo_esquerdo_indicador(self, modo: str) -> None:
        self._modo_esquerdo = modo.upper()
        self.atualizar_todos_overlays()

    def set_overlays_visiveis(self, visivel: bool) -> None:
        self._overlays_visiveis = bool(visivel)
        for visao in list(self._nav.renderers_2d.keys()):
            self.aplicar_visibilidade_visao(visao, self._overlays_visiveis)

    def limpar_cursor_viewport(self, visao: str) -> bool:
        if self._cursor_val_por_visao.get(visao) is None:
            return False
        self._cursor_val_por_visao[visao] = None
        self.atualizar_overlays_viewport(visao)
        return True

    def atualizar_overlays_viewport(self, visao: str, cursor_valor: Optional[float] = None) -> None:
        if cursor_valor is not None:
            self._cursor_val_por_visao[visao] = cursor_valor
        val_cursor = self._cursor_val_por_visao.get(visao)

        self._atualizar_topo_esquerdo_viewport(visao)

        prop = self._contexto_por_visao.get(visao, self._contexto_serie)
        tr_act = self.top_right_actors.get(visao)
        if tr_act is not None:
            if self._eh_viewport_mpr_secundario(visao):
                tr_act.SetInput("")
                tr_act.SetVisibility(False)
            else:
                texto_tr = formatar_hud_topo_direito(prop, self._modo_projecao, self._espessura_mm)
                tr_act.SetInput(texto_tr)
                tr_act.SetVisibility(bool(self._overlays_visiveis and texto_tr))

        bl_act = self.bottom_left_actors.get(visao)
        if bl_act is not None:
            idx, total, loc_mm = _calcular_indice_e_loc(self._nav, visao)
            ator = self._nav.atores.get(visao)
            ww = float(ator.GetProperty().GetColorWindow()) if ator is not None else 2000.0
            wl = float(ator.GetProperty().GetColorLevel()) if ator is not None else 400.0
            mod = str(prop.get("Modality", "CT") or "CT")
            vol_v = self._nav.obter_volume_visao(visao)
            dtype_str = str(prop.get("ScalarDtype", "") or (vol_v.GetScalarTypeAsString() if vol_v is not None and hasattr(vol_v, "GetScalarTypeAsString") else ""))
            seq_str = str(prop.get("SequenceType", "") or "")
            bl_act.SetInput(
                formatar_hud_inferior_esquerdo(
                    indice_fatia=idx,
                    total_fatias=total,
                    loc_mm=loc_mm,
                    ww=ww,
                    wl=wl,
                    cursor_valor=val_cursor,
                    modalidade=mod,
                    scalar_dtype=dtype_str,
                    sequence_type=seq_str,
                )
            )

        br_act = self.bottom_right_actors.get(visao)
        if br_act is not None:
            zoom = _calcular_zoom_fator(self._nav, visao)
            br_act.SetInput(
                formatar_hud_inferior_direito(
                    zoom_fator=zoom,
                    sync_ativo=self._sync_ativo,
                    modo_esquerdo=self._modo_esquerdo,
                )
            )

    def atualizar_todos_overlays(self) -> None:
        for visao in list(self._nav.renderers_2d.keys()):
            self.atualizar_overlays_viewport(visao)

    def atualizar_metadados_hud(self, texto: str) -> None:
        for visao, actor in self.meta_actors.items():
            if self._contexto_por_visao.get(visao) or self._contexto_serie:
                self._atualizar_topo_esquerdo_viewport(visao)
            else:
                max_c = self._obter_max_chars_topo_esquerdo(visao)
                linhas = [elidir_linha_hud(l, max_c) for l in str(texto or "").splitlines()]
                actor.SetInput("\n".join(linhas))


def _calcular_indice_e_loc(nav: Any, visao: str) -> Tuple[int, int, float]:
    plane = nav.planos.get(visao)
    vol = nav.obter_volume_visao(visao)
    if plane is None or vol is None:
        return 1, 1, 0.0
    bounds = vol.GetBounds()
    dims = vol.GetDimensions()
    nx, ny, nz = plane.GetNormal()
    axis = 0 if abs(nx) > 0.5 else (1 if abs(ny) > 0.5 else 2)
    b_min = bounds[axis * 2]
    b_max = bounds[axis * 2 + 1]
    total = max(1, int(dims[axis]))
    pos = float(plane.GetOrigin()[axis])
    idx = int(round((pos - b_min) / (b_max - b_min) * (total - 1))) + 1 if (total > 1 and b_max > b_min) else 1
    return max(1, min(idx, total)), total, pos


def _calcular_zoom_fator(nav: Any, visao: str) -> float:
    renderer = nav.renderers_2d.get(visao)
    if renderer is None:
        return 1.0
    cam = renderer.GetActiveCamera()
    if cam is None:
        return 1.0
    escala_atual = float(cam.GetParallelScale())
    escala_base = float(nav._escala_inicial_por_visao.get(visao, escala_atual))
    if escala_atual <= 1e-6:
        return 1.0
    return max(0.05, escala_base / escala_atual)
