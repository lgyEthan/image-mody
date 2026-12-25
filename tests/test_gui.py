from __future__ import annotations

import os
import time

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication, QEvent, QPoint, Qt, QTimer  # noqa: E402
from PySide6.QtGui import QColor, QPalette  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QFileDialog, QScrollArea  # noqa: E402

from image_mody.app import MainWindow, configure_theme  # noqa: E402
from image_mody.imaging import probe  # noqa: E402


def spin(app, condition, timeout=30):
    end = time.monotonic() + timeout
    while not condition() and time.monotonic() < end:
        app.processEvents()
        time.sleep(0.01)
    assert condition(), "GUI worker timed out"
    app.processEvents()


@pytest.fixture(scope="module")
def app():
    application = QApplication.instance() or QApplication([])
    configure_theme(application)
    yield application
    application.closeAllWindows()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    application.processEvents()


def test_gui_estimate_latest_settings_and_export(png, tmp_path, app, monkeypatch):
    window = MainWindow()
    try:
        window._asset_loaded(probe(png))
        window.mode.setCurrentIndex(window.mode.findData("dpi"))
        window.format.setCurrentIndex(window.format.findData("jpeg"))
        for value in (250, 200, 180, 150):
            window.dpi.setValue(value)
        window._start_estimate()
        spin(app, lambda: window.estimator is None)
        assert "시험 압축:" in window.estimate_detail.text(), window.estimate_detail.text()
        assert "150 DPI" in window.metric_label.text()
        cached_bytes = window.trial_cache.path.read_bytes()
        output = tmp_path / "exports"
        output.mkdir()
        monkeypatch.setattr(
            QFileDialog, "getSaveFileName", lambda *_: (str(output / "Custom name.jpg"), "")
        )
        window.apply_button.click()
        window._export()
        spin(app, lambda: window.exporter is None)
        assert (output / "Custom name.jpg").read_bytes() == cached_bytes
        assert not list((tmp_path / "exports").glob("*.json"))
        assert "1개 저장" in window.status.text()
    finally:
        if window.estimator:
            window.estimator.cancel.set()
        if window.previewer:
            window.previewer.cancel.set()
        window.debounce.stop()
        spin(app, lambda: window.estimator is None and window.previewer is None)
        window.close()
        window.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def test_gui_clearing_selection_ignores_stale_estimate(png, app):
    window = MainWindow()
    try:
        window._asset_loaded(probe(png))
        window._start_estimate()
        window._clear()
        spin(app, lambda: window.estimator is None and window.previewer is None)
        assert window.assets == []
        assert window.metric_label.text() == "—"
        assert not window.export_button.isEnabled()
    finally:
        window.close()
        window.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def dispose(window, app):
    window.close()
    spin(
        app,
        lambda: (
            all(
                w is None
                for w in (window.estimator, window.previewer, window.sampler, window.exporter)
            )
            and not window.loaders
        ),
    )
    window.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def test_editor_drag_rotate_resize_undo_and_cancel(png, app):
    from image_mody.editor import EditorDialog
    from image_mody.edits import ImageEdits
    from image_mody.imaging import preview_source

    asset = probe(png)
    before = png.read_bytes()
    dialog = EditorDialog(asset, preview_data=preview_source(asset)[0])
    try:
        dialog.show()
        app.processEvents()
        assert dialog.crop.isChecked()
        assert dialog.apply_button.isEnabled()
        assert dialog.windowFlags() & Qt.WindowType.WindowCloseButtonHint
        assert not dialog.windowFlags() & Qt.WindowType.FramelessWindowHint
        # macOS accessibility toggles checkable buttons without a clicked signal.
        dialog.tools[2].setChecked(True)
        assert dialog.panels.currentIndex() == 2
        assert sum(button.isChecked() for button in dialog.tools) == 1
        dialog.tools[0].setChecked(True)
        assert dialog.panels.currentIndex() == 0
        box = dialog.canvas.image_rect()
        start = QPoint(round(box.left() + box.width() * 0.2), round(box.top() + box.height() * 0.2))
        end = QPoint(round(box.left() + box.width() * 0.6), round(box.top() + box.height() * 0.6))
        QTest.mousePress(dialog.canvas, Qt.MouseButton.LeftButton, pos=start)
        QTest.mouseMove(dialog.canvas, end)
        QTest.mouseRelease(dialog.canvas, Qt.MouseButton.LeftButton, pos=end)
        assert len(dialog.edits.mosaics) == 1
        QTest.mouseClick(dialog.tools[2], Qt.MouseButton.LeftButton)
        QTest.mouseClick(dialog.right, Qt.MouseButton.LeftButton)
        assert dialog.edits.turns == 3
        assert (dialog.width.value(), dialog.height.value()) == (480, 720)
        dialog.angle.setValue(12.5)
        assert dialog.edits.angle == 12.5
        dialog.undo()
        assert dialog.edits.angle == 0
        dialog.redo()
        assert dialog.edits.angle == 12.5
        QTest.mouseClick(dialog.tools[1], Qt.MouseButton.LeftButton)
        dialog.width.setValue(200)
        assert dialog.edits.width == 200
        assert dialog.edits.height == dialog.height.value()
        dialog._render()
        assert not dialog.canvas.pixmap.isNull() and dialog.apply_button.isEnabled()
        dialog.reject()
        assert dialog.result() == 0
        assert asset.edits == ImageEdits()
        assert png.read_bytes() == before
        assert dialog.source is None
    finally:
        dialog.close()
        dialog.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def test_editor_settings_ignore_wheel_and_apply_updates_only_selected_file(png, tmp_path, app):
    from image_mody.editor import EditorDialog
    from image_mody.imaging import preview_source

    second = tmp_path / "second.png"
    second.write_bytes(png.read_bytes())
    window = MainWindow()
    dialog = EditorDialog(probe(png), preview_data=preview_source(probe(png))[0])
    try:
        window._asset_loaded(probe(png))
        window._asset_loaded(probe(second))
        window.navigation[1].setChecked(True)
        assert window.operation.currentIndex() == 1
        window.navigation[0].setChecked(True)
        assert window.operation.currentIndex() == 0
        assert sum(button.isChecked() for button in window.navigation) == 1
        window.table.selectRow(0)
        dialog.show()
        for index, widgets in (
            (0, (dialog.strength,)),
            (1, (dialog.width, dialog.height)),
            (2, (dialog.angle, dialog.angle_slider)),
        ):
            dialog._tool(index)
            app.processEvents()
            for widget in widgets:
                value = widget.value()
                position = widget.mapTo(dialog, widget.rect().center())
                QTest.wheelEvent(dialog.windowHandle(), position, QPoint(0, -120))
                assert widget.value() == value
        dialog._tool(1)
        dialog.width.setValue(360)
        dialog.accept()
        assert dialog.result() == 1
        window._apply_edits(window.assets[0], dialog.edits)
        assert window.assets[0].pixel_size == (360, 240)
        assert not window.assets[1].edits.active
        assert window.before_title.text() == "원본"
        assert window.after_title.text() == "적용된 결과"
        assert window.table.item(0, 5).text() == "편집됨"
        assert not window.settings().strip_metadata
        window.strip_metadata.setChecked(True)
        assert window.settings().strip_metadata
        assert window.trial_cache is None
    finally:
        dialog.close()
        dialog.deleteLater()
        dispose(window, app)


def test_editor_can_close_while_preview_process_is_starting(png, app):
    from image_mody.editor import EditorDialog

    dialog = EditorDialog(probe(png))
    dialog.show()
    dialog.reject()
    spin(app, lambda: dialog.worker is None)
    assert not dialog.isVisible()
    dialog.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def test_crop_drag_handles_move_ratio_undo_and_reopen(png, app):
    from dataclasses import replace

    from image_mody.editor import EditorDialog
    from image_mody.editor_canvas import CROP, SIZE
    from image_mody.edits import edited_size
    from image_mody.imaging import preview_source

    asset = probe(png)
    before = png.read_bytes()
    preview = preview_source(asset)[0]
    dialog = EditorDialog(asset, preview_data=preview)

    def drag(start, end):
        QTest.mousePress(dialog.canvas, Qt.MouseButton.LeftButton, pos=start)
        QTest.mouseMove(dialog.canvas, end)
        QTest.mouseRelease(dialog.canvas, Qt.MouseButton.LeftButton, pos=end)

    try:
        dialog.show()
        app.processEvents()
        assert dialog.canvas.tool == CROP
        assert dialog.ratios["자유"][0].isChecked()
        image = dialog.canvas.image_rect()
        start = QPoint(
            round(image.left() + image.width() * 0.2), round(image.top() + image.height() * 0.2)
        )
        end = QPoint(
            round(image.left() + image.width() * 0.7), round(image.top() + image.height() * 0.8)
        )
        drag(start, end)
        first = dialog.edits
        assert first.crop_box == pytest.approx((0.2, 0.2, 0.7, 0.8), abs=0.003)
        # Selecting a crop never crops away the context needed to expand it again.
        dialog._render()
        assert dialog.canvas.pixmap.width() / dialog.canvas.pixmap.height() == pytest.approx(1.5)
        selection = dialog.canvas.selection_rect()
        drag(
            selection.bottomRight().toPoint(), (selection.bottomRight() + QPoint(35, 20)).toPoint()
        )
        resized = dialog.edits
        assert resized.crop_box[2] > first.crop_box[2]
        assert resized.crop_box[3] > first.crop_box[3]
        selection = dialog.canvas.selection_rect()
        drag(selection.center().toPoint(), (selection.center() + QPoint(25, -15)).toPoint())
        moved = dialog.edits
        assert edited_size((720, 480), moved) == edited_size((720, 480), resized)
        assert moved.crop_box[0] > resized.crop_box[0]
        dialog.undo()
        assert dialog.edits == resized
        dialog.redo()
        assert dialog.edits == moved
        for label, ratio in (("1:1", (1, 1)), ("4:5", (4, 5))):
            # Also covers native accessibility activation without clicked().
            dialog.ratios[label][0].setChecked(True)
            assert dialog.edits.crop_ratio == ratio
            assert sum(button.isChecked() for button, _ in dialog.ratios.values()) == 1
            w, h = edited_size((720, 480), dialog.edits)
            assert w * ratio[1] == h * ratio[0]
            selection = dialog.canvas.selection_rect()
            drag(
                selection.bottomRight().toPoint(),
                (selection.bottomRight() - QPoint(50, 50)).toPoint(),
            )
            w, h = edited_size((720, 480), dialog.edits)
            assert w * ratio[1] == h * ratio[0]
        after = dialog.edits
        dialog._tool(SIZE)
        assert dialog.canvas.pixmap.width() * 5 == dialog.canvas.pixmap.height() * 4
        dialog._tool(CROP)
        assert dialog.canvas.pixmap.width() / dialog.canvas.pixmap.height() == pytest.approx(1.5)
        dialog.accept()
        assert dialog.result() == 1 and dialog.edits == after
        assert png.read_bytes() == before
        assert not asset.edits.active
    finally:
        dialog.close()
        dialog.deleteLater()
    reopened = EditorDialog(replace(asset, edits=after), preview_data=preview)
    try:
        reopened.show()
        app.processEvents()
        assert reopened.edits == after
        assert reopened.canvas.pixmap.width() / reopened.canvas.pixmap.height() == pytest.approx(
            1.5
        )
        QTest.mouseClick(reopened.clear_crop, Qt.MouseButton.LeftButton)
        assert reopened.edits.crop_box is None and reopened.edits.crop_ratio is None
        assert edited_size((720, 480), reopened.edits) == (720, 480)
        reopened.undo()
        assert reopened.edits == after
        reopened.reject()
        assert reopened.result() == 0
    finally:
        reopened.close()
        reopened.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def test_crop_rotation_preserves_selected_content_and_ratio(png, app):
    from PIL import Image

    from image_mody.editor import EditorDialog
    from image_mody.edits import apply_edits
    from image_mody.imaging import preview_source

    asset = probe(png)
    dialog = EditorDialog(asset, preview_data=preview_source(asset)[0])
    try:
        dialog._set_crop_ratio((4, 5))
        dialog._set_crop_box((0.2, 0.1, 0.6, 0.85))
        before = dialog.edits
        dialog._rotate(1)
        assert dialog.edits.crop_ratio == (5, 4)
        with (
            Image.open(png) as source,
            apply_edits(source, before) as first,
            apply_edits(source, dialog.edits) as rotated,
        ):
            with first.transpose(Image.Transpose.ROTATE_90) as expected:
                assert rotated.size == expected.size
                assert rotated.tobytes() == expected.tobytes()
        dialog._rotate(-1)
        assert dialog.edits.crop_box == pytest.approx(before.crop_box)
        assert dialog.edits.crop_ratio == (4, 5)
    finally:
        dialog.close()
        dialog.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def test_crop_drag_cancel_keyboard_and_wheel(png, app):
    from image_mody.editor import EditorDialog
    from image_mody.imaging import preview_source

    asset = probe(png)
    dialog = EditorDialog(asset, preview_data=preview_source(asset)[0])
    try:
        dialog.show()
        app.processEvents()
        dialog._set_crop_box((0.2, 0.2, 0.8, 0.8))
        before = dialog.edits
        canvas = dialog.canvas
        start = canvas.selection_rect().center().toPoint()
        QTest.mousePress(canvas, Qt.MouseButton.LeftButton, pos=start)
        QTest.mouseMove(canvas, start + QPoint(40, 0))
        QTest.keyClick(canvas, Qt.Key.Key_Escape)
        QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=start + QPoint(40, 0))
        assert dialog.isVisible() and dialog.edits == before
        assert canvas.crop_box == before.crop_box
        QTest.keyClick(canvas, Qt.Key.Key_Right)
        assert dialog.edits.crop_box[0] == pytest.approx(before.crop_box[0] + 1 / 720)
        dialog.ratios["4:5"][0].setChecked(True)
        before = dialog.edits
        button = dialog.ratios["1:1"][0]
        QTest.wheelEvent(
            dialog.windowHandle(), button.mapTo(dialog, button.rect().center()), QPoint(0, -120)
        )
        assert dialog.edits == before
    finally:
        dialog.close()
        dialog.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


@pytest.mark.parametrize("handle", ["nw", "n", "ne", "e", "se", "s", "sw", "w"])
def test_crop_all_handles_keep_ratio_and_stay_inside_image(png, app, handle):
    from image_mody.editor import EditorDialog
    from image_mody.edits import edited_size
    from image_mody.imaging import preview_source

    asset = probe(png)
    dialog = EditorDialog(asset, preview_data=preview_source(asset)[0])
    try:
        dialog.show()
        app.processEvents()
        dialog._set_crop_ratio((4, 5))
        dialog._set_crop_box((0.3, 0.3, 0.6, 0.8))
        selection = dialog.canvas.selection_rect()
        image = dialog.canvas.image_rect()
        x = (
            selection.left()
            if "w" in handle
            else selection.right()
            if "e" in handle
            else selection.center().x()
        )
        y = (
            selection.top()
            if "n" in handle
            else selection.bottom()
            if "s" in handle
            else selection.center().y()
        )
        start = QPoint(round(x), round(y))
        end = QPoint(
            round(
                image.left() - 80 if "w" in handle else image.right() + 80 if "e" in handle else x
            ),
            round(
                image.top() - 80 if "n" in handle else image.bottom() + 80 if "s" in handle else y
            ),
        )
        QTest.mousePress(dialog.canvas, Qt.MouseButton.LeftButton, pos=start)
        assert dialog.canvas.drag[0] == handle
        QTest.mouseMove(dialog.canvas, end)
        QTest.mouseRelease(dialog.canvas, Qt.MouseButton.LeftButton, pos=end)
        x0, y0, x1, y1 = dialog.edits.crop_box
        assert 0 <= x0 < x1 <= 1 and 0 <= y0 < y1 <= 1
        width, height = edited_size((720, 480), dialog.edits)
        assert width * 5 == height * 4
    finally:
        dialog.close()
        dialog.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def test_original_crop_ratio_survives_straightening_without_progressive_shrinking(png, app):
    from image_mody.editor import EditorDialog
    from image_mody.edits import edited_size
    from image_mody.imaging import preview_source

    asset = probe(png)
    dialog = EditorDialog(asset, preview_data=preview_source(asset)[0])
    try:
        dialog.ratios["원본"][0].setChecked(True)
        assert dialog.edits.crop_box == (0, 0, 1, 1)
        for angle in (0, 5, 10, 20, 10, 5, 0):
            dialog._angle(angle)
            width, height = edited_size((720, 480), dialog.edits)
            assert width * 2 == height * 3
        assert edited_size((720, 480), dialog.edits) == (720, 480)
    finally:
        dialog.close()
        dialog.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def test_native_window_controls_and_simple_default_settings(app, png):
    window = MainWindow()
    try:
        window._asset_loaded(probe(png))
        window.show()
        app.processEvents()
        flags = window.windowFlags()
        for flag in (
            Qt.WindowType.WindowTitleHint,
            Qt.WindowType.WindowCloseButtonHint,
            Qt.WindowType.WindowMinimizeButtonHint,
            Qt.WindowType.WindowMaximizeButtonHint,
        ):
            assert flags & flag
        assert not flags & Qt.WindowType.FramelessWindowHint
        assert window.advanced_panel.isHidden()
        assert window.artwork.parent() == window.advanced_panel
        assert window.format.isVisible()
        assert window.quality_preset_panel.isVisible()
        assert window.quality_buttons["medium"].isChecked()
        assert not window.dpi.isVisible()
        settings = window.settings()
        assert (settings.mode, settings.max_edge, settings.quality) == ("quality", 2048, 82)
        assert settings.output_format == "auto" and settings.jpeg_engine == "jpegli"
        QTest.mouseClick(window.advanced_toggle, Qt.MouseButton.LeftButton)
        assert window.max_edge.isVisible() and window.quality.isVisible()
        QTest.mouseClick(window.advanced_toggle, Qt.MouseButton.LeftButton)
        assert not window.quality.isVisible()
        assert window.settings() == settings
        assert window.measure_button.text() == "시험 압축"
    finally:
        dispose(window, app)


@pytest.mark.parametrize("focused", [False, True])
@pytest.mark.parametrize("trackpad", [False, True])
def test_settings_wheel_scrolls_sidebar_without_changing_values(app, png, focused, trackpad):
    window = MainWindow()
    try:
        window._asset_loaded(probe(png))
        window.resize(1040, 700)
        window.advanced_toggle.setChecked(True)
        window.show()
        app.processEvents()
        scroll = window.settings_card.findChild(QScrollArea)
        bar = scroll.verticalScrollBar()
        for mode in ("dpi", "size"):
            window.mode.setCurrentIndex(window.mode.findData(mode))
            app.processEvents()
            assert bar.maximum() > 0
            for widget in (
                window.mode,
                window.preset,
                window.dpi if mode == "dpi" else window.max_mib,
                window.format,
                window.print_width,
                window.reference,
                window.quality if mode == "dpi" else window.min_quality,
                window.jpeg_engine,
            ):
                scroll.ensureWidgetVisible(widget)
                (widget if focused else window.add_files).setFocus()
                app.processEvents()
                before, revision, position = window.settings(), window.revision, bar.value()
                direction = 1 if position else -1
                QTest.wheelEvent(
                    window.windowHandle(),
                    widget.mapTo(window, widget.rect().center()),
                    QPoint(0, direction * 120),
                    QPoint(0, direction * 40) if trackpad else QPoint(),
                    phase=Qt.ScrollPhase.ScrollUpdate if trackpad else Qt.ScrollPhase.NoScrollPhase,
                )
                app.processEvents()
                assert window.settings() == before
                assert window.revision == revision
                assert bar.value() != position
    finally:
        dispose(window, app)


def test_settings_still_accept_keyboard_and_explicit_menu_selection(app, png):
    window = MainWindow()
    try:
        window._asset_loaded(probe(png))
        window.mode.setCurrentIndex(window.mode.findData("dpi"))
        window.show()
        app.processEvents()
        window.dpi.setFocus()
        QTest.keyClick(window.dpi, Qt.Key.Key_Up)
        assert window.dpi.value() == 151
        window.preset.setFocus()
        QTest.keyClick(window.preset, Qt.Key.Key_Up)
        assert window.preset.currentText() == "도표 · 인쇄"
        assert window.dpi.value() == 600
        QTest.mouseClick(window.preset, Qt.MouseButton.LeftButton)
        view = window.preset.view()
        assert view.isVisible()
        # Qt briefly suppresses releases after opening a combo popup.
        QTest.qWait(app.doubleClickInterval() + 20)
        index = window.preset.model().index(2, 0)
        QTest.mouseMove(view.viewport(), view.visualRect(index).center())
        QTest.mouseClick(
            view.viewport(),
            Qt.MouseButton.LeftButton,
            pos=view.visualRect(index).center(),
            delay=20,
        )
        app.processEvents()
        assert window.preset.currentText() == "균형"
        assert window.dpi.value() == 150
    finally:
        dispose(window, app)


def test_loading_and_settings_never_automatically_trial_encode(png, tmp_path, app, monkeypatch):
    from image_mody import app as app_module

    def no_estimate(*args, **kwargs):
        raise AssertionError("Adding/selecting files must not perform full trial compression")

    monkeypatch.setattr(app_module, "Estimator", no_estimate)
    paths = []
    for index in range(100):
        path = tmp_path / f"batch-{index:03d}.png"
        os.link(png, path)
        paths.append(path)
    window = MainWindow()
    try:
        window.add_paths(paths)
        spin(app, lambda: not window.loaders)
        assert len(window.assets) == 100
        assert window.total_bytes == 100 * png.stat().st_size
        window.mode.setCurrentIndex(window.mode.findData("size"))
        window.max_mib.setValue(0.02)
        window.preset.setCurrentIndex(2)
        spin(app, lambda: window.previewer is None and not window.debounce.isActive())
        assert not window.before.source.isNull(), window.before.toolTip() or window.before.text()
        assert window.estimator is None
        assert "약" in window.metric_label.text()
        assert "빠른 추정" in window.estimate_detail.text()
    finally:
        dispose(window, app)


def test_size_mode_hides_dpi_and_exports_under_cap_with_publication_preset(
    png, tmp_path, app, monkeypatch
):
    window = MainWindow()
    try:
        window.preset.setCurrentIndex(0)
        window._asset_loaded(probe(png))
        window.mode.setCurrentIndex(window.mode.findData("size"))
        window.format.setCurrentIndex(window.format.findData("jpeg"))
        window.max_mib.setValue(0.005)
        assert window.dpi.isHidden()
        assert not window.max_mib.isHidden()
        assert window.settings().target_dpi == 300
        output = tmp_path / "size-output"
        output.mkdir()
        monkeypatch.setattr(
            QFileDialog, "getSaveFileName", lambda *_: (str(output / "Sized.jpg"), "")
        )
        window.apply_button.click()
        window._export()
        spin(app, lambda: window.exporter is None)
        outputs = list((tmp_path / "size-output").glob("*.jpg"))
        assert len(outputs) == 1
        assert outputs[0].stat().st_size <= round(0.005 * 1024 * 1024)
        assert probe(outputs[0]).dpi_x < 300
        assert "0개 오류" in window.status.text()
        window.mode.setCurrentIndex(window.mode.findData("dpi"))
        assert not window.dpi.isHidden()
        assert window.max_mib.isHidden()
    finally:
        dispose(window, app)


def test_native_compression_keeps_gui_event_loop_responsive(png, app):
    window = MainWindow()
    ticks = []
    timer = QTimer()
    timer.setInterval(10)
    timer.timeout.connect(lambda: ticks.append(time.monotonic()))
    try:
        window._asset_loaded(probe(png))
        window.format.setCurrentIndex(window.format.findData("avif"))
        timer.start()
        window._start_estimate()
        spin(app, lambda: window.estimator is None)
        assert len(ticks) >= 3
        assert max(b - a for a, b in zip(ticks, ticks[1:], strict=False)) < 1.0
    finally:
        timer.stop()
        dispose(window, app)


def test_cancelled_preview_restarts_for_same_selected_file(png, app):
    window = MainWindow()
    try:
        window._asset_loaded(probe(png))
        window._start_preview()
        window.previewer.cancel.set()
        spin(app, lambda: not window.before.source.isNull())
        assert window.preview_asset == window.assets[0]
    finally:
        dispose(window, app)


def crash_export(connection, kind, assets, settings, cancel, **options):
    connection.send(("progress", 0, len(assets), assets[0].path.name))
    os._exit(73)


def crash_after_completion(connection, kind, assets, settings, cancel, **options):
    connection.send(("completed", [], [], False))
    connection.send(("done",))
    os._exit(73)


@pytest.mark.parametrize("job", [crash_export, crash_after_completion])
def test_crashed_export_reports_failure_and_restores_controls(png, tmp_path, app, monkeypatch, job):
    from image_mody import workers

    monkeypatch.setattr(workers, "run_job", job)
    window = MainWindow()
    try:
        window._asset_loaded(probe(png))
        monkeypatch.setattr(
            QFileDialog, "getSaveFileName", lambda *_: (str(tmp_path / "failed.png"), "")
        )
        window.apply_button.click()
        window._export()
        spin(app, lambda: window.exporter is None)
        assert "저장 실패" in window.status.text()
        assert "0개 저장" in window.status.text()
        assert "1개 오류" in window.status.text()
        assert "처리 중" not in window.status.text()
        assert window.export_button.isEnabled()
        assert not window.cancel_button.isEnabled()
        assert "오류:" in window.log.toPlainText()
    finally:
        dispose(window, app)


def test_export_cancelled_before_start_emits_completion(png, tmp_path, app):
    from image_mody.models import Settings
    from image_mody.workers import Exporter

    worker = Exporter([probe(png)], Settings(), tmp_path / "exports", None)
    completed = []
    worker.completed.connect(lambda *values: completed.append(values))
    worker.cancel.set()
    worker.start()
    spin(app, lambda: not worker.isRunning())
    assert completed == [([], [], True)]
    assert not (tmp_path / "exports").exists()


def test_estimated_size_can_exceed_two_gibibytes(app):
    from image_mody.models import Encoded, Settings
    from image_mody.workers import Estimator

    worker = Estimator(1, [], Settings(), False)
    received = []
    worker.ready.connect(lambda *values: received.append(values))
    result = Encoded(b"", ".pdf")
    worker.message(("estimate", result, 3 * 1024**3, b""))
    assert received == [(1, result, 3 * 1024**3, b"")]


@pytest.mark.parametrize("dark_mode", [False, True])
def test_selection_contrast_on_dark_host_palette(app, dark_mode):
    dark = QPalette()
    dark.setColor(QPalette.ColorRole.Base, QColor("#111111"))
    dark.setColor(QPalette.ColorRole.Text, QColor("#ffffff"))
    dark.setColor(QPalette.ColorRole.HighlightedText, QColor("#111111"))
    app.setPalette(dark)
    configure_theme(app, dark=dark_mode)

    def luminance(color):
        channels = [color.redF(), color.greenF(), color.blueF()]
        values = [v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in channels]
        return sum(v * w for v, w in zip(values, (0.2126, 0.7152, 0.0722), strict=True))

    window = MainWindow()
    try:
        for widget in (
            window.table,
            window.mode.view(),
            window.dpi.lineEdit(),
            window.log,
        ):
            widget.ensurePolished()
            for group in (QPalette.ColorGroup.Active, QPalette.ColorGroup.Inactive):
                palette = widget.palette()
                fg = luminance(palette.color(group, QPalette.ColorRole.HighlightedText))
                bg = luminance(palette.color(group, QPalette.ColorRole.Highlight))
                assert (max(fg, bg) + 0.05) / (min(fg, bg) + 0.05) >= 4.5
    finally:
        dispose(window, app)


@pytest.mark.skipif(__import__("sys").platform != "darwin", reason="Cocoa accessibility adapter")
def test_file_accessibility_rows_survive_updates_and_removal(app):
    from PySide6.QtGui import QAccessible, QAccessibleActionInterface
    from PySide6.QtWidgets import QAbstractItemView, QTableWidgetItem

    from image_mody.file_table import FileTable

    table = FileTable(2, 2)
    table.setHorizontalHeaderLabels(["File", "Size"])
    table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    table.setItem(0, 0, QTableWidgetItem("first.png"))
    table.setItem(1, 0, QTableWidgetItem("second.jpg"))
    table.setItem(1, 1, QTableWidgetItem("1.98 MB"))
    table.show()
    app.processEvents()
    interface = QAccessible.queryAccessibleInterface(table)
    assert interface.role() == QAccessible.Role.List
    assert interface.interface_cast(QAccessible.InterfaceType.TableInterface) is None
    assert interface.childCount() == 2
    child = interface.child(1)
    assert child.role() == QAccessible.Role.ListItem
    assert child.parent() == interface
    assert "second.jpg" in child.text(QAccessible.Text.Name)
    assert "1.98 MB" in child.text(QAccessible.Text.Name)
    child.actionInterface().doAction(QAccessibleActionInterface.pressAction())
    assert table.currentRow() == 1
    assert child.state().selected
    assert child.rect().width() > 0
    table.removeRow(0)
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert interface.childCount() == 1
    assert interface.indexOfChild(child) == 0
    assert interface.child(0) == child
    table.item(0, 1).setText("2.00 MB")
    assert "2.00 MB" in child.text(QAccessible.Text.Name)
    table.setRowCount(0)
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert interface.childCount() == 0
    assert interface.child(0) is None
    table.insertRow(0)
    table.setItem(0, 0, QTableWidgetItem("new.pdf"))
    assert "new.pdf" in interface.child(0).text(QAccessible.Text.Name)
    table.close()
    table.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def test_print_canvas_drag_resize_linked_photo_dimensions_and_export(
    png, tmp_path, app, monkeypatch
):
    from image_mody.print_dialog import PrintDialog

    window = MainWindow()
    window._asset_loaded(probe(png))
    window.navigation[2].click()
    window.debounce.stop()
    assert window.print_button.isEnabled()
    dialog = PrintDialog(window.assets[0], parent=window, preview=png.read_bytes())
    try:
        dialog.show()
        app.processEvents()
        dialog.preset.setCurrentText("A0")
        assert dialog.paper.width_mm == 841
        sheet, frame = dialog.canvas.geometry_rects()
        start = frame.center().toPoint()
        QTest.mousePress(dialog.canvas, Qt.MouseButton.LeftButton, pos=start)
        QTest.mouseMove(dialog.canvas, start + QPoint(15, 10))
        QTest.mouseRelease(dialog.canvas, Qt.MouseButton.LeftButton, pos=start + QPoint(15, 10))
        assert dialog.paper.offset_x > 0 and dialog.paper.offset_y > 0
        dialog.fit.click()
        assert dialog.paper.offset_x == dialog.paper.offset_y == 0
        corner = dialog.canvas.geometry_rects()[1].topLeft().toPoint()
        QTest.mousePress(dialog.canvas, Qt.MouseButton.LeftButton, pos=corner)
        QTest.mouseMove(dialog.canvas, corner + QPoint(22, 12))
        QTest.mouseRelease(dialog.canvas, Qt.MouseButton.LeftButton, pos=corner + QPoint(22, 12))
        assert dialog.paper.zoom < 1
        dialog.format.setCurrentIndex(dialog.format.findData("photo"))
        dialog.width.setValue(150)
        assert dialog.height.value() == 100 and not dialog.canvas.isEnabled()
        dialog.apply_button.click()
        assert dialog.layout_result
        window._apply_print_layout(window.assets[0], dialog.layout_result)
        assert "150 × 100 mm" in window.history_list.currentItem().text()
        assert not list(tmp_path.glob("*_print.png"))
        monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_: ("", ""))
        window.export_button.click()
        assert window.exporter is None
        output = tmp_path / "Chosen image.png"
        monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_: (str(output), ""))
        window.export_button.click()
        spin(app, lambda: window.exporter is None)
        out = probe(output)
        assert out.width == 720 and out.width / out.dpi_x * 25.4 == pytest.approx(150, abs=0.035)
    finally:
        dialog.close()
        window.close()
        dialog.deleteLater()
        window.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def test_print_workflow_flows_into_compression_and_merge(png, tmp_path, app, monkeypatch):
    import pikepdf

    from image_mody.edits import ImageEdits
    from image_mody.paper import PT_PER_MM
    from image_mody.print_color import DEFAULT_CMYK
    from image_mody.print_dialog import PrintDialog

    original = png.read_bytes()
    window = MainWindow()
    dialog = None
    try:
        window._asset_loaded(probe(png))
        window._apply_edits(window.selected_asset(), ImageEdits(width=360, height=240))
        window.navigation[2].click()
        assert window.print_button.text() == "인쇄 용지 설정…"
        assert window.export_button.isEnabled()
        dialog = PrintDialog(window.selected_asset(), parent=window, preview=original)
        dialog.preset.setCurrentText("A0")
        dialog.color.setCurrentIndex(dialog.color.findData("cmyk"))
        assert dialog.color_panel.isHidden()
        dialog.apply_button.click()
        asset = window.selected_asset()
        window._apply_print_layout(asset, dialog.layout_result)
        assert window.export_button.isEnabled()
        assert not list(tmp_path.glob("*.pdf"))
        spin(app, lambda: window._active_result() is not None)
        assert not window.after.source.isNull()
        assert window.after_title.text() == "적용된 결과"
        assert window.after.source.height() > window.after.source.width()
        window.navigation[0].click()
        window.mode.setCurrentIndex(window.mode.findData("dpi"))
        window.dpi.setValue(8)
        window.apply_button.click()
        steps = [window.history_list.item(i).text() for i in range(window.history_list.count())]
        assert steps == [
            "원본", "사진 편집 · sample.png", "인쇄 용지 적용 · A0 · 841 × 1189 mm",
            "압축 적용 · 8 DPI",
        ]
        assert not list(tmp_path.glob("*.pdf"))
        spin(app, lambda: bool(window._active_result() and window._active_result().cache))
        preview_bytes = window._active_result().cache.path.read_bytes()
        monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_: ("", ""))
        window.export_button.click()
        assert window.exporter is None and not list(tmp_path.glob("*.pdf"))
        compressed = tmp_path / "A0 compressed.pdf"
        monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_: (str(compressed), ""))
        window.export_button.click()
        spin(app, lambda: window.exporter is None)
        assert compressed.read_bytes() == preview_bytes

        window.navigation[1].click()
        window.apply_button.click()
        merged = tmp_path / "Chosen merge.pdf"
        monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_: (str(merged), ""))
        window.export_button.click()
        spin(app, lambda: window.exporter is None)
        for output in (compressed, merged):
            with pikepdf.open(output) as pdf:
                page = pdf.pages[0]
                sizes = [float(v) / PT_PER_MM for v in page.MediaBox]
                assert sizes == pytest.approx([0, 0, 841, 1189])
                image = next(iter(page.Resources.XObject.values()))
                assert image.ColorSpace[1].read_bytes() == DEFAULT_CMYK.read_bytes()
                assert 0 < int(image.Width) < 360
        assert png.read_bytes() == original
        window.history_list.setCurrentRow(1)
        assert window.selected_asset().print_layout is None
        assert window.selected_asset().compression is None
        assert window.merge_settings is None
        assert window.selected_asset().edits.active
        window.history_list.setCurrentRow(3)
        assert window.selected_asset().print_layout.paper.width_mm == 841
        assert window.selected_asset().compression.target_dpi == 8
        window.history_list.setCurrentRow(1)
        window.navigation[0].click()
        window.dpi.setValue(12)
        window.apply_button.click()
        window._apply_print_layout(window.selected_asset(), dialog.layout_result)
        assert window.selected_asset().compression.target_dpi == 12
        assert window.selected_asset().print_layout.paper.width_mm == 841
        assert window.history_list.count() == 4
        window._start_new_job()
        assert not window.assets and not window.history_list.count()
        assert not window.export_button.isEnabled()
        assert window.preset.currentIndex() == 2 and window.operation.currentIndex() == 0
    finally:
        if dialog:
            dialog.deleteLater()
        dispose(window, app)


def test_applied_pdf_canvas_compares_pages_and_reset_can_be_cancelled(tmp_path, app):
    import pikepdf
    from PySide6.QtWidgets import QMessageBox

    from image_mody.models import PrintLayout, file_stamp
    from image_mody.paper import Paper

    path = tmp_path / "pages.pdf"
    with pikepdf.Pdf.new() as pdf:
        for ink in ("1 0 0", "0 0 1"):
            page = pdf.add_blank_page(page_size=(400, 250))
            page.Contents = pdf.make_stream(f"{ink} rg 0 0 400 250 re f".encode())
        pdf.save(path)

    window = MainWindow()
    try:
        window.show()
        window._asset_loaded(probe(path))
        assert window.queue_card.isHidden()
        window._apply_print_layout(
            window.selected_asset(), PrintLayout(Paper(148, 210), 300, "pdf", None, file_stamp(path))
        )
        spin(app, lambda: bool(window._active_result() and not window.before.source.isNull()))
        assert window.inspector.height() > window.workspace_splitter.height() / 2
        assert window.after.isVisible() and window.before_panel.isHidden()
        window.view_buttons[2].click()
        assert window.before.isVisible() and window.after.isVisible()
        assert window.before.source.width() > window.before.source.height()
        assert window.after.source.width() < window.after.source.height()
        window.next_page.click()
        spin(app, lambda: window.page_images is not None)
        assert window.page_label.text() == "2 / 2"
        for preview in (window.before, window.after):
            image = preview.source.toImage()
            assert image.pixelColor(image.width() // 2, image.height() // 2).blue() > 240

        def respond(button):
            dialog = app.activeModalWidget()
            assert isinstance(dialog, QMessageBox)
            assert dialog.defaultButton() == dialog.button(QMessageBox.StandardButton.Cancel)
            dialog.button(button).click()

        QTimer.singleShot(0, lambda: respond(QMessageBox.StandardButton.Cancel))
        window.new_job.click()
        assert window.selected_asset().print_layout and window.history_list.count() == 2
        QTimer.singleShot(0, lambda: respond(QMessageBox.StandardButton.Ok))
        window.new_job.click()
        assert not window.assets and window.stack.currentIndex() == 0
        assert window.preferences_button.isVisible()
    finally:
        dispose(window, app)


def test_language_switch_keeps_the_queue_and_uses_english_in_the_worker(
    png, tmp_path, app, monkeypatch
):
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QDialogButtonBox

    from image_mody import app as app_module
    from image_mody.controls import SettingComboBox
    from image_mody.edits import ImageEdits
    from image_mody.models import PrintLayout, file_stamp
    from image_mody.paper import Paper
    from image_mody.print_dialog import PrintDialog

    monkeypatch.setenv("IMAGE_MODY_LANGUAGE", "ko")
    preferences = tmp_path / "preferences.ini"
    settings = QSettings(str(preferences), QSettings.Format.IniFormat)
    monkeypatch.setattr(app_module, "QSettings", lambda *_: settings)
    window = MainWindow()
    dialog = None
    try:
        window._asset_loaded(probe(png))
        window._apply_edits(window.selected_asset(), ImageEdits(width=360, height=240))
        window._apply_print_layout(
            window.selected_asset(),
            PrintLayout(Paper(130, 180), 300, "pdf", None, file_stamp(png), "custom"),
        )
        window.dpi.setValue(96)
        window.advanced_toggle.setChecked(True)
        asset = window.selected_asset()
        previous = window.settings()

        original_bar = window.menuBar()
        original_actions = original_bar.actions()
        assert window.preferences_button.text() == "설정…"

        def choose_english():
            dialog = app.activeModalWidget()
            language = dialog.findChild(SettingComboBox)
            language.setCurrentIndex(language.findData("en"))
            buttons = dialog.findChild(QDialogButtonBox)
            buttons.button(QDialogButtonBox.StandardButton.Ok).click()

        QTimer.singleShot(0, choose_english)
        window.preferences_button.click()
        assert window.menuBar() == original_bar
        assert original_bar.actions() == original_actions
        assert [action.text() for action in original_actions] == ["File", "Help"]
        assert window.preferences_button.text() == "Settings…"
        assert settings.value("language") == "en"
        assert window.settings() == previous
        assert window.selected_asset() == asset
        assert window.advanced_toggle.isChecked()
        assert window.navigation[0].text() == "Compress Files"
        assert "Paper Size Applied · 130 × 180 mm" == window.history_list.currentItem().text()
        assert window.table.item(0, 2).text() == "360 × 240"

        dialog = PrintDialog(window.selected_asset(), parent=window, preview=png.read_bytes())
        assert dialog.preset.currentText() == "Custom"
        assert dialog.direction.itemText(0) == "Portrait"
        assert dialog.paper == asset.print_layout.paper
        assert dialog.apply_button.text() == "Apply"
        dialog.close()

        window._start_estimate()
        spin(app, lambda: window.estimator is None)
        assert "Trial compression:" in window.estimate_detail.text()
        assert "Text and vectors preserved" in window.estimate_detail.text()
        window._change_language("ko")
        assert [action.text() for action in original_actions] == ["파일", "도움말"]
        assert settings.value("language") == "ko"
        assert window.selected_asset() == asset
        assert window.navigation[0].text() == "파일 압축"
    finally:
        if dialog:
            dialog.deleteLater()
        dispose(window, app)


def test_multifile_batch_checks_all_and_exports_in_one_click(png, tmp_path, app, monkeypatch):
    files = []
    for name in ("a.png", "b.png", "c.png"):
        target = tmp_path / name
        target.write_bytes(png.read_bytes())
        files.append(target)
    window = MainWindow()
    try:
        window.show()
        for path in files:
            window._asset_loaded(probe(path))
        app.processEvents()
        assert window.queue_card.isVisible()
        assert window._checked_rows() == [0, 1, 2]
        assert window.export_button.isEnabled()
        assert window.export_button.text() == "3개 압축 저장…"
        assert "3/3개 대상" in window.total.text()
        # Selecting another row to preview must not uncheck the batch.
        window.table.selectRow(1)
        assert window._checked_rows() == [0, 1, 2]
        # Uncheck one item and switch to Low quality + WebP on the main sidebar.
        window.table.item(2, 0).setCheckState(Qt.CheckState.Unchecked)
        assert window._checked_rows() == [0, 1]
        assert window.export_button.text() == "2개 압축 저장…"
        window.quality_buttons["low"].click()
        window.format.setCurrentIndex(window.format.findData("webp"))
        assert window.settings().mode == "quality"
        assert window.settings().max_edge == 1280
        assert window.settings().quality == 72
        assert window.settings().output_format == "webp"

        # Cancelling the folder picker must not mutate applied state.
        monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_: "")
        window.export_button.click()
        assert window.exporter is None
        assert all(asset.compression is None for asset in window.assets)

        # Confirming the folder immediately exports all checked items with no rename popup.
        out_dir = tmp_path / "batch_out"
        out_dir.mkdir()
        monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_: str(out_dir))
        monkeypatch.setattr(
            window,
            "_batch_names",
            lambda *_: (_ for _ in ()).throw(AssertionError("Unexpected rename popup")),
        )
        window.export_button.click()
        spin(app, lambda: window.exporter is None)
        saved = sorted(p.name for p in out_dir.iterdir())
        assert saved == ["a_small.webp", "b_small.webp"]
        assert "2개 저장" in window.status.text()

        # Language switch preserves quality level, unchecked rows, and format.
        window._rebuild_language("en")
        assert window.quality_buttons["low"].text() == "Low"
        assert window.quality_buttons["low"].isChecked()
        assert window._checked_rows() == [0, 1]
        assert window.format.currentData() == "webp"
        window._rebuild_language("ko")
        assert window.quality_buttons["low"].text() == "저화질"
        assert window._checked_rows() == [0, 1]
    finally:
        dispose(window, app)
