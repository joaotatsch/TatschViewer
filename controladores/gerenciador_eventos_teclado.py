# -*- coding: utf-8 -*-
"""
Filtro global de teclado e atalhos clínicos (ergonomia estilo OHIF):
- Guarda de foco: nunca intercepta teclas quando o usuário digita em QLineEdit/QSpinBox/QTextEdit.
- Atalhos: 1–6 (presets), W/Z/P (modo esquerdo), C (crosshair), L (régua), E (elipse),
  M (MIP toggle), S (sync scroll), O (overlays), R / Shift+R (reset câmera/geral),
  Space (maximizar viewport), Tab (recolher Study Browser), Esc (cancelar ferramenta),
  ? (guia de atalhos), ↑/↓ (1 ou 3 fatias), PgUp/PgDn (10 fatias).
"""
from __future__ import annotations

from typing import Any, Optional

from PyQt6.QtCore import QEvent, QObject, Qt
from PyQt6.QtWidgets import (
    QAbstractSpinBox,
    QApplication,
    QComboBox,
    QLineEdit,
    QPlainTextEdit,
    QTextEdit,
)

from core.protocols import ViewerShellProtocol
from core.viewer_store import ViewerStore
from ui.config_presets import ATALHOS_PRESETS, obter_atalhos_para_modalidade

_MAPA_TECLAS_DIGITO = {
    Qt.Key.Key_1: "1",
    Qt.Key.Key_2: "2",
    Qt.Key.Key_3: "3",
    Qt.Key.Key_4: "4",
    Qt.Key.Key_5: "5",
    Qt.Key.Key_6: "6",
}


def _widget_em_edicao_texto() -> bool:
    """Retorna True se o widget focado estiver recebendo digitação de texto/números."""
    fw = QApplication.focusWidget()
    if fw is None:
        return False
    if isinstance(fw, (QLineEdit, QTextEdit, QPlainTextEdit, QAbstractSpinBox)):
        return True
    if isinstance(fw, QComboBox) and fw.isEditable():
        return True
    return False


class FiltroTeclado(QObject):
    def __init__(
        self,
        main_window: ViewerShellProtocol,
        store: Optional[ViewerStore] = None,
    ) -> None:
        super().__init__(main_window if isinstance(main_window, QObject) else None)
        self.main_window: ViewerShellProtocol = main_window
        store_attr = getattr(main_window, "store", None)
        self.store: ViewerStore = store if store is not None else (
            store_attr if isinstance(store_attr, ViewerStore) else ViewerStore()
        )
        self._atlas_space_peek: bool = False

    def _navegar_fatias_teclado(self, incremento: int, step: int) -> bool:
        try:
            quadrante = getattr(self.main_window, "active_quadrante", None)
            coord_nav = getattr(self.main_window, "coordenador_navegacao", None)
            if quadrante is None or coord_nav is None:
                return False

            nav = coord_nav.navegador_2d
            nome_visao_raw = quadrante.nome
            nome_visao_cap = quadrante.nome.capitalize()

            plane = nav.planos.get(nome_visao_raw) or nav.planos.get(nome_visao_cap)
            visao_chave = nome_visao_raw if nome_visao_raw in nav.planos else nome_visao_cap
            if plane is None and len(nav.planos) > 0:
                visao_chave, plane = next(iter(nav.planos.items()))

            vol = (
                nav.obter_volume_visao(visao_chave)
                if hasattr(nav, "obter_volume_visao")
                else nav.volume_ativo
            )
            if plane is None or vol is None:
                return False

            spacing = vol.GetSpacing()
            normal = plane.GetNormal()
            esp = abs(normal[0] * spacing[0]) + abs(normal[1] * spacing[1]) + abs(normal[2] * spacing[2])
            delta_mm = incremento * step * esp

            if hasattr(nav, "empurrar_plano_limitado"):
                nav.empurrar_plano_limitado(plane, delta_mm, vol)
            else:
                plane.Push(delta_mm)

            if hasattr(nav, "atualizar_bussola"):
                nav.atualizar_bussola()

            op_proj = getattr(coord_nav, "operador_projecao", None)
            if op_proj:
                p = nav.planos
                if "Sagital" in p and "Coronal" in p and "Axial" in p:
                    op_proj.atualizar_linhas(
                        p["Sagital"].GetOrigin()[0],
                        p["Coronal"].GetOrigin()[1],
                        p["Axial"].GetOrigin()[2],
                        p,
                    )

            cm = getattr(coord_nav, "coordenador_medidas", None)
            if cm is not None and hasattr(cm, "verificar_visibilidade"):
                cm.verificar_visibilidade(visao_chave, plane.GetOrigin(), plane.GetNormal())

            if hasattr(nav, "atualizar_overlays_viewport"):
                nav.atualizar_overlays_viewport(visao_chave)

            if hasattr(quadrante, "sincronizar_scrollbar"):
                quadrante.sincronizar_scrollbar(plane, vol)

            layout_ativo = getattr(self.main_window.coordenador_exibicao, "widget_layout_ativo", None)
            for q in getattr(layout_ativo, "visoes", {}).values():
                if hasattr(q, "interactor") and q.interactor and q.interactor.GetRenderWindow():
                    q.interactor.GetRenderWindow().Render()
            return True
        except RuntimeError:
            self.main_window.active_quadrante = None
            return False

    def eventFilter(self, obj: Optional[QObject], event: Optional[QEvent]) -> bool:
        if event is None:
            return False
        ev: Any = event

        # 1. Rastreia clique do mouse para destacar visualmente o viewport focado
        if ev.type() == QEvent.Type.MouseButtonPress:
            parent_widget: Any = obj
            while parent_widget:
                if type(parent_widget).__name__ == "QuadranteVisualizador":
                    gl = getattr(self.main_window, "gerenciador_layouts", None)
                    if gl is not None and hasattr(gl, "definir_quadrante_ativo"):
                        gl.definir_quadrante_ativo(parent_widget)
                    elif hasattr(self.main_window, "active_quadrante"):
                        self.main_window.active_quadrante = parent_widget
                    break
                if hasattr(parent_widget, "parent"):
                    parent_widget = parent_widget.parent()
                else:
                    break

        # 2. Libera flags de arraste globais no MouseButtonRelease
        if ev.type() == QEvent.Type.MouseButtonRelease:
            coord = getattr(self.main_window, "coordenador_navegacao", None)
            if coord is not None and hasattr(coord, "filtros_eventos") and coord.filtros_eventos:
                for filtro in coord.filtros_eventos.values():
                    filtro.arrastando_janelamento = False
                    filtro.arrastando_rotacao = False
                    filtro.arrastando_crosshair = False
                    filtro.arrastando_zoom = False
                    filtro.arrastando_pan = False
                    filtro.alvo_reslice = None
                    if getattr(filtro, "alvo_arraste", None):
                        filtro.alvo_arraste = None
                        if hasattr(filtro, "interactor") and filtro.interactor:
                            try:
                                filtro.interactor.setCursor(Qt.CursorShape.ArrowCursor)
                            except Exception:
                                pass

        # 3. Soltar Espaço restaura overlay do Atlas após piscar imagem pura
        if ev.type() == QEvent.Type.KeyRelease:
            if self._atlas_space_peek and ev.key() == Qt.Key.Key_Space and not ev.isAutoRepeat():
                self._atlas_space_peek = False
                ga = getattr(self.main_window, "gerenciador_atlas", None)
                if ga is not None and hasattr(ga, "definir_piscar_temporario"):
                    ga.definir_piscar_temporario(False)
                return True

        # 4. Atalhos clínicos de teclado (com guarda de foco em widgets de texto)
        if ev.type() == QEvent.Type.KeyPress:
            if _widget_em_edicao_texto():
                return False

            # Ignora atalhos se um QDialog modal (ex.: Ajuda, DSA Lenta, Exportação) estiver aberto
            active_modal = QApplication.activeModalWidget()
            if active_modal is not None and active_modal is not self.main_window:
                return False

            key = ev.key()
            mods = ev.modifiers()
            sem_ctrl_alt = not (mods & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier))

            if key == Qt.Key.Key_Space and self._atlas_space_peek:
                return True

            # Navegação de fatias: ↑/↓ (1 ou 3 fatias) e PageUp/PageDown (10 fatias)
            if key in (Qt.Key.Key_Up, Qt.Key.Key_Down):
                step = 3 if ev.isAutoRepeat() else 1
                incremento = -1 if key == Qt.Key.Key_Up else 1
                if self._navegar_fatias_teclado(incremento, step):
                    return True
                return False

            if key in (Qt.Key.Key_PageUp, Qt.Key.Key_PageDown):
                incremento = -1 if key == Qt.Key.Key_PageUp else 1
                if self._navegar_fatias_teclado(incremento, 10):
                    return True
                return False

            if ev.isAutoRepeat():
                return False

            gf = getattr(self.main_window, "gerenciador_ferramentas", None)
            gl = getattr(self.main_window, "gerenciador_layouts", None)
            ga = getattr(self.main_window, "gerenciador_atlas", None)
            atlas_ativo = ga is not None and getattr(ga, "ativo", False) is True

            # Esc: cancelar ferramenta modal ativa
            if key == Qt.Key.Key_Escape:
                if gf is not None and hasattr(gf, "cancelar_ferramenta_ativa"):
                    if gf.cancelar_ferramenta_ativa():
                        return True
                return False

            if not sem_ctrl_alt:
                return super().eventFilter(obj, event)

            # 1–6: Presets clínicos unificados (adaptados dinamicamente para CT ou RM)
            if key in _MAPA_TECLAS_DIGITO:
                prop_ref = getattr(self.main_window, "_prop_dicom_ref", None)
                mod_ativa = str(
                    (self.store.active_metadata.get("Modality") if self.store.active_metadata else None)
                    or (prop_ref.get("Modality") if isinstance(prop_ref, dict) else None)
                    or "CT"
                )
                chave_preset = obter_atalhos_para_modalidade(mod_ativa).get(_MAPA_TECLAS_DIGITO[key])
                if chave_preset and gf is not None:
                    gf.on_preset_changed(chave_preset)
                    return True

            # W / Z / P: modo do botão esquerdo
            if key == Qt.Key.Key_W and gf is not None:
                gf.definir_modo_interacao_esquerdo("W")
                return True
            if key == Qt.Key.Key_Z and gf is not None:
                gf.definir_modo_interacao_esquerdo("Z")
                return True
            if key == Qt.Key.Key_P and gf is not None:
                gf.definir_modo_interacao_esquerdo("P")
                return True

            # C: Crosshair toggle
            if key == Qt.Key.Key_C:
                btn_c = getattr(self.main_window, "btn_crosshair", None)
                if btn_c is not None and hasattr(btn_c, "setChecked"):
                    btn_c.setChecked(not btn_c.isChecked())
                    return True

            # L: Régua linear toggle
            if key == Qt.Key.Key_L:
                btn_l = getattr(self.main_window, "btn_regua", None)
                if btn_l is not None and hasattr(btn_l, "setChecked"):
                    btn_l.setChecked(not btn_l.isChecked())
                    return True

            # E: Elipse ROI toggle
            if key == Qt.Key.Key_E:
                btn_e = getattr(self.main_window, "btn_elipse", None)
                if btn_e is not None and hasattr(btn_e, "setChecked"):
                    btn_e.setChecked(not btn_e.isChecked())
                    return True

            # M: MIP rápido toggle
            if key == Qt.Key.Key_M and gf is not None:
                gf.alternar_mip_rapido()
                return True

            # S: Sync scroll toggle
            if key == Qt.Key.Key_S:
                btn_s = getattr(self.main_window, "btn_sync_scroll", None)
                if btn_s is not None and hasattr(btn_s, "setChecked"):
                    btn_s.setChecked(not btn_s.isChecked())
                    return True
                if gl is not None:
                    gl.on_sync_scroll_toggled(not gl.sincronizacao_ativa)
                    return True

            # O: Toggle overlays 4 cantos
            if key == Qt.Key.Key_O and gl is not None:
                atual = bool(getattr(self.main_window, "overlays_visiveis", True))
                gl.aplicar_visibilidade_overlays(not atual)
                return True

            # A: Alternar visibilidade do overlay do Atlas quando aberto
            if key == Qt.Key.Key_A and atlas_ativo and ga is not None and hasattr(ga, "definir_visibilidade_overlay"):
                ga.definir_visibilidade_overlay(None)
                return True

            # R / Shift+R: Reset câmera do viewport ativo / Reset geral
            if key == Qt.Key.Key_R and gf is not None:
                reset_geral = bool(mods & Qt.KeyboardModifier.ShiftModifier)
                gf.resetar_camera_ativo(reset_geral=reset_geral)
                return True

            # Space: Segurar para piscar imagem pura quando Atlas está aberto, senão maximizar viewport
            if key == Qt.Key.Key_Space:
                if atlas_ativo and ga is not None and hasattr(ga, "definir_piscar_temporario"):
                    self._atlas_space_peek = True
                    ga.definir_piscar_temporario(True)
                    return True
                if gl is not None and gl.alternar_maximizacao_ativo():
                    return True

            # Tab: Recolher / expandir painel lateral (Study Browser)
            if key == Qt.Key.Key_Tab:
                dock = getattr(self.main_window, "dock_series", None)
                if dock is not None:
                    dock.setVisible(not dock.isVisible())
                    return True

            # ?: Abrir diálogo de atalhos clínicos
            if key == Qt.Key.Key_Question or ev.text() == "?":
                if hasattr(self.main_window, "mostrar_atalhos_clinicos"):
                    self.main_window.mostrar_atalhos_clinicos()
                    return True

        return super().eventFilter(obj, event)
