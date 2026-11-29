# -*- coding: utf-8 -*-
"""
Controlador lazy do **Modo Atlas Educativo e Territórios Arteriais** (`controladores/gerenciador_atlas.py`).

Garante zero impacto no startup e em exames normais:
- `AtlasEngine`, `AtlasOverlayRenderer` e `processamento_imagem.registro_atlas` só são
  importados/instanciados quando o usuário ativa o modo Atlas.
- Orquestra modo `Preenchido`/`Contorno`, `Isolar selecionada`, piscar rápido (Olho/`A`/`Espaço`)
  e prática interativa do escore ASPECTS (`AtlasAspectsCoordinator`).
"""
from __future__ import annotations

import logging
from typing import Any, Optional

from PyQt6.QtCore import QObject

from controladores.atlas_controller_helpers import (
    ALIGNMENT_MODE_ANATOMICAL,
    ALIGNMENT_MODE_ELASTIC,
    ALIGNMENT_MODE_FAST,
    MODO_TITULO,
    AtlasAspectsCoordinator,
    atualizar_hover_sidebar,
    atualizar_status_sidebar,
    extrair_contexto_volume,
    focar_planos_no_centro,
    garantir_motor_atlas,
    iniciar_registro_anatomico_async,
    obter_normal_plano_visao,
    renderizar_visiveis,
)
from core.atlas_catalog import (
    DISPLAY_MODE_CONTOUR,
    DISPLAY_MODE_FILLED,
    LAYER_ASPECTS,
    LAYER_NEURO_PENFIELD,
    get_structure_info,
)
from core.protocols import ViewerShellProtocol
from core.task_runner import TaskHandle, TaskRunner

logger = logging.getLogger(__name__)


class GerenciadorAtlas(QObject):
    """Orquestra o Atlas Educativo sob demanda entre `MainWindow`, registro SimpleITK e overlay VTK."""

    def __init__(self, main_window: ViewerShellProtocol) -> None:
        super().__init__(main_window if isinstance(main_window, QObject) else None)
        self.main_window: Any = main_window
        self.ativo: bool = False
        self.layer_id: str = LAYER_NEURO_PENFIELD
        self.alignment_mode: str = ALIGNMENT_MODE_ANATOMICAL
        self.display_mode: str = DISPLAY_MODE_FILLED
        self.isolate_selected: bool = False
        self.overlay_visivel: bool = True
        self._piscar_oculto: bool = False
        self._opacity: float = 0.42
        self._selected_label: Optional[int] = None
        self._engine: Any = None
        self._overlay: Any = None
        self._reg_cache: Any = None
        self._reg_handle: Optional[TaskHandle] = None
        self._reg_generation: int = 0
        self._local_runner: Optional[TaskRunner] = None
        self._active_series_key: str = ""
        self._ultimo_hover_txt: str = ""
        self.aspects = AtlasAspectsCoordinator(self)

    def _sincronizar_volume_ativo(self, *, force_recompute: bool = False) -> None:
        eng = garantir_motor_atlas(self)
        self.cancelar_registro(silencioso=True)
        series_key, np_view, geom, bounds_t, modality, origin_t, spacing_t, dir_t = extrair_contexto_volume(self.main_window)
        self._active_series_key = series_key

        if bounds_t is not None:
            eng.registrar_volume(
                np_view, bounds_t, modality=modality,
                origin_ras=origin_t, spacing=spacing_t, direction_vtk=dir_t,
            )

        if self.alignment_mode == ALIGNMENT_MODE_FAST:
            eng.definir_registro_anatomico(None)
            atualizar_status_sidebar(self.main_window, "Aproximação rápida ativa (caixa craniana)")
            self._atualizar_overlay_completo()
            return

        if np_view is None or geom is None or getattr(np_view, "ndim", 0) != 3:
            eng.definir_registro_anatomico(None)
            atualizar_status_sidebar(self.main_window, "Aguardando volume 3D para registro anatômico")
            self._atualizar_overlay_completo()
            return

        cache_key = (series_key, self.alignment_mode) if series_key else ""
        if force_recompute and cache_key:
            self._reg_cache.invalidate(cache_key)

        cached = self._reg_cache.get(cache_key) if cache_key else None
        if cached is not None:
            eng.definir_registro_anatomico(cached)
            modo_lbl = MODO_TITULO.get(self.alignment_mode, "Rígido + Afim")
            atualizar_status_sidebar(self.main_window, f"Alinhado: {modo_lbl} (cache · {cached.elapsed_ms / 1000.0:.1f} s)")
            self._atualizar_overlay_completo()
            return

        self._atualizar_overlay_completo()
        self._reg_handle = iniciar_registro_anatomico_async(
            self, series_key, self.alignment_mode, np_view, geom, modality, self._atualizar_overlay_completo,
        )

    def _atualizar_overlay_completo(self) -> None:
        if not self.ativo or self._engine is None or self._overlay is None:
            return
        hemi_filter = self.aspects.hemisferio_overlay_ativo()
        mask, pat_geom, manual_off = self._engine.obter_mascara_e_geometria_overlay(
            self.layer_id, hemisphere_filter=hemi_filter,
        )
        self._overlay.atualizar_dados(
            mask,
            self._engine.registration,
            self.layer_id,
            opacity=self._opacity,
            selected_label=self._selected_label,
            patient_geometry=pat_geom,
            manual_offsets_ras=manual_off,
            display_mode=self.display_mode,
            isolate_selected=self.isolate_selected,
            highlighted_labels=self.aspects.labels_destacados_ativos(),
        )
        self._overlay.definir_visibilidade(self.overlay_visivel and not self._piscar_oculto)
        coord_nav = getattr(self.main_window, "coordenador_navegacao", None)
        if coord_nav is not None:
            if hasattr(coord_nav, "navegador_2d"):
                self._overlay.instalar_em_navegador_2d(coord_nav.navegador_2d)
            if hasattr(coord_nav, "navegador_3d") and coord_nav.navegador_3d.is_configurado():
                self._overlay.instalar_em_navegador_3d(coord_nav.navegador_3d)
        renderizar_visiveis(self.main_window)

    def alternar_modo_atlas(self, ativar: bool) -> None:
        novo_estado = bool(ativar)
        if novo_estado == self.ativo:
            dock = getattr(self.main_window, "dock_atlas", None)
            if novo_estado and dock is not None:
                dock.show()
                dock.raise_()
            return
        self.ativo, self._ultimo_hover_txt = novo_estado, ""
        self._piscar_oculto = False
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
                sidebar.definir_camada_ativa(self.layer_id, emitir=False)
                if hasattr(sidebar, "definir_modo_alinhamento"):
                    sidebar.definir_modo_alinhamento(self.alignment_mode, emitir=False)
                if hasattr(sidebar, "definir_visibilidade_overlay_ui"):
                    sidebar.definir_visibilidade_overlay_ui(self.overlay_visivel)
                sidebar.limpar_selecao()
            self.aspects.sincronizar_sidebar()
            if hasattr(self.main_window, "store"):
                self.main_window.store.set_status_message("🧠 Atlas Educativo ativado — clique em qualquer estrutura no 2D/3D.")
        else:
            self._selected_label = None
            self.cancelar_registro(silencioso=True)
            if self._overlay is not None:
                self._overlay.desinstalar()
            if dock is not None:
                dock.hide()
            renderizar_visiveis(self.main_window)
            if hasattr(self.main_window, "store"):
                self.main_window.store.set_status_message("Atlas Educativo desativado.")

    def definir_modo_alinhamento(self, modo: str) -> None:
        novo = modo if modo in (ALIGNMENT_MODE_ELASTIC, ALIGNMENT_MODE_FAST) else ALIGNMENT_MODE_ANATOMICAL
        if novo == self.alignment_mode:
            return
        self.alignment_mode = novo
        sidebar = getattr(self.main_window, "atlas_sidebar", None)
        if sidebar is not None and hasattr(sidebar, "definir_modo_alinhamento"):
            sidebar.definir_modo_alinhamento(novo, emitir=False)
        if self.ativo:
            self._sincronizar_volume_ativo()

    def cancelar_registro(self, *, silencioso: bool = False) -> None:
        self._reg_generation += 1
        if self._reg_handle is not None:
            self._reg_handle.cancel()
            self._reg_handle = None
        if not silencioso:
            atualizar_status_sidebar(self.main_window, "Registro cancelado — usando aproximação rápida")

    def on_volume_alterado(self) -> None:
        if not self.ativo:
            return
        self._selected_label = None
        self._sincronizar_volume_ativo()
        sidebar = getattr(self.main_window, "atlas_sidebar", None)
        if sidebar is not None:
            sidebar.limpar_selecao()

    def on_3d_ativado(self) -> None:
        if not self.ativo or self._overlay is None:
            return
        coord_nav = getattr(self.main_window, "coordenador_navegacao", None)
        if coord_nav is not None and hasattr(coord_nav, "navegador_3d"):
            self._overlay.instalar_em_navegador_3d(coord_nav.navegador_3d)
            renderizar_visiveis(self.main_window)

    def definir_camada(self, layer_id: str) -> None:
        self.layer_id = layer_id
        self._selected_label = None
        self.aspects.sincronizar_sidebar()
        if self.ativo:
            self._atualizar_overlay_completo()
        sidebar = getattr(self.main_window, "atlas_sidebar", None)
        if sidebar is not None:
            sidebar.limpar_selecao()

    def definir_opacidade(self, opacity: float) -> None:
        self._opacity = max(0.0, min(0.90, float(opacity)))
        if self.ativo and self._overlay is not None:
            self._overlay.atualizar_aparencia(opacity=self._opacity)
            renderizar_visiveis(self.main_window)

    def definir_modo_exibicao(self, modo: str) -> None:
        novo = DISPLAY_MODE_CONTOUR if modo == DISPLAY_MODE_CONTOUR else DISPLAY_MODE_FILLED
        if novo == self.display_mode:
            return
        self.display_mode = novo
        sidebar = getattr(self.main_window, "atlas_sidebar", None)
        if sidebar is not None and hasattr(sidebar, "controls_panel"):
            sidebar.controls_panel.definir_modo_exibicao(novo, emitir=False)
        if self.ativo and self._overlay is not None:
            self._overlay.atualizar_aparencia(display_mode=novo)
            renderizar_visiveis(self.main_window)

    def definir_isolar_selecionada(self, isolar: bool) -> None:
        novo = bool(isolar)
        if novo == self.isolate_selected:
            return
        self.isolate_selected = novo
        if self.ativo and self._overlay is not None:
            self._overlay.atualizar_aparencia(isolate_selected=novo)
            renderizar_visiveis(self.main_window)

    def definir_visibilidade_overlay(self, visivel: Optional[bool] = None) -> None:
        """Alterna/define visibilidade do overlay sem perder registro, offsets nem seleção."""
        novo = (not self.overlay_visivel) if visivel is None else bool(visivel)
        self.overlay_visivel = novo
        sidebar = getattr(self.main_window, "atlas_sidebar", None)
        if sidebar is not None and hasattr(sidebar, "definir_visibilidade_overlay_ui"):
            sidebar.definir_visibilidade_overlay_ui(novo)
        if self.ativo and self._overlay is not None:
            self._overlay.definir_visibilidade(self.overlay_visivel and not self._piscar_oculto)
            renderizar_visiveis(self.main_window)

    def definir_piscar_temporario(self, ocultar: bool) -> None:
        """Oculta temporariamente enquanto `Espaço` é mantido pressionado, restaurando ao soltar."""
        self._piscar_oculto = bool(ocultar)
        if self.ativo and self._overlay is not None:
            self._overlay.definir_visibilidade(self.overlay_visivel and not self._piscar_oculto)
            renderizar_visiveis(self.main_window)

    def ajustar_offsets(self, offset_ap_mm: float, offset_si_mm: float, offset_rl_mm: float = 0.0) -> None:
        if not self.ativo or self._engine is None:
            return
        self._engine.ajustar_offsets(offset_ap_mm=offset_ap_mm, offset_si_mm=offset_si_mm, offset_rl_mm=offset_rl_mm)
        if self._engine.anatomical_registration is not None and self._overlay is not None:
            if self._overlay.atualizar_deslocamento_manual(offset_rl_mm, offset_ap_mm, offset_si_mm):
                renderizar_visiveis(self.main_window)
                return
        self._atualizar_overlay_completo()

    def realinhar_automaticamente(self) -> None:
        if self.ativo:
            self._sincronizar_volume_ativo(force_recompute=True)

    def on_hover_mundo(
        self, wx: Optional[float], wy: Optional[float] = None, wz: Optional[float] = None, visao: str = "Axial"
    ) -> Optional[str]:
        if not self.ativo or self._engine is None:
            return None
        txt = ""
        if wx is not None and wy is not None and wz is not None:
            normal = obter_normal_plano_visao(self.main_window, visao)
            hit = self._engine.consultar_ponto_mundo((wx, wy, wz), layer_id=self.layer_id, plane_normal=normal)
            if hit is not None:
                txt = f"[{hit.structure.code}] {hit.structure.name} · {hit.hemisphere}"
        if txt != self._ultimo_hover_txt:
            self._ultimo_hover_txt = txt
            atualizar_hover_sidebar(self.main_window, txt)
        return txt or None

    def on_clique_mundo(self, wx: float, wy: float, wz: float, visao: str = "Axial") -> bool:
        if not self.ativo:
            return False
        eng = garantir_motor_atlas(self)
        normal = obter_normal_plano_visao(self.main_window, visao)
        hit = eng.consultar_ponto_mundo((wx, wy, wz), layer_id=self.layer_id, plane_normal=normal)
        sidebar = getattr(self.main_window, "atlas_sidebar", None)
        dock = getattr(self.main_window, "dock_atlas", None)
        if hit is None:
            self._selected_label = None
            if self._overlay is not None:
                self._overlay.atualizar_aparencia(
                    selected_label=None,
                    atualizar_selecao=True,
                    highlighted_labels=self.aspects.labels_destacados_ativos(),
                )
                renderizar_visiveis(self.main_window)
            if sidebar is not None:
                sidebar.limpar_selecao("Ponto clicado fora das regiões mapeadas nesta camada. Tente outra região ou ajuste AP/SI/RL.")
            return False
        self._selected_label = hit.structure.label_id
        if self.layer_id == LAYER_ASPECTS:
            self.aspects.tratar_clique_hit(hit)
        elif self._overlay is not None:
            self._overlay.atualizar_aparencia(selected_label=self._selected_label, atualizar_selecao=True)
            renderizar_visiveis(self.main_window)
        if dock is not None:
            dock.show()
            dock.raise_()
        if sidebar is not None:
            sidebar.exibir_hit(hit)
        logger.debug("Atlas hit [%s/%s]: %s (%s) via %s", self.layer_id, hit.structure.code, hit.structure.name, hit.hemisphere, visao)
        return True

    def on_estrutura_selecionada_painel(self, layer_id: str, label_id: int) -> None:
        info = get_structure_info(layer_id, label_id)
        if info is None:
            return
        self.layer_id, self._selected_label = layer_id, label_id
        sidebar = getattr(self.main_window, "atlas_sidebar", None)
        hemi_sign = self.aspects.state.hemisphere_sign if layer_id == LAYER_ASPECTS else -1.0
        hemi_lbl = "Linha Média" if not info.bilateral else (self.aspects.state.hemisphere_label if layer_id == LAYER_ASPECTS else "Hemisfério Esquerdo")
        if sidebar is not None:
            sidebar.exibir_estrutura(info, hemisphere=hemi_lbl)
        if not self.ativo:
            return
        if self._overlay is not None:
            self._overlay.atualizar_aparencia(
                selected_label=label_id,
                atualizar_selecao=True,
                highlighted_labels=self.aspects.labels_destacados_ativos(),
            )
        eng = garantir_motor_atlas(self)
        centro = eng.obter_centro_mundo_estrutura(layer_id, label_id, hemisphere_sign=hemi_sign)
        focar_planos_no_centro(self.main_window, centro)
        renderizar_visiveis(self.main_window)
