# -*- coding: utf-8 -*-
"""
Gerenciador unificado de layouts, foco visual de viewports, sincronização anatômica
e preservação integral de estado (volume, fatia, WW/WL, projeção e overlays) na troca de layout.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QAbstractButton

from core.protocols import ViewerShellProtocol
from core.viewer_store import ViewerStore

logger = logging.getLogger(__name__)

_MODOS_MPR = frozenset({"1-up", "3-up", "3-up-1plus2", "4-up", "3d", "MPR", "Normal", "4-Up"})
_MODOS_MULTITELAS = frozenset({"1x2", "1x3", "2x2", "2x3"})


@dataclass
class LayoutStateSnapshot:
    vtk_image: Any = None
    prop_dicom: Optional[Dict[str, Any]] = None
    ww_wl: Optional[Tuple[float, float]] = None
    planos_origens: Dict[str, Tuple[float, float, float]] = field(default_factory=dict)
    planos_normais: Dict[str, Tuple[float, float, float]] = field(default_factory=dict)
    modo_projecao: str = "Normal"
    espessura_mm: float = 0.0
    overlays_visiveis: bool = True


class GerenciadorLayouts:
    def __init__(
        self,
        main_window: ViewerShellProtocol,
        store: Optional[ViewerStore] = None,
    ) -> None:
        self.main_window: ViewerShellProtocol = main_window
        store_attr = getattr(main_window, "store", None)
        self.store: ViewerStore = store if store is not None else (
            store_attr if isinstance(store_attr, ViewerStore) else ViewerStore()
        )
        self.sincronizacao_ativa: bool = False
        self.layout_modo_atual: str = "3-up-1plus2"

    def definir_quadrante_ativo(self, quadrante: Any) -> None:
        """Atualiza o viewport focado e destaca sua borda visualmente (`2px solid #00a8ff`)."""
        self.main_window.active_quadrante = quadrante
        if quadrante is not None and hasattr(quadrante, "nome"):
            self.store.set_active_viewport(str(quadrante.nome))
        coord_exib = getattr(self.main_window, "coordenador_exibicao", None)
        layout_ativo = getattr(coord_exib, "widget_layout_ativo", None) if coord_exib else None
        visoes = getattr(layout_ativo, "visoes", {}) if layout_ativo else {}
        for q in visoes.values():
            if hasattr(q, "set_ativo"):
                try:
                    q.set_ativo(q is quadrante)
                except RuntimeError:
                    pass

    def capturar_estado_visual(self) -> LayoutStateSnapshot:
        """Captura snapshot completo da série/fatia/WW-WL/projeção antes de trocar o layout."""
        snap = LayoutStateSnapshot(
            vtk_image=getattr(self.main_window, "vtk_image_ativa", None),
            prop_dicom=getattr(self.main_window, "_prop_dicom_ref", None),
            modo_projecao=str(getattr(self.main_window, "modo_projecao_atual", "Normal") or "Normal"),
            espessura_mm=float(
                self.main_window.spin_espessura.value()
                if hasattr(self.main_window, "spin_espessura") and self.main_window.spin_espessura is not None
                else 0.0
            ),
            overlays_visiveis=bool(getattr(self.main_window, "overlays_visiveis", True)),
        )

        coord_nav = getattr(self.main_window, "coordenador_navegacao", None)
        if coord_nav is not None and hasattr(coord_nav, "navegador_2d"):
            nav2d = coord_nav.navegador_2d
            for nome, plano in nav2d.planos.items():
                try:
                    o = plano.GetOrigin()
                    n = plano.GetNormal()
                    snap.planos_origens[nome] = (float(o[0]), float(o[1]), float(o[2]))
                    snap.planos_normais[nome] = (float(n[0]), float(n[1]), float(n[2]))
                except Exception:
                    pass

            for ator in nav2d.atores.values():
                try:
                    prop = ator.GetProperty()
                    snap.ww_wl = (float(prop.GetColorWindow()), float(prop.GetColorLevel()))
                    break
                except Exception:
                    pass

        return snap

    def restaurar_estado_visual(self, snap: LayoutStateSnapshot) -> None:
        """Restaura volume, fatias, WW/WL, projeção, HUD e overlays após troca de layout."""
        if snap.vtk_image is None:
            return

        coord_exib = getattr(self.main_window, "coordenador_exibicao", None)
        layout_ativo = getattr(coord_exib, "widget_layout_ativo", None) if coord_exib else None
        visoes = getattr(layout_ativo, "visoes", {}) if layout_ativo else {}
        if not visoes:
            return

        from core.protocols import as_qobject
        from navegacao import CoordenadorNavegacao

        coord_nav = CoordenadorNavegacao(as_qobject(self.main_window), viewer_host=self.main_window)
        self.main_window.coordenador_navegacao = coord_nav
        self.main_window.vtk_image_ativa = snap.vtk_image

        coord_nav.inicializar_visualizacao(
            snap.vtk_image,
            visoes,
            janelamento_callback=self.main_window.gerenciador_ferramentas.on_mouse_janelamento_changed,
            espessura_callback=self.main_window.gerenciador_ferramentas.on_mouse_espessura_changed,
        )

        # Restaura origens e normais dos planos correspondentes (ou Axial -> TELA 1)
        nav2d = coord_nav.navegador_2d
        origem_axial = snap.planos_origens.get("Axial") or next(iter(snap.planos_origens.values()), None)
        for nome_visao, plano in nav2d.planos.items():
            if nome_visao in snap.planos_origens:
                plano.SetOrigin(*snap.planos_origens[nome_visao])
            elif origem_axial is not None:
                plano.SetOrigin(*origem_axial)
            if nome_visao in snap.planos_normais:
                plano.SetNormal(*snap.planos_normais[nome_visao])

        # Restaura WW/WL
        if snap.ww_wl is not None:
            ww, wl = snap.ww_wl
            nav2d.aplicar_preset(ww, wl)
            is_mr = isinstance(snap.prop_dicom, dict) and snap.prop_dicom.get("Modality", "") == "MR"
            if hasattr(coord_nav, "definir_transfer_3d"):
                coord_nav.definir_transfer_3d(ww, wl, is_mr=is_mr)
            elif hasattr(coord_nav, "navegador_3d") and coord_nav.navegador_3d:
                coord_nav.navegador_3d.atualizar_transfer_functions(ww, wl, is_mr=is_mr)

        # Restaura projeção e espessura MIP/MinIP/Average
        self.main_window.modo_projecao_atual = snap.modo_projecao
        if hasattr(coord_nav, "operador_projecao") and coord_nav.operador_projecao:
            coord_nav.operador_projecao.aplicar_projecao_global(snap.modo_projecao, snap.espessura_mm)
            p = nav2d.planos
            if "Sagital" in p and "Coronal" in p and "Axial" in p:
                coord_nav.operador_projecao.atualizar_linhas(
                    p["Sagital"].GetOrigin()[0],
                    p["Coronal"].GetOrigin()[1],
                    p["Axial"].GetOrigin()[2],
                    p,
                )

        # Restaura HUD de metadados e visibilidade de overlays
        if snap.prop_dicom is not None:
            from exibicao.formatador_hud import formatar_texto_hud

            hud_txt = formatar_texto_hud(snap.prop_dicom)
            nav2d.atualizar_metadados_hud(hud_txt)
            if hasattr(coord_nav, "definir_hud_3d"):
                coord_nav.definir_hud_3d(hud_txt)
            elif hasattr(coord_nav, "navegador_3d") and coord_nav.navegador_3d:
                coord_nav.navegador_3d.atualizar_metadados_hud(hud_txt)
            if hasattr(nav2d, "definir_contexto_serie"):
                nav2d.definir_contexto_serie(snap.prop_dicom)

        self.aplicar_visibilidade_overlays(snap.overlays_visiveis)
        self.validar_cameras_visiveis(contexto="restaurar_layout", render=False)

        # Sincroniza scrollbars e foco inicial
        primeiro_visivel = None
        for nome_v, quad in visoes.items():
            if not quad.isHidden() and primeiro_visivel is None:
                primeiro_visivel = quad
            plano_v = nav2d.planos.get(nome_v)
            if plano_v is not None and hasattr(quad, "sincronizar_scrollbar"):
                quad.sincronizar_scrollbar(plano_v, snap.vtk_image)
            inter = getattr(quad, "interactor", None)
            if inter is not None and inter.GetRenderWindow():
                inter.GetRenderWindow().Render()

        if primeiro_visivel is not None:
            self.definir_quadrante_ativo(primeiro_visivel)
        ga = getattr(self.main_window, "gerenciador_atlas", None)
        if ga is not None and getattr(ga, "ativo", False):
            ga.on_volume_alterado()

    def alterar_layout_modo(self, tipo_layout: str) -> None:
        """
        Alterna entre Layout4Up e LayoutDinamico preservando integralmente
        volume, fatia, WW/WL, projeção e overlays.
        """
        snapshot = self.capturar_estado_visual()

        coord_exib = getattr(self.main_window, "coordenador_exibicao", None)
        if coord_exib is None:
            return

        layout_atual = getattr(coord_exib, "widget_layout_ativo", None)
        precisa_trocar_classe = (
            (tipo_layout in _MODOS_MPR and type(layout_atual).__name__ != "Layout4Up")
            or (tipo_layout in _MODOS_MULTITELAS)
        )

        # Se já estamos em Layout4Up e o alvo é um submodo MPR (1-up / 3-up / 4-up / 3d),
        # apenas reconfigura a grade sem destruir os contextos OpenGL nem perder o estado!
        if not precisa_trocar_classe and tipo_layout in _MODOS_MPR:
            modo_mpr = "3-up-1plus2" if tipo_layout in ("MPR", "Normal") else ("4-up" if tipo_layout == "4-Up" else tipo_layout)
            self.on_visualizacao_changed(modo_mpr)
            self.layout_modo_atual = modo_mpr
            return

        # Desativa filtros e interactors antigos de forma segura antes de trocar o widget
        coord_nav = getattr(self.main_window, "coordenador_navegacao", None)
        if coord_nav is not None and hasattr(coord_nav, "filtros_eventos"):
            for filtro in coord_nav.filtros_eventos.values():
                if filtro is not None:
                    filtro.ativo = False

        if layout_atual is not None and hasattr(layout_atual, "visoes"):
            for quad in layout_atual.visoes.values():
                try:
                    if hasattr(quad, "interactor") and quad.interactor:
                        quad.interactor.Disable()
                except Exception:
                    pass

        modo_destino = "3-up-1plus2" if tipo_layout in ("MPR", "Normal") else ("4-up" if tipo_layout == "4-Up" else tipo_layout)
        coord_exib.definir_layout(modo_destino)
        self.layout_modo_atual = modo_destino
        self.store.set_layout_mode(modo_destino)

        if snapshot.vtk_image is not None:
            self.restaurar_estado_visual(snapshot)
            self.store.set_status_message(f"Layout alterado para {modo_destino} (estado clínico preservado).")
        else:
            self.store.set_status_message(f"Layout alterado para: {modo_destino}")

    def on_visualizacao_changed(self, modo: str, *, render: bool = True) -> None:
        coord_exib = getattr(self.main_window, "coordenador_exibicao", None)
        if coord_exib is None:
            return
        layout_ativo = getattr(coord_exib, "widget_layout_ativo", None)

        # Se estava em LayoutDinamico e escolheu 1-up/3-up/4-up/3d, migra preservando estado
        if layout_ativo is None or not hasattr(layout_ativo, "aplicar_modo_visualizacao"):
            self.alterar_layout_modo(modo)
            return

        layout_ativo.aplicar_modo_visualizacao(modo)
        self.layout_modo_atual = modo
        self.store.set_layout_mode(modo)

        # Se o modo exibe o viewport 3D (4-up ou 3d), inicializa 3D sob demanda (Lazy OpenGL)
        coord_nav = getattr(self.main_window, "coordenador_navegacao", None)
        if modo in ("4-up", "3d") and coord_nav is not None and hasattr(coord_nav, "garantir_3d_inicializado"):
            coord_nav.garantir_3d_inicializado()

        self.validar_cameras_visiveis(contexto=f"layout_{modo}", render=False)
        primeiro_visivel = None
        if hasattr(layout_ativo, "visoes"):
            for quadrante in layout_ativo.visoes.values():
                if not quadrante.isHidden():
                    if primeiro_visivel is None:
                        primeiro_visivel = quadrante
                    if render:
                        inter = getattr(quadrante, "interactor", None)
                        if inter is not None and inter.GetRenderWindow():
                            try:
                                inter.GetRenderWindow().Render()
                            except Exception:
                                pass
        if render:
            QTimer.singleShot(0, lambda m=modo: self.validar_cameras_visiveis(contexto=f"layout_{m}_pos", render=True))
        if primeiro_visivel is not None and (
            getattr(self.main_window, "active_quadrante", None) is None
            or getattr(self.main_window.active_quadrante, "isHidden", lambda: True)()
        ):
            self.definir_quadrante_ativo(primeiro_visivel)

    def on_layout_selecionado(self, modo: str) -> None:
        if not hasattr(self.main_window, "coordenador_exibicao"):
            return
        self.main_window._layout_explicitamente_escolhido = True
        self.store.set_layout_mode(modo, explicit=True)
        self.alterar_layout_modo(modo)

    def alternar_maximizacao_ativo(self) -> bool:
        """Alterna maximização do viewport focado (atalho Space)."""
        quad = getattr(self.main_window, "active_quadrante", None)
        coord_exib = getattr(self.main_window, "coordenador_exibicao", None)
        layout_ativo = getattr(coord_exib, "widget_layout_ativo", None) if coord_exib else None
        if layout_ativo is None or not hasattr(layout_ativo, "alternar_maximizacao"):
            return False
        if quad is None and hasattr(layout_ativo, "visoes") and layout_ativo.visoes:
            quad = next((q for q in layout_ativo.visoes.values() if not q.isHidden()), None)
        if quad is None:
            return False
        layout_ativo.alternar_maximizacao(quad)
        self.validar_cameras_visiveis(contexto="maximizacao", render=False)
        for q in getattr(layout_ativo, "visoes", {}).values():
            inter = getattr(q, "interactor", None)
            if not q.isHidden() and inter is not None and inter.GetRenderWindow():
                inter.GetRenderWindow().Render()
        QTimer.singleShot(0, lambda: self.validar_cameras_visiveis(contexto="maximizacao_pos", render=True))
        return True

    def validar_cameras_visiveis(self, contexto: str = "layout", *, render: bool = True) -> List[str]:
        """Executa Camera Watchdog nos viewports visíveis e renderiza apenas os que foram corrigidos."""
        if getattr(self.main_window, "_fechando", False):
            return []
        coord_nav = getattr(self.main_window, "coordenador_navegacao", None)
        coord_exib = getattr(self.main_window, "coordenador_exibicao", None)
        layout_ativo = getattr(coord_exib, "widget_layout_ativo", None) if coord_exib else None
        visoes = getattr(layout_ativo, "visoes", {}) if layout_ativo else {}
        if coord_nav is None or not visoes:
            return []
        nav2d = getattr(coord_nav, "navegador_2d", None)
        nav3d = getattr(coord_nav, "navegador_3d", None)
        corrigidas: List[str] = []
        for nome_v, quad in visoes.items():
            try:
                if quad.isHidden():
                    continue
            except RuntimeError:
                continue
            mudou = False
            if nome_v == "3D":
                if nav3d is not None and hasattr(nav3d, "validar_e_corrigir_camera"):
                    mudou = bool(nav3d.validar_e_corrigir_camera(contexto=contexto))
            elif nav2d is not None and hasattr(nav2d, "validar_e_corrigir_camera"):
                mudou = bool(nav2d.validar_e_corrigir_camera(nome_v, contexto=contexto))
            if mudou:
                corrigidas.append(nome_v)
                if render:
                    inter = getattr(quad, "interactor", None)
                    if inter is not None and inter.GetRenderWindow():
                        try:
                            inter.GetRenderWindow().Render()
                        except Exception:
                            pass
        return corrigidas

    def aplicar_visibilidade_overlays(self, visivel: bool) -> None:
        """Exibe ou oculta todos os overlays clínicos 2D/3D (atalho O)."""
        self.main_window.overlays_visiveis = bool(visivel)
        self.store.set_overlays_visible(bool(visivel))
        coord_nav = getattr(self.main_window, "coordenador_navegacao", None)
        if coord_nav is not None:
            if hasattr(coord_nav, "navegador_2d") and hasattr(coord_nav.navegador_2d, "set_overlays_visiveis"):
                coord_nav.navegador_2d.set_overlays_visiveis(visivel)
            if hasattr(coord_nav, "navegador_3d") and hasattr(coord_nav.navegador_3d, "set_overlays_visiveis"):
                coord_nav.navegador_3d.set_overlays_visiveis(visivel)

        coord_exib = getattr(self.main_window, "coordenador_exibicao", None)
        layout_ativo = getattr(coord_exib, "widget_layout_ativo", None) if coord_exib else None
        for quad in getattr(layout_ativo, "visoes", {}).values():
            if hasattr(quad, "set_overlay_visivel"):
                quad.set_overlay_visivel(visivel)
            inter = getattr(quad, "interactor", None)
            if not quad.isHidden() and inter is not None and inter.GetRenderWindow():
                inter.GetRenderWindow().Render()

    def on_sync_scroll_toggled(self, checked: bool, *, render: bool = True) -> None:
        self.sincronizacao_ativa = bool(checked)
        self.store.set_sync_scroll(self.sincronizacao_ativa)
        coord_nav = getattr(self.main_window, "coordenador_navegacao", None)
        if coord_nav is not None and hasattr(coord_nav, "navegador_2d"):
            if hasattr(coord_nav.navegador_2d, "set_sync_indicador"):
                coord_nav.navegador_2d.set_sync_indicador(self.sincronizacao_ativa)
        if not render:
            return
        coord_exib = getattr(self.main_window, "coordenador_exibicao", None)
        layout_ativo = getattr(coord_exib, "widget_layout_ativo", None) if coord_exib else None
        for quad in getattr(layout_ativo, "visoes", {}).values():
            inter = getattr(quad, "interactor", None)
            if not quad.isHidden() and inter is not None and inter.GetRenderWindow():
                inter.GetRenderWindow().Render()

    def is_sincronizacao_ativa(self) -> bool:
        if getattr(self, "sincronizacao_ativa", False):
            return True
        for btn in self.main_window.findChildren(QAbstractButton):
            texto = btn.text() or ""
            nome_objeto = btn.objectName().lower() or ""
            if "🔗" in texto or "sync" in nome_objeto or "sinc" in nome_objeto:
                if btn.isCheckable() and btn.isChecked():
                    return True
        return False

    def sincronizar_rolagem_global(self, coordenador_origem: Any, nome_visao: str, delta_mm: float) -> None:
        from PyQt6.QtWidgets import QWidget

        widgets = self.main_window.findChildren(QWidget)
        for interactor in widgets:
            if hasattr(interactor, "GetRenderWindow") and hasattr(interactor, "filtro_dicom"):
                filtro = interactor.filtro_dicom
                if filtro and hasattr(filtro, "parent") and filtro.parent() == coordenador_origem:
                    continue
                try:
                    nav = filtro.navegador_2d if filtro else None
                    if nav:
                        plano_alvo = nav.planos.get(nome_visao)
                        if plano_alvo is None and len(nav.planos) > 0:
                            plano_alvo = next(iter(nav.planos.values()))
                        if plano_alvo is not None:
                            if hasattr(nav, "empurrar_plano_limitado"):
                                nav.empurrar_plano_limitado(plano_alvo, delta_mm, nav.volume_ativo)
                            else:
                                plano_alvo.Push(delta_mm)
                            for visao_nome, rnd in nav.renderers_2d.items():
                                if hasattr(self.main_window.coordenador_exibicao.widget_layout_ativo, "visoes"):
                                    if visao_nome in self.main_window.coordenador_exibicao.widget_layout_ativo.visoes:
                                        if rnd and rnd.GetRenderWindow():
                                            rnd.ResetCameraClippingRange()
                                            rnd.GetRenderWindow().Render()
                except Exception as exc:
                    logger.warning("Falha ao sincronizar tela espelho: %s", exc)
