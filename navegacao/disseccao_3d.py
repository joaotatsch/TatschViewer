# -*- coding: utf-8 -*-
"""
Orquestração de Dissecção 3D (Caixa de Recorte VTK multi-viewport e Bisturi volumétrico).
Isola criação de `vtkBoxWidget2` e execução de corte `OperadorBisturi` na camada `navegacao/`.
"""
from __future__ import annotations

import logging
from typing import Any, Callable, Dict, Tuple

from vtkmodules.vtkCommonCore import vtkCommand
from vtkmodules.vtkCommonDataModel import vtkImageData, vtkPolyData
from vtkmodules.vtkInteractionWidgets import vtkBoxWidget2, vtkWidgetEvent
from vtkmodules.vtkRenderingCore import vtkActor2D, vtkCoordinate, vtkPolyDataMapper2D

from core.task_runner import TaskContext, TaskRunner

logger = logging.getLogger(__name__)


def criar_overlay_bisturi_2d() -> Tuple[vtkPolyData, vtkPolyDataMapper2D, vtkCoordinate, vtkActor2D]:
    """Cria o pipeline 2D em coordenadas de display para o contorno interativo do Bisturi 3D."""
    poly = vtkPolyData()
    mapper2d = vtkPolyDataMapper2D()
    mapper2d.SetInputData(poly)

    coord = vtkCoordinate()
    coord.SetCoordinateSystemToDisplay()
    mapper2d.SetTransformCoordinate(coord)

    actor = vtkActor2D()
    actor.SetMapper(mapper2d)
    actor.GetProperty().SetColor(1.0, 1.0, 0.0)
    actor.GetProperty().SetLineWidth(2.0)
    return poly, mapper2d, coord, actor


def sincronizar_crop_widgets_2d(
    nav: Any,
    visoes: Dict[str, Any],
    ativo: bool,
    render_callback: Callable[[Any, Any], None],
) -> None:
    """
    Sincroniza a representação da caixa de recorte 3D (`vtkBoxRepresentation`) nos viewports 2D
    (`Axial`, `Coronal`, `Sagital`) criando `vtkBoxWidget2` sob demanda.
    """
    nav3d = getattr(nav, "navegador_3d", None)
    if nav3d is None:
        return

    if hasattr(nav3d, "mostrar_caixa_recorte"):
        nav3d.mostrar_caixa_recorte(ativo)

    rep_compartilhada = getattr(nav3d, "crop_representation", None)
    if rep_compartilhada is None:
        return

    if not hasattr(nav3d, "crop_obs_id"):
        if hasattr(nav3d, "crop_widget") and nav3d.crop_widget:
            nav3d.crop_obs_id = nav3d.crop_widget.AddObserver("InteractionEvent", render_callback)

    nav2d = getattr(nav, "navegador_2d", None)
    if nav2d is not None:
        if not hasattr(nav2d, "crop_widgets"):
            nav2d.crop_widgets = {}

        for nome in ("Axial", "Coronal", "Sagital"):
            if nome not in visoes:
                continue
            quad = visoes[nome]
            if not quad.isHidden() and hasattr(quad, "garantir_interactor_inicializado"):
                quad.garantir_interactor_inicializado()
            if nome not in nav2d.crop_widgets:
                bw = vtkBoxWidget2()
                translator = bw.GetEventTranslator()
                translator.SetTranslation(vtkCommand.RightButtonPressEvent, vtkWidgetEvent.NoEvent)
                translator.SetTranslation(vtkCommand.RightButtonReleaseEvent, vtkWidgetEvent.NoEvent)
                bw.SetInteractor(quad.interactor)
                bw.SetRepresentation(rep_compartilhada)
                bw.SetRotationEnabled(False)
                bw.AddObserver(vtkCommand.InteractionEvent, render_callback)
                nav2d.crop_widgets[nome] = bw

            if ativo:
                nav2d.crop_widgets[nome].EnabledOn()
            else:
                nav2d.crop_widgets[nome].EnabledOff()

    render_callback(None, None)


def executar_corte_bisturi(coordenador: Any, cortar_fora: bool = False) -> None:
    """Coleta os pontos do contorno, executa `OperadorBisturi` via `TaskRunner` e atualiza os mappers."""
    if not hasattr(coordenador, "pontos_corte") or len(coordenador.pontos_corte) < 3:
        return
    if coordenador.renderer_corte is None:
        return

    if coordenador.navegador_3d.volume_ator is None:
        coordenador.garantir_3d_inicializado()

    volume_atual = (
        coordenador.navegador_3d.volume_ator.GetMapper().GetInput()
        if coordenador.navegador_3d.volume_ator is not None
        else coordenador.navegador_2d.volume_ativo
    )
    if volume_atual is None:
        return

    if not hasattr(coordenador, "volume_original_bisturi"):
        coordenador.volume_original_bisturi = vtkImageData()
        coordenador.volume_original_bisturi.DeepCopy(volume_atual)

    from manipulacao_da_imagem.bisturi import OperadorBisturi

    win = coordenador.viewer_host if coordenador.viewer_host is not None else coordenador.parent()
    prop_dicom = getattr(win, "_prop_dicom_ref", None) if win else None
    is_mr = isinstance(prop_dicom, dict) and prop_dicom.get("Modality", "") == "MR"
    bg_val = 0 if is_mr else -1024
    manter_interior = cortar_fora
    pontos_snapshot = list(coordenador.pontos_corte)
    renderer_snapshot = coordenador.renderer_corte

    def _finalizar_corte(novo_volume: Any) -> None:
        if win and hasattr(win, "on_cursor_espera"):
            win.on_cursor_espera(False)
        if novo_volume is None:
            return
        coordenador._vtk_image_ref = novo_volume
        coordenador.navegador_2d.update_volume_data(novo_volume)
        coordenador.navegador_3d.update_volume_data(novo_volume)
        coordenador.limpar_bisturi_todas_telas(render=True)
        if win and hasattr(win, "on_status_mensagem"):
            win.on_status_mensagem("Corte 3D (Bisturi) aplicado com sucesso.")

    runner = getattr(win, "task_runner", None) if win else None
    if isinstance(runner, TaskRunner):
        if win and hasattr(win, "on_cursor_espera"):
            win.on_cursor_espera(True)
        if win and hasattr(win, "on_status_mensagem"):
            win.on_status_mensagem("Aplicando corte volumétrico 3D (Bisturi)...")

        operador = OperadorBisturi(volume_atual)
        poly_extrudado = operador.preparar_geometria_corte(pontos_snapshot, renderer_snapshot)

        def _worker_bisturi(ctx: TaskContext) -> Any:
            ctx.check_cancelled()
            return operador.aplicar_stencil_extrudado(
                poly_extrudado, manter_interior=manter_interior, background_value=bg_val
            )

        def _on_bisturi_err(err: str) -> None:
            logger.error("Erro no corte 3D do Bisturi: %s", err)
            if win and hasattr(win, "on_cursor_espera"):
                win.on_cursor_espera(False)
            if win and hasattr(win, "on_status_mensagem"):
                win.on_status_mensagem(f"Erro ao aplicar bisturi: {err}")

        handle = runner.submit(_worker_bisturi, name="bisturi_3d_cut")
        handle.signals.finished.connect(_finalizar_corte)
        handle.signals.error.connect(_on_bisturi_err)
        return

    operador = OperadorBisturi(volume_atual)
    novo_volume = operador.cortar(
        pontos_snapshot,
        renderer_snapshot,
        manter_interior,
        background_value=bg_val,
    )
    _finalizar_corte(novo_volume)


def resetar_corte_bisturi(coordenador: Any) -> None:
    """Restaura o volume original do exame e limpa qualquer contorno 2D pendente."""
    if hasattr(coordenador, "volume_original_bisturi"):
        volume_restaurado = vtkImageData()
        volume_restaurado.DeepCopy(coordenador.volume_original_bisturi)
        coordenador._vtk_image_ref = volume_restaurado

        coordenador.navegador_2d.update_volume_data(volume_restaurado)
        coordenador.navegador_3d.update_volume_data(volume_restaurado)

    coordenador.limpar_bisturi_todas_telas(render=True)
