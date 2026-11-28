# -*- coding: utf-8 -*-
"""
Gerenciador de Ferramentas Clínicas do TatschViewer 2.0:
presets (CT em HU e RM relativos ao histograma), projeção MIP/MinIP/Average, modos do botão
esquerdo, ferramentas modais 2D, cancelamento (`Esc`), reset de câmera (`R`/`Shift+R`) e dissecção 3D.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, Optional

from PyQt6.QtCore import Qt

from controladores.gerenciador_disseccao_3d import GerenciadorDisseccao3D
from core.navigation_bindings import MouseNavigationConfig
from core.protocols import ViewerShellProtocol
from core.viewer_store import ViewerStore
from processamento_imagem.windowing_mr import calcular_preset_mr_relativo
from traducoes import tr
from ui.config_presets import PRESETS_CLINICOS, is_preset_mr, obter_preset_clinico, obter_preset_mr

logger = logging.getLogger(__name__)

_ATTR_POR_FERRAMENTA: Dict[str, str] = {
    "Crosshair": "btn_crosshair", "Regua": "btn_regua", "Elipse": "btn_elipse",
    "Reslice": "btn_reslice", "Semente": "action_adicionar_semente",
}
_MODAIS_CHECKABLE = (
    "btn_crosshair", "btn_regua", "btn_elipse", "btn_reslice", "action_caixa_recorte", "action_bisturi_desenhar",
)


def _obter_barra_contextual(main_window: ViewerShellProtocol) -> Any:
    coord_exib = getattr(main_window, "coordenador_exibicao", None)
    return getattr(coord_exib, "barra_contextual", None) if coord_exib else None


def _formatar_wl_curto(ww: float, wl: float) -> str:
    if abs(ww) < 0.05:
        return f"W:{ww:.4f} / L:{wl:.4f}"
    if abs(ww) < 10.0:
        return f"W:{ww:.3f} / L:{wl:.3f}"
    return f"W:{int(round(ww))} / L:{int(round(wl))}"


def _atualizar_left_drag_sem_persistir(store: ViewerStore, acao: str) -> None:
    atual = store.get_navigation_config()
    if atual.left_drag == acao:
        return
    dados = {**atual.to_dict(), "left_drag": acao, "profile": "custom"}
    parcial = MouseNavigationConfig(**dados)
    store.set_navigation_config(MouseNavigationConfig(**{**parcial.to_dict(), "profile": parcial.detect_profile_name()}), persist=False)


def _sincronizar_btn_medir(main_window: ViewerShellProtocol) -> None:
    btn_medir = getattr(main_window, "btn_medir", None)
    if btn_medir is None or not hasattr(btn_medir, "setChecked"):
        return
    regua, elipse = getattr(main_window, "btn_regua", None), getattr(main_window, "btn_elipse", None)
    btn_medir.blockSignals(True)
    btn_medir.setChecked(bool((regua and regua.isChecked()) or (elipse and elipse.isChecked())))
    btn_medir.blockSignals(False)


class GerenciadorFerramentas:
    def __init__(self, main_window: ViewerShellProtocol, store: Optional[ViewerStore] = None) -> None:
        self.main_window: ViewerShellProtocol = main_window
        store_attr = getattr(main_window, "store", None)
        self.store: ViewerStore = store if store is not None else (
            store_attr if isinstance(store_attr, ViewerStore) else ViewerStore()
        )
        self._left_drag_salvo_antes_ferramenta: Optional[str] = None
        self.disseccao = GerenciadorDisseccao3D(self)
        try:
            self.store.left_mouse_mode_changed.connect(self._on_store_left_mouse_mode_changed)
        except Exception:
            pass

    def _on_store_left_mouse_mode_changed(self, modo_norm: str) -> None:
        self.main_window.modo_interacao_esquerdo = modo_norm
        coord_nav = getattr(self.main_window, "coordenador_navegacao", None)
        if coord_nav is not None:
            for filtro in getattr(coord_nav, "filtros_eventos", {}).values():
                if hasattr(filtro, "modo_esquerdo"):
                    filtro.modo_esquerdo = modo_norm
            nav2d = getattr(coord_nav, "navegador_2d", None)
            if nav2d is not None and hasattr(nav2d, "set_modo_esquerdo_indicador"):
                nav2d.set_modo_esquerdo_indicador(modo_norm)

    def _renderizar_visoes_ativas(self, ignorar_3d: bool = False) -> None:
        coord_exib = getattr(self.main_window, "coordenador_exibicao", None)
        layout_ativo = getattr(coord_exib, "widget_layout_ativo", None) if coord_exib else None
        visoes = getattr(layout_ativo, "visoes", {}) if layout_ativo else {}
        is_4up = layout_ativo is not None and layout_ativo.__class__.__name__ == "Layout4Up"
        for nome_visao, quadrante in visoes.items():
            if ignorar_3d and is_4up and nome_visao == "3D":
                continue
            inter = getattr(quadrante, "interactor", None)
            if inter is not None and inter.GetRenderWindow():
                try:
                    inter.GetRenderWindow().Render()
                except Exception:
                    pass

    def _ativar_ferramenta_no_store(self, nome_ferramenta: str) -> None:
        self.store.set_active_tool(nome_ferramenta)
        if nome_ferramenta != "Normal":
            cfg = self.store.get_navigation_config()
            if cfg.left_drag != "active_tool" and cfg.profile != "radiant":
                if self._left_drag_salvo_antes_ferramenta is None:
                    self._left_drag_salvo_antes_ferramenta = cfg.left_drag
                _atualizar_left_drag_sem_persistir(self.store, "active_tool")

    def _restaurar_ferramenta_normal_no_store(self) -> None:
        for attr in _MODAIS_CHECKABLE:
            btn = getattr(self.main_window, attr, None)
            if btn is not None and hasattr(btn, "isChecked") and btn.isChecked():
                return
        self.store.set_active_tool("Normal")
        if self._left_drag_salvo_antes_ferramenta is not None:
            alvo = self._left_drag_salvo_antes_ferramenta
            self._left_drag_salvo_antes_ferramenta = None
            if self.store.get_navigation_config().left_drag == "active_tool":
                _atualizar_left_drag_sem_persistir(self.store, alvo)

    def on_toolbar_left_action_selected(self, acao: str) -> None:
        self._left_drag_salvo_antes_ferramenta = None
        if acao == "active_tool":
            return
        self._desativar_outras_ferramentas(ignorar=None)
        self.store.set_active_tool("Normal")
        modo_esq = {"window_level": "W", "zoom": "Z", "pan": "P"}.get(acao)
        if modo_esq is not None:
            self.main_window.modo_interacao_esquerdo = modo_esq
            self.store.set_left_mouse_mode(modo_esq)
        coord_nav = getattr(self.main_window, "coordenador_navegacao", None)
        if coord_nav is not None:
            for filtro in getattr(coord_nav, "filtros_eventos", {}).values():
                if modo_esq is not None and hasattr(filtro, "modo_esquerdo"):
                    filtro.modo_esquerdo = modo_esq
                if hasattr(filtro, "ferramenta_ativa") and filtro.ferramenta_ativa != "Normal":
                    filtro.ferramenta_ativa = "Normal"
                if hasattr(filtro, "modo_crosshair") and filtro.modo_crosshair:
                    filtro.modo_crosshair = False
            nav2d = getattr(coord_nav, "navegador_2d", None)
            if modo_esq is not None and nav2d is not None and hasattr(nav2d, "set_modo_esquerdo_indicador"):
                nav2d.set_modo_esquerdo_indicador(modo_esq)
            self._renderizar_visoes_ativas(ignorar_3d=True)

    def on_preset_changed(self, chave_preset: Any) -> None:
        try:
            if not isinstance(chave_preset, str):
                return
            prop = getattr(self.main_window, "_prop_dicom_ref", None) or self.store.active_metadata or {}
            is_mr = isinstance(prop, dict) and str(prop.get("Modality", "") or "").strip().upper() == "MR"

            if chave_preset == "customizado":
                if hasattr(self.main_window, "btn_presets"):
                    self.main_window.btn_presets.setToolTip(f"Preset: {tr('preset_customizado')}")
                return

            if is_preset_mr(chave_preset) or is_mr:
                chave_mr = chave_preset if is_preset_mr(chave_preset) else "mr_auto"
                dados_mr = obter_preset_mr(chave_mr) or {"nome": "Auto RM", "tr_key": "preset_mr_auto"}
                vol_ref = getattr(self.main_window, "_np_view_ref", None)
                if vol_ref is None:
                    vol_ref = getattr(self.main_window, "vtk_image_ativa", None)
                res_mr = calcular_preset_mr_relativo(
                    vol_ref,
                    chave_mr,
                    descricao=str(prop.get("Description", "") if isinstance(prop, dict) else ""),
                    metadata=prop if isinstance(prop, dict) else None,
                )
                if res_mr is None:
                    return
                ww, wl = res_mr
                nome = str(tr(str(dados_mr.get("tr_key", "preset_mr_auto"))))
                wl_str = _formatar_wl_curto(ww, wl)
                if hasattr(self.main_window, "btn_presets"):
                    self.main_window.btn_presets.setToolTip(f"Preset RM: {nome} ({wl_str})")
                self.aplicar_ww_wl(ww, wl)
                coord_nav = getattr(self.main_window, "coordenador_navegacao", None)
                if coord_nav is not None:
                    if chave_mr == "mr_tof" and hasattr(coord_nav, "definir_preset_3d"):
                        coord_nav.definir_preset_3d("mr_tof")
                    elif hasattr(coord_nav, "definir_transfer_3d"):
                        coord_nav.definir_transfer_3d(ww, wl, is_mr=True)
                self.store.set_status_message(f"Preset RM aplicado: {nome} ({wl_str})")
                return

            preset = obter_preset_clinico(chave_preset)
            if preset is None:
                return
            ww, wl, nome = float(preset["ww"]), float(preset["wl"]), str(preset["nome"])
            if hasattr(self.main_window, "btn_presets"):
                self.main_window.btn_presets.setToolTip(f"Preset: {nome} (W:{int(ww)} / L:{int(wl)})")
            self.aplicar_ww_wl(ww, wl)
            self.store.set_status_message(f"Preset aplicado: {nome} (W: {int(ww)} / L: {int(wl)})")
        except Exception:
            logger.exception("Falha ao aplicar preset '%s'", chave_preset)
            self.store.set_status_message("Falha ao aplicar preset em múltiplas telas.")

    aplicar_preset_por_nome = on_preset_changed

    def aplicar_ww_wl(self, ww: float, wl: float) -> None:
        try:
            self.store.set_window_level(ww, wl)
            coord_nav = getattr(self.main_window, "coordenador_navegacao", None)
            if coord_nav is not None and getattr(coord_nav, "navegador_2d", None):
                coord_nav.navegador_2d.aplicar_preset(ww, wl)
            self._renderizar_visoes_ativas(ignorar_3d=True)
        except Exception:
            logger.exception("Falha ao propagar WW/WL nas telas ativas")
            self.store.set_status_message("Falha ao propagar preset nas telas ativas.")

    def on_mouse_janelamento_changed(self, ww: float, wl: float) -> None:
        self.store.set_window_level(ww, wl)
        prop = getattr(self.main_window, "_prop_dicom_ref", None) or {}
        is_mr = isinstance(prop, dict) and str(prop.get("Modality", "") or "").strip().upper() == "MR"
        preset_ok = None if is_mr else next(
            (p for k, p in PRESETS_CLINICOS.items() if k != "customizado" and int(ww) == int(p["ww"]) and int(wl) == int(p["wl"])),
            None,
        )
        if hasattr(self.main_window, "btn_presets"):
            tip = f"Preset: {preset_ok['nome']}" if preset_ok else f"Preset: Customizado ({_formatar_wl_curto(ww, wl)})"
            self.main_window.btn_presets.setToolTip(tip)

    def on_mouse_espessura_changed(self, esp_val: float) -> None:
        valor_int = max(0, min(50, int(round(esp_val))))
        if valor_int > 0:
            self.main_window.ultima_espessura_mip = valor_int
        barra = _obter_barra_contextual(self.main_window)
        if barra is not None and hasattr(barra, "atualizar_espessura_externa"):
            barra.atualizar_espessura_externa(valor_int)
        elif getattr(self.main_window, "spin_espessura", None) is not None:
            self.main_window.spin_espessura.blockSignals(True)
            self.main_window.spin_espessura.setValue(valor_int)
            self.main_window.spin_espessura.blockSignals(False)
        coord_nav = getattr(self.main_window, "coordenador_navegacao", None)
        if coord_nav is not None and hasattr(coord_nav, "navegador_2d"):
            nav2d = coord_nav.navegador_2d
            if hasattr(nav2d, "atualizar_projecao_overlay"):
                nav2d.atualizar_projecao_overlay(str(getattr(self.main_window, "modo_projecao_atual", "Normal")), float(valor_int))

    def on_projecao_changed(self, modo: Optional[str] = None) -> None:
        if modo is not None:
            self.main_window.modo_projecao_atual = modo
        else:
            modo = str(getattr(self.main_window, "modo_projecao_atual", "Normal"))
        spin = getattr(self.main_window, "spin_espessura", None)
        esp = int(spin.value()) if spin is not None else 0
        if modo != "Normal" and esp == 0:
            esp = max(1, int(getattr(self.main_window, "ultima_espessura_mip", 20) or 20))
            if spin is not None:
                spin.blockSignals(True); spin.setValue(esp); spin.blockSignals(False)
        elif modo == "Normal" and esp != 0:
            self.main_window.ultima_espessura_mip = esp
            esp = 0
            if spin is not None:
                spin.blockSignals(True); spin.setValue(0); spin.blockSignals(False)
        elif modo != "Normal" and esp > 0:
            self.main_window.ultima_espessura_mip = esp
        barra = _obter_barra_contextual(self.main_window)
        if barra is not None:
            if modo != "Normal":
                barra.mostrar_mip(modo, esp)
            elif getattr(barra, "_modo_atual", "") == "mip":
                barra.ocultar()
        self.store.set_projection(modo, float(esp))
        coord_nav = getattr(self.main_window, "coordenador_navegacao", None)
        if coord_nav is not None and getattr(coord_nav, "operador_projecao", None):
            coord_nav.operador_projecao.aplicar_projecao_global(modo, esp)
            if hasattr(coord_nav, "navegador_2d"):
                nav2d = coord_nav.navegador_2d
                p = nav2d.planos
                if "Sagital" in p and "Coronal" in p and "Axial" in p:
                    coord_nav.operador_projecao.atualizar_linhas(p["Sagital"].GetOrigin()[0], p["Coronal"].GetOrigin()[1], p["Axial"].GetOrigin()[2], p)
                if hasattr(nav2d, "atualizar_projecao_overlay"):
                    nav2d.atualizar_projecao_overlay(modo, float(esp))
            self._renderizar_visoes_ativas(ignorar_3d=False)

    def alternar_mip_rapido(self) -> None:
        if str(getattr(self.main_window, "modo_projecao_atual", "Normal")) == "Normal":
            esp = max(1, int(getattr(self.main_window, "ultima_espessura_mip", 20) or 20))
            spin = getattr(self.main_window, "spin_espessura", None)
            if spin is not None:
                spin.blockSignals(True); spin.setValue(esp); spin.blockSignals(False)
            self.on_projecao_changed("MIP")
            self.store.set_status_message(f"MIP ativado ({esp} mm).")
        else:
            self.on_projecao_changed("Normal")
            self.store.set_status_message("Projeção restaurada para Normal.")

    def definir_modo_interacao_esquerdo(self, modo: str) -> None:
        modo_norm = modo.upper()
        if modo_norm not in ("W", "Z", "P"):
            return
        self._left_drag_salvo_antes_ferramenta = None
        self._desativar_outras_ferramentas(ignorar=None)
        self.main_window.modo_interacao_esquerdo = modo_norm
        self.store.set_active_tool("Normal")
        self.store.set_left_mouse_mode(modo_norm)
        if self.store.get_navigation_config().left_drag != "active_tool":
            _atualizar_left_drag_sem_persistir(self.store, {"W": "window_level", "Z": "zoom", "P": "pan"}[modo_norm])
        coord_nav = getattr(self.main_window, "coordenador_navegacao", None)
        if coord_nav is not None:
            for filtro in getattr(coord_nav, "filtros_eventos", {}).values():
                if hasattr(filtro, "modo_esquerdo"):
                    filtro.modo_esquerdo = modo_norm
                if hasattr(filtro, "ferramenta_ativa") and filtro.ferramenta_ativa != "Normal":
                    filtro.ferramenta_ativa = "Normal"
            nav2d = getattr(coord_nav, "navegador_2d", None)
            if nav2d is not None and hasattr(nav2d, "set_modo_esquerdo_indicador"):
                nav2d.set_modo_esquerdo_indicador(modo_norm)
            self._renderizar_visoes_ativas(ignorar_3d=True)
        self.store.set_status_message(f"Modo botão esquerdo: { {'W': 'Janelamento (W/L)', 'Z': 'Zoom', 'P': 'Pan (Arrastar)'}[modo_norm] }")

    def _desativar_outras_ferramentas(self, ignorar: Optional[str] = None) -> None:
        for nome in (*_MODAIS_CHECKABLE, "action_adicionar_semente"):
            btn = getattr(self.main_window, nome, None)
            if btn is not None and nome != ignorar and hasattr(btn, "isChecked") and btn.isChecked():
                btn.setChecked(False)
                if nome == "action_caixa_recorte":
                    self.disseccao.on_box_adjust_toggled(False)
                elif nome == "action_bisturi_desenhar":
                    self.disseccao.on_bisturi_toggled(False)

    def cancelar_ferramenta_ativa(self) -> bool:
        cancelou = any(
            getattr(self.main_window, a, None) is not None
            and hasattr(getattr(self.main_window, a), "isChecked")
            and getattr(self.main_window, a).isChecked()
            for a in _MODAIS_CHECKABLE
        )
        self._desativar_outras_ferramentas(ignorar=None)
        coord_nav = getattr(self.main_window, "coordenador_navegacao", None)
        if coord_nav is not None:
            for filtro in getattr(coord_nav, "filtros_eventos", {}).values():
                if hasattr(filtro, "ferramenta_ativa") and filtro.ferramenta_ativa != "Normal":
                    filtro.ferramenta_ativa = "Normal"; cancelou = True
                if hasattr(filtro, "modo_crosshair") and filtro.modo_crosshair:
                    filtro.modo_crosshair = False; cancelou = True
                inter = getattr(filtro, "interactor", None)
                if inter is not None:
                    try:
                        inter.setCursor(Qt.CursorShape.ArrowCursor)
                    except Exception:
                        pass
        barra = _obter_barra_contextual(self.main_window)
        if barra is not None and not barra.isHidden() and getattr(barra, "_modo_atual", "") in ("semente", "disseccao"):
            barra.ocultar(); cancelou = True
        if coord_nav is not None and hasattr(coord_nav, "limpar_bisturi_todas_telas"):
            coord_nav.limpar_bisturi_todas_telas(render=False)
        self._restaurar_ferramenta_normal_no_store()
        btn_medir = getattr(self.main_window, "btn_medir", None)
        if btn_medir is not None:
            btn_medir.setChecked(False)
        if cancelou:
            self._renderizar_visoes_ativas(ignorar_3d=False)
            self.store.set_status_message("Ferramenta cancelada — navegação normal ativa.")
        return cancelou

    def limpar_todas_medidas(self) -> None:
        coord_nav = getattr(self.main_window, "coordenador_navegacao", None)
        if coord_nav is None or not hasattr(coord_nav, "coordenador_medidas"):
            return
        cm = coord_nav.coordenador_medidas
        if hasattr(cm, "limpar_todas"):
            cm.limpar_todas()
        else:
            for med in list(cm.medidas):
                cm.remover_medida(med)
        self._renderizar_visoes_ativas(ignorar_3d=True)
        self.store.set_status_message("Todas as medições foram removidas.")

    def resetar_camera_ativo(self, reset_geral: bool = False) -> None:
        coord_nav = getattr(self.main_window, "coordenador_navegacao", None)
        if coord_nav is None:
            return
        nav2d, nav3d = getattr(coord_nav, "navegador_2d", None), getattr(coord_nav, "navegador_3d", None)
        if reset_geral:
            if nav2d is not None and hasattr(nav2d, "resetar_camera_visao"):
                for visao in list(nav2d.renderers_2d.keys()):
                    nav2d.resetar_camera_visao(visao)
            if nav3d is not None and hasattr(nav3d, "resetar_camera"):
                nav3d.resetar_camera()
            prop = getattr(self.main_window, "_prop_dicom_ref", None) or {}
            if "WindowWidth" in prop and "WindowCenter" in prop:
                try:
                    self.aplicar_ww_wl(float(prop["WindowWidth"]), float(prop["WindowCenter"]))
                except (ValueError, TypeError):
                    pass
            elif prop.get("Modality", "") == "MR":
                self.on_preset_changed("mr_auto")
            else:
                self.on_preset_changed("cerebro")
            self._renderizar_visoes_ativas(ignorar_3d=False)
            self.store.set_status_message("Reset geral aplicado (câmeras + janelamento).")
            return
        quad = getattr(self.main_window, "active_quadrante", None)
        if quad is None:
            coord_exib = getattr(self.main_window, "coordenador_exibicao", None)
            visoes = getattr(getattr(coord_exib, "widget_layout_ativo", None), "visoes", {}) if coord_exib else {}
            quad = next((q for q in visoes.values() if not q.isHidden()), None)
        if quad is None:
            return
        nome_raw = str(getattr(quad, "nome", ""))
        if "3D" in nome_raw.upper():
            if nav3d is not None and hasattr(nav3d, "resetar_camera"):
                nav3d.resetar_camera()
            self.store.set_status_message("Câmera 3D resetada.")
            return
        if nav2d is not None and hasattr(nav2d, "resetar_camera_visao"):
            chave = nome_raw if nome_raw in nav2d.renderers_2d else nome_raw.capitalize()
            if chave not in nav2d.renderers_2d and nav2d.renderers_2d:
                chave = next(iter(nav2d.renderers_2d.keys()))
            nav2d.resetar_camera_visao(chave)
            self._renderizar_visoes_ativas(ignorar_3d=True)
            self.store.set_status_message(f"Câmera do viewport {chave} resetada.")

    def alternar_ferramenta_modal(self, nome_ferramenta: str, checked: bool) -> None:
        attr = _ATTR_POR_FERRAMENTA.get(nome_ferramenta)
        if checked:
            self._desativar_outras_ferramentas(attr)
            self._ativar_ferramenta_no_store(nome_ferramenta)
        else:
            self._restaurar_ferramenta_normal_no_store()
        if nome_ferramenta in ("Regua", "Elipse"):
            _sincronizar_btn_medir(self.main_window)
        coord_nav = getattr(self.main_window, "coordenador_navegacao", None)
        if coord_nav is None:
            return
        if nome_ferramenta == "Crosshair":
            if hasattr(coord_nav, "operador_crosshair") and hasattr(coord_nav.operador_crosshair, "ator"):
                coord_nav.operador_crosshair.ator.SetVisibility(checked)
            for filtro in coord_nav.filtros_eventos.values():
                if hasattr(filtro, "modo_crosshair"):
                    filtro.modo_crosshair = checked
            self._renderizar_visoes_ativas(ignorar_3d=False)
            return
        for filtro in coord_nav.filtros_eventos.values():
            if hasattr(filtro, "ferramenta_ativa"):
                filtro.ferramenta_ativa = nome_ferramenta if checked else "Normal"
        if nome_ferramenta == "Reslice":
            if getattr(coord_nav, "operador_projecao", None):
                coord_nav.operador_projecao.set_reslice_ativo(checked)
            self._renderizar_visoes_ativas(ignorar_3d=False)
