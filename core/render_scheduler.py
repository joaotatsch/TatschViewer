# -*- coding: utf-8 -*-
"""
Agendador de renderização com coalescência a 60 Hz (`RenderScheduler`).

Agrupa múltiplas solicitações de `Render()` disparadas durante arrastes de mouse,
scroll acelerado ou ajustes de W/L dentro de uma mesma janela de ~16 ms, evitando
sobrecarga da fila OpenGL em GPUs integradas e sessões remotas.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Dict, Iterable, Optional

from PyQt6.QtCore import QObject, QTimer

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class RenderSchedulerStats:
    requests: int
    flushes: int
    renders_executed: int
    coalesced_saves: int


class RenderScheduler(QObject):
    """Coalesce chamadas de `RenderWindow.Render()` em até ~60 FPS (`interval_ms=16`)."""

    def __init__(self, interval_ms: int = 16, parent: Optional[QObject] = None) -> None:
        super().__init__(parent if isinstance(parent, QObject) else None)
        self._interval_ms: int = max(1, int(interval_ms))
        self._pending: Dict[int, Any] = {}
        self._requests: int = 0
        self._flushes: int = 0
        self._renders_executed: int = 0

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(self._interval_ms)
        self._timer.timeout.connect(self.flush_now)

    @property
    def pending_count(self) -> int:
        return len(self._pending)

    def cancel_render(self, render_window: Any) -> None:
        """Remove uma RenderWindow da fila pendente (ex.: antes de Finalize/destruição)."""
        if render_window is None:
            return
        self._pending.pop(id(render_window), None)
        if not self._pending and self._timer.isActive():
            self._timer.stop()

    def cancel_all(self) -> None:
        """Cancela todos os renders agendados e interrompe o timer de 60 Hz."""
        if self._timer.isActive():
            self._timer.stop()
        self._pending.clear()

    def request_render(self, render_window: Any) -> None:
        if render_window is None:
            return
        self._requests += 1
        self._pending[id(render_window)] = render_window
        if not self._timer.isActive():
            self._timer.start(self._interval_ms)

    def request_render_quadrantes(self, quadrantes: Iterable[Any], ignorar_ocultos: bool = True) -> None:
        for q in quadrantes:
            if ignorar_ocultos and hasattr(q, "isHidden") and q.isHidden():
                continue
            inter = getattr(q, "interactor", None)
            if inter is not None:
                rw = inter.GetRenderWindow()
                if rw is not None:
                    self.request_render(rw)

    def flush_now(self) -> int:
        """Executa imediatamente todos os `Render()` pendentes e limpa a fila."""
        if self._timer.isActive():
            self._timer.stop()
        if not self._pending:
            return 0
        batch = list(self._pending.values())
        self._pending.clear()
        self._flushes += 1
        executados = 0
        for rw in batch:
            try:
                rw.Render()
                executados += 1
            except Exception as exc:
                logger.debug("RenderWindow ignorada no flush coalescido: %s", exc)
        self._renders_executed += executados
        return executados

    def stats(self) -> RenderSchedulerStats:
        return RenderSchedulerStats(
            requests=self._requests,
            flushes=self._flushes,
            renders_executed=self._renders_executed,
            coalesced_saves=max(0, self._requests - self._renders_executed),
        )
