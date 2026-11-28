# -*- coding: utf-8 -*-
"""
Formatadores puros para o HUD clínico padronizado nos 4 cantos do viewport (estilo OHIF):
- Topo-Esquerdo: Identificação (não-anonimizada), instituição, data/hora.
- Topo-Direito: Modalidade, descrição da série, espessura de corte / modo MIP.
- Inferior-Esquerdo: Im X/N, Loc (mm), W/L e valor sob cursor em HU (CT) ou SI (MR).
- Inferior-Direito: Indicador de Sincronização (🔗 SYNC), modo do mouse e Zoom.
"""
from __future__ import annotations

from typing import Any, Dict, Optional


def formatar_texto_hud(prop_dicom: Dict[str, Any]) -> str:
    """Formata o canto Superior-Esquerdo (metadados do paciente e aquisição)."""
    linhas = []

    nome = str(prop_dicom.get("Nome", "") or "").strip()
    nomes_ignorados = ["", "ANONIMO", "PACIENTE ANONIMIZADO", "DESCONHECIDO", "N/A"]
    if nome.upper() not in nomes_ignorados:
        linhas.append(f"Paciente: {nome}")

    inst = str(prop_dicom.get("Inst", "") or "").strip()
    inst_ignoradas = ["", "ANONIMA", "INSTITUICAO ANONIMA", "HOSPITAL DE NEUROIMAGEM", "N/A"]
    if inst.upper() not in inst_ignoradas:
        linhas.append(f"Inst: {inst}")

    data = str(prop_dicom.get("Data", "") or "").strip()
    if len(data) == 8 and data.isdigit():
        data = f"{data[6:8]}/{data[4:6]}/{data[0:4]}"

    hora = str(prop_dicom.get("Hora", "") or "").strip()
    hora_limpa = hora.split(".")[0] if "." in hora else hora
    if len(hora_limpa) >= 4:
        hora = f"{hora_limpa[0:2]}:{hora_limpa[2:4]}"

    linha_data_hora = ""
    datas_ignoradas = ["", "N/A", "01/01/2000", "01/01/1900", "20000101", "19000101"]

    if data and data not in datas_ignoradas:
        linha_data_hora += f"Data: {data}"

    if hora and hora not in ["", "N/A"]:
        separador = "  " if linha_data_hora else ""
        linha_data_hora += f"{separador}{hora}"

    if linha_data_hora.strip():
        linhas.append(linha_data_hora.strip())

    return "\n".join(linhas)


def formatar_hud_topo_direito(
    prop_dicom: Optional[Dict[str, Any]],
    modo_projecao: str = "Normal",
    espessura_mm: float = 0.0,
) -> str:
    """Formata o canto Superior-Direito (modalidade, descrição da série e espessura/slab)."""
    prop = prop_dicom or {}
    linhas = []

    mod = str(prop.get("Modality", "") or "").strip().upper()
    desc = str(prop.get("Description", "") or prop.get("SeriesDescription", "") or "").strip()
    if len(desc) > 34:
        desc = desc[:31] + "..."

    if mod and desc:
        linhas.append(f"{mod} · {desc}")
    elif desc:
        linhas.append(desc)
    elif mod:
        linhas.append(mod)

    if modo_projecao and modo_projecao != "Normal" and espessura_mm > 0:
        linhas.append(f"{modo_projecao} Slab: {espessura_mm:.1f} mm")
    else:
        thick = str(prop.get("SliceThickness", "") or "").strip()
        if thick:
            linhas.append(f"Thick: {thick} mm")

    return "\n".join(linhas)


def formatar_hud_inferior_esquerdo(
    indice_fatia: int,
    total_fatias: int,
    loc_mm: float,
    ww: float,
    wl: float,
    cursor_valor: Optional[float] = None,
    modalidade: str = "CT",
) -> str:
    """Formata o canto Inferior-Esquerdo (Im X/N, Loc mm, W/L e HU/SI sob o cursor)."""
    unidade = "SI" if str(modalidade or "").strip().upper() == "MR" else "HU"
    linha_im = f"Im {indice_fatia}/{max(1, total_fatias)}  Loc: {loc_mm:.1f} mm"
    linha_wl = f"W: {int(round(ww))}  L: {int(round(wl))}"
    if cursor_valor is not None:
        linha_wl += f"  |  {int(round(cursor_valor))} {unidade}"
    return f"{linha_im}\n{linha_wl}"


def formatar_hud_inferior_direito(
    zoom_fator: float,
    sync_ativo: bool = False,
    modo_esquerdo: str = "W",
) -> str:
    """Formata o canto Inferior-Direito (indicador SYNC 🔗, ferramenta esquerda e Zoom)."""
    linhas = []
    if sync_ativo:
        linhas.append("🔗 SYNC")
    if modo_esquerdo == "Z":
        linhas.append("[ZOOM]")
    elif modo_esquerdo == "P":
        linhas.append("[PAN]")
    linhas.append(f"Zoom: {max(0.05, zoom_fator):.2f}x")
    return "\n".join(linhas)
