# -*- coding: utf-8 -*-
"""
Helpers e coordenador ASPECTS para `GerenciadorAtlas` (`controladores/atlas_controller_helpers.py`).
Mantém `gerenciador_atlas.py` enxuto (<= 450 linhas e <= 20 métodos).
"""
from __future__ import annotations

import logging
from typing import Any, Callable, FrozenSet, Optional, Tuple

from core.aspects_score import ASPECTS_CODE_TO_LABEL_ID, AspectsScoreState
from core.atlas_catalog import LAYER_ASPECTS, get_structure_info
from core.task_runner import TaskContext, TaskHandle, TaskRunner
from core.volume_bridge import VolumeGeometry

logger = logging.getLogger(__name__)

ALIGNMENT_MODE_ELASTIC = "elastic"
ALIGNMENT_MODE_ANATOMICAL = "anatomical"
ALIGNMENT_MODE_FAST = "fast"

MODO_TITULO: dict[str, str] = {
    ALIGNMENT_MODE_ELASTIC: "Elástico B-Spline",
    ALIGNMENT_MODE_ANATOMICAL: "Rígido + Afim",
}


def renderizar_visiveis(main_window: Any) -> None:
    coord_exib = getattr(main_window, "coordenador_exibicao", None)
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


def obter_normal_plano_visao(main_window: Any, visao: str) -> Optional[Tuple[float, float, float]]:
    """Retorna o vetor normal do plano da fatia exibida (Axial/Coronal/Sagital) para fallback no plano."""
    coord_nav = getattr(main_window, "coordenador_navegacao", None)
    nav2d = getattr(coord_nav, "navegador_2d", None) if coord_nav is not None else None
    planos = getattr(nav2d, "planos", None) if nav2d is not None else None
    if isinstance(planos, dict):
        plano = planos.get(visao)
        if plano is not None and hasattr(plano, "GetNormal"):
            n = plano.GetNormal()
            return (float(n[0]), float(n[1]), float(n[2]))
    if visao == "Axial":
        return (0.0, 0.0, 1.0)
    if visao == "Coronal":
        return (0.0, 1.0, 0.0)
    if visao == "Sagital":
        return (1.0, 0.0, 0.0)
    return None


def atualizar_hover_sidebar(main_window: Any, texto: str) -> None:
    sidebar = getattr(main_window, "atlas_sidebar", None)
    if sidebar is not None and hasattr(sidebar, "atualizar_hover_cursor"):
        sidebar.atualizar_hover_cursor(texto)


def atualizar_status_sidebar(
    main_window: Any, mensagem: str, *, em_andamento: bool = False, progresso: int = 0
) -> None:
    sidebar = getattr(main_window, "atlas_sidebar", None)
    if sidebar is not None and hasattr(sidebar, "atualizar_status_registro"):
        sidebar.atualizar_status_registro(mensagem, em_andamento=em_andamento, progresso=progresso)


def extrair_contexto_volume(
    main_window: Any,
) -> Tuple[
    str, Any, Optional[VolumeGeometry], Optional[Tuple[float, float, float, float, float, float]],
    str, Optional[Tuple[float, float, float]], Optional[Tuple[float, float, float]], Optional[Tuple[float, ...]],
]:
    vtk_img = getattr(main_window, "vtk_image_ativa", None)
    np_view = getattr(main_window, "_np_view_ref", None)
    prop = getattr(main_window, "_prop_dicom_ref", None) or {}
    modality = str(prop.get("Modality", "CT") or "CT").strip().upper()
    if vtk_img is None or not hasattr(vtk_img, "GetBounds"):
        return ("", np_view, None, None, modality, None, None, None)

    b = vtk_img.GetBounds()
    bounds_t = (float(b[0]), float(b[1]), float(b[2]), float(b[3]), float(b[4]), float(b[5]))
    origin_t: Optional[Tuple[float, float, float]] = None
    spacing_t: Optional[Tuple[float, float, float]] = None
    dir_t: Optional[Tuple[float, ...]] = None
    if hasattr(vtk_img, "GetOrigin") and hasattr(vtk_img, "GetSpacing"):
        o, s = vtk_img.GetOrigin(), vtk_img.GetSpacing()
        origin_t = (float(o[0]), float(o[1]), float(o[2]))
        spacing_t = (float(s[0]), float(s[1]), float(s[2]))
    if hasattr(vtk_img, "GetDirectionMatrix"):
        dm = vtk_img.GetDirectionMatrix()
        if dm is not None:
            dir_t = tuple(float(dm.GetElement(r, c)) for r in range(3) for c in range(3))

    bundle = getattr(vtk_img, "_volume_bundle", None)
    if np_view is None and bundle is not None:
        np_view = getattr(bundle, "np_array", None)
    if np_view is None:
        np_view = getattr(vtk_img, "_np_ref", None)

    geom: Optional[VolumeGeometry] = getattr(bundle, "geometry", None) if bundle is not None else None
    if geom is None and origin_t is not None and spacing_t is not None:
        if dir_t is not None and len(dir_t) == 9:
            dir_lps = tuple(-val if idx < 6 else val for idx, val in enumerate(dir_t))
        else:
            dir_lps = (1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0)
        geom = VolumeGeometry.from_vtk_origin(spacing=spacing_t, origin_vtk=origin_t, direction_lps=dir_lps)

    b_key = getattr(bundle, "series_key", None) if bundle is not None else None
    suid_attr = getattr(vtk_img, "SeriesInstanceUID", None)
    series_key = str(b_key or suid_attr or f"vol_{id(vtk_img)}")
    return (series_key, np_view, geom, bounds_t, modality, origin_t, spacing_t, dir_t)


def focar_planos_no_centro(main_window: Any, centro: Optional[Tuple[float, float, float]]) -> None:
    coord_nav = getattr(main_window, "coordenador_navegacao", None)
    if centro is None or coord_nav is None or not hasattr(coord_nav, "navegador_2d"):
        return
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


def garantir_motor_atlas(ga: Any) -> Any:
    if ga._engine is None:
        from core.atlas_engine import AtlasEngine

        ga._engine = AtlasEngine()
    if ga._overlay is None:
        from navegacao.atlas_overlay import AtlasOverlayRenderer

        ga._overlay = AtlasOverlayRenderer()
    if ga._reg_cache is None:
        from processamento_imagem.registro_atlas import AtlasRegistrationCache

        ga._reg_cache = AtlasRegistrationCache(max_entries=4)
    return ga._engine


def iniciar_registro_anatomico_async(
    ga: Any, series_key: str, mode: str, np_view: Any, geom: VolumeGeometry, modality: str,
    on_complete_overlay: Callable[[], None],
) -> TaskHandle:
    ga._reg_generation += 1
    gen = ga._reg_generation
    runner = getattr(ga.main_window, "task_runner", None)
    if runner is None:
        if ga._local_runner is None:
            ga._local_runner = TaskRunner(ga)
        runner = ga._local_runner

    usar_elastico = mode == ALIGNMENT_MODE_ELASTIC
    modo_lbl = MODO_TITULO.get(mode, "Rígido + Afim")
    atualizar_status_sidebar(ga.main_window, f"Registrando ({modo_lbl})...", em_andamento=True, progresso=5)

    def _worker(ctx: TaskContext) -> Any:
        from processamento_imagem.registro_atlas import registrar_atlas_rigido_afim

        def _report(cur: int, tot: int, msg: str) -> None:
            ctx.report_progress(cur, tot, msg)

        return registrar_atlas_rigido_afim(
            np_view, geom, modality=modality, include_bspline=usar_elastico, token=ctx.token, progress_cb=_report,
        )

    def _on_progress(cur: int, _tot: int, msg: str) -> None:
        if gen == ga._reg_generation and ga.ativo:
            atualizar_status_sidebar(ga.main_window, msg or f"Registrando ({modo_lbl})...", em_andamento=True, progresso=cur)

    def _on_finished(res: Any) -> None:
        if gen != ga._reg_generation:
            return
        ga._reg_handle = None
        if series_key and ga._reg_cache is not None:
            ga._reg_cache.put((series_key, mode), res)
        if not ga.ativo or ga.alignment_mode != mode or ga._engine is None:
            return
        ga._engine.definir_registro_anatomico(res)
        etapas = "Elástico B-Spline" if getattr(res, "used_bspline", False) else ("Rígido + Afim" if getattr(res, "used_affine", True) else "Rígido")
        atualizar_status_sidebar(ga.main_window, f"Alinhado: {etapas} ({res.elapsed_ms / 1000.0:.1f} s)")
        on_complete_overlay()

    def _on_cancelled() -> None:
        if gen != ga._reg_generation:
            return
        ga._reg_handle = None
        atualizar_status_sidebar(ga.main_window, "Registro cancelado — usando aproximação rápida")

    def _on_error(msg: str) -> None:
        if gen != ga._reg_generation:
            return
        ga._reg_handle = None
        logger.warning("Registro anatômico do Atlas falhou (%s); mantendo aproximação rápida.", msg)
        atualizar_status_sidebar(ga.main_window, "Fallback: aproximação rápida (registro indisponível)")

    handle: TaskHandle = runner.submit(
        _worker, name="atlas_rigid_affine",
        on_progress=_on_progress, on_finished=_on_finished,
        on_error=_on_error, on_cancelled=_on_cancelled,
    )
    return handle


class AtlasAspectsCoordinator:
    """Sincroniza o estado interativo do ASPECTS com o painel e o overlay VTK."""

    def __init__(self, ga: Any) -> None:
        self._ga = ga
        self.state = AspectsScoreState()

    def sincronizar_sidebar(self) -> None:
        sidebar = getattr(self._ga.main_window, "atlas_sidebar", None)
        if sidebar is not None and hasattr(sidebar, "aspects_panel"):
            sidebar.aspects_panel.sincronizar_estado(self.state)

    def hemisferio_overlay_ativo(self) -> Optional[str]:
        return self.state.hemisphere if self._ga.layer_id == LAYER_ASPECTS else None

    def labels_destacados_ativos(self) -> FrozenSet[int]:
        return self.state.affected_label_ids if self._ga.layer_id == LAYER_ASPECTS else frozenset()

    def definir_hemisferio(self, hemisphere: str) -> None:
        self.state.set_hemisphere(hemisphere)
        self.sincronizar_sidebar()
        if self._ga.ativo and self._ga.layer_id == LAYER_ASPECTS:
            self._ga._atualizar_overlay_completo()

    def definir_regiao(self, code: str, affected: bool) -> None:
        self.state.set_region_affected(code, affected)
        self.sincronizar_sidebar()
        lid = ASPECTS_CODE_TO_LABEL_ID.get(str(code).upper())
        if lid is not None:
            self._ga._selected_label = lid
            info = get_structure_info(LAYER_ASPECTS, lid)
            sidebar = getattr(self._ga.main_window, "atlas_sidebar", None)
            if sidebar is not None and info is not None:
                sidebar.exibir_estrutura(info, hemisphere=self.state.hemisphere_label)
        if self._ga.ativo and self._ga._overlay is not None:
            self._ga._overlay.atualizar_aparencia(
                selected_label=self._ga._selected_label,
                atualizar_selecao=True,
                highlighted_labels=self.labels_destacados_ativos(),
            )
            renderizar_visiveis(self._ga.main_window)

    def limpar(self) -> None:
        self.state.clear()
        self.sincronizar_sidebar()
        if self._ga.ativo and self._ga._overlay is not None:
            self._ga._overlay.atualizar_aparencia(highlighted_labels=self.labels_destacados_ativos())
            renderizar_visiveis(self._ga.main_window)

    def tratar_clique_hit(self, hit: Any) -> None:
        if hit.structure.layer_id != LAYER_ASPECTS:
            return
        if hit.hemisphere == self.state.hemisphere_label:
            self.state.toggle_region(hit.structure.code)
            self.sincronizar_sidebar()
        if self._ga._overlay is not None:
            self._ga._overlay.atualizar_aparencia(
                selected_label=self._ga._selected_label,
                atualizar_selecao=True,
                highlighted_labels=self.labels_destacados_ativos(),
            )
            renderizar_visiveis(self._ga.main_window)
