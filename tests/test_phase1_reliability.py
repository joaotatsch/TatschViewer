# -*- coding: utf-8 -*-
"""
Suíte de testes da Fase 1 (Confiabilidade, Assincronismo, Validação e Segurança):
1. VolumeBridge: múltiplos dtypes (int16, uint16, float32, int32, uint8), LPS<->RAS e retenção contra GC.
2. DICOM Multi-frame (NumberOfFrames > 1), séries heterogêneas (volumétricas + captura RGB intrusa) e IOP degenerado.
3. RegistrationPrecheck (DSA Lenta): compatibilidade espacial, bloqueio CT vs MR, sem sobreposição e aviso FrameOfReferenceUID.
4. Segurança ZIP: proteção anti Zip-Slip (path traversal e caminho absoluto) e anti Zip-Bomb em streaming.
5. Logging estruturado com filtro de redação de PHI + TaskRunner com CancellationToken.
"""
from __future__ import annotations

import gc
import logging
import os
import threading
import time
import zipfile
from pathlib import Path
from typing import Any, Callable, List

import numpy as np
import pydicom
from pydicom.dataset import FileDataset, FileMetaDataset
from pydicom.uid import ExplicitVRLittleEndian, UID
import pytest
import SimpleITK as sitk
import vtk
from vtkmodules.util import numpy_support

from carregamento.carregamento_arquivos_zip import ZipSecurityError, extrair_zip_seguro
from carregamento.carregamento_dicom import CarregadorDicom
from carregamento.carregamento_pastas_dicom import CarregadorPastasDicom
from core.logging_config import PhiRedactionFilter, setup_logging
from core.session_cache import enforce_session_cache_quota
from core.task_runner import CancellationToken, TaskCancelledError, TaskContext, TaskRunner
from core.volume_bridge import (
    VolumeBundle,
    VolumeGeometry,
    numpy_to_vtk_image,
    sitk_to_volume_bundle,
    sitk_to_vtk_and_numpy,
)
from processamento_imagem.precheck_dsa import validate_dsa_pair


def _criar_dicom_multiframe(destino: Path, num_frames: int = 5) -> str:
    caminho = str(destino / "enhanced_multiframe.dcm")
    destino.mkdir(parents=True, exist_ok=True)
    sop_uid = "1.2.826.0.1.3680043.8.498.88001"

    file_meta = FileMetaDataset()
    file_meta.FileMetaInformationVersion = b"\x00\x01"
    file_meta.MediaStorageSOPClassUID = UID("1.2.840.10008.5.1.4.1.1.2.1")  # Enhanced CT
    file_meta.MediaStorageSOPInstanceUID = UID(sop_uid)
    file_meta.TransferSyntaxUID = ExplicitVRLittleEndian
    file_meta.ImplementationClassUID = UID("1.2.826.0.1.3680043.8.498.1")

    ds = FileDataset(caminho, {}, file_meta=file_meta, preamble=b"\x00" * 128)
    ds.SOPClassUID = "1.2.840.10008.5.1.4.1.1.2.1"
    ds.SOPInstanceUID = sop_uid
    ds.StudyInstanceUID = "1.2.826.0.1.3680043.8.498.88000"
    ds.SeriesInstanceUID = "1.2.826.0.1.3680043.8.498.88002"
    ds.SeriesNumber = 7
    ds.InstanceNumber = 1
    ds.SeriesDescription = "ENHANCED CT MULTIFRAME"
    ds.Modality = "CT"
    ds.ImageType = ["ORIGINAL", "PRIMARY", "AXIAL"]
    ds.NumberOfFrames = str(num_frames)
    ds.Rows = 16
    ds.Columns = 16
    ds.SamplesPerPixel = 1
    ds.PhotometricInterpretation = "MONOCHROME2"
    ds.BitsAllocated = 16
    ds.BitsStored = 16
    ds.HighBit = 15
    ds.PixelRepresentation = 1
    ds.PixelSpacing = [0.5, 0.5]
    ds.SliceThickness = 1.5
    ds.ImagePositionPatient = [-10.0, -20.0, 5.0]
    ds.ImageOrientationPatient = [1.0, 0.0, 0.0, 0.0, 1.0, 0.0]

    vol = np.zeros((num_frames, 16, 16), dtype=np.int16)
    for f in range(num_frames):
        vol[f, :, :] = 100 + f * 25
    ds.PixelData = vol.tobytes()
    ds.save_as(caminho, enforce_file_format=True)
    return caminho


def _criar_dicom_rgb_intruso(destino: Path, series_uid: str) -> str:
    caminho = str(destino / "captura_secundaria_rgb.dcm")
    sop_uid = "1.2.826.0.1.3680043.8.498.99999"

    file_meta = FileMetaDataset()
    file_meta.FileMetaInformationVersion = b"\x00\x01"
    file_meta.MediaStorageSOPClassUID = UID("1.2.840.10008.5.1.4.1.1.7")
    file_meta.MediaStorageSOPInstanceUID = UID(sop_uid)
    file_meta.TransferSyntaxUID = ExplicitVRLittleEndian
    file_meta.ImplementationClassUID = UID("1.2.826.0.1.3680043.8.498.1")

    ds = FileDataset(caminho, {}, file_meta=file_meta, preamble=b"\x00" * 128)
    ds.SOPClassUID = "1.2.840.10008.5.1.4.1.1.7"
    ds.SOPInstanceUID = sop_uid
    ds.StudyInstanceUID = "1.2.826.0.1.3680043.8.498.100"
    ds.SeriesInstanceUID = series_uid
    ds.SeriesNumber = 5
    ds.InstanceNumber = 999
    ds.SeriesDescription = "SERIE MISTA"
    ds.Modality = "CT"
    ds.ImageType = ["ORIGINAL", "PRIMARY", "AXIAL"]
    ds.Rows = 24
    ds.Columns = 24
    ds.SamplesPerPixel = 3
    ds.PlanarConfiguration = 0
    ds.PhotometricInterpretation = "RGB"
    ds.BitsAllocated = 8
    ds.BitsStored = 8
    ds.HighBit = 7
    ds.PixelRepresentation = 0
    ds.ImagePositionPatient = [0.0, 0.0, 99.0]
    ds.ImageOrientationPatient = [1.0, 0.0, 0.0, 0.0, 1.0, 0.0]

    rgb = np.full((24, 24, 3), 128, dtype=np.uint8)
    ds.PixelData = rgb.tobytes()
    ds.save_as(caminho, enforce_file_format=True)
    return caminho


class TestVolumeBridge:
    @pytest.mark.parametrize(
        ("dtype", "vtk_expected"),
        [
            (np.int16, vtk.VTK_SHORT),
            (np.uint16, vtk.VTK_UNSIGNED_SHORT),
            (np.int32, vtk.VTK_INT),
            (np.uint8, vtk.VTK_UNSIGNED_CHAR),
            (np.float32, vtk.VTK_FLOAT),
        ],
    )
    def test_roundtrip_multiple_dtypes_and_lps_ras_geometry(
        self, dtype: Any, vtk_expected: int
    ) -> None:
        arr: np.ndarray = np.arange(2 * 4 * 5, dtype=dtype).reshape((2, 4, 5))
        geom = VolumeGeometry.create(
            spacing=(0.5, 0.75, 2.0),
            origin_lps=(-100.0, -50.0, 25.0),
            direction_lps=(0.8, 0.6, 0.0, -0.6, 0.8, 0.0, 0.0, 0.0, 1.0),
        )

        bundle = VolumeBundle(
            series_key="k1",
            series_uid="1.2.3",
            np_array=arr,
            geometry=geom,
            metadata={"Modality": "CT"},
        )
        assert bundle.vtk_image.GetScalarType() == vtk_expected
        assert bundle.vtk_image.GetDimensions() == (5, 4, 2)
        assert list(bundle.vtk_image.GetOrigin()) == pytest.approx([100.0, 50.0, 25.0])

        # Verifica conversão de volta para SimpleITK com geometria LPS preservada
        sitk_img = bundle.as_sitk()
        assert list(sitk_img.GetOrigin()) == pytest.approx([-100.0, -50.0, 25.0])
        assert list(sitk_img.GetSpacing()) == pytest.approx([0.5, 0.75, 2.0])
        assert list(sitk_img.GetDirection()) == pytest.approx(list(geom.direction_lps))

        vtk_back, np_back, geom_back = sitk_to_vtk_and_numpy(sitk_img)
        assert vtk_back.GetScalarType() == vtk_expected
        assert np.array_equal(np_back, arr)
        assert geom_back.origin_lps == pytest.approx((-100.0, -50.0, 25.0))

        bundle_from_sitk = sitk_to_volume_bundle(sitk_img, series_key="k2")
        assert bundle_from_sitk.nbytes == arr.nbytes
        bundle.release_sitk_cache()
        assert bundle._sitk_cache is None

    def test_vtk_retains_numpy_buffer_after_caller_gc(self) -> None:
        geom = VolumeGeometry.create((1.0, 1.0, 1.0), (0.0, 0.0, 0.0), (1, 0, 0, 0, 1, 0, 0, 0, 1))
        local_arr = np.full((3, 4, 4), 4242, dtype=np.int16)
        vtk_img = numpy_to_vtk_image(local_arr, geom)
        del local_arr
        gc.collect()

        # Mesmo após GC da variável local, o buffer permanece vivo em vtk_img._np_ref
        scalars = numpy_support.vtk_to_numpy(vtk_img.GetPointData().GetScalars())
        assert int(scalars[0]) == 4242
        assert int(scalars[-1]) == 4242


class TestDicomRobustnessAndZipSecurity:
    def test_multiframe_dicom_indexed_and_loaded(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        pasta = tmp_path / "mf_exam"
        monkeypatch.setattr(
            CarregadorPastasDicom,
            "_obter_caminho_cache",
            staticmethod(lambda _: str(tmp_path / "mf_idx.json")),
        )
        monkeypatch.setattr(
            CarregadorDicom,
            "_caminho_cache_raw",
            staticmethod(lambda arqs, sid="": str(tmp_path / "mf_cache" / "vol")),
        )

        _criar_dicom_multiframe(pasta, num_frames=5)

        scanner = CarregadorPastasDicom()
        series = scanner.escanear_pasta(str(pasta))
        assert len(series) == 1
        assert series[0]["IsMultiFrame"] is True
        assert series[0]["NumFrames"] == 5

        loader = CarregadorDicom()
        vtk_img, sitk_img, np_arr, _props = loader.carregar_serie(
            series[0]["Files"], series_id=series[0]["SeriesID"], ignorar_cache=True
        )
        assert np_arr.shape == (5, 16, 16)
        assert sitk_img.GetSize() == (16, 16, 5)
        assert vtk_img.GetDimensions() == (16, 16, 5)
        assert int(np_arr[0, 0, 0]) == 100
        assert int(np_arr[4, 0, 0]) == 200

    def test_heterogeneous_series_isolates_main_volumetric_subgroup(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        criar_dicom_sintetico: Callable[..., str],
    ) -> None:
        pasta = tmp_path / "hetero"
        uid = "1.2.826.0.1.3680043.8.498.3333"
        monkeypatch.setattr(
            CarregadorDicom,
            "_caminho_cache_raw",
            staticmethod(lambda arqs, sid="": str(tmp_path / "het_cache" / "vol")),
        )

        arquivos: List[str] = [
            criar_dicom_sintetico(
                nome_arquivo=f"vol_{i:02d}.dcm",
                pasta_destino=pasta,
                series_uid=uid,
                instance_number=i + 1,
                ipp=(0.0, 0.0, float(i * 2.0)),
                valor_pixel=50 + i * 10,
            )
            for i in range(4)
        ]
        # Injeta captura secundária RGB 24x24x3 no mesmo SeriesInstanceUID
        arquivos.append(_criar_dicom_rgb_intruso(pasta, series_uid=uid))

        loader = CarregadorDicom()
        vtk_img, _sitk_img, np_arr, _props = loader.carregar_serie(
            arquivos, series_id="HETERO", ignorar_cache=True
        )
        # Deve isolar as 4 fatias volumétricas 16x16 sem abortar com ValueError
        assert np_arr.shape == (4, 16, 16)
        assert vtk_img.GetDimensions() == (16, 16, 4)

    def test_degenerate_iop_zero_does_not_crash_scanner(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        criar_dicom_sintetico: Callable[..., str],
    ) -> None:
        pasta = tmp_path / "iop_zero"
        monkeypatch.setattr(
            CarregadorPastasDicom,
            "_obter_caminho_cache",
            staticmethod(lambda _: str(tmp_path / "iop_idx.json")),
        )
        for i in range(2):
            criar_dicom_sintetico(
                pasta_destino=pasta,
                instance_number=i + 1,
                iop=(0.0, 0.0, 0.0, 0.0, 0.0, 0.0),
                ipp=(0.0, 0.0, float(i)),
            )
        series = CarregadorPastasDicom().escanear_pasta(str(pasta))
        assert len(series) == 1
        assert len(series[0]["Files"]) == 2

    def test_zip_slip_and_zip_bomb_blocked(self, tmp_path: Path) -> None:
        # 1. Zip-Slip (path traversal ../)
        zip_slip = tmp_path / "slip.zip"
        with zipfile.ZipFile(zip_slip, "w") as zf:
            zf.writestr("../../fora_do_sandbox.dcm", b"MALICIOSO")

        with pytest.raises(ZipSecurityError, match="Zip-Slip"):
            extrair_zip_seguro(str(zip_slip), str(tmp_path / "out_slip"))

        # 2. Zip-Bomb (excede limite de bytes em streaming)
        zip_bomb = tmp_path / "bomb.zip"
        with zipfile.ZipFile(zip_bomb, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("grande.dcm", b"A" * (1024 * 1024))  # 1 MB descompactado

        with pytest.raises(ZipSecurityError, match="Zip-Bomb"):
            extrair_zip_seguro(
                str(zip_bomb),
                str(tmp_path / "out_bomb"),
                max_uncompressed_bytes=64 * 1024,  # 64 KB
            )

        # 3. ZIP legítimo aceito normalmente
        zip_ok = tmp_path / "ok.zip"
        with zipfile.ZipFile(zip_ok, "w") as zf:
            zf.writestr("subpasta/slice_01.dcm", b"OK_DATA")

        destino_ok = tmp_path / "out_ok"
        qtd = extrair_zip_seguro(str(zip_ok), str(destino_ok))
        assert qtd == 1
        assert (destino_ok / "subpasta" / "slice_01.dcm").read_bytes() == b"OK_DATA"


class TestDsaPrecheckLoggingAndTaskRunner:
    def test_dsa_precheck_blocks_incompatible_and_warns_partial(self) -> None:
        arr = np.zeros((10, 16, 16), dtype=np.int16)
        img_pre = sitk.GetImageFromArray(arr)
        img_pre.SetSpacing((1.0, 1.0, 2.0))
        img_pre.SetOrigin((0.0, 0.0, 0.0))

        img_angio_ok = sitk.GetImageFromArray(arr)
        img_angio_ok.SetSpacing((1.0, 1.0, 2.0))
        img_angio_ok.SetOrigin((0.0, 0.0, 0.0))

        # 1. Par compatível CT + CT
        res_ok = validate_dsa_pair(
            img_pre,
            {"Modality": "CT", "FrameOfReferenceUID": "1.2.3"},
            img_angio_ok,
            {"Modality": "CT", "FrameOfReferenceUID": "1.2.3"},
        )
        assert res_ok.ok is True
        assert res_ok.overlap_ratio == pytest.approx(1.0)
        assert res_ok.warnings == []

        # 2. Modalidade incompatível (CT vs MR)
        res_mr = validate_dsa_pair(
            img_pre, {"Modality": "MR"}, img_angio_ok, {"Modality": "CT"}
        )
        assert res_mr.ok is False
        assert any("Tomografia (CT)" in e for e in res_mr.errors)

        # 3. Sem sobreposição física (Z = 500 mm)
        img_longe = sitk.GetImageFromArray(arr)
        img_longe.SetSpacing((1.0, 1.0, 2.0))
        img_longe.SetOrigin((0.0, 0.0, 500.0))
        res_disjoint = validate_dsa_pair(
            img_pre, {"Modality": "CT"}, img_longe, {"Modality": "CT"}
        )
        assert res_disjoint.ok is False
        assert res_disjoint.overlap_ratio == 0.0

        # 4. FrameOfReferenceUID divergente gera aviso clínico (não bloqueio)
        res_warn = validate_dsa_pair(
            img_pre,
            {"Modality": "CT", "FrameOfReferenceUID": "1.1.1"},
            img_angio_ok,
            {"Modality": "CT", "FrameOfReferenceUID": "2.2.2"},
        )
        assert res_warn.ok is True
        assert any("FrameOfReferenceUID" in w for w in res_warn.warnings)

    def test_logging_phi_redaction_filter(self, tmp_path: Path) -> None:
        log_path = setup_logging(
            app_version="2.0-test",
            log_dir=str(tmp_path / "logs"),
            install_thread_hook=False,
            force_reconfigure=True,
        )
        test_logger = logging.getLogger("test.phi")
        test_logger.info("Carregado Paciente: MARIA DA SILVA | PatientID=998877 | MARIA^SILVA")
        for h in logging.getLogger().handlers:
            h.flush()

        texto_log = Path(log_path).read_text(encoding="utf-8")
        assert "MARIA DA SILVA" not in texto_log
        assert "998877" not in texto_log
        assert "MARIA^SILVA" not in texto_log
        assert "[REDACTED]" in texto_log

        # Verifica filtro isoladamente
        filt = PhiRedactionFilter()
        rec = logging.LogRecord("x", logging.INFO, "", 0, "PatientName='JOAO^PEREIRA'", (), None)
        assert filt.filter(rec) is True
        assert "JOAO" not in rec.getMessage()

    def test_cancellation_token_and_task_runner_lifecycle(self) -> None:
        token = CancellationToken()
        callback_disparado: List[bool] = []
        token.register_callback(lambda: callback_disparado.append(True))

        assert not token.is_cancelled
        token.cancel()
        assert token.is_cancelled
        assert callback_disparado == [True]
        with pytest.raises(TaskCancelledError):
            token.raise_if_cancelled()

        # Testa execução real em QThreadPool
        runner = TaskRunner(max_workers=2)
        done_evt = threading.Event()
        resultados: List[int] = []

        def _work(ctx: TaskContext) -> int:
            ctx.report_progress(1, 2, "metade", force=True)
            ctx.check_cancelled()
            resultados.append(123)
            done_evt.set()
            return 123

        runner.submit(_work, name="unit_test_task")
        assert done_evt.wait(timeout=3.0)
        assert resultados == [123]
        assert runner.shutdown(timeout_ms=2000) is True

    def test_session_cache_quota_evicts_oldest_files(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        vol_dir = tmp_path / "quota_vols"
        vol_dir.mkdir()
        monkeypatch.setattr("core.session_cache.get_session_volumes_dir", lambda: str(vol_dir))

        # Cria 3 pares .raw/.json de 1 KB cada com mtimes escalonados
        for idx in range(3):
            raw = vol_dir / f"v{idx}.raw"
            js = vol_dir / f"v{idx}.json"
            raw.write_bytes(b"X" * 1024)
            js.write_text("{}", encoding="utf-8")
            t = time.time() - (30 - idx * 10)
            os.utime(raw, (t, t))

        removed = enforce_session_cache_quota(max_bytes=1500)
        assert removed == 2
        assert not (vol_dir / "v0.raw").exists()
        assert not (vol_dir / "v1.raw").exists()
        assert (vol_dir / "v2.raw").exists()
