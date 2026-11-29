# -*- coding: utf-8 -*-
"""
Catálogo de déficits e síndromes clínicas típicas por estrutura/território do Atlas Educativo.
Separado de `core/atlas_catalog.py` para manter modularidade abaixo do teto de 450 linhas.
"""
from __future__ import annotations

from typing import Dict, Tuple

TYPICAL_DEFICITS: Dict[Tuple[str, str], str] = {
    # Estruturas Nobres + Homúnculo de Penfield
    ("neuro_penfield", "M1-MI"): "Hemiparesia crural contralateral (perna > braço), reflexos exaltados e sinal de Babinski; pode cursar com abulia/incontinência se bilateral.",
    ("neuro_penfield", "M1-MS"): "Hemiparesia braquiofacial contralateral ou monoparesia distal aguda da mão contralateral (padrão cortical).",
    ("neuro_penfield", "M1-FACE"): "Paresia facial central contralateral (poupa fronte), disartria, disfagia e afasia motora (Broca) se hemisfério dominante.",
    ("neuro_penfield", "CI-ANT"): "Apatia, abulia, disfunção executiva e paresia facial/braquial discreta contralateral (síndrome fronto-subcortical).",
    ("neuro_penfield", "CI-JOELHO"): "Síndrome disartria–mão desajeitada, paralisia facial central contralateral súbita e disfagia por lesão corticonuclear.",
    ("neuro_penfield", "CI-POST-MS"): "Hemiparesia motora pura contralateral proporcionada (lacunar clássica) sem déficit sensitivo ou cortical.",
    ("neuro_penfield", "CI-POST-MI"): "Hemiparesia motora pura contralateral grave; em lesão extensa posterior soma hemi-hipoestesia e hemianopsia (AChA).",
    ("neuro_penfield", "CAUD"): "Abulia, lentificação psicomotora, confusão aguda e hemicoreia/hemibalismo contralateral ocasional.",
    ("neuro_penfield", "PUT"): "Hemiparesia contralateral aguda (em hematomas com compressão da cápsula interna) e distonia/rigidez contralateral tardia.",
    ("neuro_penfield", "GP"): "Bradicinesia, rigidez axial/apendicular e distonia (especialmente em lesão bilateral pós-hipóxica/CO).",
    ("neuro_penfield", "S1"): "Hemi-hipoestesia tátil/proprioceptiva contralateral, astereognosia e extinção sensitiva cortical.",
    ("neuro_penfield", "V1"): "Hemianopsia homônima contralateral súbita (frequentemente poupando a visão macular central).",
    ("neuro_penfield", "A1"): "Hipoacusia sutil bilateral/agnosia auditiva; quando adjacente à área de Wernicke esquerda, afasia fluente com parafasias.",
    ("neuro_penfield", "TAL"): "Síndrome sensitiva pura contralateral (Dejerine-Roussy: hemi-hipoestesia + dor talâmica tardia) e rebaixamento do alerta.",
    ("neuro_penfield", "MESENC"): "Síndrome de Weber (paralisia do III NC ipsilateral + hemiparesia contralateral) ou coma/paralisia do olhar vertical (Parinaud).",
    ("neuro_penfield", "PONTE"): "Tetraparesia ou hemiparesia alterna (VI/VII NC ipsilateral + via piramidal contralateral), miose puntiforme e síndrome do encarceramento.",
    ("neuro_penfield", "BULBO"): "Síndrome de Wallenberg (vertigem, disfagia, rouquidão, Horner ipsilateral, ataxia e perda termoalgésica cruzada).",
    ("neuro_penfield", "CEREB"): "Ataxia apendicular/axial ipsilateral, dismetria, disdiadococinesia, nistagmo e risco de hidrocefalia obstrutiva por edema.",
    # 10 Regiões do ASPECTS
    ("aspects", "C"): "Abulia, confusão aguda e discreta paresia braquiofacial quando associado a acometimento da cápsula anterior.",
    ("aspects", "L"): "Hemiparesia contralateral por proximidade às fibras piramidais e disartria; marca isquemia proximal de M1.",
    ("aspects", "IC"): "Hemiparesia motora pura contralateral grave e proporcionada (comprometimento direto do trato corticoespinal).",
    ("aspects", "I"): "Disautonomia/arritmias ictais, disfagia e distúrbio da fala (apraxia/afasia); sinal precoce altamente sensível na ACM.",
    ("aspects", "M1"): "Afasia de Broca (hemisfério esquerdo) ou impersistência motora/negligência leve (direito) + paresia facial central.",
    ("aspects", "M2"): "Hemiparesia/hipoestesia faciobraquial contralateral + afasia motora/mista (esq.) ou heminegligência espacial (dir.).",
    ("aspects", "M3"): "Afasia fluente de Wernicke (hemisfério esquerdo) ou heminegligência/desorientação espacial (hemisfério direito) + quadrantanopsia.",
    ("aspects", "M4"): "Fraqueza braquiofacial contralateral, desvio conjugado do olhar para o lado da lesão e apraxia frontal.",
    ("aspects", "M5"): "Hemiparesia e hemi-hipoestesia faciobraquial contralateral predominante (acometimento direto de M1/S1 da convexidade).",
    ("aspects", "M6"): "Negligência hemiespacial esquerda e anosognosia (hemisfério direito) ou síndrome de Gerstmann/afasia de condução (esquerdo).",
    # Territórios Arteriais
    ("arterial", "ACA"): "Hemiparesia e hemi-hipoestesia crural contralateral (perna > braço), abulia, reflexos primitivos e incontinência urinária.",
    ("arterial", "ACM-CORT"): "Hemiparesia/hipoestesia faciobraquial contralateral + afasia (hemisfério dominante) ou heminegligência (não dominante) + desvio do olhar.",
    ("arterial", "ACM-LENT"): "Hemiparesia motora pura contralateral grave e proporcionada (infarto estriatocapsular ou lacunar profundo).",
    ("arterial", "ACP"): "Hemianopsia homônima contralateral súbita, alexia sem agrafia (esplênio esquerdo) e déficit sensitivo talâmico.",
    ("arterial", "AChA"): "Tríade clássica da AChA: hemiparesia contralateral + hemi-hipoestesia + hemianopsia homônima sem afasia proeminente.",
    ("arterial", "VB-BAS"): "Coma flutuante, tetraparesia/encarceramento, oftalmoparesia e sinais cruzados de tronco (emergência de altíssima gravidade).",
    ("arterial", "SCA"): "Ataxia cerebelar ipsilateral proeminente, disartria escandida, dismetria e vertigem (poupa nervos bulbares baixos).",
    ("arterial", "AICA"): "Vertigem aguda, surdez neurossensorial ipsilateral súbita, paralisia facial periférica (VII NC) e ataxia ipsilateral.",
    ("arterial", "PICA"): "Síndrome de Wallenberg (vertigem central, disfagia, rouquidão, Horner ipsilateral, ataxia e perda termoalgésica cruzada).",
    ("arterial", "WS"): "Síndrome do 'homem no barril' (fraqueza proximal bilateral de membros superiores em ACA–ACM) ou apraxia óptica (ACM–ACP).",
}
