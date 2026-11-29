# -*- coding: utf-8 -*-
"""
Testes automatizados da Fase 3 (Arquitetura, Desempenho Corporativo e Engine Adaptativa).
Inicia com a Etapa 3A (`ViewerStore`, `Protocol`s estritos e desacoplamento de filtros).
"""
from __future__ import annotations

from pathlib import Path
from typing import Callable, List, Tuple
from unittest.mock import MagicMock

import numpy as np
import pydicom
import pytest
import SimpleITK as sitk
import vtk
from PyQt6.QtWidgets import QApplication

from carregamento.carregamento_dicom import CarregadorDicom
from carregamento.carregamento_pastas_dicom import CarregadorPastasDicom
from core.memory_cache import (
    MAX_BUDGET_BYTES,
    MIN_BUDGET_BYTES,
    MemoryBudgetCache,
    compute_default_memory_budget_bytes,
)
from core.protocols import ScrollSyncHostProtocol, ViewerShellProtocol
from core.viewer_store import ViewerStore
from core.volume_bridge import VolumeBundle, resolve_sitk_image
from navegacao.coordenador import CoordenadorNavegacao
from navegacao.filtros_eventos import FiltroEventosDicom
from navegacao.navegacao_2d import Navegador2D


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    assert isinstance(app, QApplication)
    return app


def test_viewer_store_sinais_idempotencia_e_pinning(qapp: QApplication) -> None:
    store = ViewerStore()

    eventos_layout: List[str] = []
    eventos_proj: List[Tuple[str, float]] = []
    eventos_wl: List[Tuple[float, float]] = []
    eventos_sync: List[bool] = []
    eventos_ov: List[bool] = []
    eventos_jobs: List[int] = []

    store.layout_mode_changed.connect(eventos_layout.append)
    store.projection_changed.connect(lambda m, t: eventos_proj.append((m, t)))
    store.window_level_changed.connect(lambda w, l: eventos_wl.append((w, l)))
    store.sync_scroll_changed.connect(eventos_sync.append)
    store.overlays_visibility_changed.connect(eventos_ov.append)
    store.jobs_changed.connect(eventos_jobs.append)

    # Idempotência: repetir o mesmo valor não dispara sinal duplicado
    store.set_layout_mode("3-up", explicit=True)
    store.set_layout_mode("3-up")
    assert eventos_layout == ["3-up"]
    assert store.layout_explicitly_chosen is True

    store.set_projection("MIP", 20.0)
    store.set_projection("MIP", 20.0)
    assert eventos_proj == [("MIP", 20.0)]
    assert store.last_mip_thickness_mm == 20

    store.set_window_level(600.0, 150.0)
    store.set_window_level(600.0, 150.0)
    assert eventos_wl == [(600.0, 150.0)]

    store.set_sync_scroll(True)
    store.set_sync_scroll(True)
    assert eventos_sync == [True]

    store.set_overlays_visible(False)
    assert eventos_ov == [False]

    store.set_active_series("ser_1", {"Modality": "CT"})
    store.set_viewport_series("TELA 1", "ser_1")
    store.set_viewport_series("TELA 2", "ser_2")
    assert store.get_pinned_series_ids() == ["ser_1", "ser_2"]

    store.register_job("j1", "Scan")
    store.finish_job("j1")
    assert eventos_jobs == [1, 0]

    snap = store.snapshot()
    assert snap.active_series_id == "ser_1"
    assert snap.layout_mode == "3-up"
    assert snap.projection_mode == "MIP"
    assert snap.slab_thickness_mm == 20.0
    assert snap.sync_scroll_enabled is True
    assert snap.overlays_visible is False
    assert snap.window_width == 600.0
    assert snap.window_level == 150.0


class _DummySyncHost:
    def __init__(self) -> None:
        self.coordenador_exibicao = MagicMock()
        self.coordenador_exibicao.widget_layout_ativo.visoes = {}
        self.chamadas_sync: List[Tuple[object, str, float]] = []

    def is_sincronizacao_ativa(self) -> bool:
        return True

    def sincronizar_rolagem_global(self, coordenador_origem: object, nome_visao: str, delta_mm: float) -> None:
        self.chamadas_sync.append((coordenador_origem, nome_visao, delta_mm))


def test_filtro_eventos_usa_viewer_host_explicito_sem_top_level_widgets(qapp: QApplication) -> None:
    host: ScrollSyncHostProtocol = _DummySyncHost()
    coord = CoordenadorNavegacao(viewer_host=host)  # type: ignore[arg-type]
    interactor = MagicMock()
    nav2d = Navegador2D()
    filtro = FiltroEventosDicom(
        "Axial",
        nav2d,
        interactor,
        parent=coord,
        coordenador=coord,
        viewer_host=host,
    )
    assert filtro.coordenador is coord
    assert filtro.viewer_host is host
    assert filtro._obter_viewer_host() is host
    assert isinstance(coord, CoordenadorNavegacao)
    assert ViewerShellProtocol is not None


# ---------------------------------------------------------------------------
# Etapa 3B: MemoryBudgetCache, Loader 1-Pass Zero-Copy, SimpleITK Lazy e Fallback Comprimido
# ---------------------------------------------------------------------------


def test_memory_budget_cache_eviction_pinning_e_prefetch() -> None:
    # Cálculo automático do orçamento respeita limites [512 MB, 2 GB]
    assert compute_default_memory_budget_bytes(1024 * 1024 * 1024) == MIN_BUDGET_BYTES
    assert compute_default_memory_budget_bytes(4 * 1024 * 1024 * 1024) == 1024 * 1024 * 1024
    assert compute_default_memory_budget_bytes(32 * 1024 * 1024 * 1024) == MAX_BUDGET_BYTES

    cache = MemoryBudgetCache(max_bytes=1000)
    cache.put("s1", "payload1", nbytes=400, pin_owner="TELA 1")
    cache.put("s2", "payload2", nbytes=400)
    assert cache.used_bytes == 800
    assert cache.is_pinned("s1") is True
    assert cache.is_pinned("s2") is False

    # Inserir s3 (400B -> 1200B > 1000B) deve expulsar s2 (não pinada) e preservar s1 (pinada em TELA 1)
    evicted = cache.put("s3", "payload3", nbytes=400, pin_owner="active")
    assert evicted == ["s2"]
    assert "s1" in cache
    assert "s2" not in cache
    assert "s3" in cache

    # Se todas estiverem pinadas, novo item não expulsa entradas pinadas
    evicted2 = cache.put("s4", "payload4", nbytes=400)
    assert evicted2 == []
    assert "s1" in cache and "s3" in cache and "s4" in cache

    # Despinar TELA 1 dispara eviction da entrada mais antiga agora livre (s1)
    evicted3 = cache.unpin_owner("TELA 1")
    assert "s1" in evicted3
    assert "s1" not in cache
    assert cache.used_bytes <= 1000

    # Gating de prefetch respeita folga do cache e RAM disponível do sistema
    assert cache.can_prefetch(estimated_bytes=50, system_available_bytes=2 * 1024**3) is True
    assert cache.can_prefetch(estimated_bytes=50, system_available_bytes=100 * 1024**2) is False
    assert cache.can_prefetch(estimated_bytes=500, system_available_bytes=2 * 1024**3) is False


def test_loader_1pass_reuso_slice_index_rescale_clip_e_sitk_lazy(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    criar_dicom_sintetico: Callable[..., str],
) -> None:
    pasta = tmp_path / "exame_1pass"
    monkeypatch.setattr(
        CarregadorPastasDicom,
        "_obter_caminho_cache",
        staticmethod(lambda _: str(tmp_path / "idx_1pass.json")),
    )
    monkeypatch.setattr(
        CarregadorDicom,
        "_caminho_cache_raw",
        staticmethod(lambda arqs, sid="": str(tmp_path / "cache_1pass" / "vol")),
    )

    for i in range(4):
        arq = criar_dicom_sintetico(
            nome_arquivo=f"sl_{i:02d}.dcm",
            pasta_destino=pasta,
            instance_number=i + 1,
            ipp=(0.0, 0.0, float(i * 2.5)),
            pixel_spacing=(0.5, 0.5),
            valor_pixel=100 + i * 50,
        )
        # Injeta RescaleSlope=2.0 e RescaleIntercept=-1000.0 para validar rescale + clip
        ds = pydicom.dcmread(arq, force=True)
        ds.RescaleSlope = 2.0
        ds.RescaleIntercept = -1000.0
        ds.save_as(arq, enforce_file_format=True)

    series = CarregadorPastasDicom().escanear_pasta(str(pasta))
    assert len(series) == 1
    assert "SliceIndex" in series[0]

    loader = CarregadorDicom()
    vtk_img, bundle, np_arr, _props = loader.carregar_serie(
        series[0]["Files"],
        series_id=series[0]["SeriesID"],
        ignorar_cache=True,
        slice_index=series[0]["SliceIndex"],
    )

    assert loader._last_reused_scan_index is True
    assert isinstance(bundle, VolumeBundle)
    # SimpleITK NÃO pode ter sido materializado na leitura normal!
    assert bundle.has_sitk_cache() is False
    assert bundle.GetSpacing()[2] == pytest.approx(2.5, rel=1e-4)
    assert np_arr.shape == (4, 16, 16)
    assert np_arr.dtype == np.int16
    # Valor esperado: (100 + i*50)*2 - 1000 = -800, -700, -600, -500
    assert int(np_arr[0, 0, 0]) == -800
    assert int(np_arr[3, 0, 0]) == -500
    assert vtk_img.GetDimensions() == (16, 16, 4)

    # Materialização sob demanda (DSA/Semente) + liberação imediata
    sitk_real = resolve_sitk_image(bundle)
    assert bundle.has_sitk_cache() is True
    assert isinstance(sitk_real, sitk.Image)
    assert sitk_real.GetSize() == (16, 16, 4)
    bundle.release_sitk_cache()
    assert bundle.has_sitk_cache() is False


def test_loader_1pass_fallback_dicom_comprimido_jpeg2000(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Garante suporte e fallback transparente via SimpleITK/GDCM para DICOMs comprimidos (JPEG 2000)."""
    pasta = tmp_path / "jpeg2000_series"
    pasta.mkdir()
    monkeypatch.setattr(
        CarregadorDicom,
        "_caminho_cache_raw",
        staticmethod(lambda arqs, sid="": str(tmp_path / "cache_j2k" / "vol")),
    )

    arquivos: List[str] = []
    for i in range(3):
        arq = str(pasta / f"j2k_{i:02d}.dcm")
        img = sitk.GetImageFromArray(np.full((1, 16, 16), 200 + i * 25, dtype=np.int16))
        img.SetSpacing((0.5, 0.5, 2.0))
        img.SetOrigin((0.0, 0.0, float(i * 2.0)))
        writer = sitk.ImageFileWriter()
        writer.SetFileName(arq)
        writer.SetUseCompression(True)  # Grava JPEG 2000 Lossless (1.2.840.10008.1.2.4.90)
        writer.Execute(img)
        ds = pydicom.dcmread(arq, force=True)
        assert ds.file_meta.TransferSyntaxUID.is_compressed is True
        arquivos.append(arq)

    # Força indisponibilidade do decoder Python no pydicom para exercitar o fallback SimpleITK/GDCM
    def _sem_decoder(_self: object) -> np.ndarray:
        raise NotImplementedError("Simulação: decoder JPEG2000 ausente no pydicom")

    monkeypatch.setattr(pydicom.dataset.Dataset, "pixel_array", property(_sem_decoder))

    loader = CarregadorDicom()
    vtk_img, bundle, np_arr, _props = loader.carregar_serie(
        arquivos, series_id="J2K_COMPRESSED", ignorar_cache=True
    )

    assert loader._last_used_compressed_fallback is True
    assert isinstance(bundle, VolumeBundle)
    assert np_arr.shape == (3, 16, 16)
    assert vtk_img.GetDimensions() == (16, 16, 3)
    assert int(np_arr[0, 0, 0]) == 200
    assert int(np_arr[1, 0, 0]) == 225
    assert int(np_arr[2, 0, 0]) == 250


# ---------------------------------------------------------------------------
# Etapa 3C: HardwareProfile, Mutação In-Place 3D, RenderScheduler 60Hz, Hit-Test 2D e Lazy OpenGL
# ---------------------------------------------------------------------------


def test_hardware_profile_classificacao_e_aplicacao() -> None:
    from exibicao.hardware_profile import (
        HardwareTier,
        apply_volume_profile,
        build_profile_for_tier,
        classify_gpu_renderer,
    )

    assert classify_gpu_renderer("NVIDIA GeForce RTX 4060/PCIe/SSE2", "NVIDIA Corporation", "4.6.0", True) == HardwareTier.DEDICATED_GPU
    assert classify_gpu_renderer("AMD Radeon RX 6700 XT", "ATI Technologies Inc.", "4.6.0", True) == HardwareTier.DEDICATED_GPU
    assert classify_gpu_renderer("Intel(R) UHD Graphics 730", "Intel", "4.6.0", True) == HardwareTier.INTEGRATED_GPU
    assert classify_gpu_renderer("llvmpipe (LLVM 15.0.7)", "Mesa", "4.5", True) == HardwareTier.SOFTWARE_FALLBACK
    assert classify_gpu_renderer("GDI Generic", "Microsoft Corporation", "1.1.0", False) == HardwareTier.SOFTWARE_FALLBACK

    p_ded = build_profile_for_tier(HardwareTier.DEDICATED_GPU, "NVIDIA", "RTX 4060", "4.6")
    p_int = build_profile_for_tier(HardwareTier.INTEGRATED_GPU, "Intel", "UHD 730", "4.6")
    p_sw = build_profile_for_tier(HardwareTier.SOFTWARE_FALLBACK, "Mesa", "llvmpipe", "3.3", is_direct=False)

    assert (p_ded.sample_distance, p_ded.use_fxaa, p_ded.aa_frames) == (0.5, True, 0)
    assert (p_int.sample_distance, p_int.use_fxaa, p_int.aa_frames) == (1.0, False, 0)
    assert (p_sw.sample_distance, p_sw.use_fxaa, p_sw.aa_frames) == (2.0, False, 0)

    mapper = MagicMock()
    renderer = MagicMock()
    rw = MagicMock()
    renderer.GetRenderWindow.return_value = rw

    apply_volume_profile(mapper, renderer, p_int)
    mapper.SetAutoAdjustSampleDistances.assert_called_with(True)
    mapper.SetInteractiveAdjustSampleDistances.assert_called_with(True)
    mapper.SetSampleDistance.assert_called_with(1.0)
    renderer.SetUseFXAA.assert_called_with(False)
    rw.SetAAFrames.assert_called_with(0)


def test_navegador_3d_mutacao_in_place_transfer_functions() -> None:
    from navegacao.navegacao_3d import Navegador3D

    nav3d = Navegador3D()
    nav3d.volume_ator = MagicMock()
    nav3d.renderizador = MagicMock()
    nav3d.renderizador.GetRenderWindow.return_value = None

    op_id_antes = id(nav3d._opacity_tf)
    cor_id_antes = id(nav3d._color_tf)

    for step in range(5):
        nav3d.atualizar_transfer_functions(500.0 + step * 50.0, 150.0 + step * 10.0, is_mr=False, render=False)

    assert id(nav3d._opacity_tf) == op_id_antes
    assert id(nav3d._color_tf) == cor_id_antes
    assert nav3d._opacity_tf.GetSize() == 5
    assert nav3d._color_tf.GetSize() == 5


def test_render_scheduler_coalesce_60hz(qapp: QApplication) -> None:
    from core.render_scheduler import RenderScheduler

    sched = RenderScheduler(interval_ms=16)
    rw1 = MagicMock()
    rw2 = MagicMock()

    for _ in range(20):
        sched.request_render(rw1)
    for _ in range(5):
        sched.request_render(rw2)

    assert sched.pending_count == 2
    executados = sched.flush_now()
    assert executados == 2
    assert rw1.Render.call_count == 1
    assert rw2.Render.call_count == 1

    st = sched.stats()
    assert st.requests == 25
    assert st.renders_executed == 2
    assert st.coalesced_saves == 23


def test_hit_test_analitico_2d_regua_e_elipse() -> None:
    from medidas import CoordenadorMedidas
    from navegacao.hit_test_2d import hit_test_medidas_2d, point_to_segment_distance_sq

    # Distância analítica ponto-segmento
    assert point_to_segment_distance_sq(5.0, 3.0, 0.0, 0.0, 10.0, 0.0) == pytest.approx(9.0)
    assert point_to_segment_distance_sq(15.0, 0.0, 0.0, 0.0, 10.0, 0.0) == pytest.approx(25.0)

    # Mapeamento linear 1:1 (x, y) -> (x, y) sem precisar de OpenGL!
    proj_linear = lambda pt: (float(pt[0]), float(pt[1]))

    renderer = vtk.vtkRenderer()
    cm = CoordenadorMedidas()
    regua = cm.iniciar_regua(renderer, (10.0, 10.0, 0.0), "Axial", (0.0, 0.0, 0.0))
    cm.atualizar_medida(regua, (110.0, 10.0, 0.0))

    # Cursor a 4px da linha acerta a régua; cursor a 30px de distância não acerta
    assert hit_test_medidas_2d((60.0, 14.0), cm.medidas, "Axial", proj_linear, tol_px=8.0) is regua
    assert hit_test_medidas_2d((60.0, 40.0), cm.medidas, "Axial", proj_linear, tol_px=8.0) is None
    assert hit_test_medidas_2d((60.0, 14.0), cm.medidas, "Coronal", proj_linear, tol_px=8.0) is None


def test_lazy_opengl_contexts_3up_e_layout_dinamico(qapp: QApplication) -> None:
    from exibicao.layout_4_up import Layout4Up
    from exibicao.multiplas_telas import LayoutDinamico

    lay4 = Layout4Up()
    # Antes de aplicar modo, nenhum interactor foi inicializado ainda
    assert lay4.visoes["3D"].is_interactor_inicializado() is False

    # Em 3-up (1+2), apenas os 3 planos 2D são inicializados; 3D permanece lazy!
    lay4.aplicar_modo_visualizacao("3-up")
    assert lay4.visoes["Axial"].is_interactor_inicializado() is True
    assert lay4.visoes["Coronal"].is_interactor_inicializado() is True
    assert lay4.visoes["Sagital"].is_interactor_inicializado() is True
    assert lay4.visoes["3D"].is_interactor_inicializado() is False

    # Ao mudar para 4-up, o 3D é inicializado sob demanda
    lay4.aplicar_modo_visualizacao("4-up")
    assert lay4.visoes["3D"].is_interactor_inicializado() is True
    for q in lay4.visoes.values():
        q.interactor.Finalize()
    lay4.close()

    # LayoutDinamico cria apenas 2 telas para 1x2 (não 6 contextos ociosos!)
    lay_dyn = LayoutDinamico()
    assert len(lay_dyn.todas_telas) == 0
    lay_dyn.configurar_grade(1, 2)
    assert len(lay_dyn.todas_telas) == 2
    assert len(lay_dyn.visoes) == 2
    for q in lay_dyn.todas_telas:
        q.interactor.Finalize()
    lay_dyn.close()


# ---------------------------------------------------------------------------
# Etapa 3D: Bootstrap Seletivo VTK 9.6 (Zero `import vtk` / `vtkmodules.all`) & Spec Enxuto
# ---------------------------------------------------------------------------


def test_vtk_bootstrap_seletivo_em_subprocesso_limpo() -> None:
    import subprocess
    import sys

    code = (
        "import sys; "
        "from core.vtk_bootstrap import bootstrap_vtk_factories, is_vtk_bootstrapped, REQUIRED_VTK_FACTORY_MODULES; "
        "assert not is_vtk_bootstrapped(); "
        "mods1 = bootstrap_vtk_factories(); "
        "mods2 = bootstrap_vtk_factories(); "
        "assert mods1 == mods2 == REQUIRED_VTK_FACTORY_MODULES; "
        "assert is_vtk_bootstrapped(); "
        "from vtkmodules.vtkRenderingCore import vtkRenderWindow, vtkRenderer, vtkTextActor; "
        "from vtkmodules.vtkRenderingVolumeOpenGL2 import vtkSmartVolumeMapper; "
        "from vtkmodules.vtkRenderingImage import vtkImageResliceMapper; "
        "from vtkmodules.vtkRenderingAnnotation import vtkAnnotatedCubeActor, vtkCaptionActor2D; "
        "from vtkmodules.vtkInteractionWidgets import vtkBoxWidget2; "
        "rw = vtkRenderWindow(); r = vtkRenderer(); "
        "assert 'OpenGL' in type(rw).__name__, f'Factory ausente para RenderWindow: {type(rw).__name__}'; "
        "assert 'OpenGL' in type(r).__name__, f'Factory ausente para Renderer: {type(r).__name__}'; "
        "_ = (vtkTextActor(), vtkSmartVolumeMapper(), vtkImageResliceMapper(), vtkAnnotatedCubeActor(), vtkCaptionActor2D(), vtkBoxWidget2()); "
        "assert 'vtk' not in sys.modules, 'import vtk foi carregado indevidamente'; "
        "assert 'vtkmodules.all' not in sys.modules, 'vtkmodules.all foi carregado indevidamente'; "
        "print('OK', type(rw).__name__, type(r).__name__)"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert proc.returncode == 0, f"Falha no bootstrap VTK seletivo:\nSTDOUT: {proc.stdout}\nSTDERR: {proc.stderr}"
    assert "OK " in proc.stdout


def test_zero_import_vtk_ou_vtkmodules_all_em_producao_e_spec() -> None:
    import re

    root = Path(__file__).resolve().parent.parent
    ignorar = {".git", "tests", "_arquivados", "build", "dist", "__pycache__", ".mypy_cache"}
    padrao = re.compile(r"^\s*(import\s+vtk\b|from\s+vtk\b|import\s+vtkmodules\.all|from\s+vtkmodules\.all)", re.M)

    violacoes: List[str] = []
    for p in sorted(root.rglob("*.py")):
        if any(part in ignorar for part in p.parts):
            continue
        txt = p.read_text(encoding="utf-8", errors="ignore")
        if padrao.search(txt):
            violacoes.append(p.relative_to(root).as_posix())

    assert violacoes == [], f"Arquivos de produção ainda usando `import vtk`/`vtkmodules.all`: {violacoes}"

    spec_txt = (root / "TatschViewer.spec").read_text(encoding="utf-8")
    hidden_block = spec_txt.split("HIDDEN_IMPORTS = [", 1)[1].split("]", 1)[0]
    assert "'vtk'" not in hidden_block
    assert "'vtkmodules.all'" not in hidden_block
    for req in (
        "'core.vtk_bootstrap'",
        "'vtkmodules.vtkRenderingOpenGL2'",
        "'vtkmodules.vtkRenderingVolumeOpenGL2'",
        "'vtkmodules.vtkRenderingFreeType'",
        "'vtkmodules.vtkInteractionStyle'",
        "'vtkmodules.vtkRenderingUI'",
    ):
        assert req in hidden_block, f"{req} ausente de HIDDEN_IMPORTS no TatschViewer.spec"
