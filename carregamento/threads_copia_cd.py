# -*- coding: utf-8 -*-
import os
import tempfile
from typing import List, Optional
from PyQt6.QtCore import QObject, QThread, pyqtSignal
from controladores.utils_disco import remover_diretorio_seguro
from core.utils_profiling import profiler_time

PASTAS_SISTEMA_IGNORADAS = {"$RECYCLE.BIN", "SYSTEM VOLUME INFORMATION"}
TAMANHO_BUFFER_COPIA = 256 * 1024  # 256 KB por bloco de leitura óptica


class ThreadCopiarCD(QThread):
    """
    Thread dedicada para ingestão assíncrona de mídias ópticas (CD/DVD-ROM).
    Realiza buffer local prévio em diretório temporário (SSD/RAM) antes do
    processamento pelo pipeline DICOM.
    """
    progresso = pyqtSignal(int, int)
    concluido = pyqtSignal(str)
    erro = pyqtSignal(str)
    cancelado = pyqtSignal()

    def __init__(self, caminho_origem: str, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self.caminho_origem: str = caminho_origem
        self.temp_dir: Optional[str] = None
        self._cancelado: bool = False

    def cancelar(self) -> None:
        """Sinaliza o cancelamento imediato da cópia em andamento."""
        self._cancelado = True

    def _limpar_temp_dir(self) -> None:
        if self.temp_dir and os.path.exists(self.temp_dir):
            remover_diretorio_seguro(self.temp_dir)
        self.temp_dir = None

    def _listar_arquivos_origem(self) -> List[str]:
        arquivos: List[str] = []
        for raiz, dirs, files in os.walk(self.caminho_origem):
            if self._cancelado:
                return []
            dirs[:] = [
                d for d in dirs
                if d.upper() not in PASTAS_SISTEMA_IGNORADAS
            ]
            for nome_arq in files:
                arquivos.append(os.path.join(raiz, nome_arq))
        return arquivos

    def _copiar_arquivo_em_blocos(self, origem: str, destino: str) -> bool:
        """
        Copia um arquivo em blocos de 256 KB verificando a flag de cancelamento
        a cada iteração e garantindo permissões normais de escrita no destino.
        """
        os.makedirs(os.path.dirname(destino), exist_ok=True)
        with open(origem, "rb") as f_in, open(destino, "wb") as f_out:
            while True:
                if self._cancelado:
                    return False
                bloco = f_in.read(TAMANHO_BUFFER_COPIA)
                if not bloco:
                    break
                f_out.write(bloco)
        return True

    @profiler_time
    def run(self) -> None:
        if not self.caminho_origem or not os.path.exists(self.caminho_origem):
            self.erro.emit(f"Caminho de origem inacessível ou inexistente: {self.caminho_origem}")
            return

        try:
            self.temp_dir = tempfile.mkdtemp(prefix="tatsch_cd_")
            arquivos = self._listar_arquivos_origem()

            if self._cancelado:
                self._limpar_temp_dir()
                self.cancelado.emit()
                return

            total = len(arquivos)
            if total == 0:
                self._limpar_temp_dir()
                self.erro.emit("Nenhum arquivo foi encontrado na unidade de CD/DVD selecionada.")
                return

            for idx, caminho_arq in enumerate(arquivos, start=1):
                if self._cancelado:
                    self._limpar_temp_dir()
                    self.cancelado.emit()
                    return

                rel_path = os.path.relpath(caminho_arq, self.caminho_origem)
                destino_arq = os.path.join(self.temp_dir, rel_path)

                copiado_ok = self._copiar_arquivo_em_blocos(caminho_arq, destino_arq)
                if not copiado_ok or self._cancelado:
                    self._limpar_temp_dir()
                    self.cancelado.emit()
                    return

                self.progresso.emit(idx, total)

            if self._cancelado:
                self._limpar_temp_dir()
                self.cancelado.emit()
                return

            self.concluido.emit(self.temp_dir)

        except Exception as exc:
            self._limpar_temp_dir()
            self.erro.emit(f"Erro durante a leitura do CD/DVD: {exc}")
