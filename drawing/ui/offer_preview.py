# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""客户报价 PDF 只读浏览，按需渲染可见的一页。"""

from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import QLabel, QScrollArea, QSizePolicy, QSpinBox

from desktop_style import button, frame, label, layout


class Preview:
    def __init__(self):
        self.panel = frame()
        self.panel.setMinimumWidth(246)
        box = layout(self.panel, vertical=True, margin=9, gap=6)
        self.scroll = QScrollArea()
        self.scroll.setAlignment(Qt.AlignHCenter | Qt.AlignTop)
        self.scroll.setStyleSheet("QScrollArea {background:#DFE9E6;border:0;border-radius:7px;}")
        self.picture = QLabel()
        self.picture.setAlignment(Qt.AlignCenter)
        self.picture.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.scroll.setWidget(self.picture)
        self.note = label("", "note", wrap=True)
        self.note.setAlignment(Qt.AlignCenter)
        box.addWidget(self.note, 1)
        box.addWidget(self.scroll, 1)
        self.bar = frame("pageControls")
        controls = layout(self.bar, gap=3)
        self.minus = button("上页", lambda: self.page.stepDown(), "flat")
        self.plus = button("下页", lambda: self.page.stepUp(), "flat")
        self.page = QSpinBox()
        self.page.setAccessibleName("PDF 预览页码")
        self.page.setMinimum(1)
        self.page.setFixedHeight(29)
        self.page.valueChanged.connect(self.render)
        self.size = button("适合页宽", self.resize, "flat")
        self.size.setCheckable(True)
        self.size.setChecked(True)
        self.size.setToolTip("切换整页与页面宽度")
        for w in (self.minus, self.page, self.plus):
            controls.addWidget(w)
        controls.addStretch()
        controls.addWidget(self.size)
        box.addWidget(self.bar)
        self.watch = _Viewport(self)
        self.scroll.viewport().installEventFilter(self.watch)
        self.clear()

    def clear(self, message=""):
        self.payload = b""
        self.bitmap = None
        self.note.setText(message)
        self.note.show()
        self.picture.clear()
        self.scroll.hide()
        self.bar.hide()

    def set_pdf(self, payload):
        import pypdfium2 as pdfium

        from drawing.scans.pages import _PDF_LOCK

        page = self.page.value() if self.payload else 1
        with _PDF_LOCK, pdfium.PdfDocument(payload) as pdf:
            count = len(pdf)
        self.payload = payload
        self.note.hide()
        self.scroll.show()
        self.bar.show()
        self.page.blockSignals(True)
        self.page.setMaximum(count)
        self.page.setSuffix(f" / {count}")
        self.page.setValue(min(page, count))
        self.page.blockSignals(False)
        self.render()

    def render(self):
        if not self.payload:
            return
        import pypdfium2 as pdfium

        from drawing.scans.pages import _PDF_LOCK

        with _PDF_LOCK, pdfium.PdfDocument(self.payload) as pdf:
            current = self.page.value()
            pg = pdf[current - 1]
            try:
                bitmap = pg.render(scale=2.3)
                try:
                    im = bitmap.to_pil().convert("RGB")
                    data = im.tobytes()
                    self.bitmap = QImage(data, im.width, im.height, im.width * 3, QImage.Format_RGB888).copy()
                finally:
                    bitmap.close()
            finally:
                pg.close()
            self.minus.setEnabled(current > 1)
            self.plus.setEnabled(current < len(pdf))
        self.resize()
        self.scroll.verticalScrollBar().setValue(0)

    def resize(self):
        if self.bitmap is None:
            return
        wide = self.size.isChecked()
        self.size.setText("查看整页" if wide else "适合页宽")
        viewport = self.scroll.viewport()
        width = max(80, viewport.width() - 8)
        if not wide:
            width = min(
                width, max(80, int((viewport.height() - 7) * self.bitmap.width() / self.bitmap.height()))
            )
        dpr = self.picture.devicePixelRatioF()
        pix = QPixmap.fromImage(self.bitmap.scaledToWidth(round(width * dpr), Qt.SmoothTransformation))
        pix.setDevicePixelRatio(dpr)
        self.picture.setPixmap(pix)
        self.picture.resize(pix.deviceIndependentSize().toSize())


class _Viewport(QObject):
    def __init__(self, viewer):
        super().__init__(viewer.panel)
        self.viewer = viewer

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Resize:
            self.viewer.resize()
        return False
