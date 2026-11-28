# -*- coding: utf-8 -*-
import logging
from typing import Any, Callable, Dict, List, Optional
from PyQt6.QtCore import QObject
from vtkmodules.vtkCommonDataModel import vtkImageData
from vtkmodules.vtkInteractionStyle import vtkInteractorStyleTrackballCamera

from core.protocols import ViewerShellProtocol
from core.render_scheduler import RenderScheduler
from core.task_runner import TaskContext, TaskRunner
from exibicao.hardware_profile import (
    detect_hardware_profile,
    get_active_hardware_profile,
    is_profile_pending,
)
from .navegacao_2d import Navegador2D
from .navegacao_3d import Navegador3D
from .filtros_eventos import FiltroEventosDicom, FiltroEventosDicom3D

logger = logging.getLogger(__name__)

class CoordenadorNavegacao(QObject):
    """
    Coordenará as interações globais de navegação, mapeando os inputs de teclado/mouse
    para direcionar as atualizações nos modos 2D (MPR) e 3D (lazy OpenGL) do visualizador.
    """
    filtros_eventos: Dict[str, Any]
    def __init__(
        self,
        parent: Optional[QObject] = None,
        viewer_host: Optional[ViewerShellProtocol] = None,
    ) -> None:
        super().__init__(parent)
        self.viewer_host: Any = viewer_host if viewer_host is not None else parent
        sched_host = getattr(self.viewer_host, "render_scheduler", None)
        self.render_scheduler: RenderScheduler = (
            sched_host if isinstance(sched_host, RenderScheduler) else RenderScheduler(interval_ms=16, parent=self)
        )
        # Conecta as classes de navegação subalternas
        self.navegador_2d = Navegador2D()
        self.navegador_3d = Navegador3D()
        self.filtros_eventos = {}
        self.lista_sementes: List[List[int]] = []
        self.atores_sementes: List[Any] = []
        self.pontos_corte: List[Any] = []
        self.renderer_corte: Any = None

        # Estado para inicialização lazy do viewport 3D
        self._vtk_image_ref: Any = None
        self._quadrante_3d_ref: Any = None
        self._janelamento_cb_ref: Optional[Callable[[float, float], None]] = None
        self._3d_inicializado: bool = False
        self._hud_3d_pendente: Optional[str] = None
        self._preset_3d_pendente: Optional[str] = None
        self._ww_wl_3d_pendente: Optional[tuple[float, float, bool]] = None
        self._overlays_3d_pendente: bool = True

        from medidas import CoordenadorMedidas
        self.coordenador_medidas = CoordenadorMedidas()

        from manipulacao_da_imagem.reslice import OperadorInteracaoReslice
        self.operador_interacao_reslice = OperadorInteracaoReslice(self.navegador_2d)

    def _ativar_pipeline_3d(self, vtk_image: vtkImageData, quadrante_3d: Any) -> bool:
        if quadrante_3d is None or vtk_image is None:
            return False
        if hasattr(quadrante_3d, "garantir_interactor_inicializado"):
            quadrante_3d.garantir_interactor_inicializado()
        self.navegador_3d.configurar_3d(vtk_image, quadrante_3d.renderer)

        style_3d = vtkInteractorStyleTrackballCamera()
        quadrante_3d.interactor.SetInteractorStyle(style_3d)

        filtro_antigo = self.filtros_eventos.get("3D")
        if filtro_antigo is not None:
            try:
                quadrante_3d.interactor.removeEventFilter(filtro_antigo)
            except Exception:
                pass

        filtro_3d = FiltroEventosDicom3D(
            self.navegador_3d,
            quadrante_3d.interactor,
            self._janelamento_cb_ref,
            parent=self,
            coordenador=self,
        )
        quadrante_3d.interactor.installEventFilter(filtro_3d)
        self.filtros_eventos["3D"] = filtro_3d
        # Se o usuário já ativou o Bisturi antes do 3D lazy nascer, sincroniza o modo imediatamente
        if any(getattr(f, "ferramenta_ativa", "Normal") == "Bisturi" for k, f in self.filtros_eventos.items() if k != "3D"):
            filtro_3d.ferramenta_ativa = "Bisturi"
        self.navegador_3d.inicializar_orientadores(quadrante_3d.interactor)
        self._3d_inicializado = True

        # Aplica estado pendente acumulado enquanto o 3D estava em modo lazy
        if self._hud_3d_pendente is not None:
            self.navegador_3d.atualizar_metadados_hud(self._hud_3d_pendente)
        if self._preset_3d_pendente == "angio":
            self.navegador_3d.aplicar_preset_angio()
        elif self._preset_3d_pendente == "dsa":
            self.navegador_3d.aplicar_preset_dsa()
        elif self._preset_3d_pendente == "anatomico":
            self.navegador_3d.aplicar_preset_3d_anatomico()
        elif self._ww_wl_3d_pendente is not None:
            ww, wl, is_mr = self._ww_wl_3d_pendente
            self.navegador_3d.atualizar_transfer_functions(ww, wl, is_mr=is_mr)
        self.navegador_3d.set_overlays_visiveis(self._overlays_3d_pendente)

        rw = quadrante_3d.interactor.GetRenderWindow()
        if rw:
            self.render_scheduler.request_render(rw)
        return True

    def garantir_3d_inicializado(self) -> bool:
        """Inicializa o pipeline 3D sob demanda quando o usuário abre 4-up, 3D ou Dissecção 3D."""
        if self._3d_inicializado and self.navegador_3d.is_configurado():
            return True
        if self._quadrante_3d_ref is None or self._vtk_image_ref is None:
            return False
        logger.info("Inicializando viewport 3D sob demanda (Lazy OpenGL).")
        return self._ativar_pipeline_3d(self._vtk_image_ref, self._quadrante_3d_ref)

    def atualizar_volume_referencia(self, vtk_image: vtkImageData) -> None:
        """Mantém `_vtk_image_ref` sincronizado em trocas de série enquanto o viewport 3D ainda é lazy."""
        self._vtk_image_ref = vtk_image

    def limpar_bisturi_todas_telas(self, render: bool = True) -> None:
        """Remove o contorno 2D do Bisturi de todos os viewports (2D e 3D) e zera os pontos pendentes."""
        self.pontos_corte = []
        self.renderer_corte = None
        for filtro in self.filtros_eventos.values():
            if hasattr(filtro, "limpar_bisturi_tela"):
                filtro.limpar_bisturi_tela(render=render)
            elif hasattr(filtro, "bisturi_actor") and hasattr(filtro, "interactor") and filtro.interactor:
                rw = filtro.interactor.GetRenderWindow()
                if rw is not None:
                    renderer = rw.GetRenderers().GetFirstRenderer()
                    if renderer and renderer.HasViewProp(filtro.bisturi_actor):
                        renderer.RemoveActor(filtro.bisturi_actor)
                    if render:
                        rw.Render()

    def definir_hud_3d(self, texto: str) -> None:
        self._hud_3d_pendente = texto
        if self._3d_inicializado and self.navegador_3d.is_configurado():
            self.navegador_3d.atualizar_metadados_hud(texto)

    def definir_preset_3d(self, preset_nome: Optional[str]) -> None:
        self._preset_3d_pendente = preset_nome
        if not (self._3d_inicializado and self.navegador_3d.is_configurado()):
            return
        if preset_nome == "angio":
            self.navegador_3d.aplicar_preset_angio()
        elif preset_nome == "dsa":
            self.navegador_3d.aplicar_preset_dsa()
        elif preset_nome == "anatomico":
            self.navegador_3d.aplicar_preset_3d_anatomico()

    def definir_transfer_3d(self, ww: float, wl: float, is_mr: bool = False) -> None:
        self._ww_wl_3d_pendente = (float(ww), float(wl), bool(is_mr))
        if self._3d_inicializado and self.navegador_3d.is_configurado():
            self.navegador_3d.atualizar_transfer_functions(ww, wl, is_mr=is_mr)

    def inicializar_visualizacao(self, vtk_image: vtkImageData, quadrantes_interactors: Dict[str, Any], janelamento_callback: Optional[Callable[[float, float], None]] = None, espessura_callback: Optional[Callable[[float], None]] = None) -> None:
        """
        Distribui o volume para os quadrantes 2D e configura o 3D apenas quando visível
        (Lazy OpenGL para economizar VRAM/GPU em modos 1-up e 3-up).
        """
        if hasattr(self, 'filtros_eventos') and self.filtros_eventos:
            for nome, filtro in list(self.filtros_eventos.items()):
                try:
                    if filtro and hasattr(filtro, 'interactor') and filtro.interactor:
                        filtro.interactor.removeEventFilter(filtro)
                except Exception:
                    pass
        self.filtros_eventos = {}
        self._vtk_image_ref = vtk_image
        self._janelamento_cb_ref = janelamento_callback
        self._quadrante_3d_ref = quadrantes_interactors.get("3D")
        self._3d_inicializado = False

        # 1. Filtra os renderizadores 2D e detecta HardwareProfile na primeira janela visível
        renderers_2d = {}
        primeiro_rw: Any = None

        for nome, quadrante in quadrantes_interactors.items():
            if nome != "3D":
                if not quadrante.isHidden() and hasattr(quadrante, "garantir_interactor_inicializado"):
                    quadrante.garantir_interactor_inicializado()
                renderers_2d[nome] = quadrante.renderer
                if primeiro_rw is None and hasattr(quadrante, "interactor") and quadrante.interactor:
                    primeiro_rw = quadrante.interactor.GetRenderWindow()

        if primeiro_rw is not None:
            detect_hardware_profile(primeiro_rw)

        self.navegador_2d.configurar_mpr(vtk_image, renderers_2d)

        # 2. Instala os filtros de eventos 2D
        self.filtros_eventos = {}
        for nome, quadrante in quadrantes_interactors.items():
            if nome != "3D":
                filtro = FiltroEventosDicom(
                    nome,
                    self.navegador_2d,
                    quadrante.interactor,
                    self.operador_interacao_reslice,
                    janelamento_callback,
                    espessura_callback,
                    parent=self,
                    coordenador=self,
                    viewer_host=self.viewer_host,
                )
                quadrante.interactor.installEventFilter(filtro)
                self.filtros_eventos[nome] = filtro
                quadrante.interactor.filtro_dicom = filtro
                quadrante.filtro_dicom = filtro
                quadrante.interactor.coordenador_local = self
                quadrante.coordenador_local = self
                self.navegador_2d.inicializar_orientadores(quadrante.interactor, nome)

        # 3. Viewport 3D: inicialização estritamente LAZY se estiver oculto!
        if self._quadrante_3d_ref is not None and not self._quadrante_3d_ref.isHidden():
            self._ativar_pipeline_3d(vtk_image, self._quadrante_3d_ref)

        # 4. Inicializa Operador de MIP e Crosshair
        from manipulacao_da_imagem.mip import OperadorProjecao
        from manipulacao_da_imagem.crosshair import OperadorCrosshair

        self.operador_projecao = OperadorProjecao(self.navegador_2d.mappers, renderers_2d, vtk_image.GetBounds())
        cx, cy, cz = vtk_image.GetCenter()
        self.operador_projecao.atualizar_linhas(cx, cy, cz, self.navegador_2d.planos)

        todos_renderers = {nome: quad.renderer for nome, quad in quadrantes_interactors.items()}
        self.operador_crosshair = OperadorCrosshair()
        self.operador_crosshair.inicializar(todos_renderers)

        # 5. Renderiza apenas os quadrantes fisicamente visíveis e sonda GPU com contexto OpenGL já ativo
        primeiro_rw_renderizado: Any = None
        for quadrante in quadrantes_interactors.values():
            if not quadrante.isHidden() and quadrante.interactor and quadrante.interactor.GetRenderWindow():
                rw = quadrante.interactor.GetRenderWindow()
                rw.Render()
                if primeiro_rw_renderizado is None:
                    primeiro_rw_renderizado = rw
        if primeiro_rw_renderizado is not None and is_profile_pending(get_active_hardware_profile()):
            detect_hardware_profile(primeiro_rw_renderizado)

    def alternar_modo_navegacao(self, modo: str) -> None:
        """
        Alterna as ferramentas e interações do usuário de acordo com o modo ativo.
        """
        pass

    def inicializar_tela_dinamica(self, nome_visao: str, vtk_image: vtkImageData, quadrante: Any, janelamento_cb: Optional[Callable[[float, float], None]], espessura_cb: Optional[Callable[[float], None]]) -> None:
        self.navegador_2d.adicionar_visao_independente(nome_visao, vtk_image, quadrante.renderer)
        filtro = FiltroEventosDicom(
            nome_visao,
            self.navegador_2d,
            quadrante.interactor,
            self.operador_interacao_reslice,
            janelamento_cb,
            espessura_cb,
            parent=self,
            coordenador=self,
            viewer_host=self.viewer_host,
        )
        quadrante.interactor.installEventFilter(filtro)
        self.filtros_eventos[nome_visao] = filtro
        quadrante.interactor.filtro_dicom = filtro
        quadrante.filtro_dicom = filtro
        quadrante.interactor.coordenador_local = self
        quadrante.coordenador_local = self
        
        self.navegador_2d.inicializar_orientadores(quadrante.interactor, nome_visao)
        rw = quadrante.interactor.GetRenderWindow()
        if rw is not None:
            rw.Render()
            if is_profile_pending(get_active_hardware_profile()):
                detect_hardware_profile(rw)

    def aplicar_bisturi(self, cortar_fora: bool = False) -> None:
        """Coleta os pontos, executa o OperadorBisturi via TaskRunner (assíncrono) e atualiza mappers."""
        if not hasattr(self, 'pontos_corte') or len(self.pontos_corte) < 3:
            return
        if self.renderer_corte is None:
            return

        if self.navegador_3d.volume_ator is None:
            self.garantir_3d_inicializado()

        volume_atual = (
            self.navegador_3d.volume_ator.GetMapper().GetInput()
            if self.navegador_3d.volume_ator is not None
            else self.navegador_2d.volume_ativo
        )
        if volume_atual is None:
            return

        if not hasattr(self, 'volume_original_bisturi'):
            self.volume_original_bisturi = vtkImageData()
            self.volume_original_bisturi.DeepCopy(volume_atual)

        from manipulacao_da_imagem.bisturi import OperadorBisturi

        win = self.viewer_host if self.viewer_host is not None else self.parent()
        prop_dicom = getattr(win, "_prop_dicom_ref", None) if win else None
        is_mr = isinstance(prop_dicom, dict) and prop_dicom.get("Modality", "") == "MR"
        bg_val = 0 if is_mr else -1024
        manter_interior = cortar_fora
        pontos_snapshot = list(self.pontos_corte)
        renderer_snapshot = self.renderer_corte

        def _finalizar_corte(novo_volume: Any) -> None:
            if win and hasattr(win, "on_cursor_espera"):
                win.on_cursor_espera(False)
            if novo_volume is None:
                return
            self._vtk_image_ref = novo_volume
            self.navegador_2d.update_volume_data(novo_volume)
            self.navegador_3d.update_volume_data(novo_volume)
            self.limpar_bisturi_todas_telas(render=True)
            if win and hasattr(win, "on_status_mensagem"):
                win.on_status_mensagem("Corte 3D (Bisturi) aplicado com sucesso.")

        runner = getattr(win, "task_runner", None) if win else None
        if isinstance(runner, TaskRunner):
            if win and hasattr(win, "on_cursor_espera"):
                win.on_cursor_espera(True)
            if win and hasattr(win, "on_status_mensagem"):
                win.on_status_mensagem("Aplicando corte volumétrico 3D (Bisturi)...")

            # Extração da câmera ocorre na main thread (OpenGL/renderer) antes do worker CPU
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

        # Fallback síncrono (ex.: testes isolados sem TaskRunner)
        operador = OperadorBisturi(volume_atual)
        novo_volume = operador.cortar(
            pontos_snapshot,
            renderer_snapshot,
            manter_interior,
            background_value=bg_val,
        )
        _finalizar_corte(novo_volume)
        
    def resetar_bisturi(self) -> None:
        """Restaura o volume original do exame e limpa qualquer contorno 2D pendente."""
        if hasattr(self, 'volume_original_bisturi'):
            volume_restaurado = vtkImageData()
            volume_restaurado.DeepCopy(self.volume_original_bisturi)
            self._vtk_image_ref = volume_restaurado

            self.navegador_2d.update_volume_data(volume_restaurado)
            self.navegador_3d.update_volume_data(volume_restaurado)

        self.limpar_bisturi_todas_telas(render=True)

    def disparar_extracao_semente(self, pos: Any) -> None:
        if self.parent() and hasattr(self.parent(), 'disparar_extracao_semente'):
            getattr(self.parent(), 'disparar_extracao_semente')(pos)

    def adicionar_semente(self, pos: List[int], actor: Any) -> None:
        self.lista_sementes.append(pos)
        self.atores_sementes.append(actor)

    def limpar_sementes(self, renderers_2d: Any = None) -> None:
        if renderers_2d is None:
            renderers_2d = list(self.navegador_2d.renderers_2d.values())
        elif isinstance(renderers_2d, dict):
            renderers_2d = list(renderers_2d.values())
        elif not isinstance(renderers_2d, list):
            renderers_2d = [renderers_2d]

        for renderer in renderers_2d:
            if renderer:
                for actor in self.atores_sementes:
                    if renderer.HasViewProp(actor):
                        renderer.RemoveActor(actor)
        
        self.lista_sementes.clear()
        self.atores_sementes.clear()
        
        for visao in self.navegador_2d.renderers_2d.values():
            if visao and visao.GetRenderWindow():
                visao.GetRenderWindow().Render()

