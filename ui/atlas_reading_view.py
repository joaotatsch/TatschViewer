# -*- coding: utf-8 -*-
"""
Aba de leitura clínica fluida (`Leitura`) do Atlas Educativo (`ui/atlas_reading_view.py`).
Exibe estado vazio limpo quando nada está selecionado, ou tipografia arejada com acentos
laterais sutis (sem caixas fechadas aninhadas nem emojis) ao inspecionar uma estrutura.
"""
from __future__ import annotations

from typing import Optional

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from core.atlas_catalog import AtlasStructureInfo, get_layer_meta
from ui.atlas_aspects_panel import AtlasAspectsPanel
from ui.textos_e_estilos import QSS_SCROLLBAR_VIEWPORT


class AtlasReadingView(QScrollArea):
    """Área scrollável principal da aba `Leitura` do Atlas Educativo."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        vbar = self.verticalScrollBar()
        if vbar is not None:
            vbar.setStyleSheet(QSS_SCROLLBAR_VIEWPORT)
        self.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        self._construir_ui()

    def _construir_ui(self) -> None:
        content = QWidget(self)
        content.setStyleSheet("background: transparent;")
        lay = QVBoxLayout(content)
        lay.setContentsMargins(6, 6, 6, 10)
        lay.setSpacing(10)

        self.aspects_panel = AtlasAspectsPanel(content)
        self.aspects_panel.hide()
        lay.addWidget(self.aspects_panel)

        # Estado vazio minimalista (sem títulos com '—')
        self.empty_state_widget = QWidget(content)
        empty_lay = QVBoxLayout(self.empty_state_widget)
        empty_lay.setContentsMargins(6, 14, 6, 10)
        empty_lay.setSpacing(8)

        self.lbl_empty_msg = QLabel(
            "Clique em qualquer estrutura no exame para ver função, déficit típico e irrigação, ou abra a aba Estruturas.",
            self.empty_state_widget,
        )
        self.lbl_empty_msg.setWordWrap(True)
        self.lbl_empty_msg.setStyleSheet("color: #94a3b8; font-size: 12px;")

        self.lbl_empty_hint = QLabel("", self.empty_state_widget)
        self.lbl_empty_hint.setWordWrap(True)
        self.lbl_empty_hint.setStyleSheet(
            "color: #fbbf24; font-size: 11px; border-left: 3px solid #d97706; padding-left: 8px;"
        )
        self.lbl_empty_hint.hide()

        empty_lay.addWidget(self.lbl_empty_msg)
        empty_lay.addWidget(self.lbl_empty_hint)
        empty_lay.addStretch(1)
        lay.addWidget(self.empty_state_widget)

        # Área de leitura tipográfica (visível apenas com estrutura selecionada)
        self.reading_widget = QWidget(content)
        read_lay = QVBoxLayout(self.reading_widget)
        read_lay.setContentsMargins(2, 2, 2, 4)
        read_lay.setSpacing(10)

        hdr_row = QHBoxLayout()
        hdr_row.setSpacing(8)
        self.lbl_cor_swatch = QLabel(self.reading_widget)
        self.lbl_cor_swatch.setFixedSize(4, 22)
        self.lbl_cor_swatch.setStyleSheet("background: #38bdf8; border-radius: 2px;")
        self.lbl_estrutura_nome = QLabel("", self.reading_widget)
        self.lbl_estrutura_nome.setWordWrap(True)
        self.lbl_estrutura_nome.setStyleSheet("color: #f8fafc; font-size: 14px; font-weight: 700;")
        hdr_row.addWidget(self.lbl_cor_swatch, 0, Qt.AlignmentFlag.AlignVCenter)
        hdr_row.addWidget(self.lbl_estrutura_nome, 1)
        read_lay.addLayout(hdr_row)

        meta_row = QHBoxLayout()
        meta_row.setSpacing(5)
        self.lbl_badge_codigo = QLabel("", self.reading_widget)
        self.lbl_badge_codigo.setStyleSheet(
            "background: #1e293b; color: #e2e8f0; border: 1px solid #334155; border-radius: 4px; "
            "padding: 1px 6px; font-size: 10px; font-weight: 700;"
        )
        self.lbl_badge_hemisferio = QLabel("", self.reading_widget)
        self.lbl_badge_hemisferio.setStyleSheet(
            "background: #13283d; color: #7dd3fc; border: 1px solid #264d73; border-radius: 4px; "
            "padding: 1px 6px; font-size: 10px; font-weight: 700;"
        )
        meta_row.addWidget(self.lbl_badge_codigo)
        meta_row.addWidget(self.lbl_badge_hemisferio)
        meta_row.addStretch(1)
        read_lay.addLayout(meta_row)

        self.lbl_subdivisao = QLabel("", self.reading_widget)
        self.lbl_subdivisao.setWordWrap(True)
        self.lbl_subdivisao.setStyleSheet("color: #94a3b8; font-size: 11px;")
        read_lay.addWidget(self.lbl_subdivisao)

        self.lbl_penfield = QLabel("", self.reading_widget)
        self.lbl_penfield.setWordWrap(True)
        self.lbl_penfield.setStyleSheet(
            "background: rgba(139, 92, 246, 18); color: #ddd6fe; border: none; "
            "border-left: 3px solid #8b5cf6; padding: 5px 8px; font-size: 11px; font-weight: 600;"
        )
        self.lbl_penfield.hide()
        read_lay.addWidget(self.lbl_penfield)

        self.lbl_funcao = self._adicionar_secao_leitura(read_lay, "FUNÇÃO PRINCIPAL", "#38bdf8")
        self.lbl_deficit = self._adicionar_secao_leitura(read_lay, "DÉFICIT / SÍNDROME TÍPICA", "#a855f7")
        self.lbl_arteria = self._adicionar_secao_leitura(read_lay, "IRRIGAÇÃO ARTERIAL", "#f43f5e")
        self.lbl_emergencia = self._adicionar_secao_leitura(
            read_lay,
            "CORRELAÇÃO NA EMERGÊNCIA",
            "#f59e0b",
            bg_tint="rgba(245, 158, 11, 16)",
            fg_text="#fef3c7",
        )

        self.lbl_mni_coord = QLabel("", self.reading_widget)
        self.lbl_mni_coord.setStyleSheet("color: #64748b; font-size: 10px;")
        read_lay.addWidget(self.lbl_mni_coord)

        self.reading_widget.hide()
        lay.addWidget(self.reading_widget)
        lay.addStretch(1)
        self.setWidget(content)

    def _adicionar_secao_leitura(
        self,
        lay: QVBoxLayout,
        titulo: str,
        cor_acento: str,
        *,
        bg_tint: str = "transparent",
        fg_text: str = "#e2e8f0",
    ) -> QLabel:
        bloco = QFrame(self.reading_widget)
        bloco.setStyleSheet(
            f"QFrame {{ background: {bg_tint}; border: none; border-left: 3px solid {cor_acento}; }}"
        )
        b_lay = QVBoxLayout(bloco)
        b_lay.setContentsMargins(9, 4, 6, 4)
        b_lay.setSpacing(2)

        lbl_t = QLabel(titulo, bloco)
        lbl_t.setStyleSheet(f"color: {cor_acento}; font-size: 9px; font-weight: 700; border: none; background: transparent;")
        lbl_v = QLabel("", bloco)
        lbl_v.setWordWrap(True)
        lbl_v.setStyleSheet(f"color: {fg_text}; font-size: 12px; border: none; background: transparent;")

        b_lay.addWidget(lbl_t)
        b_lay.addWidget(lbl_v)
        lay.addWidget(bloco)
        return lbl_v

    def definir_aspects_visivel(self, visivel: bool) -> None:
        self.aspects_panel.setVisible(bool(visivel))

    def exibir_estrutura(
        self,
        info: AtlasStructureInfo,
        hemisphere: str = "Hemisfério Esquerdo",
        mni_mm: Optional[tuple[float, float, float]] = None,
    ) -> None:
        r, g, b = info.color_rgb
        self.lbl_cor_swatch.setStyleSheet(f"background: rgb({r},{g},{b}); border-radius: 2px;")
        self.lbl_estrutura_nome.setText(info.name)
        self.lbl_badge_codigo.setText(info.code)
        self.lbl_badge_hemisferio.setText(hemisphere)
        self.lbl_subdivisao.setText(f"{get_layer_meta(info.layer_id).short_title} · {info.subdivision}")
        if info.penfield_zone:
            self.lbl_penfield.setText(info.penfield_zone)
            self.lbl_penfield.show()
        else:
            self.lbl_penfield.hide()
        self.lbl_funcao.setText(info.primary_function)
        self.lbl_deficit.setText(info.typical_deficit or "—")
        self.lbl_arteria.setText(info.arterial_supply)
        self.lbl_emergencia.setText(info.emergency_note)
        coords = mni_mm if mni_mm is not None else info.mni_centroid_mm
        self.lbl_mni_coord.setText(f"MNI152 aprox.: X={coords[0]:+.0f} · Y={coords[1]:+.0f} · Z={coords[2]:+.0f} mm")

        self.empty_state_widget.hide()
        self.reading_widget.show()
        vbar = self.verticalScrollBar()
        if vbar is not None and not self.aspects_panel.isVisible():
            vbar.setValue(0)

    def limpar_selecao(self, mensagem_hint: Optional[str] = None) -> None:
        self.reading_widget.hide()
        self.empty_state_widget.show()
        if mensagem_hint:
            self.lbl_empty_hint.setText(mensagem_hint)
            self.lbl_empty_hint.show()
        else:
            self.lbl_empty_hint.setText("")
            self.lbl_empty_hint.hide()
