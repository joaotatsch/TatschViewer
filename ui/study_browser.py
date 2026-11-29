# -*- coding: utf-8 -*-
"""
Study Browser clínico (inspiração OHIF):
- Agrupamento hierárquico por Estudo (delegado a `core.study_grouping`).
- Cards com thumbnail assíncrona 64x64 em fila diferida com limite de concorrência
  (`iniciar_fila_thumbnails`, `max_concurrent=2`) para não disputar I/O com a série principal.
- Drag & Drop explícito via `QMimeData` (`application/x-tatschviewer-series`) levando `series_key`.
- Facade compatível com a interface legada de `QListWidget` (`count`, `item`, `currentItem`,
  `setCurrentRow`, `addItem`, `clear`).
"""
from __future__ import annotations

import json
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

from PyQt6.QtCore import QByteArray, QMimeData, QSize, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QDrag, QImage, QPixmap
from PyQt6.QtWidgets import (
    QHBoxLayout, QLabel, QListWidgetItem, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

from carregamento.thumbnails import gerar_thumbnail_bytes_dicom, gerar_thumbnail_bytes_sitk
from core.io_gate import is_foreground_load_active
from core.load_profiler import get_load_profiler
from core.study_grouping import agrupar_series_por_estudo, numero_serie_sort_key
from core.task_runner import TaskContext, TaskRunner
from core.utils_profiling import log_stage_timing
from ui.textos_e_estilos import QSS_SCROLLBAR_VIEWPORT

SERIES_MIME_TYPE: str = "application/x-tatschviewer-series"
_numero_serie_sort_key = numero_serie_sort_key
_agrupar_series_por_estudo = agrupar_series_por_estudo

ThumbDicomFn = Callable[[str, int], Optional[Tuple[bytes, int, int]]]
ThumbSitkFn = Callable[[Any, int], Optional[Tuple[bytes, int, int]]]


class _ElidedStudyTitleLabel(QLabel):
    """QLabel de linha única que aplica elide apenas à descrição do estudo conforme a largura real."""

    def __init__(self, texto_completo: str, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._texto_completo = texto_completo
        self.setText(texto_completo); self.setMinimumWidth(40)

    def full_text(self) -> str: return self._texto_completo

    def _atualizar_elide(self) -> None:
        largura = max(40, self.width() - 2)
        super().setText(self.fontMetrics().elidedText(self._texto_completo, Qt.TextElideMode.ElideRight, largura))

    def resizeEvent(self, event: Any) -> None:
        super().resizeEvent(event); self._atualizar_elide()


class StudyHeaderWidget(QWidget):
    """Cabeçalho de estudo com elide apenas na descrição e data completa (`DD/MM/AAAA`) sempre visível."""

    def __init__(
        self, descricao: str, data_fmt: str = "", qtd_series: int = 0,
        icone_prefixo: str = "📁", parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setStyleSheet("background-color: #161c26; border-radius: 5px;")
        lay = QVBoxLayout(self); lay.setContentsMargins(6, 4, 6, 4); lay.setSpacing(1)
        self.lbl_titulo = _ElidedStudyTitleLabel(f"{icone_prefixo} {descricao}", self)
        self.lbl_titulo.setStyleSheet("color: #e8eef7; font-size: 11px; font-weight: 700; background: transparent;")
        lay.addWidget(self.lbl_titulo)
        partes_sub = [p for p in (data_fmt, f"{qtd_series} {'série' if qtd_series == 1 else 'séries'}" if qtd_series > 0 else "") if p]
        self.lbl_data = QLabel(" · ".join(partes_sub), self)
        self.lbl_data.setStyleSheet("color: #7cc7ff; font-size: 10px; font-weight: 600; background: transparent;")
        if partes_sub: lay.addWidget(self.lbl_data)
        else: self.lbl_data.hide()


class SeriesCardWidget(QWidget):
    """Card compacto de série no Study Browser (thumbnail 52x52 com badge sobreposta + descrição + meta)."""

    def __init__(
        self, descricao: str, modalidade: str, num_fatias: int,
        espessura_mm: str = "", virtual: bool = False, parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(6, 4, 6, 4)
        lay.setSpacing(8)

        self._thumb_box = QWidget(self)
        self._thumb_box.setFixedSize(52, 52)
        self.lbl_thumb = QLabel(self._thumb_box)
        self.lbl_thumb.setGeometry(0, 0, 52, 52)
        self.lbl_thumb.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_thumb.setStyleSheet(
            "background-color:#0b0d11; border:1px solid #2b3342; border-radius:4px; color:#5a6578; font-size:10px;"
        )
        self.lbl_thumb.setText(modalidade or "DCM")

        badge_text = "SUB" if virtual else (modalidade or "DCM")
        badge_bg = (
            "rgba(192, 57, 43, 230)" if virtual else
            "rgba(125, 60, 152, 230)" if modalidade == "MR" else
            "rgba(0, 122, 204, 230)" if modalidade == "CT" else
            "rgba(61, 70, 86, 230)"
        )
        self.lbl_badge = QLabel(badge_text, self._thumb_box)
        self.lbl_badge.setStyleSheet(
            f"background-color:{badge_bg}; color:#ffffff; border-radius:3px; "
            "padding:0px 4px; font-size:9px; font-weight:700;"
        )
        self.lbl_badge.adjustSize()
        self.lbl_badge.move(2, 2)
        self.lbl_badge.raise_()
        lay.addWidget(self._thumb_box)

        col_info = QVBoxLayout()
        col_info.setContentsMargins(0, 1, 0, 1)
        col_info.setSpacing(2)
        self.lbl_desc = QLabel(descricao, self)
        self.lbl_desc.setWordWrap(True)
        self.lbl_desc.setMaximumHeight(32)
        self.lbl_desc.setStyleSheet("color:#e4e8ef; font-size:11px; font-weight:600;")
        col_info.addWidget(self.lbl_desc)

        meta_txt = f"{num_fatias} img" + (f" · {espessura_mm} mm" if espessura_mm else "")
        self.lbl_meta = QLabel(meta_txt, self)
        self.lbl_meta.setStyleSheet("color:#8b95a7; font-size:10px;")
        col_info.addWidget(self.lbl_meta)
        col_info.addStretch(1)
        lay.addLayout(col_info, stretch=1)

    def set_thumbnail_data(self, raw_bytes: bytes, w: int, h: int) -> None:
        qimg = QImage(raw_bytes, w, h, w, QImage.Format.Format_Grayscale8).copy()
        pix = QPixmap.fromImage(qimg).scaled(
            50, 50, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
        )
        self.lbl_thumb.setPixmap(pix)
        self.lbl_badge.raise_()


class SeriesBrowserItemAdapter:
    """Adaptador compatível com `QListWidgetItem` para os controladores existentes."""

    def __init__(self, tree_item: QTreeWidgetItem, label_text: str) -> None:
        self._tree_item = tree_item
        self._label_text = label_text

    def data(self, role: int = int(Qt.ItemDataRole.UserRole)) -> Any:
        return self._tree_item.data(0, role)

    def text(self) -> str:
        return self._label_text


class StudyBrowserWidget(QTreeWidget):
    """
    Painel lateral clínico (Study Browser) agrupado por Estudo, com fila diferida de
    thumbnails (`max_concurrent=2`), scrollbar escura e Drag & Drop via `QMimeData`.
    """

    itemClicked = pyqtSignal(object)  # emite SeriesBrowserItemAdapter (sincronia no 1º clique)
    itemDoubleClicked = pyqtSignal(object)  # emite SeriesBrowserItemAdapter

    def __init__(
        self, parent: Optional[QWidget] = None, task_runner: Optional[TaskRunner] = None,
        dicom_thumb_fn: Optional[ThumbDicomFn] = None, sitk_thumb_fn: Optional[ThumbSitkFn] = None,
    ) -> None:
        super().__init__(parent)
        self._task_runner = task_runner
        self._dicom_thumb_fn: ThumbDicomFn = dicom_thumb_fn or gerar_thumbnail_bytes_dicom
        self._sitk_thumb_fn: ThumbSitkFn = sitk_thumb_fn or gerar_thumbnail_bytes_sitk
        self.setHeaderHidden(True); self.setIndentation(10); self.setAnimated(True)
        self.setDragEnabled(True); self.setDefaultDropAction(Qt.DropAction.CopyAction); self.setUniformRowHeights(False)
        for sb in (self.verticalScrollBar(), self.horizontalScrollBar()):
            if sb is not None:
                sb.setStyleSheet(QSS_SCROLLBAR_VIEWPORT)

        self._study_nodes: Dict[str, QTreeWidgetItem] = {}
        self._study_headers: Dict[str, StudyHeaderWidget] = {}
        self._series_items: List[QTreeWidgetItem] = []
        self._adapters: Dict[int, SeriesBrowserItemAdapter] = {}
        self._series_by_key: Dict[str, Dict[str, Any]] = {}
        self._cards_by_key: Dict[str, SeriesCardWidget] = {}
        self._thumb_queue: List[Tuple[str, str]] = []
        self._thumb_in_flight = self._thumb_generation = self._thumb_total = 0
        self._thumb_max_concurrent: int = 2
        self._thumb_started = self._thumb_bg_marked = self._thumb_paused = False
        self._thumb_t0: float = 0.0
        self._thumb_fallback_timer = QTimer(self)
        self._thumb_fallback_timer.setSingleShot(True)
        self._thumb_fallback_timer.timeout.connect(self.iniciar_fila_thumbnails)
        super().itemClicked.connect(lambda it, _c: self._emitir_item_serie(it, self.itemClicked))
        super().itemDoubleClicked.connect(lambda it, _c: self._emitir_item_serie(it, self.itemDoubleClicked))

    def set_task_runner(self, runner: TaskRunner) -> None:
        self._task_runner = runner

    def _emitir_item_serie(self, tree_item: QTreeWidgetItem, sinal: Any) -> None:
        dados = tree_item.data(0, Qt.ItemDataRole.UserRole)
        if isinstance(dados, dict):
            adapter = self._adapters.get(id(tree_item))
            if adapter is not None:
                sinal.emit(adapter)

    def selecionar_serie_por_id(self, series_id: str) -> bool:
        """Sincroniza destaque/seleção do Study Browser com a série aberta inicialmente."""
        for child in self._series_items:
            dados = child.data(0, Qt.ItemDataRole.UserRole)
            if isinstance(dados, dict) and str(dados.get("id") or "") == str(series_id):
                super().setCurrentItem(child)
                return True
        return False

    def clear(self) -> None:
        super().clear()
        self._study_nodes.clear(); self._study_headers.clear(); self._series_items.clear()
        self._adapters.clear(); self._series_by_key.clear(); self._cards_by_key.clear()
        self._thumb_generation += 1
        self._thumb_queue.clear()
        self._thumb_in_flight = self._thumb_total = 0
        self._thumb_started = self._thumb_paused = False
        if self._thumb_bg_marked:
            self._thumb_bg_marked = False
            get_load_profiler().mark_background_end("thumbnails")
        self._thumb_fallback_timer.stop()

    def _obter_ou_criar_no_estudo(
        self, study_key: str, study_desc: str, study_date: str = "",
        qtd_series: int = 0, icone: str = "📁",
    ) -> QTreeWidgetItem:
        if study_key not in self._study_nodes:
            node = QTreeWidgetItem(self, [""])
            node.setFlags(Qt.ItemFlag.ItemIsEnabled)
            tem_sub = bool(study_date or qtd_series > 0)
            node.setSizeHint(0, QSize(210, 38 if tem_sub else 26))
            node.setToolTip(0, f"{study_desc}\n{study_date}" if study_date else study_desc)
            header = StudyHeaderWidget(study_desc, study_date, qtd_series, icone, parent=self)
            self.setItemWidget(node, 0, header)
            self._study_nodes[study_key] = node
            self._study_headers[study_key] = header
            node.setExpanded(True)
        return self._study_nodes[study_key]

    def popular_series(self, series: List[Dict[str, Any]]) -> None:
        self.clear()
        grupos = agrupar_series_por_estudo(series)
        for study_key, study_desc, study_date, itens_estudo in grupos:
            study_node = self._obter_ou_criar_no_estudo(
                study_key, study_desc, study_date, qtd_series=len(itens_estudo)
            )
            for s in itens_estudo:
                s_id = str(s["SeriesID"])
                files = list(s.get("Files", []))
                num_frames = int(s.get("NumFrames") or len(files))
                desc_serie = str(s.get("Description", "Desconhecida"))
                num_serie = str(s.get("Number", "N/A"))
                modality = str(s.get("Modality", "") or "")
                thick = str(s.get("SliceThickness", "") or "")

                child = QTreeWidgetItem(study_node)
                child.setSizeHint(0, QSize(210, 62))
                payload: Dict[str, Any] = {
                    "id": s_id, "series_key": s_id, "dir": s.get("Directory", ""),
                    "files": files, "slice_index": s.get("SliceIndex"),
                    "modality": modality, "description": desc_serie,
                    "slice_thickness": thick, "num_frames": num_frames,
                }
                child.setData(0, Qt.ItemDataRole.UserRole, payload)
                child.setToolTip(
                    0,
                    f"Série {num_serie}: {desc_serie}\nModalidade: {modality or 'N/A'}\n"
                    f"Imagens: {num_frames}\nEspessura: {thick or 'N/A'} mm\nID: {s_id}",
                )
                card = SeriesCardWidget(
                    f"#{num_serie} {desc_serie}", modality, num_frames, thick, virtual=False, parent=self
                )
                self.setItemWidget(child, 0, card)

                adapter = SeriesBrowserItemAdapter(child, f"Série {num_serie}: {desc_serie} ({num_frames} fatias)")
                self._series_items.append(child)
                self._adapters[id(child)] = adapter
                self._series_by_key[s_id] = payload
                self._cards_by_key[s_id] = card

                if files:
                    self._thumb_queue.append((s_id, files[len(files) // 2]))

        self._thumb_total = len(self._thumb_queue)
        if self._series_items:
            self.setCurrentRow(0)
        if self._thumb_queue and self._task_runner is not None:
            self._thumb_fallback_timer.start(1500)

    def pausar_fila_thumbnails(self) -> None:
        self._thumb_paused = True; self._thumb_fallback_timer.stop()

    def iniciar_fila_thumbnails(self, max_concurrent: int = 2) -> None:
        self._thumb_fallback_timer.stop()
        self._thumb_paused, self._thumb_max_concurrent = False, max(1, int(max_concurrent))
        if not self._thumb_queue or self._task_runner is None:
            return
        if not self._thumb_started:
            self._thumb_started, self._thumb_t0 = True, time.perf_counter()
        self._drenar_fila_thumbnails()

    def _drenar_fila_thumbnails(self) -> None:
        if self._task_runner is None or self._thumb_paused or is_foreground_load_active():
            return
        gen = self._thumb_generation
        thumb_fn = self._dicom_thumb_fn

        while self._thumb_in_flight < self._thumb_max_concurrent and self._thumb_queue:
            series_key, caminho_mid = self._thumb_queue.pop(0)
            self._thumb_in_flight += 1
            if not self._thumb_bg_marked:
                self._thumb_bg_marked = True
                get_load_profiler().mark_background_start("thumbnails")

            def _worker(ctx: TaskContext, path: str = caminho_mid) -> Optional[Tuple[bytes, int, int]]:
                ctx.check_cancelled()
                return thumb_fn(path, 64)

            def _concluir_slot(res: Any = None, skey: str = series_key, expected_gen: int = gen) -> None:
                if expected_gen != self._thumb_generation:
                    return
                self._thumb_in_flight = max(0, self._thumb_in_flight - 1)
                if res is not None:
                    card = self._cards_by_key.get(skey)
                    if card is not None:
                        try:
                            raw_b, w, h = res
                            card.set_thumbnail_data(raw_b, w, h)
                        except RuntimeError:
                            pass
                if self._thumb_queue:
                    self._drenar_fila_thumbnails()
                elif self._thumb_in_flight == 0 and self._thumb_started:
                    self._thumb_started = False
                    if self._thumb_bg_marked:
                        self._thumb_bg_marked = False
                        get_load_profiler().mark_background_end("thumbnails")
                    log_stage_timing(
                        "thumbnails",
                        (time.perf_counter() - self._thumb_t0) * 1000.0,
                        f"{self._thumb_total} series, max_concurrent={self._thumb_max_concurrent}",
                    )

            def _erro_slot(_msg: str, cb: Callable[[Any], None] = _concluir_slot) -> None: cb(None)
            def _cancel_slot(cb: Callable[[Any], None] = _concluir_slot) -> None: cb(None)
            self._task_runner.submit(
                _worker, name=f"thumb_{series_key[:8]}",
                on_finished=_concluir_slot, on_error=_erro_slot, on_cancelled=_cancel_slot,
            )

    def addItem(self, item_or_label: Any) -> None:
        """Suporte compatível para adição de séries virtuais (`[SUB]`) geradas em RAM."""
        if isinstance(item_or_label, QListWidgetItem):
            texto = item_or_label.text()
            dados = item_or_label.data(Qt.ItemDataRole.UserRole) or {}
            tooltip = item_or_label.toolTip()
        else:
            texto, dados, tooltip = str(item_or_label), {}, ""

        study_node = self._obter_ou_criar_no_estudo("__virtual__", "Séries Virtuais (RAM)", "", qtd_series=0, icone="⚡")
        child = QTreeWidgetItem(study_node)
        child.setSizeHint(0, QSize(210, 62))

        s_key = f"virtual_{len(self._series_items)}"
        if isinstance(dados, dict):
            dados = dict(dados)
            dados.setdefault("id", s_key)
            dados.setdefault("series_key", s_key)
        child.setData(0, Qt.ItemDataRole.UserRole, dados)
        child.setToolTip(0, tooltip or texto)

        sitk_img = dados.get("sitk_image") if isinstance(dados, dict) else None
        num_slices = int(sitk_img.GetSize()[2]) if sitk_img is not None and sitk_img.GetDimension() >= 3 else 1
        card = SeriesCardWidget(texto, "SUB", num_slices, virtual=True, parent=self)
        if sitk_img is not None:
            res_thumb = self._sitk_thumb_fn(sitk_img, 64)
            if res_thumb is not None:
                card.set_thumbnail_data(*res_thumb)

        self.setItemWidget(child, 0, card)
        adapter = SeriesBrowserItemAdapter(child, texto)
        self._series_items.append(child)
        self._adapters[id(child)] = adapter
        if isinstance(dados, dict):
            self._series_by_key[s_key] = dados
        self._cards_by_key[s_key] = card

    def resolver_serie_por_key(self, series_key: str) -> Optional[Dict[str, Any]]: return self._series_by_key.get(series_key)
    def count(self) -> int: return len(self._series_items)
    def item(self, index: int) -> Optional[SeriesBrowserItemAdapter]:
        return self._adapters.get(id(self._series_items[index])) if 0 <= index < len(self._series_items) else None
    def currentItem(self) -> Optional[SeriesBrowserItemAdapter]:  # type: ignore[override]
        cur = super().currentItem()
        return self._adapters.get(id(cur)) if cur is not None else None
    def setCurrentRow(self, row: int) -> None:
        if 0 <= row < len(self._series_items): super().setCurrentItem(self._series_items[row])

    def setCurrentItem(self, item: Any, *args: Any, **kwargs: Any) -> None:  # type: ignore[override]
        if isinstance(item, SeriesBrowserItemAdapter):
            super().setCurrentItem(item._tree_item)
        elif isinstance(item, QListWidgetItem) and self._series_items:
            super().setCurrentItem(self._series_items[-1])
        elif isinstance(item, QTreeWidgetItem):
            super().setCurrentItem(item)

    def startDrag(self, supportedActions: Qt.DropAction) -> None:
        cur = super().currentItem()
        if cur is None:
            return
        dados = cur.data(0, Qt.ItemDataRole.UserRole)
        if not isinstance(dados, dict):
            return
        series_key = str(dados.get("series_key") or dados.get("id") or "")
        payload_mime: Dict[str, Any] = {
            "series_key": series_key,
            "id": str(dados.get("id") or ""),
            "virtual": bool(dados.get("virtual", False)),
        }
        mime = QMimeData()
        mime.setData(SERIES_MIME_TYPE, QByteArray(json.dumps(payload_mime).encode("utf-8")))
        drag = QDrag(self)
        drag.setMimeData(mime)
        card = self._cards_by_key.get(series_key)
        if card is not None:
            drag.setPixmap(card.grab())
        drag.exec(Qt.DropAction.CopyAction)
