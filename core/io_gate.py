# -*- coding: utf-8 -*-
"""
Portão de prioridade de I/O entre carregamento ativo (foreground) e tarefas secundárias
em background (`cache_raw_write`, `prefetch`, `thumbnails`).

Por padrão (`active_count == 0`), tarefas secundárias prosseguem imediatamente (sem
atrasar testes unitários diretos). Quando a interface inicia o carregamento de uma série
selecionada pelo usuário, tarefas de background pausam entre chunks/fatias até o primeiro
render concluir, garantindo largura de banda integral de disco e CPU ao usuário.
"""
from __future__ import annotations

import threading
from typing import Optional, Set

_LOCK = threading.Lock()
_COND = threading.Condition(_LOCK)
_NEXT_TOKEN: int = 1
_ACTIVE_TOKENS: Set[int] = set()


def acquire_foreground_load() -> int:
    """Marca o início de um carregamento prioritário em primeiro plano e retorna um token."""
    global _NEXT_TOKEN
    with _COND:
        tok = _NEXT_TOKEN
        _NEXT_TOKEN += 1
        _ACTIVE_TOKENS.add(tok)
        return tok


def release_foreground_load(token: Optional[int]) -> None:
    """Libera um token de carregamento prioritário e acorda workers de background pausados."""
    if token is None:
        return
    with _COND:
        _ACTIVE_TOKENS.discard(token)
        if not _ACTIVE_TOKENS:
            _COND.notify_all()


def is_foreground_load_active() -> bool:
    """Retorna True enquanto houver ao menos uma série do usuário sendo carregada/renderizada."""
    with _LOCK:
        return bool(_ACTIVE_TOKENS)


def wait_while_foreground_busy(timeout: Optional[float] = None) -> bool:
    """
    Bloqueia a thread chamadora enquanto houver carregamento em primeiro plano ativo.
    Retorna True se liberou sem timeout (ou já estava livre) e False se expirou `timeout`.
    """
    with _COND:
        if not _ACTIVE_TOKENS:
            return True
        if timeout is None:
            while _ACTIVE_TOKENS:
                _COND.wait()
            return True
        return _COND.wait_for(lambda: not _ACTIVE_TOKENS, timeout=timeout)


def reset_io_gate_for_tests() -> None:
    """Zera tokens ativos (exclusivo para isolamento em testes automatizados)."""
    with _COND:
        _ACTIVE_TOKENS.clear()
        _COND.notify_all()
