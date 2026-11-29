# -*- coding: utf-8 -*-
"""
Filtro de eventos PyQt6 para visualizadores 2D (`FiltroEventosDicom`).
Delega ações diretas 2D (W/L, Zoom, Pan, Stack Scroll, Roda, Hit-Test) para `navegacao.acoes_diretas_2d`,
suporta atribuição direta de ferramentas (`crosshair`, `reslice`, `regua`, `elipse`, `bisturi`, `semente`)
em qualquer botão do mouse via `_DelegatedMouseEvent`, e re-exporta `FiltroEventosDicom3D`.
"""
from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any, Callable, List, Optional, Tuple

from PyQt6.QtCore import QEvent, QObject, Qt
from vtkmodules.vtkCommonCore import vtkPoints
from vtkmodules.vtkCommonDataModel import vtkCellArray
from vtkmodules.vtkInteractionStyle import vtkInteractorStyleImage
from vtkmodules.vtkRenderingCore import vtkCellPicker

from core.navigation_bindings import (
    ACTION_TO_TOOL_NAME, DIRECT_NAV_ACTIONS, NONE_ACTION, MouseNavigationConfig, preset_config,
)
from core.protocols import CoordenadorNavegacaoProtocol, InteractorProtocol, ScrollSyncHostProtocol
from navegacao.acoes_diretas_2d import (
    avancar_fatias, executar_janelamento_direto, executar_pan_direto, executar_zoom_direto,
    finalizar_acao_direta_2d, hit_test_projecao, iniciar_acao_direta_2d, mover_acao_direta_2d, tratar_roda_mouse_2d,
)
from navegacao.disseccao_3d import criar_overlay_bisturi_2d as _criar_overlay_bisturi_2d
from navegacao.filtro_eventos_3d import FiltroEventosDicom3D  # noqa: F401 (re-export)
from navegacao.interacao_atlas_2d import (
    atualizar_hover_atlas_2d, finalizar_botao_desativado, iniciar_botao_desativado,
    limpar_hover_atlas_2d, tratar_press_alt_atlas, tratar_release_alt_atlas,
)

if TYPE_CHECKING:
    from core.viewer_store import ViewerStore
    from .navegacao_2d import Navegador2D

logger = logging.getLogger(__name__)


class _DelegatedMouseEvent:
    """Proxy leve para delegar cliques de botões configuráveis (ex.: Direito/Meio) às ferramentas 2D."""

    def __init__(self, wrapped: Any) -> None:
        self._wrapped = wrapped

    def button(self) -> Qt.MouseButton:
        return Qt.MouseButton.LeftButton

    def buttons(self) -> Qt.MouseButton:
        raw = self._wrapped.buttons()
        return Qt.MouseButton.NoButton if raw == Qt.MouseButton.NoButton else Qt.MouseButton.LeftButton

    def __getattr__(self, name: str) -> Any:
        return getattr(self._wrapped, name)


def _despachar_ferramenta_press(filtro: "FiltroEventosDicom", ev: Any, tool_obj: Any) -> bool:
    filtro._botao_ferramenta_ativa = ev.button()
    filtro._ferramenta_botao_ativa = tool_obj
    ev_eff = ev if ev.button() == Qt.MouseButton.LeftButton else _DelegatedMouseEvent(ev)
    if tool_obj.on_mouse_press(ev_eff, filtro):
        return True
    filtro._botao_ferramenta_ativa = None
    filtro._ferramenta_botao_ativa = None
    return False


class FiltroEventosDicom(QObject):
    """
    Filtro de eventos PyQt6 para os visualizadores 2D.
    Resolve gatilhos de mouse dinamicamente a partir de `MouseNavigationConfig` no `ViewerStore`.
    """

    def __init__(
        self,
        nome_visao: str,
        navegador_2d: Navegador2D,
        interactor: InteractorProtocol,
        operador_interacao_reslice: Any = None,
        janelamento_callback: Optional[Callable[[float, float], None]] = None,
        espessura_callback: Optional[Callable[[float], None]] = None,
        parent: Optional[QObject] = None,
        coordenador: Optional[CoordenadorNavegacaoProtocol] = None,
        viewer_host: Optional[ScrollSyncHostProtocol] = None,
        store: Optional[ViewerStore] = None,
    ) -> None:
        super().__init__(parent)
        self.ativo = True
        self.coordenador: Any = coordenador if coordenador is not None else parent
        self.viewer_host: Any = (
            viewer_host if viewer_host is not None else getattr(self.coordenador, "viewer_host", None)
        )
        self.store: Any = (
            store
            if store is not None
            else getattr(self.viewer_host, "store", None) or getattr(self.coordenador, "store", None)
        )
        if self.store is not None and hasattr(self.store, "navigation_config_changed"):
            try:
                self.store.navigation_config_changed.connect(self._on_navigation_config_changed)
            except Exception:
                pass

        self.nome_visao = nome_visao
        self.navegador_2d = navegador_2d
        self.interactor = interactor
        self.operador_interacao_reslice = operador_interacao_reslice
        self.janelamento_callback = janelamento_callback
        self.espessura_callback = espessura_callback

        self.arrastando_janelamento = False
        self.arrastando_zoom = False
        self.arrastando_pan = False
        self.arrastando_crosshair = False
        self.arrastando_rotacao = False
        self.arrastando_bisturi = False
        self.modo_esquerdo: str = "W"
        self._ultimo_hover_hud_ts: float = 0.0
        self._ultimo_hover_atlas_ts: float = 0.0
        self._atlas_alt_click_ativo: bool = False
        self._botao_desativado_ativo: Optional[Qt.MouseButton] = None

        self._acao_direta_ativa: Optional[str] = None
        self._botao_acao_direta: Optional[Qt.MouseButton] = None
        self._botao_ferramenta_ativa: Optional[Qt.MouseButton] = None
        self._ferramenta_botao_ativa: Any = None
        self._press_pos_xy: Tuple[float, float] = (0.0, 0.0)
        self._arraste_confirmado: bool = False
        self._stack_scroll_acum_px: float = 0.0
        self._acao_direta_shift_individual: bool = False

        self.alvo_arraste: Any = None
        self.alvo_reslice: Any = None
        self.interactor.setMouseTracking(True)
        self._modo_crosshair = False
        self._ferramenta_ativa = "Normal"

        from .ferramentas import (
            FerramentaBisturi,
            FerramentaCropBox,
            FerramentaCrosshair,
            FerramentaElipse,
            FerramentaNormal,
            FerramentaRegua,
            FerramentaReslice,
            FerramentaSemente,
            FerramentaSementeDSA,
        )

        self.ferramentas: dict[str, Any] = {
            "Normal": FerramentaNormal(),
            "Semente": FerramentaSemente(),
            "SementeDSA": FerramentaSementeDSA(),
            "Regua": FerramentaRegua(),
            "Elipse": FerramentaElipse(),
            "CropBox": FerramentaCropBox(),
            "Crosshair": FerramentaCrosshair(),
            "Reslice": FerramentaReslice(),
            "Bisturi": FerramentaBisturi(),
        }
        self.ferramenta_atual: Any = self.ferramentas["Normal"]
        self.arrastando_regua = False
        self.medida_selecionada: Any = None
        self.arrastando_medida = False
        self._ultimo_pick_mundo: Any = None
        self.ultima_posicao_medida: Any = None
        self.drag_crop_index: Any = None
        self.ultimo_pick_mundo: Any = None
        self.ultimo_pos_x = 0.0
        self.ultimo_pos_y = 0.0
        self.picker = vtkCellPicker()
        self.picker.SetTolerance(0.005)

        self.bisturi_pontos: List[Tuple[float, float]] = []
        (
            self.bisturi_poly,
            self._bisturi_mapper2d,
            self._bisturi_coord,
            self.bisturi_actor,
        ) = _criar_overlay_bisturi_2d()

        self.style = vtkInteractorStyleImage()
        self.interactor.SetInteractorStyle(self.style)

    def _obter_nav_config(self) -> MouseNavigationConfig:
        store = self.store
        if store is None:
            win = self._obter_viewer_host()
            store = getattr(win, "store", None) if win is not None else None
        if store is None and self.coordenador is not None:
            store = getattr(self.coordenador, "store", None)
        if store is not None and hasattr(store, "get_navigation_config"):
            cfg = store.get_navigation_config()
            if isinstance(cfg, MouseNavigationConfig):
                return cfg
        cfg_attr = getattr(store, "navigation_config", None) if store is not None else None
        if isinstance(cfg_attr, MouseNavigationConfig):
            return cfg_attr
        return preset_config("radiant")

    def _on_navigation_config_changed(self, _cfg: Any) -> None:
        self._acao_direta_ativa = None
        self._botao_acao_direta = None
        self._botao_ferramenta_ativa = None
        self._ferramenta_botao_ativa = None
        self._arraste_confirmado = False
        self._atlas_alt_click_ativo = False
        self._botao_desativado_ativo = None
        self._stack_scroll_acum_px = 0.0

    def _cursor_padrao_ferramenta(self) -> Qt.CursorShape:
        if self.ferramenta_ativa in ("Regua", "Elipse", "Semente", "SementeDSA"):
            return Qt.CursorShape.CrossCursor
        return Qt.CursorShape.ArrowCursor

    def limpar_bisturi_tela(self, render: bool = True) -> None:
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

    @property
    def modo_crosshair(self) -> bool:
        return getattr(self, "_modo_crosshair", False)

    @modo_crosshair.setter
    def modo_crosshair(self, value: bool) -> None:
        self._modo_crosshair = value
        if hasattr(self, "ferramentas"):
            if hasattr(self, "ferramenta_atual") and hasattr(self.ferramenta_atual, "on_exit"):
                self.ferramenta_atual.on_exit(self)
            self.ferramenta_atual = (
                self.ferramentas["Crosshair"]
                if value
                else self.ferramentas.get(self._ferramenta_ativa, self.ferramentas["Normal"])
            )
            if hasattr(self.ferramenta_atual, "on_enter"):
                self.ferramenta_atual.on_enter(self)

    def _obter_viewer_host(self) -> Any:
        if self.viewer_host is not None:
            return self.viewer_host
        coord = self.coordenador or self.parent()
        return getattr(coord, "viewer_host", None)

    def _sincronizar_scrollbars_mpr(self) -> None:
        win = self._obter_viewer_host()
        if not win or not getattr(win, "coordenador_exibicao", None):
            return
        layout_ativo = getattr(win.coordenador_exibicao, "widget_layout_ativo", None)
        visoes = getattr(layout_ativo, "visoes", {}) if layout_ativo else {}
        vol = self.navegador_2d.volume_ativo
        if not vol:
            return
        for v_nome, quad in visoes.items():
            plane = self.navegador_2d.planos.get(v_nome)
            if plane and hasattr(quad, "sincronizar_scrollbar"):
                quad.sincronizar_scrollbar(plane, vol)

    def _agendar_render(self, render_window: Any) -> None:
        if render_window is None:
            return
        coord = self.coordenador or self.parent()
        sched = getattr(coord, "render_scheduler", None)
        if sched is not None:
            sched.request_render(render_window)
        else:
            render_window.Render()

    def _renderizar_seguro(self) -> None:
        if "TELA" in self.nome_visao:
            rw = self.interactor.GetRenderWindow()
            if rw is not None:
                rnd = rw.GetRenderers().GetFirstRenderer()
                if rnd:
                    rnd.ResetCameraClippingRange()
                self._agendar_render(rw)
        else:
            parent_obj: Any = self.coordenador or self.parent()
            for v in ("Axial", "Coronal", "Sagital"):
                if hasattr(parent_obj, "filtros_eventos") and v in parent_obj.filtros_eventos:
                    interactor = parent_obj.filtros_eventos[v].interactor
                    if interactor.GetRenderWindow():
                        rnd = interactor.GetRenderWindow().GetRenderers().GetFirstRenderer()
                        if rnd:
                            rnd.ResetCameraClippingRange()
                        self._agendar_render(interactor.GetRenderWindow())

    def _hit_test(self, pos: Any) -> Optional[str]:
        return hit_test_projecao(self, pos)

    def _avancar_fatias(self, passos: int) -> None:
        avancar_fatias(self, passos)

    def _executar_janelamento_direto(
        self, dx: float, dy: float, cfg: Optional[MouseNavigationConfig] = None, shift_individual: bool = False
    ) -> None:
        executar_janelamento_direto(self, dx, dy, cfg=cfg, shift_individual=shift_individual)

    def _executar_zoom_direto(self, dy: float, cfg: Optional[MouseNavigationConfig] = None) -> None:
        executar_zoom_direto(self, dy, cfg=cfg)

    def _executar_pan_direto(self, dx: float, dy: float) -> None:
        executar_pan_direto(self, dx, dy)

    def eventFilter(self, obj: Optional[QObject], event: Optional[QEvent]) -> bool:
        ev: Any = event
        parent_obj: Any = self.coordenador or self.parent()
        if not getattr(self, "ativo", True):
            return True
        if not hasattr(self, "interactor") or self.interactor is None:
            return super().eventFilter(obj, event)
        try:
            if obj == self.interactor:
                cfg = self._obter_nav_config()
                ev_type = ev.type()

                if ev_type == QEvent.Type.Wheel:
                    try:
                        tratar_roda_mouse_2d(self, ev, cfg)
                    except Exception as exc:
                        logger.warning("Erro capturado no scroll da fatia: %s", exc)
                    return True

                if ev_type == QEvent.Type.MouseButtonPress:
                    if tratar_press_alt_atlas(self, ev):
                        return True
                    mods = ev.modifiers() if hasattr(ev, "modifiers") else Qt.KeyboardModifier.NoModifier
                    acao = cfg.resolve_drag_action(ev.button(), mods)
                    if acao == NONE_ACTION:
                        iniciar_botao_desativado(self, ev)
                        return True
                    if acao in DIRECT_NAV_ACTIONS:
                        iniciar_acao_direta_2d(self, ev, cfg, acao)
                        return True
                    if acao in ACTION_TO_TOOL_NAME:
                        tool_obj = self.ferramentas.get(ACTION_TO_TOOL_NAME[acao])
                        if tool_obj is not None and _despachar_ferramenta_press(self, ev, tool_obj):
                            return True
                    if acao == "active_tool" and hasattr(self, "ferramenta_atual"):
                        if _despachar_ferramenta_press(self, ev, self.ferramenta_atual):
                            return True
                    return False

                if ev_type == QEvent.Type.MouseButtonDblClick:
                    return False

                if ev_type == QEvent.Type.MouseMove:
                    if self._atlas_alt_click_ativo:
                        return True
                    if ev.buttons() == Qt.MouseButton.NoButton:
                        atualizar_hover_atlas_2d(self, float(ev.position().x()), float(ev.position().y()))
                    if self._botao_desativado_ativo is not None:
                        return True
                    if self._acao_direta_ativa is not None:
                        mover_acao_direta_2d(self, ev, cfg)
                        return True
                    if self._ferramenta_botao_ativa is not None:
                        ev_eff = _DelegatedMouseEvent(ev) if self._botao_ferramenta_ativa not in (None, Qt.MouseButton.LeftButton) else ev
                        if self._ferramenta_botao_ativa.on_mouse_move(ev_eff, self):
                            return True
                    if cfg.has_direct_tool_action("reslice") and self.operador_interacao_reslice is not None:
                        if self.ferramentas["Reslice"].on_mouse_move(ev, self):
                            return True
                    if hasattr(self, "ferramenta_atual") and self.ferramenta_atual.on_mouse_move(ev, self):
                        return True

                elif ev_type == QEvent.Type.MouseButtonRelease:
                    if tratar_release_alt_atlas(self, ev):
                        return True
                    if finalizar_botao_desativado(self, ev):
                        return True
                    if self._acao_direta_ativa is not None and (ev.button() == self._botao_acao_direta or ev.buttons() == Qt.MouseButton.NoButton):
                        finalizar_acao_direta_2d(self, ev)
                        return True
                    if self._ferramenta_botao_ativa is not None and (ev.button() == self._botao_ferramenta_ativa or ev.buttons() == Qt.MouseButton.NoButton):
                        tool_rel = self._ferramenta_botao_ativa
                        ev_eff = _DelegatedMouseEvent(ev) if self._botao_ferramenta_ativa not in (None, Qt.MouseButton.LeftButton) else ev
                        self._botao_ferramenta_ativa = None
                        self._ferramenta_botao_ativa = None
                        if tool_rel.on_mouse_release(ev_eff, self):
                            return True
                    elif hasattr(self, "ferramenta_atual") and self.ferramenta_atual.on_mouse_release(ev, self):
                        return True
                    if any(getattr(self, f, False) for f in ("arrastando_janelamento", "arrastando_zoom", "arrastando_pan", "arrastando_crosshair", "arrastando_bisturi")):
                        self.arrastando_janelamento = self.arrastando_zoom = self.arrastando_pan = self.arrastando_crosshair = self.arrastando_bisturi = False
                        self.interactor.setCursor(self._cursor_padrao_ferramenta())
                        return True

                elif ev_type == QEvent.Type.Leave:
                    limpar_hover_atlas_2d(self)
                    if hasattr(self.navegador_2d, "limpar_cursor_viewport"):
                        if self.navegador_2d.limpar_cursor_viewport(self.nome_visao):
                            self._agendar_render(self.interactor.GetRenderWindow())
                    return False

                elif ev_type == QEvent.Type.KeyPress and ev.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
                    if self.medida_selecionada and hasattr(parent_obj, "coordenador_medidas"):
                        parent_obj.coordenador_medidas.remover_medida(self.medida_selecionada)
                        self.medida_selecionada = None
                        self.arrastando_medida = False
                        self.ultima_posicao_medida = None
                        rw_del = self.interactor.GetRenderWindow()
                        if rw_del is not None:
                            rw_del.Render()
                        return True
        except Exception:
            logger.exception("Erro no filtro de eventos 2D (%s)", self.nome_visao)
            return False
        return super().eventFilter(obj, event)
