# -*- coding: utf-8 -*-
from __future__ import annotations

from typing import Any, Dict, List, Optional

from PyQt6.QtCore import QThread, pyqtSignal

from core.load_profiler import get_load_profiler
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
        trace_id: Optional[str] = None,
    ) -> None:
        super().__init__()
        self.coordenador = coordenador
        self.diretorio = diretorio
        self.series_id = series_id
        self.silencioso = silencioso
        self.prefetch = prefetch
        self.slice_index = slice_index
        self.trace_id = trace_id
        self._cancelled = False
        self._paused = False

    @profiler_time
    def run(self) -> None:
        try:
            resultado = self.coordenador.carregar_serie(
                self.diretorio,
                self.series_id,
                slice_index=self.slice_index,
                trace_id=self.trace_id if (not self.prefetch and not self.silencioso) else None,
                is_prefetch=bool(self.prefetch or self.silencioso),
            )
            if self.prefetch:
                self.prefetch_concluido.emit(resultado, self.series_id)
            elif self.silencioso:
                self.resultado_cache_silencioso.emit(resultado, self.series_id)
            else:
                if self.trace_id:
                    get_load_profiler().mark_worker_finished(self.trace_id)
                self.resultado.emit(resultado)
        except Exception as e:
            if not self.silencioso and not self.prefetch:
                self.erro_carregamento.emit(str(e))
