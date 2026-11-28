# -*- coding: utf-8 -*-
"""
Controlador dedicado à ingestão assíncrona de exames a partir de unidades CD/DVD
(detecção óptica, cópia para buffer local, progresso modal e limpeza de temporários).
"""
from __future__ import annotations

from typing import List, Optional

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QFileDialog, QInputDialog, QMessageBox, QProgressDialog

from carregamento.threads_copia_cd import ThreadCopiarCD
from controladores.utils_disco import remover_diretorio_seguro
from core.protocols import ViewerShellProtocol, as_qobject, as_qwidget


class GerenciadorCD:
    """Coordena a detecção, cópia assíncrona e limpeza de mídia óptica (CD/DVD)."""

    def __init__(self, main_window: ViewerShellProtocol) -> None:
        self.main_window: ViewerShellProtocol = main_window
        self.diretorios_temporarios: List[str] = []
        self.thread_copia_cd: Optional[ThreadCopiarCD] = None
        self.progresso_cd_dialog: Optional[QProgressDialog] = None

    def carregar_cd_dvd_dialog(self) -> None:
        unidades = self.main_window.gerenciador_arquivos.detectar_unidades_cd()
        caminho_origem = ""
        parent = as_qwidget(self.main_window)

        if len(unidades) == 1:
            caminho_origem = unidades[0]
        elif len(unidades) > 1:
            escolha, ok = QInputDialog.getItem(
                parent,
                "Selecionar Unidade de CD/DVD",
                "Múltiplas unidades ópticas detectadas. Selecione a unidade:",
                unidades,
                0,
                False,
            )
            if ok and escolha:
                caminho_origem = escolha
        else:
            caminho_origem = QFileDialog.getExistingDirectory(
                parent,
                "Nenhuma Unidade Óptica Detectada — Selecione a Unidade ou Pasta do CD/DVD",
            )

        if caminho_origem:
            self.iniciar_copia_cd(caminho_origem)

    def iniciar_copia_cd(self, caminho_origem: str) -> None:
        self.fechar_dialogo_cd()
        self.main_window.on_status_mensagem(
            f"Copiando arquivos do CD/DVD ({caminho_origem}) para buffer local..."
        )

        dlg = QProgressDialog(
            "Copiando arquivos do CD/DVD para buffer local (SSD/RAM)...",
            "Cancelar",
            0,
            100,
            as_qwidget(self.main_window),
        )
        dlg.setWindowTitle("Carregando Exame de CD/DVD")
        dlg.setWindowModality(Qt.WindowModality.WindowModal)
        dlg.setAutoClose(False)
        dlg.setAutoReset(False)
        dlg.setMinimumDuration(0)
        dlg.setValue(0)
        dlg.show()

        self.progresso_cd_dialog = dlg
        setattr(self.main_window, "progresso_cd_dialog", dlg)

        thread_cd = ThreadCopiarCD(caminho_origem, as_qobject(self.main_window))
        self.thread_copia_cd = thread_cd
        setattr(self.main_window, "thread_copia_cd", thread_cd)
        self.main_window.thread_manager.active_threads.append(thread_cd)

        dlg.canceled.connect(thread_cd.cancelar)
        thread_cd.progresso.connect(self.on_progresso_copia_cd)
        thread_cd.concluido.connect(self.on_copia_cd_concluida)
        thread_cd.erro.connect(self.on_erro_copia_cd)
        thread_cd.cancelado.connect(self.on_copia_cd_cancelada)
        thread_cd.finished.connect(lambda t=thread_cd: self.main_window.thread_manager.cleanup_thread(t))
        thread_cd.finished.connect(thread_cd.deleteLater)
        thread_cd.start()

    def fechar_dialogo_cd(self) -> None:
        dlg = self.progresso_cd_dialog or getattr(self.main_window, "progresso_cd_dialog", None)
        if dlg is not None:
            try:
                dlg.canceled.disconnect()
            except Exception:
                pass
            dlg.close()
        self.progresso_cd_dialog = None
        setattr(self.main_window, "progresso_cd_dialog", None)

    def on_progresso_copia_cd(self, atual: int, total: int) -> None:
        dlg = self.progresso_cd_dialog or getattr(self.main_window, "progresso_cd_dialog", None)
        if dlg is not None:
            dlg.setMaximum(max(1, total))
            dlg.setLabelText(f"Copiando arquivos do CD/DVD para buffer local ({atual}/{total})...")
            dlg.setValue(atual)

    def on_copia_cd_concluida(self, temp_dir_path: str) -> None:
        self.fechar_dialogo_cd()
        if temp_dir_path not in self.diretorios_temporarios:
            self.diretorios_temporarios.append(temp_dir_path)
        dirs_mw = getattr(self.main_window, "diretorios_temporarios_cd", None)
        if isinstance(dirs_mw, list) and temp_dir_path not in dirs_mw:
            dirs_mw.append(temp_dir_path)
        self.main_window.on_status_mensagem("Cópia do CD/DVD concluída. Iniciando leitura DICOM local...")
        self.main_window.gerenciador_arquivos.carregar_diretorio_dicom(temp_dir_path)

    def on_erro_copia_cd(self, msg_erro: str) -> None:
        self.fechar_dialogo_cd()
        self.main_window.on_status_mensagem("Falha ao copiar exame do CD/DVD.")
        if hasattr(self.main_window, "on_erro"):
            getattr(self.main_window, "on_erro")("Erro no Carregamento de CD/DVD", msg_erro)
        else:
            QMessageBox.warning(as_qwidget(self.main_window), "Erro no Carregamento de CD/DVD", msg_erro)

    def on_copia_cd_cancelada(self) -> None:
        self.fechar_dialogo_cd()
        self.main_window.on_status_mensagem("Cópia do CD/DVD cancelada pelo usuário.")

    def cancelar_se_ativo(self) -> None:
        t_cd = self.thread_copia_cd or getattr(self.main_window, "thread_copia_cd", None)
        if t_cd is not None and t_cd.isRunning():
            t_cd.cancelar()

    def limpar_diretorios_temporarios(self) -> None:
        todos = list(self.diretorios_temporarios)
        dirs_mw = getattr(self.main_window, "diretorios_temporarios_cd", None)
        if isinstance(dirs_mw, list):
            for d in dirs_mw:
                if d not in todos:
                    todos.append(d)
            dirs_mw.clear()
        for temp_dir in todos:
            remover_diretorio_seguro(temp_dir)
        self.diretorios_temporarios.clear()
