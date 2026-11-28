# -*- coding: utf-8 -*-
"""Testes clínicos do Motor de Janelamento Automático por Cabeçalhos DICOM (`core/auto_windowing.py`)."""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, List
from unittest.mock import MagicMock

import numpy as np
from pydicom.dataset import FileDataset, FileMetaDataset
from pydicom.multival import MultiValue
from pydicom.uid import UID, ExplicitVRLittleEndian, generate_uid

from carregamento.carregamento_dicom import CarregadorDicom
from core.auto_windowing import (
    aplicar_auto_windowing_serie,
    extrair_cabecalhos_windowing_dataset,
    inferir_janelamento_automatico,
    inferir_janelamento_ct,
    inferir_janelamento_mr,
    selecionar_par_wl_ct_dicom,
)


def _salvar_fatia_dcm(destino: Path, *, pixels: np.ndarray, z_mm: float, inst: int, **tags: Any) -> Path:
    fm = FileMetaDataset()
    fm.MediaStorageSOPClassUID = UID("1.2.840.10008.5.1.4.1.1.2")
    fm.MediaStorageSOPInstanceUID = generate_uid()
    fm.TransferSyntaxUID = ExplicitVRLittleEndian
    ds = FileDataset(str(destino), {}, file_meta=fm, preamble=b"\0" * 128)
    ds.StudyInstanceUID = "1.2.826.0.1.3680043.8.498.100"
    ds.SeriesInstanceUID = tags.pop("SeriesInstanceUID", "1.2.826.0.1.3680043.8.498.200")
    ds.Modality = tags.pop("Modality", "CT")
    ds.SeriesDescription = tags.pop("SeriesDescription", "SERIE TESTE")
    ds.SeriesNumber = 1
    ds.InstanceNumber = inst
    ds.ImagePositionPatient = [0.0, 0.0, float(z_mm)]
    ds.ImageOrientationPatient = [1.0, 0.0, 0.0, 0.0, 1.0, 0.0]
    ds.PixelSpacing = [0.7, 0.7]
    ds.Rows, ds.Columns = int(pixels.shape[0]), int(pixels.shape[1])
    ds.SamplesPerPixel = 1
    ds.PhotometricInterpretation = "MONOCHROME2"
    ds.BitsAllocated = int(pixels.dtype.itemsize * 8)
    ds.BitsStored = 12 if pixels.dtype == np.uint16 else 16
    ds.HighBit = ds.BitsStored - 1
    ds.PixelRepresentation = 0 if pixels.dtype == np.uint16 else 1
    ds.RescaleSlope = 1
    ds.RescaleIntercept = -1024 if ds.Modality == "CT" else 0
    for k, v in tags.items():
        setattr(ds, k, v)
    ds.PixelData = pixels.tobytes()
    ds.save_as(str(destino), enforce_file_format=True)
    return destino


def test_ct_cranio_osso_kernel_generico_pulmao_vs_partes_moles_e_angio() -> None:
    # 1. CT Crânio com kernel suave -> 80/40
    d_brain = inferir_janelamento_ct({
        "Modality": "CT", "SeriesDescription": "AXIAL CRANIO 2.0MM", "ConvolutionKernel": "H31s",
    })
    assert (d_brain.window_width, d_brain.window_level) == (80.0, 40.0)
    assert d_brain.source == "kernel/description"
    assert d_brain.preset_key == "cerebro"

    # 2. CT Osso via ConvolutionKernel mesmo com descrição genérica (H60, H70, Hr60, FC30, YB) -> 2500/500
    for kern in ("H60s", "H70h", "Hr60f", "FC30", "YB", "BONEPLUS"):
        d_bone = inferir_janelamento_ct({
            "Modality": "CT", "SeriesDescription": "AXIAL 1.0MM", "BodyPartExamined": "HEAD",
            "ConvolutionKernel": kern,
        })
        assert (d_bone.window_width, d_bone.window_level) == (2500.0, 500.0), f"Falhou kernel {kern}"
        assert d_bone.source == "kernel/description"
        assert d_bone.preset_key == "osso"

    # 3. CT Pulmão (kernel B70/Bl57/FC52 ou descrição explícita pulmão) -> 1500/-600
    for meta_lung in (
        {"Modality": "CT", "SeriesDescription": "AXIAL 1.5MM", "ConvolutionKernel": "B70f"},
        {"Modality": "CT", "SeriesDescription": "TORAX 1MM", "ConvolutionKernel": "Bl57"},
        {"Modality": "CT", "SeriesDescription": "CHEST", "ConvolutionKernel": "FC52"},
        {"Modality": "CT", "SeriesDescription": "TORAX PULMAO 1.0MM", "ConvolutionKernel": "Br40"},
    ):
        d_lung = inferir_janelamento_ct(meta_lung)
        assert (d_lung.window_width, d_lung.window_level) == (1500.0, -600.0)
        assert d_lung.source == "kernel/description"
        assert d_lung.preset_key == "pulmao"

    # 4. CT Tórax/Abdome/Pelve/Pescoço partes moles com kernel suave -> 400/40 (NÃO Pulmão!)
    for desc_soft in ("TORAX MEDIASTINO 2MM", "TORAX PARTES MOLES", "ABDOME PELVE VENOSO", "TX STD", "PESCOCO SOFT"):
        d_soft = inferir_janelamento_ct({
            "Modality": "CT", "SeriesDescription": desc_soft, "ConvolutionKernel": "STANDARD",
        })
        assert (d_soft.window_width, d_soft.window_level) == (400.0, 40.0), f"Falhou {desc_soft}"
        assert d_soft.source == "kernel/description"
        assert d_soft.preset_key == "abdome"

    # 5. Angio-TC (descrição vascular OU contraste + corte fino <= 1.25 mm + contexto vascular) -> 600/150
    d_angio1 = inferir_janelamento_ct({"Modality": "CT", "SeriesDescription": "ANGIO POLIGONO WILLIS 0.625"})
    assert (d_angio1.window_width, d_angio1.window_level) == (600.0, 150.0)
    assert d_angio1.preset_key == "angio_tc"

    d_angio2 = inferir_janelamento_ct({
        "Modality": "CT", "SeriesDescription": "CAROTIDAS 0.75MM", "ConvolutionKernel": "Bv40",
        "ContrastBolusAgent": "IOMERON 400", "SliceThickness": 0.75,
    })
    assert (d_angio2.window_width, d_angio2.window_level) == (600.0, 150.0)
    assert d_angio2.source == "kernel/description"


def test_ct_localizer_nunca_forca_cerebro_e_multivalue_dicom_wl() -> None:
    # Localizer com descrição contendo CRANIO + janela DICOM válida -> usa DICOM, nunca 80/40
    d_loc_dcm = inferir_janelamento_ct({
        "Modality": "CT",
        "ImageType": "ORIGINAL\\PRIMARY\\LOCALIZER",
        "SeriesDescription": "SCOUT CRANIO LAT",
        "WindowWidth": 550.0,
        "WindowCenter": 60.0,
    })
    assert (d_loc_dcm.window_width, d_loc_dcm.window_level) == (550.0, 60.0)
    assert d_loc_dcm.source == "dicom_wl"

    # Localizer sem DICOM W/L válido -> auto-windowing por percentil (nunca 80/40)
    vol_scout = np.linspace(-900, 600, num=64 * 64, dtype=np.int16).reshape((1, 64, 64))
    d_loc_auto = inferir_janelamento_ct(
        {"Modality": "CT", "ImageType": "ORIGINAL\\PRIMARY\\SCOUT", "SeriesDescription": "TOPOGRAMA CRANIO"},
        np_array=vol_scout,
    )
    assert d_loc_auto.source == "localizer_auto"
    assert (d_loc_auto.window_width, d_loc_auto.window_level) != (80.0, 40.0)
    assert 1000.0 <= d_loc_auto.window_width <= 1600.0

    # MultiValue em WindowCenter/WindowWidth + WindowCenterWidthExplanation
    meta_mv = {
        "Modality": "CT",
        "SeriesDescription": "SERIE GENERICA 2",
        "WindowWidthRaw": MultiValue(float, ["400", "2500"]),
        "WindowCenterRaw": MultiValue(float, ["40", "500"]),
        "WindowCenterWidthExplanation": MultiValue(str, ["SOFT TISSUE", "BONE"]),
    }
    par_bone = selecionar_par_wl_ct_dicom(meta_mv, prefer_keywords=("BONE",))
    assert par_bone is not None and (par_bone[0], par_bone[1]) == (2500.0, 500.0)
    d_mv = inferir_janelamento_ct(meta_mv)
    assert (d_mv.window_width, d_mv.window_level) == (400.0, 40.0)
    assert d_mv.source == "dicom_wl"

    # Par corrompido no índice 0 (W=0) + válido no índice 1 -> descarta índice 0 e usa índice 1
    meta_corrupt_first = {
        "Modality": "CT",
        "SeriesDescription": "SERIE GENERICA 3",
        "WindowWidthRaw": [0.0, 350.0],
        "WindowCenterRaw": [-5000.0, 45.0],
    }
    d_skip = inferir_janelamento_ct(meta_corrupt_first)
    assert (d_skip.window_width, d_skip.window_level) == (350.0, 45.0)
    assert d_skip.source == "dicom_wl"

    # Todos os pares DICOM fora de escala (W=90000, L=5000) -> descartados -> fallback 400/40
    d_bad = inferir_janelamento_ct({
        "Modality": "CT", "SeriesDescription": "SERIE GENERICA 4",
        "WindowWidth": 90000.0, "WindowCenter": 5000.0,
    })
    assert (d_bad.window_width, d_bad.window_level) == (400.0, 40.0)
    assert d_bad.source == "ct_fallback"


def test_mr_classificacao_fisica_flair_dwi_adc_e_validacao_foreground() -> None:
    rng = np.random.default_rng(7)
    vol = np.zeros((16, 64, 64), dtype=np.int16)
    vol[:, 12:52, 12:52] = rng.integers(300, 1400, size=(16, 40, 40), dtype=np.int16)

    # FLAIR inferido por tags físicas (ScanningSequence=IR, TR=9000, TE=120, TI=2500) com descrição genérica
    d_flair = inferir_janelamento_mr(
        {
            "Modality": "MR", "SeriesDescription": "AXIAL 5MM",
            "ScanningSequence": "IR", "RepetitionTime": 9000.0, "EchoTime": 120.0, "InversionTime": 2500.0,
            "WindowWidth": 10.0, "WindowCenter": 9999.0,  # janela DICOM inválida/fora do foreground
        },
        np_array=vol,
    )
    assert d_flair is not None
    assert d_flair.sequence_type == "FLAIR"
    assert d_flair.source == "mr_foreground"
    assert 600.0 < d_flair.window_width < 1300.0
    assert 600.0 < d_flair.window_level < 1100.0

    # DWI inferido por DiffusionBValue com janela DICOM coerente -> aceita DICOM
    d_dwi = inferir_janelamento_mr(
        {
            "Modality": "MR", "SeriesDescription": "SEQ 5",
            "DiffusionBValue": 1000, "WindowWidth": 1000.0, "WindowCenter": 850.0,
        },
        np_array=vol,
    )
    assert d_dwi is not None
    assert d_dwi.sequence_type == "DWI"
    assert d_dwi.source == "dicom_wl"
    assert (d_dwi.window_width, d_dwi.window_level) == (1000.0, 850.0)

    # ADC com float32 e janela DICOM ausente -> mr_foreground sem truncar escala decimal
    vol_adc = np.zeros((8, 48, 48), dtype=np.float32)
    vol_adc[:, 8:40, 8:40] = rng.uniform(0.5, 2.5, size=(8, 32, 32)).astype(np.float32)
    d_adc = inferir_janelamento_mr(
        {"Modality": "MR", "SeriesDescription": "ADC MAP", "ImageType": "DERIVED\\PRIMARY\\ADC"},
        np_array=vol_adc,
    )
    assert d_adc is not None
    assert d_adc.sequence_type == "ADC"
    assert d_adc.source == "mr_foreground"
    assert 0.5 < d_adc.window_width < 2.5
    assert 0.8 < d_adc.window_level < 2.2


def test_leitura_fatia_central_log_debug_e_nao_sobrescreve_ajuste_manual(tmp_path: Path, caplog: Any) -> None:
    # Fatia 0 tem descrição genérica/sem kernel; fatia central (índice 2 de 5) traz kernel H70s (Osso) + MultiValue
    px = np.full((32, 32), 1100, dtype=np.uint16)
    arquivos: List[str] = []
    for idx in range(5):
        extras: dict[str, Any] = {
            "SeriesDescription": "AXIAL 1MM",
            "WindowWidth": [400, 2500] if idx == 2 else 400,
            "WindowCenter": [40, 500] if idx == 2 else 40,
            "WindowCenterWidthExplanation": ["SOFT", "BONE"] if idx == 2 else "SOFT",
        }
        if idx == 2:
            extras["ConvolutionKernel"] = "H70s"
        p = _salvar_fatia_dcm(tmp_path / f"ct_{idx}.dcm", pixels=px, z_mm=float(idx) * 1.0, inst=idx + 1, **extras)
        arquivos.append(str(p))

    caplog.set_level(logging.DEBUG, logger="core.auto_windowing")
    carregador = CarregadorDicom()
    _vtk, _bundle, _arr, props = carregador.carregar_serie(arquivos, series_id="1.2.826.0.1.3680043.8.498.200", ignorar_cache=True)

    assert props["ConvolutionKernel"] == "H70s"
    assert (props["WindowWidth"], props["WindowCenter"]) == (2500.0, 500.0)
    assert props["AutoWindowSource"] == "kernel/description"
    assert any("source=kernel/description" in rec.message for rec in caplog.records)

    # Verifica que extrair_cabecalhos_windowing_dataset preserva listas MultiValue e que ajuste manual não é sobrescrito
    ds_mid = MagicMock()
    ds_mid.WindowWidth = MultiValue(float, ["400", "1500"])
    ds_mid.WindowCenter = MultiValue(float, ["40", "-600"])
    ds_mid.WindowCenterWidthExplanation = MultiValue(str, ["MEDIASTINUM", "LUNG"])
    ds_mid.ConvolutionKernel = "B30f"
    ds_mid.BodyPartExamined = "CHEST"
    ds_mid.ContrastBolusAgent = ""
    ds_mid.SeriesDescription = "TORAX MEDIASTINO"
    ds_mid.ProtocolName = ""
    ds_mid.ImageType = ["ORIGINAL", "PRIMARY", "AXIAL"]
    ds_mid.SliceThickness = 2.0
    ds_mid.ScanningSequence = None
    ds_mid.SequenceVariant = None
    ds_mid.RepetitionTime = None
    ds_mid.EchoTime = None
    ds_mid.InversionTime = None
    cab = extrair_cabecalhos_windowing_dataset(ds_mid)
    assert cab["WindowWidthRaw"] == [400.0, 1500.0]
    assert cab["WindowCenterRaw"] == [40.0, -600.0]
    assert cab["WindowCenterWidthExplanation"] == ["MEDIASTINUM", "LUNG"]
    dec = inferir_janelamento_automatico({"Modality": "CT", **cab})
    assert dec is not None and (dec.window_width, dec.window_level) == (400.0, 40.0)

    # Simula ajuste manual posterior do usuário no GerenciadorFerramentas (não volta ao automático)
    from PyQt6.QtWidgets import QApplication
    from controladores.gerenciador_ferramentas import GerenciadorFerramentas
    from core.viewer_store import ViewerStore

    _app = QApplication.instance() or QApplication([])
    store = ViewerStore()
    win = MagicMock()
    win.store = store
    win.coordenador_navegacao = MagicMock()
    win.coordenador_exibicao.widget_layout_ativo.visoes = {}
    gf = GerenciadorFerramentas(win, store=store)
    gf.aplicar_ww_wl(dec.window_width, dec.window_level, render=False)
    assert (store.window_width, store.window_level) == (400.0, 40.0)
    gf.on_mouse_janelamento_changed(120.0, 35.0)
    assert (store.window_width, store.window_level) == (120.0, 35.0)
