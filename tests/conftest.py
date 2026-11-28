# -*- coding: utf-8 -*-
import os
import sys
import uuid
from pathlib import Path
from typing import Any, Callable, List, Optional, Sequence
import numpy as np
import pydicom
from pydicom.dataset import Dataset, FileDataset, FileMetaDataset
from pydicom.uid import ExplicitVRLittleEndian, UID
import pytest

# Garante que a raiz do projeto esteja no sys.path para importação dos módulos
ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))


@pytest.fixture
def criar_dicom_sintetico(tmp_path: Path) -> Callable[..., str]:
    """
    Factory fixture que cria um arquivo DICOM Part 10 sintético válido em disco,
    compatível tanto com pydicom quanto com SimpleITK.
    """
    def _factory(
        nome_arquivo: Optional[str] = None,
        pasta_destino: Optional[Path] = None,
        patient_name: str = "JOAO^SILVA",
        patient_id: str = "PAC_998877",
        patient_birth_date: str = "19800101",
        study_uid: str = "1.2.826.0.1.3680043.8.498.100",
        series_uid: str = "1.2.826.0.1.3680043.8.498.200",
        sop_uid: Optional[str] = None,
        series_number: int = 5,
        instance_number: int = 1,
        echo_numbers: int = 1,
        acquisition_number: int = 1,
        series_description: str = "ANGIO TC CRANIO ARTERIAL",
        protocol_name: str = "ANGIO_ARTERIAL",
        modality: str = "CT",
        image_type: Sequence[str] = ("ORIGINAL", "PRIMARY", "AXIAL"),
        ipp: Sequence[float] = (0.0, 0.0, 0.0),
        iop: Sequence[float] = (1.0, 0.0, 0.0, 0.0, 1.0, 0.0),
        pixel_spacing: Sequence[float] = (0.5, 0.5),
        valor_pixel: int = 100,
    ) -> str:
        destino_dir = pasta_destino if pasta_destino is not None else tmp_path
        destino_dir.mkdir(parents=True, exist_ok=True)

        if sop_uid is None:
            sop_uid = f"1.2.826.0.1.3680043.8.498.{uuid.uuid4().int % 10**12}"

        if nome_arquivo is None:
            nome_arquivo = f"slice_{instance_number:04d}_{uuid.uuid4().hex[:6]}.dcm"

        caminho_completo = str(destino_dir / nome_arquivo)

        file_meta = FileMetaDataset()
        file_meta.FileMetaInformationVersion = b"\x00\x01"
        file_meta.MediaStorageSOPClassUID = UID("1.2.840.10008.5.1.4.1.1.2")
        file_meta.MediaStorageSOPInstanceUID = UID(sop_uid)
        file_meta.TransferSyntaxUID = ExplicitVRLittleEndian
        file_meta.ImplementationClassUID = UID("1.2.826.0.1.3680043.8.498.1")

        ds = FileDataset(caminho_completo, {}, file_meta=file_meta, preamble=b"\x00" * 128)
        ds.is_little_endian = True
        ds.is_implicit_VR = False

        # Identificação confidencial do paciente e equipe médica (alvos da Blacklist)
        ds.PatientName = patient_name
        ds.PatientID = patient_id
        ds.PatientBirthDate = patient_birth_date
        ds.OtherPatientIDs = "RG_1234567"
        ds.PatientTelephoneNumbers = "+55-61-99999-0000"
        ds.ReferringPhysicianName = "DR^SOLICITANTE"
        ds.PerformingPhysicianName = "DR^EXECUTOR"
        ds.NameOfPhysiciansReadingStudy = "DR^LAUDADOR"
        ds.OperatorsName = "TECNICO^RADIOLOGIA"

        # Cofre Topológico e Identificadores de Estudo/Série
        ds.SOPClassUID = "1.2.840.10008.5.1.4.1.1.2"
        ds.SOPInstanceUID = sop_uid
        ds.StudyInstanceUID = study_uid
        ds.SeriesInstanceUID = series_uid
        ds.SeriesNumber = series_number
        ds.InstanceNumber = instance_number
        ds.EchoNumbers = echo_numbers
        ds.AcquisitionNumber = acquisition_number
        ds.SeriesDescription = series_description
        ds.ProtocolName = protocol_name
        ds.Modality = modality
        ds.ImageType = list(image_type)

        # Geometria e Orientação Espacial
        ds.ImagePositionPatient = [float(x) for x in ipp]
        ds.ImageOrientationPatient = [float(x) for x in iop]
        ds.PixelSpacing = [float(x) for x in pixel_spacing]
        ds.SliceThickness = 1.0

        # Matriz de Pixels 16x16 int16
        ds.Rows = 16
        ds.Columns = 16
        ds.SamplesPerPixel = 1
        ds.PhotometricInterpretation = "MONOCHROME2"
        ds.BitsAllocated = 16
        ds.BitsStored = 16
        ds.HighBit = 15
        ds.PixelRepresentation = 1
        ds.RescaleIntercept = 0.0
        ds.RescaleSlope = 1.0

        arr = np.full((16, 16), valor_pixel, dtype=np.int16)
        ds.PixelData = arr.tobytes()

        ds.save_as(caminho_completo, write_like_original=False)
        return caminho_completo

    return _factory
