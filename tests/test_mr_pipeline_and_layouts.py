# -*- coding: utf-8 -*-
"""
Testes automatizados dos 3 aprimoramentos clínicos:
1. Layout inicial padrão `3-up-1plus2` (Ax, Sag e Cor sem 3D) em `ViewerStore`, `Layout4Up`
   e fallback do `HangingProtocolEngine`, mantendo 3D estritamente lazy.
2. Novos rótulos intuitivos de layout em PT e EN no menu `Layout ▾` e `traducoes.py`.
3. Pipeline dedicado para Ressonância Magnética (MR):
   - Preservação de `float32` (mapas ADC / Philips `ScaleSlope`) e `uint16` (> 32767) + cache RAW.
   - Separação de multi-b DWI (`b=0` vs `b=1000`, padrão + Siemens/GE/Philips), multi-eco e fases dinâmicas.
   - Auto-windowing de RM orientado ao foreground (ignorando fundo preto dominante), classificação
     de sequências (`T1`, `T1+C`, `T2`, `FLAIR`, `DWI`, `ADC`, `SWI`, `TOF`) e validação de tags DICOM WW/WL.
   - Sensibilidade proporcional de W/L no arraste de mouse (de ADC `0–3` até RM 16 bits `0–65000`).
   - Presets relativos dinâmicos de RM no menu `Janela ▾` e atalhos `1–6`, renderização 2D MR
     (`OutValue=0.0`, interpolação cúbica/linear conforme `HardwareProfile`), Transfer Function 3D TOF
     calibrada por percentis (`p85`–`p99.8`) e HUD MR exibindo `SI` / `mm²/s` decimal.
"""
from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from unittest.mock import MagicMock

import numpy as np
import pydicom
from pydicom.dataset import FileDataset, FileMetaDataset
from pydicom.uid import ExplicitVRLittleEndian, UID
import pytest
from PyQt6.QtCore import QEvent, Qt
from PyQt6.QtGui import QKeyEvent
from PyQt6.QtWidgets import QApplication, QWidget
from vtkmodules.vtkCommonDataModel import vtkPiecewiseFunction
from vtkmodules.vtkRenderingCore import vtkColorTransferFunction, vtkRenderer, vtkVolumeProperty

from carregamento.cache_raw import carregar_cache_raw_disco, salvar_cache_raw_async
from carregamento.carregamento_dicom import CarregadorDicom
from carregamento.carregamento_pastas_dicom import CarregadorPastasDicom
from carregamento.mr_series_split import extrair_b_value
from controladores.gerenciador_eventos_teclado import FiltroTeclado
from controladores.gerenciador_ferramentas import GerenciadorFerramentas
from core.hanging_protocols import HangingProtocolEngine
from core.navigation_bindings import preset_config
from core.viewer_store import ViewerStore
from core.volume_bridge import VolumeBundle, VolumeGeometry, numpy_to_vtk_image
from core.vtk_bootstrap import bootstrap_vtk_factories
from exibicao.formatador_hud import formatar_hud_inferior_esquerdo
from exibicao.hardware_profile import HardwareTier, build_profile_for_tier
from exibicao.layout_4_up import Layout4Up
from navegacao.acoes_diretas_2d import calcular_sensibilidade_wl_efetiva, executar_janelamento_direto
from navegacao.coordenador import CoordenadorNavegacao
from navegacao.navegacao_2d import Navegador2D, configurar_renderizacao_2d_modalidade
from navegacao.presets_3d import aplicar_tf_mr_tof
from processamento_imagem.windowing_mr import (
    MriSequenceClassifier,
    aplicar_auto_window_mr_serie,
    calcular_auto_window_mr,
    calcular_preset_mr_relativo,
    extrair_voxels_foreground_mr,
    validar_ww_wl_dicom_mr,
)
from traducoes import _tradutor_global, tr
from ui.config_presets import ATALHOS_PRESETS_MR, PRESETS_MR_CLINICOS
from ui.toolbar_builder import atualizar_menu_presets_modalidade


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    bootstrap_vtk_factories()
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    assert isinstance(app, QApplication)
    return app


def _salvar_dicom_mr(
    destino: Path,
    nome: str,
    pixel_array: np.ndarray,
    *,
    series_uid: str = "1.2.826.0.1.3680043.8.498.7001",
    series_desc: str = "AX DWI",
    instance_number: int = 1,
    z_mm: float = 0.0,
    rescale_slope: Optional[float] = None,
    rescale_intercept: Optional[float] = None,
    b_value_std: Optional[float] = None,
    b_value_siemens: Optional[int] = None,
    b_value_ge: Optional[List[int]] = None,
    b_value_philips: Optional[float] = None,
    echo_number: Optional[int] = None,
    echo_time: Optional[float] = None,
    temporal_pos: Optional[int] = None,
    philips_scale_slope: Optional[float] = None,
    window_width: Optional[float] = None,
    window_center: Optional[float] = None,
) -> str:
    destino.mkdir(parents=True, exist_ok=True)
    caminho = str(destino / nome)
    sop_uid = f"{series_uid}.{instance_number}.{abs(hash(nome)) % 100000}"

    fm = FileMetaDataset()
    fm.FileMetaInformationVersion = b"\x00\x01"
    fm.MediaStorageSOPClassUID = UID("1.2.840.10008.5.1.4.1.1.4")  # MR Image Storage
    fm.MediaStorageSOPInstanceUID = UID(sop_uid)
    fm.TransferSyntaxUID = ExplicitVRLittleEndian
    fm.ImplementationClassUID = UID("1.2.826.0.1.3680043.8.498.1")

    ds = FileDataset(caminho, {}, file_meta=fm, preamble=b"\x00" * 128)
    ds.SOPClassUID = "1.2.840.10008.5.1.4.1.1.4"
    ds.SOPInstanceUID = sop_uid
    ds.StudyInstanceUID = "1.2.826.0.1.3680043.8.498.7000"
    ds.SeriesInstanceUID = series_uid
    ds.SeriesNumber = 4
    ds.InstanceNumber = instance_number
    ds.SeriesDescription = series_desc
    ds.Modality = "MR"
    ds.ImageType = ["ORIGINAL", "PRIMARY", "M", "ND"]
    ds.Rows = int(pixel_array.shape[0])
    ds.Columns = int(pixel_array.shape[1])
    ds.SamplesPerPixel = 1
    ds.PhotometricInterpretation = "MONOCHROME2"
    ds.BitsAllocated = 16
    ds.BitsStored = 16
    ds.HighBit = 15
    ds.PixelRepresentation = 0 if pixel_array.dtype == np.uint16 else 1
    ds.PixelSpacing = [1.0, 1.0]
    ds.SliceThickness = 4.0
    ds.ImagePositionPatient = [0.0, 0.0, float(z_mm)]
    ds.ImageOrientationPatient = [1.0, 0.0, 0.0, 0.0, 1.0, 0.0]

    if rescale_slope is not None:
        ds.RescaleSlope = str(rescale_slope)
    if rescale_intercept is not None:
        ds.RescaleIntercept = str(rescale_intercept)
    if b_value_std is not None:
        ds.DiffusionBValue = float(b_value_std)
    if b_value_siemens is not None:
        ds.add_new((0x0019, 0x100C), "IS", str(b_value_siemens))
    if b_value_ge is not None:
        ds.add_new((0x0043, 0x1039), "IS", b_value_ge)
    if b_value_philips is not None:
        ds.add_new((0x2001, 0x1003), "FL", float(b_value_philips))
    if echo_number is not None:
        ds.EchoNumbers = int(echo_number)
    if echo_time is not None:
        ds.EchoTime = float(echo_time)
    if temporal_pos is not None:
        ds.TemporalPositionIdentifier = int(temporal_pos)
    if philips_scale_slope is not None:
        ds.add_new((0x2005, 0x100E), "FL", float(philips_scale_slope))
    if window_width is not None:
        ds.WindowWidth = float(window_width)
    if window_center is not None:
        ds.WindowCenter = float(window_center)

    ds.PixelData = np.ascontiguousarray(pixel_array).tobytes()
    ds.save_as(caminho, enforce_file_format=True)
    return caminho


# ---------------------------------------------------------------------------
# 1. Padrão 3-up-1plus2 (sem 3D) e Lazy 3D
# ---------------------------------------------------------------------------


def test_padrao_inicial_3up_1plus2_sem_3d_lazy(qapp: QApplication) -> None:
    store = ViewerStore()
    assert store.layout_mode == "3-up-1plus2"
    assert store.snapshot().layout_mode == "3-up-1plus2"

    proto_fallback = HangingProtocolEngine().select_protocol([], {"Modality": "MR", "Description": "AX FLAIR"})
    assert proto_fallback.id == "fallback_3up"
    assert proto_fallback.layout_mode == "3-up-1plus2"
    assert proto_fallback.preset_3d is None

    # Layout4Up inicia em 3-up-1plus2 com 3D oculto e sem inicializar interactor 3D
    lay = Layout4Up()
    try:
        assert lay.modo_atual == "3-up-1plus2"
        assert lay.visoes["3D"].isHidden() is True
        assert lay.visoes["3D"].is_interactor_inicializado() is False

        # Inicializar CoordenadorNavegacao com Layout4Up padrão mantém 3D estritamente lazy
        arr = np.full((8, 16, 16), 200, dtype=np.int16)
        vol = numpy_to_vtk_image(arr, VolumeGeometry.create((1.0, 1.0, 1.0), (0, 0, 0), (1, 0, 0, 0, 1, 0, 0, 0, 1)))
        coord = CoordenadorNavegacao()
        coord.inicializar_visualizacao(vol, lay.visoes)
        assert coord._3d_inicializado is False
        assert lay.visoes["3D"].is_interactor_inicializado() is False
        coord.render_scheduler.cancel_all()
    finally:
        for q in lay.visoes.values():
            q.interactor.Finalize()
        lay.close()


# ---------------------------------------------------------------------------
# 2. Rótulos Intuitivos de Layout (PT / EN)
# ---------------------------------------------------------------------------


def test_rotulos_intuitivos_layout_pt_en_e_menu_mainwindow(qapp: QApplication) -> None:
    from interface import MainWindow

    esperado_pt = {
        "layout_1up": "Só Axial",
        "layout_3up": "Ax, Sag e Cor (Padrão)",
        "layout_4up": "Ax, Sag, Cor + 3D",
        "layout_3d": "Só 3D",
        "layout_1x2": "Lado a Lado (1×2)",
        "layout_1x3": "Tripla (1×3)",
        "layout_2x2": "Grade 2×2",
        "layout_2x3": "Grade 2×3",
    }
    esperado_en = {
        "layout_1up": "Axial Only",
        "layout_3up": "Ax, Sag & Cor (Default)",
        "layout_4up": "Ax, Sag, Cor + 3D",
        "layout_3d": "3D Only",
        "layout_1x2": "Side by Side (1×2)",
        "layout_1x3": "Triple (1×3)",
        "layout_2x2": "2×2 Grid",
        "layout_2x3": "2×3 Grid",
    }

    idioma_orig = _tradutor_global.idioma
    win: Any = None
    try:
        _tradutor_global.definir_idioma("pt")
        win = MainWindow()
        for chave, texto in esperado_pt.items():
            assert tr(chave) == texto
            assert win._layout_actions[chave].text() == texto

        win.alterar_idioma("en")
        for chave, texto in esperado_en.items():
            assert tr(chave) == texto
            assert win._layout_actions[chave].text() == texto

        # Garante que rótulos antigos 1-Up / 3-Up / 4-Up não aparecem no menu Layout
        textos_menu = [a.text() for a in win._layout_actions.values()]
        for legado in ("1-Up", "3-Up", "4-Up"):
            assert all(legado not in t for t in textos_menu)
    finally:
        if win is not None:
            lay = getattr(win.coordenador_exibicao, "widget_layout_ativo", None)
            if lay is not None and hasattr(lay, "visoes"):
                for q in lay.visoes.values():
                    try:
                        q.interactor.Finalize()
                    except Exception:
                        pass
            win.close()
            win.deleteLater()
        _tradutor_global.definir_idioma(idioma_orig)


# ---------------------------------------------------------------------------
# 3A. Precisão de dtype (float32 ADC, Philips ScaleSlope, uint16 > 32767) + Cache RAW
# ---------------------------------------------------------------------------


def test_preservacao_float32_adc_philips_uint16_e_cache_raw(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pasta_adc = tmp_path / "adc_map"
    cache_prefix = str(tmp_path / "cache_adc" / "vol_adc")
    monkeypatch.setattr(CarregadorDicom, "_caminho_cache_raw", staticmethod(lambda _a, _s="": cache_prefix))

    # ADC com RescaleSlope = 0.001 (valores físicos 0.0 a 2.5 mm²/s * 10^-3 -> float32!)
    arquivos_adc: List[str] = []
    for idx in range(4):
        sl = np.zeros((16, 16), dtype=np.uint16)
        sl[4:12, 4:12] = 850 + idx * 100  # -> 0.85, 0.95, 1.05, 1.15 em float32!
        arquivos_adc.append(
            _salvar_dicom_mr(
                pasta_adc,
                f"adc_{idx:02d}.dcm",
                sl,
                series_desc="AX ADC MAP",
                instance_number=idx + 1,
                z_mm=idx * 4.0,
                rescale_slope=0.001,
                rescale_intercept=0.0,
            )
        )

    loader = CarregadorDicom()
    vtk_img, bundle, np_arr, props = loader.carregar_serie(arquivos_adc, series_id="ADC_1", ignorar_cache=True)
    assert np_arr.dtype == np.float32
    assert vtk_img.GetScalarTypeAsString() == "float"
    assert float(np_arr[0, 6, 6]) == pytest.approx(0.85, rel=1e-4)
    assert float(np_arr[3, 6, 6]) == pytest.approx(1.15, rel=1e-4)
    assert props["SequenceType"] == "ADC"
    assert props["ScalarDtype"] == "float32"

    # Roundtrip do cache RAW preservando float32 exato
    prefix_rt = str(tmp_path / "cache_rt" / "vol_rt")
    geom = VolumeGeometry.create((1.0, 1.0, 4.0), (0.0, 0.0, 0.0), (1, 0, 0, 0, 1, 0, 0, 0, 1))
    salvar_cache_raw_async(np_arr, geom.spacing, geom.to_vtk_origin_ras(), geom.direction_lps, props, prefix_rt, origin_lps=geom.origin_lps)
    for _ in range(50):
        if os.path.exists(prefix_rt + ".json"):
            break
        time.sleep(0.02)
    cached = carregar_cache_raw_disco(prefix_rt)
    assert cached is not None
    vtk_c, np_c, _meta_c = cached
    assert np_c.dtype == np.float32
    assert vtk_c.GetScalarTypeAsString() == "float"
    assert np.allclose(np_c, np_arr)

    # RM uint16 excedendo int16 (> 32767) deve preservar uint16 sem clipping nem bit-shift
    pasta_u16 = tmp_path / "mr_u16"
    arqs_u16: List[str] = []
    for idx in range(3):
        sl = np.zeros((16, 16), dtype=np.uint16)
        sl[4:12, 4:12] = 50000 + idx * 1000
        arqs_u16.append(
            _salvar_dicom_mr(
                pasta_u16, f"u16_{idx:02d}.dcm", sl, series_desc="AX T2 HIGHBIT", instance_number=idx + 1, z_mm=idx * 3.0
            )
        )
    vtk_u16, _b2, arr_u16, _p2 = loader.carregar_serie(arqs_u16, series_id="MR_U16", ignorar_cache=True)
    assert arr_u16.dtype == np.uint16
    assert int(arr_u16[0, 6, 6]) == 50000
    assert int(arr_u16[2, 6, 6]) == 52000
    assert vtk_u16.GetScalarTypeAsString() == "unsigned short"

    # Philips privado ScaleSlope (2005,100E) preserva float32 sem truncar
    pasta_ph = tmp_path / "mr_philips"
    arqs_ph: List[str] = []
    for idx in range(3):
        sl = np.full((16, 16), 250, dtype=np.uint16)
        arqs_ph.append(
            _salvar_dicom_mr(
                pasta_ph,
                f"ph_{idx:02d}.dcm",
                sl,
                series_desc="AX PERFUSION",
                instance_number=idx + 1,
                z_mm=idx * 3.0,
                philips_scale_slope=100.0,
            )
        )
    _v3, _b3, arr_ph, _p3 = loader.carregar_serie(arqs_ph, series_id="MR_PH", ignorar_cache=True)
    assert arr_ph.dtype == np.float32
    assert float(arr_ph[0, 0, 0]) == pytest.approx(2.5, rel=1e-4)

    # VolumeBridge sanitiza NaN/Inf preservando float32
    arr_nan = np.array([[[0.0, np.nan], [np.inf, 1.5]]], dtype=np.float32)
    b_nan = VolumeBundle(series_key="nan", series_uid="1", np_array=arr_nan, geometry=geom)
    assert b_nan.np_array.dtype == np.float32
    assert np.all(np.isfinite(b_nan.np_array))


# ---------------------------------------------------------------------------
# 3B. Separação Multi-b (DWI b=0 vs b=1000), Multi-Eco e Fases Dinâmicas
# ---------------------------------------------------------------------------


def test_separacao_dwi_multi_b_padrao_e_privados_e_multi_eco(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        CarregadorPastasDicom,
        "_obter_caminho_cache",
        staticmethod(lambda p: str(tmp_path / f"idx_{abs(hash(p))}.json")),
    )

    # 1. DWI padrão (0018,9087) misturando b=0 e b=1000 no mesmo SeriesInstanceUID
    pasta_dwi = tmp_path / "dwi_std"
    sl = np.full((16, 16), 300, dtype=np.int16)
    uid_dwi = "1.2.826.0.1.3680043.8.498.7100"
    for idx, z_val in enumerate([0.0, 4.0, 8.0], start=1):
        _salvar_dicom_mr(pasta_dwi, f"dwi_b0_{idx}.dcm", sl, series_uid=uid_dwi, series_desc="DWI", instance_number=idx, z_mm=z_val, b_value_std=0.0)
        _salvar_dicom_mr(pasta_dwi, f"dwi_b1000_{idx}.dcm", sl + 400, series_uid=uid_dwi, series_desc="DWI", instance_number=idx + 10, z_mm=z_val, b_value_std=1000.0)

    series_dwi = CarregadorPastasDicom().escanear_pasta(str(pasta_dwi))
    assert len(series_dwi) == 2
    descs = {s["Description"]: s for s in series_dwi}
    assert "DWI (b=0)" in descs
    assert "DWI (b=1000)" in descs
    assert len(descs["DWI (b=0)"]["Files"]) == 3
    assert len(descs["DWI (b=1000)"]["Files"]) == 3
    assert descs["DWI (b=0)"]["DiffusionBValue"] == 0
    assert descs["DWI (b=1000)"]["DiffusionBValue"] == 1000

    # 2. Fallbacks privados Siemens (0019,100C), GE (0043,1039) e Philips (2001,1003)
    p_siemens = _salvar_dicom_mr(tmp_path / "priv", "siemens.dcm", sl, b_value_siemens=1000)
    p_ge = _salvar_dicom_mr(tmp_path / "priv", "ge.dcm", sl, b_value_ge=[1000001000, 8, 0, 0])
    p_philips = _salvar_dicom_mr(tmp_path / "priv", "philips.dcm", sl, b_value_philips=800.0)
    assert extrair_b_value(pydicom.dcmread(p_siemens, stop_before_pixels=True)) == 1000
    assert extrair_b_value(pydicom.dcmread(p_ge, stop_before_pixels=True)) == 1000
    assert extrair_b_value(pydicom.dcmread(p_philips, stop_before_pixels=True)) == 800

    # 3. Multi-eco + fases dinâmicas separadas em sub-séries limpas
    pasta_me = tmp_path / "multi_echo"
    uid_me = "1.2.826.0.1.3680043.8.498.7200"
    for idx, z_val in enumerate([0.0, 5.0], start=1):
        _salvar_dicom_mr(pasta_me, f"e1_{idx}.dcm", sl, series_uid=uid_me, series_desc="DUAL T2", instance_number=idx, z_mm=z_val, echo_number=1, echo_time=18.0)
        _salvar_dicom_mr(pasta_me, f"e2_{idx}.dcm", sl, series_uid=uid_me, series_desc="DUAL T2", instance_number=idx + 10, z_mm=z_val, echo_number=2, echo_time=95.0)
    series_me = CarregadorPastasDicom().escanear_pasta(str(pasta_me))
    assert len(series_me) == 2
    assert any("Eco 1" in s["Description"] and "18ms" in s["Description"] for s in series_me)
    assert any("Eco 2" in s["Description"] and "95ms" in s["Description"] for s in series_me)

    pasta_dyn = tmp_path / "dynamic_mr"
    uid_dyn = "1.2.826.0.1.3680043.8.498.7300"
    for idx, z_val in enumerate([0.0, 5.0], start=1):
        _salvar_dicom_mr(pasta_dyn, f"t1_{idx}.dcm", sl, series_uid=uid_dyn, series_desc="DCE T1", instance_number=idx, z_mm=z_val, temporal_pos=1)
        _salvar_dicom_mr(pasta_dyn, f"t2_{idx}.dcm", sl, series_uid=uid_dyn, series_desc="DCE T1", instance_number=idx + 10, z_mm=z_val, temporal_pos=2)
    series_dyn = CarregadorPastasDicom().escanear_pasta(str(pasta_dyn))
    assert len(series_dyn) == 2
    assert {s["Description"] for s in series_dyn} == {"DCE T1 (Fase 1)", "DCE T1 (Fase 2)"}


# ---------------------------------------------------------------------------
# 3C. Auto-Windowing de RM Orientado ao Foreground + Classificação + Validação DICOM
# ---------------------------------------------------------------------------


def test_auto_windowing_mr_foreground_com_fundo_preto_dominante() -> None:
    # Classificador para todas as sequências clínicas
    assert MriSequenceClassifier.classificar("AX T1 MPRAGE") == "T1"
    assert MriSequenceClassifier.classificar("AX T1 +C POS GADOLINIO") == "T1+C"
    assert MriSequenceClassifier.classificar("AX T2 TSE") == "T2"
    assert MriSequenceClassifier.classificar("SAG FLAIR 3D") == "FLAIR"
    assert MriSequenceClassifier.classificar("AX DWI b1000") == "DWI"
    assert MriSequenceClassifier.classificar("AX ADC MAP") == "ADC"
    assert MriSequenceClassifier.classificar("AX SWI T2* HEMO") == "SWI"
    assert MriSequenceClassifier.classificar("3D TOF MRA WILLIS") == "TOF"

    # Volume com 82% fundo preto/ar (0..12) e 18% parênquima cerebral (400..900)
    rng = np.random.default_rng(42)
    vol = rng.integers(0, 12, size=(12, 64, 64), dtype=np.int16)
    vol[:, 20:44, 20:44] = rng.integers(400, 900, size=(12, 24, 24), dtype=np.int16)

    fg = extrair_voxels_foreground_mr(vol, seq_type="FLAIR")
    assert fg.size > 0
    assert float(np.percentile(fg, 5.0)) >= 380.0  # Fundo preto/ar completamente filtrado!

    res = calcular_auto_window_mr(vol, descricao="AX FLAIR", validar_dicom=False)
    assert res is not None
    ww, wl = res
    assert 350.0 <= ww <= 600.0
    assert 550.0 <= wl <= 750.0

    # Validação de tags DICOM WW/WL: rejeita tag absurda, aceita tag coerente
    assert validar_ww_wl_dicom_mr(1.0, 0.0, fg) is None
    assert validar_ww_wl_dicom_mr(4096.0, 2048.0, fg) is None
    assert validar_ww_wl_dicom_mr(500.0, 650.0, fg) == (500.0, 650.0)

    props_quebradas: Dict[str, Any] = {
        "Modality": "MR",
        "Description": "AX FLAIR",
        "WindowWidth": 1.0,
        "WindowCenter": 0.0,
    }
    aplicar_auto_window_mr_serie(vol, props_quebradas)
    assert props_quebradas["WindowSource"] == "AUTO_MR"
    assert float(props_quebradas["WindowWidth"]) > 300.0
    assert float(props_quebradas["MrDynamicRange"]) > 300.0


# ---------------------------------------------------------------------------
# 3D. Sensibilidade Proporcional W/L + Presets Relativos RM + 2D/3D/HUD RM
# ---------------------------------------------------------------------------


def test_sensibilidade_proporcional_wl_mr_e_presets_relativos_e_atalhos(qapp: QApplication) -> None:
    # Escala proporcional: ADC (0–3) vs MR 12-bit (0–1200) vs MR 16-bit (0–65000) vs CT fixo
    sens_adc, min_adc = calcular_sensibilidade_wl_efetiva(2.0, "MR", dynamic_range=3.0)
    sens_12b, _ = calcular_sensibilidade_wl_efetiva(2.0, "MR", dynamic_range=1200.0)
    sens_16b, _ = calcular_sensibilidade_wl_efetiva(2.0, "MR", dynamic_range=65000.0)
    sens_ct, min_ct = calcular_sensibilidade_wl_efetiva(2.0, "CT", dynamic_range=65000.0)

    assert sens_adc == pytest.approx(0.01)
    assert min_adc < 0.05
    assert sens_12b == pytest.approx(4.0)
    assert sens_16b == pytest.approx(65000.0 / 300.0)
    assert sens_ct == 2.0 and min_ct == 1.0

    # Presets relativos de RM sobre volume real (nunca valores fixos de HU de TC)
    rng = np.random.default_rng(7)
    vol_mr = np.zeros((10, 48, 48), dtype=np.float32)
    vol_mr[:, 10:38, 10:38] = rng.uniform(0.5, 2.5, size=(10, 28, 28)).astype(np.float32)
    vol_mr[:, 22:26, 22:26] = 2.95  # vaso / destaque

    assert set(ATALHOS_PRESETS_MR.keys()) == {"1", "2", "3", "4", "5", "6"}
    resultados_mr: Dict[str, Tuple[float, float]] = {}
    for chave in ("mr_auto", "mr_alto_contraste", "mr_parenquima_suave", "mr_dwi", "mr_swi", "mr_tof"):
        res = calcular_preset_mr_relativo(vol_mr, chave, descricao="AX DWI")
        assert res is not None
        ww, wl = res
        assert 0.0 < ww < 5.0
        assert 0.0 < wl < 3.5
        resultados_mr[chave] = (ww, wl)

    assert resultados_mr["mr_alto_contraste"][0] < resultados_mr["mr_parenquima_suave"][0]
    assert resultados_mr["mr_tof"][1] > resultados_mr["mr_swi"][1]

    # Atalhos 1–6 despacham presets RM quando série ativa é MR (e menu Janela ▾ adapta-se)
    store = ViewerStore()
    store.set_active_series("mr_1", {"Modality": "MR", "Description": "AX FLAIR"})
    fake_win = MagicMock()
    fake_win.store = store
    fake_win._prop_dicom_ref = {"Modality": "MR", "Description": "AX FLAIR"}
    fake_win._np_view_ref = vol_mr
    fake_win.coordenador_navegacao = None
    fake_win.coordenador_exibicao = None
    gf = GerenciadorFerramentas(fake_win, store=store)
    fake_win.gerenciador_ferramentas = gf

    filtro_kb = FiltroTeclado(fake_win, store=store)
    w_host = QWidget()
    w_host.show()
    w_host.setFocus()
    qapp.processEvents()
    try:
        ev1 = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_1, Qt.KeyboardModifier.NoModifier, "1")
        assert filtro_kb.eventFilter(w_host, ev1) is True
        assert store.window_width < 5.0  # Aplicou preset MR relativo (~2.0), não Cérebro CT (80 HU)!
    finally:
        w_host.close()

    # Menu Janela ▾ troca entre CT e RM
    from PyQt6.QtWidgets import QMenu

    fake_win.menu_presets = QMenu()
    atualizar_menu_presets_modalidade(fake_win, "MR")
    rotulos_mr = [a.text() for a in fake_win.menu_presets.actions() if a.text()]
    assert any("Auto" in r for r in rotulos_mr)
    assert any("TOF" in r for r in rotulos_mr)
    assert all("80" not in r for r in rotulos_mr)

    atualizar_menu_presets_modalidade(fake_win, "CT")
    rotulos_ct = [a.text() for a in fake_win.menu_presets.actions() if a.text()]
    assert any("Cérebro" in r for r in rotulos_ct)


def test_renderizacao_2d_3d_tof_e_hud_decimal_mr(qapp: QApplication) -> None:
    # 1. Renderização 2D MR: OutValue == 0.0 (nunca -1024), interpolação Cúbica em GPU e Linear em SW
    rng = np.random.default_rng(123)
    vol_tof = np.zeros((12, 48, 48), dtype=np.uint16)
    vol_tof[:, 8:40, 8:40] = rng.integers(120, 260, size=(12, 32, 32), dtype=np.uint16)  # parênquima
    vol_tof[:, 22:26, 22:26] = rng.integers(750, 980, size=(12, 4, 4), dtype=np.uint16)  # artéria TOF brilhante

    geom = VolumeGeometry.create((0.5, 0.5, 1.0), (0, 0, 0), (1, 0, 0, 0, 1, 0, 0, 0, 1))
    bundle_tof = VolumeBundle(series_key="tof", series_uid="1.9", np_array=vol_tof, geometry=geom, metadata={"Modality": "MR"})

    nav2d = Navegador2D()
    rnd = vtkRenderer()
    nav2d.configurar_mpr(bundle_tof.vtk_image, {"Axial": rnd})
    mapper = nav2d.mappers["Axial"]
    ator = nav2d.atores["Axial"]

    prof_gpu = build_profile_for_tier(HardwareTier.INTEGRATED_GPU)
    configurar_renderizacao_2d_modalidade(mapper, ator, bundle_tof.vtk_image, modalidade="MR", hardware_profile=prof_gpu)
    assert mapper.GetInterpolator().GetOutValue() == pytest.approx(0.0)
    assert mapper.GetBackground() == 0
    assert ator.GetProperty().GetInterpolationTypeAsString() == "Cubic"

    prof_sw = build_profile_for_tier(HardwareTier.SOFTWARE_FALLBACK)
    configurar_renderizacao_2d_modalidade(mapper, ator, bundle_tof.vtk_image, modalidade="MR", hardware_profile=prof_sw)
    assert ator.GetProperty().GetInterpolationTypeAsString() == "Linear"

    # Arraste de W/L direto proporcional em MR no filtro
    nav2d.definir_contexto_serie({"Modality": "MR", "MrDynamicRange": 3.0})
    nav2d.atualizar_janelamento("Axial", 2.0, 1.0)
    fake_filtro = MagicMock()
    fake_filtro.nome_visao = "Axial"
    fake_filtro.navegador_2d = nav2d
    fake_filtro.janelamento_callback = None
    executar_janelamento_direto(fake_filtro, dx=50.0, dy=0.0, cfg=preset_config("ohif"))
    assert float(ator.GetProperty().GetColorWindow()) == pytest.approx(2.5, rel=1e-3)

    # 2. Transfer Function 3D TOF calibrada por percentis reais (p85–p99.8), sem limiar fixo de HU
    op_tf = vtkPiecewiseFunction()
    col_tf = vtkColorTransferFunction()
    vol_prop = vtkVolumeProperty()
    faixa_tof = aplicar_tf_mr_tof(op_tf, col_tf, vol_prop, bundle_tof.vtk_image)
    assert faixa_tof is not None
    p85, p998 = faixa_tof
    assert p85 > 180.0 and p998 >= 750.0
    assert op_tf.GetValue(0.0) == pytest.approx(0.0)
    assert op_tf.GetValue(p85) == pytest.approx(0.0)
    assert op_tf.GetValue(p998) > 0.90

    # 3. HUD MR: inteiro exibe SI; float32/ADC exibe mm²/s com casas decimais
    hud_mr_int = formatar_hud_inferior_esquerdo(5, 24, 2.0, 1200.0, 600.0, cursor_valor=410.0, modalidade="MR", scalar_dtype="int16", sequence_type="FLAIR")
    assert "410 SI" in hud_mr_int

    hud_mr_float = formatar_hud_inferior_esquerdo(5, 24, 2.0, 850.5, 420.25, cursor_valor=312.75, modalidade="MR", scalar_dtype="float32", sequence_type="T1")
    assert "312.75 SI" in hud_mr_float
    assert "W: 850.50" in hud_mr_float

    hud_adc = formatar_hud_inferior_esquerdo(5, 24, 2.0, 2.15, 1.25, cursor_valor=0.845, modalidade="MR", scalar_dtype="float32", sequence_type="ADC")
    assert "0.845 mm²/s" in hud_adc
    assert "W: 2.150" in hud_adc


def test_montar_volume_no_quadrante_ignora_quadrante_deletado_ou_layout_trocado(qapp: QApplication) -> None:
    """Regressão: callback assíncrono não deve falhar com RuntimeError se o layout mudou e deletou o QLabel."""
    from controladores.gerenciador_prefetch import GerenciadorPrefetchECache
    from exibicao.multiplas_telas import LayoutDinamico

    layout_antigo = LayoutDinamico()
    layout_antigo.configurar_grade(1, 2)
    q_stale = layout_antigo.visoes["TELA 2"]

    layout_novo = LayoutDinamico()
    layout_novo.configurar_grade(1, 2)

    store = ViewerStore()
    fake_win = MagicMock()
    fake_win.store = store
    fake_win.cache_series = {}
    fake_win.buffers_vivos = {}
    fake_win.coordenador_exibicao.widget_layout_ativo = layout_novo
    fake_win.coordenador_navegacao = MagicMock()

    prefetch = GerenciadorPrefetchECache(
        main_window=fake_win,
        store=store,
        on_cursor_espera=lambda _b: None,
        on_erro_carregamento=lambda _m: None,
    )

    arr = np.full((4, 8, 8), 120, dtype=np.int16)
    vol = numpy_to_vtk_image(arr, VolumeGeometry.create((1.0, 1.0, 1.0), (0, 0, 0), (1, 0, 0, 0, 1, 0, 0, 0, 1)))
    res_tupla = (vol, MagicMock(), arr, {"Modality": "MR", "WindowWidth": 400.0, "WindowCenter": 200.0})

    # 1. Quadrante ainda vivo, porém pertencente ao layout substituído
    prefetch._montar_volume_no_quadrante(q_stale, "ser_obsoleta_1", res_tupla, from_cache=False)
    fake_win.coordenador_navegacao.inicializar_tela_dinamica.assert_not_called()
    assert "ser_obsoleta_1" in fake_win.cache_series

    # 2. Quadrante efetivamente destruído em C++ (QLabel deletado via deleteLater + processEvents)
    for q in layout_antigo.todas_telas:
        q.interactor.Finalize()
    layout_antigo.deleteLater()
    qapp.processEvents()

    prefetch._montar_volume_no_quadrante(q_stale, "ser_obsoleta_2", res_tupla, from_cache=False)
    fake_win.coordenador_navegacao.inicializar_tela_dinamica.assert_not_called()
    assert "ser_obsoleta_2" in fake_win.cache_series

    for q in layout_novo.todas_telas:
        q.interactor.Finalize()
    layout_novo.close()

