# -*- coding: utf-8 -*-
"""
Controlador lazy do **Modo Atlas Educativo e Territórios Arteriais** (`controladores/gerenciador_atlas.py`).

Garante zero impacto no startup e em exames normais:
- `AtlasEngine` e `AtlasOverlayRenderer` só são instanciados quando o usuário ativa o modo Atlas.
- Orquestra troca de camadas (`neuro_penfield`, `aspects`, `arterial`), opacidade,
  ajuste fino AP/SI, cliques no 2D/3D, sincronização com a barra lateral direita e foco MPR.
"""
from __future__ import annotations

import logging
from typing import Any, Optional

from PyQt6.QtCore import QObject

from core.atlas_catalog import LAYER_NEURO_PENFIELD, get_structure_info
from core.protocols import ViewerShellProtocol

logger = logging.getLogger(__name__)


class GerenciadorAtlas(QObject):
    """Orquestra o Atlas Educativo sob demanda entre `MainWindow`, VTK overlay e barra lateral direita."""

    def __init__(self, main_window: ViewerShellProtocol) -> None:
        super().__init__(main_window if isinstance(main_window, QObject) else None)
        self.main_window: Any = main_window
        self._ativo: bool = False
        self._layer_id: str = LAYER_NEURO_PENFIELD
        self._opacity: float = 0.42
        self._selected_label: Optional[int] = None
        self._engine: Any = None
        self._overlay: Any = None

    @property
    def ativo(self) -> bool:
        return self._ativo

    @property
    def layer_id(self) -> str:
        return self._layer_id

    def _garantir_motor(self) -> Any:
        if self._engine is None:
            from core.atlas_engine import AtlasEngine

            self._engine = AtlasEngine()
        if self._overlay is None:
            from navegacao.atlas_overlay import AtlasOverlayRenderer

            self._overlay = AtlasOverlayRenderer()
        return self._engine

    def _renderizar_visiveis(self) -> None:
        coord_exib = getattr(self.main_window, "coordenador_exibicao", None)
        layout_ativo = getattr(coord_exib, "widget_layout_ativo", None) if coord_exib else None
        for quad in getattr(layout_ativo, "visoes", {}).values():
            if hasattr(quad, "isHidden") and quad.isHidden():
                continue
            inter = getattr(quad, "interactor", None)
            if inter is not None and inter.GetRenderWindow():
                try:
                    inter.GetRenderWindow().Render()
                except Exception:
                    pass

    def _sincronizar_volume_ativo(self) -> None:
        eng = self._garantir_motor()
        vtk_img = getattr(self.main_window, "vtk_image_ativa", None)
        np_view = getattr(self.main_window, "_np_view_ref", None)
        prop = getattr(self.main_window, "_prop_dicom_ref", None) or {}
        if vtk_img is not None and hasattr(vtk_img, "GetBounds"):
            b = vtk_img.GetBounds()
            bounds_t = (float(b[0]), float(b[1]), float(b[2]), float(b[3]), float(b[4]), float(b[5]))
            origin_t = None
            spacing_t = None
            dir_t = None
            if hasattr(vtk_img, "GetOrigin") and hasattr(vtk_img, "GetSpacing"):
                o = vtk_img.GetOrigin()
                s = vtk_img.GetSpacing()
                origin_t = (float(o[0]), float(o[1]), float(o[2]))
                spacing_t = (float(s[0]), float(s[1]), float(s[2]))
            if hasattr(vtk_img, "GetDirectionMatrix"):
                dm = vtk_img.GetDirectionMatrix()
                if dm is not None:
                    dir_t = tuple(float(dm.GetElement(r, c)) for r in range(3) for c in range(3))
            mod = str(prop.get("Modality", "CT") or "CT")
            eng.registrar_volume(
                np_view,
                bounds_t,
                modality=mod,
                origin_ras=origin_t,
                spacing=spacing_t,
                direction_vtk=dir_t,
            )
        self._atualizar_overlay_completo()

    def _atualizar_overlay_completo(self) -> None:
        if not self._ativo or self._engine is None or self._overlay is None:
            return
        mask = self._engine.obter_mascara_camada(self._layer_id)
        self._overlay.atualizar_dados(
            mask,
            self._engine.registration,
            self._layer_id,
            opacity=self._opacity,
            selected_label=self._selected_label,
        )
        coord_nav = getattr(self.main_window, "coordenador_navegacao", None)
        if coord_nav is not None:
            if hasattr(coord_nav, "navegador_2d"):
                self._overlay.instalar_em_navegador_2d(coord_nav.navegador_2d)
            if hasattr(coord_nav, "navegador_3d") and coord_nav.navegador_3d.is_configurado():
                self._overlay.instalar_em_navegador_3d(coord_nav.navegador_3d)
        self._renderizar_visiveis()

    def alternar_modo_atlas(self, ativar: bool) -> None:
        novo_estado = bool(ativar)
        if novo_estado == self._ativo:
            if novo_estado and getattr(self.main_window, "dock_atlas", None) is not None:
                self.main_window.dock_atlas.show()
                self.main_window.dock_atlas.raise_()
            return

        self._ativo = novo_estado
        btn = getattr(self.main_window, "btn_atlas", None)
        if btn is not None and hasattr(btn, "setChecked") and btn.isChecked() != novo_estado:
            btn.blockSignals(True)
            btn.setChecked(novo_estado)
            btn.blockSignals(False)

        dock = getattr(self.main_window, "dock_atlas", None)
        if novo_estado:
            self._selected_label = None
            self._sincronizar_volume_ativo()
            if dock is not None:
                dock.show()
                dock.raise_()
            sidebar = getattr(self.main_window, "atlas_sidebar", None)
            if sidebar is not None:
                sidebar.definir_camada_ativa(self._layer_id, emitir=False)
                sidebar.limpar_selecao()
            if hasattr(self.main_window, "store"):
                self.main_window.store.set_status_message("🧠 Atlas Educativo ativado — clique em qualquer estrutura no 2D/3D.")
        else:
            self._selected_label = None
            if self._overlay is not None:
                self._overlay.desinstalar()
            if dock is not None:
                dock.hide()
            self._renderizar_visiveis()
            if hasattr(self.main_window, "store"):
                self.main_window.store.set_status_message("Atlas Educativo desativado.")

    def on_volume_alterado(self) -> None:
        """Realinha o Atlas automaticamente quando o usuário troca de série com o modo ativo."""
        if not self._ativo:
            return
        self._selected_label = None
        self._sincronizar_volume_ativo()
        sidebar = getattr(self.main_window, "atlas_sidebar", None)
        if sidebar is not None:
            sidebar.limpar_selecao()

    def on_3d_ativado(self) -> None:
        if not self._ativo or self._overlay is None:
            return
        coord_nav = getattr(self.main_window, "coordenador_navegacao", None)
        if coord_nav is not None and hasattr(coord_nav, "navegador_3d"):
            self._overlay.instalar_em_navegador_3d(coord_nav.navegador_3d)
            self._renderizar_visiveis()

    def definir_camada(self, layer_id: str) -> None:
        self._layer_id = layer_id
        self._selected_label = None
        if self._ativo:
            self._atualizar_overlay_completo()
        sidebar = getattr(self.main_window, "atlas_sidebar", None)
        if sidebar is not None:
            sidebar.limpar_selecao()

    def definir_opacidade(self, opacity: float) -> None:
        self._opacity = max(0.0, min(0.90, float(opacity)))
        if self._ativo and self._overlay is not None:
            self._overlay.atualizar_aparencia(opacity=self._opacity)
            self._renderizar_visiveis()

    def ajustar_offsets(self, offset_ap_mm: float, offset_si_mm: float) -> None:
        if not self._ativo or self._engine is None:
            return
        self._engine.ajustar_offsets(offset_ap_mm=offset_ap_mm, offset_si_mm=offset_si_mm)
        self._atualizar_overlay_completo()

    def realinhar_automaticamente(self) -> None:
        if not self._ativo:
            return
        self._sincronizar_volume_ativo()

    def on_clique_mundo(self, wx: float, wy: float, wz: float, visao: str = "Axial") -> bool:
        """Consulta a estrutura sob o clique 2D/3D, destaca no overlay e atualiza a barra direita."""
        if not self._ativo:
            return False
        eng = self._garantir_motor()
        hit = eng.consultar_ponto_mundo((wx, wy, wz), layer_id=self._layer_id)
        sidebar = getattr(self.main_window, "atlas_sidebar", None)
        dock = getattr(self.main_window, "dock_atlas", None)

        if hit is None:
            self._selected_label = None
            if self._overlay is not None:
                self._overlay.atualizar_aparencia(selected_label=None, atualizar_selecao=True)
                self._renderizar_visiveis()
            if sidebar is not None:
                sidebar.limpar_selecao("Ponto clicado fora das regiões mapeadas nesta camada. Tente outra região ou ajuste AP/SI.")
            return False

        self._selected_label = hit.structure.label_id
        if self._overlay is not None:
            self._overlay.atualizar_aparencia(selected_label=self._selected_label, atualizar_selecao=True)
            self._renderizar_visiveis()
        if dock is not None:
            dock.show()
            dock.raise_()
        if sidebar is not None:
            sidebar.exibir_hit(hit)
        logger.debug(
            "Atlas hit [%s/%s]: %s (%s) via %s",
            self._layer_id, hit.structure.code, hit.structure.name, hit.hemisphere, visao,
        )
        return True

    def on_estrutura_selecionada_painel(self, layer_id: str, label_id: int) -> None:
        """Ao clicar numa estrutura no índice lateral, destaca-a e centraliza os cortes MPR nela."""
        info = get_structure_info(layer_id, label_id)
        if info is None:
            return
        self._layer_id = layer_id
        self._selected_label = label_id
        sidebar = getattr(self.main_window, "atlas_sidebar", None)
        if sidebar is not None:
            hemi = "Linha Média" if not info.bilateral else "Hemisfério Esquerdo"
            sidebar.exibir_estrutura(info, hemisphere=hemi)
        if not self._ativo:
            return
        if self._overlay is not None:
            self._overlay.atualizar_aparencia(selected_label=label_id, atualizar_selecao=True)
        eng = self._garantir_motor()
        centro = eng.obter_centro_mundo_estrutura(layer_id, label_id, hemisphere_sign=-1.0)
        coord_nav = getattr(self.main_window, "coordenador_navegacao", None)
        if centro is not None and coord_nav is not None and hasattr(coord_nav, "navegador_2d"):
            nav2d = coord_nav.navegador_2d
            planos = getattr(nav2d, "planos", {})
            for nome_p in ("Axial", "Coronal", "Sagital"):
                if nome_p in planos:
                    planos[nome_p].SetOrigin(centro[0], centro[1], centro[2])
            if hasattr(nav2d, "atualizar_todos_overlays"):
                nav2d.atualizar_todos_overlays()
            if getattr(coord_nav, "operador_crosshair", None) and planos:
                try:
                    coord_nav.operador_crosshair.atualizar_posicao(list(centro), planos)
                except Exception:
                    pass
        self._renderizar_visiveis()
