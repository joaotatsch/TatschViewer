# -*- coding: utf-8 -*-
"""
Telemetria leve ponta a ponta (Zero-PHI, thread-safe) para diagnóstico de gargalos
em Scan de Pasta DICOM e Carregamento de Séries clínicas.
"""
from __future__ import annotations

import hashlib
import logging
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Deque, Dict, Iterable, List, Optional, Set, Tuple

logger = logging.getLogger("tatschviewer.load_profiler")

SCAN_STAGE_ORDER: Tuple[str, ...] = ("fs_walk", "header_scan", "grouping_sort", "ui_populate_browser")
SERIES_STAGE_ORDER: Tuple[str, ...] = (
    "cache_lookup", "dedup_and_meta", "pixel_decode", "volume_bridge_and_wl",
    "qt_main_thread_queue", "vtk_pipeline_setup", "first_vtk_render",
)

TRANSFER_SYNTAX_NAMES: Dict[str, str] = {
    "1.2.840.10008.1.2": "Implicit VR Little Endian",
    "1.2.840.10008.1.2.1": "Explicit VR Little Endian",
    "1.2.840.10008.1.2.1.99": "Deflated Explicit VR Little Endian",
    "1.2.840.10008.1.2.2": "Explicit VR Big Endian",
    "1.2.840.10008.1.2.4.50": "JPEG Baseline (8-bit)",
    "1.2.840.10008.1.2.4.51": "JPEG Extended (12-bit)",
    "1.2.840.10008.1.2.4.57": "JPEG Lossless",
    "1.2.840.10008.1.2.4.70": "JPEG Lossless SV1",
    "1.2.840.10008.1.2.4.80": "JPEG-LS Lossless",
    "1.2.840.10008.1.2.4.81": "JPEG-LS Near-Lossless",
    "1.2.840.10008.1.2.4.90": "JPEG 2000 Lossless",
    "1.2.840.10008.1.2.4.91": "JPEG 2000 Lossy",
    "1.2.840.10008.1.2.4.201": "HTJ2K Lossless",
    "1.2.840.10008.1.2.4.202": "HTJ2K Lossless RPCL",
    "1.2.840.10008.1.2.4.203": "HTJ2K Lossy",
    "1.2.840.10008.1.2.5": "RLE Lossless",
}

_FORBIDDEN_META_KEYS = frozenset({
    "nome", "patientname", "patient_name", "patientid", "patient_id",
    "inst", "institution", "institutionname", "institution_name",
    "directory", "path", "folder", "filepath", "file_path",
    "study_description", "series_description", "description",
})


def transfer_syntax_label(uid: Any) -> str:
    """Converte `TransferSyntaxUID` DICOM em nome técnico legível (Zero-PHI)."""
    raw = str(uid or "").strip()
    if not raw:
        return "Desconhecida"
    nome = TRANSFER_SYNTAX_NAMES.get(raw)
    return f"{nome} ({raw})" if nome is not None else f"UID {raw}"


def anonymize_series_tag(series_id: str, modality: str = "") -> str:
    """Gera identificador técnico curto e determinístico sem vazar PHI ou caminhos."""
    mod = str(modality or "").strip().upper()
    digest = hashlib.blake2b(str(series_id or "series").encode("utf-8"), digest_size=4).hexdigest()
    return f"{mod} #{digest}" if mod else f"#{digest}"


def _sanitize_detail(text: Any) -> str:
    s = str(text or "").replace("\r", " ").replace("\n", " ").strip()
    if ":\\" in s or ":/" in s or "\\\\" in s:
        return "[redacted_path]"
    return s


def _sanitize_meta(meta: Dict[str, Any]) -> Dict[str, Any]:
    clean: Dict[str, Any] = {}
    for k, v in meta.items():
        if str(k).strip().lower() in _FORBIDDEN_META_KEYS:
            continue
        if isinstance(v, str):
            clean[k] = _sanitize_detail(v)
        elif isinstance(v, (int, float, bool)) or v is None:
            clean[k] = v
        elif isinstance(v, (list, tuple, set, frozenset)):
            clean[k] = tuple(_sanitize_detail(x) if isinstance(x, str) else x for x in v)
    return clean


@dataclass
class StageRecord:
    name: str
    duration_ms: float
    detail: str = ""


@dataclass
class LoadTrace:
    trace_id: str
    kind: str  # "scan" | "series"
    seq_num: int
    label: str
    timestamp_str: str
    started_perf: float
    finished_perf: Optional[float] = None
    total_ms: float = 0.0
    stages: Dict[str, StageRecord] = field(default_factory=dict)
    meta: Dict[str, Any] = field(default_factory=dict)
    background_overlap: Set[str] = field(default_factory=set)
    worker_finished_perf: Optional[float] = None

    def set_stage(self, name: str, duration_ms: float, detail: str = "") -> None:
        self.stages[name] = StageRecord(name=name, duration_ms=max(0.0, float(duration_ms)), detail=_sanitize_detail(detail))

    def add_stage_ms(self, name: str, delta_ms: float, detail: str = "") -> None:
        ms = max(0.0, float(delta_ms))
        prev = self.stages.get(name)
        if prev is None:
            self.stages[name] = StageRecord(name=name, duration_ms=ms, detail=_sanitize_detail(detail))
            return
        prev.duration_ms += ms
        det = _sanitize_detail(detail)
        if det:
            prev.detail = f"{prev.detail}; {det}" if prev.detail and det not in prev.detail else det

    def ordered_stages(self) -> List[StageRecord]:
        ordem = SCAN_STAGE_ORDER if self.kind == "scan" else SERIES_STAGE_ORDER
        res: List[StageRecord] = []
        vistos: Set[str] = set()
        for nome in ordem:
            rec = self.stages.get(nome)
            if rec is not None:
                res.append(rec)
                vistos.add(nome)
        for nome, rec in self.stages.items():
            if nome not in vistos:
                res.append(rec)
        return res

    def effective_total_ms(self) -> float:
        sum_stages = sum(s.duration_ms for s in self.stages.values())
        if self.total_ms > 0.0:
            return max(self.total_ms, sum_stages)
        if self.finished_perf is not None:
            return max(max(0.0, (self.finished_perf - self.started_perf) * 1000.0), sum_stages)
        return sum_stages

    def bottleneck_stage(self) -> Optional[StageRecord]:
        ordered = self.ordered_stages()
        return max(ordered, key=lambda s: s.duration_ms) if ordered else None


def _refresh_series_label(trc: LoadTrace) -> None:
    mod = str(trc.meta.get("modality", "") or "").upper()
    tag = str(trc.meta.get("series_tag", "") or "")
    if mod and tag.startswith("#"):
        tag = f"{mod} {tag}"
        trc.meta["series_tag"] = tag
    shape = trc.meta.get("shape")
    dtype = str(trc.meta.get("dtype", "") or "")
    partes = [tag] if tag else []
    if isinstance(shape, (list, tuple)) and len(shape) == 3:
        partes.append(f"{shape[0]}x{shape[1]}x{shape[2]}")
    if dtype:
        partes.append(dtype)
    trc.label = f"Série #{trc.seq_num} [{' · '.join(partes)}]" if partes else f"Série #{trc.seq_num}"


def _format_single_trace_lines(trc: LoadTrace) -> List[str]:
    total = trc.effective_total_ms()
    denom = total if total > 1e-6 else 1.0
    gargalo = trc.bottleneck_stage()

    out: List[str] = [f"[{trc.timestamp_str}] {trc.label} | Total: {total:.1f} ms"]
    meta_parts: List[str] = []
    if trc.kind == "scan":
        if "files_count" in trc.meta:
            meta_parts.append(f"arquivos={trc.meta['files_count']}")
        if "series_count" in trc.meta:
            meta_parts.append(f"séries={trc.meta['series_count']}")
        if "workers" in trc.meta:
            meta_parts.append(f"workers={trc.meta['workers']}")
        if trc.meta.get("index_cache_hit"):
            meta_parts.append("index_cache=HIT")
    else:
        for key, lbl in (
            ("cache_status", "cache"), ("decode_path", "decode_path"),
            ("transfer_syntax_name", "tsuid"), ("num_slices", "fatias"), ("dtype", "dtype"),
        ):
            val = trc.meta.get(key)
            if val is not None and val != "":
                meta_parts.append(f"{lbl}={val}")
        if trc.meta.get("mb_per_sec") is not None:
            meta_parts.append(f"taxa={float(trc.meta['mb_per_sec']):.1f} MB/s")
        bg = trc.meta.get("background_overlap") or tuple(sorted(trc.background_overlap))
        meta_parts.append(f"background_overlap={','.join(bg) if bg else 'nenhum'}")
    if meta_parts:
        out.append("  Resumo: " + " | ".join(meta_parts))

    out.append(f"  {'Etapa':<24} {'Tempo (ms)':>10} {'% Total':>8}  Detalhes")
    out.append("  " + "-" * 72)
    for st in trc.ordered_stages():
        pct = min(100.0, (st.duration_ms / denom) * 100.0)
        flag = " ◀ GARGALO" if (gargalo is not None and st.name == gargalo.name and st.duration_ms > 0.0) else ""
        out.append(f"  {st.name:<24} {st.duration_ms:>10.1f} {pct:>7.1f}%  {st.detail}{flag}")
    return out


def _log_trace_summary(trc: LoadTrace) -> None:
    logger.info("\n%s", "\n".join(_format_single_trace_lines(trc)))


class LoadProfiler:
    """Profiler thread-safe com overhead desprezível para scan DICOM e carregamento de séries."""

    def __init__(self, max_traces: int = 10) -> None:
        self._lock = threading.RLock()
        self._max_traces = max(1, int(max_traces))
        self._scan_traces: Deque[LoadTrace] = deque(maxlen=self._max_traces)
        self._series_traces: Deque[LoadTrace] = deque(maxlen=self._max_traces)
        self._active_traces: Dict[str, LoadTrace] = {}
        self._bg_counts: Dict[str, int] = {}
        self._scan_seq: int = 0
        self._series_seq: int = 0
        self._last_scan_id: Optional[str] = None

    def reset(self) -> None:
        with self._lock:
            self._scan_traces.clear()
            self._series_traces.clear()
            self._active_traces.clear()
            self._bg_counts.clear()
            self._scan_seq = self._series_seq = 0
            self._last_scan_id = None

    def mark_background_start(self, kind: str) -> None:
        key = str(kind or "").strip()
        if not key:
            return
        with self._lock:
            self._bg_counts[key] = self._bg_counts.get(key, 0) + 1
            for trc in self._active_traces.values():
                if trc.kind == "series":
                    trc.background_overlap.add(key)

    def mark_background_end(self, kind: str) -> None:
        key = str(kind or "").strip()
        if not key:
            return
        with self._lock:
            cur = self._bg_counts.get(key, 0)
            if cur <= 1:
                self._bg_counts.pop(key, None)
            else:
                self._bg_counts[key] = cur - 1

    def active_background_tasks(self) -> Tuple[str, ...]:
        with self._lock:
            return tuple(sorted(k for k, v in self._bg_counts.items() if v > 0))

    def _snapshot_bg_into(self, trc: LoadTrace) -> None:
        for k, v in self._bg_counts.items():
            if v > 0:
                trc.background_overlap.add(k)

    def begin_scan(self) -> str:
        with self._lock:
            self._scan_seq += 1
            tid = f"scan_{self._scan_seq}"
            trc = LoadTrace(
                trace_id=tid, kind="scan", seq_num=self._scan_seq, label=f"Scan #{self._scan_seq}",
                timestamp_str=datetime.now().strftime("%H:%M:%S"), started_perf=time.perf_counter(),
            )
            self._active_traces[tid] = trc
            self._scan_traces.append(trc)
            self._last_scan_id = tid
            return tid

    def get_last_scan_id(self) -> Optional[str]:
        with self._lock:
            return self._last_scan_id

    def record_scan_stage(self, trace_id: Optional[str], stage: str, duration_ms: float, detail: str = "", **meta: Any) -> None:
        if not trace_id:
            return
        with self._lock:
            trc = self._find_trace_locked(trace_id, "scan")
            if trc is None:
                return
            trc.set_stage(stage, duration_ms, detail)
            if meta:
                trc.meta.update(_sanitize_meta(meta))
            fn, sn = trc.meta.get("files_count"), trc.meta.get("series_count")
            if fn is not None and sn is not None:
                trc.label = f"Scan #{trc.seq_num} ({fn} arq -> {sn} séries)"

    def finish_scan(self, trace_id: Optional[str], *, log_summary: bool = True, **meta: Any) -> Optional[LoadTrace]:
        if not trace_id:
            return None
        with self._lock:
            trc = self._find_trace_locked(trace_id, "scan")
            if trc is None:
                return None
            if meta:
                trc.meta.update(_sanitize_meta(meta))
            trc.finished_perf = time.perf_counter()
            wall_ms = (trc.finished_perf - trc.started_perf) * 1000.0
            trc.total_ms = max(wall_ms, sum(s.duration_ms for s in trc.stages.values()))
            fn, sn = trc.meta.get("files_count"), trc.meta.get("series_count")
            if fn is not None and sn is not None:
                trc.label = f"Scan #{trc.seq_num} ({fn} arq -> {sn} séries)"
            self._active_traces.pop(trace_id, None)
        if log_summary:
            _log_trace_summary(trc)
        return trc

    def begin_series_load(self, series_id: str, *, modality: str = "", cache_status: str = "cold") -> str:
        with self._lock:
            self._series_seq += 1
            tid = f"series_{self._series_seq}"
            tag = anonymize_series_tag(series_id, modality)
            trc = LoadTrace(
                trace_id=tid, kind="series", seq_num=self._series_seq, label=f"Série #{self._series_seq} [{tag}]",
                timestamp_str=datetime.now().strftime("%H:%M:%S"), started_perf=time.perf_counter(),
                meta=_sanitize_meta({"series_tag": tag, "modality": str(modality or "").strip().upper(), "cache_status": cache_status}),
            )
            self._snapshot_bg_into(trc)
            self._active_traces[tid] = trc
            self._series_traces.append(trc)
            return tid

    def record_series_stage(
        self, trace_id: Optional[str], stage: str, duration_ms: float, detail: str = "",
        *, accumulate: bool = False, **meta: Any,
    ) -> None:
        if not trace_id:
            return
        with self._lock:
            trc = self._find_trace_locked(trace_id, "series")
            if trc is None:
                return
            self._snapshot_bg_into(trc)
            if accumulate:
                trc.add_stage_ms(stage, duration_ms, detail)
            else:
                trc.set_stage(stage, duration_ms, detail)
            if meta:
                trc.meta.update(_sanitize_meta(meta))
            _refresh_series_label(trc)

    def mark_worker_finished(self, trace_id: Optional[str]) -> None:
        if not trace_id:
            return
        with self._lock:
            trc = self._find_trace_locked(trace_id, "series")
            if trc is not None:
                trc.worker_finished_perf = time.perf_counter()
                self._snapshot_bg_into(trc)

    def mark_main_thread_entered(self, trace_id: Optional[str]) -> float:
        if not trace_id:
            return 0.0
        now = time.perf_counter()
        with self._lock:
            trc = self._find_trace_locked(trace_id, "series")
            if trc is None:
                return 0.0
            self._snapshot_bg_into(trc)
            if trc.worker_finished_perf is None:
                ms, det = 0.0, "síncrono"
            else:
                ms, det = max(0.0, (now - trc.worker_finished_perf) * 1000.0), "worker -> slot UI"
            trc.set_stage("qt_main_thread_queue", ms, det)
            return ms

    def finish_series_load(self, trace_id: Optional[str], *, log_summary: bool = True, **meta: Any) -> Optional[LoadTrace]:
        if not trace_id:
            return None
        with self._lock:
            trc = self._find_trace_locked(trace_id, "series")
            if trc is None:
                return None
            self._snapshot_bg_into(trc)
            if meta:
                trc.meta.update(_sanitize_meta(meta))
            trc.meta["background_overlap"] = tuple(sorted(trc.background_overlap))
            trc.finished_perf = time.perf_counter()
            wall_ms = (trc.finished_perf - trc.started_perf) * 1000.0
            trc.total_ms = max(wall_ms, sum(s.duration_ms for s in trc.stages.values()))
            _refresh_series_label(trc)
            self._active_traces.pop(trace_id, None)
        if log_summary:
            _log_trace_summary(trc)
        return trc

    def get_scan_traces(self) -> List[LoadTrace]:
        with self._lock:
            return list(self._scan_traces)

    def get_series_traces(self) -> List[LoadTrace]:
        with self._lock:
            return list(self._series_traces)

    def format_report_text(self) -> str:
        """Gera relatório tabular consolidado (Zero-PHI) dos últimos scans e séries."""
        with self._lock:
            scans, series = list(self._scan_traces), list(self._series_traces)
        linhas: List[str] = [
            "=== TATSCHVIEWER 2.0 — TELEMETRIA DE CARREGAMENTO (SEM PHI) ===",
            f"Scans registrados: {len(scans)} | Séries registradas: {len(series)}",
            "",
        ]
        if not scans and not series:
            linhas.append("Nenhum scan ou carregamento de série registrado nesta sessão.")
            return "\n".join(linhas)
        if scans:
            linhas.append("--- SCANS DE PASTA (mais recentes por último) ---")
            for trc in scans:
                linhas.extend(_format_single_trace_lines(trc))
                linhas.append("")
        if series:
            linhas.append("--- CARREGAMENTOS DE SÉRIE (mais recentes por último) ---")
            for trc in series:
                linhas.extend(_format_single_trace_lines(trc))
                linhas.append("")
        return "\n".join(linhas).rstrip()

    def _find_trace_locked(self, trace_id: str, kind: str) -> Optional[LoadTrace]:
        trc = self._active_traces.get(trace_id)
        if trc is not None:
            return trc
        alvo: Iterable[LoadTrace] = self._scan_traces if kind == "scan" else self._series_traces
        for item in reversed(list(alvo)):
            if item.trace_id == trace_id:
                return item
        return None


_GLOBAL_LOAD_PROFILER = LoadProfiler(max_traces=10)


def get_load_profiler() -> LoadProfiler:
    """Retorna o singleton global thread-safe de telemetria de carregamento."""
    return _GLOBAL_LOAD_PROFILER
