"""Smoke check for frozen applications; verifies that native codecs were bundled."""

from __future__ import annotations

import tempfile
import time
from pathlib import Path
from unittest.mock import patch

import pikepdf
from PIL import Image

from . import __version__
from .imaging import compress_image, probe
from .models import Settings
from .pdf import merge_pdf, render_preview


def run(report_path: Path | None = None) -> int:
    results = {"version": __version__}
    if report_path:
        report_path.parent.mkdir(parents=True, exist_ok=True)

    def write_results():
        text = "\n".join(f"{key}: {value}" for key, value in results.items()) + "\n"
        if report_path:
            report_path.write_text(text, encoding="utf-8")

    def record(stage: str, status: str = "ok"):
        results[stage] = status
        write_results()

    record("status", "running")
    try:
        with tempfile.TemporaryDirectory(prefix="image-mody-check-") as directory:
            root = Path(directory)
            source = Image.new("RGB", (120, 80), (36, 118, 100))
            for fmt, extension in (
                ("PNG", "png"),
                ("JPEG", "jpg"),
                ("HEIF", "heic"),
                ("TIFF", "tif"),
                ("BMP", "bmp"),
                ("AVIF", "avif"),
                ("WEBP", "webp"),
            ):
                path = root / f"input.{extension}"
                if fmt == "HEIF":
                    path.write_bytes(
                        (Path(__file__).with_name("assets") / "selftest.heic").read_bytes()
                    )
                else:
                    source.save(path, format=fmt)
                result = compress_image(
                    probe(path), Settings(mode="original", output_format="jpeg")
                )
                if not result.data.startswith(b"\xff\xd8"):
                    raise RuntimeError(f"{fmt}: invalid JPEG output")
                record(fmt)
            asset = probe(root / "input.png")
            for fmt in ("png", "tiff", "avif", "webp"):
                compress_image(asset, Settings(mode="original", output_format=fmt))
                record(f"encode_{fmt}")
            pdf = merge_pdf([asset, asset], Settings())
            if pdf.pages != 2 or not render_preview(pdf.data).startswith(b"\x89PNG"):
                raise RuntimeError("PDF merge/render failed")
            record("PDF")
        from PySide6.QtCore import QCoreApplication, QEvent
        from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

        from .app import MainWindow, configure_theme
        from .editor import EditorDialog

        app = QApplication.instance() or QApplication([])
        configure_theme(app)
        window = MainWindow()
        window.show()
        app.processEvents()
        with tempfile.TemporaryDirectory(prefix="image-mody-gui-check-") as directory:
            root = Path(directory)
            path = root / "input.png"
            Image.effect_noise((600, 400), 30).convert("RGB").save(path, dpi=(300, 300))

            def wait_for(condition):
                deadline = time.monotonic() + 60
                while not condition() and time.monotonic() < deadline:
                    app.processEvents()
                    time.sleep(0.01)
                if not condition():
                    raise RuntimeError("GUI worker did not complete")
                app.processEvents()

            window.add_paths([path])
            wait_for(lambda: not window.loaders)
            if window.estimator is not None:
                raise RuntimeError("Loading unexpectedly started trial compression")
            wait_for(lambda: not window.before.source.isNull())
            record("GUI_preview_process")
            asset = window.assets[0]
            from .paper import PT_PER_MM
            from .print_color import DEFAULT_CMYK
            from .print_dialog import PrintDialog

            window.navigation[2].click()
            layout = PrintDialog(asset, parent=window, preview=window.preview_cache.get(asset))
            layout.preset.setCurrentText("A0")
            layout.color.setCurrentIndex(layout.color.findData("cmyk"))
            layout.show()
            layout.apply_button.click()
            if layout.layout_result is None:
                raise RuntimeError("Applying the print layout failed")
            window._apply_print_layout(asset, layout.layout_result)
            layout.deleteLater()
            wait_for(lambda: window._active_result() is not None)
            if window.after.source.isNull() or window.after.source.width() >= window.after.source.height():
                raise RuntimeError("The workspace did not show the applied portrait PDF")
            window.view_buttons[2].click()
            if not window.before.isVisible() or not window.after.isVisible():
                raise RuntimeError("Original and applied result could not be compared")
            record("GUI_applied_preview")
            window.navigation[0].click()
            window.mode.setCurrentIndex(window.mode.findData("dpi"))
            window.dpi.setValue(12)
            print_output = root / "print"
            print_output.mkdir()
            printed = print_output / "input_small.pdf"
            with patch.object(QFileDialog, "getSaveFileName", return_value=(str(printed), "")):
                window.apply_button.click()
                window._export()
            wait_for(lambda: window.exporter is None)
            with pikepdf.open(printed) as pdf:
                page = pdf.pages[0]
                ink = page.Resources.XObject.Im0.ColorSpace[1]
                if abs(float(page.MediaBox[2]) / PT_PER_MM - 841) > 0.00001:
                    raise RuntimeError("Compression changed the A0 layout")
                if int(ink.N) != 4 or ink.read_bytes() != DEFAULT_CMYK.read_bytes():
                    raise RuntimeError("Compression changed the CMYK profile")
            window.history_list.setCurrentRow(0)
            if (
                window.selected_asset() != asset
                or window.selected_asset().print_layout is not None
                or window.selected_asset().compression is not None
            ):
                raise RuntimeError("Restoring the original work state failed")
            record("GUI_print_layout")
            record("GUI_history_restore")
            editor = EditorDialog(asset, window, preview_data=window.preview_cache.get(asset))
            editor.show()
            wait_for(lambda: editor.source is not None)
            editor._mosaic(((0.2, 0.2), (0.6, 0.2), (0.6, 0.6), (0.2, 0.6)))
            editor.ratios["4:5"][0].setChecked(True)
            editor._rotate(1)
            editor.angle.setValue(8.5)
            editor.width.setValue(240)
            editor.undo()
            editor.redo()
            editor.accept()
            wait_for(lambda: editor.worker is None)
            if (
                editor.result() != 1
                or not editor.edits.mosaics
                or not editor.edits.crop_box
                or editor.edits.width != 240
            ):
                raise RuntimeError("Image editor apply/undo/redo failed")
            window._apply_edits(asset, editor.edits)
            editor.deleteLater()
            record("GUI_editor")
            window.mode.setCurrentIndex(window.mode.findData("size"))
            window.format.setCurrentIndex(window.format.findData("jpeg"))
            window.max_mib.setValue(0.008)
            window._start_estimate()
            wait_for(lambda: window.estimator is None)
            if "목표 용량 충족" not in window.estimate_detail.text():
                raise RuntimeError(f"Byte budget trial failed: {window.estimate_detail.text()}")
            record("GUI_size_process")
            output = root / "output"
            output.mkdir()
            chosen = output / "Named output.jpg"
            with patch.object(QFileDialog, "getSaveFileName", return_value=(str(chosen), "")):
                window.apply_button.click()
                window._export()
            wait_for(lambda: window.exporter is None)
            outputs = list((root / "output").glob("*.jpg"))
            if outputs != [chosen] or chosen.stat().st_size > 8000:
                raise RuntimeError("GUI export failed its byte budget")
            if len(list((root / "output").iterdir())) != 1:
                raise RuntimeError("Export produced an unexpected sidecar file")
            record("GUI_export_process")
            wait_for(lambda: window.previewer is None and window.sampler is None)
            before = window.selected_asset()
            menus = window.menuBar()
            menu_actions = menus.actions()
            window._rebuild_language("en")
            if window.navigation[0].text() != "Compress Files" or window.selected_asset() != before:
                raise RuntimeError("Switching to English did not preserve the active file")
            if window.menuBar() != menus or [action.text() for action in menu_actions] != ["File", "Help"]:
                raise RuntimeError("The File and Help menus disappeared during the language switch")
            window._rebuild_language("ko")
            if window.navigation[0].text() != "파일 압축":
                raise RuntimeError("Switching back to Korean failed")
            record("GUI_language_switch")
            with patch.object(QMessageBox, "exec", return_value=QMessageBox.StandardButton.Ok):
                window.new_job.click()
            if window.assets or window.history_list.count() or window.export_button.isEnabled():
                raise RuntimeError("Starting a new job did not reset the workspace")
            record("GUI_new_job")
        window.close()
        window.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        app.processEvents()
        record("GUI")
        results["status"] = "passed"
        status = 0
    except Exception as exc:
        results["status"], results["error"] = "failed", str(exc)
        status = 1
    write_results()
    return status
