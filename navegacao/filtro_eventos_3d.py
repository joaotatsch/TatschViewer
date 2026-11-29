# -*- coding: utf-8 -*-
"""
Filtro de eventos PyQt6 dedicado à visualização 3D (`FiltroEventosDicom3D`).
Intercepta Shift + Clique Esquerdo para janelamento 3D e delega ferramentas 3D (Bisturi).
"""
from __future__ import annotations

import logging
import math
from typing import TYPE_CHECKING, Any, Callable, List, Optional, Tuple

from PyQt6.QtCore import QEvent, QObject, Qt
from vtkmodules.vtkCommonCore import vtkPoints
from vtkmodules.vtkCommonDataModel import vtkCellArray
from vtkmodules.vtkRenderingCore import vtkPointPicker

from core.navigation_bindings import NONE_ACTION
from core.protocols import CoordenadorNavegacaoProtocol
from navegacao.disseccao_3d import criar_overlay_bisturi_2d

if TYPE_CHECKING:
    from .navegacao_3d import Navegador3D

logger = logging.getLogger(__name__)


class FiltroEventosDicom3D(QObject):
    """
    Filtro de eventos PyQt6 para a visualização 3D.
    Intercepta Shift + Clique Esquerdo para ajustar o janelamento 3D,
    deixando rotação nativa (Left), Pan (Middle) e Zoom (Right) fluírem.
    """

    def __init__(
        self,
        navegador_3d: Navegador3D,
        interactor: Any,
        janelamento_callback: Optional[Callable[[float, float], None]] = None,
        parent: Optional[QObject] = None,
        coordenador: Optional[CoordenadorNavegacaoProtocol] = None,
    ) -> None:
        super().__init__(parent)
        self.ativo = True
        self.coordenador: Any = coordenador if coordenador is not None else parent
        self.navegador_3d = navegador_3d
        self.interactor = interactor
        self.janelamento_callback = janelamento_callback

        self.picker = vtkPointPicker()
        self.picker.PickFromListOn()
        self.ultimo_pos_x: float = 0.0
        self.ultimo_pos_y: float = 0.0
        self.arrastando_janelamento = False
        self.arrastando_bisturi = False
        self._atlas_press_xy: Optional[Tuple[float, float]] = None
        self._botao_desativado_3d: Optional[Qt.MouseButton] = None

        self._ferramenta_ativa = "Normal"
        from .ferramentas import FerramentaBisturi
        from .ferramentas_base import FerramentaBase

        self.ferramentas: dict[str, Any] = {
            "Normal": FerramentaBase(),
            "Bisturi": FerramentaBisturi(),
        }
        self.ferramenta_atual: Any = self.ferramentas["Normal"]

        self.bisturi_pontos: List[Tuple[float, float]] = []
        (
            self.bisturi_poly,
            self._bisturi_mapper2d,
            self._bisturi_coord,
            self.bisturi_actor,
        ) = criar_overlay_bisturi_2d()

    def limpar_bisturi_tela(self, render: bool = True) -> None:
        """Limpa os pontos/polígono 2D do Bisturi e remove o vtkActor2D do renderer 3D."""
        self.arrastando_bisturi = False
        self.bisturi_pontos.clear()
        self.bisturi_poly.SetPoints(vtkPoints())
        self.bisturi_poly.SetLines(vtkCellArray())
        self.bisturi_poly.Modified()
        if self.interactor is None:
            return
        rw = self.interactor.GetRenderWindow()
        if rw is None:
            return
        renderer = rw.GetRenderers().GetFirstRenderer()
        if renderer and renderer.HasViewProp(self.bisturi_actor):
            renderer.RemoveActor(self.bisturi_actor)
        if render:
            rw.Render()

    def eventFilter(self, obj: Optional[QObject], event: Optional[QEvent]) -> bool:
        ev: Any = event
        if not getattr(self, "ativo", True):
            return True
        if not hasattr(self, "interactor") or self.interactor is None:
            return super().eventFilter(obj, event)
        try:
            if obj == self.interactor:
                if ev.type() == QEvent.Type.MouseButtonPress:
                    if hasattr(self, "ferramenta_atual") and self.ferramenta_atual.on_mouse_press(event, self):
                        return True
                    if ev.modifiers() & Qt.KeyboardModifier.ShiftModifier:
                        self.arrastando_janelamento = True
                        self.ultimo_pos_x = float(ev.position().x())
                        self.ultimo_pos_y = float(ev.position().y())
                        return True
                    coord_3d = self.coordenador or self.parent()
                    win_3d = getattr(coord_3d, "viewer_host", None)
                    store_3d = getattr(win_3d, "store", None)
                    cfg_3d = store_3d.get_navigation_config() if store_3d is not None and hasattr(store_3d, "get_navigation_config") else None
                    mods_3d = ev.modifiers() if hasattr(ev, "modifiers") else Qt.KeyboardModifier.NoModifier
                    if cfg_3d is not None and cfg_3d.resolve_drag_action(ev.button(), mods_3d) == NONE_ACTION:
                        self._botao_desativado_3d = ev.button()
                        if ev.button() == Qt.MouseButton.LeftButton and self.ferramenta_ativa == "Normal":
                            self._atlas_press_xy = (float(ev.position().x()), float(ev.position().y()))
                        return True
                    if ev.button() == Qt.MouseButton.LeftButton and self.ferramenta_ativa == "Normal":
                        self._atlas_press_xy = (float(ev.position().x()), float(ev.position().y()))
                elif ev.type() == QEvent.Type.MouseButtonDblClick:
                    return False
                elif ev.type() == QEvent.Type.MouseMove:
                    if hasattr(self, "ferramenta_atual") and self.ferramenta_atual.on_mouse_move(event, self):
                        return True
                    if self._botao_desativado_3d is not None:
                        return True
                    if self.arrastando_janelamento and ev.buttons() & Qt.MouseButton.LeftButton:
                        dx = float(ev.position().x()) - self.ultimo_pos_x
                        dy = float(ev.position().y()) - self.ultimo_pos_y
                        self.ultimo_pos_x = float(ev.position().x())
                        self.ultimo_pos_y = float(ev.position().y())
                        ww_atual = self.navegador_3d.ww_3d
                        wl_atual = self.navegador_3d.wl_3d
                        sensibilidade = 2.0
                        novo_ww = max(10.0, ww_atual + dx * sensibilidade)
                        novo_wl = wl_atual - dy * sensibilidade
                        coord_3d = self.coordenador or self.parent()
                        sched = getattr(coord_3d, "render_scheduler", None)
                        if sched is not None and self.interactor.GetRenderWindow():
                            self.navegador_3d.atualizar_transfer_functions(novo_ww, novo_wl, render=False)
                            sched.request_render(self.interactor.GetRenderWindow())
                        else:
                            self.navegador_3d.atualizar_transfer_functions(novo_ww, novo_wl)
                        if self.janelamento_callback:
                            self.janelamento_callback(novo_ww, novo_wl)
                        return True
                elif ev.type() == QEvent.Type.MouseButtonRelease:
                    if hasattr(self, "ferramenta_atual") and self.ferramenta_atual.on_mouse_release(event, self):
                        return True
                    if getattr(self, "arrastando_janelamento", False):
                        self.arrastando_janelamento = False
                        return True
                    if getattr(self, "arrastando_bisturi", False):
                        self.arrastando_bisturi = False
                        return True
                    era_desativado = self._botao_desativado_3d is not None
                    self._botao_desativado_3d = None
                    if ev.button() == Qt.MouseButton.LeftButton and self._atlas_press_xy is not None:
                        from navegacao.interacao_atlas_2d import limiar_tap_atlas_px, qt_para_vtk_display_xy

                        px, py = self._atlas_press_xy
                        self._atlas_press_xy = None
                        rx, ry = float(ev.position().x()), float(ev.position().y())
                        if math.hypot(rx - px, ry - py) <= limiar_tap_atlas_px():
                            coord_3d = self.coordenador or self.parent()
                            win = getattr(coord_3d, "viewer_host", None)
                            ga = getattr(win, "gerenciador_atlas", None)
                            if (
                                ga is not None
                                and getattr(ga, "ativo", False) is True
                                and getattr(ga, "overlay_visivel", True) is not False
                                and getattr(ga, "_piscar_oculto", False) is not True
                            ):
                                from navegacao.atlas_overlay import pick_world_3d

                                disp = qt_para_vtk_display_xy(self.interactor, rx, ry)
                                if disp is not None:
                                    vol = getattr(self.navegador_3d, "volume_ativo", None)
                                    fb = tuple(float(v) for v in vol.GetBounds()) if (vol is not None and hasattr(vol, "GetBounds")) else None
                                    fb_t = (fb[0], fb[1], fb[2], fb[3], fb[4], fb[5]) if (fb is not None and len(fb) == 6) else None
                                    hit_w = pick_world_3d(self.interactor, disp[0], disp[1], fallback_bounds=fb_t)
                                    if hit_w is not None:
                                        ga.on_clique_mundo(hit_w[0], hit_w[1], hit_w[2], visao="3D")
                    if era_desativado:
                        return True
        except Exception:
            logger.exception("Erro no filtro de eventos 3D")
            return False
        return super().eventFilter(obj, event)

    @property
    def ferramenta_ativa(self) -> str:
        return getattr(self, "_ferramenta_ativa", "Normal")

    @ferramenta_ativa.setter
    def ferramenta_ativa(self, value: str) -> None:
        self._ferramenta_ativa = value
        if hasattr(self, "ferramentas") and value in self.ferramentas:
            if hasattr(self, "ferramenta_atual") and hasattr(self.ferramenta_atual, "on_exit"):
                self.ferramenta_atual.on_exit(self)
            self.ferramenta_atual = self.ferramentas[value]
            if hasattr(self.ferramenta_atual, "on_enter"):
                self.ferramenta_atual.on_enter(self)
