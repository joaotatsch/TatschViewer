# -*- coding: utf-8 -*-
"""
Módulo de anonimização clínica em conformidade com o perfil DICOM PS3.15 (Basic Profile).

Recursos:
- Remoção integral de Private Tags (`ds.remove_private_tags()`).
- Limpeza rigorosa de PHI de paciente, instituição, equipe médica, estação/equipamento e datas
  (com suporte opcional a *date shifting* longitudinal).
- Regeneração consistente de UIDs (`StudyInstanceUID`, `SeriesInstanceUID`, `SOPInstanceUID`
  e `FrameOfReferenceUID`) por padrão, mantendo opção explícita `preservar_uids=True`.
- Preservação estrita da geometria 3D (IPP, IOP, PixelSpacing, SliceThickness) e topologia
  de reconstrução para impedir inversão de lateralidade ou quebra do MPR.
"""
from __future__ import annotations

import datetime
import logging
import os
import uuid
from typing import Any, Callable, Dict, List, Optional, Sequence

import pydicom
from pydicom.uid import ExplicitVRLittleEndian, generate_uid
from PyQt6.QtCore import QObject

logger = logging.getLogger(__name__)

# Tags limpas (zeradas) segundo DICOM PS3.15 Annex E Basic Confidentiality Profile
_TAGS_ZERAR_PS315: Sequence[str] = (
    # Paciente
    "PatientBirthDate",
    "PatientBirthTime",
    "PatientSex",
    "PatientAge",
    "PatientSize",
    "PatientWeight",
    "PatientAddress",
    "PatientTelephoneNumbers",
    "OtherPatientNames",
    "PatientComments",
    "EthnicGroup",
    "Occupation",
    "IssuerOfPatientID",
    "MedicalAlerts",
    "AdditionalPatientHistory",
    # Instituição e Equipamento
    "InstitutionName",
    "InstitutionAddress",
    "InstitutionalDepartmentName",
    "StationName",
    "DeviceSerialNumber",
    # Estudo / Acesso / Equipe Médica
    "AccessionNumber",
    "StudyID",
    "ReferringPhysicianName",
    "ReferringPhysicianAddress",
    "ReferringPhysicianTelephoneNumbers",
    "PerformingPhysicianName",
    "NameOfPhysiciansReadingStudy",
    "OperatorsName",
    "RequestingPhysician",
    "PhysiciansOfRecord",
    "RequestingService",
    "StudyComments",
    "ImageComments",
)

# Sequências sensíveis removidas integralmente
_SEQUENCIAS_REMOVER_PS315: Sequence[str] = (
    "OtherPatientIDsSequence",
    "ReferencedPatientSequence",
    "RequestAttributesSequence",
)

# Tags de data/hora do estudo/aquisição (zeradas por padrão ou deslocadas via date_shift_days)
_TAGS_DATA_ESTUDO: Sequence[str] = (
    "StudyDate",
    "SeriesDate",
    "AcquisitionDate",
    "ContentDate",
    "InstanceCreationDate",
)

_TAGS_HORA_ESTUDO: Sequence[str] = (
    "StudyTime",
    "SeriesTime",
    "AcquisitionTime",
    "ContentTime",
    "InstanceCreationTime",
    "AcquisitionDateTime",
)


def _deslocar_data_dicom(valor_da: str, dias: int) -> str:
    """Desloca uma data DICOM (YYYYMMDD) em `dias`, retornando '' se inválida."""
    texto = str(valor_da or "").strip()
    if len(texto) == 8 and texto.isdigit():
        try:
            dt = datetime.date(int(texto[0:4]), int(texto[4:6]), int(texto[6:8]))
            novo = dt + datetime.timedelta(days=dias)
            return novo.strftime("%Y%m%d")
        except ValueError:
            return ""
    return ""


class AnonimizadorDicom(QObject):
    """
    Anonimizador DICOM PS3.15 com mapeamento consistente de UIDs por sessão de exportação.
    """

    def __init__(
        self,
        preservar_uids: bool = False,
        date_shift_days: Optional[int] = None,
    ) -> None:
        super().__init__()
        self.preservar_uids: bool = preservar_uids
        self.date_shift_days: Optional[int] = date_shift_days
        self._uid_map: Dict[str, str] = {}

    def _mapear_uid(self, uid_original: Any, uid_map: Dict[str, str]) -> str:
        chave = str(uid_original).strip()
        if not chave:
            return str(generate_uid())
        if chave not in uid_map:
            uid_map[chave] = str(generate_uid())
        return uid_map[chave]

    def anonimizar_arquivo(
        self,
        caminho_origem: str,
        diretorio_destino: str,
        preservar_uids: Optional[bool] = None,
        uid_map: Optional[Dict[str, str]] = None,
    ) -> Optional[str]:
        manter_uids = self.preservar_uids if preservar_uids is None else preservar_uids
        mapa_uids = self._uid_map if uid_map is None else uid_map

        try:
            ds = pydicom.dcmread(caminho_origem, force=True)

            # 1. Preservação Estrita de Geometria e Topologia Clínica
            ipp = ds.get("ImagePositionPatient", None)
            iop = ds.get("ImageOrientationPatient", None)
            ps = ds.get("PixelSpacing", None)

            series_num_elem = ds.data_element("SeriesNumber") if "SeriesNumber" in ds else None
            study_uid_elem = ds.data_element("StudyInstanceUID") if "StudyInstanceUID" in ds else None
            series_uid_elem = ds.data_element("SeriesInstanceUID") if "SeriesInstanceUID" in ds else None
            sop_uid_elem = ds.data_element("SOPInstanceUID") if "SOPInstanceUID" in ds else None
            frame_uid_elem = ds.data_element("FrameOfReferenceUID") if "FrameOfReferenceUID" in ds else None
            desc_elem = ds.data_element("SeriesDescription") if "SeriesDescription" in ds else None
            proto_elem = ds.data_element("ProtocolName") if "ProtocolName" in ds else None
            echo_elem = ds.data_element("EchoNumbers") if "EchoNumbers" in ds else None
            acq_elem = ds.data_element("AcquisitionNumber") if "AcquisitionNumber" in ds else None
            inst_elem = ds.data_element("InstanceNumber") if "InstanceNumber" in ds else None

            # 2. Remoção Integral de Private Tags (onde fabricantes gravam PHI oculta)
            ds.remove_private_tags()

            # 3. Limpeza Rigorosa DICOM PS3.15
            ds.PatientName = "ANONIMO"
            ds.PatientID = "ANON_ID"
            if "OtherPatientIDs" in ds:
                ds.OtherPatientIDs = "ANON_ID"

            for kw in _TAGS_ZERAR_PS315:
                if kw in ds:
                    ds[kw].value = ""

            for seq_kw in _SEQUENCIAS_REMOVER_PS315:
                if seq_kw in ds:
                    del ds[seq_kw]

            for kw_data in _TAGS_DATA_ESTUDO:
                if kw_data in ds:
                    if self.date_shift_days is not None:
                        ds[kw_data].value = _deslocar_data_dicom(str(ds[kw_data].value), self.date_shift_days)
                    else:
                        ds[kw_data].value = ""

            for kw_hora in _TAGS_HORA_ESTUDO:
                if kw_hora in ds:
                    ds[kw_hora].value = ""

            # 4. Remoção de Group Lengths obsoletos
            tags_del = [tag for tag in ds.keys() if tag.element == 0]
            for tag in tags_del:
                del ds[tag]

            # 5. Restauração Geométrica (Anti-Inversão de Lateralidade) e Topologia
            if ipp is not None:
                ds.ImagePositionPatient = ipp
            if iop is not None:
                ds.ImageOrientationPatient = iop
            if ps is not None:
                ds.PixelSpacing = ps

            if series_num_elem is not None:
                ds[series_num_elem.tag] = series_num_elem
            if desc_elem is not None:
                ds[desc_elem.tag] = desc_elem
            if proto_elem is not None:
                ds[proto_elem.tag] = proto_elem
            if echo_elem is not None:
                ds[echo_elem.tag] = echo_elem
            if acq_elem is not None:
                ds[acq_elem.tag] = acq_elem
            if inst_elem is not None:
                ds[inst_elem.tag] = inst_elem

            # 6. Política de UIDs (Regeneração Consistente PS3.15 por padrão vs Preservação explícita)
            if manter_uids:
                if study_uid_elem is not None:
                    ds[study_uid_elem.tag] = study_uid_elem
                if series_uid_elem is not None:
                    ds[series_uid_elem.tag] = series_uid_elem
                if sop_uid_elem is not None:
                    ds[sop_uid_elem.tag] = sop_uid_elem
                if frame_uid_elem is not None:
                    ds[frame_uid_elem.tag] = frame_uid_elem
            else:
                if study_uid_elem is not None:
                    ds.StudyInstanceUID = self._mapear_uid(study_uid_elem.value, mapa_uids)
                if series_uid_elem is not None:
                    ds.SeriesInstanceUID = self._mapear_uid(series_uid_elem.value, mapa_uids)
                if frame_uid_elem is not None:
                    ds.FrameOfReferenceUID = self._mapear_uid(frame_uid_elem.value, mapa_uids)
                if sop_uid_elem is not None:
                    ds.SOPInstanceUID = self._mapear_uid(sop_uid_elem.value, mapa_uids)
                else:
                    ds.SOPInstanceUID = str(generate_uid())

            # Tags formais DICOM de desidentificação
            ds.PatientIdentityRemoved = "YES"
            ds.DeidentificationMethod = (
                "TatschViewer PS3.15 Basic Profile (Retain UIDs)"
                if manter_uids
                else "TatschViewer PS3.15 Basic Profile"
            )

            # 7. Higiene do File Meta Header (Grupo 2 — DICOM Part 10)
            original_ts = None
            if hasattr(ds, "file_meta") and ds.file_meta is not None:
                original_ts = ds.file_meta.get("TransferSyntaxUID", None)
            else:
                ds.file_meta = pydicom.dataset.FileMetaDataset()

            if "SOPClassUID" in ds:
                ds.file_meta.MediaStorageSOPClassUID = ds.SOPClassUID
            if "SOPInstanceUID" in ds:
                ds.file_meta.MediaStorageSOPInstanceUID = ds.SOPInstanceUID

            if original_ts is not None:
                ds.file_meta.TransferSyntaxUID = original_ts
            else:
                ds.file_meta.TransferSyntaxUID = ExplicitVRLittleEndian

            pydicom.dataset.validate_file_meta(ds.file_meta, enforce_standard=True)

            sop_uid = ds.get("SOPInstanceUID", None)
            if not sop_uid:
                sop_uid = str(uuid.uuid4())
            caminho_destino = os.path.join(diretorio_destino, f"{sop_uid}.dcm")

            ds.save_as(caminho_destino, enforce_file_format=True)
            return caminho_destino

        except Exception as exc:
            logger.exception("Erro fatal ao anonimizar arquivo '%s': %s", os.path.basename(caminho_origem), exc)
            return None

    def anonimizar_serie(
        self,
        caminhos_origem: List[str],
        diretorio_destino: str,
        progress_callback: Optional[Callable[[int, int], Any]] = None,
        check_cancel: Optional[Callable[[], bool]] = None,
        preservar_uids: Optional[bool] = None,
    ) -> bool:
        """
        Anonimiza uma série completa salvando-a em `diretorio_destino`,
        com suporte a progresso, cancelamento cooperativo e rollback de arquivos parciais.
        """
        if not caminhos_origem:
            logger.warning("Lista de arquivos de origem vazia para anonimização.")
            return False

        if not os.path.exists(diretorio_destino):
            try:
                os.makedirs(diretorio_destino)
            except Exception as exc:
                logger.error("Falha ao criar diretório de destino '%s': %s", diretorio_destino, exc)
                return False

        sucessos = 0
        total = len(caminhos_origem)
        arquivos_salvos: List[str] = []

        logger.info("Iniciando anonimização PS3.15 de %d fatias para '%s'.", total, diretorio_destino)
        for idx, caminho in enumerate(caminhos_origem):
            if check_cancel and check_cancel():
                logger.info("Anonimização cancelada; removendo %d arquivos parciais.", len(arquivos_salvos))
                for arq in arquivos_salvos:
                    try:
                        if os.path.exists(arq):
                            os.remove(arq)
                    except OSError as exc:
                        logger.warning("Falha ao remover arquivo parcial '%s': %s", arq, exc)
                return False

            try:
                caminho_salvo = self.anonimizar_arquivo(
                    caminho,
                    diretorio_destino,
                    preservar_uids=preservar_uids,
                )
                if caminho_salvo:
                    sucessos += 1
                    arquivos_salvos.append(caminho_salvo)
                else:
                    logger.warning("Arquivo ignorado na anonimização: %s", os.path.basename(caminho))
            except Exception as exc:
                logger.exception("Falha inesperada ao anonimizar '%s': %s", os.path.basename(caminho), exc)
                continue

            if progress_callback:
                progress_callback(idx + 1, total)

        logger.info("Anonimização concluída: %d/%d fatias salvas com sucesso.", sucessos, total)
        return sucessos == total
