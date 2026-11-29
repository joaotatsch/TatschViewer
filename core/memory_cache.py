# -*- coding: utf-8 -*-
"""
Cache em RAM orientado a orçamento de memória (`MemoryBudgetCache`) com pinning por viewport.

- Calcula automaticamente o orçamento seguro em PCs corporativos:
  25% da RAM disponível do sistema, limitado entre 512 MB e 2 GB.
- Mantém entradas em ordem LRU e protege (pin) qualquer série exibida em viewports ativos,
  impedindo eviction enquanto houver ponteiro VTK/OpenGL em uso.
- Expõe `can_prefetch()` para habilitar pré-carregamento apenas quando houver folga real de RAM.
"""
from __future__ import annotations

import ctypes
import logging
import os
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any, Dict, Iterator, List, Optional, Set

logger = logging.getLogger(__name__)

MIN_BUDGET_BYTES: int = 512 * 1024 * 1024        # 512 MB
MAX_BUDGET_BYTES: int = 2 * 1024 * 1024 * 1024   # 2 GB
PREFETCH_MIN_SYSTEM_FREE_BYTES: int = 512 * 1024 * 1024


class _MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [
        ("dwLength", ctypes.c_ulong),
        ("dwMemoryLoad", ctypes.c_ulong),
        ("ullTotalPhys", ctypes.c_ulonglong),
        ("ullAvailPhys", ctypes.c_ulonglong),
        ("ullTotalPageFile", ctypes.c_ulonglong),
        ("ullAvailPageFile", ctypes.c_ulonglong),
        ("ullTotalVirtual", ctypes.c_ulonglong),
        ("ullAvailVirtual", ctypes.c_ulonglong),
        ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
    ]


def get_system_available_ram_bytes() -> int:
    """Retorna a RAM física disponível no SO (bytes), com fallback seguro de 2 GB."""
    try:
        if os.name == "nt":
            windll = getattr(ctypes, "windll", None)
            if windll is not None and hasattr(windll, "kernel32"):
                stat = _MEMORYSTATUSEX()
                stat.dwLength = ctypes.sizeof(_MEMORYSTATUSEX)
                if windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
                    return int(stat.ullAvailPhys)
        elif os.path.exists("/proc/meminfo"):
            with open("/proc/meminfo", "r", encoding="utf-8") as f:
                for line in f:
                    if line.startswith("MemAvailable:"):
                        parts = line.split()
                        if len(parts) >= 2 and parts[1].isdigit():
                            return int(parts[1]) * 1024
    except Exception as exc:
        logger.debug("Não foi possível consultar RAM disponível do SO: %s", exc)
    return 2 * 1024 * 1024 * 1024


def compute_default_memory_budget_bytes(available_ram_bytes: Optional[int] = None) -> int:
    """Calcula orçamento padrão de cache em RAM: 25% da RAM livre, entre 512 MB e 2 GB."""
    avail = get_system_available_ram_bytes() if available_ram_bytes is None else int(available_ram_bytes)
    target = int(avail * 0.25)
    return max(MIN_BUDGET_BYTES, min(MAX_BUDGET_BYTES, target))


@dataclass
class CacheEntry:
    key: str
    payload: Any
    nbytes: int
    pinned_owners: Set[str] = field(default_factory=set)
    last_access: float = field(default_factory=time.monotonic)


@dataclass(frozen=True)
class MemoryCacheStats:
    entries: int
    used_bytes: int
    max_bytes: int
    pinned_count: int
    system_available_bytes: int


class MemoryBudgetCache:
    """
    Cache LRU limitado por bytes com pinning explícito por dono/viewport.
    Fornece interface dict-like (`in`, `[]`, `keys`, `pop`, `clear`, `len`) para compatibilidade.
    """

    def __init__(self, max_bytes: Optional[int] = None) -> None:
        self._lock = threading.RLock()
        self._max_bytes: int = (
            max(1, int(max_bytes)) if max_bytes is not None else compute_default_memory_budget_bytes()
        )
        self._entries: "OrderedDict[str, CacheEntry]" = OrderedDict()
        self._used_bytes: int = 0
        # Mapeia owner (ex.: "active", "TELA 1") -> series_key pinada
        self._owner_to_key: Dict[str, str] = {}

    @property
    def max_bytes(self) -> int:
        return self._max_bytes

    @property
    def used_bytes(self) -> int:
        with self._lock:
            return self._used_bytes

    def _estimate_payload_bytes(self, payload: Any) -> int:
        if hasattr(payload, "nbytes"):
            try:
                return max(0, int(payload.nbytes))
            except Exception:
                pass
        if isinstance(payload, tuple):
            total = 0
            for elem in payload:
                if hasattr(elem, "nbytes"):
                    try:
                        total += int(elem.nbytes)
                    except Exception:
                        pass
            if total > 0:
                return total
        return 1024 * 1024  # 1 MB fallback conservador

    def put(
        self,
        key: str,
        payload: Any,
        nbytes: Optional[int] = None,
        pin_owner: Optional[str] = None,
    ) -> List[str]:
        """
        Armazena (ou atualiza) uma série no cache, opcionalmente fixando-a ao `pin_owner`,
        e remove as entradas não-pinadas mais antigas até respeitar `max_bytes`.
        Retorna a lista de chaves removidas (evicted).
        """
        size = int(nbytes) if nbytes is not None else self._estimate_payload_bytes(payload)
        size = max(0, size)

        with self._lock:
            if key in self._entries:
                old = self._entries.pop(key)
                self._used_bytes -= old.nbytes
                pinned_owners = set(old.pinned_owners)
            else:
                pinned_owners = set()

            entry = CacheEntry(
                key=key,
                payload=payload,
                nbytes=size,
                pinned_owners=pinned_owners,
                last_access=time.monotonic(),
            )
            self._entries[key] = entry
            self._used_bytes += size

            if pin_owner:
                self._pin_unlocked(key, pin_owner)

            return self._evict_unlocked(protected_key=key)

    def _pin_unlocked(self, key: str, owner: str) -> None:
        prev_key = self._owner_to_key.get(owner)
        if prev_key is not None and prev_key != key and prev_key in self._entries:
            self._entries[prev_key].pinned_owners.discard(owner)
        self._owner_to_key[owner] = key
        if key in self._entries:
            self._entries[key].pinned_owners.add(owner)

    def pin(self, key: str, owner: str) -> None:
        with self._lock:
            self._pin_unlocked(key, owner)

    def unpin_owner(self, owner: str) -> List[str]:
        """Desvincula um viewport/dono e executa eviction caso o orçamento esteja excedido."""
        with self._lock:
            prev_key = self._owner_to_key.pop(owner, None)
            if prev_key is not None and prev_key in self._entries:
                self._entries[prev_key].pinned_owners.discard(owner)
            return self._evict_unlocked()

    def is_pinned(self, key: str) -> bool:
        with self._lock:
            entry = self._entries.get(key)
            return bool(entry and entry.pinned_owners)

    def pinned_keys(self) -> List[str]:
        with self._lock:
            return [k for k, e in self._entries.items() if e.pinned_owners]

    def _evict_unlocked(self, protected_key: Optional[str] = None) -> List[str]:
        evicted: List[str] = []
        if self._used_bytes <= self._max_bytes:
            return evicted

        # Remove entradas mais antigas que não estejam pinadas
        for k in list(self._entries.keys()):
            if self._used_bytes <= self._max_bytes:
                break
            if k == protected_key:
                continue
            entry = self._entries[k]
            if entry.pinned_owners:
                continue
            self._entries.pop(k)
            self._used_bytes -= entry.nbytes
            evicted.append(k)
        return evicted

    def get(self, key: str, default: Any = None) -> Any:
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                return default
            self._entries.move_to_end(key)
            entry.last_access = time.monotonic()
            return entry.payload

    def can_prefetch(
        self,
        estimated_bytes: int = 0,
        system_available_bytes: Optional[int] = None,
    ) -> bool:
        """Autoriza prefetch apenas quando há folga no orçamento de cache e na RAM do SO."""
        with self._lock:
            if self._used_bytes + max(0, int(estimated_bytes)) > int(self._max_bytes * 0.85):
                return False
        avail = (
            get_system_available_ram_bytes()
            if system_available_bytes is None
            else int(system_available_bytes)
        )
        return avail >= PREFETCH_MIN_SYSTEM_FREE_BYTES

    def stats(self) -> MemoryCacheStats:
        with self._lock:
            pinned_count = sum(1 for e in self._entries.values() if e.pinned_owners)
            return MemoryCacheStats(
                entries=len(self._entries),
                used_bytes=self._used_bytes,
                max_bytes=self._max_bytes,
                pinned_count=pinned_count,
                system_available_bytes=get_system_available_ram_bytes(),
            )

    # --- Interface compatível com dict ---
    def __contains__(self, key: object) -> bool:
        if not isinstance(key, str):
            return False
        with self._lock:
            return key in self._entries

    def __getitem__(self, key: str) -> Any:
        with self._lock:
            entry = self._entries[key]
            self._entries.move_to_end(key)
            entry.last_access = time.monotonic()
            return entry.payload

    def __setitem__(self, key: str, payload: Any) -> None:
        self.put(key, payload)

    def __delitem__(self, key: str) -> None:
        with self._lock:
            entry = self._entries.pop(key)
            self._used_bytes -= entry.nbytes
            for owner in list(entry.pinned_owners):
                if self._owner_to_key.get(owner) == key:
                    self._owner_to_key.pop(owner, None)

    def __len__(self) -> int:
        with self._lock:
            return len(self._entries)

    def __iter__(self) -> Iterator[str]:
        with self._lock:
            return iter(list(self._entries.keys()))

    def keys(self) -> List[str]:
        with self._lock:
            return list(self._entries.keys())

    def pop(self, key: str, default: Any = None) -> Any:
        with self._lock:
            entry = self._entries.pop(key, None)
            if entry is None:
                return default
            self._used_bytes -= entry.nbytes
            for owner in list(entry.pinned_owners):
                if self._owner_to_key.get(owner) == key:
                    self._owner_to_key.pop(owner, None)
            return entry.payload

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()
            self._owner_to_key.clear()
            self._used_bytes = 0
