# -*- coding: utf-8 -*-
"""
Testes automatizados dos 3 aprimoramentos de Performance DICOM, Layout Inicial `3-up-1plus2`
e Ergonomia Estilo RadiAnt (atribuição direta por clique Esq / Meio / Dir nos botões).
"""
from __future__ import annotations

import logging
import os
import threading
import time
from pathlib import Path
from typing import Any, List, Optional, Tuple
from unittest.mock import MagicMock

import numpy as np
import pydicom
import pytest
from pydicom.dataset import Dataset, FileDataset, FileMetaDataset
from pydicom.uid import ExplicitVRLittleEndian, ImplicitVRLittleEndian, JPEG2000Lossless, generate_uid
from PyQt6.QtCore import QEvent, QPoint, QPointF, Qt, QTimer
from PyQt6.QtGui import QMouseEvent
from PyQt6.QtWidgets import QApplication, QStyle, QStyleOptionToolButton

from carregamento.carregamento_dicom import CarregadorDicom
from carregamento.carregamento_pastas_dicom import SCAN_SPECIFIC_TAGS, CarregadorPastasDicom
from carregamento.decodificador_pixels import decodificar_fatia_1pass, decodificar_pilha_1pass
from carregamento.mr_dtype_rescale import (
    DECODE_SPECIFIC_TAGS,
    decodificar_fatia_uncompressed_fast,
)
from carregamento.thumbnails import gerar_thumbnail_bytes_dicom
from controladores.gerenciador_prefetch import GerenciadorPrefetchECache, enriquecer_hud_e_aplicar_protocolo
from core.hanging_protocols import HangingProtocolEngine
from core.navigation_bindings import (
    MouseNavigationConfig,
    load_navigation_config,
    preset_config,
)
from core.task_runner import TaskRunner
from core.viewer_store import ViewerStore
from core.volume_bridge import VolumeGeometry, numpy_to_vtk_image
from exibicao.layout_4_up import Layout4Up
from navegacao.coordenador import CoordenadorNavegacao
from navegacao.filtros_eventos import FiltroEventosDicom
from processamento_imagem.windowing_mr import (
    MAX_WINDOWING_SAMPLES,
    aplicar_auto_window_mr_serie,
    calcular_auto_window_mr,
    extrair_voxels_foreground_mr,
)
from ui.study_browser import StudyBrowserWidget


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    assert isinstance(app, QApplication)
    return app


def _gravar_dicom_sintetico(
    path: Path,
    pixels: np.ndarray,
    *,
    modality: str = "MR",
    series_uid: str = "1.2.826.0.1.3680043.8.498.100",
    study_uid: str = "1.2.826.0.1.3680043.8.498.200",
    series_desc: str = "AX T2 FLAIR",
    z_mm: float = 0.0,
    inst_num: int = 1,
    tsuid: Any = ExplicitVRLittleEndian,
    csa_payload_bytes: int = 0,
    b_value: Optional[int] = None,
    rescale_slope: Optional[float] = None,
    rescale_intercept: Optional[float] = None,
    bits_stored: Optional[int] = None,
) -> Path:
    fm = FileMetaDataset()
    fm.MediaStorageSOPClassUID = pydicom.uid.MRImageStorage if modality == "MR" else pydicom.uid.CTImageStorage
    fm.MediaStorageSOPInstanceUID = generate_uid()
    fm.TransferSyntaxUID = tsuid

    ds = FileDataset(str(path), {}, file_meta=fm, preamble=b"\x00" * 128)
    ds.SOPClassUID = fm.MediaStorageSOPClassUID
    ds.SOPInstanceUID = fm.MediaStorageSOPInstanceUID
    ds.StudyInstanceUID = study_uid
    ds.SeriesInstanceUID = series_uid
    ds.SeriesDescription = series_desc
    ds.SeriesNumber = 2
    ds.InstanceNumber = inst_num
    ds.Modality = modality
    ds.PatientName = "PACIENTE^TESTE"
    ds.Rows, ds.Columns = int(pixels.shape[0]), int(pixels.shape[1])
    ds.SamplesPerPixel = 1
    ds.PhotometricInterpretation = "MONOCHROME2"
    ds.PixelSpacing = [0.5, 0.5]
    ds.SliceThickness = 2.0
    ds.ImageOrientationPatient = [1, 0, 0, 0, 1, 0]
    ds.ImagePositionPatient = [0.0, 0.0, float(z_mm)]

    if pixels.dtype == np.uint16:
        ds.BitsAllocated = 16
        ds.PixelRepresentation = 0
    else:
        ds.BitsAllocated = 16
        ds.PixelRepresentation = 1
        pixels = pixels.astype(np.int16)

    bs = bits_stored if bits_stored is not None else 16
    ds.BitsStored = bs
    ds.HighBit = bs - 1
    if rescale_slope is not None:
        ds.RescaleSlope = rescale_slope
    if rescale_intercept is not None:
        ds.RescaleIntercept = rescale_intercept
    if b_value is not None:
        ds.add_new((0x0019, 0x100C), "IS", str(b_value))
    if csa_payload_bytes > 0:
        ds.add_new((0x0029, 0x1010), "OB", b"\xAB" * csa_payload_bytes)

    ds.PixelData = pixels.tobytes()
    ds.save_as(str(path), enforce_file_format=True)
    return path


class _FakeRenderWindow:
    def __init__(self, renderer: Any) -> None:
        self._renderer = renderer
        self.renders = 0

    def GetRenderers(self) -> Any:
        rnd = self._renderer
        return type("_Coll", (), {"GetFirstRenderer": lambda _s: rnd})()

    def Render(self) -> None:
        self.renders += 1


class _FakeInteractor:
    def __init__(self) -> None:
        from vtkmodules.vtkRenderingCore import vtkRenderer

        self.renderer = vtkRenderer()
        self._rw = _FakeRenderWindow(self.renderer)
        self.cursor = Qt.CursorShape.ArrowCursor

    def setMouseTracking(self, _v: bool) -> None:
        pass

    def SetInteractorStyle(self, _s: Any) -> None:
        pass

    def GetRenderWindow(self) -> _FakeRenderWindow:
        return self._rw

    def devicePixelRatioF(self) -> float:
        return 1.0

    def height(self) -> int:
        return 512

    def width(self) -> int:
        return 512

    def setCursor(self, c: Qt.CursorShape) -> None:
        self.cursor = c


class _FakeMouseEv:
    def __init__(
        self,
        ev_type: QEvent.Type,
        x: float,
        y: float,
        button: Qt.MouseButton,
        buttons: Qt.MouseButton,
        modifiers: Qt.KeyboardModifier = Qt.KeyboardModifier.NoModifier,
    ) -> None:
        self._type = ev_type
        self._pos = QPointF(x, y)
        self._button = button
        self._buttons = buttons
        self._modifiers = modifiers

    def type(self) -> QEvent.Type:
        return self._type

    def position(self) -> QPointF:
        return self._pos

    def button(self) -> Qt.MouseButton:
        return self._button

    def buttons(self) -> Qt.MouseButton:
        return self._buttons

    def modifiers(self) -> Qt.KeyboardModifier:
        return self._modifiers


def _click_widget(widget: Any, button: Qt.MouseButton, pos: Optional[QPointF] = None) -> None:
    pt = pos if pos is not None else QPointF(max(4.0, widget.width() * 0.3), max(4.0, widget.height() * 0.5))
    ev = QMouseEvent(
        QEvent.Type.MouseButtonPress,
        pt,
        widget.mapToGlobal(pt.toPoint()).toPointF(),
        button,
        button,
        Qt.KeyboardModifier.NoModifier,
    )
    widget.mousePressEvent(ev)


# ---------------------------------------------------------------------------
# 1. Defaults RadiAnt e Cliques Esq / Meio / Dir nos botões da toolbar
# ---------------------------------------------------------------------------


def test_padrao_radiant_inicial_e_cliques_esq_meio_dir_toolbar(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    from interface import MainWindow

    # Defaults globais em RadiAnt
    cfg_default = MouseNavigationConfig()
    assert cfg_default.profile == "radiant"
    assert (cfg_default.left_drag, cfg_default.right_drag, cfg_default.middle_drag, cfg_default.wheel) == (
        "window_level", "zoom", "pan", "scroll_slices"
    )
    assert load_navigation_config(str(tmp_path / "inexistente.json")) == preset_config("radiant")

    store_novo = ViewerStore()
    assert store_novo.get_navigation_config() == preset_config("radiant")
    assert store_novo.snapshot().navigation_profile == "radiant"

    win: Any = MainWindow()
    cfg_json = tmp_path / "radiant_toolbar.json"
    try:
        ctrl = win.mouse_tool_controller
        ctrl._config_path = str(cfg_json)
        ctrl.popover._config_path = str(cfg_json)
        win.store.set_navigation_config(preset_config("radiant"), persist=False)
        win.resize(1366, 768)
        win.show()
        qapp.processEvents()

        # Badges iniciais do padrão RadiAnt: Janela=E, Zoom=D, Pan=M
        assert ctrl.btn_window_level.bound_buttons == ("left",)
        assert ctrl.btn_zoom.bound_buttons == ("right",)
        assert ctrl.btn_pan.bound_buttons == ("middle",)
        assert ctrl.btn_reslice.bound_buttons == ()

        # Cenário 2D real com FiltroEventosDicom + operador de projeção e medidas
        arr = np.full((16, 64, 64), 300, dtype=np.int16)
        vol = numpy_to_vtk_image(arr, VolumeGeometry.create((1.0, 1.0, 2.0), (0, 0, 0), (1, 0, 0, 0, 1, 0, 0, 0, 1)))
        inter: Any = _FakeInteractor()
        coord = CoordenadorNavegacao(viewer_host=win)
        coord.navegador_2d.configurar_mpr(vol, {"Axial": inter.renderer})
        coord.operador_projecao = MagicMock()
        coord.operador_crosshair = MagicMock()
        coord.operador_crosshair.ator = MagicMock()
        op_reslice = MagicMock()
        op_reslice.hit_test.return_value = None
        filtro: Any = FiltroEventosDicom(
            "Axial",
            coord.navegador_2d,
            inter,
            operador_interacao_reslice=op_reslice,
            coordenador=coord,
            viewer_host=win,
            store=win.store,
        )
        coord.filtros_eventos["Axial"] = filtro
        win.coordenador_navegacao = coord

        # Cliques diretos nos botões: Dir->Janela, Esq->Reslice, Meio->Zoom
        _click_widget(ctrl.btn_window_level, Qt.MouseButton.RightButton)
        _click_widget(ctrl.btn_reslice, Qt.MouseButton.LeftButton)
        _click_widget(ctrl.btn_zoom, Qt.MouseButton.MiddleButton)
        qapp.processEvents()

        cfg = win.store.get_navigation_config()
        assert cfg.right_drag == "window_level"
        assert cfg.left_drag == "reslice"
        assert cfg.middle_drag == "zoom"
        assert ctrl.btn_window_level.bound_buttons == ("right",)
        assert ctrl.btn_reslice.bound_buttons == ("left",)
        assert ctrl.btn_zoom.bound_buttons == ("middle",)
        assert load_navigation_config(str(cfg_json)) == cfg
        coord.operador_projecao.set_reslice_ativo.assert_called_with(True)

        # Despacho em FiltroEventosDicom:
        # 1) Botão Direito arrasta W/L
        ww0 = float(coord.navegador_2d.atores["Axial"].GetProperty().GetColorWindow())
        assert filtro.eventFilter(
            inter, _FakeMouseEv(QEvent.Type.MouseButtonPress, 100, 100, Qt.MouseButton.RightButton, Qt.MouseButton.RightButton)
        ) is True
        assert filtro.eventFilter(
            inter, _FakeMouseEv(QEvent.Type.MouseMove, 140, 100, Qt.MouseButton.NoButton, Qt.MouseButton.RightButton)
        ) is True
        assert float(coord.navegador_2d.atores["Axial"].GetProperty().GetColorWindow()) > ww0
        filtro.eventFilter(
            inter, _FakeMouseEv(QEvent.Type.MouseButtonRelease, 140, 100, Qt.MouseButton.RightButton, Qt.MouseButton.NoButton)
        )

        # 2) Botão do Meio faz Zoom
        cam = inter.renderer.GetActiveCamera()
        sc0 = float(cam.GetParallelScale())
        assert filtro.eventFilter(
            inter, _FakeMouseEv(QEvent.Type.MouseButtonPress, 100, 100, Qt.MouseButton.MiddleButton, Qt.MouseButton.MiddleButton)
        ) is True
        assert filtro.eventFilter(
            inter, _FakeMouseEv(QEvent.Type.MouseMove, 100, 145, Qt.MouseButton.NoButton, Qt.MouseButton.MiddleButton)
        ) is True
        assert float(cam.GetParallelScale()) > sc0
        filtro.eventFilter(
            inter, _FakeMouseEv(QEvent.Type.MouseButtonRelease, 100, 145, Qt.MouseButton.MiddleButton, Qt.MouseButton.NoButton)
        )

        # 3) Botão Esquerdo dispara FerramentaReslice (hit_test acionado!)
        op_reslice.hit_test.reset_mock()
        assert filtro.eventFilter(
            inter, _FakeMouseEv(QEvent.Type.MouseButtonPress, 120, 120, Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton)
        ) is True
        assert op_reslice.hit_test.called is True
        filtro.eventFilter(
            inter, _FakeMouseEv(QEvent.Type.MouseButtonRelease, 120, 120, Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton)
        )

        # 4) Botão Direito atribuído à Régua cria medição via _DelegatedMouseEvent!
        _click_widget(ctrl.btn_regua, Qt.MouseButton.RightButton)
        assert win.store.get_navigation_config().right_drag == "regua"
        assert ctrl.btn_regua.bound_buttons == ("right",)
        assert filtro.eventFilter(
            inter, _FakeMouseEv(QEvent.Type.MouseButtonPress, 100, 100, Qt.MouseButton.RightButton, Qt.MouseButton.RightButton)
        ) is True
        assert len(coord.coordenador_medidas.medidas) == 1
        filtro.eventFilter(
            inter, _FakeMouseEv(QEvent.Type.MouseButtonRelease, 140, 100, Qt.MouseButton.RightButton, Qt.MouseButton.NoButton)
        )

        # 5) Split-button `Janela`: clicar na seta `▾` NÃO altera atribuição do mouse
        opt = QStyleOptionToolButton()
        ctrl.btn_window_level.initStyleOption(opt)
        st = ctrl.btn_window_level.style()
        assert st is not None
        menu_rect = st.subControlRect(
            QStyle.ComplexControl.CC_ToolButton,
            opt,
            QStyle.SubControl.SC_ToolButtonMenu,
            ctrl.btn_window_level,
        )
        assert menu_rect.isValid()
        left_antes = win.store.get_navigation_config().left_drag
        assigned_signals: List[Tuple[str, str]] = []
        menu_opened: List[bool] = []
        ctrl.btn_window_level.mouse_button_assigned.connect(lambda c, a: assigned_signals.append((c, a)))
        menu_presets = ctrl.btn_window_level.menu()
        assert menu_presets is not None

        def _on_about_to_show() -> None:
            menu_opened.append(True)
            QTimer.singleShot(0, menu_presets.close)

        menu_presets.aboutToShow.connect(_on_about_to_show)
        _click_widget(
            ctrl.btn_window_level,
            Qt.MouseButton.LeftButton,
            QPointF(float(menu_rect.center().x()), float(menu_rect.center().y())),
        )
        assert menu_opened == [True]
        assert assigned_signals == []
        assert win.store.get_navigation_config().left_drag == left_antes

        # 6) Ferramenta 3D temporária (Bisturi) ativa no esquerdo sem sobrescrever JSON e restaura no Esc
        ctrl.popover.restaurar_padrao()
        assert win.store.get_navigation_config() == preset_config("radiant")
        json_antes = load_navigation_config(str(cfg_json))
        win.gerenciador_ferramentas.disseccao.on_bisturi_toggled(True)
        assert win.store.get_navigation_config().left_drag == "active_tool"
        assert load_navigation_config(str(cfg_json)) == json_antes  # não sobrescreveu JSON!
        win.gerenciador_ferramentas.cancelar_ferramenta_ativa()
        assert win.store.get_navigation_config().left_drag == "window_level"
    finally:
        for q in win.coordenador_exibicao.widget_layout_ativo.visoes.values():
            try:
                q.interactor.Finalize()
            except Exception:
                pass
        win.close()
        win.deleteLater()
        qapp.processEvents()


# ---------------------------------------------------------------------------
# 2. Garantia de abertura inicial sempre em `3-up-1plus2` (sem 3D)
# ---------------------------------------------------------------------------


def test_abertura_inicial_sempre_3up_sem_3d_para_todos_exames(qapp: QApplication) -> None:
    from interface import MainWindow

    engine = HangingProtocolEngine()
    series_mr = [
        {"SeriesID": "s1", "Modality": "MR", "Description": "AX T1"},
        {"SeriesID": "s2", "Modality": "MR", "Description": "AX FLAIR"},
        {"SeriesID": "s3", "Modality": "MR", "Description": "AX DWI"},
    ]
    for all_s, active in (
        ([], {"Modality": "CT", "Description": "ANGIO TC CAROTIDAS"}),
        ([], {"Modality": "CT", "Description": "TC CRANIO"}),
        ([], {"Modality": "CT", "Description": "TC TORAX"}),
        ([], {"Modality": "CT", "Description": "ANGIO DSA DISCO"}),  # real (virtual=False)
        (series_mr, {"Modality": "MR", "Description": "AX FLAIR"}),
        ([], {"Modality": "MR", "Description": "AX T2"}),
    ):
        proto = engine.select_protocol(all_s, active)
        assert proto.layout_mode == "3-up-1plus2", f"Protocolo {proto.id} retornou {proto.layout_mode}"

    # Apenas DSA virtual gerada em RAM abre 4-up
    proto_sub = engine.select_protocol([], {"Modality": "CT", "Description": "[SUB] DSA", "virtual": True})
    assert proto_sub.layout_mode == "4-up"

    # End-to-end em MainWindow: mesmo com RM multiparamétrica e Angio-TC, permanece em 3-up-1plus2 e 3D oculto
    win: Any = MainWindow()
    try:
        arr = np.full((12, 32, 32), 200, dtype=np.int16)
        vol = numpy_to_vtk_image(arr, VolumeGeometry.create((1.0, 1.0, 2.0), (0, 0, 0), (1, 0, 0, 0, 1, 0, 0, 0, 1)))
        win.series_carregadas = series_mr
        win.coordenador_navegacao = CoordenadorNavegacao(win, viewer_host=win)
        win.coordenador_navegacao.inicializar_visualizacao(vol, win.coordenador_exibicao.widget_layout_ativo.visoes)

        prefetch = GerenciadorPrefetchECache(win, win.store, lambda _b: None, lambda _m: None)
        enriquecer_hud_e_aplicar_protocolo(
            win, win.store, prefetch, {"Modality": "MR", "Description": "AX FLAIR"}, "s2"
        )
        assert win.store.layout_mode == "3-up-1plus2"
        assert isinstance(win.coordenador_exibicao.widget_layout_ativo, Layout4Up)
        assert win.coordenador_exibicao.widget_layout_ativo.visoes["3D"].isHidden() is True
        assert getattr(win.coordenador_navegacao, "_3d_inicializado", False) is False
    finally:
        for q in win.coordenador_exibicao.widget_layout_ativo.visoes.values():
            try:
                q.interactor.Finalize()
            except Exception:
                pass
        win.close()
        win.deleteLater()
        qapp.processEvents()


# ---------------------------------------------------------------------------
# 3. Aceleração DICOM: `SCAN_SPECIFIC_TAGS`, fast-path `np.frombuffer`,
#    fallback comprimido, subamostragem RM <= 250k e fila diferida de thumbnails
# ---------------------------------------------------------------------------


def test_scan_specific_tags_pula_csa_e_extrai_bvalue(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    # Tuplas exatas de b-value presentes em SCAN_SPECIFIC_TAGS
    for tag_tuple in ((0x0018, 0x9087), (0x0019, 0x100C), (0x0043, 0x1039), (0x2001, 0x1003)):
        assert tag_tuple in SCAN_SPECIFIC_TAGS
    assert (0x0029, 0x1010) not in SCAN_SPECIFIC_TAGS  # Siemens CSA excluído!

    dicom_dir = tmp_path / "mr_csa"
    dicom_dir.mkdir()
    px = np.full((32, 32), 450, dtype=np.uint16)
    for i in range(4):
        b_val = 0 if i < 2 else 1000
        _gravar_dicom_sintetico(
            dicom_dir / f"sl_{i:02d}.dcm",
            px,
            modality="MR",
            series_desc="AX DWI",
            z_mm=float((i % 2) * 3.0),
            inst_num=i + 1,
            csa_payload_bytes=32_768,
            b_value=b_val,
        )

    caplog.set_level(logging.INFO, logger="tatschviewer.profiling")
    series = CarregadorPastasDicom().escanear_pasta(str(dicom_dir))
    assert len(series) == 2
    assert {s["DiffusionBValue"] for s in series} == {0, 1000}
    assert any("[PERF] scan:" in rec.message for rec in caplog.records)


def test_decodificacao_uncompressed_fast_path_e_fallback_comprimido(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    # 1. Fast-path escreve diretamente no buffer pré-alocado `out` (CT com RescaleIntercept -1024)
    raw_ct = np.arange(32 * 32, dtype=np.uint16).reshape(32, 32) + 1000
    f_ct = _gravar_dicom_sintetico(
        tmp_path / "ct_fast.dcm",
        raw_ct,
        modality="CT",
        series_desc="CT CRANIO",
        tsuid=ExplicitVRLittleEndian,
        rescale_slope=1.0,
        rescale_intercept=-1024.0,
        csa_payload_bytes=16_384,
    )
    out_buf = np.empty((32, 32), dtype=np.int16)
    arr_ct, used_fb = decodificar_fatia_1pass(str(f_ct), out=out_buf)
    assert used_fb is False
    assert arr_ct is out_buf  # gravação direta sem alocação intermediária!
    esperado_ct = (raw_ct.astype(np.int32) - 1024).astype(np.int16)
    np.testing.assert_array_equal(out_buf, esperado_ct)

    # 2. Fast-path ImplicitVRLittleEndian + BitsStored=12 mascarando bits altos de overlay
    raw_12 = np.full((32, 32), 1234, dtype=np.uint16) | np.uint16(0x8000)
    f_mr12 = _gravar_dicom_sintetico(
        tmp_path / "mr_12bit.dcm",
        raw_12,
        modality="MR",
        tsuid=ImplicitVRLittleEndian,
        bits_stored=12,
    )
    out_mr = np.empty((32, 32), dtype=np.uint16)
    arr_mr, used_fb_mr = decodificar_fatia_1pass(str(f_mr12), out=out_mr)
    assert used_fb_mr is False
    assert arr_mr is out_mr
    assert int(out_mr[0, 0]) == 1234

    # 3. TransferSyntax comprimida (JPEG2000) rejeita fast-path devolvendo None com segurança
    ds_comp = Dataset()
    ds_comp.file_meta = FileMetaDataset()
    ds_comp.file_meta.TransferSyntaxUID = JPEG2000Lossless
    ds_comp.Rows = 32
    ds_comp.Columns = 32
    ds_comp.BitsAllocated = 16
    ds_comp.PixelRepresentation = 0
    ds_comp.PixelData = b"\x00" * 2048
    assert decodificar_fatia_uncompressed_fast(ds_comp, is_mr=False) is None
    assert (0x0029, 0x1010) not in DECODE_SPECIFIC_TAGS

    # 4. Pilha multi-fatia + CarregadorDicom emite logs [PERF] de todas as etapas
    arquivos_stack: List[str] = []
    for k in range(4):
        sl = np.full((32, 32), 500 + k * 50, dtype=np.uint16)
        p = _gravar_dicom_sintetico(
            tmp_path / f"mr_s{k}.dcm",
            sl,
            modality="MR",
            series_uid="1.2.826.0.1.3680043.8.498.555",
            z_mm=float(k * 2.0),
            inst_num=k + 1,
        )
        arquivos_stack.append(str(p))

    caplog.clear()
    caplog.set_level(logging.INFO, logger="tatschviewer.profiling")
    carregador = CarregadorDicom()
    _vtk_img, _bundle, np_vol, props = carregador.carregar_serie(
        arquivos_stack, series_id="mr_perf_test", ignorar_cache=True
    )
    assert np_vol.shape == (4, 32, 32)
    assert carregador._last_used_compressed_fallback is False
    assert "WindowWidth" in props and "WindowCenter" in props

    msgs = [rec.message for rec in caplog.records]
    for stage in ("dedup_4d", "decode_pixels", "windowing", "vtk_upload"):
        assert any(f"[PERF] {stage}:" in m for m in msgs), f"Estágio ausente nos logs: {stage}"

    # 5. Thumbnail fast-path pydicom
    thumb = gerar_thumbnail_bytes_dicom(arquivos_stack[0], size=32)
    assert thumb is not None
    raw_b, tw, th = thumb
    assert len(raw_b) == tw * th and tw > 0 and th > 0


def test_windowing_mr_subamostragem_250k_e_performance() -> None:
    rng = np.random.default_rng(42)
    vol = np.zeros((48, 256, 256), dtype=np.uint16)  # 3.14M voxels
    vol[:, 40:216, 40:216] = rng.integers(300, 1800, size=(48, 176, 176), dtype=np.uint16)

    fg = extrair_voxels_foreground_mr(vol, seq_type="FLAIR")
    assert 0 < fg.size <= MAX_WINDOWING_SAMPLES

    t0 = time.perf_counter()
    res = calcular_auto_window_mr(vol, descricao="AX FLAIR")
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert res is not None
    ww, wl = res
    assert 600.0 <= ww <= 2000.0
    assert 500.0 <= wl <= 1500.0
    assert elapsed_ms < 250.0  # teto amplo para CI/load, típico < 10 ms

    props = {"Modality": "MR", "Description": "AX FLAIR"}
    aplicar_auto_window_mr_serie(vol, props)
    assert props["WindowSource"] == "AUTO_MR"
    assert "MrDynamicRange" in props


def test_study_browser_fila_thumbnails_diferida_e_concorrencia_limitada(
    qapp: QApplication,
    caplog: pytest.LogCaptureFixture,
) -> None:
    active_lock = threading.Lock()
    in_flight = 0
    max_observed = 0
    chamadas: List[str] = []

    def _fake_thumb(path: str, size: int) -> Optional[Tuple[bytes, int, int]]:
        nonlocal in_flight, max_observed
        with active_lock:
            in_flight += 1
            max_observed = max(max_observed, in_flight)
            chamadas.append(path)
        time.sleep(0.02)
        with active_lock:
            in_flight -= 1
        return bytes([128] * (size * size)), size, size

    runner = TaskRunner()
    browser = StudyBrowserWidget(task_runner=runner, dicom_thumb_fn=_fake_thumb)
    try:
        series = [
            {
                "SeriesID": f"s_{i}",
                "Files": [f"fake_{i}.dcm"],
                "Directory": "/tmp",
                "Description": f"Serie {i}",
                "Number": str(i),
                "Modality": "MR",
                "NumFrames": 10,
            }
            for i in range(6)
        ]
        browser.popular_series(series)
        # Antes de iniciar a fila após o 1º render, nenhum worker foi disparado!
        qapp.processEvents()
        assert len(chamadas) == 0

        caplog.set_level(logging.INFO, logger="tatschviewer.profiling")
        browser.iniciar_fila_thumbnails(max_concurrent=2)

        deadline = time.perf_counter() + 5.0
        while (len(chamadas) < 6 or browser._thumb_in_flight > 0 or browser._thumb_queue) and time.perf_counter() < deadline:
            qapp.processEvents()
            time.sleep(0.01)
        qapp.processEvents()

        assert len(chamadas) == 6
        assert max_observed <= 2
        assert any("[PERF] thumbnails:" in rec.message for rec in caplog.records)
    finally:
        browser.clear()
        browser.deleteLater()
        qapp.processEvents()
