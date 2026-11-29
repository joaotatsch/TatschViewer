# -*- coding: utf-8 -*-
"""
Contratos estruturais estritos (`typing.Protocol`) para desacoplar controladores,
filtros de eventos e camada de navegação da classe concreta `MainWindow`.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Any, Callable, Dict, List, Optional, Protocol, Tuple, runtime_checkable

from PyQt6.QtCore import QObject
from PyQt6.QtWidgets import QWidget

if TYPE_CHECKING:
    from core.task_runner import TaskRunner
    from core.viewer_store import ViewerStore


def as_qobject(obj: object) -> Optional[QObject]:
    """Retorna `obj` como `QObject` se aplicável (seguro para mocks em testes)."""
    return obj if isinstance(obj, QObject) else None


def as_qwidget(obj: object) -> Optional[QWidget]:
    """Retorna `obj` como `QWidget` se aplicável (seguro para mocks em testes)."""
    return obj if isinstance(obj, QWidget) else None


@runtime_checkable
class RenderWindowProtocol(Protocol):
    def Render(self) -> None: ...
    def GetRenderers(self) -> Any: ...


@runtime_checkable
class InteractorProtocol(Protocol):
    def GetRenderWindow(self) -> Optional[RenderWindowProtocol]: ...
    def SetInteractorStyle(self, style: Any) -> None: ...
    def Disable(self) -> None: ...
    def setMouseTracking(self, enable: bool) -> None: ...
    def setCursor(self, cursor: Any) -> None: ...
    def devicePixelRatioF(self) -> float: ...
    def height(self) -> int: ...
    def installEventFilter(self, obj: Any) -> None: ...
    def removeEventFilter(self, obj: Any) -> None: ...


@runtime_checkable
class QuadranteProtocol(Protocol):
    nome: str
    interactor: Any
    renderer: Any
    label: Any

    def isHidden(self) -> bool: ...
    def set_ativo(self, ativo: bool) -> None: ...
    def set_overlay_visivel(self, visivel: bool) -> None: ...
    def sincronizar_scrollbar(self, plane: Any, nav_volume_ativo: Any) -> None: ...


@runtime_checkable
class LayoutWidgetProtocol(Protocol):
    visoes: Dict[str, Any]

    def alternar_maximizacao(self, quadrante: Any) -> None: ...


@runtime_checkable
class BarraContextualProtocol(Protocol):
    spin_espessura: Any
    btn_cubo: Any
    btn_bisturi: Any
    _modo_atual: str

    def isHidden(self) -> bool: ...
    def mostrar_mip(self, modo: str, espessura: int) -> None: ...
    def mostrar_disseccao(self, cubo_ativo: bool = False, bisturi_ativo: bool = False) -> None: ...
    def mostrar_semente(self) -> None: ...
    def ocultar(self) -> None: ...
    def atualizar_espessura_externa(self, valor: int) -> None: ...
    def retraduzir(self) -> None: ...


@runtime_checkable
class CoordenadorExibicaoProtocol(Protocol):
    widget_layout_ativo: Any
    barra_contextual: Any

    def show(self) -> None: ...
    def definir_layout(self, tipo_layout: str) -> None: ...


@runtime_checkable
class CoordenadorMedidasProtocol(Protocol):
    medidas: List[Any]

    def iniciar_regua(
        self,
        renderer: Any,
        pos_world: Tuple[float, float, float],
        view_name: str,
        origin_plane: Tuple[float, float, float],
        plane_normal: Optional[Tuple[float, float, float]] = None,
    ) -> Any: ...
    def iniciar_elipse(
        self,
        renderer: Any,
        pos_world: Tuple[float, float, float],
        view_name: str,
        origin_plane: Tuple[float, float, float],
        vtk_image: Any,
        plane_normal: Optional[Tuple[float, float, float]] = None,
        modality: str = "CT",
    ) -> Any: ...
    def atualizar_medida(self, medida: Any, pos_world: Tuple[float, float, float]) -> None: ...
    def remover_medida(self, medida: Any) -> None: ...
    def limpar_todas(self) -> None: ...
    def verificar_visibilidade(
        self,
        view_name: str,
        current_origin: Tuple[float, float, float],
        plane_normal: Optional[Tuple[float, float, float]] = None,
        tol: float = 0.5,
    ) -> None: ...


@runtime_checkable
class Navegador2DProtocol(Protocol):
    planos: Dict[str, Any]
    atores: Dict[str, Any]
    mappers: Dict[str, Any]
    meta_actors: Dict[str, Any]
    renderers_2d: Dict[str, Any]
    volume_ativo: Any

    def obter_volume_visao(self, visao: str) -> Any: ...
    def empurrar_plano_limitado(self, plane: Any, delta_mm: float, volume: Any = None) -> None: ...
    def atualizar_bussola(self) -> None: ...
    def atualizar_janelamento(self, visao: str, ww: float, wl: float) -> None: ...
    def aplicar_preset(self, ww: float, wl: float) -> None: ...
    def atualizar_metadados_hud(self, texto: str) -> None: ...
    def definir_contexto_serie(self, prop_dicom: Dict[str, Any], visao: Optional[str] = None) -> None: ...
    def atualizar_projecao_overlay(self, modo: str, espessura_mm: float) -> None: ...
    def atualizar_overlays_viewport(self, visao: str, cursor_valor: Optional[float] = None) -> None: ...
    def atualizar_todos_overlays(self) -> None: ...
    def set_overlays_visiveis(self, visivel: bool) -> None: ...
    def set_sync_indicador(self, ativo: bool) -> None: ...
    def set_modo_esquerdo_indicador(self, modo: str) -> None: ...
    def resetar_camera_visao(self, visao: str) -> None: ...
    def update_volume_data(self, novo_vtk_image: Any) -> None: ...
    def atualizar_volume(self, novo_vtk_image: Any) -> None: ...


@runtime_checkable
class Navegador3DProtocol(Protocol):
    volume_ator: Any
    ww_3d: float
    wl_3d: float

    def atualizar_transfer_functions(self, ww: float, wl: float, is_mr: bool = False) -> None: ...
    def atualizar_metadados_hud(self, texto: str) -> None: ...
    def set_overlays_visiveis(self, visivel: bool) -> None: ...
    def aplicar_preset_3d_anatomico(self) -> None: ...
    def aplicar_preset_angio(self) -> None: ...
    def aplicar_preset_dsa(self) -> None: ...
    def resetar_camera(self) -> None: ...
    def update_volume_data(self, novo_vtk_image: Any) -> None: ...
    def atualizar_volume(self, novo_vtk_image: Any) -> None: ...


@runtime_checkable
class CoordenadorNavegacaoProtocol(Protocol):
    navegador_2d: Any
    navegador_3d: Any
    filtros_eventos: Dict[str, Any]
    coordenador_medidas: Any
    operador_projecao: Any
    operador_crosshair: Any
    lista_sementes: List[List[int]]
    pontos_corte: List[Any]

    def inicializar_visualizacao(
        self,
        vtk_image: Any,
        quadrantes_interactors: Dict[str, Any],
        janelamento_callback: Optional[Callable[[float, float], None]] = None,
        espessura_callback: Optional[Callable[[float], None]] = None,
    ) -> None: ...
    def inicializar_tela_dinamica(
        self,
        nome_visao: str,
        vtk_image: Any,
        quadrante: Any,
        janelamento_cb: Optional[Callable[[float, float], None]],
        espessura_cb: Optional[Callable[[float], None]],
    ) -> None: ...
    def limpar_sementes(self, renderers_2d: Any = None) -> None: ...
    def aplicar_bisturi(self, cortar_fora: bool = False) -> None: ...
    def resetar_bisturi(self) -> None: ...


class ScrollSyncHostProtocol(Protocol):
    coordenador_exibicao: Any

    def is_sincronizacao_ativa(self) -> bool: ...
    def sincronizar_rolagem_global(self, coordenador_origem: Any, nome_visao: str, delta_mm: float) -> None: ...


class ViewerShellProtocol(Protocol):
    """Contrato estrutural que a janela principal (`MainWindow`) oferece aos controladores."""

    store: "ViewerStore"
    task_runner: "TaskRunner"
    thread_manager: Any
    coordenador_exibicao: Any
    coordenador_navegacao: Any
    gerenciador_arquivos: Any
    gerenciador_ferramentas: Any
    gerenciador_layouts: Any
    gerenciador_processamento: Any

    list_series: Any
    dock_series: Any
    spin_espessura: Any
    btn_presets: Any
    btn_crosshair: Any
    btn_regua: Any
    btn_elipse: Any
    btn_reslice: Any
    btn_sync_scroll: Any
    btn_subtracao_ossea: Any
    action_caixa_recorte: Any
    action_bisturi_desenhar: Any
    label_boas_vindas: Any

    active_quadrante: Any
    diretorio_ativo: str
    series_carregadas: List[Dict[str, Any]]
    vtk_image_ativa: Any
    _sitk_img_ref: Any
    _np_view_ref: Any
    _prop_dicom_ref: Optional[Dict[str, Any]]
    cache_series: Dict[str, Any]
    buffers_vivos: Dict[str, Any]
    modo_projecao_atual: str
    ultima_espessura_mip: int
    overlays_visiveis: bool
    modo_interacao_esquerdo: str
    _layout_explicitamente_escolhido: bool

    progresso_dsa: Any
    thread_carregamento: Any
    thread_dsa: Any
    thread_semente_dsa: Any
    temp_dirs: List[Any]

    def statusBar(self) -> Any: ...
    def setCentralWidget(self, widget: Any) -> None: ...
    def findChildren(self, typ: Any, *args: Any, **kwargs: Any) -> List[Any]: ...
    def popular_lista_series_ui(self, series: List[Dict[str, Any]]) -> None: ...
    def is_sincronizacao_ativa(self) -> bool: ...
    def sincronizar_rolagem_global(self, coordenador_origem: Any, nome_visao: str, delta_mm: float) -> None: ...
    def mostrar_atalhos_clinicos(self) -> None: ...
    def mostrar_configuracao_navegacao(self) -> None: ...
    def mostrar_diagnostico_hardware(self) -> None: ...
    def on_status_mensagem(self, msg: str) -> None: ...
    def on_cursor_espera(self, espera: bool) -> None: ...
