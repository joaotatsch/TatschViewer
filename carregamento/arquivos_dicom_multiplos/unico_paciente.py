# -*- coding: utf-8 -*-
"""
Módulo para gerenciamento de arquivos DICOM de um único paciente.
"""
from __future__ import annotations

from typing import Any, Dict, List


class GerenciadorUnicoPaciente:
    """
    Dita como o sistema lidará com múltiplos arquivos DICOM pertencentes
    a um único paciente (ex: múltiplos estudos, exames ou séries do mesmo paciente).
    """

    def __init__(self) -> None:
        pass

    def organizar_estudos(self, arquivos: List[str]) -> Dict[str, Any]:
        """
        Organiza e classifica arquivos DICOM de um único paciente agrupando-os por estudos e séries.
        """
        return {}
