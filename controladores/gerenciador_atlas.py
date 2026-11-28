# -*- coding: utf-8 -*-
"""
Controlador lazy do **Modo Atlas Educativo e Territórios Arteriais** (`controladores/gerenciador_atlas.py`).

Garante zero impacto no startup e em exames normais:
- `AtlasEngine`, `AtlasOverlayRenderer` e `processamento_imagem.registro_atlas` só são
  importados/instanciados quando o usuário ativa o modo Atlas.
- Executa o registro anatômico SimpleITK (Rígido + Afim) fora da main thread via `TaskRunner`,
  com barra de progresso não-bloqueante, cancelamento cooperativo e cache de sessão por `series_key`.
- Alterna instantaneamente entre Estruturas Nobres + Penfield, ASPECTS e Territórios Arteriais
  após o registro da série, com fallback imediato para Aproximação Rápida.
"""
from __future__ import annotations

import logging
from typing import Any, Optional, Tuple

from PyQt6.QtCore import QObject

from core.atlas_catalog import LAYER_NEURO_PENFIELD, get_structure_info
from core.protocols import ViewerShellProtocol
from core.task_runner import TaskContext, TaskHandle, TaskRunner
from core.volume_bridge import VolumeGeometry

logger = logging.getLogger(__name__)

ALIGNMENT_MODE_ELASTIC = "elastic"
ALIGNMENT_MODE_ANATOMICAL = "anatomical"
ALIGNMENT_MODE_FAST = "fast"

_MODO_TITULO: dict[str, str] = {
    ALIGNMENT_MODE_ELASTIC: "Elástico B-Spline",
    ALIGNMENT_MODE_ANATOMICAL: "Rígido + Afim",
}


def _renderizar_visiveis(main_window: Any) -> None:
    coord_exib = getattr(main_window, "coordenador_exibicao", None)
    layout_ativo = getattr(coord_exib, "widget_layout_ativo", None) if coord_exib else None
    for quad in getattr(layout_ativo, "visoes", {}).values():
        if hasattr(quad, "isHidden") and quad.isHidden():
            continue
        inter = getattr(quad, "interactor", None)
        if inter is not None and inter.GetRenderWindow():
            try: inter.GetRenderWindow().Render()
            except Exception: pass


def _atualizar_hover_sidebar(main_window: Any, texto: str) -> None:
    sidebar = getattr(main_window, "atlas_sidebar", None)
    if sidebar is not None and hasattr(sidebar, "atualizar_hover_cursor"):
        sidebar.atualizar_hover_cursor(texto)


def _atualizar_status_sidebar(main_window: Any, mensagem: str, *, em_andamento: bool = False, progresso: int = 0) -> None:
    sidebar = getattr(main_window, "atlas_sidebar", None)
    if sidebar is not None and hasattr(sidebar, "atualizar_status_registro"):
        sidebar.atualizar_status_registro(mensagem, em_andamento=em_andamento, progresso=progresso)


def _extrair_contexto_volume(
    main_window: Any,
) -> Tuple[str, Any, Optional[VolumeGeometry], Optional[Tuple[float, float, float, float, float, float]], str, Optional[Tuple[float, float, float]], Optional[Tuple[float, float, float]], Optional[Tuple[float, ...]]]:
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
    if b_key:
        series_key = str(b_key)
    elif suid_attr:
        series_key = str(suid_attr)
    else:
        series_key = f"vol_{id(vtk_img)}"
    return (series_key, np_view, geom, bounds_t, modality, origin_t, spacing_t, dir_t)


class GerenciadorAtlas(QObject):
    """Orquestra o Atlas Educativo sob demanda entre `MainWindow`, registro assíncrono SimpleITK e overlay VTK."""

    def __init__(self, main_window: ViewerShellProtocol) -> None:
        super().__init__(main_window if isinstance(main_window, QObject) else None)
        self.main_window: Any = main_window
        self._ativo: bool = False
        self._layer_id: str = LAYER_NEURO_PENFIELD
        self._alignment_mode: str = ALIGNMENT_MODE_ANATOMICAL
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

    @property
    def ativo(self) -> bool:
        return self._ativo

    @property
    def layer_id(self) -> str:
        return self._layer_id

    @property
    def alignment_mode(self) -> str:
        return self._alignment_mode

    def _garantir_motor(self) -> Any:
        if self._engine is None:
            from core.atlas_engine import AtlasEngine

            self._engine = AtlasEngine()
        if self._overlay is None:
            from navegacao.atlas_overlay import AtlasOverlayRenderer

            self._overlay = AtlasOverlayRenderer()
        if self._reg_cache is None:
            from processamento_imagem.registro_atlas import AtlasRegistrationCache

            self._reg_cache = AtlasRegistrationCache(max_entries=4)
        return self._engine

    def _sincronizar_volume_ativo(self, *, force_recompute: bool = False) -> None:
        eng = self._garantir_motor()
        self.cancelar_registro(silencioso=True)
        series_key, np_view, geom, bounds_t, modality, origin_t, spacing_t, dir_t = _extrair_contexto_volume(self.main_window)
        self._active_series_key = series_key

        if bounds_t is not None:
            eng.registrar_volume(
                np_view, bounds_t, modality=modality,
                origin_ras=origin_t, spacing=spacing_t, direction_vtk=dir_t,
            )

        if self._alignment_mode == ALIGNMENT_MODE_FAST:
            eng.definir_registro_anatomico(None)
            _atualizar_status_sidebar(self.main_window, "Aproximação rápida ativa (caixa craniana)")
            self._atualizar_overlay_completo()
            return

        if np_view is None or geom is None or getattr(np_view, "ndim", 0) != 3:
            eng.definir_registro_anatomico(None)
            _atualizar_status_sidebar(self.main_window, "Aguardando volume 3D para registro anatômico")
            self._atualizar_overlay_completo()
            return

        cache_key = (series_key, self._alignment_mode) if series_key else ""
        if force_recompute and cache_key:
            self._reg_cache.invalidate(cache_key)

        cached = self._reg_cache.get(cache_key) if cache_key else None
        if cached is not None:
            eng.definir_registro_anatomico(cached)
            modo_lbl = _MODO_TITULO.get(self._alignment_mode, "Rígido + Afim")
            _atualizar_status_sidebar(self.main_window, f"Alinhado: {modo_lbl} (cache · {cached.elapsed_ms / 1000.0:.1f} s)")
            self._atualizar_overlay_completo()
            return

        # Exibe aproximação rápida enquanto o registro SimpleITK executa em background
        self._atualizar_overlay_completo()
        self._iniciar_registro_anatomico(series_key, self._alignment_mode, np_view, geom, modality)

    def _iniciar_registro_anatomico(
        self, series_key: str, mode: str, np_view: Any, geom: VolumeGeometry, modality: str,
    ) -> None:
        self._reg_generation += 1
        gen = self._reg_generation
        runner = getattr(self.main_window, "task_runner", None)
        if runner is None:
            if self._local_runner is None:
                self._local_runner = TaskRunner(self)
            runner = self._local_runner

        usar_elastico = mode == ALIGNMENT_MODE_ELASTIC
        modo_lbl = _MODO_TITULO.get(mode, "Rígido + Afim")
        _atualizar_status_sidebar(self.main_window, f"Registrando ({modo_lbl})...", em_andamento=True, progresso=5)

        def _worker(ctx: TaskContext) -> Any:
            from processamento_imagem.registro_atlas import registrar_atlas_rigido_afim

            def _report(cur: int, tot: int, msg: str) -> None:
                ctx.report_progress(cur, tot, msg)

            return registrar_atlas_rigido_afim(
                np_view, geom, modality=modality, include_bspline=usar_elastico, token=ctx.token, progress_cb=_report,
            )

        def _on_progress(cur: int, _tot: int, msg: str) -> None:
            if gen != self._reg_generation or not self._ativo:
                return
            _atualizar_status_sidebar(self.main_window, msg or f"Registrando ({modo_lbl})...", em_andamento=True, progresso=cur)

        def _on_finished(res: Any) -> None:
            if gen != self._reg_generation:
                return
            self._reg_handle = None
            if series_key and self._reg_cache is not None:
                self._reg_cache.put((series_key, mode), res)
            if not self._ativo or self._alignment_mode != mode or self._engine is None:
                return
            self._engine.definir_registro_anatomico(res)
            etapas = "Elástico B-Spline" if getattr(res, "used_bspline", False) else ("Rígido + Afim" if getattr(res, "used_affine", True) else "Rígido")
            _atualizar_status_sidebar(self.main_window, f"Alinhado: {etapas} ({res.elapsed_ms / 1000.0:.1f} s)")
            self._atualizar_overlay_completo()

        def _on_cancelled() -> None:
            if gen != self._reg_generation:
                return
            self._reg_handle = None
            _atualizar_status_sidebar(self.main_window, "Registro cancelado — usando aproximação rápida")

        def _on_error(msg: str) -> None:
            if gen != self._reg_generation:
                return
            self._reg_handle = None
            logger.warning("Registro anatômico do Atlas falhou (%s); mantendo aproximação rápida.", msg)
            _atualizar_status_sidebar(self.main_window, "Fallback: aproximação rápida (registro indisponível)")

        self._reg_handle = runner.submit(
            _worker, name="atlas_rigid_affine",
            on_progress=_on_progress, on_finished=_on_finished,
            on_error=_on_error, on_cancelled=_on_cancelled,
        )

    def _atualizar_overlay_completo(self) -> None:
        if not self._ativo or self._engine is None or self._overlay is None:
            return
        mask, pat_geom, manual_off = self._engine.obter_mascara_e_geometria_overlay(self._layer_id)
        self._overlay.atualizar_dados(
            mask,
            self._engine.registration,
            self._layer_id,
            opacity=self._opacity,
            selected_label=self._selected_label,
            patient_geometry=pat_geom,
            manual_offsets_ras=manual_off,
        )
        coord_nav = getattr(self.main_window, "coordenador_navegacao", None)
        if coord_nav is not None:
            if hasattr(coord_nav, "navegador_2d"):
                self._overlay.instalar_em_navegador_2d(coord_nav.navegador_2d)
            if hasattr(coord_nav, "navegador_3d") and coord_nav.navegador_3d.is_configurado():
                self._overlay.instalar_em_navegador_3d(coord_nav.navegador_3d)
        _renderizar_visiveis(self.main_window)

    def alternar_modo_atlas(self, ativar: bool) -> None:
        novo_estado = bool(ativar)
        if novo_estado == self._ativo:
            dock = getattr(self.main_window, "dock_atlas", None)
            if novo_estado and dock is not None:
                dock.show(); dock.raise_()
            return
        self._ativo, self._ultimo_hover_txt = novo_estado, ""
        btn = getattr(self.main_window, "btn_atlas", None)
        if btn is not None and hasattr(btn, "setChecked") and btn.isChecked() != novo_estado:
            btn.blockSignals(True); btn.setChecked(novo_estado); btn.blockSignals(False)
        dock = getattr(self.main_window, "dock_atlas", None)
        if novo_estado:
            self._selected_label = None
            self._sincronizar_volume_ativo()
            if dock is not None: dock.show(); dock.raise_()
            sidebar = getattr(self.main_window, "atlas_sidebar", None)
            if sidebar is not None:
                sidebar.definir_camada_ativa(self._layer_id, emitir=False)
                if hasattr(sidebar, "definir_modo_alinhamento"): sidebar.definir_modo_alinhamento(self._alignment_mode, emitir=False)
                sidebar.limpar_selecao()
            if hasattr(self.main_window, "store"): self.main_window.store.set_status_message("🧠 Atlas Educativo ativado — clique em qualquer estrutura no 2D/3D.")
        else:
            self._selected_label = None
            self.cancelar_registro(silencioso=True)
            if self._overlay is not None: self._overlay.desinstalar()
            if dock is not None: dock.hide()
            _renderizar_visiveis(self.main_window)
            if hasattr(self.main_window, "store"): self.main_window.store.set_status_message("Atlas Educativo desativado.")

    def definir_modo_alinhamento(self, modo: str) -> None:
        if modo in (ALIGNMENT_MODE_ELASTIC, ALIGNMENT_MODE_FAST):
            novo = modo
        else:
            novo = ALIGNMENT_MODE_ANATOMICAL
        if novo == self._alignment_mode:
            return
        self._alignment_mode = novo
        sidebar = getattr(self.main_window, "atlas_sidebar", None)
        if sidebar is not None and hasattr(sidebar, "definir_modo_alinhamento"):
            sidebar.definir_modo_alinhamento(novo, emitir=False)
        if self._ativo:
            self._sincronizar_volume_ativo()

    def cancelar_registro(self, *, silencioso: bool = False) -> None:
        self._reg_generation += 1
        if self._reg_handle is not None:
            self._reg_handle.cancel()
            self._reg_handle = None
        if not silencioso:
            _atualizar_status_sidebar(self.main_window, "Registro cancelado — usando aproximação rápida")

    def on_volume_alterado(self) -> None:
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
            _renderizar_visiveis(self.main_window)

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
            _renderizar_visiveis(self.main_window)

    def ajustar_offsets(self, offset_ap_mm: float, offset_si_mm: float, offset_rl_mm: float = 0.0) -> None:
        if not self._ativo or self._engine is None:
            return
        self._engine.ajustar_offsets(offset_ap_mm=offset_ap_mm, offset_si_mm=offset_si_mm, offset_rl_mm=offset_rl_mm)
        if self._engine.anatomical_registration is not None and self._overlay is not None:
            if self._overlay.atualizar_deslocamento_manual(offset_rl_mm, offset_ap_mm, offset_si_mm):
                _renderizar_visiveis(self.main_window)
                return
        self._atualizar_overlay_completo()

    def realinhar_automaticamente(self) -> None:
        if self._ativo:
            self._sincronizar_volume_ativo(force_recompute=True)

    def on_hover_mundo(self, wx: Optional[float], wy: Optional[float] = None, wz: Optional[float] = None, visao: str = "Axial") -> Optional[str]:
        """Consulta em tempo real a estrutura sob o cursor sem alterar a seleção nem re-renderizar VTK."""
        if not self._ativo or self._engine is None:
            return None
        txt = ""
        if wx is not None and wy is not None and wz is not None:
            hit = self._engine.consultar_ponto_mundo((wx, wy, wz), layer_id=self._layer_id)
            if hit is not None:
                txt = f"[{hit.structure.code}] {hit.structure.name} · {hit.hemisphere}"
        if txt != self._ultimo_hover_txt:
            self._ultimo_hover_txt = txt
            _atualizar_hover_sidebar(self.main_window, txt)
        return txt or None

    def on_clique_mundo(self, wx: float, wy: float, wz: float, visao: str = "Axial") -> bool:
        if not self._ativo: return False
        eng = self._garantir_motor()
        hit = eng.consultar_ponto_mundo((wx, wy, wz), layer_id=self._layer_id)
        sidebar, dock = getattr(self.main_window, "atlas_sidebar", None), getattr(self.main_window, "dock_atlas", None)
        if hit is None:
            self._selected_label = None
            if self._overlay is not None:
                self._overlay.atualizar_aparencia(selected_label=None, atualizar_selecao=True); _renderizar_visiveis(self.main_window)
            if sidebar is not None:
                sidebar.limpar_selecao("Ponto clicado fora das regiões mapeadas nesta camada. Tente outra região ou ajuste AP/SI/RL.")
            return False
        self._selected_label = hit.structure.label_id
        if self._overlay is not None:
            self._overlay.atualizar_aparencia(selected_label=self._selected_label, atualizar_selecao=True); _renderizar_visiveis(self.main_window)
        if dock is not None: dock.show(); dock.raise_()
        if sidebar is not None: sidebar.exibir_hit(hit)
        logger.debug("Atlas hit [%s/%s]: %s (%s) via %s", self._layer_id, hit.structure.code, hit.structure.name, hit.hemisphere, visao)
        return True

    def on_estrutura_selecionada_painel(self, layer_id: str, label_id: int) -> None:
        info = get_structure_info(layer_id, label_id)
        if info is None:
            return
        self._layer_id, self._selected_label = layer_id, label_id
        sidebar = getattr(self.main_window, "atlas_sidebar", None)
        if sidebar is not None:
            sidebar.exibir_estrutura(info, hemisphere="Linha Média" if not info.bilateral else "Hemisfério Esquerdo")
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
                try: coord_nav.operador_crosshair.atualizar_posicao(list(centro), planos)
                except Exception: pass
        _renderizar_visiveis(self.main_window)
