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


def elidir_linha_hud(texto: str, max_chars: int) -> str:
    """Limita uma linha do HUD a `max_chars` caracteres com reticências para evitar colisões."""
    limpo = str(texto or "").strip()
    limite = max(8, int(max_chars))
    if len(limpo) <= limite:
        return limpo
    return limpo[: limite - 1].rstrip() + "…"


def calcular_max_chars_hud(viewport_width_px: int, font_px: float = 7.2) -> int:
    """
    Calcula o limite seguro de caracteres para que o texto do canto superior esquerdo
    nunca ultrapasse 38% da largura do viewport (evitando sobreposição com a bússola superior).
    """
    if viewport_width_px <= 0:
        return 26
    largura_max_px = float(viewport_width_px) * 0.38
    return max(12, min(42, int(largura_max_px / max(4.0, font_px))))


def formatar_texto_hud(prop_dicom: Dict[str, Any], max_chars: Optional[int] = None) -> str:
    """Formata o canto Superior-Esquerdo (metadados do paciente e aquisição) com elide opcional."""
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

    if max_chars is not None:
        linhas = [elidir_linha_hud(l, max_chars) for l in linhas]

    return "\n".join(linhas)


def formatar_texto_hud_secundario(
    prop_dicom: Optional[Dict[str, Any]],
    plano: str = "",
    max_chars: int = 24,
    modo_projecao: str = "Normal",
    espessura_mm: float = 0.0,
) -> str:
    """
    Formata o canto Superior-Esquerdo enxuto para viewports MPR secundários (Coronal/Sagital)
    da mesma série: exibe apenas plano/série/espessura (ou Slab MIP) sem repetir demografia
    nem duplicar o bloco no canto superior direito.
    """
    prop = prop_dicom or {}
    linhas = []
    mod = str(prop.get("Modality", "") or "").strip().upper()
    num = str(prop.get("Number", "") or "").strip()
    desc = str(prop.get("Description", "") or prop.get("SeriesDescription", "") or "").strip()

    cabecalho = f"{plano.upper()}" if plano else ""
    if mod:
        cabecalho = f"{cabecalho} · {mod}" if cabecalho else mod
    if num and num != "N/A":
        cabecalho = f"{cabecalho} #{num}" if cabecalho else f"#{num}"
    if cabecalho:
        linhas.append(elidir_linha_hud(cabecalho, max_chars))

    if desc:
        linhas.append(elidir_linha_hud(desc, max_chars))

    if modo_projecao and modo_projecao != "Normal" and espessura_mm > 0:
        linhas.append(elidir_linha_hud(f"{modo_projecao} Slab: {espessura_mm:.1f} mm", max_chars))
    else:
        thick = str(prop.get("SliceThickness", "") or "").strip()
        if thick:
            linhas.append(elidir_linha_hud(f"Thick: {thick} mm", max_chars))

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


def _formatar_numero_hud(valor: float, decimais: int) -> str:
    if decimais <= 0:
        return str(int(round(valor)))
    return f"{valor:.{decimais}f}"


def formatar_hud_inferior_esquerdo(
    indice_fatia: int,
    total_fatias: int,
    loc_mm: float,
    ww: float,
    wl: float,
    cursor_valor: Optional[float] = None,
    modalidade: str = "CT",
    scalar_dtype: str = "",
    sequence_type: str = "",
) -> str:
    """
    Formata o canto Inferior-Esquerdo (Im X/N, Loc mm, W/L e intensidade sob o cursor):
    - `CT`: `HU` inteiro.
    - `MR` inteiro: `SI` inteiro.
    - `MR` `float32` / `ADC`: exibe `mm²/s` (ADC) ou `SI` com 2–3 casas decimais.
    """
    mod_u = str(modalidade or "").strip().upper()
    is_mr = mod_u == "MR"
    is_float = "float" in str(scalar_dtype or "").lower() or "double" in str(scalar_dtype or "").lower()
    is_adc = str(sequence_type or "").strip().upper() == "ADC"

    if not is_mr:
        unidade = "HU"
        decimais = 0
    elif is_adc and (is_float or abs(ww) < 20.0):
        unidade = "mm²/s"
        decimais = 4 if abs(ww) < 0.05 else 3
    elif is_float:
        unidade = "SI"
        decimais = 3 if abs(ww) < 10.0 else 2
    else:
        unidade = "SI"
        decimais = 0

    linha_im = f"Im {indice_fatia}/{max(1, total_fatias)}  Loc: {loc_mm:.1f} mm"
    linha_wl = f"W: {_formatar_numero_hud(ww, decimais)}  L: {_formatar_numero_hud(wl, decimais)}"
    if cursor_valor is not None:
        linha_wl += f"  |  {_formatar_numero_hud(cursor_valor, decimais)} {unidade}"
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
