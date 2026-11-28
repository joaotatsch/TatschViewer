# -*- coding: utf-8 -*-
"""
Gerenciador de Ferramentas Clínicas do TatschViewer 2.0:
- Presets unificados via `ui.config_presets`
- Projeção MIP/MinIP/Average sincronizada com `BarraContextualFlutuante`
- Modos do botão esquerdo (`W` Janelamento, `Z` Zoom, `P` Pan)
- Dissecção 3D (Cubo / Bisturi) via pílula flutuante
- Cancelamento global (`Esc`) e Reset de câmera (`R` / `Shift+R`)
"""
from __future__ import annotations

import logging
from typing import Any, Dict, Optional

from PyQt6.QtCore import Qt

from core.navigation_bindings import MouseNavigationConfig
from core.protocols import ViewerShellProtocol
from core.viewer_store import ViewerStore
from ui.config_presets import PRESETS_CLINICOS, obter_preset_clinico

logger = logging.getLogger(__name__)


class GerenciadorFerramentas:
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
        self._left_drag_salvo_antes_ferramenta: Optional[str] = None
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

    def _obter_barra_contextual(self) -> Any:
        coord_exib = getattr(self.main_window, "coordenador_exibicao", None)
        return getattr(coord_exib, "barra_contextual", None) if coord_exib else None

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

    def _status(self, msg: str) -> None:
        self.store.set_status_message(msg)

    def _atualizar_left_drag_sem_persistir(self, acao: str) -> None:
        atual = self.store.get_navigation_config()
        if atual.left_drag == acao:
            return
        dados = atual.to_dict()
        dados["left_drag"] = acao
        parcial = MouseNavigationConfig(**{**dados, "profile": "custom"})
        detected = parcial.detect_profile_name()
        nova_cfg = MouseNavigationConfig(**{**parcial.to_dict(), "profile": detected})
        self.store.set_navigation_config(nova_cfg, persist=False)

    def _ativar_ferramenta_no_store(self, nome_ferramenta: str) -> None:
        """Sincroniza `ViewerStore.active_tool` e assegura resposta da ferramenta no botão esquerdo."""
        self.store.set_active_tool(nome_ferramenta)
        if nome_ferramenta != "Normal":
            cfg = self.store.get_navigation_config()
            if cfg.left_drag != "active_tool" and cfg.profile != "radiant":
                if self._left_drag_salvo_antes_ferramenta is None:
                    self._left_drag_salvo_antes_ferramenta = cfg.left_drag
                self._atualizar_left_drag_sem_persistir("active_tool")

    def _restaurar_ferramenta_normal_no_store(self) -> None:
        for attr in ("btn_crosshair", "btn_regua", "btn_elipse", "btn_reslice", "action_caixa_recorte", "action_bisturi_desenhar"):
            btn = getattr(self.main_window, attr, None)
            if btn is not None and hasattr(btn, "isChecked") and btn.isChecked():
                return
        self.store.set_active_tool("Normal")
        if self._left_drag_salvo_antes_ferramenta is not None:
            alvo = self._left_drag_salvo_antes_ferramenta
            self._left_drag_salvo_antes_ferramenta = None
            if self.store.get_navigation_config().left_drag == "active_tool":
                self._atualizar_left_drag_sem_persistir(alvo)

    def on_toolbar_left_action_selected(self, acao: str) -> None:
        """Sincroniza modos/ferramentas quando o usuário escolhe uma ação diretamente na pílula `Esq:`."""
        self._left_drag_salvo_antes_ferramenta = None
        if acao == "active_tool":
            return

        self._desativar_outras_ferramentas(ignorar=None)
        self.store.set_active_tool("Normal")

        mapa_modo = {"window_level": "W", "zoom": "Z", "pan": "P"}
        modo_esq = mapa_modo.get(acao)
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
            preset = obter_preset_clinico(chave_preset)
            if preset is None:
                return

            ww = float(preset["ww"])
            wl = float(preset["wl"])
            nome = str(preset["nome"])

            if chave_preset == "customizado":
                if hasattr(self.main_window, "btn_presets"):
                    self.main_window.btn_presets.setToolTip("Preset: Customizado")
                return

            if hasattr(self.main_window, "btn_presets"):
                self.main_window.btn_presets.setToolTip(f"Preset: {nome} (W:{int(ww)} / L:{int(wl)})")
            self.aplicar_ww_wl(ww, wl)
            self._status(f"Preset aplicado: {nome} (W: {int(ww)} / L: {int(wl)})")
        except Exception:
            logger.exception("Falha ao aplicar preset '%s'", chave_preset)
            self._status("Falha ao aplicar preset em múltiplas telas.")

    def aplicar_ww_wl(self, ww: float, wl: float) -> None:
        try:
            self.store.set_window_level(ww, wl)
            coord_nav = getattr(self.main_window, "coordenador_navegacao", None)
            if coord_nav is not None and hasattr(coord_nav, "navegador_2d") and coord_nav.navegador_2d:
                coord_nav.navegador_2d.aplicar_preset(ww, wl)
            self._renderizar_visoes_ativas(ignorar_3d=True)
        except Exception:
            logger.exception("Falha ao propagar WW/WL nas telas ativas")
            self._status("Falha ao propagar preset nas telas ativas.")

    def aplicar_preset_por_nome(self, nome_preset: str) -> None:
        self.on_preset_changed(nome_preset)

    def on_mouse_janelamento_changed(self, ww: float, wl: float) -> None:
        self.store.set_window_level(ww, wl)
        preset_encontrado: Optional[Dict[str, Any]] = None
        for chave, preset in PRESETS_CLINICOS.items():
            if chave == "customizado":
                continue
            if int(ww) == int(preset["ww"]) and int(wl) == int(preset["wl"]):
                preset_encontrado = preset
                break

        if hasattr(self.main_window, "btn_presets"):
            if preset_encontrado:
                self.main_window.btn_presets.setToolTip(f"Preset: {preset_encontrado['nome']}")
            else:
                self.main_window.btn_presets.setToolTip(f"Preset: Customizado (W:{int(ww)} / L:{int(wl)})")

    def on_mouse_espessura_changed(self, esp_val: float) -> None:
        valor_int = max(0, min(50, int(round(esp_val))))
        if valor_int > 0:
            self.main_window.ultima_espessura_mip = valor_int
        barra = self._obter_barra_contextual()
        if barra is not None and hasattr(barra, "atualizar_espessura_externa"):
            barra.atualizar_espessura_externa(valor_int)
        elif hasattr(self.main_window, "spin_espessura") and self.main_window.spin_espessura is not None:
            self.main_window.spin_espessura.blockSignals(True)
            self.main_window.spin_espessura.setValue(valor_int)
            self.main_window.spin_espessura.blockSignals(False)

        coord_nav = getattr(self.main_window, "coordenador_navegacao", None)
        if coord_nav is not None and hasattr(coord_nav, "navegador_2d"):
            nav2d = coord_nav.navegador_2d
            if hasattr(nav2d, "atualizar_projecao_overlay"):
                nav2d.atualizar_projecao_overlay(
                    str(getattr(self.main_window, "modo_projecao_atual", "Normal")),
                    float(valor_int),
                )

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
                spin.blockSignals(True)
                spin.setValue(esp)
                spin.blockSignals(False)
        elif modo == "Normal" and esp != 0:
            self.main_window.ultima_espessura_mip = esp
            esp = 0
            if spin is not None:
                spin.blockSignals(True)
                spin.setValue(0)
                spin.blockSignals(False)
        elif modo != "Normal" and esp > 0:
            self.main_window.ultima_espessura_mip = esp

        barra = self._obter_barra_contextual()
        if barra is not None:
            if modo != "Normal":
                barra.mostrar_mip(modo, esp)
            elif getattr(barra, "_modo_atual", "") == "mip":
                barra.ocultar()
        self.store.set_projection(modo, float(esp))

        coord_nav = getattr(self.main_window, "coordenador_navegacao", None)
        if coord_nav is not None and hasattr(coord_nav, "operador_projecao") and coord_nav.operador_projecao:
            coord_nav.operador_projecao.aplicar_projecao_global(modo, esp)

            if hasattr(coord_nav, "navegador_2d"):
                nav2d = coord_nav.navegador_2d
                planos = nav2d.planos
                if "Sagital" in planos and "Coronal" in planos and "Axial" in planos:
                    cx = planos["Sagital"].GetOrigin()[0]
                    cy = planos["Coronal"].GetOrigin()[1]
                    cz = planos["Axial"].GetOrigin()[2]
                    coord_nav.operador_projecao.atualizar_linhas(cx, cy, cz, planos)
                if hasattr(nav2d, "atualizar_projecao_overlay"):
                    nav2d.atualizar_projecao_overlay(modo, float(esp))

            self._renderizar_visoes_ativas(ignorar_3d=False)

    def alternar_mip_rapido(self) -> None:
        """Atalho `M`: alterna MIP ↔ Normal lembrando última espessura."""
        modo_atual = str(getattr(self.main_window, "modo_projecao_atual", "Normal"))
        if modo_atual == "Normal":
            esp = max(1, int(getattr(self.main_window, "ultima_espessura_mip", 20) or 20))
            spin = getattr(self.main_window, "spin_espessura", None)
            if spin is not None:
                spin.blockSignals(True)
                spin.setValue(esp)
                spin.blockSignals(False)
            self.on_projecao_changed("MIP")
            self._status(f"MIP ativado ({esp} mm).")
        else:
            self.on_projecao_changed("Normal")
            self._status("Projeção restaurada para Normal.")

    def _sincronizar_botoes_modo_esquerdo(self, modo_ativo: Optional[str]) -> None:
        mapa = {
            "W": getattr(self.main_window, "btn_modo_wl", None),
            "Z": getattr(self.main_window, "btn_modo_zoom", None),
            "P": getattr(self.main_window, "btn_modo_pan", None),
        }
        for chave, btn in mapa.items():
            if btn is not None and hasattr(btn, "setChecked"):
                btn.blockSignals(True)
                btn.setChecked(modo_ativo == chave)
                btn.blockSignals(False)

    def definir_modo_interacao_esquerdo(self, modo: str) -> None:
        """Atalhos `W` (Janelamento), `Z` (Zoom) e `P` (Pan) no botão esquerdo."""
        modo_norm = modo.upper()
        if modo_norm not in ("W", "Z", "P"):
            return
        self._left_drag_salvo_antes_ferramenta = None
        self._desativar_outras_ferramentas(ignorar=None)
        self.main_window.modo_interacao_esquerdo = modo_norm
        self.store.set_active_tool("Normal")
        self.store.set_left_mouse_mode(modo_norm)
        if self.store.get_navigation_config().left_drag != "active_tool":
            acao_map = {"W": "window_level", "Z": "zoom", "P": "pan"}
            self._atualizar_left_drag_sem_persistir(acao_map[modo_norm])
        self._sincronizar_botoes_modo_esquerdo(modo_norm)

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

        nomes = {"W": "Janelamento (W/L)", "Z": "Zoom", "P": "Pan (Arrastar)"}
        self._status(f"Modo botão esquerdo: {nomes[modo_norm]}")

    def _desativar_outras_ferramentas(self, ignorar: Optional[str] = None) -> None:
        ferramentas: Dict[str, Any] = {
            "btn_crosshair": getattr(self.main_window, "btn_crosshair", None),
            "btn_regua": getattr(self.main_window, "btn_regua", None),
            "btn_elipse": getattr(self.main_window, "btn_elipse", None),
            "btn_reslice": getattr(self.main_window, "btn_reslice", None),
            "action_adicionar_semente": getattr(self.main_window, "action_adicionar_semente", None),
            "action_caixa_recorte": getattr(self.main_window, "action_caixa_recorte", None),
            "action_bisturi_desenhar": getattr(self.main_window, "action_bisturi_desenhar", None),
        }
        for nome, btn in ferramentas.items():
            if btn is not None and nome != ignorar and hasattr(btn, "isChecked") and btn.isChecked():
                btn.setChecked(False)
                if nome == "action_caixa_recorte":
                    self.on_box_adjust_toggled(False)
                elif nome == "action_bisturi_desenhar":
                    self.on_bisturi_toggled(False)
        if ignorar is not None:
            self._sincronizar_botoes_modo_esquerdo(None)

    def _restaurar_destaque_modo_normal_se_sem_ferramenta(self) -> None:
        for attr in ("btn_crosshair", "btn_regua", "btn_elipse", "btn_reslice", "action_caixa_recorte", "action_bisturi_desenhar"):
            btn = getattr(self.main_window, attr, None)
            if btn is not None and hasattr(btn, "isChecked") and btn.isChecked():
                return
        modo_esq = str(getattr(self.main_window, "modo_interacao_esquerdo", "W") or "W").upper()
        self._sincronizar_botoes_modo_esquerdo(modo_esq)

    def abrir_disseccao_3d(self) -> None:
        coord_nav = getattr(self.main_window, "coordenador_navegacao", None)
        if coord_nav is not None and hasattr(coord_nav, "garantir_3d_inicializado"):
            coord_nav.garantir_3d_inicializado()
        barra = self._obter_barra_contextual()
        if barra is not None:
            cubo = bool(
                hasattr(self.main_window, "action_caixa_recorte") and self.main_window.action_caixa_recorte.isChecked()
            )
            bist = bool(
                hasattr(self.main_window, "action_bisturi_desenhar")
                and self.main_window.action_bisturi_desenhar.isChecked()
            )
            barra.mostrar_disseccao(cubo_ativo=cubo, bisturi_ativo=bist)

    def cancelar_ferramenta_ativa(self) -> bool:
        """Atalho `Esc`: cancela qualquer ferramenta modal ativa e fecha banners contextuais."""
        cancelou = False

        for attr in ("btn_crosshair", "btn_regua", "btn_elipse", "btn_reslice", "action_caixa_recorte", "action_bisturi_desenhar"):
            btn = getattr(self.main_window, attr, None)
            if btn is not None and hasattr(btn, "isChecked") and btn.isChecked():
                cancelou = True
        self._desativar_outras_ferramentas(ignorar=None)

        coord_nav = getattr(self.main_window, "coordenador_navegacao", None)
        if coord_nav is not None:
            for filtro in getattr(coord_nav, "filtros_eventos", {}).values():
                if hasattr(filtro, "ferramenta_ativa") and filtro.ferramenta_ativa != "Normal":
                    filtro.ferramenta_ativa = "Normal"
                    cancelou = True
                if hasattr(filtro, "modo_crosshair") and filtro.modo_crosshair:
                    filtro.modo_crosshair = False
                    cancelou = True
                inter = getattr(filtro, "interactor", None)
                if inter is not None:
                    try:
                        inter.setCursor(Qt.CursorShape.ArrowCursor)
                    except Exception:
                        pass

        barra = self._obter_barra_contextual()
        if barra is not None and not barra.isHidden():
            if getattr(barra, "_modo_atual", "") in ("semente", "disseccao"):
                barra.ocultar()
                cancelou = True

        if coord_nav is not None and hasattr(coord_nav, "limpar_bisturi_todas_telas"):
            coord_nav.limpar_bisturi_todas_telas(render=False)

        self._restaurar_destaque_modo_normal_se_sem_ferramenta()
        self._restaurar_ferramenta_normal_no_store()
        if hasattr(self.main_window, "btn_medir") and self.main_window.btn_medir is not None:
            self.main_window.btn_medir.setChecked(False)

        if cancelou:
            self._renderizar_visoes_ativas(ignorar_3d=False)
            self._status("Ferramenta cancelada — navegação normal ativa.")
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
        self._status("Todas as medições foram removidas.")

    def resetar_camera_ativo(self, reset_geral: bool = False) -> None:
        """Atalho `R` (viewport ativo) ou `Shift+R` (reset geral de câmeras + W/L)."""
        coord_nav = getattr(self.main_window, "coordenador_navegacao", None)
        if coord_nav is None:
            return
        nav2d = getattr(coord_nav, "navegador_2d", None)
        nav3d = getattr(coord_nav, "navegador_3d", None)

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
            elif prop.get("Modality", "") != "MR":
                self.aplicar_preset_por_nome("cerebro")
            self._renderizar_visoes_ativas(ignorar_3d=False)
            self._status("Reset geral aplicado (câmeras + janelamento).")
            return

        quad = getattr(self.main_window, "active_quadrante", None)
        if quad is None:
            coord_exib = getattr(self.main_window, "coordenador_exibicao", None)
            layout_ativo = getattr(coord_exib, "widget_layout_ativo", None) if coord_exib else None
            visoes = getattr(layout_ativo, "visoes", {}) if layout_ativo else {}
            quad = next((q for q in visoes.values() if not q.isHidden()), None)
        if quad is None:
            return

        nome_raw = str(getattr(quad, "nome", ""))
        if "3D" in nome_raw.upper():
            if nav3d is not None and hasattr(nav3d, "resetar_camera"):
                nav3d.resetar_camera()
            self._status("Câmera 3D resetada.")
            return

        if nav2d is not None and hasattr(nav2d, "resetar_camera_visao"):
            chave = nome_raw if nome_raw in nav2d.renderers_2d else nome_raw.capitalize()
            if chave not in nav2d.renderers_2d and nav2d.renderers_2d:
                chave = next(iter(nav2d.renderers_2d.keys()))
            nav2d.resetar_camera_visao(chave)
            self._renderizar_visoes_ativas(ignorar_3d=True)
            self._status(f"Câmera do viewport {chave} resetada.")

    def _sincronizar_btn_medir(self) -> None:
        btn_medir = getattr(self.main_window, "btn_medir", None)
        if btn_medir is None or not hasattr(btn_medir, "setChecked"):
            return
        regua = getattr(self.main_window, "btn_regua", None)
        elipse = getattr(self.main_window, "btn_elipse", None)
        ativo = bool((regua and regua.isChecked()) or (elipse and elipse.isChecked()))
        btn_medir.blockSignals(True)
        btn_medir.setChecked(ativo)
        btn_medir.blockSignals(False)

    def on_crosshair_toggled(self, checked: bool) -> None:
        if checked:
            self._desativar_outras_ferramentas("btn_crosshair")
            self._ativar_ferramenta_no_store("Crosshair")
        else:
            self._restaurar_destaque_modo_normal_se_sem_ferramenta()
            self._restaurar_ferramenta_normal_no_store()
        coord_nav = getattr(self.main_window, "coordenador_navegacao", None)
        if coord_nav is not None and hasattr(coord_nav, "operador_crosshair"):
            if hasattr(coord_nav.operador_crosshair, "ator"):
                coord_nav.operador_crosshair.ator.SetVisibility(checked)
            for filtro in coord_nav.filtros_eventos.values():
                if hasattr(filtro, "modo_crosshair"):
                    filtro.modo_crosshair = checked
            self._renderizar_visoes_ativas(ignorar_3d=False)

    def on_regua_toggled(self, checked: bool) -> None:
        if checked:
            self._desativar_outras_ferramentas("btn_regua")
            self._ativar_ferramenta_no_store("Regua")
        else:
            self._restaurar_destaque_modo_normal_se_sem_ferramenta()
            self._restaurar_ferramenta_normal_no_store()
        self._sincronizar_btn_medir()
        coord_nav = getattr(self.main_window, "coordenador_navegacao", None)
        if coord_nav is not None:
            for filtro in coord_nav.filtros_eventos.values():
                if hasattr(filtro, "ferramenta_ativa"):
                    filtro.ferramenta_ativa = "Regua" if checked else "Normal"

    def on_elipse_toggled(self, checked: bool) -> None:
        if checked:
            self._desativar_outras_ferramentas("btn_elipse")
            self._ativar_ferramenta_no_store("Elipse")
        else:
            self._restaurar_destaque_modo_normal_se_sem_ferramenta()
            self._restaurar_ferramenta_normal_no_store()
        self._sincronizar_btn_medir()
        coord_nav = getattr(self.main_window, "coordenador_navegacao", None)
        if coord_nav is not None:
            for filtro in coord_nav.filtros_eventos.values():
                if hasattr(filtro, "ferramenta_ativa"):
                    filtro.ferramenta_ativa = "Elipse" if checked else "Normal"

    def on_reslice_toggled(self, checked: bool) -> None:
        if checked:
            self._desativar_outras_ferramentas("btn_reslice")
            self._ativar_ferramenta_no_store("Reslice")
        else:
            self._restaurar_destaque_modo_normal_se_sem_ferramenta()
            self._restaurar_ferramenta_normal_no_store()
        coord_nav = getattr(self.main_window, "coordenador_navegacao", None)
        if coord_nav is not None:
            for filtro in coord_nav.filtros_eventos.values():
                if hasattr(filtro, "ferramenta_ativa"):
                    filtro.ferramenta_ativa = "Reslice" if checked else "Normal"
            if hasattr(coord_nav, "operador_projecao") and coord_nav.operador_projecao:
                coord_nav.operador_projecao.set_reslice_ativo(checked)
            self._renderizar_visoes_ativas(ignorar_3d=False)

    def on_semente_toggled(self, checked: bool) -> None:
        if checked:
            self._desativar_outras_ferramentas("action_adicionar_semente")
            self._ativar_ferramenta_no_store("Semente")
        else:
            self._restaurar_ferramenta_normal_no_store()
        coord_nav = getattr(self.main_window, "coordenador_navegacao", None)
        if coord_nav is not None:
            for filtro in coord_nav.filtros_eventos.values():
                if hasattr(filtro, "ferramenta_ativa"):
                    filtro.ferramenta_ativa = "Semente" if checked else "Normal"

    def on_box_adjust_toggled(self, checked: bool) -> None:
        try:
            from vtkmodules.vtkCommonCore import vtkCommand
            from vtkmodules.vtkInteractionWidgets import vtkBoxWidget2, vtkWidgetEvent

            if checked:
                self._desativar_outras_ferramentas("action_caixa_recorte")
                self._ativar_ferramenta_no_store("CropBox")
            else:
                self._restaurar_ferramenta_normal_no_store()

            if hasattr(self.main_window, "action_caixa_recorte"):
                self.main_window.action_caixa_recorte.blockSignals(True)
                self.main_window.action_caixa_recorte.setChecked(checked)
                self.main_window.action_caixa_recorte.blockSignals(False)

            barra = self._obter_barra_contextual()
            if barra is not None and hasattr(barra, "btn_cubo"):
                barra.btn_cubo.blockSignals(True)
                barra.btn_cubo.setChecked(checked)
                barra.btn_cubo.blockSignals(False)

            nav = getattr(self.main_window, "coordenador_navegacao", None)
            if nav is None:
                return
            if checked and hasattr(nav, "garantir_3d_inicializado"):
                nav.garantir_3d_inicializado()

            if hasattr(nav, "filtros_eventos"):
                for filtro in nav.filtros_eventos.values():
                    if hasattr(filtro, "ferramenta_ativa"):
                        if checked:
                            filtro.ferramenta_ativa = "CropBox"
                        elif filtro.ferramenta_ativa == "CropBox":
                            filtro.ferramenta_ativa = "Normal"

            if hasattr(nav, "navegador_3d") and nav.navegador_3d is not None:
                if hasattr(nav.navegador_3d, "mostrar_caixa_recorte"):
                    nav.navegador_3d.mostrar_caixa_recorte(checked)

                rep_compartilhada = getattr(nav.navegador_3d, "crop_representation", None)
                if rep_compartilhada is None:
                    return

                layout_ativo = getattr(self.main_window.coordenador_exibicao, "widget_layout_ativo", None)
                visoes = getattr(layout_ativo, "visoes", {}) if layout_ativo else {}

                def renderizar_todas_as_telas(_obj: Any, _event: Any) -> None:
                    for visao in visoes.values():
                        if hasattr(visao, "interactor") and visao.interactor and visao.interactor.GetRenderWindow():
                            visao.interactor.GetRenderWindow().Render()

                if not hasattr(nav.navegador_3d, "crop_obs_id"):
                    if hasattr(nav.navegador_3d, "crop_widget") and nav.navegador_3d.crop_widget:
                        nav.navegador_3d.crop_obs_id = nav.navegador_3d.crop_widget.AddObserver(
                            "InteractionEvent", renderizar_todas_as_telas
                        )

                nav2d = getattr(nav, "navegador_2d", None)
                if nav2d:
                    if not hasattr(nav2d, "crop_widgets"):
                        nav2d.crop_widgets = {}

                    for nome in ["Axial", "Coronal", "Sagital"]:
                        if nome in visoes:
                            if not visoes[nome].isHidden() and hasattr(visoes[nome], "garantir_interactor_inicializado"):
                                visoes[nome].garantir_interactor_inicializado()
                            if nome not in nav2d.crop_widgets:
                                bw = vtkBoxWidget2()
                                translator = bw.GetEventTranslator()
                                translator.SetTranslation(vtkCommand.RightButtonPressEvent, vtkWidgetEvent.NoEvent)
                                translator.SetTranslation(vtkCommand.RightButtonReleaseEvent, vtkWidgetEvent.NoEvent)
                                bw.SetInteractor(visoes[nome].interactor)
                                bw.SetRepresentation(rep_compartilhada)
                                bw.SetRotationEnabled(False)
                                bw.AddObserver(vtkCommand.InteractionEvent, renderizar_todas_as_telas)
                                nav2d.crop_widgets[nome] = bw

                            if checked:
                                nav2d.crop_widgets[nome].EnabledOn()
                            else:
                                nav2d.crop_widgets[nome].EnabledOff()

                renderizar_todas_as_telas(None, None)
        except Exception:
            logger.exception("Erro ao ajustar caixa de recorte 3D")

    def on_box_apply_clicked(self) -> None:
        try:
            nav = getattr(self.main_window, "coordenador_navegacao", None)
            if nav is None:
                return
            if hasattr(nav, "navegador_3d") and nav.navegador_3d is not None:
                if hasattr(nav.navegador_3d, "aplicar_recorte_caixa"):
                    nav.navegador_3d.aplicar_recorte_caixa()
            self.on_box_adjust_toggled(False)
        except Exception:
            logger.exception("Erro ao aplicar recorte da caixa 3D")

    def on_box_reset_clicked(self) -> None:
        try:
            nav = getattr(self.main_window, "coordenador_navegacao", None)
            if nav is None:
                return
            if hasattr(nav, "navegador_3d") and nav.navegador_3d is not None:
                if hasattr(nav.navegador_3d, "resetar_recorte"):
                    nav.navegador_3d.resetar_recorte()
            self.on_box_adjust_toggled(False)
        except Exception:
            logger.exception("Erro ao resetar recorte da caixa 3D")

    def on_bisturi_toggled(self, checked: bool) -> None:
        try:
            if checked:
                self._desativar_outras_ferramentas("action_bisturi_desenhar")
                self._ativar_ferramenta_no_store("Bisturi")
            else:
                self._restaurar_ferramenta_normal_no_store()

            if hasattr(self.main_window, "action_bisturi_desenhar"):
                self.main_window.action_bisturi_desenhar.blockSignals(True)
                self.main_window.action_bisturi_desenhar.setChecked(checked)
                self.main_window.action_bisturi_desenhar.blockSignals(False)

            barra = self._obter_barra_contextual()
            if barra is not None and hasattr(barra, "btn_bisturi"):
                barra.btn_bisturi.blockSignals(True)
                barra.btn_bisturi.setChecked(checked)
                barra.btn_bisturi.blockSignals(False)

            nav = getattr(self.main_window, "coordenador_navegacao", None)
            if nav is None:
                return
            if checked and hasattr(nav, "garantir_3d_inicializado"):
                nav.garantir_3d_inicializado()

            if hasattr(nav, "filtros_eventos"):
                for filtro in nav.filtros_eventos.values():
                    if hasattr(filtro, "ferramenta_ativa"):
                        if checked:
                            filtro.ferramenta_ativa = "Bisturi"
                        elif filtro.ferramenta_ativa == "Bisturi":
                            filtro.ferramenta_ativa = "Normal"
                            if hasattr(filtro, "limpar_bisturi_tela"):
                                filtro.limpar_bisturi_tela(render=True)
            if not checked and hasattr(nav, "limpar_bisturi_todas_telas"):
                nav.limpar_bisturi_todas_telas(render=True)
        except Exception:
            logger.exception("Erro ao alternar bisturi 3D")

    def on_bisturi_aplicar_clicked(self, cortar_fora: bool = False) -> None:
        try:
            nav = getattr(self.main_window, "coordenador_navegacao", None)
            if nav is None:
                return
            if hasattr(nav, "garantir_3d_inicializado"):
                nav.garantir_3d_inicializado()
            if hasattr(nav, "aplicar_bisturi"):
                nav.aplicar_bisturi(cortar_fora)
            self.on_bisturi_toggled(False)
        except Exception:
            logger.exception("Erro ao aplicar corte do bisturi 3D")

    def on_bisturi_reset_clicked(self) -> None:
        try:
            nav = getattr(self.main_window, "coordenador_navegacao", None)
            if nav is None:
                return
            if hasattr(nav, "resetar_bisturi"):
                nav.resetar_bisturi()
        except Exception:
            logger.exception("Erro ao resetar bisturi 3D")
