# -*- coding: utf-8 -*-
"""
Gerenciamento de cache temporário de sessão do TatschViewer (LGPD / Zero-PHI).

- Cria um diretório exclusivo por execução em tempdir (`tatschviewer_sessions/session_<pid>_<id>`).
- Remove automaticamente o cache da sessão atual no encerramento da aplicação.
- Limpa diretórios órfãos deixados por encerramentos abruptos anteriores sem afetar
  outras instâncias ativas do TatschViewer.
- Sanitiza metadados antes da persistência em disco para garantir Zero PHI em JSON.
"""
from __future__ import annotations

import atexit
import ctypes
import os
import shutil
import stat
import tempfile
import time
import uuid
from typing import Any, Callable, Dict, Optional

_SESSION_ROOT_NAME = "tatschviewer_sessions"
_SESSION_PREFIX = "session_"
_ORPHAN_FALLBACK_MAX_AGE_SECONDS = 24 * 3600

_CURRENT_SESSION_DIR: Optional[str] = None
_ATEXIT_REGISTERED: bool = False


def _remover_diretorio_seguro(caminho: str) -> None:
    if not caminho or not os.path.exists(caminho):
        return

    def _forcar_escrita(func: Callable[..., Any], path: str, _exc_info: Any) -> None:
        try:
            os.chmod(path, stat.S_IWRITE)
            func(path)
        except OSError:
            pass

    try:
        shutil.rmtree(caminho, onerror=_forcar_escrita)
    except OSError:
        pass

_ALLOWED_TECHNICAL_META_KEYS = frozenset(
    {
        "SeriesInstanceUID",
        "FrameOfReferenceUID",
        "Modality",
        "WindowCenter",
        "WindowWidth",
        "WindowSource",
        "AutoWindowSource",
        "AutoWindowPreset",
        "SequenceType",
        "ScalarDtype",
        "DiffusionBValue",
        "EchoNumber",
        "EchoTime",
        "TemporalPosition",
        "MrDynamicMin",
        "MrDynamicMax",
        "MrDynamicRange",
        "VolumeMin",
    }
)

DEFAULT_MAX_SESSION_CACHE_BYTES: int = 2 * 1024 * 1024 * 1024  # 2 GB por sessão


def enforce_session_cache_quota(max_bytes: int = DEFAULT_MAX_SESSION_CACHE_BYTES) -> int:
    """
    Evita lotação do disco temporário removendo pares (.raw/.json) mais antigos
    na pasta de volumes da sessão caso o uso ultrapasse `max_bytes`.
    Retorna a quantidade de pares removidos.
    """
    vol_dir = get_session_volumes_dir()
    try:
        raw_entries = [
            e for e in os.scandir(vol_dir) if e.is_file() and e.name.endswith(".raw")
        ]
    except OSError:
        return 0

    infos = []
    total_bytes = 0
    for e in raw_entries:
        try:
            st = e.stat()
            total_bytes += st.st_size
            infos.append((st.st_mtime, st.st_size, e.path))
        except OSError:
            continue

    if total_bytes <= max_bytes:
        return 0

    infos.sort(key=lambda item: item[0])  # mais antigos primeiro
    removed = 0
    for _mtime, sz, raw_path in infos:
        if total_bytes <= max_bytes:
            break
        json_path = raw_path[:-4] + ".json"
        for p in (raw_path, json_path):
            try:
                if os.path.exists(p):
                    os.remove(p)
            except OSError:
                pass
        total_bytes -= sz
        removed += 1
    return removed


def _is_pid_running(pid: int) -> bool:
    """Verifica se um processo com o PID informado ainda está em execução no SO."""
    if pid <= 0:
        return False
    if pid == os.getpid():
        return True

    if os.name == "nt":
        windll = getattr(ctypes, "windll", None)
        if windll is not None and hasattr(windll, "kernel32"):
            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            STILL_ACTIVE = 259
            handle = windll.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
            if not handle:
                return False
            try:
                exit_code = ctypes.c_ulong(0)
                if windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                    return int(exit_code.value) == STILL_ACTIVE
                return True
            finally:
                windll.kernel32.CloseHandle(handle)

    try:
        os.kill(pid, 0)
        return True
    except PermissionError:
        return True
    except OSError:
        return False


def get_sessions_base_dir(custom_root: Optional[str] = None) -> str:
    base = custom_root if custom_root else tempfile.gettempdir()
    path = os.path.join(base, _SESSION_ROOT_NAME)
    os.makedirs(path, exist_ok=True)
    return path


def get_session_cache_dir() -> str:
    """Retorna (criando sob demanda) o diretório raiz do cache da sessão atual."""
    global _CURRENT_SESSION_DIR, _ATEXIT_REGISTERED
    if _CURRENT_SESSION_DIR is None or not os.path.exists(_CURRENT_SESSION_DIR):
        base = get_sessions_base_dir()
        session_name = f"{_SESSION_PREFIX}{os.getpid()}_{uuid.uuid4().hex[:8]}"
        _CURRENT_SESSION_DIR = os.path.join(base, session_name)
        os.makedirs(_CURRENT_SESSION_DIR, exist_ok=True)

    if not _ATEXIT_REGISTERED:
        atexit.register(cleanup_current_session_cache)
        _ATEXIT_REGISTERED = True

    return _CURRENT_SESSION_DIR


def get_session_volumes_dir() -> str:
    volumes_dir = os.path.join(get_session_cache_dir(), "volumes")
    os.makedirs(volumes_dir, exist_ok=True)
    return volumes_dir


def get_session_index_dir() -> str:
    index_dir = os.path.join(get_session_cache_dir(), "index")
    os.makedirs(index_dir, exist_ok=True)
    return index_dir


def cleanup_current_session_cache() -> None:
    """Remove integralmente o diretório temporário de cache da sessão atual."""
    global _CURRENT_SESSION_DIR
    if _CURRENT_SESSION_DIR and os.path.exists(_CURRENT_SESSION_DIR):
        _remover_diretorio_seguro(_CURRENT_SESSION_DIR)
    _CURRENT_SESSION_DIR = None


def cleanup_orphan_session_caches(custom_root: Optional[str] = None) -> int:
    """
    Remove diretórios `session_<pid>_<id>` deixados por processos já encerrados
    (ex: queda de energia ou encerramento forçado). Retorna o total removido.
    """
    base = get_sessions_base_dir(custom_root)
    removed = 0
    now = time.time()

    try:
        entries = list(os.scandir(base))
    except OSError:
        return 0

    for entry in entries:
        if not entry.is_dir(follow_symlinks=False):
            continue
        name = entry.name
        if not name.startswith(_SESSION_PREFIX):
            continue
        if _CURRENT_SESSION_DIR and os.path.abspath(entry.path) == os.path.abspath(_CURRENT_SESSION_DIR):
            continue

        parts = name.split("_")
        is_orphan = False
        if len(parts) >= 3 and parts[1].isdigit():
            pid = int(parts[1])
            is_orphan = not _is_pid_running(pid)
        else:
            try:
                age = now - entry.stat().st_mtime
                is_orphan = age > _ORPHAN_FALLBACK_MAX_AGE_SECONDS
            except OSError:
                is_orphan = False

        if is_orphan:
            _remover_diretorio_seguro(entry.path)
            if not os.path.exists(entry.path):
                removed += 1

    return removed


def sanitize_cache_metadata(propriedades: Dict[str, Any]) -> Dict[str, Any]:
    """
    Filtra rigorosamente os metadados do volume antes de gravar no disco,
    garantindo Zero PHI (sem Nome, ID, Instituição, Data ou Hora do exame).
    """
    return {
        k: v
        for k, v in propriedades.items()
        if k in _ALLOWED_TECHNICAL_META_KEYS
    }
