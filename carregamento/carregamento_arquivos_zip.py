# -*- coding: utf-8 -*-
"""
Módulo para descompactar e extrair arquivos DICOM de pacotes compactados .zip
com proteções contra Zip-Slip (path traversal) e Zip-Bomb (exaustão de disco).
"""
from __future__ import annotations

import logging
import os
import tempfile
import zipfile
from typing import Any, Callable, Dict, List, Optional, Tuple

from PyQt6.QtCore import QObject

from carregamento.carregamento_pastas_dicom import CarregadorPastasDicom

logger = logging.getLogger(__name__)

DEFAULT_MAX_ZIP_FILES: int = 20_000
DEFAULT_MAX_ZIP_BYTES: int = 4 * 1024 * 1024 * 1024  # 4 GB descompactados
_COPY_CHUNK_BYTES: int = 256 * 1024


class ZipSecurityError(ValueError):
    """Levantada quando um arquivo ZIP viola regras de segurança (Zip-Slip ou Zip-Bomb)."""


def extrair_zip_seguro(
    caminho_zip: str,
    destino_dir: str,
    max_files: int = DEFAULT_MAX_ZIP_FILES,
    max_uncompressed_bytes: int = DEFAULT_MAX_ZIP_BYTES,
    progress_callback: Optional[Callable[[int, int], bool]] = None,
    check_cancel: Optional[Callable[[], bool]] = None,
) -> int:
    """
    Extrai um arquivo ZIP membro a membro validando:
    1. Anti Zip-Slip: nenhum membro pode escapar de `destino_dir` (bloqueia `../`, caminhos absolutos, drives).
    2. Anti Zip-Bomb: contabiliza bytes efetivamente lidos em streaming (não confia apenas no cabeçalho ZIP)
       e limita a quantidade total de entradas.
    Retorna a quantidade de arquivos extraídos.
    """
    destino_real = os.path.realpath(destino_dir)
    os.makedirs(destino_real, exist_ok=True)

    extracted_files = 0
    total_written = 0

    with zipfile.ZipFile(caminho_zip, "r") as zip_ref:
        infos = zip_ref.infolist()
        if len(infos) > max_files:
            raise ZipSecurityError(
                f"Arquivo ZIP excede o limite de segurança de arquivos ({len(infos)} > {max_files})."
            )

        total_members = len(infos)
        for idx, info in enumerate(infos, start=1):
            if check_cancel and check_cancel():
                raise InterruptedError("Extração do arquivo ZIP cancelada pelo usuário.")

            nome_membro = info.filename
            # Bloqueia prefixos absolutos POSIX/Windows e drives explícitos
            if nome_membro.startswith(("/", "\\")) or ":" in nome_membro.split("/")[0]:
                raise ZipSecurityError(f"Zip-Slip detectado (caminho absoluto): {nome_membro}")

            # Normaliza separadores e resolve caminho real de destino
            rel_norm = os.path.normpath(nome_membro.replace("\\", "/"))
            if rel_norm == ".." or rel_norm.startswith(".." + os.sep):
                raise ZipSecurityError(f"Zip-Slip detectado (path traversal): {nome_membro}")

            destino_alvo = os.path.realpath(os.path.join(destino_real, rel_norm))
            try:
                comum = os.path.commonpath([destino_real, destino_alvo])
            except ValueError as exc:
                raise ZipSecurityError(f"Zip-Slip detectado (drive divergente): {nome_membro}") from exc

            if comum != destino_real:
                raise ZipSecurityError(f"Zip-Slip detectado (escape de diretório): {nome_membro}")

            # Ignora links simbólicos embutidos no ZIP (evita symlink-escape)
            unix_mode = (info.external_attr >> 16) & 0o170000
            if unix_mode == 0o120000:
                raise ZipSecurityError(f"Zip-Slip detectado (symlink não permitido): {nome_membro}")

            if info.is_dir():
                os.makedirs(destino_alvo, exist_ok=True)
                continue

            if info.file_size > max_uncompressed_bytes:
                raise ZipSecurityError(
                    f"Zip-Bomb detectado: membro '{nome_membro}' excede o limite máximo de tamanho."
                )

            os.makedirs(os.path.dirname(destino_alvo), exist_ok=True)
            with zip_ref.open(info, "r") as src, open(destino_alvo, "wb") as dst:
                while True:
                    if check_cancel and check_cancel():
                        raise InterruptedError("Extração do arquivo ZIP cancelada pelo usuário.")
                    chunk = src.read(_COPY_CHUNK_BYTES)
                    if not chunk:
                        break
                    total_written += len(chunk)
                    if total_written > max_uncompressed_bytes:
                        raise ZipSecurityError(
                            f"Zip-Bomb detectado: volume extraído ultrapassou o limite de {max_uncompressed_bytes} bytes."
                        )
                    dst.write(chunk)

            extracted_files += 1
            if progress_callback and (idx % 25 == 0 or idx == total_members):
                if not progress_callback(idx, total_members):
                    raise InterruptedError("Extração do arquivo ZIP cancelada pelo usuário.")

    return extracted_files


class CarregadorArquivosZip(QObject):
    """
    Gerencia o fluxo seguro de descompactação e indexação temporária de exames em `.zip`.
    """

    def __init__(self) -> None:
        super().__init__()

    def extrair_e_carregar(
        self,
        caminho_zip: str,
        progress_callback: Optional[Callable[[int, int], bool]] = None,
        check_cancel: Optional[Callable[[], bool]] = None,
        max_files: int = DEFAULT_MAX_ZIP_FILES,
        max_uncompressed_bytes: int = DEFAULT_MAX_ZIP_BYTES,
    ) -> Tuple[List[Dict[str, Any]], Optional[tempfile.TemporaryDirectory[str]]]:
        """
        Descompacta o arquivo ZIP em diretório temporário seguro e escaneia séries DICOM.
        Propaga `ZipSecurityError` quando há violação de segurança.
        """
        temp_dir = tempfile.TemporaryDirectory(prefix="tatsch_zip_")
        caminho_extraido = temp_dir.name

        try:
            logger.info("Descompactando ZIP '%s' para diretório temporário seguro.", os.path.basename(caminho_zip))
            extrair_zip_seguro(
                caminho_zip=caminho_zip,
                destino_dir=caminho_extraido,
                max_files=max_files,
                max_uncompressed_bytes=max_uncompressed_bytes,
                progress_callback=progress_callback,
                check_cancel=check_cancel,
            )

            varredor = CarregadorPastasDicom()
            series_encontradas = varredor.escanear_pasta(
                caminho_extraido,
                progress_callback=progress_callback,
            )

            logger.info("ZIP descompactado com sucesso: %d séries encontradas.", len(series_encontradas))
            return series_encontradas, temp_dir

        except ZipSecurityError:
            logger.warning("ZIP rejeitado por violação de segurança: %s", os.path.basename(caminho_zip))
            try:
                temp_dir.cleanup()
            except Exception:
                pass
            raise
        except InterruptedError:
            logger.info("Descompactação do ZIP cancelada pelo usuário.")
            try:
                temp_dir.cleanup()
            except Exception:
                pass
            return [], None
        except Exception as exc:
            logger.exception("Erro ao extrair e escanear arquivo ZIP: %s", exc)
            try:
                temp_dir.cleanup()
            except Exception:
                pass
            return [], None
