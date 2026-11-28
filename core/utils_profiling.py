# -*- coding: utf-8 -*-
import time
import functools
import os
from typing import Any, Callable, ParamSpec, TypeVar

P = ParamSpec("P")
R = TypeVar("R")

def profiler_time(func: Callable[P, R]) -> Callable[P, R]:
    """
    Decorator de telemetria de precisão atômica usando perf_counter.
    Mede e imprime o tempo de execução no console para diagnóstico de gargalos.
    """
    @functools.wraps(func)
    def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
        start_time: float = time.perf_counter()
        result: R = func(*args, **kwargs)
        end_time: float = time.perf_counter()
        delta: float = end_time - start_time
        
        try:
            # Tenta pegar o nome do arquivo de onde a função vem
            file_path: str = getattr(func, "__code__").co_filename
            module_name: str = os.path.basename(file_path)
        except AttributeError:
            module_name = "UnknownModule"
            
        qualname: str = getattr(func, "__qualname__", getattr(func, "__name__", "func"))
        print(f"[PROFILING] {module_name} -> {qualname}: {delta:.4f} segundos.")
        return result
    return wrapper
