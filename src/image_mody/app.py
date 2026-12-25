from __future__ import annotations

import multiprocessing
import sys
import tempfile
from collections import OrderedDict
from dataclasses import replace
from pathlib import Path
from typing import NamedTuple

from PySide6.QtCore import (
    QCoreApplication,
    QEvent,
    QItemSelectionModel,
    QSettings,
    QSize,
    Qt,
    QTimer,
    QUrl,
)
from PySide6.QtGui import (
    QAction,
    QColor,
    QDesktopServices,
    QIcon,
    QKeySequence,
    QPainter,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QButtonGroup,
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QStackedWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from . import __version__
from .controls import SettingComboBox, SettingDoubleSpinBox, SettingSpinBox
from .file_table import FileTable
from .imaging import INPUT_EXTENSIONS, quick_estimate, select_format
from .language import current_language, set_language, tr
from .models import (
    QUALITY_PRESETS,
    Asset,
    CompressionError,
    Encoded,
    Settings,
    TrialCache,
    human_bytes,
)
from .service import check_destination, validate_workflow, working_extension
from .theme import configure_theme
from .workers import CanvasPageWorker, Estimator, Exporter, Loader, Previewer, SampleEstimator


def label(text: str, name: str = "", wrap: bool = False) -> QLabel:
    widget = QLabel(text)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    widget.setObjectName(name)
    widget.setWordWrap(wrap)
    return widget


def delta_label(before: int, after: int) -> str:
    if before <= 0:
        return ""
    pct = (after - before) / before * 100
    if abs(pct) < 0.5:
        return tr("원본 동일") if after == before else "0%"
    return f"{pct:+.0f}%"


def app_icon() -> QIcon:
    return QIcon(str(Path(__file__).with_name("assets") / "app-icon.svg"))


def document_icon(size=64) -> QIcon:
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(QPen(QColor("#8e8e93"), 2.2))
    painter.drawRoundedRect(6, 10, size - 12, size - 20, 7, 7)
    painter.drawEllipse(16, 20, 7, 7)
    painter.drawLine(10, size - 17, 27, 32)
    painter.drawLine(27, 32, 38, 43)
    painter.drawLine(38, 43, 46, 35)
    painter.drawLine(46, 35, size - 8, size - 22)
    painter.end()
    return QIcon(pixmap)


class Preview(QLabel):
    def __init__(self, text: str):
        super().__init__(text)
        self.source = QPixmap()
        self.data = None
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setMinimumSize(100, 110)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        self.setObjectName("preview")

    def set_image(self, data: bytes):
        if data is self.data:
            return
        self.data = data
        self.source.loadFromData(data)
        self._fit()

    def clear_image(self, text: str | None = None):
        self.data = None
        self.source = QPixmap()
        self.clear()
        self.setText(tr("미리보기") if text is None else text)

    def _fit(self):
        if not self.source.isNull():
            self.setPixmap(
                self.source.scaled(
                    self.size() - QSize(12, 12),
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            )

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit()


class AppliedPreview(NamedTuple):
    plan: tuple
    encoded: Encoded
    size: int
    image: bytes
    cache: TrialCache | None


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowFlags(
            Qt.WindowType.Window
            | Qt.WindowType.WindowTitleHint
            | Qt.WindowType.WindowSystemMenuHint
            | Qt.WindowType.WindowCloseButtonHint
            | Qt.WindowType.WindowMinMaxButtonsHint
            | Qt.WindowType.WindowFullscreenButtonHint
        )
        self.setWindowTitle("Image Mody")
        self.setWindowIcon(app_icon())
        self.resize(1200, 820)
        self.setMinimumSize(1040, 700)
        self.setAcceptDrops(True)
        self.assets: list[Asset] = []
        self.merge_settings: Settings | None = None
        self.history = []
        self.history_index = -1
        self.asset_paths: set[Path] = set()
        self.total_bytes = 0
        self.output_folder: Path | None = None
        self.last_saved_folder: Path | None = None
        self.loaders: list[Loader] = []
        self.previewer: Previewer | None = None
        self.preview_cache: OrderedDict[Asset, bytes] = OrderedDict()
        self.pdf_reports = {}
        self.preview_asset: Asset | None = None
        self.estimator: Estimator | None = None
        self.exporter: Exporter | None = None
        self.sampler = None
        self.sample_cache = {}
        self.measured_revision = None
        self.trial_cache = None
        self.trial_directory = tempfile.TemporaryDirectory(prefix="image-mody-preview-")
        self.revision = 0
        self.closing = False
        self.quality_level = "medium"
        self.file_drawer_open = None
        self.preview_mode = 1
        self.result_view = None
        self.draft_preview = None
        self.canvas_context = None
        self.applied_worker = None
        self.page_worker = None
        self.page_index = 0
        self.page_count = 1
        self.page_images = None
        self.page_error = None
        self.result_error = None
        self.debounce = QTimer(self)
        self.debounce.setSingleShot(True)
        self.debounce.setInterval(120)
        self.debounce.timeout.connect(self._start_preview)
        self._build()
        self._build_menus()
        self._connect()
        self._preset_changed()
        self._quality_level_changed("medium")

    def _build(self):
        root = QWidget()
        root.setObjectName("workspace")
        self.setCentralWidget(root)
        outer = QHBoxLayout(root)
        outer.setContentsMargins(10, 10, 10, 10)
        outer.setSpacing(0)

        self.settings_card = QFrame()
        self.settings_card.setObjectName("sidebar")
        self.settings_card.setFixedWidth(238)
        self.settings_card.setVisible(bool(self.assets or self.history))
        side_outer = QVBoxLayout(self.settings_card)
        side_outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        side = QWidget()
        controls = QVBoxLayout(side)
        controls.setContentsMargins(16, 20, 16, 16)
        controls.setSpacing(10)
        controls.addWidget(label(tr("작업"), "section"))
        self.operation = SettingComboBox(self.settings_card)
        self.operation.addItems([tr("파일 압축"), tr("PDF로 합치기"), tr("인쇄 용지")])
        self.operation.hide()
        self.navigation = []
        self.navigation_group = QButtonGroup(self.settings_card)
        self.navigation = [None] * self.operation.count()
        for index in (2, 0, 1):
            text = self.operation.itemText(index)
            button = QPushButton(text)
            button.setObjectName("navigation")
            button.setCheckable(True)
            self.navigation_group.addButton(button)
            button.toggled.connect(
                lambda checked, value=index: (
                    self.operation.setCurrentIndex(value) if checked else None
                )
            )
            self.navigation[index] = button
            controls.addWidget(button)
        controls.addSpacing(14)
        sidebar = controls
        self.print_button = QPushButton(tr("인쇄 용지 설정…"))
        self.print_button.setToolTip(tr("선택한 파일의 인쇄 크기와 배치를 설정합니다."))
        self.print_button.setEnabled(False)
        sidebar.addWidget(self.print_button)
        self.print_summary = label("", "caption", True)
        sidebar.addWidget(self.print_summary)
        self.compression_panel = QWidget()
        sidebar.addWidget(self.compression_panel)
        controls = QVBoxLayout(self.compression_panel)
        controls.setContentsMargins(0, 0, 0, 0)
        controls.setSpacing(10)
        controls.addWidget(label(tr("크기 조절"), "section"))
        self.mode = SettingComboBox()
        self.mode.addItem(tr("화질 프리셋"), "quality")
        self.mode.addItem(tr("DPI 지정"), "dpi")
        self.mode.addItem(tr("최대 파일 크기"), "size")
        controls.addWidget(self.mode)
        self.quality_preset_panel = QWidget()
        q_layout = QVBoxLayout(self.quality_preset_panel)
        q_layout.setContentsMargins(0, 0, 0, 0)
        q_layout.setSpacing(6)
        q_row = QHBoxLayout()
        q_row.setContentsMargins(0, 0, 0, 0)
        q_row.setSpacing(4)
        self.quality_group = QButtonGroup(self.quality_preset_panel)
        self.quality_buttons = {}
        for key, title, tip in (
            ("low", tr("저화질"), tr("긴 변 최대 1280 px · 품질 72 · 빠른 전송/최소 용량")),
            ("medium", tr("중화질"), tr("긴 변 최대 2048 px · 품질 82 · 카톡·웹·문서 표준")),
            ("high", tr("고화질"), tr("원본 해상도 유지 · 품질 88 · 보관·고화질 공유")),
        ):
            button = QPushButton(title)
            button.setObjectName("qualityLevel")
            button.setCheckable(True)
            button.setToolTip(tip)
            self.quality_group.addButton(button)
            self.quality_buttons[key] = button
            q_row.addWidget(button, 1)
        self.quality_buttons[self.quality_level].setChecked(True)
        q_layout.addLayout(q_row)
        self.quality_preset_hint = label("", "caption", True)
        q_layout.addWidget(self.quality_preset_hint)
        controls.addWidget(self.quality_preset_panel)
        self.target_form = QFormLayout()
        self.target_form.setVerticalSpacing(10)
        self.dpi = SettingSpinBox()
        self.dpi.setRange(1, 9600)
        self.dpi.setSuffix(" DPI")
        self.dpi.setValue(300)
        self.max_mib = SettingDoubleSpinBox()
        self.max_mib.setRange(0.002, 100000)
        self.max_mib.setDecimals(3)
        self.max_mib.setSuffix(" MB")
        self.max_mib.setValue(2)
        self.max_mib.setToolTip(
            tr("1 MB = 1,000,000바이트. 개별 저장은 파일마다, PDF로 합치기는 전체에 적용합니다.")
        )
        self.target_form.addRow(tr("해상도"), self.dpi)
        self.target_form.addRow(tr("최대 용량"), self.max_mib)
        controls.addLayout(self.target_form)
        self.mode_help = label("", "caption", True)
        controls.addWidget(self.mode_help)
        self.pdf_style = SettingComboBox()
        self.pdf_style.addItem(tr("PDF · 문서 구조 유지"), False)
        self.pdf_style.addItem(tr("PDF · 페이지를 이미지로"), True)
        self.pdf_style.setToolTip(
            tr("페이지 이미지 방식은 텍스트·링크·양식을 화면에 보이는 sRGB 이미지로 변환합니다.")
        )
        controls.addWidget(self.pdf_style)
        controls.addSpacing(10)
        self.format_section = label(tr("파일 형식"), "section")
        controls.addWidget(self.format_section)
        self.format = SettingComboBox()
        for text, value in (
            (tr("원본 유지 (자동)"), "auto"),
            ("JPEG (.jpg)", "jpeg"),
            ("WebP (.webp)", "webp"),
            ("PNG (.png)", "png"),
            ("AVIF (.avif)", "avif"),
            ("TIFF (.tif)", "tiff"),
        ):
            self.format.addItem(text, value)
        self.format.setToolTip(tr("기존 PDF는 PDF로 저장합니다."))
        controls.addWidget(self.format)
        self.preset_section = label(tr("품질"), "section")
        controls.addWidget(self.preset_section)
        self.preset = SettingComboBox()
        self.preset.addItems([tr("사진 · 인쇄"), tr("도표 · 인쇄"), tr("균형"), tr("작은 파일")])
        self.preset.setCurrentIndex(2)
        controls.addWidget(self.preset)
        self.artwork = QCheckBox(tr("도표의 선과 색상 보존"))
        self.artwork.setToolTip(
            tr("손실 코덱을 사용하지 않습니다. 해상도를 낮추면 세부 정보는 줄어듭니다.")
        )
        controls.addSpacing(10)
        self.advanced_toggle = QPushButton(tr("›  고급 설정"))
        self.advanced_toggle.setObjectName("subtle")
        self.advanced_toggle.setCheckable(True)
        controls.addWidget(self.advanced_toggle, 0, Qt.AlignmentFlag.AlignLeft)
        self.advanced_panel = QWidget()
        advanced_layout = QVBoxLayout(self.advanced_panel)
        advanced_layout.setContentsMargins(0, 0, 0, 0)
        advanced_layout.setSpacing(10)
        advanced_layout.addWidget(self.artwork)
        self.strip_metadata = QCheckBox(tr("메타데이터 삭제"))
        self.strip_metadata.setToolTip(
            tr(
                "촬영일·위치·작성자 등의 부가 정보를 삭제합니다. 색상·방향·DPI는 유지합니다. PDF는 문서 속성과 XMP를 삭제하며 본문·주석·첨부파일은 유지합니다."
            )
        )
        advanced_layout.addWidget(self.strip_metadata)
        self.max_edge = SettingSpinBox()
        self.max_edge.setRange(0, 30000)
        self.max_edge.setSpecialValueText(tr("원본 크기"))
        self.max_edge.setSuffix(" px")
        self.max_edge.setValue(2048)
        self.max_edge.setToolTip(
            tr("이미지의 가로·세로 중 긴 변을 이 픽셀 이하로 줄입니다. 원본보다 작을 때만 적용합니다.")
        )
        self.print_width = SettingDoubleSpinBox()
        self.print_width.setRange(0, 10000)
        self.print_width.setSpecialValueText(tr("원본 기준"))
        self.print_width.setSuffix(" mm")
        self.print_width.setToolTip(
            tr("인쇄할 너비를 지정하면 이 크기를 기준으로 DPI를 계산합니다.")
        )
        self.reference = SettingSpinBox()
        self.reference.setRange(1, 9600)
        self.reference.setValue(300)
        self.reference.setSuffix(" DPI")
        self.quality = SettingSpinBox()
        self.quality.setRange(1, 100)
        self.min_quality = SettingSpinBox()
        self.min_quality.setRange(1, 100)
        self.min_quality.setToolTip(
            tr("용량 모드는 이 품질 이상에서 해상도와 품질을 자동 조절합니다.")
        )
        self.advanced_form = QFormLayout()
        self.advanced_form.setVerticalSpacing(10)
        for text, widget in (
            (tr("긴 변 제한"), self.max_edge),
            (tr("인쇄 너비"), self.print_width),
            (tr("기본 DPI"), self.reference),
            (tr("압축 품질"), self.quality),
            (tr("최소 품질"), self.min_quality),
        ):
            self.advanced_form.addRow(text, widget)
        advanced_layout.addLayout(self.advanced_form)
        self.jpeg_engine = SettingComboBox()
        self.jpeg_engine.addItem(tr("Jpegli · 압축 효율"), "jpegli")
        self.jpeg_engine.addItem(tr("JPEG · 색상 디테일"), "pillow")
        advanced_layout.addWidget(self.jpeg_engine)
        advanced_layout.addWidget(
            label(tr("기본 DPI는 원본에 해상도 정보가 없을 때 사용합니다."), "caption", True)
        )
        self.advanced_panel.hide()
        self.advanced_toggle.toggled.connect(self.advanced_panel.setVisible)
        self.advanced_toggle.toggled.connect(
            lambda opened: self.advanced_toggle.setText(
                tr("⌄  고급 설정") if opened else tr("›  고급 설정")
            )
        )
        controls.addWidget(self.advanced_panel)
        sidebar.addStretch()
        scroll.setWidget(side)
        side_outer.addWidget(scroll, 1)
        self.history_panel = QWidget()
        steps = QVBoxLayout(self.history_panel)
        steps.setContentsMargins(16, 8, 16, 12)
        steps.setSpacing(7)
        steps.addWidget(label(tr("변경 기록"), "section"))
        self.history_list = QListWidget()
        self.history_list.setObjectName("history")
        self.history_list.setUniformItemSizes(True)
        self.history_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.history_list.setFixedHeight(136)
        self.history_list.setAccessibleName(tr("변경 기록"))
        self.history_list.setToolTip(tr("단계를 선택하면 그때의 작업 상태로 돌아갑니다."))
        steps.addWidget(self.history_list)
        side_outer.addWidget(self.history_panel)
        self._refresh_history()
        outer.addWidget(self.settings_card)

        main = QVBoxLayout()
        main.setContentsMargins(20, 4, 4, 0)
        main.setSpacing(12)
        outer.addLayout(main, 1)
        body = QSplitter(Qt.Orientation.Vertical)
        self.workspace_splitter = body
        body.setHandleWidth(10)
        body.setChildrenCollapsible(False)
        self.queue_card = QFrame()
        queue_layout = QVBoxLayout(self.queue_card)
        queue_layout.setContentsMargins(0, 0, 0, 0)
        queue_layout.setSpacing(12)
        toolbar = QHBoxLayout()
        toolbar.setContentsMargins(0, 2, 0, 8)
        self.queue_title = label(tr("미리보기"), "heading")
        toolbar.addWidget(self.queue_title, 1)
        self.queue_title.setMinimumWidth(70)
        self.queue_title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.new_job = QPushButton(tr("작업 초기화…"))
        self.preferences_button = QPushButton(tr("설정…"))
        self.new_job.setToolTip(tr("파일과 변경 기록을 비우고 처음 화면으로 돌아갑니다."))
        self.files_button = QPushButton(tr("파일 목록"))
        self.files_button.setCheckable(True)
        self.files_button.hide()
        toolbar.addWidget(self.files_button)
        self.add_folder = QPushButton(tr("폴더 추가"))
        self.add_files = QPushButton(tr("＋ 파일 추가"))
        self.add_files.hide()
        toolbar.addWidget(self.new_job)
        toolbar.addWidget(self.add_folder)
        toolbar.addWidget(self.add_files)
        toolbar.addWidget(self.preferences_button)
        main.addLayout(toolbar)
        self.stack = QStackedWidget()
        empty = QWidget()
        empty_layout = QVBoxLayout(empty)
        empty_layout.setSpacing(12)
        empty_layout.addStretch()
        empty_icon = label("")
        empty_icon.setPixmap(document_icon(64).pixmap(64, 64))
        empty_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_layout.addWidget(empty_icon)
        for text, name in (
            (tr("이미지 또는 PDF 추가"), "dropTitle"),
            (tr("파일을 여기로 드래그하거나 ‘파일 추가’를 누르세요."), "muted"),
            ("PNG · JPG · HEIC · TIFF · PDF · BMP · WebP · AVIF", "caption"),
        ):
            item = label(text, name)
            item.setAlignment(Qt.AlignmentFlag.AlignCenter)
            empty_layout.addWidget(item)
        empty_open = QPushButton(tr("파일 추가…"))
        empty_open.setObjectName("primary")
        empty_open.clicked.connect(self._pick_files)
        empty_layout.addWidget(empty_open, 0, Qt.AlignmentFlag.AlignHCenter)
        empty_layout.addStretch()
        self.table = FileTable(0, 6)
        self.table.setHorizontalHeaderLabels(
            [tr("파일"), tr("원본 크기"), tr("픽셀 / 페이지"), "DPI", tr("출력 크기"), tr("상태")]
        )
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setShowGrid(False)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(42)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for column, width in enumerate((90, 116, 75, 94, 88), start=1):
            self.table.horizontalHeader().setSectionResizeMode(
                column, QHeaderView.ResizeMode.Interactive
            )
            self.table.setColumnWidth(column, width)
        queue_layout.addWidget(self.table, 1)
        actions = QHBoxLayout()
        self.up, self.down = QPushButton("↑"), QPushButton("↓")
        self.remove = QPushButton(tr("선택 제거"))
        self.select_all = QPushButton(tr("전체 선택"))
        self.select_all.clicked.connect(lambda: self._set_all_checked(True))
        self.deselect_all = QPushButton(tr("선택 해제"))
        self.deselect_all.clicked.connect(lambda: self._set_all_checked(False))
        for button in (self.up, self.down, self.remove, self.select_all, self.deselect_all):
            button.setObjectName("subtle")
            actions.addWidget(button)
        self.rename_batch = QCheckBox(tr("저장 시 파일명 편집"))
        self.rename_batch.setToolTip(
            tr("켜면 여러 파일을 저장하기 전에 각 파일 이름을 직접 수정할 수 있습니다.")
        )
        actions.addWidget(self.rename_batch)
        self.up.setToolTip(tr("PDF로 합치기 순서를 위로 이동"))
        self.down.setToolTip(tr("PDF로 합치기 순서를 아래로 이동"))
        actions.addStretch()
        self.total = label(tr("항목 없음"), "caption")
        actions.addWidget(self.total)
        queue_layout.addLayout(actions)
        self.queue_card.setMinimumHeight(130)

        self.inspector = QFrame()
        self.inspector.setObjectName("inspector")
        inspection = QVBoxLayout(self.inspector)
        inspection.setContentsMargins(14, 12, 14, 14)
        inspection.setSpacing(10)
        self.stack.addWidget(empty)
        self.canvas_panel = QWidget()
        canvas = QVBoxLayout(self.canvas_panel)
        canvas.setContentsMargins(0, 0, 0, 0)
        canvas.setSpacing(10)
        self.stack.addWidget(self.canvas_panel)
        inspection.addWidget(self.stack, 1)
        canvas_toolbar = QHBoxLayout()
        self.view_buttons = []
        group = QButtonGroup(self.canvas_panel)
        for index, title in enumerate(("원본", "결과", "나란히")):
            button = QPushButton(tr(title))
            button.setObjectName("viewMode")
            button.setCheckable(True)
            group.addButton(button, index)
            canvas_toolbar.addWidget(button)
            self.view_buttons.append(button)
        self.view_buttons[self.preview_mode].setChecked(True)
        group.idClicked.connect(self._set_preview_mode)
        canvas_toolbar.addStretch()
        self.previous_page = QPushButton("‹")
        self.next_page = QPushButton("›")
        self.previous_page.setAccessibleName(tr("이전 페이지"))
        self.next_page.setAccessibleName(tr("다음 페이지"))
        self.page_label = label("", "caption")
        self.zoom_button = QPushButton(tr("확대 보기…"))
        for widget in (self.previous_page, self.page_label, self.next_page, self.zoom_button):
            canvas_toolbar.addWidget(widget)
        canvas.addLayout(canvas_toolbar)
        metrics = QHBoxLayout()
        self.estimate_title = label(tr("선택 파일"), "section")
        self.metric_label = label("—", "metric")
        self.measure_button = QPushButton(tr("시험 압축"))
        self.measure_button.setEnabled(False)
        self.measure_button.setToolTip(tr("시험 압축으로 최종 파일 크기와 DPI를 확인합니다."))
        self.edit_button = QPushButton(tr("편집"))
        self.edit_button.setEnabled(False)
        metrics.addWidget(self.estimate_title)
        metrics.addStretch()
        metrics.addWidget(self.metric_label)
        metrics.addSpacing(8)
        self.pdf_info = QPushButton(tr("이미지 DPI…"))
        self.pdf_info.setToolTip(
            tr("PDF에 배치된 이미지의 페이지, 픽셀 크기와 유효 DPI를 표시합니다.")
        )
        metrics.addWidget(self.pdf_info)
        metrics.addWidget(self.edit_button)
        metrics.addWidget(self.measure_button)
        self.estimate_detail = label("", "muted", True)
        self.estimate_note = label("", "caption", True)
        self.estimate_note.setMaximumHeight(32)
        previews = QHBoxLayout()
        previews.setSpacing(12)
        self.before, self.after = Preview(tr("원본")), Preview(tr("결과"))
        self.before_title = label(tr("원본"), "caption")
        self.after_title = label(tr("결과"), "caption")
        self.before_panel, self.after_panel = QWidget(), QWidget()
        for panel, title, view in (
            (self.before_panel, self.before_title, self.before),
            (self.after_panel, self.after_title, self.after),
        ):
            layout = QVBoxLayout(panel)
            layout.setContentsMargins(0, 0, 0, 0)
            layout.setSpacing(4)
            layout.addWidget(title)
            layout.addWidget(view, 1)
            previews.addWidget(panel, 1)
        canvas.addLayout(previews, 1)
        canvas.addLayout(metrics)
        canvas.addWidget(self.estimate_detail)
        canvas.addWidget(self.estimate_note)
        body.addWidget(self.inspector)
        body.addWidget(self.queue_card)
        body.setStretchFactor(0, 1)
        body.setStretchFactor(1, 0)
        body.setSizes([460, 210])
        self.queue_card.hide()
        main.addWidget(body, 1)

        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.setValue(0)
        self.progress.hide()
        main.addWidget(self.progress)
        bottom = QHBoxLayout()
        self.status = label(tr("파일을 추가하세요"), "caption")
        self.status.setMinimumWidth(50)
        bottom.addWidget(self.status, 1)
        self.show_log = QPushButton(tr("내보내기 결과"))
        self.show_log.setObjectName("subtle")
        self.show_log.hide()
        self.open_folder = QPushButton(tr("저장 폴더 열기"))
        self.open_folder.setObjectName("subtle")
        self.open_folder.hide()
        self.cancel_button = QPushButton(tr("취소"))
        self.cancel_button.setEnabled(False)
        self.cancel_button.hide()
        self.apply_button = QPushButton(tr("선택에 압축 적용"))
        self.apply_button.setEnabled(False)
        self.export_button = QPushButton(tr("내보내기…"))
        self.export_button.setObjectName("primary")
        self.export_button.setEnabled(False)
        for widget in (
            self.open_folder, self.show_log, self.cancel_button, self.apply_button,
            self.export_button,
        ):
            bottom.addWidget(widget)
        main.addLayout(bottom)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumHeight(110)
        self.log.hide()
        main.addWidget(self.log)

    def _build_menus(self):
        self.menu_labels = []
        bar = self.menuBar()

        def menu(title):
            item = bar.addMenu(tr(title))
            self.menu_labels.append((item.menuAction(), title))
            return item

        def action(parent, title, callback=None, shortcut=None, role=None):
            item = parent.addAction(tr(title))
            self.menu_labels.append((item, title))
            if role:
                item.setMenuRole(role)
            if callback:
                item.triggered.connect(callback)
            if shortcut:
                item.setShortcut(shortcut)
            return item

        file_menu = menu("파일")
        action(file_menu, "파일 추가…", self._pick_files, QKeySequence.StandardKey.Open)
        self.export_action = action(file_menu, "내보내기…", self._export, QKeySequence.StandardKey.Save)
        self.reset_action = action(file_menu, "작업 초기화…", self._confirm_reset)
        preferences = action(
            file_menu, "설정…", self._open_preferences,
            QKeySequence.StandardKey.Preferences, QAction.MenuRole.PreferencesRole,
        )
        # The macOS application menu takes ownership of this same QAction.
        preferences.setShortcutVisibleInContextMenu(True)
        action(file_menu, "창 닫기", self.close, QKeySequence.StandardKey.Close)
        help_menu = menu("도움말")
        about = action(help_menu, "Image Mody 정보", role=QAction.MenuRole.AboutRole)
        about.triggered.connect(
            lambda: QMessageBox.about(
                self,
                tr("Image Mody 정보"),
                tr(
                    "Image Mody · 이미지 모디\n버전 {0}\n\n이미지 편집과 이미지·PDF 압축\n모든 작업은 이 기기에서 처리됩니다.",
                    __version__,
                ),
            )
        )
        action(help_menu, "오픈소스 라이선스…", self._show_licenses)

    def _connect(self):
        self.add_files.clicked.connect(self._pick_files)
        self.new_job.clicked.connect(self._confirm_reset)
        self.preferences_button.clicked.connect(self._open_preferences)
        self.files_button.toggled.connect(self._toggle_file_drawer)
        self.previous_page.clicked.connect(lambda: self._set_page(self.page_index - 1))
        self.next_page.clicked.connect(lambda: self._set_page(self.page_index + 1))
        self.zoom_button.clicked.connect(self._open_zoom)
        self.apply_button.clicked.connect(self._apply)
        self.history_list.currentRowChanged.connect(self._restore_history)
        self.add_folder.clicked.connect(self._pick_input_folder)
        self.open_folder.clicked.connect(self._open_output)
        self.remove.clicked.connect(self._remove)
        self.up.clicked.connect(lambda: self._move(-1))
        self.down.clicked.connect(lambda: self._move(1))
        self.show_log.clicked.connect(lambda: self.log.setVisible(not self.log.isVisible()))
        self.preset.currentIndexChanged.connect(self._preset_changed)
        for key, button in self.quality_buttons.items():
            button.toggled.connect(
                lambda checked, value=key: self._quality_level_changed(value) if checked else None
            )
        self.table.itemSelectionChanged.connect(self._settings_changed)
        self.table.itemChanged.connect(self._table_item_changed)
        for widget in (self.operation, self.mode, self.format, self.jpeg_engine, self.pdf_style):
            widget.currentIndexChanged.connect(self._settings_changed)
        for widget in (
            self.dpi,
            self.max_edge,
            self.max_mib,
            self.reference,
            self.print_width,
            self.quality,
            self.min_quality,
        ):
            widget.valueChanged.connect(self._settings_changed)
        self.artwork.toggled.connect(self._settings_changed)
        self.strip_metadata.toggled.connect(self._settings_changed)
        self.export_button.clicked.connect(self._export)
        self.cancel_button.clicked.connect(self._cancel_export)
        self.measure_button.clicked.connect(self._start_estimate)
        self.pdf_info.clicked.connect(self._show_pdf_dpi)
        self.edit_button.clicked.connect(self._open_editor)
        self.print_button.clicked.connect(self._open_print)
        self.table.cellDoubleClicked.connect(
            lambda *_: (
                self._open_print()
                if self.selected_asset() and self.selected_asset().is_pdf
                else self._open_editor()
            )
        )

    def _open_preferences(self):
        dialog = QDialog(self)
        dialog.setWindowTitle(tr("설정"))
        dialog.setMinimumWidth(340)
        layout = QFormLayout(dialog)
        languages = SettingComboBox()
        for code, name in (("ko", "한국어"), ("en", "English")):
            languages.addItem(name, code)
        languages.setCurrentIndex(languages.findData(current_language()))
        layout.addRow(tr("표시 언어"), languages)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText(tr("적용"))
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(tr("취소"))
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addRow(buttons)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self._change_language(languages.currentData())
        dialog.deleteLater()

    def _change_language(self, language):
        if language == current_language():
            return
        if self.loaders or self.exporter:
            self.status.setText(tr("불러오기나 저장을 마친 뒤 언어를 바꿀 수 있습니다."))
            return
        preferences = QSettings("Image Mody", "Image Mody")
        preferences.setValue("language", language)
        preferences.sync()
        self._rebuild_language(language)

    def _rebuild_language(self, language):
        combos = ("operation", "mode", "pdf_style", "format", "preset", "jpeg_engine")
        numbers = (
            "dpi",
            "max_edge",
            "max_mib",
            "print_width",
            "reference",
            "quality",
            "min_quality",
        )
        toggles = ("artwork", "strip_metadata", "advanced_toggle", "rename_batch")
        indices = {name: getattr(self, name).currentIndex() for name in combos}
        values = {name: getattr(self, name).value() for name in numbers}
        checked = {name: getattr(self, name).isChecked() for name in toggles}
        quality_level = self.quality_level
        checked_paths = {self.assets[row].path for row in self._checked_rows()}
        current_row = self.table.currentRow()
        selected = [index.row() for index in self.table.selectionModel().selectedRows()]
        widths = self.table.horizontalHeader().saveState()
        splitter = self.workspace_splitter.saveState()
        log = self.log.toPlainText()
        log_open = self.log.isVisible()

        self.debounce.stop()
        for worker in (
            self.previewer,
            self.sampler,
            self.estimator,
            self.applied_worker,
            self.page_worker,
        ):
            if worker:
                worker.cancel.set()
        self.trial_cache = None
        self.draft_preview = None
        self.result_view = None
        self.result_error = None
        self.preview_asset = None
        self.preview_cache.clear()
        self.sample_cache.clear()
        self.pdf_reports.clear()
        assets, self.assets = self.assets, []
        self.asset_paths.clear()
        self.total_bytes = 0

        set_language(language)
        for action, title in self.menu_labels:
            action.setText(tr(title))
        self.quality_level = quality_level
        self._build()
        for name, index in indices.items():
            getattr(self, name).setCurrentIndex(index)
        for name, value in values.items():
            getattr(self, name).setValue(value)
        for name, value in checked.items():
            getattr(self, name).setChecked(value)
        self.quality_buttons[quality_level].setChecked(True)
        for asset in assets:
            self._asset_loaded(asset, checked=asset.path in checked_paths)

        self.table.clearSelection()
        selection_mode = QItemSelectionModel.SelectionFlag
        if current_row >= 0:
            self.table.setCurrentCell(current_row, 0, selection_mode.NoUpdate)
        for row in selected:
            self.table.selectionModel().select(
                self.table.model().index(row, 0), selection_mode.Select | selection_mode.Rows
            )
        self.table.horizontalHeader().restoreState(widths)
        self.workspace_splitter.restoreState(splitter)
        self.log.setPlainText(log)
        self.log.setVisible(log_open)
        self.show_log.setVisible(bool(log))
        self.open_folder.setVisible(self.last_saved_folder is not None)
        self.status.setText(tr("언어를 변경했습니다."))
        self._connect()
        self._settings_changed()

    def _show_licenses(self):
        root = (
            Path(sys._MEIPASS) / "third-party-licenses"
            if getattr(sys, "frozen", False)
            else Path(__file__).resolve().parents[2] / "build/third-party-licenses"
        )
        notice = root / "THIRD_PARTY_NOTICES.txt"
        if not notice.exists():
            root = Path(__file__).resolve().parents[2] / "packaging"
            notice = root / "THIRD_PARTY_NOTICES.txt"
        dialog = QDialog(self)
        dialog.setWindowTitle(tr("오픈소스 라이선스"))
        dialog.resize(680, 560)
        layout = QVBoxLayout(dialog)
        text = QPlainTextEdit(dialog)
        text.setReadOnly(True)
        text.setPlainText(
            notice.read_text(encoding="utf-8")
            if notice.exists()
            else "https://github.com/lgyEthan/image-mody"
        )
        layout.addWidget(text)
        buttons = QHBoxLayout()
        folder = QPushButton(tr("라이선스 폴더 열기"))
        folder.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(root))))
        sources = QPushButton(tr("해당 버전 소스"))
        sources.clicked.connect(
            lambda: QDesktopServices.openUrl(
                QUrl(f"https://github.com/lgyEthan/image-mody/releases/tag/v{__version__}")
            )
        )
        close = QPushButton(tr("닫기"))
        close.setDefault(True)
        close.clicked.connect(dialog.accept)
        buttons.addWidget(folder)
        buttons.addWidget(sources)
        buttons.addStretch()
        buttons.addWidget(close)
        layout.addLayout(buttons)
        dialog.exec()

    def settings(self) -> Settings:
        mode = self.mode.currentData()
        settings = Settings(
            mode=mode,
            target_dpi=self.dpi.value(),
            max_edge=(self.max_edge.value() or None) if mode == "quality" else None,
            max_bytes=round(self.max_mib.value() * 1_000_000),
            quality=self.quality.value(),
            min_quality=self.min_quality.value(),
            output_format="auto"
            if self.operation.currentIndex() == 1
            else self.format.currentData(),
            content="artwork" if self.artwork.isChecked() else "photo",
            reference_dpi=self.reference.value(),
            print_width_mm=self.print_width.value() or None,
            jpeg_engine=self.jpeg_engine.currentData(),
            strip_metadata=self.strip_metadata.isChecked(),
            rasterize_pdf=bool(self.pdf_style.currentData())
            and mode == "dpi"
            and self.operation.currentIndex() == 0,
        )
        settings.validate()
        return settings

    def _quality_level_changed(self, level: str):
        self.quality_level = level
        edge, quality = QUALITY_PRESETS[level]
        for widget, value in (
            (self.max_edge, edge or 0),
            (self.quality, quality),
        ):
            widget.blockSignals(True)
            widget.setValue(value)
            widget.blockSignals(False)
        self.artwork.blockSignals(True)
        self.artwork.setChecked(False)
        self.artwork.blockSignals(False)
        self.jpeg_engine.blockSignals(True)
        self.jpeg_engine.setCurrentIndex(self.jpeg_engine.findData("jpegli"))
        self.jpeg_engine.blockSignals(False)
        button = self.quality_buttons[level]
        if not button.isChecked():
            button.blockSignals(True)
            button.setChecked(True)
            button.blockSignals(False)
        self._settings_changed()

    def _preset_changed(self):
        presets = [
            (300, 95, 90, False, "pillow"),
            (600, 95, 90, True, "pillow"),
            (150, 86, 76, False, "jpegli"),
            (96, 78, 60, False, "jpegli"),
        ]
        dpi, quality, minimum, artwork, engine = presets[self.preset.currentIndex()]
        for widget, value in (
            (self.dpi, dpi),
            (self.quality, quality),
            (self.min_quality, minimum),
        ):
            widget.blockSignals(True)
            widget.setValue(value)
            widget.blockSignals(False)
        self.artwork.blockSignals(True)
        self.artwork.setChecked(artwork)
        self.artwork.blockSignals(False)
        self.jpeg_engine.blockSignals(True)
        self.jpeg_engine.setCurrentIndex(self.jpeg_engine.findData(engine))
        self.jpeg_engine.blockSignals(False)
        if artwork and self.format.currentData() in {"jpeg", "avif"}:
            self.format.blockSignals(True)
            self.format.setCurrentIndex(0)
            self.format.blockSignals(False)
        self._settings_changed()

    def _quality_hint_text(self) -> str:
        edge = self.max_edge.value() or None
        quality = self.quality.value()
        hints = {
            QUALITY_PRESETS["low"]: tr("긴 변 최대 1,280 px · 빠른 전송·최소 용량"),
            QUALITY_PRESETS["medium"]: tr("긴 변 최대 2,048 px · 카톡·웹·문서 표준"),
            QUALITY_PRESETS["high"]: tr("원본 해상도 유지 · 화질 손실 최소화"),
        }
        if (edge, quality) in hints:
            return hints[(edge, quality)]
        if edge is None:
            return tr("원본 해상도 유지 · 품질 {0}", quality)
        return tr("긴 변 최대 {0:,} px · 품질 {1}", edge, quality)

    @staticmethod
    def _quality_target_pixels(asset: Asset, settings: Settings) -> tuple[int, int]:
        w, h = asset.pixel_size
        if (
            settings.mode == "quality"
            and asset.edits.width is None
            and settings.max_edge is not None
            and max(w, h) > settings.max_edge
        ):
            scale = settings.max_edge / max(w, h)
            return max(1, int(w * scale + 1e-7)), max(1, int(h * scale + 1e-7))
        return w, h

    def _settings_changed(self):
        self.revision += 1
        if self.sampler:
            self.sampler.cancel.set()
        if self.estimator:
            self.estimator.cancel.set()
        operation = self.operation.currentIndex()
        merge, printing = operation == 1, operation == 2
        for index, button in enumerate(self.navigation):
            button.setChecked(index == operation)
        self.compression_panel.setVisible(not printing)
        self.format_section.setVisible(not merge)
        self.format.setVisible(not merge)
        self.format.setEnabled(not merge)
        mode = self.mode.currentData()
        is_quality, is_dpi, is_size = mode == "quality", mode == "dpi", mode == "size"
        self.quality_preset_panel.setVisible(is_quality)
        self.quality_preset_hint.setText(self._quality_hint_text())
        self.preset_section.setVisible(not is_quality)
        self.preset.setVisible(not is_quality)
        self.pdf_style.setVisible(
            operation == 0
            and is_dpi
            and any(self._is_pdf_output(item) for item in self.assets)
        )
        self.target_form.setRowVisible(self.dpi, is_dpi)
        self.target_form.setRowVisible(self.max_mib, is_size)
        self.advanced_form.setRowVisible(self.max_edge, is_quality)
        self.advanced_form.setRowVisible(self.print_width, not is_quality)
        self.advanced_form.setRowVisible(self.reference, not is_quality)
        self.advanced_form.setRowVisible(self.quality, not is_size and not self.artwork.isChecked())
        self.advanced_form.setRowVisible(self.min_quality, is_size and not self.artwork.isChecked())
        self.mode_help.setVisible(not is_quality)
        self.mode_help.setText(
            tr("해상도와 품질을 자동으로 조절합니다.")
            if is_size
            else tr("인쇄 크기를 유지하며 해상도를 조절합니다.")
        )
        self.quality.setEnabled(not self.artwork.isChecked())
        # Invalidate all previous measurements when settings or selection change.
        self.table.blockSignals(True)
        for row in range(self.table.rowCount()):
            self.table.item(row, 4).setText("—")
            if self.table.item(row, 5).text() in {tr("계산 완료"), tr("용량 미달")}:
                self.table.item(row, 5).setText(self._asset_status(self.assets[row]))
        self.table.blockSignals(False)
        asset = self.selected_asset()
        layout = asset.print_layout if asset else None
        self._refresh_pdf_info()
        self.print_button.setVisible(printing and bool(asset))
        self.print_summary.setVisible(self.print_button.isVisibleTo(self) and bool(layout))
        self.print_summary.setText(self._paper_label(layout) if layout else "")
        self.measure_button.setVisible(not printing)
        idle = not self.exporter and not self.loaders
        self.edit_button.setEnabled(self._editable(asset) and idle)
        self.print_button.setEnabled(bool(asset and (asset.is_pdf or asset.frames == 1)) and idle)
        self.edit_button.setToolTip(
            tr("선택한 사진을 편집합니다. 원본 파일은 유지됩니다.")
            if self._editable(asset)
            else tr("편집은 단일 8비트 이미지에서 사용할 수 있습니다.")
        )
        self.new_job.setVisible(bool(self.assets or self.history))
        self.new_job.setEnabled(bool(self.assets or self.history) and idle)
        self.reset_action.setEnabled(self.new_job.isEnabled())
        self.preferences_button.setEnabled(idle)
        self.history_list.setEnabled(idle)
        self.measure_button.setEnabled(asset is not None and idle)
        self._update_batch_controls()
        original = asset.original() if asset else None
        if original != self.preview_asset:
            self.preview_asset = original
            if self.previewer:
                self.previewer.cancel.set()
        self.queue_title.setText(asset.path.name if asset else tr("미리보기"))
        self.queue_title.setToolTip(asset.path.name if asset else "")
        self._update_canvas()
        if asset is None:
            self.metric_label.setText("—")
            self.estimate_detail.setText(tr("파일을 추가하면 용량과 실제 해상도를 계산합니다."))
            self.estimate_note.setText("")
            return
        if printing:
            self.estimate_title.setText(tr("인쇄 크기"))
            self.metric_label.setText(self._paper_label(layout) if layout else tr("설정 안 됨"))
            self.estimate_detail.setText(
                tr("인쇄 용지가 적용되었습니다. 파일 압축을 추가하거나 내보낼 수 있습니다.")
                if layout
                else tr("‘인쇄 용지 설정’에서 용지 크기와 사진 위치를 정하세요.")
            )
            self.estimate_note.clear()
            self.debounce.start()
            return
        try:
            settings = self.settings()
            if merge:
                self.metric_label.setText(
                    tr("상한 {0}", human_bytes(settings.max_bytes))
                    if is_size
                    else self._quality_preset_title()
                    if is_quality
                    else f"{settings.target_dpi:g} DPI"
                )
                self.estimate_title.setText(tr("최종 PDF 전체 예상"))
                note = tr("‘시험 압축’으로 전체 PDF의 용량과 DPI를 확인합니다.")
            elif self._is_pdf_output(asset):
                self.metric_label.setText(self._pdf_dpi_label(asset))
                self.estimate_title.setText(tr("현재 이미지 DPI"))
                note = (
                    tr(
                        "페이지 전체를 {0:g} DPI sRGB 이미지로 변환 · 텍스트·링크 편집 지원 안 함",
                        settings.target_dpi,
                    )
                    if settings.rasterize_pdf
                    else tr(
                        "‘시험 압축’으로 실제 압축 용량을 측정합니다. 벡터와 텍스트는 DPI가 없습니다."
                    )
                )
            elif layout:
                self.metric_label.setText(self._paper_label(layout))
                self.estimate_title.setText(tr("인쇄 배치에 압축 적용"))
                note = tr("‘시험 압축’으로 배치 후의 파일 크기와 DPI를 확인합니다.")
            elif is_quality:
                _, size, note = quick_estimate(asset, settings)
                fmt = select_format(asset, settings).upper()
                tw, th = self._quality_target_pixels(asset, settings)
                delta = delta_label(asset.size_bytes, size)
                self.metric_label.setText(
                    tr("약 {0} ({1})", human_bytes(size), delta)
                    if delta
                    else tr("약 {0}", human_bytes(size))
                )
                self.estimate_title.setText(tr("선택 파일 예상"))
                note = f"{fmt} · {tw:,} × {th:,} px · {note}"
            else:
                dpi, size, note = quick_estimate(asset, settings)
                delta = delta_label(asset.size_bytes, size)
                self.metric_label.setText(
                    tr("약 {0:.0f} DPI", dpi) if dpi else tr("이미지 DPI 분석 필요")
                )
                self.estimate_title.setText(tr("선택 파일 예상"))
                note += f" · {human_bytes(size)}" + (f" ({delta})" if delta else "")
            self.estimate_detail.setText(note)
            if self._is_pdf_output(asset):
                reference = tr("입력 {0}", human_bytes(asset.size_bytes))
            elif layout:
                reference = tr("지정한 인쇄 크기를 유지합니다.")
            elif is_quality:
                if (
                    not merge
                    and asset.format == "PNG"
                    and settings.output_format == "auto"
                    and settings.content == "photo"
                ):
                    reference = tr(
                        "PNG는 무손실로 유지됩니다. 용량을 더 줄이려면 파일 형식을 WebP 또는 JPEG로 선택하세요."
                    )
                else:
                    reference = tr(
                        "원본 {0} ({1:,} × {2:,} px)",
                        human_bytes(asset.size_bytes),
                        *asset.pixel_size,
                    )
            elif settings.print_width_mm:
                reference = tr("인쇄 너비 {0:g} mm 기준", settings.print_width_mm)
            elif asset.dpi_x:
                reference = tr("원본 {0:.0f} × {1:.0f} DPI 기준", asset.dpi_x, asset.dpi_y)
            else:
                reference = tr("DPI 정보 없음 → {0:g} DPI를 기준으로 가정", settings.reference_dpi)
            self.estimate_note.setText(
                reference
                + (
                    tr(" · 편집에서 지정한 픽셀 크기 적용")
                    if not merge and asset.edits.width is not None
                    else ""
                )
                + (tr(" · 모자이크 보호를 위해 메타데이터 삭제") if asset.edits.mosaics else "")
                + (
                    tr(" · 여러 페이지 중 첫 페이지의 빠른 추정")
                    if not merge and asset.frames > 1 and not asset.is_pdf
                    else ""
                )
            )
            self.debounce.start()
        except CompressionError as exc:
            self.estimate_detail.setText(str(exc))

    def _quality_preset_title(self) -> str:
        edge = self.max_edge.value() or None
        quality = self.quality.value()
        for key, title in (
            ("low", tr("저화질")),
            ("medium", tr("중화질")),
            ("high", tr("고화질")),
        ):
            if QUALITY_PRESETS[key] == (edge, quality):
                return title
        return tr("사용자 화질")

    def _checked_rows(self) -> list[int]:
        return [
            row
            for row in range(len(self.assets))
            if (item := self.table.item(row, 0)) is not None
            and item.checkState() == Qt.CheckState.Checked
        ]

    def _target_rows(self) -> list[int]:
        if len(self.assets) == 1:
            return [0]
        return self._checked_rows()

    def _set_all_checked(self, checked: bool):
        state = Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
        self.table.blockSignals(True)
        for row in range(self.table.rowCount()):
            item = self.table.item(row, 0)
            if item is not None:
                item.setCheckState(state)
        self.table.blockSignals(False)
        self._update_batch_controls()

    def _table_item_changed(self, item):
        if item is not None and item.column() == 0:
            self._update_batch_controls()

    def _update_batch_controls(self):
        operation = self.operation.currentIndex()
        merge, printing = operation == 1, operation == 2
        idle = not self.exporter and not self.loaders
        asset = self.selected_asset()
        rows = self._target_rows()
        count = len(rows)
        self.apply_button.setVisible(bool(asset) and not printing)
        if merge:
            self.apply_button.setText(tr("병합 적용"))
        elif len(self.assets) > 1:
            if count == len(self.assets):
                self.apply_button.setText(tr("전체 {0}개에 압축 적용", count))
            else:
                self.apply_button.setText(tr("{0}개 파일에 압축 적용", count))
        else:
            self.apply_button.setText(tr("선택에 압축 적용"))
        self.apply_button.setEnabled(bool(asset and (merge or count)) and idle)
        can_export = self._can_export()
        self.export_button.setVisible(bool(asset))
        self.export_button.setEnabled(can_export)
        self.export_action.setEnabled(can_export)
        if self.merge_settings or merge:
            self.export_button.setText(tr("병합 PDF 저장…"))
        elif operation == 0 and len(self.assets) > 1 and count > 1:
            self.export_button.setText(tr("{0}개 압축 저장…", count))
        else:
            self.export_button.setText(tr("내보내기…"))
        self._update_total_label()

    def _update_total_label(self):
        if not self.assets:
            self.total.setText(tr("항목 없음"))
            return
        if len(self.assets) == 1 or self.operation.currentIndex() != 0:
            self.total.setText(
                tr("{0}개 항목 · {1}", len(self.assets), human_bytes(self.total_bytes))
            )
            return
        rows = self._checked_rows()
        if not rows:
            self.total.setText(
                tr("0/{0}개 선택됨 · {1}", len(self.assets), human_bytes(self.total_bytes))
            )
            return
        before = sum(self.assets[r].size_bytes for r in rows)
        try:
            settings = self.settings()
            if all(not self.assets[r].is_pdf for r in rows):
                after = sum(quick_estimate(self.assets[r], settings)[1] for r in rows)
                delta = delta_label(before, after)
                suffix = f" ({delta})" if delta else ""
                self.total.setText(
                    tr(
                        "{0}/{1}개 대상 · {2} → 약 {3}{4}",
                        len(rows),
                        len(self.assets),
                        human_bytes(before),
                        human_bytes(after),
                        suffix,
                    )
                )
                return
        except CompressionError:
            pass
        self.total.setText(
            tr("{0}/{1}개 대상 · {2}", len(rows), len(self.assets), human_bytes(before))
        )

    @staticmethod
    def _is_pdf_output(asset):
        return asset.print_layout.output == "pdf" if asset.print_layout else asset.is_pdf

    def _pdf_dpi_label(self, asset):
        report = self.pdf_reports.get(asset.original())
        if report is None:
            return tr("DPI 분석 중")
        rows, notes = report
        if not rows:
            return tr("분석 제한") if notes else tr("배치 이미지 없음")
        low = min(min(row.dpi_x, row.dpi_y) for row in rows)
        high = max(max(row.dpi_x, row.dpi_y) for row in rows)
        return f"{low:.0f} DPI" if round(low) == round(high) else f"{low:.0f}–{high:.0f} DPI"

    def _pdf_dpi_ready(self, asset, rows, notes):
        if (
            asset.path not in self.asset_paths
            or self.closing
            or (self.previewer and self.previewer.cancel.is_set())
        ):
            return
        self.pdf_reports[asset] = rows, notes
        row = next(row for row, item in enumerate(self.assets) if item.path == asset.path)
        self.table.item(row, 3).setText(self._pdf_dpi_label(asset).replace(" DPI", ""))
        if self.preview_asset == asset:
            self._refresh_pdf_info()
            if self.operation.currentIndex() == 0 and self.measured_revision != self.revision and not self._applied_plan():
                self.metric_label.setText(self._pdf_dpi_label(asset))

    def _shown_pdf_report(self):
        view = (
            self.draft_preview if self.measured_revision == self.revision else self._active_result()
        )
        if self.preview_mode != 0 and view and view.encoded.image_report:
            return tr("결과 이미지 DPI"), view.encoded.image_report
        if self.preview_mode == 0 or not self._applied_plan():
            return tr("원본 이미지 DPI"), self.pdf_reports.get(self.preview_asset)
        return tr("결과 이미지 DPI"), None

    def _refresh_pdf_info(self):
        title, report = self._shown_pdf_report()
        self.pdf_info.setVisible(report is not None)
        self.pdf_info.setAccessibleName(title)
        self.pdf_info.setToolTip(title)

    def _show_pdf_dpi(self):
        asset = self.selected_asset()
        title, report = self._shown_pdf_report()
        if not asset or report is None:
            return
        rows, notes = report
        dialog = QDialog(self)
        dialog.setWindowTitle(title)
        dialog.resize(640, 420)
        panel = QVBoxLayout(dialog)
        panel.addWidget(label(tr("{0} · 이미지 배치 {1}곳", asset.path.name, len(rows)), "heading"))
        panel.addWidget(
            label(
                tr(
                    "같은 이미지도 페이지에서 크기가 다르면 유효 DPI가 달라집니다. 벡터와 글자는 고정 DPI가 없습니다."
                ),
                "caption",
                True,
            )
        )
        table = FileTable(len(rows), 5)
        table.setHorizontalHeaderLabels(
            [tr("쪽"), tr("객체 번호"), tr("픽셀 크기"), tr("가로 × 세로 DPI"), tr("투명도")]
        )
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        for index, row in enumerate(sorted(rows, key=lambda r: (r.page, min(r.dpi_x, r.dpi_y)))):
            for col, value in enumerate(
                (
                    str(row.page),
                    row.object_name,
                    f"{row.width} × {row.height}",
                    f"{row.dpi_x:.1f} × {row.dpi_y:.1f}",
                    tr("마스크") if row.has_mask else "—",
                )
            ):
                table.setItem(index, col, QTableWidgetItem(value))
        panel.addWidget(table)
        if notes:
            panel.addWidget(label("\n".join(notes), "caption", True))
        close = QPushButton(tr("닫기"))
        close.clicked.connect(dialog.accept)
        panel.addWidget(close, 0, Qt.AlignmentFlag.AlignRight)
        dialog.exec()
        dialog.deleteLater()

    @staticmethod
    def _paper_label(layout):
        w, h = layout.paper.width_mm, layout.paper.height_mm
        preset = (
            f"{layout.preset} · " if layout.preset not in {"", "custom", "original-ratio"} else ""
        )
        return f"{preset}{w:.5g} × {h:.5g} mm"

    def _refresh_history(self):
        self.history_list.blockSignals(True)
        self.history_list.clear()
        for action, detail, _, _ in self.history:
            description = tr(action)
            if detail:
                description = f"{description} · {detail}"
            item = QListWidgetItem(description)
            item.setToolTip(description)
            self.history_list.addItem(item)
        self.history_list.setCurrentRow(self.history_index)
        self.history_list.blockSignals(False)
        self.history_panel.setVisible(bool(self.history))

    def _record(self, action, detail=""):
        state = tuple(self.assets), self.merge_settings
        if self.history_index >= 0 and self.history[self.history_index][2:] == state:
            return
        del self.history[self.history_index + 1:]
        self.history.append((action, detail, *state))
        self.history_index = len(self.history) - 1
        self._refresh_history()

    def _restore_history(self, index):
        if index < 0 or index == self.history_index or self.loaders or self.exporter:
            return
        asset = self.selected_asset()
        path = asset.path if asset else None
        checked_paths = {self.assets[row].path for row in self._checked_rows()}
        _, _, assets, self.merge_settings = self.history[index]
        self.history_index = index
        self.table.blockSignals(True)
        self.table.setRowCount(0)
        self.assets = []
        self.asset_paths.clear()
        self.total_bytes = 0
        for restored in assets:
            self._asset_loaded(
                restored,
                checked=restored.path in checked_paths if checked_paths else True,
            )
            if restored.is_pdf and restored.original() in self.pdf_reports:
                self.table.item(len(self.assets) - 1, 3).setText(
                    self._pdf_dpi_label(restored).replace(" DPI", "")
                )
        for row, restored in enumerate(assets):
            if restored.path == path:
                self.table.selectRow(row)
                break
        self.table.blockSignals(False)
        self._queue_changed()
        selected = self.selected_asset()
        settings = (
            self.merge_settings if self.operation.currentIndex() == 1
            else selected.compression if selected else None
        )
        if settings:
            self._restore_compression_controls(settings)
        self._settings_changed()
        self.status.setText(tr("선택한 단계로 돌아왔습니다."))

    def _restore_compression_controls(self, settings):
        for widget, value in (
            (self.mode, settings.mode),
            (self.format, settings.output_format),
            (self.jpeg_engine, settings.jpeg_engine),
            (self.pdf_style, settings.rasterize_pdf),
        ):
            widget.blockSignals(True)
            widget.setCurrentIndex(widget.findData(value))
            widget.blockSignals(False)
        for widget, value in (
            (self.dpi, round(settings.target_dpi)),
            (self.max_edge, settings.max_edge or 0),
            (self.max_mib, settings.max_bytes / 1_000_000),
            (self.quality, settings.quality),
            (self.min_quality, settings.min_quality),
            (self.reference, round(settings.reference_dpi)),
            (self.print_width, settings.print_width_mm or 0),
        ):
            widget.blockSignals(True)
            widget.setValue(value)
            widget.blockSignals(False)
        for widget, checked in (
            (self.artwork, settings.content == "artwork"),
            (self.strip_metadata, settings.strip_metadata),
        ):
            widget.blockSignals(True)
            widget.setChecked(checked)
            widget.blockSignals(False)
        if settings.mode == "quality":
            for key, pair in QUALITY_PRESETS.items():
                if pair == (settings.max_edge, settings.quality):
                    self.quality_level = key
                    button = self.quality_buttons[key]
                    button.blockSignals(True)
                    button.setChecked(True)
                    button.blockSignals(False)
                    break

    @staticmethod
    def _asset_status(asset):
        if asset.compression:
            return tr("압축 적용됨")
        if asset.print_layout:
            return tr("인쇄 용지 적용됨")
        return tr("편집됨") if asset.edits.active else tr("대기")

    def _apply(self, *, switch_preview: bool = True) -> bool:
        if self.loaders or self.exporter or not self.assets:
            return False
        operation = self.operation.currentIndex()
        if operation == 2:
            return False
        rows = list(range(len(self.assets))) if operation == 1 else self._target_rows()
        applied = [self.assets[row] for row in rows]
        if not applied:
            return False
        try:
            settings = self.settings()
            for asset in applied:
                validate_workflow(asset, settings)
        except CompressionError as exc:
            QMessageBox.warning(self, tr("설정 확인"), str(exc))
            return False
        self._record("원본")
        if operation == 1:
            self.merge_settings = settings
            self._record("병합 적용")
        else:
            self.table.blockSignals(True)
            for row in rows:
                self.assets[row] = replace(self.assets[row], compression=settings)
                self.table.item(row, 5).setText(self._asset_status(self.assets[row]))
            self.table.blockSignals(False)
            target = (
                f"{settings.max_bytes / 1_000_000:g} MB"
                if settings.mode == "size"
                else self._quality_preset_title()
                if settings.mode == "quality"
                else f"{settings.target_dpi:g} DPI"
            )
            self._record("압축 적용", target)
        self.result_error = None
        self._settings_changed()
        if switch_preview:
            self._set_preview_mode(1 if self.preview_mode == 0 else self.preview_mode)
        self.status.setText(tr("작업에 적용했습니다. 계속 수정하거나 내보내세요."))
        return True

    def selected_asset(self) -> Asset | None:
        row = self.table.currentRow()
        return (
            self.assets[row]
            if 0 <= row < len(self.assets)
            else (self.assets[0] if self.assets else None)
        )

    @staticmethod
    def _editable(asset):
        return bool(
            asset
            and not asset.is_pdf
            and not (asset.print_layout and asset.print_layout.output == "photo")
            and asset.frames == 1
            and asset.color_mode in {"RGB", "RGBA", "L", "LA", "CMYK", "P", "1"}
        )

    def _open_print(self):
        asset = self.selected_asset()
        if not asset or (not asset.is_pdf and asset.frames != 1) or self.exporter or self.loaders:
            return
        from .print_dialog import PrintDialog

        self.operation.setCurrentIndex(2)
        self.debounce.stop()
        for worker in (self.previewer, self.estimator, self.sampler, self.applied_worker):
            if worker:
                worker.cancel.set()
        try:
            dialog = PrintDialog(
                asset,
                self.reference.value(),
                self,
                preview=None if asset.edits.active else self.preview_cache.get(asset.original()),
            )
        except OSError as exc:
            QMessageBox.warning(self, tr("파일을 열 수 없음"), str(exc))
            return
        if dialog.exec() == QDialog.DialogCode.Accepted and dialog.layout_result:
            self._apply_print_layout(asset, dialog.layout_result)
        dialog.deleteLater()
        self.debounce.start()

    def _apply_print_layout(self, asset, layout):
        if asset is None or asset not in self.assets or layout == asset.print_layout:
            return
        changed = replace(asset, print_layout=layout)
        try:
            if changed.compression:
                validate_workflow(changed, changed.compression)
            if self.merge_settings:
                validate_workflow(changed, self.merge_settings)
        except CompressionError as exc:
            QMessageBox.warning(self, tr("설정 확인"), str(exc))
            return
        self._record("원본")
        self._replace_asset(asset, changed)
        self._record("인쇄 용지 적용", self._paper_label(layout) if layout else "")
        self.status.setText(tr("인쇄 용지가 적용되었습니다. 파일 압축을 추가하거나 내보낼 수 있습니다."))

    def _open_editor(self):
        asset = self.selected_asset()
        if not self._editable(asset) or self.exporter or self.loaders:
            return
        from .editor import EditorDialog

        self.debounce.stop()
        if self.previewer:
            self.previewer.cancel.set()
        if self.estimator:
            self.estimator.cancel.set()
        if self.sampler:
            self.sampler.cancel.set()
        preview = (
            self.preview_cache.get(asset.original())
            if not asset.edits.active and not asset.print_layout
            else None
        )
        dialog = EditorDialog(replace(asset, print_layout=None), self, preview_data=preview)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self._apply_edits(asset, dialog.edits)
        dialog.deleteLater()
        self.debounce.start()

    def _apply_edits(self, asset, edits):
        if asset not in self.assets or edits == asset.edits:
            return
        edits.validate()
        changed = replace(asset, edits=edits)
        self._record("원본")
        self._replace_asset(asset, changed)
        self._record("사진 편집", asset.path.name)

    def _replace_asset(self, asset, changed):
        row = self.assets.index(asset)
        self.assets[row] = changed
        self.result_error = None
        if not changed.is_pdf:
            self.table.item(row, 2).setText(" × ".join(str(v) for v in changed.pixel_size))
        self.table.item(row, 5).setText(self._asset_status(changed))
        self._settings_changed()
        self._set_preview_mode(1 if self.preview_mode == 0 else self.preview_mode)

    def _toggle_file_drawer(self, opened):
        self.file_drawer_open = opened
        self.queue_card.setVisible(opened and bool(self.assets))
        if opened and self.workspace_splitter.sizes()[1] < 140:
            self.workspace_splitter.setSizes([self.workspace_splitter.height() - 210, 210])

    def _applied_plan(self):
        asset = self.selected_asset()
        if self.merge_settings and self.assets:
            return tuple(self.assets), self.merge_settings, True
        if asset and (asset.print_layout or asset.edits.active or asset.compression):
            return (replace(asset, compression=None),), asset.compression or Settings(mode="original"), False
        return None

    def _active_result(self):
        view = self.result_view
        return view if view and view.plan == self._applied_plan() else None

    def _start_applied_preview(self):
        plan = self._applied_plan()
        if self.applied_worker:
            if self.applied_worker.plan != plan:
                self.applied_worker.cancel.set()
            return
        if plan is None or (self.result_error and self.result_error[0] == plan):
            return
        if self._active_result():
            self._show_applied_metrics()
            return
        if self.draft_preview and self.draft_preview.plan == plan:
            cached = self.draft_preview.cache
            assets, settings, merge = plan
            if cached and cached.path.is_file() and cached.matches(list(assets), settings, merge):
                self.result_view = self.draft_preview
                self._update_canvas()
                self._show_applied_metrics()
                return
        assets, settings, merge = plan
        self.applied_worker = worker = Estimator(
            self.revision, list(assets), settings, merge, self,
            cache_path=Path(self.trial_directory.name) / f"applied-{self.revision}",
            applied=True,
        )
        worker.plan = plan
        worker.ready.connect(self._applied_ready)
        worker.failed.connect(self._applied_failed)
        worker.finished.connect(self._applied_finished)
        worker.start()

    def _applied_ready(self, _, result, size, preview):
        worker = self.applied_worker
        if self.closing or worker.cancel.is_set() or worker.plan != self._applied_plan():
            return
        self.result_view = AppliedPreview(worker.plan, result, size, preview, worker.cached)
        self._update_canvas()
        self._show_applied_metrics()

    def _applied_failed(self, _, message):
        worker = self.applied_worker
        if not self.closing and not worker.cancel.is_set() and worker.plan == self._applied_plan():
            self.result_error = worker.plan, message
            self._update_canvas()
            self.estimate_title.setText(tr("결과를 만들 수 없음"))
            self.estimate_detail.setText(message)
            self.estimate_detail.setToolTip(message)

    def _applied_finished(self):
        worker = self.applied_worker
        retry = worker.plan != self._applied_plan() or worker.cancel.is_set()
        worker.deleteLater()
        self.applied_worker = None
        if not self.page_worker:
            cache = self.result_view.cache if self.result_view else None
            for path in Path(self.trial_directory.name).glob("applied-*"):
                if not cache or path != cache.path:
                    path.unlink(missing_ok=True)
        if retry and not self.closing:
            self.debounce.start()

    def _show_applied_metrics(self):
        view = self._active_result()
        if not view or self.measured_revision == self.revision:
            return
        asset = self.selected_asset()
        result = view.encoded
        self.estimate_title.setText(tr("적용된 결과"))
        before_bytes = (
            sum(item.size_bytes for item in view.plan[0])
            if view.plan[2]
            else asset.size_bytes
        )
        delta = delta_label(before_bytes, view.size)
        self.metric_label.setText(
            f"{human_bytes(view.size)} ({delta})" if delta else human_bytes(view.size)
        )
        facts = []
        if asset.print_layout and not view.plan[2]:
            facts.append(self._paper_label(asset.print_layout))
        if result.width and result.height:
            facts.append(f"{result.width} × {result.height} px")
        low, high = result.dpi_x, result.dpi_y
        if low is None and result.image_report and result.image_report[0]:
            rows, _ = result.image_report
            low = min(min(row.dpi_x, row.dpi_y) for row in rows)
            high = max(max(row.dpi_x, row.dpi_y) for row in rows)
        if low is not None:
            dpi = f"{low:.0f}"
            if high is not None and round(low) != round(high):
                dpi += f"–{high:.0f}"
            facts.append(f"{dpi} DPI")
        if result.extension == ".pdf":
            facts.append(tr("{0}쪽", result.pages))
        if not result.target_met:
            facts.append(tr("용량 상한 초과"))
        self.estimate_detail.setText(" · ".join(facts))
        self.estimate_detail.setToolTip(result.details)
        self.estimate_note.setText(result.warnings[0] if result.warnings else "")
        self.estimate_note.setToolTip("\n".join(result.warnings))
        if not view.plan[2]:
            cell_text = f"{human_bytes(view.size)} ({delta})" if delta else human_bytes(view.size)
            self.table.blockSignals(True)
            self.table.item(self.assets.index(asset), 4).setText(cell_text)
            self.table.blockSignals(False)

    def _set_preview_mode(self, mode, *, refresh=True):
        self.preview_mode = mode
        self.view_buttons[mode].setChecked(True)
        if refresh:
            self._update_canvas()

    def _update_canvas(self):
        asset, plan = self.preview_asset, self._applied_plan()
        if (asset, plan) != self.canvas_context:
            self.canvas_context = asset, plan
            self.page_index = 0
            self.page_images = self.page_error = None
            if self.page_worker:
                self.page_worker.cancel.set()
        if not asset:
            self.before.clear_image()
            self.after.clear_image()
            return

        self._refresh_pdf_info()
        view = self._active_result()
        original = self.preview_cache.get(asset)
        draft = self.draft_preview if self.measured_revision == self.revision else None
        result = draft.image if draft else view.image if view else None
        self.before_title.setText(tr("선택 파일 원본") if self.merge_settings else tr("원본"))
        self.after_title.setText(tr("적용 전 시험 결과") if draft else tr("적용된 결과"))
        shown = draft or view
        self.page_count = max(asset.frames, shown.encoded.pages if shown else 1)
        self.page_index = min(self.page_index, self.page_count - 1)
        if self.page_index:
            original, result = self.page_images if self.page_images else (b"", b"")
        self.before_panel.setVisible(self.preview_mode != 1 or (not plan and not draft))
        self.after_panel.setVisible(self.preview_mode != 0 and bool(plan or draft))
        if original:
            self.before.set_image(original)
        else:
            self.before.clear_image(
                self.page_error or (
                    tr("원본에 이 페이지가 없습니다.") if self.page_index >= asset.frames
                    else tr("미리보기 준비 중")
                )
            )
        if result:
            self.after.set_image(result)
        else:
            error = self.result_error and self.result_error[0] == plan
            self.after.clear_image(
                tr("결과를 만들 수 없음") if error else self.page_error or tr("결과를 만드는 중…")
            )
        if self.preview_mode == 2 and self.after_panel.isHidden():
            self.before_panel.show()
        for control in (self.previous_page, self.next_page, self.page_label):
            control.setVisible(self.page_count > 1)
        self.previous_page.setEnabled(self.page_index > 0)
        self.next_page.setEnabled(self.page_index + 1 < self.page_count)
        self.page_label.setText(f"{self.page_index + 1} / {self.page_count}")
        self.view_buttons[self.preview_mode if plan or draft else 0].setChecked(True)
        for button in self.view_buttons[1:]:
            button.setEnabled(bool(plan or draft))
        self.zoom_button.setEnabled(bool(original or result))
        if self.page_index and not self.page_images and not self.page_error:
            self._start_canvas_page()

    def _set_page(self, page):
        if not 0 <= page < self.page_count or page == self.page_index:
            return
        self.page_index = page
        self.page_images = self.page_error = None
        if self.page_worker:
            self.page_worker.cancel.set()
        self._update_canvas()

    def _start_canvas_page(self):
        if self.page_worker or self.closing or self.exporter:
            return
        view = (
            self.draft_preview if self.measured_revision == self.revision else self._active_result()
        )
        if self._applied_plan() and not view and not self.result_error:
            return
        worker = CanvasPageWorker(self.preview_asset, self.page_index, view.cache if view else None, self)
        self.page_worker = worker

        def ready(original, result):
            if not worker.cancel.is_set():
                self.page_images = original, result
                self._update_canvas()

        def failed(message):
            if not worker.cancel.is_set():
                self.page_error = tr("페이지를 표시할 수 없음")
                self.after.setToolTip(message)
                self.before.setToolTip(message)
                self._update_canvas()

        def finished():
            worker.deleteLater()
            self.page_worker = None
            if worker.cancel.is_set() and self.page_index and not self.closing:
                self._start_canvas_page()

        worker.ready.connect(ready)
        worker.failed.connect(failed)
        worker.finished.connect(finished)
        worker.start()

    def _open_zoom(self):
        image = self.after.source if self.preview_mode != 0 and not self.after_panel.isHidden() else self.before.source
        if image.isNull():
            return
        dialog = QDialog(self)
        dialog.setWindowTitle(tr("미리보기 확대"))
        dialog.resize(920, 700)
        layout = QVBoxLayout(dialog)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        preview = Preview("")
        preview.source = image
        scroll.setWidget(preview)
        layout.addWidget(scroll, 1)
        scale = SettingComboBox()
        scale.addItem(tr("화면에 맞추기"), 0)
        for percent in (100, 150, 200):
            scale.addItem(f"{percent}%", percent)
        layout.addWidget(scale, 0, Qt.AlignmentFlag.AlignHCenter)

        def zoom():
            percent = scale.currentData()
            scroll.setWidgetResizable(not percent)
            preview.setMinimumSize(100, 110)
            if percent:
                preview.resize(image.size() * (percent / 100) + QSize(12, 12))
            preview._fit()

        scale.currentIndexChanged.connect(zoom)
        dialog.exec()
        dialog.deleteLater()

    def _start_preview(self):
        if self.closing or self.exporter or self.loaders:
            return
        asset = self.preview_asset
        if asset is None:
            return
        self._start_applied_preview()
        if asset in self.preview_cache:
            self.preview_cache.move_to_end(asset)
            self._update_canvas()
            self._start_sample()
        elif self.previewer is None:
            self.previewer = Previewer(asset, self)
            self.previewer.ready.connect(self._preview_ready)
            self.previewer.pdf_dpi.connect(self._pdf_dpi_ready)
            self.previewer.failed.connect(self._preview_failed)
            self.previewer.finished.connect(self._preview_finished)
            self.previewer.start()

    def _preview_ready(self, asset, data, sample):
        if (
            self.closing
            or asset.path not in self.asset_paths
            or (self.previewer and self.previewer.cancel.is_set())
        ):
            return
        self.preview_cache[asset] = data
        self.sample_cache[asset] = sample
        while len(self.preview_cache) > 12:
            expired, _ = self.preview_cache.popitem(last=False)
            self.sample_cache.pop(expired, None)
            self.pdf_reports.pop(expired, None)
        if self.preview_asset == asset:
            self._update_canvas()
            self._start_sample()

    def _start_sample(self):
        asset = self.preview_asset
        if (
            self.closing
            or self.exporter
            or self.estimator
            or self._applied_plan()
            or self.sampler
            or self.operation.currentIndex() != 0
            or self.mode.currentData() not in {"size", "quality", "dpi"}
            or self.measured_revision == self.revision
            or not self.sample_cache.get(asset)
        ):
            return
        try:
            settings = self.settings()
        except CompressionError:
            return
        self.sampler = SampleEstimator(
            self.revision, asset, settings, self.sample_cache[asset], self
        )
        self.sampler.ready.connect(self._sample_ready)
        self.sampler.finished.connect(self._sample_finished)
        self.sampler.start()

    def _sample_ready(self, revision, dpi, size, note):
        if revision == self.revision and self.measured_revision != revision and not self.estimator:
            asset = self.selected_asset()
            delta = delta_label(asset.size_bytes, size) if asset else ""
            suffix = f" ({delta})" if delta else ""
            if self.mode.currentData() == "quality" and asset and not asset.is_pdf:
                settings = self.settings()
                fmt = select_format(asset, settings).upper()
                tw, th = self._quality_target_pixels(asset, settings)
                self.metric_label.setText(tr("약 {0}{1}", human_bytes(size), suffix))
                self.estimate_detail.setText(f"{fmt} · {tw:,} × {th:,} px · {note}")
            else:
                self.metric_label.setText(tr("약 {0:.0f} DPI", dpi) if dpi else tr("DPI 분석 필요"))
                self.estimate_detail.setText(tr("{0} · 약 {1}{2}", note, human_bytes(size), suffix))

    def _sample_finished(self):
        revision = self.sampler.revision
        self.sampler.deleteLater()
        self.sampler = None
        if not self.closing and revision != self.revision:
            self.debounce.start()

    def _preview_failed(self, message):
        if (
            self.previewer
            and not self.previewer.cancel.is_set()
            and self.previewer.assets[0] == self.preview_asset
        ):
            self.before.clear_image(tr("미리보기 불가"))
            self.before.setToolTip(message)
            if self.selected_asset().print_layout:
                self.estimate_note.setText(message)

    def _preview_finished(self):
        previous = self.previewer.assets[0]
        cancelled = self.previewer.cancel.is_set()
        self.previewer.deleteLater()
        self.previewer = None
        if (
            self.selected_asset() is not None
            and (self.preview_asset != previous or cancelled)
            and not self.closing
        ):
            self.debounce.start()

    def _start_estimate(self):
        if self.closing or self.exporter or self.loaders or self.operation.currentIndex() == 2:
            return
        if self.estimator is not None:
            self.estimator.cancel.set()
            self._settings_changed()
            self.measure_button.setText(tr("취소 중…"))
            return
        asset = self.selected_asset()
        if asset is None:
            return
        try:
            settings = self.settings()
        except CompressionError:
            return
        merge = self.operation.currentIndex() == 1
        if self.sampler:
            self.sampler.cancel.set()
        keep = self.result_view.cache.path if self.result_view and self.result_view.cache else None
        for path in Path(self.trial_directory.name).glob("trial-*"):
            if path != keep:
                path.unlink(missing_ok=True)
        self.trial_cache = None
        self.estimator = Estimator(
            self.revision,
            list(self.assets) if merge else [asset],
            settings,
            merge,
            self,
            cache_path=Path(self.trial_directory.name) / f"trial-{self.revision}",
        )
        self.estimator.ready.connect(self._estimate_ready)
        self.estimator.failed.connect(self._estimate_failed)
        self.estimator.finished.connect(self._estimate_finished)
        self.measure_button.setText(tr("계산 취소"))
        self.estimate_detail.setText(tr("전체 시험 압축 중… 설정 변경이나 취소가 가능합니다."))
        self.estimator.start()

    def _estimate_finished(self):
        if self.estimator:
            self.estimator.deleteLater()
            self.estimator = None
        self.measure_button.setText(tr("시험 압축"))

    def _estimate_ready(self, revision, result, size_bytes, compressed):
        if revision != self.revision or self.closing:
            return
        self.measured_revision = revision
        self.trial_cache = self.estimator.cached if self.estimator else None
        self.estimate_title.setText(tr("실제 계산 결과"))
        if self.estimator:
            worker = self.estimator
            merge = worker.kind == "estimate_merge"
            assets = tuple(worker.assets) if merge else (replace(worker.assets[0], compression=None),)
            self.draft_preview = AppliedPreview(
                (assets, worker.settings, merge), result, size_bytes, compressed, self.trial_cache
            )
            self.page_index = 0
            self._set_preview_mode(1 if self.preview_mode == 0 else self.preview_mode)
        dpi = f"{result.dpi_x:.0f} DPI" if result.dpi_x is not None else tr("벡터 / DPI 없음")
        if (
            result.extension == ".pdf"
            and result.dpi_x is not None
            and result.dpi_y is not None
            and round(result.dpi_x) != round(result.dpi_y)
        ):
            dpi = f"{result.dpi_x:.0f}–{result.dpi_y:.0f} DPI"
        selected = self.selected_asset()
        before_bytes = (
            self.total_bytes
            if self.operation.currentIndex() == 1
            else selected.size_bytes
            if selected
            else 0
        )
        delta = delta_label(before_bytes, size_bytes)
        delta_suffix = f" ({delta})" if delta else ""
        if (
            self.mode.currentData() == "quality"
            and self.operation.currentIndex() == 0
            and result.extension != ".pdf"
        ):
            self.metric_label.setText(f"{human_bytes(size_bytes)}{delta_suffix}")
        else:
            self.metric_label.setText(dpi)
        cap = (
            tr(" · 목표 용량 충족")
            if self.mode.currentData() == "size" and result.target_met
            else ""
        )
        if not result.target_met:
            cap = tr(" · 목표 용량 미달 — 저장 안 함")
        dims = f" · {result.width:,} × {result.height:,} px" if result.width and result.height else ""
        self.estimate_detail.setText(
            tr(
                "시험 압축: {0}{1}{2}\n{3}",
                human_bytes(size_bytes) + delta_suffix,
                dims,
                cap,
                result.details,
            )
        )
        scope = (
            tr(" · 전체 페이지")
            if selected
            and not selected.is_pdf
            and selected.frames > 1
            and self.operation.currentIndex() == 0
            else ""
        )
        self.estimate_note.setText("\n".join(result.warnings[:3]) + scope)
        self.estimate_note.setToolTip("\n".join(result.warnings))
        if self.operation.currentIndex() == 0:
            row = self.table.currentRow()
            if row >= 0:
                self.table.blockSignals(True)
                self.table.item(row, 4).setText(f"{human_bytes(size_bytes)}{delta_suffix}")
                self.table.item(row, 5).setText(
                    tr("계산 완료") if result.target_met else tr("용량 미달")
                )
                self.table.blockSignals(False)

    def _estimate_failed(self, revision: int, message: str):
        if revision == self.revision:
            self.estimate_detail.setText(message)
            self.after.clear_image(tr("미리보기 불가"))

    def _pick_files(self):
        patterns = " ".join(f"*{ext}" for ext in sorted(INPUT_EXTENSIONS))
        names, _ = QFileDialog.getOpenFileNames(
            self, tr("이미지·PDF 추가"), "", tr("이미지와 PDF ({0});;모든 파일 (*)", patterns)
        )
        if names:
            self.add_paths([Path(name) for name in names])

    def _pick_input_folder(self):
        folder = QFileDialog.getExistingDirectory(self, tr("이미지가 있는 폴더"))
        if folder:
            self.add_paths([Path(folder)])

    def add_paths(self, paths: list[Path]):
        if self.exporter and self.exporter.isRunning():
            return
        if self.assets and not self.loaders:
            self._record("원본")
        loader = Loader(paths, self)
        self.loaders.append(loader)
        self.debounce.stop()
        self.revision += 1
        if self.estimator:
            self.estimator.cancel.set()
        if self.previewer:
            self.previewer.cancel.set()
        self.measure_button.setEnabled(False)
        self.edit_button.setEnabled(False)
        loader.loaded.connect(self._asset_loaded)
        loader.failed.connect(self._log_error)
        loader.finished.connect(lambda: self._loader_finished(loader))
        self.status.setText(tr("파일 정보를 불러오는 중…"))
        self.export_button.setEnabled(False)
        self.apply_button.setEnabled(False)
        self.new_job.setEnabled(False)
        self.history_list.setEnabled(False)
        loader.start()

    def _loader_finished(self, loader):
        self.loaders.remove(loader)
        loader.deleteLater()
        if not self.loaders:
            self.status.setText(
                tr("{0}개 파일 준비됨 · 선택한 파일의 예상 결과를 표시합니다.", len(self.assets))
            )
            if self.assets:
                self._record("파일 추가" if self.history else "원본")
            self._settings_changed()

    def _asset_loaded(self, asset: Asset, *, checked: bool = True):
        sender = self.sender()
        if (
            self.closing
            or asset.path in self.asset_paths
            or (isinstance(sender, Loader) and sender.cancel.is_set())
        ):
            return
        self.assets.append(asset)
        self.asset_paths.add(asset.path)
        self.total_bytes += asset.size_bytes
        self.table.blockSignals(True)
        row = self.table.rowCount()
        self.table.insertRow(row)
        size = (
            tr("{0}쪽", asset.frames)
            if asset.is_pdf
            else f"{asset.pixel_size[0]} × {asset.pixel_size[1]}"
            + (tr(" · {0}장", asset.frames) if asset.frames > 1 else "")
        )
        dpi = (
            tr("페이지별")
            if asset.is_pdf
            else (f"{asset.dpi_x:.0f}" if asset.dpi_x else tr("정보 없음"))
        )
        status = self._asset_status(asset)
        for column, value in enumerate(
            (asset.path.name, human_bytes(asset.size_bytes), size, dpi, "—", status)
        ):
            item = QTableWidgetItem(value)
            if column == 0:
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                item.setCheckState(
                    Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
                )
            item.setToolTip(str(asset.path) if column == 0 else value)
            self.table.setItem(row, column, item)
        self.table.blockSignals(False)
        self._queue_changed()
        if len(self.assets) == 1:
            self.table.selectRow(0)

    def _queue_changed(self):
        self.stack.setCurrentIndex(1 if self.assets else 0)
        drawer = self.file_drawer_open if self.file_drawer_open is not None else len(self.assets) > 1
        self.files_button.blockSignals(True)
        self.files_button.setChecked(bool(self.assets and drawer))
        self.files_button.blockSignals(False)
        self.queue_card.setVisible(bool(self.assets and drawer))
        self.files_button.setVisible(bool(self.assets))
        self.add_files.setVisible(bool(self.assets))
        self.settings_card.setVisible(bool(self.assets or self.history))
        multi = len(self.assets) > 1
        self.select_all.setVisible(multi)
        self.deselect_all.setVisible(multi)
        self.rename_batch.setVisible(multi)
        for button in (self.up, self.down, self.remove):
            button.setEnabled(bool(self.assets))
        self._update_batch_controls()

    def _remove(self):
        rows = sorted({item.row() for item in self.table.selectedItems()}, reverse=True)
        if not rows:
            return
        self._record("원본")
        self.table.blockSignals(True)
        for row in rows:
            asset = self.assets[row]
            original = asset.original()
            self.total_bytes -= asset.size_bytes
            self.asset_paths.discard(asset.path)
            self.preview_cache.pop(original, None)
            self.sample_cache.pop(original, None)
            self.pdf_reports.pop(original, None)
            del self.assets[row]
            self.table.removeRow(row)
        self.table.blockSignals(False)
        self._queue_changed()
        if not self.assets:
            self.merge_settings = None
        self._record("파일 제거")
        self._settings_changed()

    def _confirm_reset(self):
        if not (self.assets or self.history) or self.exporter or self.loaders:
            return
        dialog = QMessageBox(
            QMessageBox.Icon.Question, tr("작업 초기화"),
            tr("불러온 파일 목록과 변경 기록을 비우고 처음 화면으로 돌아갈까요?"),
            QMessageBox.StandardButton.Ok | QMessageBox.StandardButton.Cancel, self,
        )
        dialog.button(QMessageBox.StandardButton.Ok).setText(tr("초기화"))
        dialog.button(QMessageBox.StandardButton.Cancel).setText(tr("취소"))
        dialog.setDefaultButton(QMessageBox.StandardButton.Cancel)
        if dialog.exec() == QMessageBox.StandardButton.Ok:
            self._start_new_job()
        dialog.deleteLater()

    def _start_new_job(self):
        if self.exporter or self.loaders:
            return
        if self.applied_worker:
            self.applied_worker.cancel.set()
        self.history.clear()
        self.history_index = -1
        self.file_drawer_open = None
        self.result_view = None
        self.result_error = None
        self._set_preview_mode(1, refresh=False)
        self._set_page(0)
        self.show_log.hide()
        self.merge_settings = None
        self.trial_cache = None
        self.draft_preview = None
        self.last_saved_folder = None
        self.open_folder.hide()
        self.log.clear()
        self.log.hide()
        self._clear()
        self._refresh_history()
        self.operation.setCurrentIndex(0)
        self.mode.setCurrentIndex(0)
        self.dpi.setValue(300)
        self.max_mib.setValue(2)
        self.format.setCurrentIndex(0)
        self.pdf_style.setCurrentIndex(0)
        self.strip_metadata.setChecked(False)
        self.rename_batch.setChecked(False)
        self.reference.setValue(300)
        self.print_width.setValue(0)
        self.advanced_toggle.setChecked(False)
        self.preset.setCurrentIndex(2)
        self._preset_changed()
        self._quality_level_changed("medium")
        self.status.setText(tr("파일을 추가하세요"))

    def _clear(self):
        for loader in self.loaders:
            loader.cancel.set()
        self.table.blockSignals(True)
        self.assets.clear()
        self.asset_paths.clear()
        self.preview_cache.clear()
        self.pdf_reports.clear()
        self.sample_cache.clear()
        self.total_bytes = 0
        self.table.setRowCount(0)
        self.table.blockSignals(False)
        self._queue_changed()
        self._settings_changed()

    def _move(self, delta: int):
        row = self.table.currentRow()
        target = row + delta
        if row < 0 or not 0 <= target < len(self.assets):
            return
        self._record("원본")
        self.table.blockSignals(True)
        self.assets[row], self.assets[target] = self.assets[target], self.assets[row]
        for column in range(self.table.columnCount()):
            old = self.table.takeItem(row, column)
            new = self.table.takeItem(target, column)
            self.table.setItem(row, column, new)
            self.table.setItem(target, column, old)
        self.table.selectRow(target)
        self.table.blockSignals(False)
        self._record("순서 변경")
        self._settings_changed()

    def _open_output(self):
        if self.last_saved_folder and self.last_saved_folder.is_dir():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.last_saved_folder)))

    def _export_assets(self):
        if self.merge_settings:
            return list(self.assets)
        pool = (
            [self.assets[row] for row in self._checked_rows()]
            if len(self.assets) > 1
            else list(self.assets)
        )
        return [
            asset for asset in pool
            if asset.compression or asset.print_layout or asset.edits.active
        ]

    def _can_export(self):
        if self.exporter or self.loaders or not self.assets:
            return False
        operation = self.operation.currentIndex()
        if operation == 0:
            return bool(self._target_rows()) or bool(self._export_assets())
        if operation == 1:
            return True
        return bool(self._export_assets())

    @staticmethod
    def _export_stem(asset):
        suffix = "_small" if asset.compression else "_print" if asset.print_layout else "_edited"
        return asset.path.stem + suffix

    def _batch_names(self, assets):
        dialog = QDialog(self)
        dialog.setWindowTitle(tr("일괄 저장 이름"))
        dialog.resize(620, 360)
        layout = QVBoxLayout(dialog)
        layout.addWidget(label(tr("저장할 이름을 바꾸려면 칸을 두 번 클릭하세요."), "caption"))
        table = FileTable(len(assets), 3)
        table.setHorizontalHeaderLabels([tr("원본"), tr("저장 이름"), tr("확장자")])
        header = table.horizontalHeader()
        for col in (0, 1):
            header.setSectionResizeMode(col, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        for row, asset in enumerate(assets):
            for col, value in enumerate(
                (
                    asset.path.name,
                    self._export_stem(asset),
                    working_extension(asset),
                )
            ):
                item = QTableWidgetItem(value)
                if col != 1:
                    item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                table.setItem(row, col, item)
        layout.addWidget(table)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.button(QDialogButtonBox.StandardButton.Save).setText(tr("저장"))
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(tr("취소"))
        layout.addWidget(buttons)
        names = []

        def accept():
            stems = [table.item(row, 1).text().strip() for row in range(len(assets))]
            if any(stem in {"", ".", ".."} or "/" in stem or "\\" in stem for stem in stems):
                QMessageBox.warning(
                    dialog, tr("저장 이름"), tr("폴더 경로가 없는 파일 이름을 입력하세요.")
                )
                return
            names.extend(stems)
            dialog.accept()

        buttons.accepted.connect(accept)
        buttons.rejected.connect(dialog.reject)
        accepted = dialog.exec() == QDialog.DialogCode.Accepted
        dialog.deleteLater()
        return names if accepted else None

    def _export(self):
        if not self._can_export():
            return
        operation = self.operation.currentIndex()
        pending_apply = False
        settings = self.merge_settings
        try:
            if operation == 1 and not settings:
                current = self.settings()
                for item in self.assets:
                    validate_workflow(item, current)
                pending_apply = True
                settings = current
                assets = list(self.assets)
            elif operation == 0 and not settings:
                rows = self._target_rows()
                current = self.settings()
                existing = {self.assets[row].compression for row in rows}
                if rows and (
                    existing == {None} or (len(existing) == 1 and next(iter(existing)) != current)
                ):
                    for row in rows:
                        validate_workflow(self.assets[row], current)
                    pending_apply = True
                    assets = [replace(self.assets[row], compression=current) for row in rows]
                else:
                    assets = self._export_assets()
            else:
                assets = self._export_assets()
        except CompressionError as exc:
            QMessageBox.warning(self, tr("설정 확인"), str(exc))
            return
        if not assets:
            return
        asset = assets[0]
        folder = self.output_folder or asset.path.parent
        name = None
        stems = None
        destination = None
        try:
            if not settings and len(assets) > 1:
                chosen = QFileDialog.getExistingDirectory(
                    self, tr("파일을 내보낼 폴더"), str(folder)
                )
                if not chosen:
                    return
                folder = Path(chosen)
                if self.rename_batch.isChecked():
                    stems = self._batch_names(assets)
                    if stems is None:
                        return
            else:
                if settings:
                    extension, suggestion, title = ".pdf", "merged.pdf", tr("병합 PDF 저장")
                else:
                    extension = working_extension(asset)
                    suggestion = self._export_stem(asset) + extension
                    title = tr("파일 내보내기")
                selection, _ = QFileDialog.getSaveFileName(
                    self,
                    title,
                    str(folder / suggestion),
                    f"{extension[1:].upper()} (*{extension.lower()})",
                )
                if not selection:
                    return
                destination = Path(selection)
                if destination.suffix.lower() != extension.lower():
                    corrected = destination.with_name(destination.name + extension)
                    if (
                        corrected.exists()
                        and QMessageBox.question(
                            self,
                            tr("파일 바꾸기"),
                            tr("‘{0}’ 파일을 바꿀까요?", corrected.name),
                            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                            QMessageBox.StandardButton.No,
                        )
                        != QMessageBox.StandardButton.Yes
                    ):
                        return
                    destination = corrected
                check_destination(destination, self.assets)
                folder = destination.parent
                if settings:
                    name = destination.name
        except (CompressionError, OSError) as exc:
            QMessageBox.warning(self, tr("설정 확인"), str(exc))
            return
        if pending_apply:
            if not self._apply(switch_preview=False):
                return
            assets = self._export_assets()
            settings = self.merge_settings
        self.output_folder = folder
        self.revision += 1
        self.debounce.stop()
        if self.estimator:
            self.estimator.cancel.set()
        if self.previewer:
            self.previewer.cancel.set()
        if self.applied_worker:
            self.applied_worker.cancel.set()
        applied = self._active_result()
        cache = self.trial_cache
        if applied and applied.cache:
            inputs, applied_settings, merged = applied.plan
            if applied.cache.matches(list(inputs), applied_settings, merged):
                cache = applied.cache
        self.exporter = Exporter(
            assets,
            settings,
            folder,
            name,
            self,
            cached=cache,
            workflow=True,
            destination=destination,
            stems=stems,
        )
        self.exporter.progress.connect(self._progress)
        self.exporter.saved.connect(self._saved)
        self.exporter.failed.connect(self._log_error)
        self.exporter.completed.connect(self._export_completed)
        self.exporter.finished.connect(self._export_finished)
        self._busy(True)
        self.exporter.start()

    def _busy(self, active: bool):
        if active and self.sampler:
            self.sampler.cancel.set()
        for widget in (self.settings_card, self.queue_card, self.canvas_panel, self.add_files, self.add_folder):
            widget.setEnabled(not active)
        self.reset_action.setEnabled(not active and bool(self.assets or self.history))
        self.new_job.setEnabled(not active and bool(self.assets or self.history))
        self.preferences_button.setEnabled(not active)
        self.cancel_button.setEnabled(active)
        self.cancel_button.setVisible(active)
        self.progress.setVisible(active)
        self.measure_button.setEnabled(not active and bool(self.assets))
        self.edit_button.setEnabled(not active and self._editable(self.selected_asset()))
        asset = self.selected_asset()
        self.print_button.setEnabled(
            not active and bool(asset and (asset.is_pdf or asset.frames == 1))
        )
        if active:
            self.apply_button.setEnabled(False)
            self.export_button.setEnabled(False)
            self.export_action.setEnabled(False)
        else:
            self._update_batch_controls()

    def _progress(self, index, total, name):
        self.progress.setRange(0, total)
        self.progress.setValue(index)
        self.status.setText(tr("처리 중 {0}/{1} · {2}", index + 1, total, name))

    def _saved(self, result):
        self.show_log.show()
        self.last_saved_folder = result.output.parent
        self.open_folder.show()
        delta = delta_label(result.before_bytes, result.after_bytes)
        suffix = f" ({delta})" if delta else ""
        self.log.appendPlainText(
            tr("저장: {0} · {1}{2}", result.output.name, human_bytes(result.after_bytes), suffix)
        )
        for warning in result.warnings:
            self.log.appendPlainText(f"  {warning}")
        self.table.blockSignals(True)
        if self.merge_settings:
            for row in range(len(self.assets)):
                self.table.item(row, 4).setText(f"{human_bytes(result.after_bytes)}{suffix}")
                self.table.item(row, 5).setText(tr("저장 완료"))
        else:
            for row, asset in enumerate(self.assets):
                if asset.path == result.source:
                    self.table.item(row, 4).setText(f"{human_bytes(result.after_bytes)}{suffix}")
                    self.table.item(row, 5).setText(tr("저장 완료"))
        self.table.blockSignals(False)

    def _log_error(self, message):
        self.show_log.show()
        self.log.appendPlainText(tr("오류: {0}", message))
        self.log.show()

    def _export_completed(self, results, errors, cancelled):
        self.progress.setRange(0, 100)
        self.progress.setValue(0 if cancelled or (errors and not results) else 100)
        status = tr("완료")
        if errors:
            status = tr("일부 실패") if results else tr("저장 실패")
        if cancelled:
            status = tr("취소됨")
        self.status.setText(tr("{0} · {1}개 저장 · {2}개 오류", status, len(results), len(errors)))

    def _export_finished(self):
        self.exporter.deleteLater()
        self.exporter = None
        self._busy(False)
        if not self.closing:
            self.debounce.start()

    def _cancel_export(self):
        if self.exporter:
            self.exporter.cancel.set()
            self.cancel_button.setEnabled(False)
            self.status.setText(tr("현재 인코딩이 끝나면 취소합니다. 저장된 결과는 유지됩니다."))

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls() and not self.exporter:
            event.acceptProposedAction()

    def dropEvent(self, event):
        paths = [Path(url.toLocalFile()) for url in event.mimeData().urls() if url.isLocalFile()]
        if paths:
            self.add_paths(paths)
            event.acceptProposedAction()

    def closeEvent(self, event):
        self.closing = True
        self.debounce.stop()
        running = [
            worker
            for worker in [
                self.estimator,
                self.previewer,
                self.applied_worker,
                self.page_worker,
                self.sampler,
                self.exporter,
                *self.loaders,
            ]
            if worker and worker.isRunning()
        ]
        if running:
            for worker in running:
                worker.cancel.set()
            self.status.setText(tr("작업을 안전하게 종료하는 중…"))
            event.ignore()
            QTimer.singleShot(150, self.close)
        else:
            self.trial_directory.cleanup()
            event.accept()


def main() -> int:
    multiprocessing.freeze_support()
    if "--self-test" in sys.argv:
        from .selftest import run

        index = sys.argv.index("--self-test")
        path = Path(sys.argv[index + 1]) if len(sys.argv) > index + 1 else None
        return run(path)
    app = QApplication(sys.argv)
    app.setApplicationName("Image Mody")
    app.setOrganizationName("Image Mody")
    set_language(QSettings("Image Mody", "Image Mody").value("language", "ko", type=str))
    configure_theme(app)
    app.styleHints().colorSchemeChanged.connect(lambda _: configure_theme(app))
    window = MainWindow()
    window.show()
    paths = [Path(arg) for arg in sys.argv[1:] if not arg.startswith("-")]
    if paths:
        window.add_paths(paths)
    exit_code = app.exec()
    # Destroy widgets while QApplication is still alive. Python signal closures
    # can otherwise defer widget destruction until after Qt has shut down.
    window.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
