# -*- coding: utf-8 -*-
"""
Suíte de testes de regressão da Fase 0 (Hardening & Hotfixes P0):
1. Cache temporário de sessão + limpeza de órfãos + Zero PHI em disco.
2. Preservação estrita de Origin LPS e Direction no fast-path do Cache RAW (P0-2).
3. Hash determinístico de IOP no SeriesID (P1-1).
4. Evicção sincronizada em `buffers_vivos` prevenindo vazamento de RAM.
5. Conversão SimpleITK -> VTK respeitando dtype real (float32 / uint16) (P0-3).
6. Clamping de coordenadas de semente (P0-7) e clamping físico de rolagem de planos.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any, Callable, Dict, List
from unittest.mock import MagicMock

import numpy as np
import pytest
import SimpleITK as sitk
import vtk

from carregamento.carregamento_dicom import CarregadorDicom
from carregamento.carregamento_pastas_dicom import CarregadorPastasDicom
from controladores.gerenciador_eventos_arquivos import GerenciadorEventosArquivos
from core.session_cache import (
    cleanup_orphan_session_caches,
    sanitize_cache_metadata,
)
from navegacao.navegacao_2d import Navegador2D
from processamento_imagem.threads_subtracao import ThreadSubtracaoSemente


class TestPhase0Hardening:
    def test_session_cache_orphan_cleanup_preserves_live_pid(self, tmp_path: Path) -> None:
        sessions_root = tmp_path / "temp_root"
        base = sessions_root / "tatschviewer_sessions"
        base.mkdir(parents=True)

        # Diretório de um PID inexistente (órfão de crash anterior)
        orphan_dir = base / "session_99999999_deadbeef"
        orphan_dir.mkdir()
        (orphan_dir / "dummy.raw").write_bytes(b"\x00\x01")

        # Diretório do processo atual vivo (NÃO pode ser removido)
        live_dir = base / f"session_{os.getpid()}_livecafe"
        live_dir.mkdir()
        (live_dir / "active.raw").write_bytes(b"\x02\x03")

        removed = cleanup_orphan_session_caches(str(sessions_root))
        assert removed == 1
        assert not orphan_dir.exists()
        assert live_dir.exists()

    def test_sanitize_cache_metadata_strips_all_phi(self) -> None:
        raw_meta: Dict[str, Any] = {
            "Nome": "JOAO DA SILVA",
            "Inst": "HOSPITAL CENTRAL",
            "Data": "20261127",
            "Hora": "143000",
            "PatientID": "12345",
            "SeriesInstanceUID": "1.2.3.4.5",
            "Modality": "CT",
            "WindowCenter": 40.0,
            "WindowWidth": 80.0,
        }
        clean = sanitize_cache_metadata(raw_meta)
        assert "Nome" not in clean
        assert "Inst" not in clean
        assert "Data" not in clean
        assert "Hora" not in clean
        assert "PatientID" not in clean
        assert clean["Modality"] == "CT"
        assert clean["SeriesInstanceUID"] == "1.2.3.4.5"

    def test_cache_raw_zero_phi_on_disk_and_preserves_lps_geometry(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        criar_dicom_sintetico: Callable[..., str],
    ) -> None:
        serie_dir = tmp_path / "serie_obliqua"
        cache_prefix = str(tmp_path / "session_vol" / "vol_obliquo")
        os.makedirs(os.path.dirname(cache_prefix), exist_ok=True)

        monkeypatch.setattr(
            CarregadorDicom,
            "_caminho_cache_raw",
            staticmethod(lambda arquivos_limpos, series_id="": cache_prefix),
        )

        # Orientação oblíqua válida (rotação de ~36.87 graus no plano XY: cos=0.8, sin=0.6)
        iop_obliquo = (0.8, 0.6, 0.0, -0.6, 0.8, 0.0)
        ipp_base = (-110.5, -85.25, 30.0)

        arquivos: List[str] = [
            criar_dicom_sintetico(
                nome_arquivo=f"obliquo_{i:02d}.dcm",
                pasta_destino=serie_dir,
                patient_name="PACIENTE^SECRETO^LGPD",
                ipp=(ipp_base[0], ipp_base[1], ipp_base[2] + i * 2.5),
                iop=iop_obliquo,
                pixel_spacing=(0.5, 0.5),
                valor_pixel=200 + i,
            )
            for i in range(3)
        ]

        carregador = CarregadorDicom()
        # 1ª carga (slow path -> dispara gravação assíncrona do cache .raw/.json)
        _, sitk_slow, _, props_slow = carregador.carregar_serie(
            arquivos, series_id="SERIE_OBLIQUA", ignorar_cache=True
        )
        assert "SECRETO" in props_slow["Nome"]

        # Aguarda a thread de persistência finalizar o arquivo .json e .raw
        json_path = cache_prefix + ".json"
        raw_path = cache_prefix + ".raw"
        deadline = time.time() + 5.0
        while time.time() < deadline and not (os.path.exists(json_path) and os.path.exists(raw_path)):
            time.sleep(0.02)

        assert os.path.exists(json_path)
        conteudo_json_disco = Path(json_path).read_text(encoding="utf-8")
        # Garantia LGPD: nenhum dado de paciente pode constar no JSON em disco
        assert "SECRETO" not in conteudo_json_disco
        assert "Nome" not in json.loads(conteudo_json_disco)["propriedades"]

        # 2ª carga (fast path a partir do cache .raw)
        _, sitk_cached, _, props_cached = carregador.carregar_serie(
            arquivos, series_id="SERIE_OBLIQUA", ignorar_cache=False
        )

        # P0-2: Origin LPS e Direction devem ser idênticos ao volume original!
        assert list(sitk_cached.GetSpacing()) == pytest.approx(list(sitk_slow.GetSpacing()), rel=1e-5)
        assert list(sitk_cached.GetOrigin()) == pytest.approx(list(sitk_slow.GetOrigin()), rel=1e-5)
        assert list(sitk_cached.GetDirection()) == pytest.approx(list(sitk_slow.GetDirection()), rel=1e-5)
        # Hidratação em RAM mantém o HUD funcional durante a sessão
        assert "SECRETO" in props_cached["Nome"]

    def test_series_id_iop_hash_is_deterministic(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        criar_dicom_sintetico: Callable[..., str],
    ) -> None:
        pasta = tmp_path / "det_hash"
        monkeypatch.setattr(
            CarregadorPastasDicom,
            "_obter_caminho_cache",
            staticmethod(lambda _: str(tmp_path / "idx.json")),
        )
        uid = "1.2.826.0.1.3680043.8.498.7777"
        for i in range(2):
            criar_dicom_sintetico(
                pasta_destino=pasta,
                series_uid=uid,
                instance_number=i + 1,
                ipp=(0.0, 0.0, float(i)),
                iop=(1.0, 0.0, 0.0, 0.0, 1.0, 0.0),
            )

        scanner = CarregadorPastasDicom()
        s1 = scanner.escanear_pasta(str(pasta))[0]["SeriesID"]
        # Mesmo limpando o arquivo de índice, o hash calculado deve ser 100% reproduzível e hexadecimal
        os.remove(tmp_path / "idx.json")
        s2 = scanner.escanear_pasta(str(pasta))[0]["SeriesID"]
        assert s1 == s2
        # Garante que não contém sinal negativo típico de hash() nativo do Python
        assert "--" not in s1 and "_-" not in s1

    def test_buffers_vivos_eviction_aligned_with_lru_cache(self) -> None:
        mw = MagicMock()
        mw.cache_series = {}
        mw.buffers_vivos = {}
        mw.coordenador_exibicao.widget_layout_ativo.visoes = {"Axial": MagicMock()}

        ger = GerenciadorEventosArquivos(mw)
        for idx in range(6):
            sid = f"SERIE_{idx}"
            dummy_tuple = (f"vtk_{idx}", f"sitk_{idx}", f"np_{idx}", {"Modality": "CT"})
            mw.buffers_vivos[sid] = (dummy_tuple[1], dummy_tuple[2], dummy_tuple[0])
            ger._registrar_cache_serie(sid, dummy_tuple, is_active=True)

        assert len(mw.cache_series) == 3
        assert set(mw.buffers_vivos.keys()) == set(mw.cache_series.keys())
        assert "SERIE_0" not in mw.buffers_vivos
        assert "SERIE_1" not in mw.buffers_vivos
        assert "SERIE_2" not in mw.buffers_vivos

    def test_plane_push_clamped_to_volume_bounds_and_seed_clamped(self) -> None:
        vtk_img = vtk.vtkImageData()
        vtk_img.SetDimensions(10, 10, 10)
        vtk_img.SetSpacing(1.0, 1.0, 2.0)
        vtk_img.SetOrigin(0.0, 0.0, 10.0)  # Z vai de 10.0 até 28.0 mm

        nav = Navegador2D()
        nav.volume_ativo = vtk_img

        plane = vtk.vtkPlane()
        plane.SetOrigin(4.5, 4.5, 18.0)
        plane.SetNormal(0.0, 0.0, 1.0)

        # Tenta empurrar +5000 mm além do topo e -5000 mm abaixo da base
        nav.empurrar_plano_limitado(plane, 5000.0, vtk_img)
        assert plane.GetOrigin()[2] == pytest.approx(28.0, abs=1e-5)

        nav.empurrar_plano_limitado(plane, -5000.0, vtk_img)
        assert plane.GetOrigin()[2] == pytest.approx(10.0, abs=1e-5)

        # Valida clamping superior/inferior de semente na ThreadSubtracaoSemente (P0-7)
        arr = np.full((6, 8, 10), 250, dtype=np.int16)  # Z=6, Y=8, X=10
        sitk_vol = sitk.GetImageFromArray(arr)
        erros: List[str] = []
        virtuais: List[str] = []

        # Passa coordenadas fora dos limites superiores e inferiores (-50, 999, 999)
        t_seed = ThreadSubtracaoSemente(sitk_vol, (-50, 999, 999))
        t_seed.erro_sinal.connect(lambda e: erros.append(e))
        t_seed.virtual_sinal.connect(lambda _v, _s, nome: virtuais.append(nome))
        t_seed.run()

        assert erros == []
        assert len(virtuais) == 1

    def test_scalar_type_preserved_for_float32_and_uint16_volumes(self) -> None:
        from vtkmodules.util import numpy_support
        from controladores.gerenciador_processamento import GerenciadorProcessamento

        for dtype, expected_vtk in ((np.float32, vtk.VTK_FLOAT), (np.uint16, vtk.VTK_UNSIGNED_SHORT)):
            arr = np.arange(24, dtype=dtype).reshape((2, 3, 4))
            sitk_img = sitk.GetImageFromArray(arr)
            sitk_img.SetSpacing((0.5, 0.5, 1.5))

            mw = MagicMock()
            mw._prop_dicom_ref = {"Modality": "CT"}
            mw.coordenador_navegacao = MagicMock()
            mw.coordenador_exibicao.widget_layout_ativo.visoes = {}

            gp = GerenciadorProcessamento(mw)
            gp.on_subtracao_concluida(sitk_img)

            vtk_out = mw.vtk_image_ativa
            assert vtk_out.GetScalarType() == expected_vtk
            np_back = numpy_support.vtk_to_numpy(vtk_out.GetPointData().GetScalars()).reshape((2, 3, 4))
            assert np.allclose(np_back, arr)

    def test_cd_progress_slot_safe_when_dialog_none(self) -> None:
        from interface import MainWindow

        dummy_self = MagicMock()
        dummy_self.progresso_cd_dialog = None
        # P0-1: Não pode lançar AttributeError quando o diálogo já foi fechado/anulado
        MainWindow.on_progresso_copia_cd(dummy_self, 10, 10)

