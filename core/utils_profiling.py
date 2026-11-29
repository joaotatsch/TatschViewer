# -*- coding: utf-8 -*-
import functools
import logging
import os
import time
from typing import Callable, ParamSpec, TypeVar

P = ParamSpec("P")
R = TypeVar("R")

_logger = logging.getLogger("tatschviewer.profiling")
_PROFILE_ENABLED: bool = bool(os.getenv("TATSCH_PROFILE"))


def profiler_time(func: Callable[P, R]) -> Callable[P, R]:
    """
    Decorator de telemetria usando perf_counter.
    Emite tempos via logging.debug apenas quando `TATSCH_PROFILE=1` estiver definido,
    evitando poluição de stdout em produção.
    """
    @functools.wraps(func)
    def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
        if not (_PROFILE_ENABLED or _logger.isEnabledFor(logging.DEBUG)):
            return func(*args, **kwargs)

        start_time: float = time.perf_counter()
        result: R = func(*args, **kwargs)
        delta: float = time.perf_counter() - start_time

        try:
            file_path: str = getattr(func, "__code__").co_filename
            module_name: str = os.path.basename(file_path)
        except AttributeError:
            module_name = "UnknownModule"

        qualname: str = getattr(func, "__qualname__", getattr(func, "__name__", "func"))
        _logger.debug("[PROFILING] %s -> %s: %.4fs", module_name, qualname, delta)
        return result

    return wrapper


def log_stage_timing(stage: str, elapsed_ms: float, extra: str = "") -> None:
    """Registra tempo por etapa do pipeline DICOM (`scan`, `dedup_4d`, `decode_pixels`, etc.)."""
    suffix = f" ({extra})" if extra else ""
    _logger.info("[PERF] %s: %.1f ms%s", stage, float(elapsed_ms), suffix)

