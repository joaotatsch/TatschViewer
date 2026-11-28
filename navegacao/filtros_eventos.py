# -*- coding: utf-8 -*-
from __future__ import annotations
import math
from PyQt6.QtCore import QObject, QEvent, Qt
from typing import Any, Callable, Dict, List, Optional, Tuple, TYPE_CHECKING
from vtkmodules.vtkCommonCore import vtkPoints
from vtkmodules.vtkCommonDataModel import vtkCellArray, vtkPolyData
from vtkmodules.vtkInteractionStyle import vtkInteractorStyleImage
from vtkmodules.vtkRenderingCore import (
    vtkActor2D,
    vtkCellPicker,
    vtkCoordinate,
    vtkPointPicker,
    vtkPolyDataMapper2D,
)
from core.navigation_bindings import MouseNavigationConfig, preset_config
from core.protocols import CoordenadorNavegacaoProtocol, InteractorProtocol, ScrollSyncHostProtocol
if TYPE_CHECKING:
    from core.viewer_store import ViewerStore
    from .navegacao_2d import Navegador2D
    from .navegacao_3d import Navegador3D


class _DelegatedMouseEvent:
    """Proxy leve para delegar cliques de botões configuráveis (ex.: Direito/Meio) às ferramentas 2D."""

    def __init__(self, wrapped: Any) -> None:
        self._wrapped = wrapped

    def button(self) -> Qt.MouseButton:
        return Qt.MouseButton.LeftButton

    def buttons(self) -> Qt.MouseButton:
        raw = self._wrapped.buttons()
        if raw == Qt.MouseButton.NoButton:
            return Qt.MouseButton.NoButton
        return Qt.MouseButton.LeftButton

    def __getattr__(self, name: str) -> Any:
        return getattr(self._wrapped, name)


def _criar_overlay_bisturi_2d() -> Tuple[vtkPolyData, vtkPolyDataMapper2D, vtkCoordinate, vtkActor2D]:
    """Cria o pipeline 2D em coordenadas de display para o contorno interativo do Bisturi 3D."""
    poly = vtkPolyData()
    mapper2d = vtkPolyDataMapper2D()
    mapper2d.SetInputData(poly)

    coord = vtkCoordinate()
    coord.SetCoordinateSystemToDisplay()
    mapper2d.SetTransformCoordinate(coord)

    actor = vtkActor2D()
    actor.SetMapper(mapper2d)
    actor.GetProperty().SetColor(1.0, 1.0, 0.0)  # Amarelo
    actor.GetProperty().SetLineWidth(2.0)
    return poly, mapper2d, coord, actor


class FiltroEventosDicom(QObject):
    """
    Filtro de eventos PyQt6 para os visualizadores 2D.
    Resolve gatilhos de mouse (arraste, modificadores e roda) dinamicamente a partir
    de `MouseNavigationConfig` no `ViewerStore`, mantendo ações diretas disponíveis
    mesmo quando ferramentas como Régua, Elipse ou Crosshair estão selecionadas.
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
            viewer_host
            if viewer_host is not None
            else getattr(self.coordenador, "viewer_host", None)
        )
        store_resolvido = (
            store
            if store is not None
            else getattr(self.viewer_host, "store", None)
            or getattr(self.coordenador, "store", None)
        )
        self.store: Any = store_resolvido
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

        # Estado de ações diretas configuráveis (`MouseNavigationConfig`)
        self._acao_direta_ativa: Optional[str] = None
        self._botao_acao_direta: Optional[Qt.MouseButton] = None
        self._botao_ferramenta_ativa: Optional[Qt.MouseButton] = None
        self._press_pos_xy: Tuple[float, float] = (0.0, 0.0)
        self._arraste_confirmado: bool = False
        self._stack_scroll_acum_px: float = 0.0
        self._acao_direta_shift_individual: bool = False
        
        self.alvo_arraste = None
        self.alvo_reslice = None
        self.interactor.setMouseTracking(True)
        self._modo_crosshair = False
        self._ferramenta_ativa = "Normal"
        from .ferramentas import (
            FerramentaNormal, FerramentaSemente, FerramentaSementeDSA,
            FerramentaRegua, FerramentaElipse, FerramentaCropBox,
            FerramentaCrosshair, FerramentaReslice, FerramentaBisturi
        )
        self.ferramentas = {
            'Normal': FerramentaNormal(),
            'Semente': FerramentaSemente(),
            'SementeDSA': FerramentaSementeDSA(),
            'Regua': FerramentaRegua(),
            'Elipse': FerramentaElipse(),
            'CropBox': FerramentaCropBox(),
            'Crosshair': FerramentaCrosshair(),
            'Reslice': FerramentaReslice(),
            'Bisturi': FerramentaBisturi()
        }
        self.ferramenta_atual = self.ferramentas['Normal']
        self.arrastando_regua = False
        self.medida_selecionada = None
        self.arrastando_medida = False
        self._ultimo_pick_mundo = None
        self.ultima_posicao_medida = None
        self.drag_crop_index = None
        self.ultimo_pick_mundo = None
        self.ultimo_pos_x = 0.0
        self.ultimo_pos_y = 0.0
        self.picker = vtkCellPicker()
        self.picker.SetTolerance(0.005)

        # Pipeline visual 2D do Bisturi 3D (também utilizável nos planos 2D)
        self.bisturi_pontos: List[Tuple[float, float]] = []
        (
            self.bisturi_poly,
            self._bisturi_mapper2d,
            self._bisturi_coord,
            self.bisturi_actor,
        ) = _criar_overlay_bisturi_2d()
        
        # Cria o interactor style nativo 2D do VTK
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
        return preset_config("ohif")

    def _on_navigation_config_changed(self, _cfg: Any) -> None:
        self._acao_direta_ativa = None
        self._botao_acao_direta = None
        self._botao_ferramenta_ativa = None
        self._arraste_confirmado = False
        self._stack_scroll_acum_px = 0.0

    def _cursor_padrao_ferramenta(self) -> Qt.CursorShape:
        if self.ferramenta_ativa in ("Regua", "Elipse", "Semente", "SementeDSA"):
            return Qt.CursorShape.CrossCursor
        return Qt.CursorShape.ArrowCursor

    def limpar_bisturi_tela(self, render: bool = True) -> None:
        """Limpa os pontos/polígono 2D do Bisturi e remove o vtkActor2D do renderer deste viewport."""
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
        return getattr(self, '_ferramenta_ativa', 'Normal')

    @ferramenta_ativa.setter
    def ferramenta_ativa(self, value: str) -> None:
        self._ferramenta_ativa = value
        if hasattr(self, 'ferramentas') and value in self.ferramentas:
            if hasattr(self, 'ferramenta_atual') and hasattr(self.ferramenta_atual, 'on_exit'):
                self.ferramenta_atual.on_exit(self)
            self.ferramenta_atual = self.ferramentas[value]
            if hasattr(self.ferramenta_atual, 'on_enter'):
                self.ferramenta_atual.on_enter(self)

    @property
    def modo_crosshair(self) -> bool:
        return getattr(self, '_modo_crosshair', False)

    @modo_crosshair.setter
    def modo_crosshair(self, value: bool) -> None:
        self._modo_crosshair = value
        if value and hasattr(self, 'ferramentas'):
            if hasattr(self, 'ferramenta_atual') and hasattr(self.ferramenta_atual, 'on_exit'):
                self.ferramenta_atual.on_exit(self)
            self.ferramenta_atual = self.ferramentas['Crosshair']
            if hasattr(self.ferramenta_atual, 'on_enter'):
                self.ferramenta_atual.on_enter(self)
        elif not value and hasattr(self, 'ferramentas'):
            if hasattr(self, 'ferramenta_atual') and hasattr(self.ferramenta_atual, 'on_exit'):
                self.ferramenta_atual.on_exit(self)
            self.ferramenta_atual = self.ferramentas.get(self._ferramenta_ativa, self.ferramentas['Normal'])
            if hasattr(self.ferramenta_atual, 'on_enter'):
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
            for v in ["Axial", "Coronal", "Sagital"]:
                if hasattr(parent_obj, "filtros_eventos") and v in parent_obj.filtros_eventos:
                    interactor = parent_obj.filtros_eventos[v].interactor
                    if interactor.GetRenderWindow():
                        rnd = interactor.GetRenderWindow().GetRenderers().GetFirstRenderer()
                        if rnd:
                            rnd.ResetCameraClippingRange()
                        self._agendar_render(interactor.GetRenderWindow())

    def _hit_test(self, pos: Any) -> Optional[str]:
        if "Sagital" not in self.navegador_2d.planos or "Coronal" not in self.navegador_2d.planos or "Axial" not in self.navegador_2d.planos:
            return None
        cx = self.navegador_2d.planos["Sagital"].GetOrigin()[0]
        cy = self.navegador_2d.planos["Coronal"].GetOrigin()[1]
        cz = self.navegador_2d.planos["Axial"].GetOrigin()[2]
        centros = {"Sagital": cx, "Coronal": cy, "Axial": cz}
        idx_map = {"Sagital": 0, "Coronal": 1, "Axial": 2}
        visoes_cruzadas = []
        if self.nome_visao == "Axial":
            visoes_cruzadas = ["Sagital", "Coronal"]
        elif self.nome_visao == "Coronal":
            visoes_cruzadas = ["Sagital", "Axial"]
        elif self.nome_visao == "Sagital":
            visoes_cruzadas = ["Coronal", "Axial"]

        coord = self.coordenador or self.parent()
        proj: Any = getattr(coord, "operador_projecao", None)

        # Se a projeção estiver em modo Normal, ignora completamente as linhas
        if not proj or proj.modos.get(self.nome_visao, "Normal") == "Normal":
            return None

        tol = 5.0

        v1, v2 = visoes_cruzadas[0], visoes_cruzadas[1]
        if abs(pos[idx_map[v1]] - centros[v1]) < tol and abs(pos[idx_map[v2]] - centros[v2]) < tol:
            return "Centro"

        for v_alvo in visoes_cruzadas:
            esp = proj.espessuras.get(v_alvo, 0)
            if esp > 0 and abs(abs(pos[idx_map[v_alvo]] - centros[v_alvo]) - (esp / 2.0)) < tol:
                return "Espessura_" + v_alvo

        for v_alvo in visoes_cruzadas:
            if abs(pos[idx_map[v_alvo]] - centros[v_alvo]) < tol:
                return v_alvo

        return None

    def _avancar_fatias(self, passos: int) -> None:
        if passos == 0:
            return
        parent_obj: Any = self.coordenador or self.parent()
        nav = self.navegador_2d
        plane = nav.planos.get(self.nome_visao)
        if plane is None and len(nav.planos) > 0:
            plane = list(nav.planos.values())[0]
        if not plane or not nav.volume_ativo:
            return

        spacing = nav.volume_ativo.GetSpacing()
        normal = plane.GetNormal()
        esp = abs(normal[0] * spacing[0]) + abs(normal[1] * spacing[1]) + abs(normal[2] * spacing[2])
        delta_mm = float(passos) * esp

        vol_visao = (
            nav.obter_volume_visao(self.nome_visao)
            if hasattr(nav, "obter_volume_visao")
            else nav.volume_ativo
        )
        nav.empurrar_plano_limitado(plane, delta_mm, vol_visao)

        if hasattr(parent_obj, "coordenador_medidas") and parent_obj.coordenador_medidas:
            parent_obj.coordenador_medidas.verificar_visibilidade(
                self.nome_visao, plane.GetOrigin(), plane.GetNormal()
            )

        if hasattr(nav, "atualizar_overlays_viewport"):
            nav.atualizar_overlays_viewport(self.nome_visao)

        if hasattr(parent_obj, "operador_projecao") and parent_obj.operador_projecao:
            if "Sagital" in nav.planos and "Coronal" in nav.planos and "Axial" in nav.planos:
                cx = nav.planos["Sagital"].GetOrigin()[0]
                cy = nav.planos["Coronal"].GetOrigin()[1]
                cz = nav.planos["Axial"].GetOrigin()[2]
                parent_obj.operador_projecao.atualizar_linhas(cx, cy, cz, nav.planos)

        win = self._obter_viewer_host()
        visoes_visiveis: List[str] = []
        sync_active = False
        if win and hasattr(win, "coordenador_exibicao") and win.coordenador_exibicao.widget_layout_ativo:
            visoes = win.coordenador_exibicao.widget_layout_ativo.visoes
            visoes_visiveis = list(visoes.keys())
            if self.nome_visao in visoes:
                quadrante = visoes[self.nome_visao]
                if hasattr(quadrante, "sincronizar_scrollbar") and vol_visao:
                    quadrante.sincronizar_scrollbar(plane, vol_visao)
            if hasattr(win, "is_sincronizacao_ativa"):
                sync_active = bool(win.is_sincronizacao_ativa())

        if sync_active:
            for v_nome in visoes_visiveis:
                if v_nome != self.nome_visao:
                    p_alvo = nav.planos.get(v_nome)
                    if p_alvo and hasattr(p_alvo, "Push"):
                        vol_alvo = (
                            nav.obter_volume_visao(v_nome)
                            if hasattr(nav, "obter_volume_visao")
                            else nav.volume_ativo
                        )
                        nav.empurrar_plano_limitado(p_alvo, delta_mm, vol_alvo)
                        if hasattr(parent_obj, "coordenador_medidas") and parent_obj.coordenador_medidas:
                            parent_obj.coordenador_medidas.verificar_visibilidade(
                                v_nome, p_alvo.GetOrigin(), p_alvo.GetNormal()
                            )
                        if hasattr(nav, "atualizar_overlays_viewport"):
                            nav.atualizar_overlays_viewport(v_nome)

        for visao_nome, rnd in nav.renderers_2d.items():
            if not visoes_visiveis or visao_nome in visoes_visiveis:
                if rnd and rnd.GetRenderWindow():
                    try:
                        rnd.ResetCameraClippingRange()
                        self._agendar_render(rnd.GetRenderWindow())
                    except Exception:
                        pass

        if win is not None and sync_active and hasattr(win, "sincronizar_rolagem_global"):
            win.sincronizar_rolagem_global(parent_obj, self.nome_visao, delta_mm)

    def _executar_janelamento_direto(
        self,
        dx: float,
        dy: float,
        cfg: Optional[MouseNavigationConfig] = None,
        shift_individual: bool = False,
    ) -> None:
        nav_cfg = cfg if cfg is not None else self._obter_nav_config()
        ator = self.navegador_2d.atores.get(self.nome_visao)
        if not ator:
            return
        ww_atual = float(ator.GetProperty().GetColorWindow())
        wl_atual = float(ator.GetProperty().GetColorLevel())
        sens = float(nav_cfg.wl_sensitivity)
        novo_ww = max(1.0, ww_atual + dx * sens)
        novo_wl = wl_atual - dy * sens

        if self.nome_visao in ("Axial", "Coronal", "Sagital") and not shift_individual:
            for v_mpr in ("Axial", "Coronal", "Sagital"):
                if v_mpr in self.navegador_2d.atores:
                    self.navegador_2d.atualizar_janelamento(v_mpr, novo_ww, novo_wl)
            self._renderizar_seguro()
        else:
            self.navegador_2d.atualizar_janelamento(self.nome_visao, novo_ww, novo_wl)
            self._agendar_render(self.interactor.GetRenderWindow())

        if self.janelamento_callback:
            self.janelamento_callback(novo_ww, novo_wl)

    def _executar_zoom_direto(
        self,
        dy: float,
        cfg: Optional[MouseNavigationConfig] = None,
    ) -> None:
        nav_cfg = cfg if cfg is not None else self._obter_nav_config()
        rw = self.interactor.GetRenderWindow()
        renderer = rw.GetRenderers().GetFirstRenderer() if rw is not None else None
        if not renderer:
            return
        cam = renderer.GetActiveCamera()
        if not cam:
            return
        sinal = -1.0 if nav_cfg.invert_zoom else 1.0
        fator = max(0.25, min(4.0, 1.0 + (dy * sinal) * float(nav_cfg.zoom_sensitivity)))
        cam.SetParallelScale(max(1.0, float(cam.GetParallelScale()) * fator))
        renderer.ResetCameraClippingRange()
        if hasattr(self.navegador_2d, "atualizar_overlays_viewport"):
            self.navegador_2d.atualizar_overlays_viewport(self.nome_visao)
        self._agendar_render(rw)

    def _executar_zoom_roda(self, step: int, cfg: MouseNavigationConfig) -> None:
        rw = self.interactor.GetRenderWindow()
        renderer = rw.GetRenderers().GetFirstRenderer() if rw is not None else None
        if not renderer:
            return
        cam = renderer.GetActiveCamera()
        if not cam:
            return
        sinal = -1.0 if cfg.invert_zoom else 1.0
        fator = max(0.5, min(2.0, 1.0 - (float(step) * sinal) * (float(cfg.zoom_sensitivity) * 15.0)))
        cam.SetParallelScale(max(1.0, float(cam.GetParallelScale()) * fator))
        renderer.ResetCameraClippingRange()
        if hasattr(self.navegador_2d, "atualizar_overlays_viewport"):
            self.navegador_2d.atualizar_overlays_viewport(self.nome_visao)
        self._agendar_render(rw)

    def _executar_espessura_roda(self, step: int) -> None:
        parent_obj: Any = self.coordenador or self.parent()
        proj = getattr(parent_obj, "operador_projecao", None)
        if proj is None:
            return
        modo_atual = str(proj.modos.get(self.nome_visao, "Normal"))
        esp_atual = float(proj.espessuras.get(self.nome_visao, 0.0))
        nova_esp = max(0.0, min(50.0, esp_atual + float(step) * 2.0))
        modo_alvo = "MIP" if (modo_atual == "Normal" and nova_esp > 0.0) else ("Normal" if nova_esp <= 0.0 else modo_atual)
        proj.aplicar_projecao_global(modo_alvo, nova_esp)
        if hasattr(self.navegador_2d, "atualizar_projecao_overlay"):
            self.navegador_2d.atualizar_projecao_overlay(modo_alvo, nova_esp)
        if self.espessura_callback:
            self.espessura_callback(nova_esp)
        self._renderizar_seguro()

    def _executar_pan_direto(self, dx: float, dy: float) -> None:
        rw = self.interactor.GetRenderWindow()
        renderer = rw.GetRenderers().GetFirstRenderer() if rw is not None else None
        if not renderer:
            return
        cam = renderer.GetActiveCamera()
        if not cam:
            return
        h = max(1, int(self.interactor.height()))
        mm_por_px = (2.0 * float(cam.GetParallelScale())) / float(h)
        pos_c = cam.GetPosition()
        foc = cam.GetFocalPoint()
        up = cam.GetViewUp()
        proj_v = (foc[0] - pos_c[0], foc[1] - pos_c[1], foc[2] - pos_c[2])
        p_mag = max(1e-9, math.sqrt(proj_v[0] ** 2 + proj_v[1] ** 2 + proj_v[2] ** 2))
        u_mag = max(1e-9, math.sqrt(up[0] ** 2 + up[1] ** 2 + up[2] ** 2))
        pn = (proj_v[0] / p_mag, proj_v[1] / p_mag, proj_v[2] / p_mag)
        un = (up[0] / u_mag, up[1] / u_mag, up[2] / u_mag)
        right = (
            pn[1] * un[2] - pn[2] * un[1],
            pn[2] * un[0] - pn[0] * un[2],
            pn[0] * un[1] - pn[1] * un[0],
        )
        shift_x = -dx * mm_por_px
        shift_y = dy * mm_por_px
        delta = (
            right[0] * shift_x + un[0] * shift_y,
            right[1] * shift_x + un[1] * shift_y,
            right[2] * shift_x + un[2] * shift_y,
        )
        cam.SetPosition(pos_c[0] + delta[0], pos_c[1] + delta[1], pos_c[2] + delta[2])
        cam.SetFocalPoint(foc[0] + delta[0], foc[1] + delta[1], foc[2] + delta[2])
        renderer.ResetCameraClippingRange()
        self._agendar_render(rw)

    def _executar_stack_scroll_direto(self, dy: float, cfg: MouseNavigationConfig) -> None:
        self._stack_scroll_acum_px += dy
        px_step = max(1.0, float(cfg.stack_scroll_px_per_slice))
        passos = int(self._stack_scroll_acum_px / px_step)
        if passos != 0:
            self._stack_scroll_acum_px -= passos * px_step
            if cfg.invert_wheel:
                passos = -passos
            self._avancar_fatias(passos)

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

                if ev.type() == QEvent.Type.Wheel:
                    try:
                        delta = ev.angleDelta().y()
                        if delta != 0:
                            step = 1 if delta > 0 else -1
                            if cfg.invert_wheel:
                                step = -step
                            mods = ev.modifiers() if hasattr(ev, "modifiers") else Qt.KeyboardModifier.NoModifier
                            acao_roda = cfg.resolve_wheel_action(mods)
                            if acao_roda == "zoom":
                                self._executar_zoom_roda(step, cfg)
                            elif acao_roda == "slab_thickness":
                                self._executar_espessura_roda(step)
                            else:
                                self._avancar_fatias(step)
                    except Exception as e:
                        print(f"[Aviso] Erro capturado no scroll da fatia: {e}")
                    return True

                elif ev.type() == QEvent.Type.MouseButtonPress:
                    mods = ev.modifiers() if hasattr(ev, "modifiers") else Qt.KeyboardModifier.NoModifier
                    acao = cfg.resolve_drag_action(ev.button(), mods)

                    if acao in ("window_level", "zoom", "pan", "stack_scroll"):
                        px = float(ev.position().x())
                        py = float(ev.position().y())
                        self._acao_direta_ativa = acao
                        self._botao_acao_direta = ev.button()
                        self._press_pos_xy = (px, py)
                        self.ultimo_pos_x = px
                        self.ultimo_pos_y = py
                        self._arraste_confirmado = cfg.drag_threshold_px <= 0
                        self._stack_scroll_acum_px = 0.0
                        self._acao_direta_shift_individual = (
                            bool(mods & Qt.KeyboardModifier.ShiftModifier)
                            and ev.button() != Qt.MouseButton.LeftButton
                        )
                        self.interactor.setCursor(cfg.cursor_for_action(acao))
                        return True

                    if acao == "active_tool" and hasattr(self, "ferramenta_atual"):
                        self._botao_ferramenta_ativa = ev.button()
                        ev_eff = ev if ev.button() == Qt.MouseButton.LeftButton else _DelegatedMouseEvent(ev)
                        if self.ferramenta_atual.on_mouse_press(ev_eff, self):
                            return True
                        self._botao_ferramenta_ativa = None
                    return False

                elif ev.type() == QEvent.Type.MouseButtonDblClick:
                    # Impede que o duplo clique ative funções nativas do C++ do VTK
                    return False

                elif ev.type() == QEvent.Type.MouseMove:
                    if self._acao_direta_ativa is not None:
                        cur_x = float(ev.position().x())
                        cur_y = float(ev.position().y())
                        if not self._arraste_confirmado:
                            dist = math.hypot(cur_x - self._press_pos_xy[0], cur_y - self._press_pos_xy[1])
                            if dist < float(cfg.drag_threshold_px):
                                return True
                            self._arraste_confirmado = True

                        dx = cur_x - self.ultimo_pos_x
                        dy = cur_y - self.ultimo_pos_y
                        self.ultimo_pos_x = cur_x
                        self.ultimo_pos_y = cur_y

                        if self._acao_direta_ativa == "window_level":
                            self._executar_janelamento_direto(
                                dx, dy, cfg=cfg, shift_individual=self._acao_direta_shift_individual
                            )
                        elif self._acao_direta_ativa == "zoom":
                            self._executar_zoom_direto(dy, cfg=cfg)
                        elif self._acao_direta_ativa == "pan":
                            self._executar_pan_direto(dx, dy)
                        elif self._acao_direta_ativa == "stack_scroll":
                            self._executar_stack_scroll_direto(dy, cfg=cfg)
                        return True

                    if hasattr(self, "ferramenta_atual"):
                        ev_eff = (
                            _DelegatedMouseEvent(ev)
                            if (
                                self._botao_ferramenta_ativa is not None
                                and self._botao_ferramenta_ativa != Qt.MouseButton.LeftButton
                            )
                            else ev
                        )
                        if self.ferramenta_atual.on_mouse_move(ev_eff, self):
                            return True

                elif ev.type() == QEvent.Type.MouseButtonRelease:
                    if self._acao_direta_ativa is not None and (
                        ev.button() == self._botao_acao_direta or ev.buttons() == Qt.MouseButton.NoButton
                    ):
                        if (
                            self._acao_direta_ativa == "zoom"
                            and self._arraste_confirmado
                            and hasattr(self.navegador_2d, "atualizar_overlays_viewport")
                        ):
                            self.navegador_2d.atualizar_overlays_viewport(self.nome_visao)
                        self._acao_direta_ativa = None
                        self._botao_acao_direta = None
                        self._arraste_confirmado = False
                        self._stack_scroll_acum_px = 0.0
                        self.interactor.setCursor(self._cursor_padrao_ferramenta())
                        return True

                    if hasattr(self, "ferramenta_atual"):
                        ev_eff = (
                            _DelegatedMouseEvent(ev)
                            if (
                                self._botao_ferramenta_ativa is not None
                                and ev.button() == self._botao_ferramenta_ativa
                                and ev.button() != Qt.MouseButton.LeftButton
                            )
                            else ev
                        )
                        if ev.button() == self._botao_ferramenta_ativa:
                            self._botao_ferramenta_ativa = None
                        if self.ferramenta_atual.on_mouse_release(ev_eff, self):
                            return True

                    # Consome releases perdidos se alguma flag ficou ativada
                    if (
                        getattr(self, 'arrastando_janelamento', False)
                        or getattr(self, 'arrastando_zoom', False)
                        or getattr(self, 'arrastando_pan', False)
                        or getattr(self, 'arrastando_crosshair', False)
                        or getattr(self, 'arrastando_bisturi', False)
                    ):
                        self.arrastando_janelamento = (
                            self.arrastando_zoom
                        ) = self.arrastando_pan = self.arrastando_crosshair = self.arrastando_bisturi = False
                        self.interactor.setCursor(self._cursor_padrao_ferramenta())
                        return True
                elif ev.type() == QEvent.Type.Leave:
                    if hasattr(self.navegador_2d, "limpar_cursor_viewport"):
                        if self.navegador_2d.limpar_cursor_viewport(self.nome_visao):
                            self._agendar_render(self.interactor.GetRenderWindow())
                    return False

                elif ev.type() == QEvent.Type.KeyPress:
                    if ev.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
                        if self.medida_selecionada and hasattr(parent_obj, 'coordenador_medidas'):
                            parent_obj.coordenador_medidas.remover_medida(self.medida_selecionada)
                            self.medida_selecionada = None
                            self.arrastando_medida = False
                            self.ultima_posicao_medida = None
                            rw_del = self.interactor.GetRenderWindow()
                            if rw_del is not None:
                                rw_del.Render()
                            return True
                    
        except Exception:
            import traceback; traceback.print_exc()
            return False
        return super().eventFilter(obj, event)
class FiltroEventosDicom3D(QObject):
    """
    Filtro de eventos PyQt6 para a visualização 3D.
    Intercepta Shift + Clique Esquerdo para ajustar o janelamento 3D,
    deixando rotação nativa (Left Click comum), Pan (Middle) e Zoom (Right) fluírem.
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
        self.ultimo_pos_x = 0
        self.ultimo_pos_y = 0
        self.arrastando_janelamento = False
        self.arrastando_bisturi = False
        
        self._ferramenta_ativa = "Normal"
        from .ferramentas import FerramentaBisturi
        from .ferramentas_base import FerramentaBase
        self.ferramentas = {
            'Normal': FerramentaBase(),
            'Bisturi': FerramentaBisturi()
        }
        self.ferramenta_atual = self.ferramentas['Normal']

        self.bisturi_pontos: List[Tuple[float, float]] = []
        (
            self.bisturi_poly,
            self._bisturi_mapper2d,
            self._bisturi_coord,
            self.bisturi_actor,
        ) = _criar_overlay_bisturi_2d()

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
        parent_obj: Any = self.coordenador or self.parent()
        if not getattr(self, 'ativo', True):
            return True
        if not hasattr(self, 'interactor') or self.interactor is None:
            return super().eventFilter(obj, event)
        try:
            if obj == self.interactor:
                if ev.type() == QEvent.Type.MouseButtonPress:
                    if hasattr(self, 'ferramenta_atual'):
                        if self.ferramenta_atual.on_mouse_press(event, self):
                            return True
                    if ev.modifiers() & Qt.KeyboardModifier.ShiftModifier:
                        self.arrastando_janelamento = True
                        self.ultimo_pos_x = ev.position().x()
                        self.ultimo_pos_y = ev.position().y()
                        return True
                elif ev.type() == QEvent.Type.MouseButtonDblClick:
                    # Impede que o duplo clique ative funções nativas do C++ do VTK
                    return False
                        
                elif ev.type() == QEvent.Type.MouseMove:
                    if hasattr(self, 'ferramenta_atual'):
                        if self.ferramenta_atual.on_mouse_move(event, self):
                            return True
                    if self.arrastando_janelamento and ev.buttons() & Qt.MouseButton.LeftButton:
                        dx = ev.position().x() - self.ultimo_pos_x
                        dy = ev.position().y() - self.ultimo_pos_y
                        self.ultimo_pos_x = ev.position().x()
                        self.ultimo_pos_y = ev.position().y()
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
                        if self.janelamento_callback: self.janelamento_callback(novo_ww, novo_wl)
                        return True
                elif ev.type() == QEvent.Type.MouseButtonRelease:
                    if hasattr(self, 'ferramenta_atual'):
                        if self.ferramenta_atual.on_mouse_release(event, self):
                            return True
                    if getattr(self, 'arrastando_janelamento', False):
                        self.arrastando_janelamento = False
                        return True
                    if getattr(self, 'arrastando_bisturi', False):
                        self.arrastando_bisturi = False
                        return True

        except Exception:
            import traceback; traceback.print_exc()
            return False
        return super().eventFilter(obj, event)

    @property
    def ferramenta_ativa(self) -> str:
        return getattr(self, '_ferramenta_ativa', 'Normal')

    @ferramenta_ativa.setter
    def ferramenta_ativa(self, value: str) -> None:
        self._ferramenta_ativa = value
        if hasattr(self, 'ferramentas') and value in self.ferramentas:
            if hasattr(self, 'ferramenta_atual') and hasattr(self.ferramenta_atual, 'on_exit'):
                self.ferramenta_atual.on_exit(self)
            self.ferramenta_atual = self.ferramentas[value]
            if hasattr(self.ferramenta_atual, 'on_enter'):
                self.ferramenta_atual.on_enter(self)
