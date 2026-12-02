from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from .controls import SettingComboBox, SettingDoubleSpinBox, SettingSpinBox
from .models import source_fingerprints
from .paper import PAPERS, Paper, source_mm
from .print_canvas import PrintCanvas
from .print_color import ColorChoice
from .workers import PrintWorker


def caption(text):
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setObjectName("caption")
    label.setWordWrap(True)
    return label


def decimal(low, high, suffix):
    box = SettingDoubleSpinBox()
    box.setRange(low, high)
    box.setDecimals(3)
    box.setSuffix(suffix)
    box.setKeyboardTracking(False)
    return box


def size_label(size):
    return " × ".join(f"{v:.2f}".rstrip("0").rstrip(".") for v in size) + " mm"


class PrintDialog(QDialog):
    def __init__(self, asset, folder, reference=300, parent=None, *, preview=None):
        super().__init__(parent)
        self.setWindowFlags(
            Qt.WindowType.Dialog
            | Qt.WindowType.WindowTitleHint
            | Qt.WindowType.WindowSystemMenuHint
            | Qt.WindowType.WindowCloseButtonHint
            | Qt.WindowType.WindowMinMaxButtonsHint
        )
        self.setWindowTitle(f"인쇄 크기 — {asset.path.name}")
        self.resize(920, 640)
        self.asset, self.folder, self.reference = asset, Path(folder), reference
        self.source_stamp = source_fingerprints([asset])
        self.saved = None
        self.preview_worker = self.export_worker = None
        self.cache = {}
        if preview:
            self.cache[0] = preview
        self.output_profile = self.input_profile = None
        self.page_index = 0
        self.paper = Paper(*PAPERS["A4"])
        outer = QVBoxLayout(self)
        outer.setContentsMargins(18, 16, 18, 14)
        outer.setSpacing(12)
        body = QHBoxLayout()
        body.setSpacing(18)
        outer.addLayout(body, 1)
        left = QVBoxLayout()
        body.addLayout(left, 1)
        self.canvas = PrintCanvas()
        left.addWidget(self.canvas, 1)
        under = QHBoxLayout()
        left.addLayout(under)
        self.dimensions = caption("")
        under.addWidget(self.dimensions, 1)
        self.page = SettingSpinBox()
        self.page.setRange(1, asset.frames)
        self.page.setSuffix(f" / {asset.frames}쪽")
        self.page.setVisible(asset.is_pdf and asset.frames > 1)
        self.page.setKeyboardTracking(False)
        under.addWidget(self.page)
        self.panel = QWidget()
        side = QVBoxLayout(self.panel)
        side.setContentsMargins(0, 0, 4, 0)
        side.setSpacing(12)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(self.panel)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setFixedWidth(304)
        body.addWidget(scroll)
        self.current = QLabel()
        self.current.setObjectName("heading")
        side.addWidget(caption("현재 인쇄 크기"))
        side.addWidget(self.current)
        self.basis = caption("")
        side.addWidget(self.basis)
        form = QFormLayout()
        side.addLayout(form)
        self.preset = SettingComboBox()
        self.preset.addItems([*PAPERS, "원본 비율", "사용자 지정"])
        self.preset.setCurrentText("A4")
        self.direction = SettingComboBox()
        self.direction.addItems(["세로", "가로"])
        self.width, self.height = (decimal(0.1, 5080, " mm") for _ in range(2))
        form.addRow("용지", self.preset)
        form.addRow("방향", self.direction)
        form.addRow("너비", self.width)
        form.addRow("높이", self.height)
        self.paper_form = form
        self.zoom = decimal(1, 10000, " %")
        self.zoom.setDecimals(2)
        self.zoom.setSingleStep(5)
        form.addRow("원본 대비 배율", self.zoom)
        fit_buttons = QHBoxLayout()
        self.fit = QPushButton("전체 맞춤")
        self.fill = QPushButton("가득 채우기")
        fit_buttons.addWidget(self.fit)
        fit_buttons.addWidget(self.fill)
        side.addLayout(fit_buttons)
        self.hint = caption(
            "사진이나 페이지를 끌어 위치를 옮기세요. 모서리를 끌면 비율을 유지하며 크기가 바뀝니다."
        )
        side.addWidget(self.hint)
        self.format = SettingComboBox()
        self.format.addItem("PDF", "pdf")
        if not asset.is_pdf:
            self.format.addItem("TIFF", "tiff")
            if (
                not asset.edits.active
                and asset.frames == 1
                and asset.format in {"PNG", "JPEG", "TIFF"}
            ):
                self.format.addItem(f"{asset.format} · 인쇄 크기만 변경", "photo")
        output_form = QFormLayout()
        output_form.addRow("저장 형식", self.format)
        side.addLayout(output_form)
        if asset.is_pdf and asset.frames > 1:
            side.addWidget(caption(f"같은 용지·배치 설정을 전체 {asset.frames}쪽에 적용합니다."))
        self.advanced = QPushButton("색상 관리")
        self.advanced.setCheckable(True)
        self.advanced.setObjectName("subtle")
        side.addWidget(self.advanced, 0, Qt.AlignmentFlag.AlignLeft)
        self.color_panel = QWidget()
        cf = QFormLayout(self.color_panel)
        cf.setContentsMargins(0, 0, 0, 0)
        self.color = SettingComboBox()
        self.color.addItem("원본 유지", None)
        self.color.addItem("sRGB로 변환", "srgb")
        self.color.addItem("CMYK로 변환", "cmyk")
        cf.addRow("색상", self.color)
        self.output_icc = QPushButton("출력 ICC 선택…")
        self.input_icc = QPushButton("입력 ICC 선택…")
        cf.addRow("인쇄 프로파일", self.output_icc)
        cf.addRow("ICC 없는 원본", self.input_icc)
        self.assume = QCheckBox("미지정 RGB·회색은 sRGB로 해석")
        cf.addRow(self.assume)
        self.intent = SettingComboBox()
        for name, value in (("상대 색도", 1), ("지각", 0), ("절대 색도", 3), ("채도", 2)):
            self.intent.addItem(name, value)
        cf.addRow("렌더링 인텐트", self.intent)
        self.bpc = QCheckBox("검은점 보정")
        self.bpc.setChecked(True)
        cf.addRow(self.bpc)
        cf.addRow(
            caption("색상 변환은 저장할 때 적용됩니다. 위 미리보기는 인쇄 배치를 보여줍니다.")
        )
        self.color_form = cf
        side.addWidget(self.color_panel)
        self.color_panel.hide()
        side.addStretch()
        self.message = caption("")
        self.message.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.message.hide()
        outer.addWidget(self.message)
        bottom = QHBoxLayout()
        outer.addLayout(bottom)
        self.choose = QPushButton()
        self._folder_label()
        bottom.addWidget(self.choose)
        bottom.addStretch()
        self.close_button = QPushButton("닫기")
        self.save = QPushButton("사본 저장")
        self.save.setObjectName("primary")
        self.save.setDefault(True)
        bottom.addWidget(self.close_button)
        bottom.addWidget(self.save)
        self.advanced.toggled.connect(self.color_panel.setVisible)
        self.format.currentIndexChanged.connect(self._format_changed)
        self.color.currentIndexChanged.connect(self._color_rows)
        self.output_icc.clicked.connect(lambda: self._choose_profile(True))
        self.input_icc.clicked.connect(lambda: self._choose_profile(False))
        self.choose.clicked.connect(self._choose_folder)
        self.save.clicked.connect(self._save)
        self.close_button.clicked.connect(self.reject)
        self.page.valueChanged.connect(self._select_page)
        self.preset.currentIndexChanged.connect(self._preset)
        self.direction.currentIndexChanged.connect(self._preset)
        self.zoom.valueChanged.connect(self._zoom_changed)
        self.width.valueChanged.connect(lambda: self._custom("width"))
        self.height.valueChanged.connect(lambda: self._custom("height"))
        self.canvas.changed.connect(self._update)
        self.fit.clicked.connect(
            lambda: self._update(Paper(self.paper.width_mm, self.paper.height_mm))
        )
        self.fill.clicked.connect(self._fill)
        self._color_rows()
        self._preset()
        self._select_page(1)

    def _folder_label(self):
        self.choose.setText(f"저장 폴더 · {self.folder.name or self.folder}")
        self.choose.setToolTip(str(self.folder))

    def _choose_folder(self):
        name = QFileDialog.getExistingDirectory(self, "인쇄 사본 저장 폴더", str(self.folder))
        if name:
            self.folder = Path(name)
            self._folder_label()

    def _choose_profile(self, output):
        path, _ = QFileDialog.getOpenFileName(
            self, "ICC 프로파일 선택", "", "ICC (*.icc *.icm *.ICC *.ICM)"
        )
        if path:
            if output:
                self.output_profile = Path(path)
                self.output_icc.setText(self.output_profile.name)
            else:
                self.input_profile = Path(path)
                self.input_icc.setText(self.input_profile.name)

    def _color_rows(self):
        mode = self.color.currentData()
        self.color_form.setRowVisible(self.output_icc, mode == "cmyk")
        for widget in (self.input_icc, self.assume, self.intent, self.bpc):
            self.color_form.setRowVisible(widget, mode is not None)

    def _preset(self):
        custom = self.preset.currentText() not in PAPERS
        self.paper_form.setRowVisible(self.width, custom)
        self.paper_form.setRowVisible(self.height, custom)
        self.paper_form.setRowVisible(self.direction, not custom)
        if self.preset.currentText() == "원본 비율":
            w, h = source_mm(self.asset, self.reference, self.page_index)
            with QSignalBlocker(self.width):
                self.width.setValue(w)
        if custom:
            self._custom("width")
            return
        w, h = PAPERS[self.preset.currentText()]
        if self.direction.currentIndex() == 1:
            w, h = h, w
        with QSignalBlocker(self.width), QSignalBlocker(self.height):
            self.width.setValue(w)
            self.height.setValue(h)
        self._update(Paper(w, h))

    def _custom(self, axis):
        w, h = self.width.value(), self.height.value()
        if self.preset.currentText() == "원본 비율":
            original = source_mm(self.asset, self.reference, self.page_index)
            ratio = original[0] / original[1]
            if axis == "height":
                w = h * ratio
            else:
                h = w / ratio
            k = min(1, 5080 / max(w, h))
            w, h = w * k, h * k
            if min(w, h) < 0.1:
                k = 0.1 / min(w, h)
                w, h = w * k, h * k
            if max(w, h) > 5080:
                self._message("이 파일의 가로세로비로 만들 수 있는 용지 크기를 벗어났습니다.")
                return
            with QSignalBlocker(self.width), QSignalBlocker(self.height):
                self.width.setValue(w)
                self.height.setValue(h)
        self._update(Paper(w, h))

    def _format_changed(self):
        native = self.format.currentData() == "photo"
        self.preset.setEnabled(not native)
        self.paper_form.setRowVisible(self.zoom, not native)
        for control in (self.fit, self.fill, self.advanced):
            control.setVisible(not native)
        self.canvas.setEnabled(not native)
        if native:
            self.advanced.setChecked(False)
            self.color.setCurrentIndex(0)
            self.preset.setCurrentText("원본 비율")
            self._custom("width")
        self.hint.setText(
            "한쪽 길이를 입력하면 다른 쪽이 원본 비율에 맞춰집니다. 픽셀과 파일 형식을 유지합니다."
            if native
            else "사진이나 페이지를 끌어 위치를 옮기세요. 모서리를 끌면 비율을 유지하며 크기가 바뀝니다."
        )

    def _fill(self):
        w, h = self.canvas.source
        ratios = self.paper.width_mm / w, self.paper.height_mm / h
        self._update(
            Paper(self.paper.width_mm, self.paper.height_mm, min(100, max(ratios) / min(ratios)))
        )

    def _zoom_changed(self, value):
        sw, sh = self.canvas.source
        fit = min(self.paper.width_mm / sw, self.paper.height_mm / sh)
        self._update(replace(self.paper, zoom=max(0.01, min(100, value / (fit * 100)))))

    def _update(self, paper):
        self.paper = self.canvas.paper = paper
        self.canvas.source = source_mm(self.asset, self.reference, self.page_index)
        self.canvas.update()
        with QSignalBlocker(self.zoom):
            fit = min(
                paper.width_mm / self.canvas.source[0], paper.height_mm / self.canvas.source[1]
            )
            self.zoom.setRange(fit, fit * 10000)
            self.zoom.setValue(fit * paper.zoom * 100)
        self.current.setText(size_label(self.canvas.source))
        x, y, w, h = paper.frame(*self.canvas.source)
        if self.asset.is_pdf:
            self.basis.setText(f"표시 영역 기준 · {self.page_index + 1} / {self.asset.frames}쪽")
            detail = f"배치 {size_label((w, h))}"
        else:
            px, py = self.asset.pixel_size
            self.basis.setText(
                f"{px} × {py} px · "
                + (
                    f"기록된 {self.asset.dpi_x:g} × {self.asset.dpi_y:g} DPI"
                    if self.asset.dpi_x and self.asset.dpi_y
                    else f"DPI 정보 없음 · {self.reference:g} DPI 가정"
                )
            )
            detail = f"{px * 25.4 / w:.1f} × {py * 25.4 / h:.1f} PPI"
        cropped = (
            x < -0.0001
            or y < -0.0001
            or x + w > paper.width_mm + 0.0001
            or y + h > paper.height_mm + 0.0001
        )
        self.dimensions.setText(
            f"용지 {size_label((paper.width_mm, paper.height_mm))}  ·  {detail}"
            + ("  ·  일부 잘림" if cropped else "")
        )

    def _select_page(self, number):
        self.page_index = number - 1
        self._update(self.paper)
        self.canvas.picture = QPixmap()
        self.canvas.update()
        if self.preview_worker:
            self.preview_worker.cancel.set()
        if self.page_index in self.cache:
            self._picture(self.page_index, self.cache[self.page_index])
        elif self.preview_worker is None:
            self._start_preview()

    def _start_preview(self):
        index = self.page_index
        worker = PrintWorker("print-preview", [self.asset], index, self)
        self.preview_worker = worker
        worker.ready.connect(lambda data: self._picture(index, data))
        worker.failed.connect(self._message)
        worker.finished.connect(lambda: self._preview_finished(index))
        worker.start()

    def _picture(self, index, data):
        self.cache[index] = data
        if len(self.cache) > 4:
            del self.cache[next(iter(self.cache))]
        if self.page_index == index:
            self.canvas.picture.loadFromData(data)
            self.canvas.update()

    def _preview_finished(self, index):
        cancelled = self.preview_worker.cancel.is_set()
        self.preview_worker.deleteLater()
        self.preview_worker = None
        if (
            self.isVisible()
            and (index != self.page_index or cancelled)
            and self.page_index not in self.cache
        ):
            self._start_preview()

    def _message(self, message):
        self.message.setText(message)
        self.message.setVisible(bool(message))

    def _save(self):
        if self.export_worker:
            return
        mode = self.color.currentData()
        choice = None
        if mode:
            if mode == "cmyk" and self.output_profile is None:
                self._message("인쇄소에서 지정한 출력 ICC 프로파일을 선택하세요.")
                return
            choice = ColorChoice(
                mode,
                self.output_profile,
                self.input_profile,
                self.assume.isChecked(),
                self.intent.currentData(),
                self.bpc.isChecked(),
            )
        settings = dict(
            paper=self.paper,
            source_stamp=self.source_stamp,
            reference_dpi=self.reference,
            output=self.format.currentData(),
            colors=choice,
        )
        self.export_worker = PrintWorker(
            "print-export", [self.asset], settings, self, folder=self.folder
        )
        self._message("인쇄 사본 저장 중…")
        self._busy(True)
        self.export_worker.ready.connect(self._saved)
        self.export_worker.failed.connect(self._message)
        self.export_worker.finished.connect(self._export_finished)
        self.export_worker.start()

    def _saved(self, result):
        self.saved = result

    def _busy(self, active):
        for widget in (
            self.choose,
            self.close_button,
            self.save,
            self.panel,
            self.canvas,
            self.page,
        ):
            widget.setEnabled(not active)

    def _export_finished(self):
        self.export_worker.deleteLater()
        self.export_worker = None
        self._busy(False)
        self.canvas.setEnabled(self.format.currentData() != "photo")
        if self.saved:
            self.done(QDialog.DialogCode.Accepted)

    def done(self, result):
        if self.export_worker:
            return
        if self.preview_worker:
            self.preview_worker.cancel.set()
            self.preview_worker.wait()
        super().done(result)

    def closeEvent(self, event):
        if self.export_worker:
            event.ignore()
        else:
            super().closeEvent(event)
