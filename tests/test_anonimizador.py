# -*- coding: utf-8 -*-
import os
from pathlib import Path
from typing import Callable, List, Tuple
import pydicom
import pytest

from anonimizador import AnonimizadorDicom


class TestAnonimizadorDicom:
    """
    Testes unitários de segurança clínica do AnonimizadorDicom:
    1. Validação da Blacklist Alvo (remoção de PHI / dados sensíveis de pacientes e médicos).
    2. Validação do Cofre Topológico e Geometria (preservação estrita de UIDs, SeriesNumber, IPP, IOP, PixelSpacing).
    3. Validação de cancelamento e limpeza de arquivos parciais em lotes.
    """

    def test_blacklist_alvo_apaga_dados_confidenciais(
        self, tmp_path: Path, criar_dicom_sintetico: Callable[..., str]
    ) -> None:
        origem_dir = tmp_path / "origem"
        destino_dir = tmp_path / "destino"

        caminho_original = criar_dicom_sintetico(
            pasta_destino=origem_dir,
            patient_name="MARIA^APARECIDA^SOUZA",
            patient_id="PRONTUARIO_774411",
            patient_birth_date="19750520",
        )

        anonimizador = AnonimizadorDicom()
        destino_dir.mkdir(parents=True, exist_ok=True)
        caminho_anon = anonimizador.anonimizar_arquivo(caminho_original, str(destino_dir))

        assert caminho_anon is not None
        assert os.path.exists(caminho_anon)

        ds_anon = pydicom.dcmread(caminho_anon)

        # Valida Blacklist Alvo principal
        assert str(ds_anon.PatientName) == "ANONIMO"
        assert str(ds_anon.PatientID) == "ANON_ID"
        assert str(ds_anon.PatientBirthDate) == ""

        # Valida Blacklist Alvo estendida (IDs secundários, telefones e médicos)
        assert str(ds_anon.OtherPatientIDs) == "ANON_ID"
        assert str(ds_anon.PatientTelephoneNumbers) == ""
        assert str(ds_anon.ReferringPhysicianName) == "ANONIMO"
        assert str(ds_anon.PerformingPhysicianName) == "ANONIMO"
        assert str(ds_anon.NameOfPhysiciansReadingStudy) == "ANONIMO"
        assert str(ds_anon.OperatorsName) == "ANONIMO"

    def test_cofre_topologico_e_orientacao_geometrica_preservados(
        self, tmp_path: Path, criar_dicom_sintetico: Callable[..., str]
    ) -> None:
        origem_dir = tmp_path / "origem"
        destino_dir = tmp_path / "destino"
        destino_dir.mkdir(parents=True, exist_ok=True)

        study_uid_esperado = "1.2.840.113619.2.55.3.604688119.888.1700000001.1"
        series_uid_esperado = "1.2.840.113619.2.55.3.604688119.888.1700000001.2"
        sop_uid_esperado = "1.2.840.113619.2.55.3.604688119.888.1700000001.3"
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

        anonimizador = AnonimizadorDicom()
        caminho_anon = anonimizador.anonimizar_arquivo(caminho_original, str(destino_dir))
        assert caminho_anon is not None

        ds_anon = pydicom.dcmread(caminho_anon)

        # 1. Cofre Topológico intocado
        assert int(ds_anon.SeriesNumber) == 42
        assert str(ds_anon.StudyInstanceUID) == study_uid_esperado
        assert str(ds_anon.SeriesInstanceUID) == series_uid_esperado
        assert str(ds_anon.SOPInstanceUID) == sop_uid_esperado
        assert str(ds_anon.SeriesDescription) == "TOF_3D_MULTI_SLAB"
        assert str(ds_anon.ProtocolName) == "ANGIO_RM_WILLIS"
        assert int(ds_anon.EchoNumbers) == 2
        assert int(ds_anon.AcquisitionNumber) == 3
        assert int(ds_anon.InstanceNumber) == 17

        # 2. Orientação Geométrica (Anti-Inversão de Lateralidade)
        assert [float(x) for x in ds_anon.ImagePositionPatient] == pytest.approx(ipp_esperado, rel=1e-5)
        assert [float(x) for x in ds_anon.ImageOrientationPatient] == pytest.approx(iop_esperado, rel=1e-5)
        assert [float(x) for x in ds_anon.PixelSpacing] == pytest.approx(ps_esperado, rel=1e-5)

        # 3. Sincronização do File Meta Header (Part 10 Standard)
        assert str(ds_anon.file_meta.MediaStorageSOPInstanceUID) == sop_uid_esperado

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

        # Simula cancelamento após a 2ª fatia e valida rollback dos arquivos parciais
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
