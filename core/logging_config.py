# -*- coding: utf-8 -*-
"""
Infraestrutura de logging estruturado, redação automática de PHI e observabilidade.

- Grava logs rotativos em `AppDataLocation/TatschViewer/logs/tatschviewer.log`.
- Aplica filtro de redação de PHI (Nome, PatientID, BirthDate) em todas as mensagens.
- Instala hooks globais para exceções não tratadas (`threading.excepthook`) e redireciona
  avisos/erros internos do VTK (`vtkFileOutputWindow`) para arquivo dedicado.
"""
from __future__ import annotations

import logging
import os
import re
import sys
import threading
from logging.handlers import RotatingFileHandler
from typing import Any, List, Optional, Tuple

_LOGGING_CONFIGURED: bool = False
_CURRENT_LOG_PATH: Optional[str] = None
_VTK_FILE_WINDOW: Optional[Any] = None


class PhiRedactionFilter(logging.Filter):
    """Sanitiza padrões conhecidos de PHI antes que qualquer registro chegue ao disco."""

    _PATTERNS: List[Tuple[re.Pattern[str], str]] = [
        (re.compile(r"(Paciente\s*:\s*)([^\n|;,]+)", re.IGNORECASE), r"\1[REDACTED]"),
        (re.compile(r"(PatientName['\"]?\s*[:=]\s*['\"]?)([^'\",\n}]+)", re.IGNORECASE), r"\1[REDACTED]"),
        (re.compile(r"(PatientID['\"]?\s*[:=]\s*['\"]?)([^'\",\n}]+)", re.IGNORECASE), r"\1[REDACTED]"),
        (re.compile(r"(PatientBirthDate['\"]?\s*[:=]\s*['\"]?)([^'\",\n}]+)", re.IGNORECASE), r"\1[REDACTED]"),
        (re.compile(r"([A-Z]{2,}\^[A-Z^]{2,})"), "[REDACTED_NAME]"),
    ]

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            msg = record.getMessage()
            for pat, repl in self._PATTERNS:
                msg = pat.sub(repl, msg)
            record.msg = msg
            record.args = ()
        except Exception:
            pass
        return True


def _resolve_log_dir(custom_log_dir: Optional[str] = None) -> str:
    if custom_log_dir:
        os.makedirs(custom_log_dir, exist_ok=True)
        return custom_log_dir

    base_dir = ""
    try:
        from PyQt6.QtCore import QStandardPaths
        base_dir = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppDataLocation)
    except Exception:
        base_dir = ""

    if not base_dir:
        base_dir = os.path.join(os.path.expanduser("~"), ".tatschviewer")

    log_dir = os.path.join(base_dir, "TatschViewer", "logs") if "TatschViewer" not in base_dir else os.path.join(base_dir, "logs")
    os.makedirs(log_dir, exist_ok=True)
    return log_dir


def configure_vtk_file_logging(log_dir: Optional[str] = None) -> Optional[str]:
    """Redireciona avisos e erros internos do VTK para arquivo, sem abrir popups nativos."""
    global _VTK_FILE_WINDOW
    try:
        from vtkmodules.vtkCommonCore import vtkFileOutputWindow, vtkOutputWindow

        resolved_dir = _resolve_log_dir(log_dir)
        vtk_log_path = os.path.join(resolved_dir, "vtk_warnings.log")
        file_win = vtkFileOutputWindow()
        file_win.SetFileName(vtk_log_path)
        file_win.AppendOn()
        vtkOutputWindow.SetInstance(file_win)
        vtkOutputWindow.SetGlobalWarningDisplay(0)
        _VTK_FILE_WINDOW = file_win
        return vtk_log_path
    except Exception as exc:
        logging.getLogger(__name__).warning("Não foi possível configurar vtkFileOutputWindow: %s", exc)
        return None


def setup_logging(
    app_version: str = "2.0",
    log_dir: Optional[str] = None,
    install_thread_hook: bool = True,
    force_reconfigure: bool = False,
) -> str:
    """
    Inicializa o logging estruturado rotativo com redação de PHI.
    Retorna o caminho absoluto do arquivo de log principal.
    """
    global _LOGGING_CONFIGURED, _CURRENT_LOG_PATH

    if _LOGGING_CONFIGURED and _CURRENT_LOG_PATH and not force_reconfigure:
        return _CURRENT_LOG_PATH

    resolved_dir = _resolve_log_dir(log_dir)
    log_path = os.path.join(resolved_dir, "tatschviewer.log")

    root = logging.getLogger()
    if force_reconfigure:
        for h in list(root.handlers):
            if getattr(h, "_tatsch_managed", False):
                root.removeHandler(h)
                try:
                    h.close()
                except Exception:
                    pass

    level = logging.DEBUG if (os.getenv("TATSCH_DEBUG") or os.getenv("TATSCH_PROFILE")) else logging.INFO
    root.setLevel(level)

    file_handler = RotatingFileHandler(
        log_path,
        maxBytes=5 * 1024 * 1024,
        backupCount=3,
        encoding="utf-8",
    )
    file_handler.setFormatter(
        logging.Formatter("%(asctime)s | %(levelname)-7s | %(threadName)s | %(name)s | %(message)s")
    )
    file_handler.addFilter(PhiRedactionFilter())
    setattr(file_handler, "_tatsch_managed", True)
    root.addHandler(file_handler)

    if install_thread_hook:
        def _thread_excepthook(args: threading.ExceptHookArgs) -> None:
            t_name = args.thread.name if args.thread else "unknown"
            exc_val = args.exc_value if args.exc_value is not None else args.exc_type()
            logging.getLogger("threads").critical(
                "Exceção não tratada na thread %s",
                t_name,
                exc_info=(args.exc_type, exc_val, args.exc_traceback),
            )

        threading.excepthook = _thread_excepthook

    _LOGGING_CONFIGURED = True
    _CURRENT_LOG_PATH = log_path
    logging.getLogger("bootstrap").info(
        "TatschViewer %s inicializado (Python %s)", app_version, sys.version.split()[0]
    )
    return log_path


def get_log_path() -> Optional[str]:
    return _CURRENT_LOG_PATH
