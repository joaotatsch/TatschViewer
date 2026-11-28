# -*- coding: utf-8 -*-
from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any, Dict, Optional, Tuple

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QLabel,
    QListWidgetItem,
    QMessageBox,
    QProgressDialog,
    QVBoxLayout,
)

from carregamento.carregamento_dicom import CarregadorDicom
from core.protocols import ViewerShellProtocol, as_qobject, as_qwidget
from core.task_runner import TaskContext, TaskRunner
from core.utils_profiling import profiler_time
from core.viewer_store import ViewerStore
from core.volume_bridge import resolve_sitk_image, sitk_to_vtk_and_numpy
from processamento_imagem.precheck_dsa import PrecheckResult, validate_dsa_pair
from processamento_imagem.windowing_mr import calcular_auto_window_mr
from processamento_imagem.threads_subtracao import (
    ThreadExtracaoVascularRMRapida,
    ThreadSubtracaoLenta,
    ThreadSubtracaoSemente,
)

if TYPE_CHECKING:
    from vtkmodules.vtkCommonDataModel import vtkImageData

logger = logging.getLogger(__name__)


class GerenciadorProcessamento:
    @profiler_time
    def __init__(
        self,
        main_window: ViewerShellProtocol,
        store: Optional[ViewerStore] = None,
    ) -> None:
        self.main_window: ViewerShellProtocol = main_window
        store_attr = getattr(main_window, "store", None)
        self.store: ViewerStore = store if store is not None else (
            store_attr if isinstance(store_attr, ViewerStore) else ViewerStore()
        )
        self._fallback_runner: Optional[TaskRunner] = None

    def _obter_task_runner(self) -> TaskRunner:
        runner = getattr(self.main_window, "task_runner", None)
        if isinstance(runner, TaskRunner):
            return runner
        if self._fallback_runner is None:
            self._fallback_runner = TaskRunner()
        return self._fallback_runner

    def _fechar_progresso_dsa(self) -> None:
        for attr in ("progresso_dsa", "progress_dsa", "progresso_subtracao"):
            dlg = getattr(self.main_window, attr, None)
            if dlg is not None:
                try:
                    dlg.canceled.disconnect()
                except Exception:
                    pass
                dlg.close()
                setattr(self.main_window, attr, None)

    def processar_sementes(self) -> None:
        if self.main_window._sitk_img_ref is None:
            QMessageBox.warning(as_qwidget(self.main_window), "Aviso", "Nenhuma série carregada para processamento.")
            return

        coord = getattr(self.main_window, "coordenador_navegacao", None)
        lista_seeds = getattr(coord, "lista_sementes", []) if coord else []
        if not lista_seeds:
            QMessageBox.warning(
                as_qwidget(self.main_window), "Aviso", "Por favor, adicione pelo menos uma semente antes de processar."
            )
            return

        seed_primaria = (int(lista_seeds[0][0]), int(lista_seeds[0][1]), int(lista_seeds[0][2]))
        if coord is not None:
            coord.limpar_sementes()
        self.iniciar_subtracao_semente(seed_primaria)

    def on_semente_concluida(self, sitk_img_result: Any) -> None:
        self._fechar_progresso_dsa()

        if hasattr(self.main_window, "action_processar_sementes"):
            self.main_window.action_processar_sementes.setEnabled(True)

        if (
            hasattr(self.main_window, "action_adicionar_semente")
            and self.main_window.action_adicionar_semente.isChecked()
        ):
            self.main_window.action_adicionar_semente.setChecked(False)

        if hasattr(self.main_window, "coordenador_navegacao") and self.main_window.coordenador_navegacao:
            self.main_window.coordenador_navegacao.limpar_sementes()

        self.on_subtracao_concluida(sitk_img_result)

    def on_erro_semente(self, mensagem: str) -> None:
        self._fechar_progresso_dsa()
        if hasattr(self.main_window, "action_processar_sementes"):
            self.main_window.action_processar_sementes.setEnabled(True)
        QMessageBox.critical(as_qwidget(self.main_window), "Erro de Processamento", f"Falha na extração por semente: {mensagem}")

    def limpar_sementes(self) -> None:
        if hasattr(self.main_window, "coordenador_navegacao") and self.main_window.coordenador_navegacao:
            self.main_window.coordenador_navegacao.limpar_sementes()

    def iniciar_subtracao_lenta(self) -> None:
        if not hasattr(self.main_window, "series_carregadas") or not self.main_window.series_carregadas:
            QMessageBox.warning(as_qwidget(self.main_window), "Aviso", "Nenhuma série carregada. Abra uma pasta DICOM primeiro.")
            return

        dialog = QDialog(as_qwidget(self.main_window))
        dialog.setWindowTitle("Subtração Óssea Lenta (Registration)")
        dialog.setMinimumWidth(400)
        layout = QVBoxLayout(dialog)

        layout.addWidget(QLabel("Selecione a Fase Angio-TC (Com Contraste):"))
        combo_angio = QComboBox()
        layout.addWidget(combo_angio)

        layout.addWidget(QLabel("Selecione a Fase Pré-Contraste (Sem Contraste):"))
        combo_sem_contraste = QComboBox()
        layout.addWidget(combo_sem_contraste)

        for s in self.main_window.series_carregadas:
            s_id = s.get("SeriesID")
            dir_serie = s.get("Directory")
            num_slices = len(s.get("Files", []))
            desc_serie = s.get("Description", "Desconhecida")
            num_serie = s.get("Number", "N/A")

            texto_item = f"Série {num_serie}: {desc_serie} ({num_slices} fatias)"
            dados_serie = {
                "id": s_id,
                "dir": dir_serie,
                "files": s.get("Files", []),
                "modality": s.get("Modality", ""),
                "frame_uid": s.get("FrameOfReferenceUID", ""),
            }
            combo_angio.addItem(texto_item, userData=dados_serie)
            combo_sem_contraste.addItem(texto_item, userData=dados_serie)

        btn_box = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        btn_box.accepted.connect(dialog.accept)
        btn_box.rejected.connect(dialog.reject)
        layout.addWidget(btn_box)

        if dialog.exec() != QDialog.DialogCode.Accepted:
            return

        serie_angio: Dict[str, Any] = combo_angio.currentData()
        serie_sem: Dict[str, Any] = combo_sem_contraste.currentData()

        if serie_angio["id"] == serie_sem["id"]:
            QMessageBox.warning(
                as_qwidget(self.main_window), "Aviso", "Por favor, selecione séries diferentes para o Registro."
            )
            return

        # Leitura assíncrona das fases + RegistrationPrecheck (zero bloqueio na main thread)
        self._fechar_progresso_dsa()
        dlg_prep = QProgressDialog(
            "Carregando fases e validando compatibilidade espacial (Pré-Check DSA)...",
            "Cancelar",
            0,
            0,
            as_qwidget(self.main_window),
        )
        dlg_prep.setWindowTitle("Preparando Subtração Lenta")
        dlg_prep.setWindowModality(Qt.WindowModality.WindowModal)
        dlg_prep.setAutoClose(False)
        dlg_prep.setAutoReset(False)
        dlg_prep.show()
        self.main_window.progresso_dsa = dlg_prep

        raw_cache = getattr(self.main_window, "cache_series", {})
        cache_snapshot = {k: raw_cache[k] for k in raw_cache.keys()} if hasattr(raw_cache, "keys") else {}

        def _carregar_e_validar(ctx: TaskContext) -> Tuple[Any, Any, PrecheckResult]:
            carregador = CarregadorDicom()

            def _obter_img_e_meta(serie_dados: Dict[str, Any]) -> Tuple[Any, Any, Dict[str, Any]]:
                ctx.check_cancelled()
                s_id = str(serie_dados["id"])
                if s_id in cache_snapshot:
                    tupla = cache_snapshot[s_id]
                    bundle_ou_sitk = tupla[1]
                    return resolve_sitk_image(bundle_ou_sitk), bundle_ou_sitk, dict(tupla[3])
                _vtk, bundle_ou_sitk, _np, props = carregador.carregar_serie(list(serie_dados["files"]), s_id)
                return resolve_sitk_image(bundle_ou_sitk), bundle_ou_sitk, props

            img_angio, bundle_angio, meta_angio = _obter_img_e_meta(serie_angio)
            img_sem, bundle_sem, meta_sem = _obter_img_e_meta(serie_sem)
            # Libera referência temporária no VolumeBundle para evitar 2 cópias permanentes na RAM
            for b in (bundle_angio, bundle_sem):
                if hasattr(b, "release_sitk_cache"):
                    b.release_sitk_cache()
            ctx.check_cancelled()

            precheck = validate_dsa_pair(img_sem, meta_sem, img_angio, meta_angio)
            return img_sem, img_angio, precheck

        handle = self._obter_task_runner().submit(_carregar_e_validar, name="dsa_precheck_load")
        dlg_prep.canceled.connect(handle.cancel)

        def _on_prep_ok(resultado: Any) -> None:
            self._fechar_progresso_dsa()
            img_sem, img_angio, precheck = resultado

            if not precheck.ok:
                logger.warning("Pré-check DSA rejeitou par de séries: %s", precheck.errors)
                QMessageBox.critical(
                    as_qwidget(self.main_window),
                    "Incompatibilidade Espacial / Clínica (DSA)",
                    "Não é possível executar a Subtração Lenta para este par de séries:\n\n• "
                    + "\n• ".join(precheck.errors),
                )
                return

            if precheck.warnings:
                logger.warning("Avisos do pré-check DSA: %s", precheck.warnings)
                resp = QMessageBox.warning(
                    as_qwidget(self.main_window),
                    "Avisos de Compatibilidade Espacial (DSA)",
                    "Foram detectados avisos antes do registro 3D:\n\n• "
                    + "\n• ".join(precheck.warnings)
                    + "\n\nDeseja prosseguir com a subtração mesmo assim?",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No,
                )
                if resp != QMessageBox.StandardButton.Yes:
                    self.store.set_status_message("Subtração Lenta cancelada após avisos de pré-check.")
                    return

            self._executar_thread_dsa_lenta(img_sem, img_angio)

        def _on_prep_cancel() -> None:
            self._fechar_progresso_dsa()
            self.store.set_status_message("Preparação da Subtração Lenta cancelada pelo usuário.")

        def _on_prep_err(msg: str) -> None:
            self._fechar_progresso_dsa()
            logger.error("Erro na preparação/pré-check da DSA Lenta: %s", msg)
            QMessageBox.critical(as_qwidget(self.main_window), "Erro", f"Erro ao ler imagens para DSA:\n{msg}")

        handle.signals.finished.connect(_on_prep_ok)
        handle.signals.cancelled.connect(_on_prep_cancel)
        handle.signals.error.connect(_on_prep_err)

    def _executar_thread_dsa_lenta(self, img_sem: Any, img_angio: Any) -> None:
        self._fechar_progresso_dsa()
        dlg_dsa = QProgressDialog("Inicializando Registro 3D...", "Cancelar", 0, 0, as_qwidget(self.main_window))
        dlg_dsa.setWindowTitle("Subtração Lenta")
        dlg_dsa.setWindowModality(Qt.WindowModality.WindowModal)
        dlg_dsa.setAutoClose(False)
        dlg_dsa.setAutoReset(False)
        dlg_dsa.show()
        self.main_window.progresso_dsa = dlg_dsa

        self.main_window.thread_dsa = ThreadSubtracaoLenta(img_sem, img_angio)
        dlg_dsa.canceled.connect(self.main_window.thread_dsa.cancelar)
        self.main_window.thread_dsa.progresso_sinal.connect(
            lambda it, val: self.atualizar_progresso_dsa(0, f"Iteração {it} | Métrica: {val:.5f}")
        )
        self.main_window.thread_dsa.log_sinal.connect(lambda msg: self.atualizar_progresso_dsa(0, msg))
        self.main_window.thread_dsa.virtual_sinal.connect(self.on_serie_virtual_criada)
        self.main_window.thread_dsa.erro_sinal.connect(self.on_subtracao_erro)
        self.main_window.thread_manager.active_threads.append(self.main_window.thread_dsa)
        self.main_window.thread_dsa.finished.connect(
            lambda t=self.main_window.thread_dsa: self.main_window.thread_manager.cleanup_thread(t)
        )
        self.main_window.thread_dsa.finished.connect(self.main_window.thread_dsa.deleteLater)
        self.main_window.thread_dsa.start()

    def ativar_ferramenta_semente_dsa(self) -> None:
        if not hasattr(self.main_window, "coordenador_navegacao") or not self.main_window.coordenador_navegacao:
            return
        self.store.set_status_message(
            "Semente Vascular ativada: clique no vaso de interesse na visão 2D (Esc para cancelar)."
        )
        gf = getattr(self.main_window, "gerenciador_ferramentas", None)
        if gf is not None and hasattr(gf, "_ativar_ferramenta_no_store"):
            gf._ativar_ferramenta_no_store("SementeDSA")
        else:
            self.store.set_active_tool("SementeDSA")
        coord_exib = getattr(self.main_window, "coordenador_exibicao", None)
        barra = getattr(coord_exib, "barra_contextual", None) if coord_exib else None
        if barra is not None and hasattr(barra, "mostrar_semente"):
            barra.mostrar_semente()

        for _nome, filtro in self.main_window.coordenador_navegacao.filtros_eventos.items():
            if hasattr(filtro, "ferramenta_ativa"):
                filtro.ferramenta_ativa = "SementeDSA"

    def atualizar_progresso_dsa(self, valor: int, mensagem: str) -> None:
        dlg = getattr(self.main_window, "progresso_dsa", None)
        if dlg is not None:
            dlg.setLabelText(mensagem)
            if dlg.maximum() > 0:
                dlg.setValue(valor)

    def iniciar_subtracao_semente(self, index_itk: Tuple[int, int, int]) -> None:
        coord_exib = getattr(self.main_window, "coordenador_exibicao", None)
        barra = getattr(coord_exib, "barra_contextual", None) if coord_exib else None
        if barra is not None and getattr(barra, "_modo_atual", "") == "semente":
            barra.ocultar()
        gf = getattr(self.main_window, "gerenciador_ferramentas", None)
        if gf is not None and hasattr(gf, "_restaurar_ferramenta_normal_no_store"):
            gf._restaurar_ferramenta_normal_no_store()
        else:
            self.store.set_active_tool("Normal")

        if not hasattr(self.main_window, "_sitk_img_ref") or self.main_window._sitk_img_ref is None:
            QMessageBox.warning(as_qwidget(self.main_window), "Aviso", "Nenhuma série carregada para subtração.")
            return

        is_mr = (
            hasattr(self.main_window, "_prop_dicom_ref")
            and self.main_window._prop_dicom_ref is not None
            and self.main_window._prop_dicom_ref.get("Modality", "") == "MR"
        )

        self.store.set_status_message("Inundando árvore vascular...")

        if hasattr(self.main_window, "btn_subtracao_ossea") and self.main_window.btn_subtracao_ossea:
            self.main_window.btn_subtracao_ossea.setEnabled(False)

        self._fechar_progresso_dsa()
        msg_progresso = "Isolamento Vascular MR (Anti-Leaking)..." if is_mr else "Iniciando subtração..."
        dlg = QProgressDialog(msg_progresso, "Cancelar", 0, 100, as_qwidget(self.main_window))
        dlg.setWindowTitle("Subtração Óssea Guiada")
        dlg.setWindowModality(Qt.WindowModality.WindowModal)
        dlg.setAutoClose(False)
        dlg.setAutoReset(False)
        dlg.show()
        self.main_window.progresso_dsa = dlg

        bundle_ref = self.main_window._sitk_img_ref
        sitk_vol = resolve_sitk_image(bundle_ref)
        if hasattr(bundle_ref, "release_sitk_cache"):
            bundle_ref.release_sitk_cache()

        if is_mr:
            self.main_window.thread_semente_dsa = ThreadExtracaoVascularRMRapida(
                sitk_vol, index_itk
            )
        else:
            self.main_window.thread_semente_dsa = ThreadSubtracaoSemente(
                sitk_vol, index_itk
            )

        dlg.canceled.connect(self.main_window.thread_semente_dsa.cancelar)
        self.main_window.thread_semente_dsa.progresso_sinal.connect(self.atualizar_progresso_dsa)
        self.main_window.thread_semente_dsa.virtual_sinal.connect(self.on_serie_virtual_criada)
        self.main_window.thread_semente_dsa.log_sinal.connect(self.store.set_status_message)
        self.main_window.thread_semente_dsa.erro_sinal.connect(self.on_subtracao_erro)
        self.main_window.thread_manager.active_threads.append(self.main_window.thread_semente_dsa)
        self.main_window.thread_semente_dsa.finished.connect(
            lambda t=self.main_window.thread_semente_dsa: self.main_window.thread_manager.cleanup_thread(t)
        )
        self.main_window.thread_semente_dsa.finished.connect(self.main_window.thread_semente_dsa.deleteLater)
        self.main_window.thread_semente_dsa.start()

    def iniciar_subtracao_rapida(self) -> None:
        if not hasattr(self.main_window, "_sitk_img_ref") or self.main_window._sitk_img_ref is None:
            QMessageBox.warning(as_qwidget(self.main_window), "Aviso", "Nenhuma série carregada para subtração.")
            return

        self.ativar_ferramenta_semente_dsa()

    def on_serie_virtual_criada(self, vtk_image: vtkImageData, sitk_image: Any, nome: str) -> None:
        self._fechar_progresso_dsa()
        if hasattr(self.main_window, "btn_subtracao_ossea") and self.main_window.btn_subtracao_ossea:
            self.main_window.btn_subtracao_ossea.setEnabled(True)

        self.store.set_active_tool("Normal")
        if hasattr(self.main_window, "coordenador_navegacao") and self.main_window.coordenador_navegacao:
            for _n, filtro in self.main_window.coordenador_navegacao.filtros_eventos.items():
                filtro.ferramenta_ativa = "Normal"
                if hasattr(filtro, "interactor") and filtro.interactor:
                    filtro.interactor.setCursor(Qt.CursorShape.ArrowCursor)
                    filtro.interactor.GetRenderWindow().Render()

        item = QListWidgetItem(nome)
        dados: Dict[str, Any] = {
            "virtual": True,
            "vtk_image": vtk_image,
            "sitk_image": sitk_image,
            "np_array": getattr(vtk_image, "_np_ref", None),
        }

        if hasattr(vtk_image, "_mr_windowing"):
            ww, wl = vtk_image._mr_windowing
            if hasattr(self.main_window, "_prop_dicom_ref") and isinstance(self.main_window._prop_dicom_ref, dict):
                novo_prop_dicom = dict(self.main_window._prop_dicom_ref)
                novo_prop_dicom["WindowWidth"] = str(ww)
                novo_prop_dicom["WindowCenter"] = str(wl)
                dados["prop_dicom"] = novo_prop_dicom

        item.setData(Qt.ItemDataRole.UserRole, dados)
        item.setToolTip("Série gerada virtualmente em RAM.")
        self.main_window.list_series.addItem(item)

        self.main_window.list_series.setCurrentItem(item)
        self.main_window.gerenciador_arquivos.carregar_serie_selecionada(item)

        QMessageBox.information(as_qwidget(self.main_window), "Sucesso", f"{nome} processada e anexada na lista com sucesso!")

    def on_subtracao_erro(self, erro: str) -> None:
        self._fechar_progresso_dsa()
        self.store.set_active_tool("Normal")
        if erro == "CANCELADO":
            self.store.set_status_message("Processamento cancelado pelo usuário.")
        else:
            logger.error("Erro na subtração óssea: %s", erro)
            self.store.set_status_message("Erro no processamento da subtração.")
            QMessageBox.critical(as_qwidget(self.main_window), "Erro", f"Ocorreu um erro durante a subtração:\n{erro}")
        if hasattr(self.main_window, "btn_subtracao_ossea") and self.main_window.btn_subtracao_ossea:
            self.main_window.btn_subtracao_ossea.setEnabled(True)

    def aplicar_subtracao_ossea_legada(self) -> None:
        pass

    def on_erro_subtracao(self, mensagem: str) -> None:
        self._fechar_progresso_dsa()
        if hasattr(self.main_window, "btn_subtracao_ossea") and self.main_window.btn_subtracao_ossea:
            self.main_window.btn_subtracao_ossea.setEnabled(True)
        QMessageBox.critical(as_qwidget(self.main_window), "Erro de Processamento", f"Falha na subtração óssea: {mensagem}")

    def on_subtracao_concluida(self, sitk_img_result: Any) -> None:
        self._fechar_progresso_dsa()

        if hasattr(self.main_window, "btn_subtracao_ossea") and self.main_window.btn_subtracao_ossea:
            self.main_window.btn_subtracao_ossea.setEnabled(True)

        self.main_window._sitk_img_ref = sitk_img_result
        vtk_image, np_array, _geom = sitk_to_vtk_and_numpy(sitk_img_result)
        self.main_window._np_view_ref = np_array

        prop_ref = getattr(self.main_window, "_prop_dicom_ref", None)
        if prop_ref is None:
            prop_ref = {"Nome": "Volume Externo", "Modality": "CT"}
            self.main_window._prop_dicom_ref = prop_ref

        is_mr = prop_ref.get("Modality", "") == "MR"
        if is_mr:
            res_ww_wl = calcular_auto_window_mr(np_array)
            if res_ww_wl is not None:
                ww, wl = res_ww_wl
                prop_ref["WindowWidth"] = str(ww)
                prop_ref["WindowCenter"] = str(wl)
                logger.info("[MR WINDOWING - PÓS-EXTRAÇÃO] WW=%.1f WL=%.1f", ww, wl)

        self.main_window.vtk_image_ativa = vtk_image

        if getattr(self.main_window, "coordenador_navegacao", None) is None:
            from navegacao import CoordenadorNavegacao

            try:
                if getattr(self.main_window, "label_boas_vindas", None) is not None:
                    self.main_window.label_boas_vindas.hide()
                    self.main_window.label_boas_vindas.deleteLater()
                    self.main_window.label_boas_vindas = None
            except RuntimeError:
                self.main_window.label_boas_vindas = None

            self.main_window.coordenador_exibicao.show()
            self.main_window.setCentralWidget(self.main_window.coordenador_exibicao)
            self.main_window.coordenador_navegacao = CoordenadorNavegacao(as_qobject(self.main_window), viewer_host=self.main_window)
            self.main_window.coordenador_navegacao.inicializar_visualizacao(
                vtk_image,
                self.main_window.coordenador_exibicao.widget_layout_ativo.visoes,
                janelamento_callback=self.main_window.gerenciador_ferramentas.on_mouse_janelamento_changed,
                espessura_callback=self.main_window.gerenciador_ferramentas.on_mouse_espessura_changed,
            )
            self.main_window.gerenciador_layouts.on_visualizacao_changed("4-up")
        else:
            coord_nav = self.main_window.coordenador_navegacao
            if hasattr(coord_nav, "limpar_bisturi_todas_telas"):
                coord_nav.limpar_bisturi_todas_telas(render=False)
            if hasattr(coord_nav, "atualizar_volume_referencia"):
                coord_nav.atualizar_volume_referencia(vtk_image)
            coord_nav.navegador_2d.atualizar_volume(vtk_image)
            coord_nav.navegador_3d.atualizar_volume(vtk_image)

        if hasattr(self.main_window.coordenador_navegacao, "operador_projecao"):
            self.main_window.coordenador_navegacao.operador_projecao.bounds = vtk_image.GetBounds()

        if hasattr(self.main_window.coordenador_exibicao.widget_layout_ativo, "visoes"):
            for quadrante in self.main_window.coordenador_exibicao.widget_layout_ativo.visoes.values():
                if hasattr(quadrante, "interactor") and quadrante.interactor:
                    quadrante.interactor.GetRenderWindow().Render()
