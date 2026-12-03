from __future__ import annotations

from dataclasses import replace

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPalette, QPen, QPixmap
from PySide6.QtWidgets import QWidget

from .language import tr


class PrintCanvas(QWidget):
    changed = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(260, 280)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName(tr("인쇄 배치"))
        self.setToolTip(
            tr("사진을 드래그해 옮기거나 모서리로 크기를 조절하세요. 방향키로도 옮길 수 있습니다.")
        )
        self.setMouseTracking(True)
        self.paper = None
        self.source = (1, 1)
        self.picture = QPixmap()
        self.drag = None

    def geometry_rects(self):
        p = self.paper
        k = min((self.width() - 46) / p.width_mm, (self.height() - 46) / p.height_mm)
        sheet = QRectF(0, 0, p.width_mm * k, p.height_mm * k)
        sheet.moveCenter(QRectF(self.rect()).center())
        x, y, w, h = p.frame(*self.source)
        frame = QRectF(sheet.left() + x * k, sheet.top() + y * k, w * k, h * k)
        return sheet, frame

    def paintEvent(self, event):
        if not self.paper:
            return
        painter = QPainter(self)
        sheet, frame = self.geometry_rects()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(self.rect(), self.palette().color(QPalette.ColorRole.AlternateBase))
        painter.fillRect(sheet.translated(1.5, 2), QColor(0, 0, 0, 38))
        painter.fillRect(sheet, Qt.GlobalColor.white)
        painter.save()
        painter.setClipRect(sheet)
        if not self.picture.isNull():
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            painter.drawPixmap(frame, self.picture, QRectF(self.picture.rect()))
        painter.restore()
        painter.setPen(QPen(self.palette().color(QPalette.ColorRole.Mid), 1))
        painter.drawRect(sheet)
        edges = (
            (sheet.topLeft(), sheet.bottomLeft()),
            (sheet.topRight(), sheet.bottomRight()),
            (sheet.topLeft(), sheet.topRight()),
            (sheet.bottomLeft(), sheet.bottomRight()),
        )
        for (start, end), distance in zip(edges, self.paper.edges(*self.source), strict=True):
            if abs(distance) >= 0.000001:
                color = QColor("#9d5700" if distance > 0 else "#cc3535")
                painter.setPen(QPen(color, 2, Qt.PenStyle.DotLine))
                painter.drawLine(start, end)
        accent = self.palette().color(QPalette.ColorRole.Link)
        painter.setPen(QPen(accent, 1, Qt.PenStyle.DashLine))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(frame)
        painter.setPen(QPen(accent, 1.5))
        painter.setBrush(Qt.GlobalColor.white)
        for point in self._corners(frame):
            painter.drawRoundedRect(QRectF(point.x() - 4, point.y() - 4, 8, 8), 2, 2)

    @staticmethod
    def _corners(rect):
        return (rect.topLeft(), rect.topRight(), rect.bottomRight(), rect.bottomLeft())

    def _handle(self, pos, frame):
        return next(
            (i for i, pt in enumerate(self._corners(frame)) if (pos - pt).manhattanLength() < 15),
            None,
        )

    def mousePressEvent(self, event):
        if not self.paper or event.button() != Qt.MouseButton.LeftButton:
            return
        sheet, frame = self.geometry_rects()
        pos = event.position()
        handle = self._handle(pos, frame)
        if handle is not None or frame.intersected(sheet).contains(pos):
            self.drag = (pos, self.paper, sheet, frame, handle)
            self.setFocus()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)

    def mouseMoveEvent(self, event):
        if not self.paper:
            return
        pos = event.position()
        if self.drag is None:
            sheet, frame = self.geometry_rects()
            handle = self._handle(pos, frame)
            if handle is not None:
                self.setCursor(
                    Qt.CursorShape.SizeFDiagCursor
                    if handle % 2 == 0
                    else Qt.CursorShape.SizeBDiagCursor
                )
            else:
                self.setCursor(
                    Qt.CursorShape.OpenHandCursor
                    if frame.intersected(sheet).contains(pos)
                    else Qt.CursorShape.ArrowCursor
                )
            return
        start, paper, sheet, frame, handle = self.drag
        if handle is None:
            delta = pos - start
            self._move(
                paper,
                paper.offset_x + delta.x() / sheet.width(),
                paper.offset_y + delta.y() / sheet.height(),
            )
        else:
            opposite = self._corners(frame)[(handle + 2) % 4]
            vector = start - opposite
            diff = pos - opposite
            ratio = (diff.x() * vector.x() + diff.y() * vector.y()) / max(
                1, QPointF.dotProduct(vector, vector)
            )
            zoom = max(0.01, min(100, ratio * paper.zoom))
            center = opposite + (frame.center() - opposite) * (zoom / paper.zoom)
            self._move(
                replace(paper, zoom=zoom),
                (center.x() - sheet.center().x()) / sheet.width(),
                (center.y() - sheet.center().y()) / sheet.height(),
            )

    def _move(self, paper, x, y):
        _, _, w, h = paper.frame(*self.source)
        # Keep a small part of the artwork within reach throughout a drag.
        mx = 0.5 + w / (2 * paper.width_mm) - min(0.02, w / (2 * paper.width_mm))
        my = 0.5 + h / (2 * paper.height_mm) - min(0.02, h / (2 * paper.height_mm))
        self.changed.emit(
            replace(paper, offset_x=max(-mx, min(mx, x)), offset_y=max(-my, min(my, y)))
        )

    def mouseReleaseEvent(self, event):
        self.drag = None
        self.unsetCursor()

    def keyPressEvent(self, event):
        dirs = {
            Qt.Key.Key_Left: (-1, 0),
            Qt.Key.Key_Right: (1, 0),
            Qt.Key.Key_Up: (0, -1),
            Qt.Key.Key_Down: (0, 1),
        }
        if event.key() not in dirs or not self.paper:
            return super().keyPressEvent(event)
        dx, dy = dirs[event.key()]
        step = 0.01 if event.modifiers() & Qt.KeyboardModifier.ShiftModifier else 0.001
        self._move(self.paper, self.paper.offset_x + dx * step, self.paper.offset_y + dy * step)
