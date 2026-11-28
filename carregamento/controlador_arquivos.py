# -*- coding: utf-8 -*-
import os
import re
from typing import Any, Callable, Dict, List, Optional, Tuple

from PyQt6.QtCore import QObject

from carregamento.carregamento_arquivos_zip import CarregadorArquivosZip
from carregamento.carregamento_pastas_dicom import CarregadorPastasDicom
from core.protocols import ViewerShellProtocol
from core.utils_profiling import profiler_time


class ControladorArquivos(QObject):
    def __init__(self, main_window: Optional[ViewerShellProtocol] = None) -> None:
        super().__init__()
        self.main_window: Optional[ViewerShellProtocol] = main_window

    @profiler_time
    def descompactar_zip(
        self,
        caminho_zip: str,
        progress_callback: Optional[Callable[[int, int], bool]] = None,
        check_cancel: Optional[Callable[[], bool]] = None,
    ) -> Tuple[Any, Any]:
        carregador = CarregadorArquivosZip()
        return carregador.extrair_e_carregar(
            caminho_zip,
            progress_callback=progress_callback,
            check_cancel=check_cancel,
        )

    @profiler_time
    def carregar_nrrd(self, caminho_nrrd: str) -> Any:
        import SimpleITK as sitk

        return sitk.ReadImage(caminho_nrrd)

    @profiler_time
    def escanear_dicom(
        self,
        diretorio: str,
        progress_callback: Optional[Callable[[int, int], bool]] = None,
    ) -> List[Dict[str, Any]]:
        varredor = CarregadorPastasDicom()
        return varredor.escanear_pasta(diretorio, progress_callback=progress_callback)

    def anonimizar_e_exportar(
        self,
        series_alvo: List[Dict[str, Any]],
        diretorio_ativo: str,
        diretorio_destino: str,
        exportar_todas: bool,
        progress_callback: Callable[[int], None],
        check_canceled: Callable[[], bool],
        preservar_uids: bool = False,
    ) -> bool:
        from anonimizador import AnonimizadorDicom

        # Instância única compartilhada entre todas as séries garante consistência de Study/FrameOfReference UIDs
        anonimizador = AnonimizadorDicom(preservar_uids=preservar_uids)
        arquivos_processados = 0
        todas_sucesso = True

        for s in series_alvo:
            if not s:
                continue

            if check_canceled():
                return False

            arquivos_completos = s.get("Files", [])
            if not arquivos_completos:
                continue

            num = s.get("SeriesNumber") or s.get("Number")
            nome_pasta = (
                f"Serie_{num}_Anonimizada"
                if num and num != "N/A"
                else f"Serie_{s['SeriesID'][-6:]}_Anonimizada"
            )
            nome_pasta = re.sub(r'[<>:"/\\|?*]', "_", nome_pasta)
            pasta_alvo = os.path.join(diretorio_destino, nome_pasta)

            def callback_progresso(idx: int, total_serie: int, atual: int = arquivos_processados) -> None:
                progress_callback(atual + idx)

            sucesso_serie = anonimizador.anonimizar_serie(
                list(arquivos_completos),
                pasta_alvo,
                progress_callback=callback_progresso,
                check_cancel=check_canceled,
                preservar_uids=preservar_uids,
            )
            arquivos_processados += len(arquivos_completos)

            if not sucesso_serie:
                todas_sucesso = False

            if check_canceled():
                return False

        return todas_sucesso
