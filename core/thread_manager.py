# -*- coding: utf-8 -*-
import logging
from typing import Dict, List, Optional

from PyQt6.QtCore import QObject, QThread

logger = logging.getLogger(__name__)


class ThreadManager:
    """
    Gerenciador do ciclo de vida de QThreads para evitar Garbage Collection prematuro
    e encerramento travado na aplicação.
    """

    def __init__(self, main_window: Optional[QObject] = None) -> None:
        self.main_window: Optional[QObject] = main_window
        self.active_threads: List[QThread] = []
        self.threads_isoladas: List[QThread] = []
        self.threads_prefetch: Dict[str, QThread] = {}

    def cleanup_thread(self, thread: QThread) -> None:
        """Remove a thread da lista de ativas e das listas específicas quando termina."""
        if thread in self.active_threads:
            self.active_threads.remove(thread)
        if thread in self.threads_isoladas:
            self.threads_isoladas.remove(thread)

        keys_to_remove: List[str] = [k for k, v in self.threads_prefetch.items() if v == thread]
        for k in keys_to_remove:
            self.threads_prefetch.pop(k, None)

    def close_all(self, timeout_ms: int = 2500) -> None:
        """
        Solicita cancelamento cooperativo e encerramento com timeout de todas as QThreads,
        impedindo congelamento infinito no fechamento da janela.
        """
        todas_threads: List[QThread] = (
            list(self.active_threads)
            + list(self.threads_isoladas)
            + list(self.threads_prefetch.values())
        )
        vistas: set[int] = set()
        for thread in todas_threads:
            if id(thread) in vistas:
                continue
            vistas.add(id(thread))
            if isinstance(thread, QThread) and thread.isRunning():
                if hasattr(thread, "cancelar") and callable(getattr(thread, "cancelar")):
                    try:
                        getattr(thread, "cancelar")()
                    except Exception:
                        logger.exception("Falha ao sinalizar cancelamento na thread %s", thread)
                thread.requestInterruption()
                thread.quit()
                if not thread.wait(timeout_ms):
                    logger.warning(
                        "Thread %s não encerrou em %d ms durante close_all.",
                        type(thread).__name__,
                        timeout_ms,
                    )
