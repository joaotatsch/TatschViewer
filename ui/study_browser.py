# -*- coding: utf-8 -*-
"""
Study Browser clínico (inspiração OHIF):
- Agrupamento hierárquico por Estudo.
- Cards com thumbnail assíncrona 64x64 (gerada via TaskRunner), badge de modalidade
  (CT/MR/[SUB]), descrição em até 2 linhas e contagem de fatias + espessura.
- Drag & Drop explícito via QMimeData (`application/x-tatschviewer-series`) levando
  `series_key` (não depende de `currentItem()`).
- Facade compatível com a interface legada de `QListWidget` (`count`, `item`, `currentItem`,
  `setCurrentRow`, `addItem`, `clear`) para migração zero-risco.
"""
from __future__ import annotations

import json
import logging
import os
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
from PyQt6.QtCore import QByteArray, QMimeData, QSize, Qt, pyqtSignal
from PyQt6.QtGui import QDrag, QImage, QPixmap
from PyQt6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QListWidgetItem,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.task_runner import TaskContext, TaskRunner
from ui.textos_e_estilos import QSS_SCROLLBAR_VIEWPORT

logger = logging.getLogger(__name__)

SERIES_MIME_TYPE: str = "application/x-tatschviewer-series"


def _numero_serie_sort_key(serie: Dict[str, Any]) -> Tuple[int, int, str]:
    raw = str(serie.get("Number", "") or "").strip()
    try:
        return (0, int(raw), str(serie.get("Description", "") or ""))
    except ValueError:
        return (1, 0, str(serie.get("Description", "") or ""))


def _agrupar_series_por_estudo(series: List[Dict[str, Any]]) -> List[Tuple[str, str, str, List[Dict[str, Any]]]]:
    """
    Agrupa séries por estudo de forma determinística e sem duplicação de cabeçalhos:
    - Normaliza `StudyInstanceUID` (strip).
    - Se houver exatamente 1 `StudyInstanceUID` não-vazio no exame, séries sem UID são
      anexadas ao mesmo estudo (evitando dividir séries acima e abaixo de `"Estudo DICOM"`).
    - Caso múltiplas séries não possuam UID, agrupa pelo diretório comum em vez de subpastas.
    - Seleciona a melhor `StudyDescription` e `StudyDate` não-vazias dentro de cada estudo,
      devolvendo `(chave, descricao_estudo, data_dd_mm_aaaa, itens)` para exibição em subtítulo
      sem jamais truncar a data completa.
    """
    uids_validos = {
        str(s.get("StudyInstanceUID") or "").strip()
        for s in series
        if str(s.get("StudyInstanceUID") or "").strip()
    }
    uid_unico = next(iter(uids_validos)) if len(uids_validos) == 1 else ""

    dirs_sem_uid = [
        str(s.get("Directory") or "").strip()
        for s in series
        if not str(s.get("StudyInstanceUID") or "").strip() and str(s.get("Directory") or "").strip()
    ]
    raiz_comum = "Estudo"
    if dirs_sem_uid:
        try:
            raiz_comum = os.path.commonpath(dirs_sem_uid)
        except ValueError:
            raiz_comum = dirs_sem_uid[0]

    grupos: Dict[str, List[Dict[str, Any]]] = {}
    ordem_chaves: List[str] = []
    for s in series:
        uid = str(s.get("StudyInstanceUID") or "").strip()
        if not uid:
            uid = uid_unico if uid_unico else f"__dir__:{raiz_comum}"
        if uid not in grupos:
            grupos[uid] = []
            ordem_chaves.append(uid)
        grupos[uid].append(s)

    resultado: List[Tuple[str, str, str, List[Dict[str, Any]]]] = []
    for chave in ordem_chaves:
        itens = sorted(grupos[chave], key=_numero_serie_sort_key)
        study_desc = next(
            (str(x.get("StudyDescription") or "").strip() for x in itens if str(x.get("StudyDescription") or "").strip()),
            "Estudo DICOM",
        )
        study_date = next(
            (str(x.get("StudyDate") or "").strip() for x in itens if str(x.get("StudyDate") or "").strip()),
            "",
        )
        if len(study_date) == 8 and study_date.isdigit():
            study_date_fmt = f"{study_date[6:8]}/{study_date[4:6]}/{study_date[0:4]}"
        else:
            study_date_fmt = study_date
        resultado.append((chave, study_desc, study_date_fmt, itens))
    return resultado


class _ElidedStudyTitleLabel(QLabel):
    """QLabel de linha única que aplica elide apenas à descrição do estudo conforme a largura real."""

    def __init__(self, texto_completo: str, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._texto_completo = texto_completo
        self.setText(texto_completo)
        self.setMinimumWidth(40)

    def full_text(self) -> str:
        return self._texto_completo

    def _atualizar_elide(self) -> None:
        largura = max(40, self.width() - 2)
        elidido = self.fontMetrics().elidedText(self._texto_completo, Qt.TextElideMode.ElideRight, largura)
        super().setText(elidido)

    def resizeEvent(self, event: Any) -> None:
        super().resizeEvent(event)
        self._atualizar_elide()


class StudyHeaderWidget(QWidget):
    """Cabeçalho de estudo com elide apenas na descrição e data completa (`DD/MM/AAAA`) sempre visível."""

    def __init__(
        self,
        descricao: str,
        data_fmt: str = "",
        qtd_series: int = 0,
        icone_prefixo: str = "📁",
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setStyleSheet("background-color: #161c26; border-radius: 5px;")

        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 4, 6, 4)
        lay.setSpacing(1)

        self.lbl_titulo = _ElidedStudyTitleLabel(f"{icone_prefixo} {descricao}", self)
        self.lbl_titulo.setStyleSheet("color: #e8eef7; font-size: 11px; font-weight: 700; background: transparent;")
        lay.addWidget(self.lbl_titulo)

        partes_sub: List[str] = []
        if data_fmt:
            partes_sub.append(data_fmt)
        if qtd_series > 0:
            suf = "série" if qtd_series == 1 else "séries"
            partes_sub.append(f"{qtd_series} {suf}")

        self.lbl_data = QLabel(" · ".join(partes_sub), self)
        self.lbl_data.setStyleSheet("color: #7cc7ff; font-size: 10px; font-weight: 600; background: transparent;")
        if partes_sub:
            lay.addWidget(self.lbl_data)
        else:
            self.lbl_data.hide()


def gerar_thumbnail_bytes_dicom(caminho_arquivo: str, size: int = 64) -> Optional[Tuple[bytes, int, int]]:
    """
    Decodifica apenas 1 fatia central (baixo custo de RAM/CPU) e devolve
    `(bytes_uint8_grayscale, largura, altura)` pronto para criar `QImage` na main thread.
    """
    try:
        import SimpleITK as sitk

        img = sitk.ReadImage(caminho_arquivo)
        arr = sitk.GetArrayFromImage(img)
        if arr.ndim == 3:
            arr = arr[arr.shape[0] // 2]
        elif arr.ndim == 4:
            arr = arr[arr.shape[0] // 2, :, :, 0]
        if arr.ndim == 3 and arr.shape[-1] in (3, 4):
            arr = 0.299 * arr[..., 0] + 0.587 * arr[..., 1] + 0.114 * arr[..., 2]
        if arr.ndim != 2 or arr.size == 0:
            return None

        arr_f = arr.astype(np.float32, copy=False)
        p_lo, p_hi = float(np.percentile(arr_f, 2.0)), float(np.percentile(arr_f, 98.0))
        if p_hi <= p_lo:
            p_hi = p_lo + 1.0
        norm = np.clip((arr_f - p_lo) / (p_hi - p_lo), 0.0, 1.0)
        u8 = (norm * 255.0).astype(np.uint8)

        # Subamostragem simples por stride para caber em ~64x64 antes do QImage
        h, w = u8.shape
        step_y = max(1, h // size)
        step_x = max(1, w // size)
        sub = np.ascontiguousarray(u8[::step_y, ::step_x])
        return sub.tobytes(), int(sub.shape[1]), int(sub.shape[0])
    except Exception as exc:
        logger.debug("Thumbnail ignorada para '%s': %s", caminho_arquivo, exc)
        return None


def gerar_thumbnail_bytes_sitk(sitk_image: Any, size: int = 64) -> Optional[Tuple[bytes, int, int]]:
    """Gera thumbnail da fatia central de um volume SimpleITK virtual em RAM."""
    try:
        import SimpleITK as sitk

        arr = sitk.GetArrayViewFromImage(sitk_image)
        if arr.ndim == 3:
            sl = arr[arr.shape[0] // 2]
        elif arr.ndim == 2:
            sl = arr
        else:
            return None
        if sl.size == 0:
            return None

        arr_f = sl.astype(np.float32, copy=False)
        p_lo, p_hi = float(np.percentile(arr_f, 5.0)), float(np.percentile(arr_f, 99.0))
        if p_hi <= p_lo:
            p_hi = p_lo + 1.0
        u8 = (np.clip((arr_f - p_lo) / (p_hi - p_lo), 0.0, 1.0) * 255.0).astype(np.uint8)
        h, w = u8.shape
        sub = np.ascontiguousarray(u8[:: max(1, h // size), :: max(1, w // size)])
        return sub.tobytes(), int(sub.shape[1]), int(sub.shape[0])
    except Exception:
        return None


class SeriesCardWidget(QWidget):
    """Card compacto de série no Study Browser (thumbnail 52x52 com badge sobreposta + descrição + meta)."""

    def __init__(
        self,
        descricao: str,
        modalidade: str,
        num_fatias: int,
        espessura_mm: str = "",
        virtual: bool = False,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(6, 4, 6, 4)
        lay.setSpacing(8)

        # Container da thumbnail com a badge CT/MR/[SUB] sobreposta no canto superior esquerdo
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
        if virtual:
            badge_bg = "rgba(192, 57, 43, 230)"
        elif modalidade == "MR":
            badge_bg = "rgba(125, 60, 152, 230)"
        elif modalidade == "CT":
            badge_bg = "rgba(0, 122, 204, 230)"
        else:
            badge_bg = "rgba(61, 70, 86, 230)"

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

        meta_txt = f"{num_fatias} img"
        if espessura_mm:
            meta_txt += f" · {espessura_mm} mm"
        self.lbl_meta = QLabel(meta_txt, self)
        self.lbl_meta.setStyleSheet("color:#8b95a7; font-size:10px;")
        col_info.addWidget(self.lbl_meta)
        col_info.addStretch(1)

        lay.addLayout(col_info, stretch=1)

    def set_thumbnail_data(self, raw_bytes: bytes, w: int, h: int) -> None:
        qimg = QImage(raw_bytes, w, h, w, QImage.Format.Format_Grayscale8).copy()
        pix = QPixmap.fromImage(qimg).scaled(
            50,
            50,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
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
    Painel lateral clínico (Study Browser) agrupado por Estudo, com thumbnails
    assíncronas, scrollbar escura e Drag & Drop via `QMimeData` com `series_key` explícito.
    """

    itemDoubleClicked = pyqtSignal(object)  # emite SeriesBrowserItemAdapter

    def __init__(self, parent: Optional[QWidget] = None, task_runner: Optional[TaskRunner] = None) -> None:
        super().__init__(parent)
        self._task_runner = task_runner
        self.setHeaderHidden(True)
        self.setIndentation(10)
        self.setAnimated(True)
        self.setDragEnabled(True)
        self.setDefaultDropAction(Qt.DropAction.CopyAction)
        self.setUniformRowHeights(False)
        self.verticalScrollBar().setStyleSheet(QSS_SCROLLBAR_VIEWPORT)
        self.horizontalScrollBar().setStyleSheet(QSS_SCROLLBAR_VIEWPORT)

        self._study_nodes: Dict[str, QTreeWidgetItem] = {}
        self._study_headers: Dict[str, StudyHeaderWidget] = {}
        self._series_items: List[QTreeWidgetItem] = []
        self._adapters: Dict[int, SeriesBrowserItemAdapter] = {}
        self._series_by_key: Dict[str, Dict[str, Any]] = {}
        self._cards_by_key: Dict[str, SeriesCardWidget] = {}

        super().itemDoubleClicked.connect(self._on_tree_double_clicked)

    def set_task_runner(self, runner: TaskRunner) -> None:
        self._task_runner = runner

    def _on_tree_double_clicked(self, tree_item: QTreeWidgetItem, _col: int) -> None:
        dados = tree_item.data(0, Qt.ItemDataRole.UserRole)
        if isinstance(dados, dict):
            adapter = self._adapters.get(id(tree_item))
            if adapter is not None:
                self.itemDoubleClicked.emit(adapter)

    def clear(self) -> None:
        super().clear()
        self._study_nodes.clear()
        self._study_headers.clear()
        self._series_items.clear()
        self._adapters.clear()
        self._series_by_key.clear()
        self._cards_by_key.clear()

    def _obter_ou_criar_no_estudo(
        self,
        study_key: str,
        study_desc: str,
        study_date: str = "",
        qtd_series: int = 0,
        icone: str = "📁",
    ) -> QTreeWidgetItem:
        if study_key not in self._study_nodes:
            node = QTreeWidgetItem(self, [""])
            node.setFlags(Qt.ItemFlag.ItemIsEnabled)
            tem_sub = bool(study_date or qtd_series > 0)
            node.setSizeHint(0, QSize(210, 38 if tem_sub else 26))
            node.setToolTip(0, f"{study_desc}\n{study_date}" if study_date else study_desc)

            header = StudyHeaderWidget(
                descricao=study_desc,
                data_fmt=study_date,
                qtd_series=qtd_series,
                icone_prefixo=icone,
                parent=self,
            )
            self.setItemWidget(node, 0, header)
            self._study_nodes[study_key] = node
            self._study_headers[study_key] = header
            node.setExpanded(True)
        return self._study_nodes[study_key]

    def popular_series(self, series: List[Dict[str, Any]]) -> None:
        self.clear()
        grupos = _agrupar_series_por_estudo(series)
        for study_key, study_desc, study_date, itens_estudo in grupos:
            study_node = self._obter_ou_criar_no_estudo(
                study_key,
                study_desc,
                study_date,
                qtd_series=len(itens_estudo),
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
                    "id": s_id,
                    "series_key": s_id,
                    "dir": s.get("Directory", ""),
                    "files": files,
                    "slice_index": s.get("SliceIndex"),
                    "modality": modality,
                    "description": desc_serie,
                    "slice_thickness": thick,
                    "num_frames": num_frames,
                }
                child.setData(0, Qt.ItemDataRole.UserRole, payload)
                child.setToolTip(
                    0,
                    f"Série {num_serie}: {desc_serie}\nModalidade: {modality or 'N/A'}\n"
                    f"Imagens: {num_frames}\nEspessura: {thick or 'N/A'} mm\nID: {s_id}",
                )

                card = SeriesCardWidget(
                    descricao=f"#{num_serie} {desc_serie}",
                    modalidade=modality,
                    num_fatias=num_frames,
                    espessura_mm=thick,
                    virtual=False,
                    parent=self,
                )
                self.setItemWidget(child, 0, card)

                adapter = SeriesBrowserItemAdapter(child, f"Série {num_serie}: {desc_serie} ({num_frames} fatias)")
                self._series_items.append(child)
                self._adapters[id(child)] = adapter
                self._series_by_key[s_id] = payload
                self._cards_by_key[s_id] = card

                if files:
                    mid_file = files[len(files) // 2]
                    self._agendar_thumbnail_arquivo(s_id, mid_file)

        if self._series_items:
            self.setCurrentRow(0)

    def _agendar_thumbnail_arquivo(self, series_key: str, caminho_mid: str) -> None:
        if self._task_runner is None:
            return

        def _worker(ctx: TaskContext) -> Optional[Tuple[bytes, int, int]]:
            ctx.check_cancelled()
            return gerar_thumbnail_bytes_dicom(caminho_mid)

        handle = self._task_runner.submit(_worker, name=f"thumb_{series_key[:8]}")

        def _on_thumb(res: Any, skey: str = series_key) -> None:
            if res is None:
                return
            card = self._cards_by_key.get(skey)
            if card is not None:
                try:
                    raw_b, w, h = res
                    card.set_thumbnail_data(raw_b, w, h)
                except RuntimeError:
                    pass

        handle.signals.finished.connect(_on_thumb)

    def addItem(self, item_or_label: Any) -> None:
        """Suporte compatível para adição de séries virtuais (`[SUB]`) geradas em RAM."""
        if isinstance(item_or_label, QListWidgetItem):
            texto = item_or_label.text()
            dados = item_or_label.data(Qt.ItemDataRole.UserRole) or {}
            tooltip = item_or_label.toolTip()
        else:
            texto = str(item_or_label)
            dados = {}
            tooltip = ""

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
        card = SeriesCardWidget(
            descricao=texto,
            modalidade="SUB",
            num_fatias=num_slices,
            virtual=True,
            parent=self,
        )
        if sitk_img is not None:
            res_thumb = gerar_thumbnail_bytes_sitk(sitk_img)
            if res_thumb is not None:
                card.set_thumbnail_data(*res_thumb)

        self.setItemWidget(child, 0, card)
        adapter = SeriesBrowserItemAdapter(child, texto)
        self._series_items.append(child)
        self._adapters[id(child)] = adapter
        if isinstance(dados, dict):
            self._series_by_key[s_key] = dados
        self._cards_by_key[s_key] = card

    def resolver_serie_por_key(self, series_key: str) -> Optional[Dict[str, Any]]:
        return self._series_by_key.get(series_key)

    # --- API compatível com QListWidget ---
    def count(self) -> int:
        return len(self._series_items)

    def item(self, index: int) -> Optional[SeriesBrowserItemAdapter]:
        if 0 <= index < len(self._series_items):
            return self._adapters.get(id(self._series_items[index]))
        return None

    def currentItem(self) -> Optional[SeriesBrowserItemAdapter]:
        cur = super().currentItem()
        if cur is not None:
            return self._adapters.get(id(cur))
        return None

    def setCurrentRow(self, row: int) -> None:
        if 0 <= row < len(self._series_items):
            super().setCurrentItem(self._series_items[row])

    def setCurrentItem(self, item: Any, *args: Any, **kwargs: Any) -> None:  # type: ignore[override]
        if isinstance(item, SeriesBrowserItemAdapter):
            super().setCurrentItem(item._tree_item)
        elif isinstance(item, QListWidgetItem) and self._series_items:
            super().setCurrentItem(self._series_items[-1])
        elif isinstance(item, QTreeWidgetItem):
            super().setCurrentItem(item)

    # --- Drag & Drop explícito via QMimeData com `series_key` ---
    def startDrag(self, supportedActions: Qt.DropAction) -> None:
        cur = super().currentItem()
        if cur is None:
            return
        dados = cur.data(0, Qt.ItemDataRole.UserRole)
        if not isinstance(dados, dict):
            return

        payload_mime = {
            "series_key": str(dados.get("series_key") or dados.get("id") or ""),
            "id": str(dados.get("id") or ""),
            "virtual": bool(dados.get("virtual", False)),
        }
        mime = QMimeData()
        mime.setData(SERIES_MIME_TYPE, QByteArray(json.dumps(payload_mime).encode("utf-8")))

        drag = QDrag(self)
        drag.setMimeData(mime)
        card = self._cards_by_key.get(payload_mime["series_key"])
        if card is not None:
            drag.setPixmap(card.grab())
        drag.exec(Qt.DropAction.CopyAction)
