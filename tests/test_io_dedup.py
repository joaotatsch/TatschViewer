# -*- coding: utf-8 -*-
import os
from pathlib import Path
from typing import Callable, List
import pytest

from carregamento.carregamento_pastas_dicom import CarregadorPastasDicom
from carregamento.carregamento_dicom import CarregadorDicom


class TestIndexadorEDedupDicom:
    """
    Testes unitários para o Indexador de Pastas DICOM e o motor de Deduplicação 4D:
    1. Agrupamento correto por SeriesInstanceUID, orientação (IOP) e separação de SCOUT/LOCALIZER.
    2. Ordenação geométrica rigorosa das fatias ao longo do vetor normal (produto escalar IPP . Normal).
    3. Descarte de séries incompletas (< 2 fatias).
    4. Deduplicação 4D (filtragem de múltiplos ecos, Magnitude vs Fase, duplicatas em Z e truncamento de 'Stacked Brains').
    """

    def test_indexador_agrupa_series_e_ordena_fatias_geometricamente(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        criar_dicom_sintetico: Callable[..., str],
    ) -> None:
        pasta_exame = tmp_path / "exame_misto"
        cache_file = tmp_path / "cache_index.json"
        monkeypatch.setattr(
            CarregadorPastasDicom,
            "_obter_caminho_cache",
            staticmethod(lambda _: str(cache_file)),
        )

        uid_arterial = "1.2.826.0.1.3680043.8.498.1001"
        uid_pre = "1.2.826.0.1.3680043.8.498.1002"
        uid_orfa = "1.2.826.0.1.3680043.8.498.1003"

        # Série 1 (Arterial): 4 fatias salvas fora de ordem no disco (Z = 30, 10, 40, 20)
        z_desordenados = [30.0, 10.0, 40.0, 20.0]
        for idx, z_val in enumerate(z_desordenados, start=1):
            criar_dicom_sintetico(
                nome_arquivo=f"art_unordered_{idx:02d}_z{int(z_val)}.dcm",
                pasta_destino=pasta_exame / "subpasta_a",
                series_uid=uid_arterial,
                series_number=2,
                instance_number=idx,
                series_description="ANGIO TC ARTERIAL",
                protocol_name="CRANIO_ARTERIAL",
                ipp=(0.0, 0.0, z_val),
            )

        # 2 fatias SCOUT compartilhando o mesmo SeriesInstanceUID da Série 1 (devem ser separadas em _SCOUT)
        for idx, z_val in enumerate([0.0, 5.0], start=1):
            criar_dicom_sintetico(
                nome_arquivo=f"scout_{idx:02d}.dcm",
                pasta_destino=pasta_exame / "subpasta_a",
                series_uid=uid_arterial,
                series_number=1,
                instance_number=idx,
                series_description="SURVIEW",
                image_type=("ORIGINAL", "PRIMARY", "LOCALIZER"),
                ipp=(0.0, 0.0, z_val),
            )

        # Série 2 (Pré-Contraste): 3 fatias em Z = 0, 5, 10
        for idx, z_val in enumerate([0.0, 5.0, 10.0], start=1):
            criar_dicom_sintetico(
                nome_arquivo=f"pre_{idx:02d}.dcm",
                pasta_destino=pasta_exame / "subpasta_b",
                series_uid=uid_pre,
                series_number=3,
                instance_number=idx,
                series_description="CRANIO PRE CONTRASTE",
                protocol_name="ROTINA_PRE",
                ipp=(0.0, 0.0, z_val),
            )

        # Série 3 (Órfã): apenas 1 fatia -> deve ser descartada pelo indexador
        criar_dicom_sintetico(
            nome_arquivo="orfa_unica.dcm",
            pasta_destino=pasta_exame / "subpasta_c",
            series_uid=uid_orfa,
            series_number=99,
            instance_number=1,
            ipp=(0.0, 0.0, 0.0),
        )

        carregador = CarregadorPastasDicom()
        series = carregador.escanear_pasta(str(pasta_exame))

        # Devem existir exatamente 3 séries válidas (Arterial, Pré e Scout); a órfã de 1 fatia é ignorada
        assert len(series) == 3

        mapa_por_id = {s["SeriesID"]: s for s in series}

        # Verifica separação do SCOUT
        id_scout = f"{uid_arterial}_SCOUT"
        assert id_scout in mapa_por_id
        assert len(mapa_por_id[id_scout]["Files"]) == 2
        assert "SCOUT" in mapa_por_id[id_scout]["Description"]

        # Verifica Série Arterial e sua ordenação espacial estrita (z10, z20, z30, z40)
        series_arterial = [
            s for s in series if s["SeriesID"].startswith(uid_arterial) and not s["SeriesID"].endswith("_SCOUT")
        ]
        assert len(series_arterial) == 1
        serie_art = series_arterial[0]
        assert serie_art["SeriesID"].endswith("_ARTERIAL")
        nomes_ordenados = [os.path.basename(f) for f in serie_art["Files"]]
        assert nomes_ordenados == [
            "art_unordered_02_z10.dcm",
            "art_unordered_04_z20.dcm",
            "art_unordered_01_z30.dcm",
            "art_unordered_03_z40.dcm",
        ]

        # Verifica Série Pré-Contraste
        series_pre = [s for s in series if s["SeriesID"].startswith(uid_pre)]
        assert len(series_pre) == 1
        assert series_pre[0]["SeriesID"].endswith("_PRE")
        assert len(series_pre[0]["Files"]) == 3

    def test_dedup_4d_filtra_ecos_duplicatas_z_e_stacked_brains(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        criar_dicom_sintetico: Callable[..., str],
    ) -> None:
        pasta_dedup = tmp_path / "serie_4d"
        cache_prefix = str(tmp_path / "cache_vol" / "vol_test")
        os.makedirs(os.path.dirname(cache_prefix), exist_ok=True)
        monkeypatch.setattr(
            CarregadorDicom,
            "_caminho_cache_raw",
            staticmethod(lambda arquivos_limpos, series_id="": cache_prefix),
        )

        arquivos_entrada: List[str] = []

        # 3 posições Z legítimas (0.0, 2.0, 4.0) no Eco 1 (Magnitude)
        for idx, z_val in enumerate([0.0, 2.0, 4.0], start=1):
            arq = criar_dicom_sintetico(
                nome_arquivo=f"mag_echo1_z{int(z_val)}.dcm",
                pasta_destino=pasta_dedup,
                instance_number=idx,
                echo_numbers=1,
                image_type=("ORIGINAL", "PRIMARY", "M", "ND"),
                ipp=(0.0, 0.0, z_val),
                valor_pixel=100 + idx * 10,
            )
            arquivos_entrada.append(arq)

        # Duplicata exata em Z = 2.0 com InstanceNumber maior (deve ser descartada)
        arq_dup_z = criar_dicom_sintetico(
            nome_arquivo="mag_echo1_z2_duplicada.dcm",
            pasta_destino=pasta_dedup,
            instance_number=99,
            echo_numbers=1,
            image_type=("ORIGINAL", "PRIMARY", "M", "ND"),
            ipp=(0.0, 0.0, 2.0),
            valor_pixel=999,
        )
        arquivos_entrada.append(arq_dup_z)

        # Fatia de Eco secundário (EchoNumbers = 2) -> deve ser descartada pelo filtro de Eco primário
        arq_echo2 = criar_dicom_sintetico(
            nome_arquivo="mag_echo2_z0.dcm",
            pasta_destino=pasta_dedup,
            instance_number=10,
            echo_numbers=2,
            image_type=("ORIGINAL", "PRIMARY", "M", "ND"),
            ipp=(0.0, 0.0, 0.0),
            valor_pixel=500,
        )
        arquivos_entrada.append(arq_echo2)

        # Fatia de Fase (ImageType contendo PHASE) -> deve ser descartada pelo filtro Magnitude vs Fase
        arq_phase = criar_dicom_sintetico(
            nome_arquivo="phase_echo1_z0.dcm",
            pasta_destino=pasta_dedup,
            instance_number=11,
            echo_numbers=1,
            image_type=("ORIGINAL", "PRIMARY", "P", "PHASE"),
            ipp=(0.0, 0.0, 0.0),
            valor_pixel=-500,
        )
        arquivos_entrada.append(arq_phase)

        # Fatia com pulo artificial massivo em Z (+1500 mm, "Stacked Brains") -> deve ser truncada
        arq_gap = criar_dicom_sintetico(
            nome_arquivo="mag_echo1_z1500_stacked.dcm",
            pasta_destino=pasta_dedup,
            instance_number=12,
            echo_numbers=1,
            image_type=("ORIGINAL", "PRIMARY", "M", "ND"),
            ipp=(0.0, 0.0, 1500.0),
            valor_pixel=800,
        )
        arquivos_entrada.append(arq_gap)

        carregador = CarregadorDicom()
        vtk_image, sitk_image, np_array, propriedades = carregador.carregar_serie(
            arquivos_entrada, series_id="TEST_DEDUP", ignorar_cache=True
        )

        # Apenas as 3 fatias legítimas (Z = 0, 2, 4) devem compor o volume final (shape Z=3, Y=16, X=16)
        assert np_array.shape == (3, 16, 16)
        assert sitk_image.GetSize() == (16, 16, 3)
        assert vtk_image.GetDimensions() == (16, 16, 3)

        # Verifica que os valores de voxel correspondem exatamente às 3 fatias primárias ordenadas (110, 120, 130)
        assert int(np_array[0, 0, 0]) == 110
        assert int(np_array[1, 0, 0]) == 120
        assert int(np_array[2, 0, 0]) == 130
