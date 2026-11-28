# -*- coding: utf-8 -*-
"""Testes de equivalência clínica, zero-copy e priorização I/O das otimizações de carregamento."""
from __future__ import annotations

import os
import threading
import time
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import numpy as np
import pydicom
from pydicom.dataset import Dataset, FileDataset, FileMetaDataset
from pydicom.sequence import Sequence
from pydicom.uid import UID, ExplicitVRLittleEndian, ImplicitVRLittleEndian, generate_uid

from carregamento.cache_raw import salvar_cache_raw_async
from carregamento.carregamento_pastas_dicom import _ler_meta_rapido
from carregamento.fast_dicom_io import decodificar_fatia_raw_fast, ler_meta_dicom_rapido
from core.io_gate import (
    acquire_foreground_load,
    is_foreground_load_active,
    release_foreground_load,
    reset_io_gate_for_tests,
)
from core.volume_bridge import VolumeGeometry, numpy_to_vtk_image, obter_scalar_range_rapido


def _criar_dicom_sintetico(
    destino: Path,
    *,
    pixels: np.ndarray,
    tsuid: Any = ExplicitVRLittleEndian,
    modality: str = "CT",
    bits_stored: int = 12,
    high_bit: int = 11,
    pixel_rep: int = 0,
    slope: float = 1.0,
    intercept: float = -1024.0,
    com_sq_indefinida: bool = False,
    com_csa_privado: bool = False,
    charset: str = "ISO_IR 192",
    desc: str = "Tórax Arterial 1mm",
    extras: Any = None,
) -> Path:
    fm = FileMetaDataset()
    fm.MediaStorageSOPClassUID = UID("1.2.840.10008.5.1.4.1.1.2")
    fm.MediaStorageSOPInstanceUID = generate_uid()
    fm.TransferSyntaxUID = tsuid
    ds = FileDataset(str(destino), {}, file_meta=fm, preamble=b"\0" * 128)
    ds.SpecificCharacterSet = charset
    ds.PatientName = "TESTE^CLINICO"
    ds.StudyInstanceUID = "1.2.3.4.5.100"
    ds.SeriesInstanceUID = "1.2.3.4.5.200"
    ds.StudyDescription = "TC Tórax"
    ds.SeriesDescription = desc
    ds.StudyDate = "20260501"
    ds.Modality = modality
    ds.SeriesNumber = 3
    ds.InstanceNumber = 7
    ds.ImageType = ["ORIGINAL", "PRIMARY", "AXIAL"]
    ds.ImagePositionPatient = [-120.5, -135.25, 42.5]
    ds.ImageOrientationPatient = [1.0, 0.0, 0.0, 0.0, 1.0, 0.0]
    ds.PixelSpacing = [0.7, 0.7]
    ds.SliceThickness = 1.25
    ds.FrameOfReferenceUID = "1.2.3.4.5.999"
    ds.Rows, ds.Columns = int(pixels.shape[0]), int(pixels.shape[1])
    ds.SamplesPerPixel = 1
    ds.PhotometricInterpretation = "MONOCHROME2"
    ds.BitsAllocated = int(pixels.dtype.itemsize * 8)
    ds.BitsStored = bits_stored
    ds.HighBit = high_bit
    ds.PixelRepresentation = pixel_rep
    ds.RescaleSlope = slope
    ds.RescaleIntercept = intercept

    if com_sq_indefinida:
        sub = Dataset()
        sub.ReferencedSOPClassUID = "1.2.840.10008.5.1.4.1.1.2"
        sub.ReferencedSOPInstanceUID = generate_uid()
        nested = Dataset()
        nested.CodeValue = "12345"
        nested.CodeMeaning = "Nested Test Item"
        sub.PurposeOfReferenceCodeSequence = Sequence([nested])
        ds.ReferencedImageSequence = Sequence([sub])

    if com_csa_privado:
        ds.add_new((0x0029, 0x0010), "LO", "SIEMENS CSA HEADER")
        ds.add_new((0x0029, 0x1010), "OB", b"\xAB" * 32768)

    if callable(extras):
        extras(ds)

    ds.PixelData = pixels.tobytes()
    ds.save_as(str(destino), enforce_file_format=True)
    return destino


def test_fast_header_scanner_equivale_pydicom_explicit_implicit_sq_e_mr(tmp_path: Path) -> None:
    px = np.arange(64 * 64, dtype=np.uint16).reshape((64, 64)) & 0x0FFF
    p_exp = _criar_dicom_sintetico(
        tmp_path / "ct_exp.dcm", pixels=px, tsuid=ExplicitVRLittleEndian,
        com_sq_indefinida=True, com_csa_privado=True,
    )
    meta_fast = ler_meta_dicom_rapido(str(p_exp))
    assert meta_fast is not None
    assert meta_fast["uid"] == "1.2.3.4.5.200"
    assert meta_fast["desc"] == "Tórax Arterial 1mm"
    assert meta_fast["modality"] == "CT"
    assert meta_fast["rows"] == 64 and meta_fast["cols"] == 64
    assert meta_fast["inst"] == 7 and meta_fast["slice_thickness"] == "1.2"
    assert meta_fast["iop"] == (1.0, 0.0, 0.0, 0.0, 1.0, 0.0)
    assert abs(float(meta_fast["z_pos"]) - 42.5) < 1e-5

    # Implicit VR Little Endian
    p_imp = _criar_dicom_sintetico(
        tmp_path / "ct_imp.dcm", pixels=px, tsuid=ImplicitVRLittleEndian,
        com_sq_indefinida=True, charset="ISO_IR 100", desc="Abdomen Pré",
    )
    meta_imp = ler_meta_dicom_rapido(str(p_imp))
    assert meta_imp is not None
    assert meta_imp["uid"] == "1.2.3.4.5.200"
    assert meta_imp["desc"] == "Abdomen Pré"
    assert meta_imp["rows"] == 64 and meta_imp["cols"] == 64

    # RM com GE b-value Signa (>= 100000) + EchoTime + TemporalPosition
    def _mr_extras(ds: FileDataset) -> None:
        ds.EchoTime = 84.5
        ds.EchoNumbers = 2
        ds.TemporalPositionIdentifier = 3
        ds.add_new((0x0043, 0x1039), "IS", "1000001000\\8\\0\\0")

    p_mr = _criar_dicom_sintetico(
        tmp_path / "mr_dwi.dcm", pixels=px, modality="MR", slope=1.0, intercept=0.0,
        com_csa_privado=True, extras=_mr_extras,
    )
    meta_mr = ler_meta_dicom_rapido(str(p_mr))
    assert meta_mr is not None
    assert meta_mr["modality"] == "MR"
    assert meta_mr["b_value"] == 1000
    assert meta_mr["echo"] == 2
    assert meta_mr["echo_time"] == 84.5
    assert meta_mr["temporal_pos"] == 3

    # Arquivo sem magic DICM deve retornar None no fast scanner e funcionar via fallback pydicom
    p_raw = tmp_path / "sem_dicm.dcm"
    ds_no_pre = Dataset()
    ds_no_pre.SeriesInstanceUID = "1.2.3.4.5.200"
    ds_no_pre.StudyInstanceUID = "1.2.3.4.5.100"
    ds_no_pre.Modality = "CT"
    ds_no_pre.Rows, ds_no_pre.Columns = 64, 64
    ds_no_pre.BitsAllocated = 16
    ds_no_pre.PixelData = px.tobytes()
    pydicom.dcmwrite(str(p_raw), ds_no_pre, implicit_vr=True, little_endian=True, enforce_file_format=False)
    assert ler_meta_dicom_rapido(str(p_raw)) is None
    fb_meta = _ler_meta_rapido(str(p_raw))
    assert fb_meta is not None and fb_meta["uid"] == "1.2.3.4.5.200"


def test_fast_pixel_decode_readinto_inplace_bitmask_e_fallback_philips(tmp_path: Path) -> None:
    rng = np.random.default_rng(42)
    base_12bit = rng.integers(0, 4096, size=(64, 64), dtype=np.uint16)
    # Simula bits de padding/overlay ativos nos bits 12..15 (comum em TC clínica)
    com_overlay = (base_12bit | np.uint16(0xF000)).astype(np.uint16)

    p_ct = _criar_dicom_sintetico(
        tmp_path / "ct_12bit_overlay.dcm",
        pixels=com_overlay,
        tsuid=ExplicitVRLittleEndian,
        bits_stored=12,
        high_bit=11,
        pixel_rep=0,
        slope=1.0,
        intercept=-1024.0,
        com_sq_indefinida=True,
        com_csa_privado=True,
    )

    out_buf = np.empty((64, 64), dtype=np.int16)
    res = decodificar_fatia_raw_fast(str(p_ct), out=out_buf, is_mr=False)
    assert res is out_buf  # zero-copy direto em `out_buf`
    esperado = (base_12bit.astype(np.int32) - 1024).astype(np.int16)
    np.testing.assert_array_equal(res, esperado)

    # Implicit VR Little Endian com rescale fracionário em RM -> float32
    p_mr_imp = _criar_dicom_sintetico(
        tmp_path / "mr_imp.dcm",
        pixels=base_12bit,
        tsuid=ImplicitVRLittleEndian,
        modality="MR",
        bits_stored=12,
        high_bit=11,
        pixel_rep=0,
        slope=0.002,
        intercept=0.5,
    )
    out_f32 = np.empty((64, 64), dtype=np.float32)
    res_mr = decodificar_fatia_raw_fast(str(p_mr_imp), out=out_f32, is_mr=True)
    assert res_mr is out_f32
    np.testing.assert_allclose(res_mr, base_12bit.astype(np.float32) * 0.002 + 0.5, rtol=1e-5, atol=1e-5)

    # RM Philips com ScaleSlope privado (2005,100E) deve acionar fallback pydicom (retornar None)
    def _philips_ss(ds: FileDataset) -> None:
        ds.add_new((0x2005, 0x100E), "FL", 125.0)

    p_ph = _criar_dicom_sintetico(
        tmp_path / "mr_philips.dcm", pixels=base_12bit, modality="MR", slope=1.0, intercept=0.0, extras=_philips_ss
    )
    assert decodificar_fatia_raw_fast(str(p_ph), is_mr=True) is None


def test_volume_bridge_sem_scan_antecipado_e_scalar_range_simd() -> None:
    arr = np.linspace(-1024, 2500, num=16 * 32 * 32, dtype=np.int16).reshape((16, 32, 32))
    geom = VolumeGeometry.create([0.5, 0.5, 1.0], [0.0, 0.0, 0.0], [1, 0, 0, 0, 1, 0, 0, 0, 1])
    vtk_img = numpy_to_vtk_image(arr, geom)

    assert getattr(vtk_img, "_np_ref", None) is arr
    assert not hasattr(vtk_img, "_scalar_range_cache")

    sr = obter_scalar_range_rapido(vtk_img)
    assert sr == (float(arr.min()), float(arr.max()))
    assert getattr(vtk_img, "_scalar_range_cache") == sr


def test_io_gate_pausa_cache_raw_durante_foreground_e_retoma_ao_liberar(tmp_path: Path) -> None:
    reset_io_gate_for_tests()
    arr = np.zeros((4, 32, 32), dtype=np.int16)
    prefixo = str(tmp_path / "vol_gate_test")
    tok = acquire_foreground_load()
    try:
        assert is_foreground_load_active()
        salvar_cache_raw_async(arr, [1.0, 1.0, 1.0], [0.0, 0.0, 0.0], [1, 0, 0, 0, 1, 0, 0, 0, 1], {"Modality": "CT"}, prefixo)
        time.sleep(0.12)
        assert not os.path.exists(prefixo + ".raw")
    finally:
        release_foreground_load(tok)

    assert not is_foreground_load_active()
    deadline = time.perf_counter() + 3.0
    while not os.path.exists(prefixo + ".json") and time.perf_counter() < deadline:
        time.sleep(0.02)
    assert os.path.exists(prefixo + ".raw") and os.path.exists(prefixo + ".json")


def test_layout_e_ferramentas_respeitam_render_false_sem_renders_duplicados() -> None:
    from PyQt6.QtWidgets import QApplication
    from controladores.gerenciador_ferramentas import GerenciadorFerramentas
    from controladores.gerenciador_layouts import GerenciadorLayouts
    from core.viewer_store import ViewerStore

    _app = QApplication.instance() or QApplication([])

    store = ViewerStore()
    rw = MagicMock()
    quad = MagicMock()
    quad.isHidden.return_value = False
    quad.interactor.GetRenderWindow.return_value = rw
    layout_mock = MagicMock()
    layout_mock.visoes = {"Axial": quad}

    win = MagicMock()
    win.store = store
    win.active_quadrante = quad
    win.coordenador_exibicao.widget_layout_ativo = layout_mock
    win.coordenador_navegacao = MagicMock()
    win._prop_dicom_ref = {"Modality": "CT"}

    gl = GerenciadorLayouts(win, store=store)
    gl.on_visualizacao_changed("3-up-1plus2", render=False)
    gl.on_sync_scroll_toggled(True, render=False)

    gf = GerenciadorFerramentas(win, store=store)
    gf.aplicar_ww_wl(400.0, 40.0, render=False)
    gf.aplicar_preset_por_nome("cerebro", render=False)

    assert rw.Render.call_count == 0
    # Confirmando que em chamadas interativas (default render=True) o render continua ocorrendo
    gf.aplicar_ww_wl(400.0, 40.0)
    assert rw.Render.call_count == 1
    assert threading.current_thread() is threading.main_thread()
