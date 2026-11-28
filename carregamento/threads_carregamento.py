# -*- coding: utf-8 -*-
from __future__ import annotations

from typing import Any, Dict, List, Optional

from PyQt6.QtCore import QThread, pyqtSignal

from core.utils_profiling import profiler_time


class ThreadCarregamento(QThread):
    resultado = pyqtSignal(object)
    erro_carregamento = pyqtSignal(str)
    resultado_cache_silencioso = pyqtSignal(object, str)
    prefetch_concluido = pyqtSignal(object, str)

    def __init__(
        self,
        coordenador: Any,
        diretorio: List[str],
        series_id: str,
        silencioso: bool = False,
        prefetch: bool = False,
        slice_index: Optional[Dict[str, Dict[str, Any]]] = None,
    ) -> None:
        super().__init__()
        self.coordenador = coordenador
        self.diretorio = diretorio
        self.series_id = series_id
        self.silencioso = silencioso
        self.prefetch = prefetch
        self.slice_index = slice_index
        self._cancelled = False
        self._paused = False

    @profiler_time
    def run(self) -> None:
        try:
            resultado = self.coordenador.carregar_serie(
                self.diretorio,
                self.series_id,
                slice_index=self.slice_index,
            )
            if self.prefetch:
                self.prefetch_concluido.emit(resultado, self.series_id)
            elif self.silencioso:
                self.resultado_cache_silencioso.emit(resultado, self.series_id)
            else:
                self.resultado.emit(resultado)
        except Exception as e:
            if not self.silencioso and not self.prefetch:
                self.erro_carregamento.emit(str(e))
