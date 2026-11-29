# -*- coding: utf-8 -*-
"""
Catálogo neuroanatômico e vascular educativo (espaço estereotáxico MNI152) voltado para
residentes de Medicina de Emergência, Neurologia e Radiologia.

Camadas incluídas:
- `neuro_penfield`: Estruturas nobres + mapeamento somatotópico do Homúnculo de Penfield
  em M1 (giro pré-central) e Cápsula Interna, Núcleos da Base, S1, V1, A1, Tálamo,
  Tronco Encefálico (mesencéfalo, ponte, bulbo) e Cerebelo.
- `aspects`: 10 regiões clássicas do escore ASPECTS (C, L, IC, I, M1–M6) no AVC agudo.
- `arterial`: Territórios arteriais do encéfalo (ACA, ACM cortical/profunda, ACP,
  Coroideia Anterior, Basilar/Pontinas, SCA, AICA, PICA e zonas Watershed).
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Dict, List, Optional, Tuple

from core.atlas_catalog_deficits import TYPICAL_DEFICITS

LAYER_NEURO_PENFIELD: str = "neuro_penfield"
LAYER_ASPECTS: str = "aspects"
LAYER_ARTERIAL: str = "arterial"

DISPLAY_MODE_FILLED: str = "filled"
DISPLAY_MODE_CONTOUR: str = "contour"


@dataclass(frozen=True)
class AtlasLayerMeta:
    id: str
    title: str
    short_title: str
    subtitle: str


@dataclass(frozen=True)
class AtlasStructureInfo:
    layer_id: str
    label_id: int
    code: str
    name: str
    subdivision: str
    primary_function: str
    arterial_supply: str
    emergency_note: str
    color_rgb: Tuple[int, int, int]
    mni_centroid_mm: Tuple[float, float, float]
    penfield_zone: str = ""
    bilateral: bool = True
    typical_deficit: str = ""


ATLAS_LAYERS: Tuple[AtlasLayerMeta, ...] = (
    AtlasLayerMeta(
        id=LAYER_NEURO_PENFIELD,
        title="Estruturas Nobres + Penfield",
        short_title="Anatomia + Penfield",
        subtitle="M1 e Cápsula Interna (Homúnculo), Núcleos da Base, S1/V1/A1, Tálamo, Tronco e Cerebelo",
    ),
    AtlasLayerMeta(
        id=LAYER_ASPECTS,
        title="Modo Destaque ASPECTS",
        short_title="ASPECTS (AVC)",
        subtitle="10 regiões da ACM para quantificação de hipodensidade precoce (escore 10 -> 0)",
    ),
    AtlasLayerMeta(
        id=LAYER_ARTERIAL,
        title="Territórios Arteriais",
        short_title="Territórios Arteriais",
        subtitle="ACA, ACM (cortical/lenticuloestriadas), ACP, Vertebrobasilar (PICA/AICA/SCA) e Watershed",
    ),
)

_S = AtlasStructureInfo

_NEURO_PENFIELD_ITEMS: Tuple[AtlasStructureInfo, ...] = (
    _S(
        LAYER_NEURO_PENFIELD, 1, "M1-MI", "Área Motora Primária (M1)",
        "Lóbulo paracentral / terço medial do giro pré-central",
        "Controle motor voluntário contralateral do membro inferior (quadril, perna, pé) e tronco.",
        "Artéria Cerebral Anterior (ACA — ramos calosomarginais e pericalosos).",
        "Fraqueza predominante crural contralateral (perna > braço) sugere AVC de ACA; pode cursar com incontinência urinária e abulia.",
        (239, 68, 68), (-8.0, -24.0, 62.0), penfield_zone="Homúnculo de Penfield: Membro Inferior e Tronco",
    ),
    _S(
        LAYER_NEURO_PENFIELD, 2, "M1-MS", "Área Motora Primária (M1)",
        "Convexidade dorsolateral do giro pré-central ('hand knob' / ômega)",
        "Motricidade fina voluntária contralateral do membro superior, punho e mão.",
        "Artéria Cerebral Média (ACM — divisão superior / ramos pré-centrais).",
        "Hemiparesia braquiofacial contralateral ou monoparesia de mão aguda ('pseudo-ulnar/radial' cortical) em AVC de ACM superior.",
        (249, 115, 22), (-34.0, -20.0, 56.0), penfield_zone="Homúnculo de Penfield: Membro Superior e Mão",
    ),
    _S(
        LAYER_NEURO_PENFIELD, 3, "M1-FACE", "Área Motora Primária (M1)",
        "Terço inferior do giro pré-central / opérculo frontal",
        "Controle motor contralateral da mímica facial inferior, mandíbula, língua, laringe e deglutição.",
        "Artéria Cerebral Média (ACM — divisão superior / ramo opercular).",
        "Paresia facial central contralateral (poupa a testa), disartria e disfagia; no hemisfério dominante associa-se à afasia de Broca.",
        (234, 179, 8), (-54.0, -4.0, 28.0), penfield_zone="Homúnculo de Penfield: Face, Língua e Orofaringe",
    ),
    _S(
        LAYER_NEURO_PENFIELD, 4, "CI-ANT", "Cápsula Interna — Braço Anterior",
        "Entre a cabeça do caudado e o núcleo lentiforme",
        "Fibras frontopontinas e radiação talâmica anterior (conexões pré-frontais, planejamento motor e atenção).",
        "Artéria Recorrente de Heubner (ramo da ACA) e ramos lenticuloestriados mediais da ACM.",
        "Infarto lacunar ou de Heubner pode causar disartria, apatia/abulia e paresia facial/braquial discreta.",
        (56, 189, 248), (-20.0, 12.0, 4.0), penfield_zone="Fibras Frontopontinas e Talamocorticais Anteriores",
    ),
    _S(
        LAYER_NEURO_PENFIELD, 5, "CI-JOELHO", "Cápsula Interna — Joelho",
        "Vértice entre braço anterior e posterior da cápsula interna",
        "Trato corticonuclear (corticobulbar): inervação motora dos núcleos cranianos para face, língua, palato e faringe.",
        "Artérias lenticuloestriadas da ACM, perfurantes diretas da ACI e Artéria Coroideia Anterior.",
        "Lacuna no joelho gera síndrome disartria–mão desajeitada, paralisia facial central súbita e disfagia aguda.",
        (14, 165, 233), (-15.0, 0.0, 6.0), penfield_zone="Homúnculo de Penfield: Face e Trato Corticobulbar",
    ),
    _S(
        LAYER_NEURO_PENFIELD, 6, "CI-POST-MS", "Cápsula Interna — Braço Posterior (Anterior)",
        "Porção anterior do braço posterior (entre tálamo e lentiforme)",
        "Trato corticoespinal condensado para o membro superior contralateral.",
        "Artérias lenticuloestriadas laterais (ACM) e Artéria Coroideia Anterior (porção inferior).",
        "Pequeno infarto lacunar produz hemiparesia motora pura grave e proporcionada (NIHSS alto apesar de lesão pequena).",
        (59, 130, 246), (-20.0, -9.0, 8.0), penfield_zone="Homúnculo de Penfield: Membro Superior (Trato Corticoespinal)",
    ),
    _S(
        LAYER_NEURO_PENFIELD, 7, "CI-POST-MI", "Cápsula Interna — Braço Posterior (Posterior)",
        "Porção posterior do braço posterior + fibras talamocorticais",
        "Trato corticoespinal para o membro inferior contralateral e fibras sensitivas ascendentes.",
        "Artéria Coroideia Anterior (AChA) e artérias lenticuloestriadas laterais (ACM).",
        "Oclusão da AChA gera tríade clássica: hemiparesia contralateral (incl. MI), hemi-hipoestesia e hemianopsia homônima.",
        (99, 102, 241), (-23.0, -19.0, 8.0), penfield_zone="Homúnculo de Penfield: Membro Inferior e Radiação Sensitiva",
    ),
    _S(
        LAYER_NEURO_PENFIELD, 8, "CAUD", "Núcleo Caudado",
        "Núcleos da Base — cabeça e corpo periventriculares",
        "Circuito córtico-estriado-tálamo-cortical: planejamento motor, funções executivas e comportamento.",
        "Artéria Recorrente de Heubner (ACA) e ramos lenticuloestriados mediais (ACM).",
        "Apagamento da cabeça do caudado é sinal precoce de AVC (região C do ASPECTS) e associa-se a confusão/abulia.",
        (16, 185, 129), (-13.0, 12.0, 10.0),
    ),
    _S(
        LAYER_NEURO_PENFIELD, 9, "PUT", "Putâmen",
        "Núcleos da Base — porção lateral do núcleo lentiforme",
        "Regulação da iniciação, amplitude e velocidade do movimento voluntário.",
        "Artérias lenticuloestriadas laterais (segmento M1 da ACM).",
        "Local mais frequente de hemorragia intraparenquimatosa hipertensiva (hematoma putaminal) e ponto L do ASPECTS.",
        (34, 197, 94), (-27.0, 0.0, 2.0),
    ),
    _S(
        LAYER_NEURO_PENFIELD, 10, "GP", "Globo Pálido",
        "Núcleos da Base — porção medial do núcleo lentiforme (GPe/GPi)",
        "Principal estação eferente inibitória (GABAérgica) dos núcleos da base para o tálamo motor.",
        "Artéria Coroideia Anterior e ramos lenticuloestriados da ACM.",
        "Vulnerável à hipóxia/intoxicação por monóxido de carbono (hipodensidade bilateral na emergência) e parte do núcleo lentiforme.",
        (132, 204, 22), (-18.0, -2.0, -2.0),
    ),
    _S(
        LAYER_NEURO_PENFIELD, 11, "S1", "Córtex Somatossensorial Primário (S1)",
        "Giro pós-central (áreas de Brodmann 3, 1 e 2)",
        "Processamento da sensibilidade tátil discriminativa, propriocepção e dor/temperatura contralateral (somatotopia paralela a M1).",
        "ACM (face e membro superior) e ACA (membro inferior na face medial).",
        "Lesão aguda causa hemi-hipoestesia contralateral, astereognosia e extinção sensitiva (avaliar no item 8 e 11 do NIHSS).",
        (168, 85, 247), (-36.0, -32.0, 54.0), penfield_zone="Somatotopia Sensitiva: MI medial · MS lateral · Face inferior",
    ),
    _S(
        LAYER_NEURO_PENFIELD, 12, "V1", "Córtex Visual Primário (V1)",
        "Margens do sulco calcarino — lobo occipital (Brodmann 17)",
        "Processamento primário do campo visual contralateral.",
        "Artéria Cerebral Posterior (ACP — artéria calcarina; polo macular com colateralização da ACM).",
        "Infarto de ACP causa hemianopsia homônima contralateral súbita (frequentemente poupando a visão macular central).",
        (217, 70, 239), (-10.0, -84.0, 4.0),
    ),
    _S(
        LAYER_NEURO_PENFIELD, 13, "A1", "Córtex Auditivo Primário (A1)",
        "Giro temporal transverso de Heschl (Brodmann 41/42)",
        "Análise tonotópica primária dos estímulos auditivos bilaterais (predomínio contralateral).",
        "Artéria Cerebral Média (ACM — divisão inferior / ramos temporais).",
        "Lesão unilateral raramente causa surdez (projeção bilateral); proximidade com área de Wernicke no hemisfério esquerdo (afasia fluente).",
        (236, 72, 153), (-48.0, -22.0, 10.0),
    ),
    _S(
        LAYER_NEURO_PENFIELD, 14, "TAL", "Tálamo",
        "Diencéfalo — estação relé sensitiva e límbico-motora",
        "Integração e retransmissão de todas as vias sensitivas (exceto olfato), alerta cortical e circuitos motores.",
        "Artéria Cerebral Posterior (talamoperfurantes, talamogeniculadas e coroideias posteriores) e artéria comunicante posterior.",
        "AVC talâmico causa perda sensitiva pura contralateral (Síndrome de Dejerine-Roussy); hemorragia talâmica pode invadir ventrículos (hidrocefalia aguda).",
        (20, 184, 166), (-12.0, -18.0, 8.0),
    ),
    _S(
        LAYER_NEURO_PENFIELD, 15, "MESENC", "Mesencéfalo",
        "Tronco Encefálico superior (pedúnculos, tegmento e teto)",
        "Tratos corticoespinais, núcleos do III e IV nervos cranianos, substância negra e sistema reticular ativador ascendente.",
        "Artéria Basilar (topo da basilar), segmento P1 da ACP e Artéria Cerebelar Superior (SCA).",
        "Síndrome de Weber (paralisia do III NC ipsilateral + hemiparesia contralateral) ou coma súbito na oclusão do topo da basilar.",
        (244, 63, 94), (0.0, -24.0, -12.0), bilateral=False,
    ),
    _S(
        LAYER_NEURO_PENFIELD, 16, "PONTE", "Ponte",
        "Tronco Encefálico médio (base pontina e tegmento)",
        "Vias motoras descendentes, fibras pontocerebelares, olhar conjugado horizontal (PPRF) e núcleos dos V, VI, VII e VIII nervos.",
        "Artéria Basilar (ramos paramedianos e circunferenciais curtos) e AICA (ponte lateral).",
        "Oclusão basilar é emergência neurovascular catastrófica (tetraparesia, pupilas puntiformes, coma ou síndrome do encarceramento).",
        (225, 29, 72), (0.0, -24.0, -30.0), bilateral=False,
    ),
    _S(
        LAYER_NEURO_PENFIELD, 17, "BULBO", "Bulbo (Medula Oblonga)",
        "Tronco Encefálico inferior",
        "Centros cardiorrespiratórios vitais, decussação das pirâmides, trato espinotalâmico e núcleos IX, X, XI e XII (deglutição/via aérea).",
        "Artérias Vertebrais (ramos paramedianos / espinhal anterior) e PICA (bulbo dorsolateral).",
        "Síndrome de Wallenberg (PICA): vertigem, disfagia, rouquidão, Horner ipsilateral, ataxia e perda termoalgésica cruzada. Atenção à proteção de via aérea!",
        (190, 18, 60), (0.0, -34.0, -50.0), bilateral=False,
    ),
    _S(
        LAYER_NEURO_PENFIELD, 18, "CEREB", "Cerebelo",
        "Fossa posterior — hemisférios cerebelares e vérmis",
        "Coordenação motora fina, equilíbrio axial, postura, tônus e calibração dos movimentos oculares.",
        "SCA (face superior), AICA (face anterolateral) e PICA (face posteroinferior).",
        "AVC isquêmico extenso ou hematoma cerebelar pode evoluir com edema maligno de fossa posterior, compressão do IV ventrículo e herniação (indicação neurocirúrgica!).",
        (6, 182, 212), (-28.0, -62.0, -34.0),
    ),
)

_ASPECTS_ITEMS: Tuple[AtlasStructureInfo, ...] = (
    _S(LAYER_ASPECTS, 1, "C", "ASPECTS — C (Caudado)", "Nível Ganglionar · Subcortical (-1 pt)",
       "Cabeça do núcleo caudado (planejamento motor e cognição).",
       "Artéria Recorrente de Heubner (ACA) e ramos lenticuloestriados mediais (ACM).",
       "Subtraia 1 ponto do escore ASPECTS (de 10) se houver hipodensidade ou perda da nitidez da cabeça do caudado.",
       (16, 185, 129), (-13.0, 12.0, 8.0)),
    _S(LAYER_ASPECTS, 2, "L", "ASPECTS — L (Lentiforme)", "Nível Ganglionar · Subcortical (-1 pt)",
       "Putâmen e globo pálido (controle motor extrapiramidal).",
       "Artérias lenticuloestriadas laterais (segmento M1 da ACM).",
       "O obscurecimento do núcleo lentiforme é um dos sinais mais precoces de oclusão proximal de M1 na TC sem contraste.",
       (34, 197, 94), (-25.0, 0.0, 4.0)),
    _S(LAYER_ASPECTS, 3, "IC", "ASPECTS — IC (Cápsula Interna)", "Nível Ganglionar · Subcortical (-1 pt)",
       "Tratos corticoespinal e corticonuclear (especialmente joelho e braço posterior).",
       "Artérias lenticuloestriadas (ACM) e Artéria Coroideia Anterior.",
       "Envolvimento da cápsula interna reduz significativamente a chance de recuperação motora independente sem reperfusão.",
       (59, 130, 246), (-19.0, -8.0, 8.0)),
    _S(LAYER_ASPECTS, 4, "I", "ASPECTS — I (Fita Insular)", "Nível Ganglionar · Cortical (-1 pt)",
       "Córtex insular (integração autonômica, dor, gustação e fala).",
       "Ramos insulares da ACM (segmento M2).",
       "O 'sinal da fita insular' (perda da diferenciação córtico-subcortical na ínsula) é marcador altamente sensível de isquemia hiperaguda de ACM.",
       (245, 158, 11), (-37.0, 4.0, 4.0)),
    _S(LAYER_ASPECTS, 5, "M1", "ASPECTS — M1 (Córtex Anterior da ACM)", "Nível Ganglionar · Cortical (-1 pt)",
       "Córtex opercular frontal anterior (no hemisfério dominante inclui área de Broca).",
       "Divisão superior da Artéria Cerebral Média (ACM).",
       "Avaliado no plano dos núcleos da base, anterior à extremidade anterior da ínsula. Perda da interface substância cinzenta-branca = -1 ponto.",
       (239, 68, 68), (-40.0, 40.0, 0.0)),
    _S(LAYER_ASPECTS, 6, "M2", "ASPECTS — M2 (Córtex Lateral à Ínsula)", "Nível Ganglionar · Cortical (-1 pt)",
       "Córtex temporal lateral e opercular adjacente à fissura silviana.",
       "Divisões superior/inferior da Artéria Cerebral Média (ACM).",
       "Avaliado no nível ganglionar, imediatamente lateral à fita insular. Frequente em oclusões de ramo M2.",
       (249, 115, 22), (-54.0, -2.0, 6.0)),
    _S(LAYER_ASPECTS, 7, "M3", "ASPECTS — M3 (Córtex Posterior da ACM)", "Nível Ganglionar · Cortical (-1 pt)",
       "Córtex temporal posterior (no hemisfério dominante inclui área de Wernicke).",
       "Divisão inferior da Artéria Cerebral Média (ACM).",
       "Avaliado no nível ganglionar, posterior à margem posterior da ínsula. Atenção para não confundir com território da ACP mais medial.",
       (234, 179, 8), (-50.0, -40.0, 6.0)),
    _S(LAYER_ASPECTS, 8, "M4", "ASPECTS — M4 (ACM Anterior Superior)", "Nível Supraganglionar · Cortical (-1 pt)",
       "Córtex frontal dorsolateral imediatamente superior a M1 (planejamento motor/olhar conjugado).",
       "Divisão superior da Artéria Cerebral Média (ACM).",
       "Avaliado nos cortes acima do teto dos núcleos da base (nível da coroa radiada), correspondendo ao terço anterior da ACM.",
       (168, 85, 247), (-38.0, 30.0, 32.0)),
    _S(LAYER_ASPECTS, 9, "M5", "ASPECTS — M5 (ACM Lateral Superior)", "Nível Supraganglionar · Cortical (-1 pt)",
       "Córtex frontoparietal lateral incluindo M1/S1 (mão, braço e face).",
       "Divisão superior da Artéria Cerebral Média (ACM).",
       "Avaliado acima dos núcleos da base, imediatamente acima de M2. Escore ASPECTS >= 6 tradicionalmente favorece trombectomia; grandes cores também avaliados por diretrizes atuais.",
       (217, 70, 239), (-54.0, -2.0, 36.0)),
    _S(LAYER_ASPECTS, 10, "M6", "ASPECTS — M6 (ACM Posterior Superior)", "Nível Supraganglionar · Cortical (-1 pt)",
       "Córtex parietal posterior / giro angular e supramarginal (atenção espacial e praxia).",
       "Divisão inferior/posterior da Artéria Cerebral Média (ACM).",
       "Avaliado no nível supraganglionar, acima de M3. Lesão à direita gera negligência hemiespacial contralateral; à esquerda, síndrome de Gerstmann/afasia.",
       (236, 72, 153), (-48.0, -46.0, 36.0)),
)

_ARTERIAL_ITEMS: Tuple[AtlasStructureInfo, ...] = (
    _S(LAYER_ARTERIAL, 1, "ACA", "Território da Artéria Cerebral Anterior (ACA)",
       "Circulação Anterior · Face medial frontoparietal",
       "Motricidade e sensibilidade do membro inferior contralateral, corpo caloso anterior, giro do cíngulo e iniciativa motora.",
       "Artéria Cerebral Anterior (segmentos A1–A5, artéria pericalosa e calosomarginal).",
       "Déficit motor/sensitivo crural contralateral (perna > braço), abulia, mutismo acinético (se bilateral) e incontinência urinária.",
       (59, 130, 246), (-8.0, 10.0, 44.0)),
    _S(LAYER_ARTERIAL, 2, "ACM-CORT", "Território da Artéria Cerebral Média (ACM — Cortical)",
       "Circulação Anterior · Ramos corticais (M2–M4)",
       "Motricidade e sensibilidade braquiofacial, linguagem (Broca/Wernicke no hemisfério dominante), atenção espacial e campos oculares frontais.",
       "Artéria Cerebral Média — divisões superior e inferior (M2/M3/M4).",
       "Território mais comum de AVC isquêmico! Hemiparesia braquiofacial contralateral, desvio oconjugado do olhar para o lado da lesão e afasia ou negligência.",
       (239, 68, 68), (-48.0, -4.0, 24.0)),
    _S(LAYER_ARTERIAL, 3, "ACM-LENT", "Território da ACM — Artérias Lenticuloestriadas",
       "Circulação Anterior · Ramos perfurantes profundos (M1)",
       "Irrigação do putâmen, cabeça do caudado e parte superior da cápsula interna (via piramidal condensada).",
       "Artérias lenticuloestriadas mediais e laterais (emergem do segmento M1 da ACM).",
       "Oclusão de M1 proximal antes das lenticuloestriadas causa infarto estriatocapsular + hemiparesia grave; também sede clássica de AVC lacunar e hemorragia hipertensiva.",
       (249, 115, 22), (-22.0, 2.0, 6.0)),
    _S(LAYER_ARTERIAL, 4, "ACP", "Território da Artéria Cerebral Posterior (ACP)",
       "Circulação Posterior · Lobo occipital, temporal medial e tálamo",
       "Visão cortical (V1), memória (hipocampo/temporal medial) e relé sensitivo talâmico.",
       "Artéria Cerebral Posterior (segmentos P1–P4, ramos talamoperfurantes, talamogeniculados e calcarinos).",
       "Hemianopsia homônima contralateral súbita, alexia sem agrafia (se esplênio esquerdo), déficit sensitivo talâmico ou confusão aguda.",
       (16, 185, 129), (-14.0, -72.0, 6.0)),
    _S(LAYER_ARTERIAL, 5, "AChA", "Território da Artéria Coroideia Anterior (AChA)",
       "Circulação Anterior · Porção inferior do braço posterior da cápsula interna",
       "Condução piramidal (braço posterior da cápsula interna), trato óptico e globo pálido medial.",
       "Artéria Coroideia Anterior (ramo direto da Artéria Carótida Interna supraclinoidea).",
       "Síndrome clássica: hemiparesia contralateral + hemi-hipoestesia + hemianopsia homônima sem afasia/negligência cortical proeminente.",
       (234, 179, 8), (-26.0, -26.0, -14.0)),
    _S(LAYER_ARTERIAL, 6, "VB-BAS", "Circulação Vertebrobasilar (Basilar / Pontinas)",
       "Circulação Posterior · Mesencéfalo e Ponte",
       "Consciência (SRAA), vias motoras bilaterais, motricidade ocular e nervos cranianos III–VIII.",
       "Artéria Basilar (ramos paramedianos, circunferenciais curtos e topo da basilar).",
       "Emergência neurológica de altíssima mortalidade: coma flutuante, tetraparesia, sinais cruzados e oftalmoparesia — pensar em Angio-TC imediata!",
       (225, 29, 72), (0.0, -24.0, -24.0), bilateral=False),
    _S(LAYER_ARTERIAL, 7, "SCA", "Território da Artéria Cerebelar Superior (SCA)",
       "Circulação Posterior · Face superior do cerebelo",
       "Coordenação apendicular e axial cerebelar e pedúnculo cerebelar superior.",
       "Artéria Cerebelar Superior (ramo distal da Artéria Basilar).",
       "Ataxia cerebelar ipsilateral proeminente, disartria escandida e tontura; menor frequência de síndrome bulbar do que PICA.",
       (6, 182, 212), (-22.0, -56.0, -18.0)),
    _S(LAYER_ARTERIAL, 8, "AICA", "Território da Artéria Cerebelar Anteroinferior (AICA)",
       "Circulação Posterior · Pedúnculo cerebelar médio e ponte lateral",
       "Audição/equilíbrio (artéria labiríntica), mímica facial ipsilateral e sensibilidade facial.",
       "Artéria Cerebelar Anteroinferior (ramo do terço inferior da Artéria Basilar).",
       "Vertigem aguda + perda auditiva ipsilateral súbita + paralisia facial periférica + ataxia ('Wallenberg com surdez e VII NC').",
       (14, 165, 233), (-34.0, -46.0, -40.0)),
    _S(LAYER_ARTERIAL, 9, "PICA", "Território da Artéria Cerebelar Posteroinferior (PICA)",
       "Circulação Posterior · Cerebelo posteroinferior e bulbo dorsolateral",
       "Equilíbrio, coordenação cerebelar inferior e núcleos bulbares da deglutição/vias simpáticas.",
       "Artéria Cerebelar Posteroinferior (ramo da Artéria Vertebral intracraniana).",
       "Vertigem intensa (HINTS central!), ataxia de marcha, Síndrome de Wallenberg (disfagia/Horner) e risco de edema cerebelar compressivo.",
       (139, 92, 246), (-20.0, -62.0, -44.0)),
    _S(LAYER_ARTERIAL, 10, "WS", "Zona Limítrofe (Watershed ACA–ACM / ACM–ACP)",
       "Fronteira Hemodinâmica Cortical e Subcortical",
       "Zonas terminais de transição entre os grandes territórios corticais e centro semioval profundo.",
       "Fronteira distal entre ACA–ACM (anterior/superior) e ACM–ACP (posterior).",
       "Infarto em 'colar de contas' ou faixa parasagital sugere hipoperfusão sistêmica (choque/PCR) ou estenose crítica da artéria carótida interna ipsilateral!",
       (251, 146, 60), (-24.0, -22.0, 34.0)),
)

def _anexar_deficits(items: Tuple[AtlasStructureInfo, ...]) -> Tuple[AtlasStructureInfo, ...]:
    return tuple(
        replace(item, typical_deficit=TYPICAL_DEFICITS.get((item.layer_id, item.code), item.typical_deficit))
        for item in items
    )


_NEURO_PENFIELD_ITEMS = _anexar_deficits(_NEURO_PENFIELD_ITEMS)
_ASPECTS_ITEMS = _anexar_deficits(_ASPECTS_ITEMS)
_ARTERIAL_ITEMS = _anexar_deficits(_ARTERIAL_ITEMS)

CATALOG_BY_LAYER: Dict[str, Dict[int, AtlasStructureInfo]] = {
    LAYER_NEURO_PENFIELD: {item.label_id: item for item in _NEURO_PENFIELD_ITEMS},
    LAYER_ASPECTS: {item.label_id: item for item in _ASPECTS_ITEMS},
    LAYER_ARTERIAL: {item.label_id: item for item in _ARTERIAL_ITEMS},
}


def list_atlas_layers() -> Tuple[AtlasLayerMeta, ...]:
    return ATLAS_LAYERS


def get_layer_meta(layer_id: str) -> AtlasLayerMeta:
    for layer in ATLAS_LAYERS:
        if layer.id == layer_id:
            return layer
    return ATLAS_LAYERS[0]


def get_layer_catalog(layer_id: str) -> Dict[int, AtlasStructureInfo]:
    return CATALOG_BY_LAYER.get(layer_id, CATALOG_BY_LAYER[LAYER_NEURO_PENFIELD])


def get_structure_info(layer_id: str, label_id: int) -> Optional[AtlasStructureInfo]:
    return get_layer_catalog(layer_id).get(int(label_id))


def list_layer_structures(layer_id: str) -> List[AtlasStructureInfo]:
    cat = get_layer_catalog(layer_id)
    return [cat[k] for k in sorted(cat.keys())]


def color_lut_for_layer(layer_id: str) -> Dict[int, Tuple[int, int, int]]:
    return {k: v.color_rgb for k, v in get_layer_catalog(layer_id).items()}
