# -*- coding: utf-8 -*-
import os
import stat
from pathlib import Path
from typing import Callable, List, Tuple
from unittest.mock import patch

from carregamento.threads_copia_cd import ThreadCopiarCD
from controladores.utils_disco import (
    DRIVE_CDROM,
    detectar_unidades_opticas,
    possui_indicadores_dicom,
    remover_diretorio_seguro,
)


class TestMotorIngestaoCD:
    """
    Suíte de testes para o Motor de Ingestão de CD/DVD Médico:
    detecção de unidade óptica, cópia recursiva assíncrona para buffer local
    e limpeza segura de diretórios temporários.
    """

    def test_detectar_unidades_opticas_win32(self) -> None:
        """Valida a detecção de drives ópticos via GetDriveTypeW == DRIVE_CDROM (5)."""
        def fake_get_drive_type(drive: str) -> int:
            if drive == "E:\\":
                return DRIVE_CDROM
            return 3  # DRIVE_FIXED

        def fake_exists(path: str) -> bool:
            return path in ("D:\\", "E:\\")

        with patch("ctypes.windll.kernel32.GetDriveTypeW", side_effect=fake_get_drive_type), \
             patch("os.path.exists", side_effect=fake_exists), \
             patch("os.path.isfile", return_value=False):
            unidades = detectar_unidades_opticas()
            assert unidades == ["E:\\"]

    def test_possui_indicadores_dicom(self, tmp_path: Path) -> None:
        """Valida detecção de marcador DICOMDIR na raiz da mídia."""
        midia_dir = tmp_path / "midia_cd"
        midia_dir.mkdir()
        assert not possui_indicadores_dicom(str(midia_dir))

        (midia_dir / "DICOMDIR").write_bytes(b"DICM_MOCK")
        assert possui_indicadores_dicom(str(midia_dir))

    def test_thread_copiar_cd_recursivo_e_progresso(
        self, tmp_path: Path, criar_dicom_sintetico: Callable[..., str]
    ) -> None:
        """
        Valida se ThreadCopiarCD cria diretório temporário 'tatsch_cd_', copia
        recursivamente as pastas de exames ignorando pastas de sistema e emite
        os sinais de progresso e conclusão.
        """
        cd_origem = tmp_path / "cd_rom_mock"
        pasta_serie = cd_origem / "DICOM" / "SERIE_01"
        pasta_sistema = cd_origem / "System Volume Information"
        pasta_serie.mkdir(parents=True)
        pasta_sistema.mkdir(parents=True)

        (cd_origem / "DICOMDIR").write_bytes(b"HEADER_DICOMDIR")
        (pasta_sistema / "indexer.dat").write_bytes(b"IGNORAR")

        for i in range(1, 4):
            criar_dicom_sintetico(
                nome_arquivo=f"IM000{i}.dcm",
                pasta_destino=pasta_serie,
                instance_number=i,
                ipp=[0.0, 0.0, float(i * 2)],
            )

        progresso_recebido: List[Tuple[int, int]] = []
        concluido_paths: List[str] = []
        erros: List[str] = []

        thread = ThreadCopiarCD(str(cd_origem))
        thread.progresso.connect(lambda atual, total: progresso_recebido.append((atual, total)))
        thread.concluido.connect(lambda p: concluido_paths.append(p))
        thread.erro.connect(lambda e: erros.append(e))

        thread.run()

        assert not erros
        assert len(concluido_paths) == 1
        temp_dir = concluido_paths[0]
        try:
            assert os.path.basename(temp_dir).startswith("tatsch_cd_")
            assert os.path.exists(os.path.join(temp_dir, "DICOMDIR"))
            assert not os.path.exists(os.path.join(temp_dir, "System Volume Information"))

            for i in range(1, 4):
                arq_copiado = os.path.join(temp_dir, "DICOM", "SERIE_01", f"IM000{i}.dcm")
                assert os.path.isfile(arq_copiado)

            # 1 DICOMDIR + 3 fatias DICOM = 4 arquivos
            assert len(progresso_recebido) == 4
            assert progresso_recebido[0] == (1, 4)
            assert progresso_recebido[-1] == (4, 4)

            # Simula arquivo Read-Only (comportamento de ISO9660) para testar limpeza segura
            arq_ro = os.path.join(temp_dir, "DICOMDIR")
            os.chmod(arq_ro, stat.S_IREAD)
        finally:
            remover_diretorio_seguro(temp_dir)

        assert not os.path.exists(temp_dir)

    def test_thread_copiar_cd_cancelamento_limpa_temporarios(self, tmp_path: Path) -> None:
        """
        Valida que o cancelamento durante a cópia interrompe a thread, emite
        o sinal 'cancelado' e remove imediatamente o diretório temporário parcial.
        """
        cd_origem = tmp_path / "cd_cancel_mock"
        cd_origem.mkdir()
        for i in range(5):
            (cd_origem / f"fatia_{i}.dcm").write_bytes(b"X" * 1024)

        cancelado_flag: List[bool] = []
        concluido_flag: List[str] = []

        thread = ThreadCopiarCD(str(cd_origem))

        def cancelar_no_primeiro_arquivo(atual: int, _total: int) -> None:
            if atual == 1:
                thread.cancelar()

        thread.progresso.connect(cancelar_no_primeiro_arquivo)
        thread.cancelado.connect(lambda: cancelado_flag.append(True))
        thread.concluido.connect(lambda p: concluido_flag.append(p))

        thread.run()

        assert cancelado_flag == [True]
        assert concluido_flag == []
        assert thread.temp_dir is None
