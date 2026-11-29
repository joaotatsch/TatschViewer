# 🧠 TatschViewer 2.0

[![Version: 2.0.0](https://img.shields.io/badge/Version-2.0.0-00a8ff.svg)](#)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python: 3.10+](https://img.shields.io/badge/Python-3.10+-3776AB?style=flat&logo=python&logoColor=white)](https://www.python.org/)
[![Framework: PyQt6](https://img.shields.io/badge/UI-PyQt6-41CD52?style=flat&logo=qt&logoColor=white)](https://www.qt.io/)
[![Engine: VTK](https://img.shields.io/badge/3D_Engine-VTK_9+-red.svg)](https://vtk.org/)

O **TatschViewer 2.0** é um visualizador clínico de neuroimagem e tomografia/ressonância 2D/3D de alta performance e código aberto, projetado para neurologistas, neurocirurgiões, radiologistas e instituições de saúde manipularem, reconstruírem e analisarem exames no padrão **DICOM** sem custos de licenciamento.

O projeto foi concebido e desenvolvido pelo **Dr. João Fellipe Santos Tatsch**, médico neurologista, unindo a prática clínica diária à engenharia de software de alta performance.

---

## 🚀 Destaques da Versão 2.0.0

### ⚡ Motor DICOM de Alta Velocidade & Zero-Copy
* **Leitor Binário PS3.5 (`carregamento/dicom_stream_reader.py`, `carregamento/fast_dicom_io.py`):** Varredura de cabeçalhos em 1 passagem com suporte a Explicit/Implicit VR Little Endian, sequências `SQ` de comprimento indefinido (`0xFFFFFFFF`) e `seek()` sobre blocos privados gigantes (ex.: Siemens CSA) — ~1,7 s para 3.073 arquivos clínicos.
* **Decodificação 1-Pass `readinto` In-Place + `VolumeBridge` Zero-Copy:** Carregamento a frio de séries TC `751×512×512 int16` (~375 MB) em ~0,5 s (~790 MB/s), transferência `NumPy ↔ VTK` sem cópia (`deep=False`, `< 1 ms`) e *fallback* automático para sintaxes comprimidas (JPEG / JPEG2000 / RLE) via `SimpleITK/GDCM`.
* **Priorização Foreground (`core/io_gate.py`):** Gravação de cache de sessão em disco (`Zero-PHI`), fila de thumbnails e *prefetch* preditivo pausam/cedem I/O automaticamente durante a troca ativa de séries.
* **Telemetria de Carregamento Zero-PHI (`core/load_profiler.py`):** Aba **Telemetria de Carregamento (Gargalos)** em *⋮ → Diagnóstico de Hardware & Desempenho*, com detecção automática de gargalo e cópia em 1 clique sem dados identificáveis de paciente.

### 🎛️ Janelamento Automático Inteligente (TC & RM)
* **Motor de Auto-Windowing por Cabeçalhos DICOM (`core/auto_windowing.py`):** Leitura pontual na fatia central/representativa (1 arquivo por série), suporte a `MultiValue` + `WindowCenterWidthExplanation` e validação de faixas clínicas:
  * **TC:** Localizer/Scout preservado (nunca força Cérebro `80/40`); classificação por `ConvolutionKernel` + descrição/região em Osso (`2500/500`), Pulmão (`1500/-600`), Angio-TC (`600/150`), Crânio suave (`80/40`) e Partes Moles (`400/40`), com fallback em `WindowCenter/WindowWidth` validado.
  * **RM (`processamento_imagem/windowing_mr.py`):** Classificação combinando tags físicas (`ScanningSequence`, `TR`, `TE`, `TI`, `DiffusionBValue`, `ImageType`) e descrição (`T1`, `T1+C`, `T2`, `FLAIR`, `DWI`, `ADC`, `SWI`, `TOF`), validação de `W/L` contra o histograma do foreground (`<= 250k` voxels), preservação de `float32`/`uint16`/`int32` sem truncamento (ADC / Philips `ScaleSlope`) e separação automática de sub-séries multi-`b`, multi-eco e fases dinâmicas.

### 🖱️ Navegação Configurável & Interface Clínica
* **Toolbar de Mouse em Primeira Classe (Estilo RadiAnt):** Atribuição em 1 clique por botão (Esquerdo / Meio / Direito) direto nos controles da barra superior, perfis clínicos prontos (**RadiAnt**, **OHIF**, **Horos/OsiriX**, **Notebook/Touchpad**) e persistência em JSON (`core/navigation_bindings.py`).
* **Layout Inicial 3-Up (`Ax, Sag e Cor`) com 3D Lazy OpenGL:** Abre diretamente em MPR 3-Up sem consumir VRAM/OpenGL 3D até o usuário selecionar `Ax, Sag, Cor + 3D`, `Só 3D` ou Dissecção 3D.
* **MPR, Reslice Oblíquo, Crosshair (Mira `C`), MIP/MinIP/Average e Multitelas:** Comparação lado a lado com *Drag & Drop* do **Study Browser** agrupado por estudo e sincronização anatômica em milímetros (`🔗`).

### 📐 Medições, Atlas Educativo, Dissecção 3D & Privacidade LGPD/PS3.15
* **Atlas Educativo & Territórios Arteriais (`core/atlas_catalog.py`, `core/atlas_engine.py`, `ui/atlas_sidebar.py`):** Carregado sob demanda em espaço MNI152 (zero impacto no startup) com 3 camadas interativas — **Estruturas Nobres + Homúnculo de Penfield** (M1, Cápsula Interna, Núcleos da Base, S1/V1/A1, Tálamo, Tronco Encefálico e Cerebelo), **Modo Destaque ASPECTS** (C, L, IC, I, M1–M6) e **Territórios Arteriais** (ACA, ACM cortical/lenticuloestriadas, ACP, Coroideia Anterior, Vertebrobasilar, SCA, AICA, PICA e Watershed) — com transparência ajustável, registro intracraniano automático e barra lateral direita recolhível exibindo função principal, irrigação arterial e correlação na emergência ao clicar no 2D ou 3D.
* **Régua Linear e ROI Elíptica:** Distância em mm, área em mm² e estatísticas HU/SI (média, mínimo, máximo e desvio-padrão).
* **Subtração Óssea 3D (Rápida & DSA Digital), Bounding Box e Bisturi 3D (Lasso):** Isolamento vascular e recorte volumétrico interativo com perfil adaptativo de GPU (`DEDICATED_GPU` / `INTEGRATED_GPU` / `SOFTWARE_FALLBACK`).
* **Anonimizador DICOM PS3.15 & Cache de Sessão Zero-PHI:** Remoção de PHI e tags privados em exportações, redação de logs e limpeza automática do cache temporário ao encerrar.

---

## 🏗️ Arquitetura & Qualidade

O projeto segue arquitetura em camadas com blindagem automatizada por AST em [test_architecture_boundaries.py](tests/test_architecture_boundaries.py) (fronteiras entre `core`, `carregamento`, `processamento_imagem`, `exibicao`, `navegacao`, `controladores` e `ui`, zero ciclos de importação, limite modular por arquivo/classe e sincronização estrita de `mypy.ini` e `TatschViewer.spec`).

```bash
# Verificação estática de tipos (strict)
python -m mypy

# Suíte automatizada de testes (arquitetura, DICOM, RM, auto-windowing, telemetria e UI)
python -m pytest -v
```

---

## 💻 Como Executar e Empacotar

### Pré-requisitos
* **Python 3.10+** (testado em Python 3.14 no Windows)
* Dependências principais: `PyQt6`, `vtk`, `pydicom`, `numpy`, `SimpleITK`

### Executar a partir do código-fonte
```bash
git clone https://github.com/joaotatsch/TatschViewer.git
cd TatschViewer
python -m venv venv
# Windows: venv\Scripts\activate  |  Linux/macOS: source venv/bin/activate
pip install PyQt6 vtk pydicom numpy SimpleITK
python main.py
```

### Compilar executável standalone (Windows)
```bash
python compilar_tatschviewer.py
# Saída: dist/TatschViewer/TatschViewer.exe
```

---

## ⚖️ Termos de Uso, Fontes do Atlas MNI152 e Licença

Este software é distribuído sob a **Licença MIT** — consulte [LICENSE](LICENSE) para mais detalhes.

### Atlas Anatômicos e Vasculares Empacotados Offline (`assets/atlas_mni152.npz`)
O modo **Atlas Educativo** integra máscaras e templates reais em espaço estereotáxico **MNI152 2 mm** empacotados offline via [`scripts/build_mni152_atlas.py`](scripts/build_mni152_atlas.py):
* **Clinical Toolbox CT Template (`scct`):** Chris Rorden et al. — *BSD-2-Clause*.
* **TemplateFlow `MNI152NLin6Asym` (T1w & Brain Mask):** Ciric et al. — *CC0-1.0*.
* **Harvard-Oxford Cortical & Subcortical Structural Atlases:** CMA / FMRIB (FSL) — *FSL Open Academic*.
* **JHU-ICBM-DTI-81 White-Matter Labels:** Mori et al., Johns Hopkins University (FSL) — *FSL Open Academic*.
* **Probabilistic Cerebellar Atlas (`Cerebellum-MNIfnirt`):** Diedrichsen et al. (FSL) — *FSL Open Academic*.
* **Digital 3D Brain MRI Arterial Territories Atlas:** Liu et al., *Scientific Data* (2023), Johns Hopkins University — *CC BY-SA 4.0*.

> [!IMPORTANT]
> O TatschViewer é uma ferramenta auxiliar de visualização, estudo, discussão científica e ensino médico. O uso para diagnósticos clínicos oficiais permanece sob responsabilidade técnica exclusiva do profissional médico assistente.

---

## 📧 Contato e Suporte

* **Desenvolvedor:** Dr. João Fellipe Santos Tatsch
* **Site Oficial:** [www.joaotatsch.com.br](http://www.joaotatsch.com.br)
* **E-mail:** [neurologistajoao@gmail.com](mailto:neurologistajoao@gmail.com)
