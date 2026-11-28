# -*- coding: utf-8 -*-
"""
Testes automatizados da Fase 3 (Arquitetura, Desempenho Corporativo e Engine Adaptativa).
Inicia com a Etapa 3A (`ViewerStore`, `Protocol`s estritos e desacoplamento de filtros).
"""
from __future__ import annotations

from typing import List, Tuple
from unittest.mock import MagicMock

import pytest
import vtk
from PyQt6.QtWidgets import QApplication

from core.protocols import ScrollSyncHostProtocol, ViewerShellProtocol
from core.viewer_store import ViewerStore
from navegacao.coordenador import CoordenadorNavegacao
from navegacao.filtros_eventos import FiltroEventosDicom
from navegacao.navegacao_2d import Navegador2D


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    assert isinstance(app, QApplication)
    return app


def test_viewer_store_sinais_idempotencia_e_pinning(qapp: QApplication) -> None:
    store = ViewerStore()

    eventos_layout: List[str] = []
    eventos_proj: List[Tuple[str, float]] = []
    eventos_wl: List[Tuple[float, float]] = []
    eventos_sync: List[bool] = []
    eventos_ov: List[bool] = []
    eventos_jobs: List[int] = []

    store.layout_mode_changed.connect(eventos_layout.append)
    store.projection_changed.connect(lambda m, t: eventos_proj.append((m, t)))
    store.window_level_changed.connect(lambda w, l: eventos_wl.append((w, l)))
    store.sync_scroll_changed.connect(eventos_sync.append)
    store.overlays_visibility_changed.connect(eventos_ov.append)
    store.jobs_changed.connect(eventos_jobs.append)

    # Idempotência: repetir o mesmo valor não dispara sinal duplicado
    store.set_layout_mode("3-up", explicit=True)
    store.set_layout_mode("3-up")
    assert eventos_layout == ["3-up"]
    assert store.layout_explicitly_chosen is True

    store.set_projection("MIP", 20.0)
    store.set_projection("MIP", 20.0)
    assert eventos_proj == [("MIP", 20.0)]
    assert store.last_mip_thickness_mm == 20

    store.set_window_level(600.0, 150.0)
    store.set_window_level(600.0, 150.0)
    assert eventos_wl == [(600.0, 150.0)]

    store.set_sync_scroll(True)
    store.set_sync_scroll(True)
    assert eventos_sync == [True]

    store.set_overlays_visible(False)
    assert eventos_ov == [False]

    store.set_active_series("ser_1", {"Modality": "CT"})
    store.set_viewport_series("TELA 1", "ser_1")
    store.set_viewport_series("TELA 2", "ser_2")
    assert store.get_pinned_series_ids() == ["ser_1", "ser_2"]

    store.register_job("j1", "Scan")
    store.finish_job("j1")
    assert eventos_jobs == [1, 0]

    snap = store.snapshot()
    assert snap.active_series_id == "ser_1"
    assert snap.layout_mode == "3-up"
    assert snap.projection_mode == "MIP"
    assert snap.slab_thickness_mm == 20.0
    assert snap.sync_scroll_enabled is True
    assert snap.overlays_visible is False
    assert snap.window_width == 600.0
    assert snap.window_level == 150.0


class _DummySyncHost:
    def __init__(self) -> None:
        self.coordenador_exibicao = MagicMock()
        self.coordenador_exibicao.widget_layout_ativo.visoes = {}
        self.chamadas_sync: List[Tuple[object, str, float]] = []

    def is_sincronizacao_ativa(self) -> bool:
        return True

    def sincronizar_rolagem_global(self, coordenador_origem: object, nome_visao: str, delta_mm: float) -> None:
        self.chamadas_sync.append((coordenador_origem, nome_visao, delta_mm))


def test_filtro_eventos_usa_viewer_host_explicito_sem_top_level_widgets(qapp: QApplication) -> None:
    host: ScrollSyncHostProtocol = _DummySyncHost()
    coord = CoordenadorNavegacao(viewer_host=host)  # type: ignore[arg-type]
    interactor = MagicMock()
    nav2d = Navegador2D()
    filtro = FiltroEventosDicom(
        "Axial",
        nav2d,
        interactor,
        parent=coord,
        coordenador=coord,
        viewer_host=host,
    )
    assert filtro.coordenador is coord
    assert filtro.viewer_host is host
    assert filtro._obter_viewer_host() is host
    assert isinstance(coord, CoordenadorNavegacao)
    assert ViewerShellProtocol is not None
