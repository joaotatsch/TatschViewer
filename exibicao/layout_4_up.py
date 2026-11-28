# -*- coding: utf-8 -*-
"""
Módulo de coordenação dos modos de exibição MPR (1-up, 3-up 1+2 assimétrico, 4-up e 3D)
e do widget de viewport `QuadranteVisualizador` com foco visual e Drag & Drop explícito.
"""
from __future__ import annotations

import json
import os
from typing import Any, Dict, List, Optional

from PyQt6.QtCore import QEvent, QObject, Qt
from PyQt6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollBar,
    QWidget,
)
from vtkmodules.qt.QVTKRenderWindowInteractor import QVTKRenderWindowInteractor
from vtkmodules.vtkInteractionStyle import vtkInteractorStyleImage
from vtkmodules.vtkRenderingCore import vtkRenderer

from core.vtk_bootstrap import bootstrap_vtk_factories
from ui.study_browser import SERIES_MIME_TYPE
from ui.textos_e_estilos import QSS_SCROLLBAR_VIEWPORT

_QSS_VIEWPORT_MICRO_BTN = (
    "QPushButton {"
    "  background-color: rgba(18, 23, 32, 210);"
    "  color: #cfd8e6;"
    "  border: 1px solid #354155;"
    "  border-radius: 4px;"
    "  font-size: 12px;"
    "  font-weight: 700;"
    "  padding: 0px;"
    "}"
    "QPushButton:hover {"
    "  background-color: #007acc;"
    "  border-color: #24a0ed;"
    "  color: #ffffff;"
    "}"
)


class QuadranteVisualizador(QFrame):
    """
    Encapsula um `QVTKRenderWindowInteractor`, scrollbar de fatia, badge do plano,
    micro-botões sutis no hover (`↺` Resetar Câmera e `⛶` Maximizar/Restaurar)
    e destaque visual de borda quando o viewport está ativo/focado.
    """

    def __init__(self, nome: str, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        bootstrap_vtk_factories()
        self.nome = nome
        self._ativo: bool = False
        self._overlay_visivel: bool = True
        self._interactor_inicializado: bool = False

        self.setObjectName("viewport_quadrante")
        self.set_ativo(False)

        self.layout_hbox = QHBoxLayout(self)
        self.layout_hbox.setContentsMargins(2, 2, 2, 2)
        self.layout_hbox.setSpacing(2)

        self.interactor = QVTKRenderWindowInteractor(self)
        self.layout_hbox.addWidget(self.interactor, stretch=1)

        self.scrollbar = QScrollBar(Qt.Orientation.Vertical, self)
        self.scrollbar.setStyleSheet(QSS_SCROLLBAR_VIEWPORT)
        self.scrollbar.setMinimum(0)
        self.scrollbar.setMaximum(0)
        self.scrollbar.valueChanged.connect(self._on_scrollbar_changed)
        if "3D" in nome.upper():
            self.scrollbar.hide()
        self.layout_hbox.addWidget(self.scrollbar)

        self.renderer = vtkRenderer()
        self.interactor.GetRenderWindow().AddRenderer(self.renderer)
        self.renderer.SetBackground(0.04, 0.045, 0.055)

        self.setAcceptDrops(True)
        style = vtkInteractorStyleImage()
        self.interactor.SetInteractorStyle(style)

        # Badge compacto de plano (QSS válido sem chaves duplicadas)
        self.label = QLabel(nome, self)
        bg_color = "rgba(24, 29, 38, 215)"
        text_color = "#e4e8ef"
        if "AXIAL" in nome.upper():
            bg_color = "rgba(220, 68, 55, 220)"
            text_color = "#ffffff"
        elif "CORONAL" in nome.upper():
            bg_color = "rgba(36, 138, 224, 220)"
            text_color = "#ffffff"
        elif "SAGITAL" in nome.upper():
            bg_color = "rgba(241, 196, 15, 225)"
            text_color = "#111111"

        self.label.setStyleSheet(
            f"QLabel {{ color: {text_color}; background-color: {bg_color}; "
            "border: 1px solid #0b0d11; border-radius: 4px; padding: 2px 8px; "
            "font-family: 'Segoe UI', Arial, sans-serif; font-weight: 700; font-size: 10px; }"
        )
        self.label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

        # Micro-botões sutis no hover (canto superior direito): Resetar Câmera (↺) e Maximizar/Restaurar (⛶)
        self._hover_controls = QWidget(self)
        self._hover_controls.setObjectName("viewport_hover_controls")
        lay_hover = QHBoxLayout(self._hover_controls)
        lay_hover.setContentsMargins(0, 0, 0, 0)
        lay_hover.setSpacing(4)

        self.btn_hover_reset = QPushButton("↺", self._hover_controls)
        self.btn_hover_reset.setFixedSize(24, 24)
        self.btn_hover_reset.setToolTip("Resetar Câmera (R)")
        self.btn_hover_reset.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_hover_reset.setStyleSheet(_QSS_VIEWPORT_MICRO_BTN)
        self.btn_hover_reset.clicked.connect(self._on_hover_reset_clicked)

        self.btn_hover_max = QPushButton("⛶", self._hover_controls)
        self.btn_hover_max.setFixedSize(24, 24)
        self.btn_hover_max.setToolTip("Maximizar / Restaurar (Espaço)")
        self.btn_hover_max.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_hover_max.setStyleSheet(_QSS_VIEWPORT_MICRO_BTN)
        self.btn_hover_max.clicked.connect(self._on_hover_max_clicked)

        lay_hover.addWidget(self.btn_hover_reset)
        lay_hover.addWidget(self.btn_hover_max)
        self._hover_controls.adjustSize()
        self._hover_controls.hide()

    def _posicionar_widgets_flutuantes(self) -> None:
        self.label.adjustSize()
        # Margem consistente acima das 2 linhas do HUD inferior-esquerdo em todos os viewports
        self.label.move(12, max(8, self.height() - self.label.height() - 54))
        self.label.raise_()

        self._hover_controls.adjustSize()
        sb_w = self.scrollbar.width() + 4 if not self.scrollbar.isHidden() else 4
        x_hover = max(8, self.width() - self._hover_controls.width() - sb_w - 6)
        self._hover_controls.move(x_hover, 8)
        self._hover_controls.raise_()

    def _on_hover_reset_clicked(self) -> None:
        main_window: Any = self.window()
        if hasattr(main_window, "gerenciador_layouts") and main_window.gerenciador_layouts:
            main_window.gerenciador_layouts.definir_quadrante_ativo(self)
        if hasattr(main_window, "gerenciador_ferramentas") and main_window.gerenciador_ferramentas:
            main_window.gerenciador_ferramentas.resetar_camera_ativo(reset_geral=False)

    def _on_hover_max_clicked(self) -> None:
        pai: Any = self.parentWidget()
        if pai is not None and hasattr(pai, "alternar_maximizacao"):
            pai.alternar_maximizacao(self)

    def enterEvent(self, event: Any) -> None:
        super().enterEvent(event)
        self._posicionar_widgets_flutuantes()
        self._hover_controls.show()
        self._hover_controls.raise_()

    def leaveEvent(self, event: Any) -> None:
        super().leaveEvent(event)
        self._hover_controls.hide()
        main_window: Any = self.window()
        coord = getattr(main_window, "coordenador_navegacao", None)
        nav2d = getattr(coord, "navegador_2d", None) if coord is not None else None
        if nav2d is not None and hasattr(nav2d, "limpar_cursor_viewport"):
            chave = self.nome if self.nome in nav2d.renderers_2d else self.nome.capitalize()
            if chave in nav2d.renderers_2d and nav2d.limpar_cursor_viewport(chave):
                rw = self.interactor.GetRenderWindow() if hasattr(self, "interactor") else None
                if rw is not None:
                    try:
                        rw.Render()
                    except Exception:
                        pass

    def set_ativo(self, ativo: bool) -> None:
        self._ativo = bool(ativo)
        if self._ativo:
            self.setStyleSheet(
                "QFrame#viewport_quadrante { background-color: #090b0e; border: 2px solid #00a8ff; border-radius: 3px; }"
            )
        else:
            self.setStyleSheet(
                "QFrame#viewport_quadrante { background-color: #090b0e; border: 1px solid #222936; border-radius: 3px; }"
            )

    def is_ativo(self) -> bool:
        return self._ativo

    def is_interactor_inicializado(self) -> bool:
        return self._interactor_inicializado

    def garantir_interactor_inicializado(self) -> None:
        """Inicializa o contexto OpenGL do interactor VTK sob demanda (apenas quando visível)."""
        if not self._interactor_inicializado:
            self.interactor.Initialize()
            self._interactor_inicializado = True

    def set_overlay_visivel(self, visivel: bool) -> None:
        self._overlay_visivel = bool(visivel)
        self.label.setVisible(self._overlay_visivel)

    def dragEnterEvent(self, event: Any) -> None:
        mime = event.mimeData()
        if mime.hasFormat(SERIES_MIME_TYPE) or mime.hasUrls():
            event.acceptProposedAction()
            return
        event.acceptProposedAction()

    def dropEvent(self, event: Any) -> None:
        main_window: Any = self.window()
        mime = event.mimeData()

        # 1. Drag & Drop explícito via QMimeData com series_key (sem depender de currentItem)
        if mime.hasFormat(SERIES_MIME_TYPE):
            try:
                raw = bytes(mime.data(SERIES_MIME_TYPE)).decode("utf-8")
                payload = json.loads(raw)
                series_key = str(payload.get("series_key") or payload.get("id") or "")
                dados: Optional[Dict[str, Any]] = None
                if series_key and hasattr(main_window, "list_series") and hasattr(
                    main_window.list_series, "resolver_serie_por_key"
                ):
                    dados = main_window.list_series.resolver_serie_por_key(series_key)
                if dados and hasattr(main_window, "gerenciador_arquivos"):
                    main_window.gerenciador_arquivos.carregar_serie_no_quadrante(dados, self)
                    event.acceptProposedAction()
                    return
            except Exception:
                pass

        # 2. Drop externo do SO (pasta DICOM, .zip, .nrrd, .nii.gz) delega à janela principal
        if mime.hasUrls():
            for url in mime.urls():
                path = url.toLocalFile()
                if path and (os.path.isdir(path) or path.lower().endswith((".zip", ".nrrd", ".nii.gz"))):
                    main_window.dropEvent(event)
                    return

        # 3. Fallback legado (caso algum widget externo arraste sem SERIES_MIME_TYPE)
        if hasattr(main_window, "list_series") and main_window.list_series is not None:
            item = main_window.list_series.currentItem()
            if item:
                dados_fallback = item.data(Qt.ItemDataRole.UserRole)
                if hasattr(main_window, "gerenciador_arquivos"):
                    main_window.gerenciador_arquivos.carregar_serie_no_quadrante(dados_fallback, self)
        event.acceptProposedAction()

    def resizeEvent(self, event: Any) -> None:
        super().resizeEvent(event)
        self._posicionar_widgets_flutuantes()
        main_window: Any = self.window()
        coord = getattr(main_window, "coordenador_navegacao", None)
        nav2d = getattr(coord, "navegador_2d", None) if coord is not None else None
        if nav2d is not None and hasattr(nav2d, "atualizar_largura_viewport"):
            chave = self.nome if self.nome in nav2d.renderers_2d else self.nome.capitalize()
            if chave in nav2d.renderers_2d:
                nav2d.atualizar_largura_viewport(chave, self.interactor.width())

    def _on_scrollbar_changed(self, value: int) -> None:
        if self.scrollbar.signalsBlocked():
            return

        main_window: Any = self.window()
        if not hasattr(main_window, "coordenador_navegacao") or not main_window.coordenador_navegacao:
            return

        if "3D" in self.nome.upper():
            return

        coord = main_window.coordenador_navegacao
        nav = coord.navegador_2d
        nome_visao_raw = self.nome
        nome_visao_cap = self.nome.capitalize()
        plane = nav.planos.get(nome_visao_raw) or nav.planos.get(nome_visao_cap)
        visao_chave = nome_visao_raw if nome_visao_raw in nav.planos else nome_visao_cap

        if not plane:
            if len(nav.planos) > 0:
                visao_chave, plane = next(iter(nav.planos.items()))
            else:
                return
        if not nav.volume_ativo:
            return

        bounds = nav.volume_ativo.GetBounds()
        dims = nav.volume_ativo.GetDimensions()

        normal = plane.GetNormal()
        axis = 0 if abs(normal[0]) > 0.5 else (1 if abs(normal[1]) > 0.5 else 2)
        b_min = axis * 2
        b_max = axis * 2 + 1

        if dims[axis] <= 1:
            new_pos = bounds[b_min]
        else:
            new_pos = bounds[b_min] + value * (bounds[b_max] - bounds[b_min]) / (dims[axis] - 1)

        current_origin = list(plane.GetOrigin())
        current_origin[axis] = new_pos
        plane.SetOrigin(current_origin)

        # Atualiza linhas MIP/Reslice, medidas por fatia e HUD de fatia
        if hasattr(coord, "operador_projecao") and coord.operador_projecao:
            p = nav.planos
            if "Sagital" in p and "Coronal" in p and "Axial" in p:
                coord.operador_projecao.atualizar_linhas(
                    p["Sagital"].GetOrigin()[0],
                    p["Coronal"].GetOrigin()[1],
                    p["Axial"].GetOrigin()[2],
                    p,
                )

        if hasattr(coord, "coordenador_medidas") and coord.coordenador_medidas:
            coord.coordenador_medidas.verificar_visibilidade(
                visao_chave, plane.GetOrigin(), plane.GetNormal()
            )

        if hasattr(nav, "atualizar_overlays_viewport"):
            nav.atualizar_overlays_viewport(visao_chave)

        for q in main_window.coordenador_exibicao.widget_layout_ativo.visoes.values():
            if hasattr(q, "interactor") and q.interactor and q.interactor.GetRenderWindow():
                q.interactor.GetRenderWindow().Render()

    def sincronizar_scrollbar(self, plane: Any, nav_volume_ativo: Any) -> None:
        if not hasattr(self, "scrollbar") or self.scrollbar.isHidden():
            return

        normal = plane.GetNormal()
        axis = 0 if abs(normal[0]) > 0.5 else (1 if abs(normal[1]) > 0.5 else 2)
        b_min = axis * 2
        b_max = axis * 2 + 1

        bounds = nav_volume_ativo.GetBounds()
        dims = nav_volume_ativo.GetDimensions()

        if self.scrollbar.maximum() != max(0, dims[axis] - 1):
            self.scrollbar.setMinimum(0)
            self.scrollbar.setMaximum(max(0, dims[axis] - 1))

        plane_pos = plane.GetOrigin()[axis]
        if bounds[b_max] > bounds[b_min] and dims[axis] > 1:
            idx = int(round((plane_pos - bounds[b_min]) / (bounds[b_max] - bounds[b_min]) * (dims[axis] - 1)))
        else:
            idx = 0

        idx = max(0, min(idx, max(0, dims[axis] - 1)))

        self.scrollbar.blockSignals(True)
        self.scrollbar.setValue(idx)
        self.scrollbar.blockSignals(False)


class FiltroDuploClique(QObject):
    def __init__(self, layout_widget: Any, quadrante: QuadranteVisualizador) -> None:
        super().__init__(layout_widget)
        self.layout_widget = layout_widget
        self.quadrante = quadrante

    def eventFilter(self, obj: Optional[QObject], event: Optional[QEvent]) -> bool:
        if event is None:
            return False
        if event.type() == QEvent.Type.MouseButtonPress:
            main_window: Any = self.layout_widget.window()
            if hasattr(main_window, "gerenciador_layouts") and main_window.gerenciador_layouts:
                main_window.gerenciador_layouts.definir_quadrante_ativo(self.quadrante)
            elif hasattr(main_window, "active_quadrante"):
                main_window.active_quadrante = self.quadrante

        if event.type() == QEvent.Type.MouseButtonDblClick:
            ev_mouse: Any = event
            if ev_mouse.button() == Qt.MouseButton.LeftButton:
                self.layout_widget.alternar_maximizacao(self.quadrante)
                return True
        return False


class Layout4Up(QWidget):
    """
    Coordenador de modos MPR:
    - `1-up`: Axial em tela cheia
    - `3-up`: Assimétrico 1+2 (Axial 50% esquerdo inteiro + Coronal/Sagital empilhados à direita, sem espaço vazio)
    - `4-up`: Grade 2x2 (Axial, 3D, Coronal, Sagital)
    - `3d`: Reconstrução 3D em tela cheia
    """

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.layout_grade = QGridLayout(self)
        self.layout_grade.setContentsMargins(2, 2, 2, 2)
        self.layout_grade.setSpacing(4)

        self.visoes: Dict[str, QuadranteVisualizador] = {}
        self.quadrante_maximizado: Optional[QuadranteVisualizador] = None
        self.modo_atual: str = "4-up"
        self.filtros: List[FiltroDuploClique] = []
        self.inicializar_telas()

    def inicializar_telas(self) -> None:
        self.visoes["Axial"] = QuadranteVisualizador("AXIAL", self)
        self.visoes["Sagital"] = QuadranteVisualizador("SAGITAL", self)
        self.visoes["Coronal"] = QuadranteVisualizador("CORONAL", self)
        self.visoes["3D"] = QuadranteVisualizador("3D RECONSTRUCTION", self)

        self._posicionar_grade_padrao()

        for visao in self.visoes.values():
            # Inicialização lazy de contexto OpenGL: não chama Initialize() em telas ainda ocultas
            filtro = FiltroDuploClique(self, visao)
            visao.interactor.installEventFilter(filtro)
            self.filtros.append(filtro)

    def _limpar_grade(self) -> None:
        for v in self.visoes.values():
            self.layout_grade.removeWidget(v)

    def _posicionar_grade_padrao(self) -> None:
        self._limpar_grade()
        self.layout_grade.addWidget(self.visoes["Axial"], 0, 0)
        self.layout_grade.addWidget(self.visoes["3D"], 0, 1)
        self.layout_grade.addWidget(self.visoes["Coronal"], 1, 0)
        self.layout_grade.addWidget(self.visoes["Sagital"], 1, 1)
        self.layout_grade.setRowStretch(0, 1)
        self.layout_grade.setRowStretch(1, 1)
        self.layout_grade.setColumnStretch(0, 1)
        self.layout_grade.setColumnStretch(1, 1)

    def alternar_maximizacao(self, quadrante: QuadranteVisualizador) -> None:
        if self.quadrante_maximizado is None:
            self._limpar_grade()
            for v in self.visoes.values():
                if v is not quadrante:
                    v.hide()
            self.layout_grade.addWidget(quadrante, 0, 0, 2, 2)
            quadrante.show()
            quadrante.garantir_interactor_inicializado()
            self.layout_grade.setRowStretch(0, 1)
            self.layout_grade.setRowStretch(1, 0)
            self.layout_grade.setColumnStretch(0, 1)
            self.layout_grade.setColumnStretch(1, 0)
            self.quadrante_maximizado = quadrante
        else:
            self.quadrante_maximizado = None
            self.aplicar_modo_visualizacao(self.modo_atual)

    def aplicar_modo_visualizacao(self, modo: str) -> None:
        self.quadrante_maximizado = None
        self.modo_atual = modo
        self._limpar_grade()

        if modo == "1-up":
            self.layout_grade.addWidget(self.visoes["Axial"], 0, 0, 2, 2)
            self.visoes["Axial"].show()
            self.visoes["Axial"].garantir_interactor_inicializado()
            self.visoes["Sagital"].hide()
            self.visoes["Coronal"].hide()
            self.visoes["3D"].hide()
            self.layout_grade.setRowStretch(0, 1)
            self.layout_grade.setRowStretch(1, 0)
            self.layout_grade.setColumnStretch(0, 1)
            self.layout_grade.setColumnStretch(1, 0)

        elif modo == "3-up":
            # Layout assimétrico 1+2 estilo OHIF: Axial ocupa toda a coluna esquerda (rowSpan=2)
            self.layout_grade.addWidget(self.visoes["Axial"], 0, 0, 2, 1)
            self.layout_grade.addWidget(self.visoes["Coronal"], 0, 1, 1, 1)
            self.layout_grade.addWidget(self.visoes["Sagital"], 1, 1, 1, 1)
            self.visoes["Axial"].show()
            self.visoes["Coronal"].show()
            self.visoes["Sagital"].show()
            self.visoes["Axial"].garantir_interactor_inicializado()
            self.visoes["Coronal"].garantir_interactor_inicializado()
            self.visoes["Sagital"].garantir_interactor_inicializado()
            self.visoes["3D"].hide()
            self.layout_grade.setRowStretch(0, 1)
            self.layout_grade.setRowStretch(1, 1)
            self.layout_grade.setColumnStretch(0, 1)
            self.layout_grade.setColumnStretch(1, 1)

        elif modo == "3d":
            self.layout_grade.addWidget(self.visoes["3D"], 0, 0, 2, 2)
            self.visoes["Axial"].hide()
            self.visoes["Sagital"].hide()
            self.visoes["Coronal"].hide()
            self.visoes["3D"].show()
            self.visoes["3D"].garantir_interactor_inicializado()
            self.layout_grade.setRowStretch(0, 1)
            self.layout_grade.setRowStretch(1, 0)
            self.layout_grade.setColumnStretch(0, 1)
            self.layout_grade.setColumnStretch(1, 0)

        else:  # "4-up"
            self.modo_atual = "4-up"
            self._posicionar_grade_padrao()
            for q in self.visoes.values():
                q.show()
                q.garantir_interactor_inicializado()
