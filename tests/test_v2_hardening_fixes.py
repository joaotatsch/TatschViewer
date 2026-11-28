# -*- coding: utf-8 -*-
"""
Testes de regressão unificados da rodada de hardening v2.0:
1. Conclusão pós-100% sem bloqueio modal (`QProgressDialog` fechado/destruído + `TaskRunner` sem race).
2. Janelamento inicial automático aplicado na 1ª exibição `3-up-1plus2` sem cliques extras.
3. Selos SVG de silhueta de mouse pintada (`mouse_left`, `mouse_middle`, `mouse_right`) no lugar de `E`/`D`/`M`.
4. Posicionamento inferior do HUD no corte sagital (`Loc: ...`) com folga segura da borda inferior.
"""
from __future__ import annotations

import time
from pathlib import Path
from typing import Any, List

import numpy as np
import pydicom
import pytest
from pydicom.dataset import FileDataset, FileMetaDataset
from pydicom.uid import ExplicitVRLittleEndian, generate_uid
from PyQt6.QtWidgets import QApplication, QProgressDialog

import ui.multi_button_tool as multi_button_tool
from carregamento.carregamento_dicom import CarregadorDicom
from core.navigation_bindings import preset_config
from core.task_runner import TaskContext, TaskRunner
from core.vtk_bootstrap import bootstrap_vtk_factories
from ui.toolbar_icons import obter_svg_renderer_toolbar


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    bootstrap_vtk_factories()
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    assert isinstance(app, QApplication)
    return app


def _gravar_ct_cranio_sintetica(pasta: Path, n_fatias: int = 8) -> List[str]:
    arquivos: List[str] = []
    suid = "1.2.826.0.1.3680043.8.498.7771"
    ser_uid = "1.2.826.0.1.3680043.8.498.7772"
    for idx in range(n_fatias):
        arq = pasta / f"ct_{idx:02d}.dcm"
        fm = FileMetaDataset()
        fm.MediaStorageSOPClassUID = pydicom.uid.CTImageStorage
        fm.MediaStorageSOPInstanceUID = generate_uid()
        fm.TransferSyntaxUID = ExplicitVRLittleEndian

        ds = FileDataset(str(arq), {}, file_meta=fm, preamble=b"\x00" * 128)
        ds.SOPClassUID = fm.MediaStorageSOPClassUID
        ds.SOPInstanceUID = fm.MediaStorageSOPInstanceUID
        ds.StudyInstanceUID = suid
        ds.SeriesInstanceUID = ser_uid
        ds.SeriesDescription = "TC CRANIO 2MM"
        ds.BodyPartExamined = "HEAD"
        ds.ConvolutionKernel = "H31s"
        ds.Modality = "CT"
        ds.SeriesNumber = 1
        ds.InstanceNumber = idx + 1
        ds.PatientName = "PACIENTE^CT"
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
        px = np.full((64, 64), 1060, dtype=np.uint16)  # ~+36 HU (parênquima cerebral)
        ds.PixelData = px.tobytes()
        ds.save_as(str(arq), enforce_file_format=True)
        arquivos.append(str(arq))
    return arquivos


def test_progresso_pos_100_fecha_sem_bloquear_e_task_runner_sem_race(qapp: QApplication) -> None:
    """Garante fechamento imediato do diálogo de progresso ao concluir 100% sem exigir clique no X."""
    from interface import MainWindow

    # 1. TaskRunner: tarefas instantâneas (0 ms) nunca perdem on_finished
    runner = TaskRunner()
    recebidos: List[int] = []
    for i in range(10):
        def _instant(_ctx: TaskContext, v: int = i) -> int:
            return v

        runner.submit(_instant, name=f"instant_{i}", on_finished=lambda r: recebidos.append(int(r)))
    deadline = time.perf_counter() + 3.0
    while len(recebidos) < 10 and time.perf_counter() < deadline:
        qapp.processEvents()
        time.sleep(0.005)
    assert sorted(recebidos) == list(range(10))

    # 2. Fluxo real de _submeter_tarefa_io + _atualizar_dialogo_progresso na MainWindow
    win: Any = MainWindow()
    try:
        win.resize(1200, 760)
        win.show()
        qapp.processEvents()

        ga = win.gerenciador_arquivos
        concluido: List[str] = []
        ga.sinal_progresso_escanear.emit(0, 100)
        qapp.processEvents()
        assert win.progresso_dialog is not None
        assert win.progresso_dialog.minimumDuration() == 0

        def _worker(ctx: TaskContext) -> str:
            ctx.report_progress(50, 100, force=True)
            ctx.report_progress(100, 100, force=True)
            return "ok"

        ga._submeter_tarefa_io(
            _worker,
            nome="scan_rapido_teste",
            on_ok=lambda r: concluido.append(str(r)),
            msg_cancel="cancel",
            titulo_erro="erro",
            prefixo_erro="erro",
            progresso_signal=ga.sinal_progresso_escanear,
        )

        deadline = time.perf_counter() + 3.0
        while not concluido and time.perf_counter() < deadline:
            qapp.processEvents()
            time.sleep(0.01)
        qapp.processEvents()

        assert concluido == ["ok"]
        assert win.progresso_dialog is None

        # Um sinal tardio de 100% após o término NÃO pode reabrir um QProgressDialog modal zumbi!
        ga.sinal_progresso_escanear.emit(100, 100)
        qapp.processEvents()
        assert win.progresso_dialog is None
        visiveis = [w for w in QApplication.topLevelWidgets() if isinstance(w, QProgressDialog) and w.isVisible()]
        assert visiveis == []
        assert QApplication.overrideCursor() is None
    finally:
        for q in win.coordenador_exibicao.widget_layout_ativo.visoes.values():
            try:
                q.interactor.Finalize()
            except Exception:
                pass
        win.close()
        win.deleteLater()
        qapp.processEvents()


def test_janelamento_inicial_primeira_exibicao_3up_e_hud_sagital(qapp: QApplication, tmp_path: Path) -> None:
    """
    Valida que na primeira abertura de uma TC de crânio:
    - O auto-windowing (`W: 80 / L: 40`) é aplicado imediatamente nos 3 viewports do `3-up-1plus2`
      sem nenhum clique extra na imagem e com 3D lazy oculto.
    - O HUD inferior no corte sagital (`Loc: ...`) possui margem segura (`y >= 16 px`) da borda inferior.
    """
    from interface import MainWindow

    arquivos = _gravar_ct_cranio_sintetica(tmp_path, n_fatias=8)
    resultado = CarregadorDicom().carregar_serie(arquivos, series_id="ct_brain_1st", ignorar_cache=True)
    assert resultado[3]["WindowWidth"] == pytest.approx(80.0)
    assert resultado[3]["WindowCenter"] == pytest.approx(40.0)

    win: Any = MainWindow()
    try:
        win.resize(1366, 768)
        win.show()
        qapp.processEvents()

        win.series_carregadas = [
            {
                "SeriesID": "ct_brain_1st",
                "Files": arquivos,
                "Directory": str(tmp_path),
                "Description": "TC CRANIO 2MM",
                "Number": "1",
                "Modality": "CT",
                "NumFrames": len(arquivos),
            }
        ]
        win.gerenciador_arquivos.on_carregamento_concluido(resultado, "ct_brain_1st")
        qapp.processEvents()

        # Layout 3-up-1plus2 sem 3D inicializado
        assert win.store.layout_mode == "3-up-1plus2"
        assert win.coordenador_exibicao.widget_layout_ativo.visoes["3D"].isHidden() is True
        assert getattr(win.coordenador_navegacao, "_3d_inicializado", False) is False

        nav2d = win.coordenador_navegacao.navegador_2d
        for plano in ("Axial", "Coronal", "Sagital"):
            prop = nav2d.atores[plano].GetProperty()
            assert float(prop.GetColorWindow()) == pytest.approx(80.0)
            assert float(prop.GetColorLevel()) == pytest.approx(40.0)
            bl_txt = nav2d.bottom_left_actors[plano].GetInput() or ""
            assert "W: 80  L: 40" in bl_txt
            assert "Loc:" in bl_txt

        # Separação vertical estrita entre bússola 'I' inferior e HUD 'Im.../Loc:' no Sagital
        sag_bl_pos = nav2d.bottom_left_actors["Sagital"].GetPositionCoordinate().GetValue()
        sag_base_pos = nav2d.bussola_actors["Sagital"]["base"].GetPositionCoordinate().GetValue()
        assert float(sag_base_pos[1]) >= 4.0
        assert float(sag_bl_pos[1]) >= float(sag_base_pos[1]) + 18.0
    finally:
        for q in win.coordenador_exibicao.widget_layout_ativo.visoes.values():
            try:
                q.interactor.Finalize()
            except Exception:
                pass
        win.close()
        win.deleteLater()
        qapp.processEvents()


def test_toolbar_icones_svg_mouse_pintado_substituem_selos_letras(qapp: QApplication) -> None:
    """Confirma substituição dos selos `E`/`D`/`M` pelos SVGs reais de silhueta de mouse pintada."""
    from interface import MainWindow

    assert not hasattr(multi_button_tool, "_badge_letter")
    for svg_key in ("mouse_left", "mouse_middle", "mouse_right"):
        rnd = obter_svg_renderer_toolbar(svg_key)
        assert rnd is not None and rnd.isValid()

    win: Any = MainWindow()
    try:
        win.store.set_navigation_config(preset_config("radiant"), persist=False)
        win.resize(1366, 768)
        win.show()
        qapp.processEvents()

        ctrl = win.mouse_tool_controller
        assert ctrl.btn_window_level.bound_mouse_svg_keys == ("mouse_left",)
        assert ctrl.btn_zoom.bound_mouse_svg_keys == ("mouse_right",)
        assert ctrl.btn_pan.bound_mouse_svg_keys == ("mouse_middle",)
        assert ctrl.btn_window_level.width() >= 95  # espaço confortável para ícone, texto 'Janela', mouse SVG e seta '▾'

        # Renderiza os 3 botões e confirma presença dos pixels coloridos dos botões do mouse
        for btn, rgb_alvo in (
            (ctrl.btn_window_level, (0, 168, 255)),   # azul botão esquerdo
            (ctrl.btn_zoom, (245, 158, 11)),          # âmbar botão direito
            (ctrl.btn_pan, (16, 185, 129)),           # verde botão do meio
        ):
            img = btn.grab().toImage()
            assert not img.isNull()
            encontrou_cor = False
            for y in range(img.height() // 2, img.height()):
                for x in range(img.width() // 2, img.width()):
                    c = img.pixelColor(x, y)
                    if (
                        abs(c.red() - rgb_alvo[0]) <= 45
                        and abs(c.green() - rgb_alvo[1]) <= 45
                        and abs(c.blue() - rgb_alvo[2]) <= 45
                    ):
                        encontrou_cor = True
                        break
                if encontrou_cor:
                    break
            assert encontrou_cor, f"Botão {btn.objectName()} não renderizou destaque SVG {rgb_alvo}"
    finally:
        for q in win.coordenador_exibicao.widget_layout_ativo.visoes.values():
            try:
                q.interactor.Finalize()
            except Exception:
                pass
        win.close()
        win.deleteLater()
        qapp.processEvents()


def test_primeira_carga_fria_cranio_osso_aplica_auto_windowing_sem_segundo_clique(
    qapp: QApplication, tmp_path: Path
) -> None:
    """
    Regressão da 1ª carga fria (`coordenador_navegacao is None`):
    - Série `#4 Cranio OSSO` com `ConvolutionKernel='H70h'` e tags DICOM originais `80/40`
      deve abrir imediatamente com `W: 2500 / L: 500` nos 3 viewports, `IndicadorJanelamento2D`,
      HUD `bottom_left_actors` e `ViewerStore`, sem depender de `default_preset` genérico nem
      de clicar novamente na série.
    - Também valida recomputação/preservação de `auto_windowing` ao ler de `cache_raw`.
    """
    from interface import MainWindow

    arquivos: List[str] = []
    suid = "1.2.826.0.1.3680043.8.498.8801"
    ser_uid = "1.2.826.0.1.3680043.8.498.8802"
    for idx in range(8):
        arq = tmp_path / f"osso_{idx:02d}.dcm"
        fm = FileMetaDataset()
        fm.MediaStorageSOPClassUID = pydicom.uid.CTImageStorage
        fm.MediaStorageSOPInstanceUID = generate_uid()
        fm.TransferSyntaxUID = ExplicitVRLittleEndian
        ds = FileDataset(str(arq), {}, file_meta=fm, preamble=b"\x00" * 128)
        ds.SOPClassUID = fm.MediaStorageSOPClassUID
        ds.SOPInstanceUID = fm.MediaStorageSOPInstanceUID
        ds.StudyInstanceUID = suid
        ds.SeriesInstanceUID = ser_uid
        ds.SeriesDescription = "Cranio OSSO"
        ds.BodyPartExamined = "HEAD"
        ds.ConvolutionKernel = "H70h"
        ds.Modality = "CT"
        ds.SeriesNumber = 4
        ds.InstanceNumber = idx + 1
        ds.PatientName = "PACIENTE^OSSO"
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
        ds.WindowWidth = 80
        ds.WindowCenter = 40
        ds.PixelData = np.full((64, 64), 1924, dtype=np.uint16).tobytes()
        ds.save_as(str(arq), enforce_file_format=True)
        arquivos.append(str(arq))

    carregador = CarregadorDicom()
    resultado = carregador.carregar_serie(arquivos, series_id="ct_osso_1st", ignorar_cache=True)
    assert resultado[3]["WindowWidth"] == pytest.approx(2500.0)
    assert resultado[3]["WindowCenter"] == pytest.approx(500.0)
    assert resultado[3]["AutoWindowPreset"] == "osso"

    prefixo = carregador._caminho_cache_raw(arquivos, "ct_osso_1st")
    carregador.salvar_cache_raw(
        resultado[2],
        [1.0, 1.0, 2.0],
        resultado[0].GetOrigin(),
        (1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0),
        resultado[3],
        prefixo,
    )
    deadline_cache = time.perf_counter() + 3.0
    while not (Path(prefixo + ".json").exists() and Path(prefixo + ".raw").exists()) and time.perf_counter() < deadline_cache:
        time.sleep(0.02)
    resultado_cache = carregador.carregar_serie(arquivos, series_id="ct_osso_1st", ignorar_cache=False)
    assert resultado_cache[3]["WindowWidth"] == pytest.approx(2500.0)
    assert resultado_cache[3]["WindowCenter"] == pytest.approx(500.0)

    win: Any = MainWindow()
    try:
        win.resize(1366, 768)
        win.show()
        qapp.processEvents()
        assert win.coordenador_navegacao is None

        win.series_carregadas = [
            {
                "SeriesID": "ct_osso_1st",
                "Files": arquivos,
                "Directory": str(tmp_path),
                "Description": "Cranio OSSO",
                "Number": "4",
                "Modality": "CT",
                "NumFrames": len(arquivos),
            }
        ]
        win.gerenciador_arquivos.on_carregamento_concluido(resultado, "ct_osso_1st")
        for _ in range(10):
            qapp.processEvents()
            time.sleep(0.01)

        assert win.store.window_width == pytest.approx(2500.0)
        assert win.store.window_level == pytest.approx(500.0)
        assert win.coordenador_navegacao is not None
        nav2d = win.coordenador_navegacao.navegador_2d
        for plano in ("Axial", "Coronal", "Sagital"):
            prop = nav2d.atores[plano].GetProperty()
            assert float(prop.GetColorWindow()) == pytest.approx(2500.0)
            assert float(prop.GetColorLevel()) == pytest.approx(500.0)
            assert "W: 2500" in str(nav2d.indicadores[plano].text_actor.GetInput() or "")
            assert "W: 2500  L: 500" in str(nav2d.bottom_left_actors[plano].GetInput() or "")
    finally:
        for q in win.coordenador_exibicao.widget_layout_ativo.visoes.values():
            try:
                q.interactor.Finalize()
            except Exception:
                pass
        win.close()
        win.deleteLater()
        qapp.processEvents()
