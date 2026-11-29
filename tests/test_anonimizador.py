# -*- coding: utf-8 -*-
import os
from pathlib import Path
from typing import Callable, List, Tuple

import pydicom
from pydicom.tag import Tag
import pytest

from anonimizador import AnonimizadorDicom


def _injetar_phi_completo_e_private_tags(caminho_dcm: str, frame_uid: str = "1.2.826.0.1.3680043.8.498.555") -> None:
    """Enriquece um DICOM sintético com tags PS3.15 sensíveis e Private Tags de fabricante."""
    ds = pydicom.dcmread(caminho_dcm)
    ds.InstitutionName = "HOSPITAL REGIONAL PUBLICO"
    ds.InstitutionAddress = "RUA DA SAUDE 123"
    ds.AccessionNumber = "ACC_2026_9988"
    ds.StudyDate = "20261127"
    ds.SeriesDate = "20261127"
    ds.AcquisitionDate = "20261127"
    ds.ContentDate = "20261127"
    ds.StudyTime = "143022"
    ds.PatientAge = "045Y"
    ds.PatientSex = "F"
    ds.PatientAddress = "AV CENTRAL 500"
    ds.PatientComments = "CPF 123.456.789-00"
    ds.StationName = "CT_SCANNER_01"
    ds.DeviceSerialNumber = "SN-99887766"
    ds.FrameOfReferenceUID = frame_uid
    # Private creator + private tag simulando vazamento de PHI do fabricante
    ds.add_new(Tag(0x0019, 0x0010), "LO", "VENDOR_PRIVATE")
    ds.add_new(Tag(0x0019, 0x1001), "LO", "PHI_SECRETO_FABRICANTE")
    ds.save_as(caminho_dcm, enforce_file_format=True)


class TestAnonimizadorDicom:
    """
    Testes unitários de segurança clínica do AnonimizadorDicom (DICOM PS3.15):
    1. Perfil padrão PS3.15: limpeza completa de PHI + remoção de Private Tags + regeneração consistente de UIDs.
    2. Modo explícito `preservar_uids=True`: limpeza completa PS3.15 preservando UIDs originais.
    3. Suporte a date shifting longitudinal.
    4. Cancelamento cooperativo e rollback de arquivos parciais em lotes.
    """

    def test_perfil_padrao_ps315_remove_phi_private_tags_e_regenera_uids_consistentes(
        self, tmp_path: Path, criar_dicom_sintetico: Callable[..., str]
    ) -> None:
        origem_dir = tmp_path / "origem_estudo"
        destino_s1 = tmp_path / "destino_s1"
        destino_s2 = tmp_path / "destino_s2"
        destino_s1.mkdir(parents=True)
        destino_s2.mkdir(parents=True)

        study_orig = "1.2.840.113619.2.55.3.1000.1"
        series1_orig = "1.2.840.113619.2.55.3.1000.2"
        series2_orig = "1.2.840.113619.2.55.3.1000.3"
        frame_orig = "1.2.840.113619.2.55.3.1000.9"
        ipp_esperado = [-120.5, -95.25, 42.75]
        iop_esperado = [0.998, 0.063, 0.0, -0.063, 0.998, 0.0]

        s1_f1 = criar_dicom_sintetico(
            pasta_destino=origem_dir,
            patient_name="MARIA^APARECIDA^SOUZA",
            patient_id="PRONT_774411",
            study_uid=study_orig,
            series_uid=series1_orig,
            sop_uid="1.2.840.113619.2.55.3.1000.21",
            instance_number=1,
            echo_numbers=2,
            ipp=ipp_esperado,
            iop=iop_esperado,
        )
        s1_f2 = criar_dicom_sintetico(
            pasta_destino=origem_dir,
            patient_name="MARIA^APARECIDA^SOUZA",
            patient_id="PRONT_774411",
            study_uid=study_orig,
            series_uid=series1_orig,
            sop_uid="1.2.840.113619.2.55.3.1000.22",
            instance_number=2,
            echo_numbers=2,
            ipp=[-120.5, -95.25, 44.75],
            iop=iop_esperado,
        )
        s2_f1 = criar_dicom_sintetico(
            pasta_destino=origem_dir,
            patient_name="MARIA^APARECIDA^SOUZA",
            patient_id="PRONT_774411",
            study_uid=study_orig,
            series_uid=series2_orig,
            sop_uid="1.2.840.113619.2.55.3.1000.31",
            instance_number=1,
            ipp=ipp_esperado,
            iop=iop_esperado,
        )

        for arq in (s1_f1, s1_f2, s2_f1):
            _injetar_phi_completo_e_private_tags(arq, frame_uid=frame_orig)

        # Padrão: preservar_uids=False (regeneração consistente PS3.15)
        anon = AnonimizadorDicom()
        assert anon.preservar_uids is False

        out_s1_f1 = anon.anonimizar_arquivo(s1_f1, str(destino_s1))
        out_s1_f2 = anon.anonimizar_arquivo(s1_f2, str(destino_s1))
        out_s2_f1 = anon.anonimizar_arquivo(s2_f1, str(destino_s2))

        assert out_s1_f1 and out_s1_f2 and out_s2_f1
        ds1 = pydicom.dcmread(out_s1_f1)
        ds2 = pydicom.dcmread(out_s1_f2)
        ds3 = pydicom.dcmread(out_s2_f1)

        # 1. Limpeza PS3.15 rigorosa + Private Tags removidas
        assert str(ds1.PatientName) == "ANONIMO"
        assert str(ds1.PatientID) == "ANON_ID"
        assert str(ds1.PatientBirthDate) == ""
        assert str(ds1.PatientAge) == ""
        assert str(ds1.PatientSex) == ""
        assert str(ds1.PatientAddress) == ""
        assert str(ds1.PatientComments) == ""
        assert str(ds1.InstitutionName) == ""
        assert str(ds1.InstitutionAddress) == ""
        assert str(ds1.AccessionNumber) == ""
        assert str(ds1.StudyDate) == ""
        assert str(ds1.SeriesDate) == ""
        assert str(ds1.StationName) == ""
        assert str(ds1.DeviceSerialNumber) == ""
        assert str(ds1.ReferringPhysicianName) == ""
        assert str(ds1.OperatorsName) == ""
        assert Tag(0x0019, 0x0010) not in ds1
        assert Tag(0x0019, 0x1001) not in ds1
        assert str(ds1.PatientIdentityRemoved) == "YES"

        # 2. Regeneração consistente de UIDs (diferentes dos originais, mas coerentes entre si)
        assert str(ds1.StudyInstanceUID) != study_orig
        assert str(ds1.StudyInstanceUID) == str(ds2.StudyInstanceUID) == str(ds3.StudyInstanceUID)

        assert str(ds1.FrameOfReferenceUID) != frame_orig
        assert str(ds1.FrameOfReferenceUID) == str(ds2.FrameOfReferenceUID) == str(ds3.FrameOfReferenceUID)

        assert str(ds1.SeriesInstanceUID) != series1_orig
        assert str(ds1.SeriesInstanceUID) == str(ds2.SeriesInstanceUID)
        assert str(ds3.SeriesInstanceUID) != str(ds1.SeriesInstanceUID)
        assert str(ds3.SeriesInstanceUID) != series2_orig

        assert str(ds1.SOPInstanceUID) != "1.2.840.113619.2.55.3.1000.21"
        assert str(ds1.SOPInstanceUID) != str(ds2.SOPInstanceUID)
        assert str(ds1.file_meta.MediaStorageSOPInstanceUID) == str(ds1.SOPInstanceUID)

        # 3. Geometria e topologia clínica intactas
        assert int(ds1.EchoNumbers) == 2
        assert [float(x) for x in ds1.ImagePositionPatient] == pytest.approx(ipp_esperado, rel=1e-5)
        assert [float(x) for x in ds1.ImageOrientationPatient] == pytest.approx(iop_esperado, rel=1e-5)

    def test_modo_explicito_preservar_uids_mantem_uids_e_aplica_ps315(
        self, tmp_path: Path, criar_dicom_sintetico: Callable[..., str]
    ) -> None:
        origem_dir = tmp_path / "origem"
        destino_dir = tmp_path / "destino"
        destino_dir.mkdir(parents=True, exist_ok=True)

        study_uid_esperado = "1.2.840.113619.2.55.3.604688119.888.1700000001.1"
        series_uid_esperado = "1.2.840.113619.2.55.3.604688119.888.1700000001.2"
        sop_uid_esperado = "1.2.840.113619.2.55.3.604688119.888.1700000001.3"
        frame_uid_esperado = "1.2.840.113619.2.55.3.604688119.888.1700000001.9"
        ipp_esperado = [-120.5, -95.25, 42.75]
        iop_esperado = [0.998, 0.063, 0.0, -0.063, 0.998, 0.0]
        ps_esperado = [0.488281, 0.488281]

        caminho_original = criar_dicom_sintetico(
            pasta_destino=origem_dir,
            study_uid=study_uid_esperado,
            series_uid=series_uid_esperado,
            sop_uid=sop_uid_esperado,
            series_number=42,
            instance_number=17,
            echo_numbers=2,
            acquisition_number=3,
            series_description="TOF_3D_MULTI_SLAB",
            protocol_name="ANGIO_RM_WILLIS",
            ipp=ipp_esperado,
            iop=iop_esperado,
            pixel_spacing=ps_esperado,
        )
        _injetar_phi_completo_e_private_tags(caminho_original, frame_uid=frame_uid_esperado)

        anonimizador = AnonimizadorDicom(preservar_uids=True)
        caminho_anon = anonimizador.anonimizar_arquivo(caminho_original, str(destino_dir))
        assert caminho_anon is not None

        ds_anon = pydicom.dcmread(caminho_anon)

        # 1. UIDs e Cofre Topológico preservados sob modo explícito
        assert int(ds_anon.SeriesNumber) == 42
        assert str(ds_anon.StudyInstanceUID) == study_uid_esperado
        assert str(ds_anon.SeriesInstanceUID) == series_uid_esperado
        assert str(ds_anon.SOPInstanceUID) == sop_uid_esperado
        assert str(ds_anon.FrameOfReferenceUID) == frame_uid_esperado
        assert str(ds_anon.file_meta.MediaStorageSOPInstanceUID) == sop_uid_esperado
        assert int(ds_anon.EchoNumbers) == 2
        assert int(ds_anon.AcquisitionNumber) == 3
        assert int(ds_anon.InstanceNumber) == 17

        # 2. PHI e Private Tags igualmente removidos no modo preservar_uids=True
        assert str(ds_anon.PatientName) == "ANONIMO"
        assert str(ds_anon.InstitutionName) == ""
        assert str(ds_anon.AccessionNumber) == ""
        assert str(ds_anon.DeviceSerialNumber) == ""
        assert Tag(0x0019, 0x1001) not in ds_anon

        # 3. Orientação Geométrica (Anti-Inversão)
        assert [float(x) for x in ds_anon.ImagePositionPatient] == pytest.approx(ipp_esperado, rel=1e-5)
        assert [float(x) for x in ds_anon.ImageOrientationPatient] == pytest.approx(iop_esperado, rel=1e-5)
        assert [float(x) for x in ds_anon.PixelSpacing] == pytest.approx(ps_esperado, rel=1e-5)

    def test_date_shifting_desloca_datas_estudo_e_zera_nascimento(
        self, tmp_path: Path, criar_dicom_sintetico: Callable[..., str]
    ) -> None:
        origem = tmp_path / "shift_in"
        destino = tmp_path / "shift_out"
        destino.mkdir(parents=True)

        arq = criar_dicom_sintetico(pasta_destino=origem, patient_birth_date="19800510")
        _injetar_phi_completo_e_private_tags(arq)

        anon = AnonimizadorDicom(preservar_uids=False, date_shift_days=-10)
        out = anon.anonimizar_arquivo(arq, str(destino))
        assert out is not None

        ds = pydicom.dcmread(out)
        assert str(ds.StudyDate) == "20261117"
        assert str(ds.SeriesDate) == "20261117"
        assert str(ds.PatientBirthDate) == ""

    def test_anonimizar_serie_completa_e_cancelamento(
        self, tmp_path: Path, criar_dicom_sintetico: Callable[..., str]
    ) -> None:
        origem_dir = tmp_path / "serie_origem"
        destino_ok = tmp_path / "serie_destino_ok"
        destino_cancel = tmp_path / "serie_destino_cancel"

        arquivos: List[str] = [
            criar_dicom_sintetico(
                pasta_destino=origem_dir,
                instance_number=i,
                ipp=(0.0, 0.0, float(i * 2.0)),
            )
            for i in range(1, 5)
        ]

        anonimizador = AnonimizadorDicom()
        progresso_log: List[Tuple[int, int]] = []

        sucesso = anonimizador.anonimizar_serie(
            arquivos,
            str(destino_ok),
            progress_callback=lambda atual, total: progresso_log.append((atual, total)),
            check_cancel=lambda: False,
        )
        assert sucesso is True
        assert len(progresso_log) == 4
        assert progresso_log[-1] == (4, 4)
        assert len(list(destino_ok.glob("*.dcm"))) == 4

        chamadas = 0

        def cancelar_apos_duas() -> bool:
            nonlocal chamadas
            chamadas += 1
            return chamadas > 2

        sucesso_cancel = anonimizador.anonimizar_serie(
            arquivos,
            str(destino_cancel),
            check_cancel=cancelar_apos_duas,
        )
        assert sucesso_cancel is False
        assert len(list(destino_cancel.glob("*.dcm"))) == 0
