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
from .language import tr
from .models import CompressionError, PrintLayout, file_stamp
from .paper import PAPERS, Paper, source_mm
from .print_canvas import PrintCanvas
from .print_color import ColorChoice, read_profile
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
    def __init__(self, asset, reference=300, parent=None, *, preview=None):
        super().__init__(parent)
        self.setWindowFlags(
            Qt.WindowType.Dialog
            | Qt.WindowType.WindowTitleHint
            | Qt.WindowType.WindowSystemMenuHint
            | Qt.WindowType.WindowCloseButtonHint
            | Qt.WindowType.WindowMinMaxButtonsHint
        )
        self.setWindowTitle(tr("인쇄 크기 — {0}", asset.path.name))
        self.resize(920, 640)
        previous = asset.print_layout
        self.asset = asset
        self.reference = previous.reference_dpi if previous else reference
        self.source_stamp = previous.source_stamp if previous else file_stamp(asset.path)
        self.layout_result = None
        self.preview_worker = None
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
        self.edge_detail = caption("")
        left.addWidget(self.edge_detail)
        self.page = SettingSpinBox()
        self.page.setRange(1, asset.frames)
        self.page.setSuffix(tr(" / {0}쪽", asset.frames))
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
        scroll.setFixedWidth(326)
        body.addWidget(scroll)
        self.current = QLabel()
        self.current.setObjectName("heading")
        side.addWidget(caption(tr("현재 인쇄 크기")))
        side.addWidget(self.current)
        self.basis = caption("")
        side.addWidget(self.basis)
        form = QFormLayout()
        side.addLayout(form)
        self.preset = SettingComboBox()
        for paper in PAPERS:
            self.preset.addItem(paper, paper)
        self.preset.addItem(tr("원본 비율"), "original-ratio")
        self.preset.addItem(tr("사용자 지정"), "custom")
        self.preset.setCurrentText("A4")
        self.direction = SettingComboBox()
        self.direction.addItems([tr("세로 방향"), tr("가로 방향")])
        self.width, self.height = (decimal(0.1, 5080, " mm") for _ in range(2))
        form.addRow(tr("용지"), self.preset)
        form.addRow(tr("방향"), self.direction)
        form.addRow(tr("너비"), self.width)
        form.addRow(tr("높이"), self.height)
        self.paper_form = form
        self.zoom = decimal(1, 10000, " %")
        self.zoom.setDecimals(2)
        self.zoom.setSingleStep(5)
        form.addRow(tr("원본 대비 배율"), self.zoom)
        fit_buttons = QHBoxLayout()
        self.fit = QPushButton(tr("전체 맞춤"))
        self.fill = QPushButton(tr("가득 채우기"))
        fit_buttons.addWidget(self.fit)
        fit_buttons.addWidget(self.fill)
        side.addLayout(fit_buttons)
        self.hint = caption(
            tr(
                "사진이나 페이지를 끌어 위치를 옮기세요. 모서리를 끌면 비율을 유지하며 크기가 바뀝니다."
            )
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
                self.format.addItem(tr("{0} · 인쇄 크기만 변경", asset.format), "photo")
        output_form = QFormLayout()
        output_form.addRow(tr("배치 형식"), self.format)
        side.addLayout(output_form)
        if asset.is_pdf and asset.frames > 1:
            side.addWidget(
                caption(tr("같은 용지·배치 설정을 전체 {0}쪽에 적용합니다.", asset.frames))
            )
        self.color = SettingComboBox()
        self.color.addItem(tr("원본 유지"), None)
        self.color.addItem("sRGB", "srgb")
        self.color.addItem("CMYK", "cmyk")
        output_form.addRow(tr("색상"), self.color)
        self.color_hint = caption("")
        side.addWidget(self.color_hint)
        self.advanced = QPushButton(tr("고급 색상 설정"))
        self.advanced.setCheckable(True)
        self.advanced.setObjectName("subtle")
        side.addWidget(self.advanced, 0, Qt.AlignmentFlag.AlignLeft)
        self.color_panel = QWidget()
        cf = QFormLayout(self.color_panel)
        cf.setContentsMargins(0, 0, 0, 0)
        self.output_icc = QPushButton(tr("다른 ICC 선택…"))
        self.input_icc = QPushButton(tr("입력 ICC 선택…"))
        cf.addRow(tr("출력 ICC"), self.output_icc)
        cf.addRow(tr("입력 ICC"), self.input_icc)
        self.reset_profiles = QPushButton(tr("기본 프로파일 사용"))
        cf.addRow(self.reset_profiles)
        self.assume = QCheckBox(tr("미지정 RGB·회색은 sRGB로 해석"))
        self.assume.setChecked(True)
        cf.addRow(self.assume)
        self.intent = SettingComboBox()
        for name, value in (
            (tr("상대 색도"), 1),
            (tr("지각"), 0),
            (tr("절대 색도"), 3),
            (tr("채도"), 2),
        ):
            self.intent.addItem(name, value)
        cf.addRow(tr("렌더링 인텐트"), self.intent)
        self.bpc = QCheckBox(tr("검은점 보정"))
        self.bpc.setChecked(True)
        cf.addRow(self.bpc)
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
        bottom.addStretch()
        self.close_button = QPushButton(tr("취소"))
        self.apply_button = QPushButton(tr("적용"))
        self.apply_button.setObjectName("primary")
        self.apply_button.setDefault(True)
        bottom.addWidget(self.close_button)
        bottom.addWidget(self.apply_button)
        self.advanced.toggled.connect(self.color_panel.setVisible)
        self.format.currentIndexChanged.connect(self._format_changed)
        self.color.currentIndexChanged.connect(self._color_rows)
        self.output_icc.clicked.connect(lambda: self._choose_profile(True))
        self.input_icc.clicked.connect(lambda: self._choose_profile(False))
        self.reset_profiles.clicked.connect(self._reset_profiles)
        self.apply_button.clicked.connect(self._apply)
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
        if previous:
            self._restore(previous)
        self._select_page(1)

    def _restore(self, layout):
        self.format.setCurrentIndex(self.format.findData(layout.output))
        self.direction.setCurrentIndex(int(layout.paper.width_mm > layout.paper.height_mm))
        index = self.preset.findData(layout.preset)
        self.preset.setCurrentIndex(index if index >= 0 else self.preset.findData("custom"))
        with QSignalBlocker(self.width), QSignalBlocker(self.height):
            self.width.setValue(layout.paper.width_mm)
            self.height.setValue(layout.paper.height_mm)
        self._update(layout.paper)
        if layout.colors:
            choice = layout.colors
            self.output_profile, self.input_profile = choice.output_profile, choice.input_profile
            self.assume.setChecked(choice.assume_srgb)
            self.intent.setCurrentIndex(self.intent.findData(choice.intent))
            self.bpc.setChecked(choice.black_point)
            self.color.setCurrentIndex(self.color.findData(choice.target))
        self._color_rows()

    def _choose_profile(self, output):
        path, _ = QFileDialog.getOpenFileName(
            self, tr("ICC 프로파일 선택"), "", "ICC (*.icc *.icm *.ICC *.ICM)"
        )
        if path:
            try:
                data = Path(path).read_bytes()
                _, mode = read_profile(data)
                if output and mode != "CMYK":
                    raise CompressionError(tr("출력에는 CMYK ICC 프로파일을 선택하세요."))
            except (CompressionError, OSError) as exc:
                self._message(str(exc))
                return
            if output:
                self.output_profile = data
            else:
                self.input_profile = data
            self._message("")
            self._color_rows()

    def _reset_profiles(self):
        self.output_profile = self.input_profile = None
        self._color_rows()

    def _color_rows(self):
        mode = self.color.currentData()
        self.advanced.setVisible(mode is not None and self.format.currentData() != "photo")
        self.color_panel.setVisible(mode is not None and self.advanced.isChecked())
        self.color_form.setRowVisible(self.output_icc, mode == "cmyk")
        self.reset_profiles.setVisible(bool(self.input_profile or self.output_profile))
        self.output_icc.setText(
            tr("지정한 출력 ICC 변경…") if self.output_profile else tr("다른 ICC 선택…")
        )
        self.input_icc.setText(
            tr("지정한 입력 ICC 변경…") if self.input_profile else tr("입력 ICC 선택…")
        )
        self.color_hint.setText(
            (tr("지정한 출력 ICC") if self.output_profile else tr("기본 프로파일 · APTEC 코팅지"))
            if mode == "cmyk"
            else ""
        )
        self.color_hint.setVisible(mode == "cmyk")

    def _preset(self):
        preset = self.preset.currentData()
        custom = preset not in PAPERS
        self.paper_form.setRowVisible(self.width, custom)
        self.paper_form.setRowVisible(self.height, custom)
        self.paper_form.setRowVisible(self.direction, not custom)
        if preset == "original-ratio":
            w, h = source_mm(self.asset, self.reference, self.page_index)
            with QSignalBlocker(self.width):
                self.width.setValue(w)
        if custom:
            self._custom("width")
            return
        w, h = PAPERS[preset]
        if self.direction.currentIndex() == 1:
            w, h = h, w
        with QSignalBlocker(self.width), QSignalBlocker(self.height):
            self.width.setValue(w)
            self.height.setValue(h)
        self._update(Paper(w, h))

    def _custom(self, axis):
        w, h = self.width.value(), self.height.value()
        if self.preset.currentData() == "original-ratio":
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
                self._message(tr("이 파일의 가로세로비로 만들 수 있는 용지 크기를 벗어났습니다."))
                return
            with QSignalBlocker(self.width), QSignalBlocker(self.height):
                self.width.setValue(w)
                self.height.setValue(h)
        self._update(Paper(w, h))

    def _format_changed(self):
        native = self.format.currentData() == "photo"
        self.preset.setEnabled(not native)
        self.paper_form.setRowVisible(self.zoom, not native)
        for control in (self.fit, self.fill):
            control.setVisible(not native)
        self.color.setEnabled(not native)
        self.canvas.setEnabled(not native)
        if native:
            self.advanced.setChecked(False)
            self.color.setCurrentIndex(0)
            self.preset.setCurrentIndex(self.preset.findData("original-ratio"))
            self._custom("width")
        self._color_rows()
        self.hint.setText(
            tr(
                "한쪽 길이를 입력하면 다른 쪽이 원본 비율에 맞춰집니다. 픽셀과 파일 형식을 유지합니다."
            )
            if native
            else tr(
                "사진이나 페이지를 끌어 위치를 옮기세요. 모서리를 끌면 비율을 유지하며 크기가 바뀝니다."
            )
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
            self.basis.setText(
                tr("표시 영역 기준 · {0} / {1}쪽", self.page_index + 1, self.asset.frames)
            )
            detail = tr("배치 {0}", size_label((w, h)))
        else:
            px, py = self.asset.pixel_size
            self.basis.setText(
                f"{px} × {py} px · "
                + (
                    tr("기록된 {0:g} × {1:g} DPI", self.asset.dpi_x, self.asset.dpi_y)
                    if self.asset.dpi_x and self.asset.dpi_y
                    else tr("DPI 정보 없음 · {0:g} DPI 가정", self.reference)
                )
            )
            detail = f"{px * 25.4 / w:.1f} × {py * 25.4 / h:.1f} PPI"
        self.dimensions.setText(
            tr("용지 {0}  ·  {1}", size_label((paper.width_mm, paper.height_mm)), detail)
        )
        edges = []
        for side, delta in zip(
            (tr("왼쪽"), tr("오른쪽"), tr("위"), tr("아래")),
            paper.edges(*self.canvas.source),
            strict=True,
        ):
            if abs(delta) < 0.000001:
                status = tr("맞음")
            else:
                distance = f"{abs(delta):.3f} mm" if abs(delta) >= 0.001 else tr("0.001 mm 미만")
                status = f"{tr('여백') if delta > 0 else tr('잘림')} {distance}"
            edges.append(f"{side} {status}")
        self.edge_detail.setText("  ·  ".join(edges))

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

    def _apply(self):
        try:
            if file_stamp(self.asset.path) != self.source_stamp:
                raise CompressionError(tr("미리본 뒤 원본 파일이 변경되었습니다. 다시 불러오세요."))
        except (CompressionError, OSError) as exc:
            self._message(str(exc))
            return
        mode = self.color.currentData()
        choice = None
        if mode:
            choice = ColorChoice(
                mode,
                self.output_profile,
                self.input_profile,
                self.assume.isChecked(),
                self.intent.currentData(),
                self.bpc.isChecked(),
            )
        self.layout_result = PrintLayout(
            self.paper,
            self.reference,
            self.format.currentData(),
            choice,
            self.source_stamp,
            self.preset.currentData(),
        )
        self.accept()

    def done(self, result):
        if self.preview_worker:
            self.preview_worker.cancel.set()
            self.preview_worker.wait()
        super().done(result)
