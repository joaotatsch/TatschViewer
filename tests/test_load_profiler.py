# -*- coding: utf-8 -*-
"""
Testes automatizados do Sistema de Telemetria / Sensores de Carregamento Ponta a Ponta
(`core/load_profiler.py`, instrumentação em `carregamento/` e aba/cópia Zero-PHI em `ui/dialogs_clinicos.py`).
"""
from __future__ import annotations

import logging
import threading
import time
from pathlib import Path
from typing import Any, List
from unittest.mock import MagicMock

import numpy as np
import pydicom
import pytest
import SimpleITK as sitk
from pydicom.dataset import FileDataset, FileMetaDataset
from pydicom.uid import ExplicitVRLittleEndian, JPEG2000Lossless, generate_uid
from PyQt6.QtWidgets import QApplication

from carregamento.carregamento_dicom import CarregadorDicom
from carregamento.carregamento_pastas_dicom import CarregadorPastasDicom
from core.load_profiler import (
    LoadProfiler,
    get_load_profiler,
    transfer_syntax_label,
)
from exibicao.hardware_profile import (
    HardwareTier,
    analyze_hybrid_gpu_status,
    build_profile_for_tier,
)
from ui.dialogs_clinicos import construir_diagnostico_hardware_dialog


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    assert isinstance(app, QApplication)
    return app


def _gravar_dcm_teste(
    path: Path,
    pixels: np.ndarray,
    *,
    patient_name: str = "MARIA^APARECIDA^SILVA",
    institution: str = "HOSPITAL SANTA CLARA",
    series_desc: str = "AX FLAIR MARIA SILVA",
    series_uid: str = "1.2.826.0.1.3680043.8.498.701",
    z_mm: float = 0.0,
    inst_num: int = 1,
) -> Path:
    fm = FileMetaDataset()
    fm.MediaStorageSOPClassUID = pydicom.uid.MRImageStorage
    fm.MediaStorageSOPInstanceUID = generate_uid()
    fm.TransferSyntaxUID = ExplicitVRLittleEndian

    ds = FileDataset(str(path), {}, file_meta=fm, preamble=b"\x00" * 128)
    ds.SOPClassUID = fm.MediaStorageSOPClassUID
    ds.SOPInstanceUID = fm.MediaStorageSOPInstanceUID
    ds.StudyInstanceUID = "1.2.826.0.1.3680043.8.498.700"
    ds.SeriesInstanceUID = series_uid
    ds.SeriesDescription = series_desc
    ds.SeriesNumber = 4
    ds.InstanceNumber = inst_num
    ds.Modality = "MR"
    ds.PatientName = patient_name
    ds.PatientID = "PAC-998877"
    ds.InstitutionName = institution
    ds.StudyDate = "20260515"
    ds.Rows, ds.Columns = int(pixels.shape[0]), int(pixels.shape[1])
    ds.SamplesPerPixel = 1
    ds.PhotometricInterpretation = "MONOCHROME2"
    ds.PixelSpacing = [0.5, 0.5]
    ds.SliceThickness = 2.0
    ds.ImageOrientationPatient = [1, 0, 0, 0, 1, 0]
    ds.ImagePositionPatient = [0.0, 0.0, float(z_mm)]
    ds.BitsAllocated = 16
    ds.BitsStored = 12
    ds.HighBit = 11
    ds.PixelRepresentation = 0
    ds.PixelData = pixels.astype(np.uint16).tobytes()
    ds.save_as(str(path), enforce_file_format=True)
    return path


def test_load_profiler_precisao_spans_retencao_10_e_background_overlap() -> None:
    prof = LoadProfiler(max_traces=10)

    # 1. Scan trace com todas as 4 etapas e detecção de gargalo
    scan_id = prof.begin_scan()
    prof.record_scan_stage(scan_id, "fs_walk", 12.5, "120 arquivos", files_count=120)
    prof.record_scan_stage(scan_id, "header_scan", 185.0, "120 arq · 1.54 ms/arq · 8 workers", workers=8)
    prof.record_scan_stage(scan_id, "grouping_sort", 9.2, "4 séries", series_count=4)
    prof.record_scan_stage(scan_id, "ui_populate_browser", 24.8, "4 cards")
    trc_scan = prof.finish_scan(scan_id, log_summary=False, files_count=120, series_count=4, workers=8)

    assert trc_scan is not None
    assert [s.name for s in trc_scan.ordered_stages()] == [
        "fs_walk",
        "header_scan",
        "grouping_sort",
        "ui_populate_browser",
    ]
    gargalo_scan = trc_scan.bottleneck_stage()
    assert gargalo_scan is not None and gargalo_scan.name == "header_scan"
    assert trc_scan.effective_total_ms() >= 231.5

    # 2. Latência qt_main_thread_queue + concorrência thread-safe background_overlap + teto de 10 traces
    for i in range(12):
        sid = prof.begin_series_load(f"uid_{i}", modality="CT")
        if i == 11:
            def _bg_thumb() -> None:
                prof.mark_background_start("thumbnails")
                time.sleep(0.015)
                prof.mark_background_end("thumbnails")

            t_bg = threading.Thread(target=_bg_thumb)
            t_bg.start()
            prof.mark_background_start("cache_raw_write")
            prof.record_series_stage(sid, "cache_lookup", 0.5, "cold load")
            prof.record_series_stage(sid, "dedup_and_meta", 3.2, "80 fatias")
            prof.record_series_stage(
                sid,
                "pixel_decode",
                420.0,
                "path=sitk_fallback | 18.5 MB/s | 80 fatias | int16",
                decode_path="sitk_fallback",
                transfer_syntax_uid=str(JPEG2000Lossless),
                transfer_syntax_name=transfer_syntax_label(JPEG2000Lossless),
                num_slices=80,
                shape=(80, 512, 512),
                dtype="int16",
                mb_per_sec=18.5,
            )
            prof.record_series_stage(sid, "volume_bridge_and_wl", 15.0, "VolumeBundle")
            prof.mark_worker_finished(sid)
            time.sleep(0.012)
            qt_ms = prof.mark_main_thread_entered(sid)
            assert qt_ms >= 5.0
            prof.record_series_stage(sid, "vtk_pipeline_setup", 45.0, "MPR 3-up")
            prof.record_series_stage(sid, "first_vtk_render", 90.0, "3 vp visíveis")
            t_bg.join()
            prof.mark_background_end("cache_raw_write")
            trc_last = prof.finish_series_load(sid, log_summary=False)
            assert trc_last is not None
            assert "cache_raw_write" in trc_last.background_overlap
            assert "thumbnails" in trc_last.background_overlap
            top = trc_last.bottleneck_stage()
            assert top is not None and top.name == "pixel_decode"
        else:
            prof.record_series_stage(sid, "pixel_decode", 50.0 + i, "fast_path_buffer", decode_path="fast_path_buffer")
            prof.finish_series_load(sid, log_summary=False)

    assert len(prof.get_series_traces()) == 10
    assert prof.active_background_tasks() == ()


def test_pipeline_real_registra_decode_path_tsuid_cache_raw_e_zero_phi(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    profiler = get_load_profiler()
    profiler.reset()

    # Pasta propositalmente com nome de paciente (PHI) para provar sanitização estrita
    pasta_phi = tmp_path / "Exame_Maria_Aparecida_Silva_998877"
    pasta_phi.mkdir()
    px = np.full((32, 32), 600, dtype=np.uint16)
    arquivos: List[str] = []
    for i in range(4):
        p = _gravar_dcm_teste(
            pasta_phi / f"im_{i:02d}.dcm",
            px + i * 25,
            z_mm=float(i * 2.0),
            inst_num=i + 1,
        )
        arquivos.append(str(p))

    caplog.set_level(logging.INFO, logger="tatschviewer.load_profiler")

    # 1. Scan de pasta real
    series = CarregadorPastasDicom().escanear_pasta(str(pasta_phi))
    assert len(series) == 1
    scans = profiler.get_scan_traces()
    assert len(scans) == 1
    assert set(scans[0].stages.keys()) >= {"fs_walk", "header_scan", "grouping_sort"}

    # 2. Carga fria uncompressed -> fast_path_buffer + Explicit VR Little Endian
    carregador = CarregadorDicom()
    carregador.carregar_serie(
        series[0]["Files"],
        series_id=series[0]["SeriesID"],
        ignorar_cache=True,
        slice_index=series[0]["SliceIndex"],
    )
    traces_s = profiler.get_series_traces()
    assert len(traces_s) == 1
    t_cold = traces_s[-1]
    assert t_cold.meta["cache_status"] == "cold"
    assert t_cold.meta["decode_path"] == "fast_path_buffer"
    assert "Explicit VR Little Endian" in str(t_cold.meta["transfer_syntax_name"])
    assert "1.2.840.10008.1.2.1" in str(t_cold.meta["transfer_syntax_name"])
    assert t_cold.meta["num_slices"] == 4
    assert float(t_cold.meta["mb_per_sec"]) > 0.0
    assert set(t_cold.stages.keys()) >= {"cache_lookup", "dedup_and_meta", "pixel_decode", "volume_bridge_and_wl"}

    # Aguarda cache RAW em disco concluir escrita assíncrona e testa carga com disk_cache_hit (`cache_raw`)
    deadline = time.perf_counter() + 4.0
    while "cache_raw_write" in profiler.active_background_tasks() and time.perf_counter() < deadline:
        time.sleep(0.01)

    carregador.carregar_serie(
        series[0]["Files"],
        series_id=series[0]["SeriesID"],
        ignorar_cache=False,
        slice_index=series[0]["SliceIndex"],
    )
    t_hit = profiler.get_series_traces()[-1]
    assert t_hit.meta["cache_status"] == "disk_cache_hit"
    assert t_hit.meta["decode_path"] == "cache_raw"

    # 3. Carga de DICOM comprimido JPEG2000 -> sitk_fallback ou pydicom_compressed + TSUID legível
    img_j2k = sitk.GetImageFromArray(np.full((1, 32, 32), 200, dtype=np.int16))
    j2k_path = pasta_phi / "j2k_compressed.dcm"
    writer = sitk.ImageFileWriter()
    writer.SetFileName(str(j2k_path))
    writer.UseCompressionOn()
    writer.Execute(img_j2k)
    ds_j2k = pydicom.dcmread(str(j2k_path), force=True)
    ts_j2k = str(getattr(getattr(ds_j2k, "file_meta", None), "TransferSyntaxUID", "") or "")
    carregador.carregar_serie([str(j2k_path)], series_id="j2k_series", ignorar_cache=True)
    t_j2k = profiler.get_series_traces()[-1]
    assert t_j2k.meta["decode_path"] in ("sitk_fallback", "pydicom_compressed", "fast_path_buffer")
    if ts_j2k:
        assert ts_j2k in str(t_j2k.meta["transfer_syntax_name"])

    # 4. Injeção maliciosa de PHI / caminho em meta/detail é bloqueada pelo profiler
    sid_san = profiler.begin_series_load("uid_phi", modality="MR")
    profiler.record_series_stage(
        sid_san,
        "pixel_decode",
        10.0,
        r"C:\Pacientes\Maria_Aparecida_Silva\exame.dcm",
        patient_name="MARIA APARECIDA SILVA",
        institution="HOSPITAL SANTA CLARA",
        directory=str(pasta_phi),
    )
    profiler.finish_series_load(sid_san, log_summary=False)

    relatorio = profiler.format_report_text()
    assert "TELEMETRIA DE CARREGAMENTO (SEM PHI)" in relatorio
    assert "Explicit VR Little Endian" in relatorio
    assert "fast_path_buffer" in relatorio
    assert "cache_raw" in relatorio
    assert "◀ GARGALO" in relatorio
    assert any("◀ GARGALO" in rec.message for rec in caplog.records)

    rel_upper = relatorio.upper()
    for termo_phi in ("MARIA", "APARECIDA", "SILVA", "SANTA CLARA", "998877", "EXAME_MARIA", "PACIENTES"):
        assert termo_phi not in rel_upper, f"Vazamento de PHI detectado no relatório: '{termo_phi}'"


def test_dialogo_diagnostico_exibe_aba_telemetria_gargalo_e_copia_clipboard(qapp: QApplication) -> None:
    prof_tel = LoadProfiler(max_traces=10)
    s_id = prof_tel.begin_scan()
    prof_tel.record_scan_stage(s_id, "fs_walk", 15.0, "200 arquivos", files_count=200)
    prof_tel.record_scan_stage(s_id, "header_scan", 310.0, "200 arq · 1.55 ms/arq · 8 workers", workers=8)
    prof_tel.record_scan_stage(s_id, "grouping_sort", 12.0, "5 séries", series_count=5)
    prof_tel.record_scan_stage(s_id, "ui_populate_browser", 18.0, "5 cards")
    prof_tel.finish_scan(s_id, log_summary=False, files_count=200, series_count=5, workers=8)

    ser_id = prof_tel.begin_series_load("serie_mr_teste", modality="MR")
    prof_tel.record_series_stage(ser_id, "cache_lookup", 1.0, "cold load", cache_status="cold")
    prof_tel.record_series_stage(
        ser_id,
        "pixel_decode",
        890.0,
        "path=sitk_fallback | 22.0 MB/s | 120 fatias | uint16 | JPEG 2000 Lossless (1.2.840.10008.1.2.4.90)",
        decode_path="sitk_fallback",
        transfer_syntax_name=transfer_syntax_label(JPEG2000Lossless),
        num_slices=120,
        shape=(120, 512, 512),
        dtype="uint16",
        mb_per_sec=22.0,
    )
    prof_tel.record_series_stage(ser_id, "first_vtk_render", 140.0, "3 vp visíveis")
    prof_tel.finish_series_load(ser_id, log_summary=False)

    hw_prof = build_profile_for_tier(
        HardwareTier.INTEGRATED_GPU,
        gl_vendor="Intel",
        gl_renderer="Intel(R) HD Graphics 530",
        gl_version="4.6.0",
    )
    hybrid = analyze_hybrid_gpu_status(hw_prof, system_gpus=["Intel(R) HD Graphics 530"])
    cache_stats = MagicMock(
        used_bytes=32 * 1024 * 1024,
        max_bytes=512 * 1024 * 1024,
        system_available_bytes=8 * 1024 * 1024 * 1024,
        entries=1,
        pinned_count=1,
    )
    sched_stats = MagicMock(requests=10, renders_executed=4, coalesced_saves=6)

    dlg: Any = construir_diagnostico_hardware_dialog(
        None,
        prof=hw_prof,
        hybrid=hybrid,
        cache_stats=cache_stats,
        sched_stats=sched_stats,
        load_profiler=prof_tel,
    )
    try:
        assert dlg.tabs.count() == 2
        tab_tel_titulo = dlg.tabs.tabText(1)
        assert "Telemetria" in tab_tel_titulo or "Telemetry" in tab_tel_titulo

        html_renderizado = dlg.visor_telemetria.toHtml()
        assert "header_scan" in html_renderizado
        assert "pixel_decode" in html_renderizado
        assert "sitk_fallback" in html_renderizado
        assert "JPEG 2000 Lossless" in html_renderizado
        assert "GARGALO" in html_renderizado

        # Clique no botão "Copiar Relatório (Sem PHI)"
        dlg.btn_copiar_relatorio.click()
        qapp.processEvents()

        cb = QApplication.clipboard()
        assert cb is not None
        assert cb.text() == prof_tel.format_report_text()
        assert "sitk_fallback" in cb.text()
        assert "JPEG 2000 Lossless" in cb.text()
    finally:
        dlg.close()
        dlg.deleteLater()
        qapp.processEvents()
