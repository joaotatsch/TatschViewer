# -*- coding: utf-8 -*-
"""
Motor assíncrono padronizado baseado em QThreadPool + CancellationToken.

Substitui operações bloqueantes na main thread e `QApplication.processEvents()`
reentrante por tarefas cooperativamente canceláveis com throttling de progresso.
"""
from __future__ import annotations

import logging
import os
import threading
import time
import uuid
from typing import Any, Callable, Dict, List, Optional

from PyQt6.QtCore import QObject, QRunnable, QThreadPool, pyqtSignal

logger = logging.getLogger(__name__)


class TaskCancelledError(Exception):
    """Sinaliza cancelamento cooperativo limpo de uma tarefa assíncrona."""


class CancellationToken:
    """Token thread-safe para cancelamento cooperativo com callbacks imediatos."""

    def __init__(self) -> None:
        self._event = threading.Event()
        self._lock = threading.Lock()
        self._callbacks: List[Callable[[], None]] = []

    @property
    def is_cancelled(self) -> bool:
        return self._event.is_set()

    def register_callback(self, callback: Callable[[], None]) -> None:
        chamar_agora = False
        with self._lock:
            if self._event.is_set():
                chamar_agora = True
            else:
                self._callbacks.append(callback)
        if chamar_agora:
            try:
                callback()
            except Exception:
                logger.exception("Erro ao executar callback de cancelamento imediato.")

    def cancel(self) -> None:
        callbacks: List[Callable[[], None]] = []
        with self._lock:
            if not self._event.is_set():
                self._event.set()
                callbacks = list(self._callbacks)
                self._callbacks.clear()
        for cb in callbacks:
            try:
                cb()
            except Exception:
                logger.exception("Erro ao executar callback de cancelamento.")

    def raise_if_cancelled(self) -> None:
        if self._event.is_set():
            raise TaskCancelledError("Operação cancelada pelo usuário.")


class TaskSignals(QObject):
    """Sinais Qt thread-safe (QueuedConnection automática cross-thread)."""

    progress = pyqtSignal(int, int, str)  # atual, total, mensagem
    finished = pyqtSignal(object)
    error = pyqtSignal(str)
    cancelled = pyqtSignal()
    done = pyqtSignal()


class TaskContext:
    """Contexto injetado na função executada no worker para progresso e cancelamento."""

    def __init__(
        self,
        token: CancellationToken,
        signals: TaskSignals,
        throttle_ms: int = 50,
    ) -> None:
        self.token = token
        self._signals = signals
        self._min_interval = max(0.0, throttle_ms / 1000.0)
        self._last_emit = 0.0

    @property
    def is_cancelled(self) -> bool:
        return self.token.is_cancelled

    def check_cancelled(self) -> None:
        self.token.raise_if_cancelled()

    def report_progress(self, current: int, total: int, message: str = "", force: bool = False) -> bool:
        """
        Emite progresso com throttling (~20 Hz por padrão).
        Retorna False se a tarefa foi cancelada.
        """
        if self.token.is_cancelled:
            return False
        now = time.monotonic()
        if force or current >= total or (now - self._last_emit) >= self._min_interval:
            self._last_emit = now
            self._signals.progress.emit(int(current), int(total), message)
        return True


class ManagedTask(QRunnable):
    """QRunnable gerenciado com captura de exceções, cancelamento e garantia de sinal `done`."""

    def __init__(
        self,
        task_id: str,
        name: str,
        fn: Callable[[TaskContext], Any],
        token: CancellationToken,
        signals: TaskSignals,
        throttle_ms: int = 50,
    ) -> None:
        super().__init__()
        self.setAutoDelete(False)
        self.task_id = task_id
        self.name = name
        self._fn = fn
        self.token = token
        self.signals = signals
        self._context = TaskContext(token=token, signals=signals, throttle_ms=throttle_ms)

    def run(self) -> None:
        try:
            self._context.check_cancelled()
            result = self._fn(self._context)
            if self.token.is_cancelled:
                self.signals.cancelled.emit()
            else:
                self.signals.finished.emit(result)
        except TaskCancelledError:
            logger.info("Tarefa '%s' (%s) cancelada cooperativamente.", self.name, self.task_id)
            self.signals.cancelled.emit()
        except Exception as exc:
            logger.exception("Falha na tarefa assíncrona '%s' (%s): %s", self.name, self.task_id, exc)
            self.signals.error.emit(str(exc))
        finally:
            self.signals.done.emit()


class TaskHandle:
    """Identificador retornado ao submeter uma tarefa ao TaskRunner."""

    def __init__(self, task_id: str, name: str, token: CancellationToken, signals: TaskSignals) -> None:
        self.task_id = task_id
        self.name = name
        self.token = token
        self.signals = signals

    def cancel(self) -> None:
        self.token.cancel()


class TaskRunner(QObject):
    """Orquestrador central de workers sobre QThreadPool com ciclo de vida seguro."""

    def __init__(self, parent: Optional[QObject] = None, max_workers: Optional[int] = None) -> None:
        super().__init__(parent)
        self._pool = QThreadPool(self)
        workers = max_workers if max_workers is not None else min(4, max(2, os.cpu_count() or 2))
        self._pool.setMaxThreadCount(workers)
        self._active_tasks: Dict[str, ManagedTask] = {}
        self._lock = threading.Lock()

    @property
    def active_count(self) -> int:
        with self._lock:
            return len(self._active_tasks)

    def submit(
        self,
        fn: Callable[[TaskContext], Any],
        name: str = "background_task",
        throttle_ms: int = 50,
        *,
        on_progress: Optional[Callable[[int, int, str], None]] = None,
        on_finished: Optional[Callable[[Any], None]] = None,
        on_error: Optional[Callable[[str], None]] = None,
        on_cancelled: Optional[Callable[[], None]] = None,
    ) -> TaskHandle:
        task_id = uuid.uuid4().hex[:10]
        token = CancellationToken()
        signals = TaskSignals()
        if on_progress is not None:
            signals.progress.connect(on_progress)
        if on_finished is not None:
            signals.finished.connect(on_finished)
        if on_error is not None:
            signals.error.connect(on_error)
        if on_cancelled is not None:
            signals.cancelled.connect(on_cancelled)
        runnable = ManagedTask(
            task_id=task_id,
            name=name,
            fn=fn,
            token=token,
            signals=signals,
            throttle_ms=throttle_ms,
        )
        with self._lock:
            self._active_tasks[task_id] = runnable

        signals.done.connect(lambda tid=task_id: self._release_task(tid))
        self._pool.start(runnable)
        return TaskHandle(task_id=task_id, name=name, token=token, signals=signals)

    def _release_task(self, task_id: str) -> None:
        with self._lock:
            task = self._active_tasks.pop(task_id, None)
        if task is not None:
            task.signals.deleteLater()

    def cancel_all(self) -> None:
        with self._lock:
            tasks = list(self._active_tasks.values())
        for task in tasks:
            task.token.cancel()

    def shutdown(self, timeout_ms: int = 3000) -> bool:
        """Cancela todas as tarefas ativas e aguarda encerramento controlado."""
        self.cancel_all()
        return bool(self._pool.waitForDone(timeout_ms))
