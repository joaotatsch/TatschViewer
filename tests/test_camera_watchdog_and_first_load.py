# -*- coding: utf-8 -*-
"""
Testes automatizados de regressão para:
1. Camera Watchdog 2D/3D (recuperação automática de anomalias, tamanho provisório no init,
   troca de série/FrameOfReferenceUID/FOV, reset de plano oblíquo de Reslice e preservação
   integral de zoom/pan legítimos na mesma série).
2. 1ª carga fria priorizando partes moles (`#3 Cranio S/C`) sobre reconstrução óssea
   (`#4 Cranio OSSO`) e localizer, isolamento estrito do prefetch, leitura real de
   `vtkImageProperty` nos 3 viewports antes/depois do 1º render + sincronia no 1º clique.
"""
from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Any, List, Tuple

import numpy as np
import pydicom
import pytest
from pydicom.dataset import FileDataset, FileMetaDataset
from pydicom.uid import ExplicitVRLittleEndian, generate_uid
from PyQt6.QtWidgets import QApplication
from vtkmodules.vtkCommonDataModel import vtkImageData
from vtkmodules.vtkRenderingCore import vtkRenderer, vtkRenderWindow

from carregamento.carregamento_dicom import CarregadorDicom
from carregamento.carregamento_pastas_dicom import CarregadorPastasDicom
from core.auto_windowing import inferir_janelamento_ct
from core.study_grouping import selecionar_serie_inicial_preferencial
from core.volume_bridge import VolumeBundle, VolumeGeometry
from core.vtk_bootstrap import bootstrap_vtk_factories
from navegacao.navegacao_2d import Navegador2D
from navegacao.navegacao_3d import Navegador3D


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    bootstrap_vtk_factories()
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    assert isinstance(app, QApplication)
    return app


def _criar_volume_vtk(
    *,
    shape: Tuple[int, int, int] = (24, 64, 64),
    spacing: Tuple[float, float, float] = (1.5, 1.5, 2.0),
    origin_lps: Tuple[float, float, float] = (-48.0, -48.0, 0.0),
    frame_uid: str = "1.2.3.4.5.100",
    series_uid: str = "1.2.3.4.5.200",
    ww: float = 80.0,
    wl: float = 40.0,
) -> vtkImageData:
    arr = np.full(shape, 35, dtype=np.int16)
    geom = VolumeGeometry.create(
        spacing=list(spacing),
        origin_lps=list(origin_lps),
        direction_lps=(1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0),
    )
    meta = {
        "Modality": "CT",
        "FrameOfReferenceUID": frame_uid,
        "SeriesInstanceUID": series_uid,
        "WindowWidth": ww,
        "WindowCenter": wl,
    }
    bundle = VolumeBundle(
        series_key=series_uid,
        series_uid=series_uid,
        np_array=arr,
        geometry=geom,
        metadata=meta,
    )
    return bundle.vtk_image


def _criar_renderers_2d_offscreen(w: int = 320, h: int = 320) -> Tuple[dict[str, Any], List[vtkRenderWindow]]:
    rws: List[vtkRenderWindow] = []
    renderers: dict[str, Any] = {}
    for nome in ("Axial", "Coronal", "Sagital"):
        rw = vtkRenderWindow()
        rw.SetOffScreenRendering(True)
        rw.SetSize(w, h)
        rnd = vtkRenderer()
        rw.AddRenderer(rnd)
        renderers[nome] = rnd
        rws.append(rw)
    return renderers, rws


def _fechar_main_window(win: Any, qapp: QApplication) -> None:
    try:
        visoes = getattr(getattr(win, "coordenador_exibicao", None), "widget_layout_ativo", None)
        for q in getattr(visoes, "visoes", {}).values():
            try:
                q.interactor.Finalize()
            except Exception:
                pass
    finally:
        win.close()
        win.deleteLater()
        qapp.processEvents()


def _gravar_serie_dcm(
    pasta: Path,
    *,
    prefixo: str,
    series_uid: str,
    series_num: int,
    desc: str,
    kernel: str = "",
    protocol: str = "",
    img_type: Any = None,
    n_fatias: int = 6,
    hu_raw: int = 1064,
    ww: float = 80.0,
    wl: float = 40.0,
) -> List[str]:
    pasta.mkdir(parents=True, exist_ok=True)
    arquivos: List[str] = []
    for idx in range(n_fatias):
        arq = pasta / f"{prefixo}_{idx:02d}.dcm"
        fm = FileMetaDataset()
        fm.MediaStorageSOPClassUID = pydicom.uid.CTImageStorage
        fm.MediaStorageSOPInstanceUID = generate_uid()
        fm.TransferSyntaxUID = ExplicitVRLittleEndian

        ds = FileDataset(str(arq), {}, file_meta=fm, preamble=b"\x00" * 128)
        ds.SOPClassUID = fm.MediaStorageSOPClassUID
        ds.SOPInstanceUID = fm.MediaStorageSOPInstanceUID
        ds.StudyInstanceUID = "1.2.826.0.1.3680043.8.498.9100"
        ds.SeriesInstanceUID = series_uid
        ds.FrameOfReferenceUID = "1.2.826.0.1.3680043.8.498.9101"
        ds.Modality = "CT"
        ds.SeriesDescription = desc
        if protocol:
            ds.ProtocolName = protocol
        if kernel:
            ds.ConvolutionKernel = kernel
        if img_type is not None:
            ds.ImageType = img_type
        ds.BodyPartExamined = "HEAD"
        ds.SeriesNumber = series_num
        ds.InstanceNumber = idx + 1
        ds.PatientName = "PACIENTE^CRANIO"
        ds.Rows, ds.Columns = 64, 64
        ds.SamplesPerPixel = 1
        ds.PhotometricInterpretation = "MONOCHROME2"
        ds.BitsAllocated = 16
        ds.BitsStored = 12
        ds.HighBit = 11
        ds.PixelRepresentation = 0
        ds.RescaleSlope = 1.0
        ds.RescaleIntercept = -1024.0
        ds.PixelSpacing = [1.0, 1.0]
        ds.SliceThickness = 2.0
        ds.ImageOrientationPatient = [1.0, 0.0, 0.0, 0.0, 1.0, 0.0]
        ds.ImagePositionPatient = [-32.0, -32.0, float(idx * 2.0)]
        ds.WindowWidth = ww
        ds.WindowCenter = wl
        ds.PixelData = np.full((64, 64), hu_raw, dtype=np.uint16).tobytes()
        ds.save_as(str(arq), enforce_file_format=True)
        arquivos.append(str(arq))
    return arquivos


def test_camera_watchdog_2d_recupera_anomalias_e_preserva_zoom_pan_legitimos(caplog: Any) -> None:
    bootstrap_vtk_factories()
    caplog.set_level(logging.DEBUG, logger="navegacao.camera_watchdog")
    renderers, _rws = _criar_renderers_2d_offscreen(320, 320)
    vol1 = _criar_volume_vtk(origin_lps=(-48.0, -48.0, 0.0), frame_uid="1.2.3.1", series_uid="1.2.3.10")

    nav = Navegador2D()
    nav.configurar_mpr(vol1, renderers)

    # 1. Zoom e Pan legítimos na mesma série NÃO devem ser resetados
    cam_ax = renderers["Axial"].GetActiveCamera()
    escala_ini = float(cam_ax.GetParallelScale())
    fp_ini = cam_ax.GetFocalPoint()
    cam_ax.SetParallelScale(escala_ini * 0.55)
    cam_ax.SetFocalPoint(fp_ini[0] + 6.0, fp_ini[1] - 4.0, fp_ini[2])
    cam_ax.SetPosition(fp_ini[0] + 6.0, fp_ini[1] - 4.0, fp_ini[2] - 500.0)
    renderers["Axial"].ResetCameraClippingRange()

    assert nav.validar_e_corrigir_camera(contexto="navegacao_normal") == []
    assert float(cam_ax.GetParallelScale()) == pytest.approx(escala_ini * 0.55)
    assert float(cam_ax.GetFocalPoint()[0]) == pytest.approx(fp_ini[0] + 6.0)

    # 2. FocalPoint fora dos bounds -> auto-reset + log DEBUG
    cam_ax.SetFocalPoint(fp_ini[0] + 1500.0, fp_ini[1], fp_ini[2])
    corrigidas = nav.validar_e_corrigir_camera("Axial", contexto="teste_fp")
    assert corrigidas == ["Axial"]
    assert float(cam_ax.GetParallelScale()) == pytest.approx(escala_ini)
    assert any("focal_point_fora_dos_bounds" in r.message for r in caplog.records)

    # 3. ParallelScale degenerado (0, NaN, inf, 10000) -> auto-reset em todos os casos
    for escala_ruim in (0.0, float("nan"), float("inf"), 10000.0):
        cam_cor = renderers["Coronal"].GetActiveCamera()
        cam_cor.SetParallelScale(escala_ruim)
        assert nav.validar_e_corrigir_camera("Coronal", contexto="teste_ps") == ["Coronal"]
        assert float(cam_cor.GetParallelScale()) == pytest.approx(nav._escala_inicial_por_visao["Coronal"])

    # 4. ClippingRange inválido / não engloba distância -> auto-reset
    cam_sag = renderers["Sagital"].GetActiveCamera()
    cam_sag.SetClippingRange(5000.0, 6000.0)
    assert nav.validar_e_corrigir_camera("Sagital", contexto="teste_clip") == ["Sagital"]
    c_near, c_far = cam_sag.GetClippingRange()
    pos_s, fp_s = cam_sag.GetPosition(), cam_sag.GetFocalPoint()
    dist_s = float(np.linalg.norm(np.array(pos_s) - np.array(fp_s)))
    assert c_near < dist_s < c_far

    # 5. Tamanho inicial provisório (widget 0x0 no init) resolvido no resize válido
    renderers["Axial"].GetRenderWindow().SetSize(400, 300)
    nav._init_size_provisional["Axial"] = True
    assert nav.validar_e_corrigir_camera("Axial", contexto="resize_pos_provisorio") == ["Axial"]
    assert nav._init_size_provisional["Axial"] is False

    # 6. Troca para série com FrameOfReferenceUID diferente / origem distante + Reslice oblíquo residual
    nav.planos["Axial"].SetNormal(0.3, 0.3, 0.9)
    vol2 = _criar_volume_vtk(
        shape=(32, 96, 96),
        spacing=(2.0, 2.0, 2.5),
        origin_lps=(-400.0, 200.0, -500.0),
        frame_uid="1.2.3.99",
        series_uid="1.2.3.20",
    )
    nav.update_volume_data(vol2)
    assert tuple(round(v, 3) for v in nav.planos["Axial"].GetNormal()) == (0.0, 0.0, 1.0)
    assert nav._volume_sig_por_visao["Axial"].series_uid == "1.2.3.20"
    assert float(cam_ax.GetFocalPoint()[2]) == pytest.approx(vol2.GetCenter()[2])


def test_camera_watchdog_3d_recupera_anomalias_e_preserva_orbita_valida() -> None:
    bootstrap_vtk_factories()
    rw = vtkRenderWindow()
    rw.SetOffScreenRendering(True)
    rw.SetSize(300, 300)
    rnd = vtkRenderer()
    rw.AddRenderer(rnd)

    vol1 = _criar_volume_vtk(origin_lps=(-48.0, -48.0, 0.0), frame_uid="1.2.3.1", series_uid="1.2.3.10")
    nav3d = Navegador3D()
    nav3d.configurar_3d(vol1, rnd)

    # Órbita legítima na mesma série não é resetada
    cam = rnd.GetActiveCamera()
    pos_custom = (vol1.GetCenter()[0] + 220.0, vol1.GetCenter()[1] + 220.0, vol1.GetCenter()[2] + 80.0)
    cam.SetPosition(*pos_custom)
    rnd.ResetCameraClippingRange()
    assert nav3d.validar_e_corrigir_camera(contexto="orbita_valida") is False
    assert cam.GetPosition()[0] == pytest.approx(pos_custom[0])

    # FocalPoint fora dos bounds -> corrige automaticamente
    cam.SetFocalPoint(3000.0, -3000.0, 3000.0)
    assert nav3d.validar_e_corrigir_camera(contexto="fp_3d_ruim") is True
    assert cam.GetFocalPoint()[0] == pytest.approx(vol1.GetCenter()[0])

    # Troca para volume com outra geometria/FoR -> corrige via update_volume_data
    vol2 = _criar_volume_vtk(
        origin_lps=(-350.0, -350.0, -300.0),
        frame_uid="1.2.3.99",
        series_uid="1.2.3.30",
    )
    nav3d.update_volume_data(vol2)
    assert cam.GetFocalPoint()[2] == pytest.approx(vol2.GetCenter()[2])


def test_primeira_carga_fria_prioriza_partes_moles_isola_prefetch_e_sincroniza_no_primeiro_clique(
    qapp: QApplication, tmp_path: Path, caplog: Any
) -> None:
    """
    Cenário completo de pasta real mista (`Cranio OSSO` vem alfabeticamente antes de `Cranio S/C`):
    1. Scan detecta `#1 Topogram`, `#4 Cranio OSSO` (`H70h`) e `#3 Cranio S/C` (`H31s`, com `ProtocolName` mencionando OSSO).
    2. A 1ª carga fria (`coordenador_navegacao is None`) abre `#3 Cranio S/C` primeiro, destaca no Study Browser,
       grava W:80/L:40 nos 3 viewports (`Axial`, `Coronal`, `Sagital`) logo no 1º render e registra em `logger.info`.
    3. Prefetch da série `#4 Cranio OSSO` em background NÃO contamina `ViewerStore` nem `vtkImageProperty` ativo.
    4. Um único clique (`itemClicked`) em `#4 Cranio OSSO` e depois em `#3 Cranio S/C` sincroniza o W/L real no 1º clique.
    """
    from interface import MainWindow

    caplog.set_level(logging.INFO, logger="controladores.sincronizacao_exibicao")

    # ProtocolName com "OSSO" não deve contaminar série cujo SeriesDescription/Kernel é de partes moles!
    d_soft = inferir_janelamento_ct(
        {
            "Modality": "CT",
            "SeriesDescription": "Cranio S/C",
            "ProtocolName": "ROTINA CRANIO + OSSO",
            "ConvolutionKernel": "H31s",
            "BodyPartExamined": "HEAD",
        }
    )
    assert (d_soft.window_width, d_soft.window_level) == (80.0, 40.0)

    suid_osso = "1.2.826.0.1.3680043.8.498.9904"
    suid_soft = "1.2.826.0.1.3680043.8.498.9903"
    suid_scout = "1.2.826.0.1.3680043.8.498.9901"

    _gravar_serie_dcm(
        tmp_path / "s_osso",
        prefixo="osso",
        series_uid=suid_osso,
        series_num=4,
        desc="Cranio OSSO",
        kernel="H70h",
        ww=80.0,
        wl=40.0,
        hu_raw=1824,
    )
    _gravar_serie_dcm(
        tmp_path / "s_soft",
        prefixo="soft",
        series_uid=suid_soft,
        series_num=3,
        desc="Cranio S/C",
        kernel="H31s",
        protocol="ROTINA CRANIO + OSSO",
        ww=2000.0,
        wl=1000.0,
        hu_raw=1064,
    )
    _gravar_serie_dcm(
        tmp_path / "s_scout",
        prefixo="scout",
        series_uid=suid_scout,
        series_num=1,
        desc="Topogram Cranio",
        img_type=["ORIGINAL", "PRIMARY", "LOCALIZER"],
        n_fatias=2,
    )

    series = CarregadorPastasDicom().escanear_pasta(str(tmp_path))
    assert len(series) == 3
    escolhida = selecionar_serie_inicial_preferencial(series)
    assert escolhida["Description"] == "Cranio S/C"
    assert str(escolhida["Number"]) == "3"

    win: Any = MainWindow()
    try:
        win.resize(1366, 768)
        win.show()
        qapp.processEvents()
        assert win.coordenador_navegacao is None

        win.diretorio_ativo = str(tmp_path)
        win.series_carregadas = series
        win.store.set_series_list(str(tmp_path), series)
        win.gerenciador_arquivos._iniciar_carregamento_primeira_serie(series, "Carregando série...")

        deadline = time.perf_counter() + 8.0
        while win.coordenador_navegacao is None and time.perf_counter() < deadline:
            qapp.processEvents()
            time.sleep(0.01)
        for _ in range(12):
            qapp.processEvents()
            time.sleep(0.01)

        assert win.coordenador_navegacao is not None
        assert win.store.active_series_id == escolhida["SeriesID"]
        cur_item = win.list_series.currentItem()
        assert cur_item is not None and cur_item.data()["id"] == escolhida["SeriesID"]

        nav2d = win.coordenador_navegacao.navegador_2d
        for plano in ("Axial", "Coronal", "Sagital"):
            prop = nav2d.atores[plano].GetProperty()
            assert float(prop.GetColorWindow()) == pytest.approx(80.0)
            assert float(prop.GetColorLevel()) == pytest.approx(40.0)
        assert (win.store.window_width, win.store.window_level) == pytest.approx((80.0, 40.0))
        assert any(
            "Cranio S/C" in r.message and "vtkImageProperty=[" in r.message and "Axial:80/40" in r.message
            for r in caplog.records
        )

        # Prefetch em background da série OSSO NÃO contamina o viewport ativo nem a store!
        serie_osso = next(s for s in series if s["Description"] == "Cranio OSSO")
        res_osso = CarregadorDicom().carregar_serie(
            serie_osso["Files"], series_id=serie_osso["SeriesID"], is_prefetch=True
        )
        assert (res_osso[3]["WindowWidth"], res_osso[3]["WindowCenter"]) == pytest.approx((2500.0, 500.0))
        win.gerenciador_arquivos.prefetch.on_prefetch_concluido(res_osso, serie_osso["SeriesID"])
        qapp.processEvents()

        assert win.store.active_series_id == escolhida["SeriesID"]
        assert (win.store.window_width, win.store.window_level) == pytest.approx((80.0, 40.0))
        for plano in ("Axial", "Coronal", "Sagital"):
            prop = nav2d.atores[plano].GetProperty()
            assert float(prop.GetColorWindow()) == pytest.approx(80.0)
            assert float(prop.GetColorLevel()) == pytest.approx(40.0)

        # 1º clique único (itemClicked) em #4 Cranio OSSO sincroniza W:2500 / L:500 no 1º clique!
        idx_osso = next(
            i for i in range(win.list_series.count())
            if win.list_series.item(i).data()["id"] == serie_osso["SeriesID"]
        )
        tree_osso = win.list_series._series_items[idx_osso]
        super(type(win.list_series), win.list_series).itemClicked.emit(tree_osso, 0)
        for _ in range(8):
            qapp.processEvents()
            time.sleep(0.005)
        assert win.store.active_series_id == serie_osso["SeriesID"]
        for plano in ("Axial", "Coronal", "Sagital"):
            prop = nav2d.atores[plano].GetProperty()
            assert float(prop.GetColorWindow()) == pytest.approx(2500.0)
            assert float(prop.GetColorLevel()) == pytest.approx(500.0)

        # 1º clique único de volta em #3 Cranio S/C restaura W:80 / L:40 no 1º clique!
        idx_soft = next(
            i for i in range(win.list_series.count())
            if win.list_series.item(i).data()["id"] == escolhida["SeriesID"]
        )
        tree_soft = win.list_series._series_items[idx_soft]
        super(type(win.list_series), win.list_series).itemClicked.emit(tree_soft, 0)
        for _ in range(8):
            qapp.processEvents()
            time.sleep(0.005)
        assert win.store.active_series_id == escolhida["SeriesID"]
        for plano in ("Axial", "Coronal", "Sagital"):
            prop = nav2d.atores[plano].GetProperty()
            assert float(prop.GetColorWindow()) == pytest.approx(80.0)
            assert float(prop.GetColorLevel()) == pytest.approx(40.0)
    finally:
        _fechar_main_window(win, qapp)
