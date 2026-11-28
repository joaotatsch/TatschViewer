# -*- coding: utf-8 -*-
import ctypes
import os
import shutil
import stat
from typing import Any, Callable, List

DRIVE_CDROM: int = 5


def possui_indicadores_dicom(caminho_unidade: str) -> bool:
    """
    Verifica rapidamente se a raiz da unidade contém indicadores clássicos
    de mídia médica DICOM (ex: arquivo DICOMDIR ou pastas DICOM / IMAGES).
    """
    try:
        if not os.path.exists(caminho_unidade):
            return False
        marcadores = ("DICOMDIR", "DICOM", "IMAGES", "CDVIEWER", "IHE_PDI")
        for marcador in marcadores:
            if os.path.exists(os.path.join(caminho_unidade, marcador)):
                return True
        for item in os.listdir(caminho_unidade):
            if item.lower().endswith(".dcm") or item.upper() == "DICOMDIR":
                return True
    except OSError:
        return False
    return False


def detectar_unidades_opticas() -> List[str]:
    """
    Detecta unidades de CD/DVD-ROM no Windows usando a API Win32 (GetDriveTypeW == 5)
    e, complementarmente, varre unidades de D: a Z: em busca de mídias contendo DICOMDIR.
    """
    unidades_cd: List[str] = []
    unidades_dicomdir: List[str] = []

    windll = getattr(ctypes, "windll", None)
    get_drive_type = (
        getattr(windll.kernel32, "GetDriveTypeW", None)
        if windll is not None and hasattr(windll, "kernel32")
        else None
    )

    for codigo in range(ord("D"), ord("Z") + 1):
        drive = f"{chr(codigo)}:\\"
        tipo_drive = 0
        if callable(get_drive_type):
            try:
                tipo_drive = int(get_drive_type(drive))
            except Exception:
                tipo_drive = 0

        if tipo_drive == DRIVE_CDROM:
            if os.path.exists(drive):
                unidades_cd.append(drive)
        elif os.path.exists(drive) and os.path.isfile(os.path.join(drive, "DICOMDIR")):
            unidades_dicomdir.append(drive)

    for d in unidades_dicomdir:
        if d not in unidades_cd:
            unidades_cd.append(d)

    return unidades_cd


def remover_diretorio_seguro(caminho: str) -> None:
    """
    Remove recursivamente um diretório temporário, contornando atributos
    Read-Only herdados de sistemas de arquivos ópticos (ISO9660 / UDF).
    """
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
