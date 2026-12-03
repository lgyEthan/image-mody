"""Physical page geometry. Frame offsets use the displayed sheet's top-left axes."""

from __future__ import annotations

import math
from dataclasses import dataclass
from decimal import Decimal

from .language import tr
from .models import CompressionError

PT_PER_MM = 72 / 25.4
PAPERS = {
    "A0": (841, 1189),
    "A1": (594, 841),
    "A2": (420, 594),
    "A3": (297, 420),
    "A4": (210, 297),
    "A5": (148, 210),
    "A6": (105, 148),
    "B0": (1000, 1414),
    "B1": (707, 1000),
    "B2": (500, 707),
    "B3": (353, 500),
    "B4": (250, 353),
    "B5": (176, 250),
    "B6": (125, 176),
    "4 × 6 in": (101.6, 152.4),
    "5 × 7 in": (127, 177.8),
    "8 × 10 in": (203.2, 254),
    "Letter": (215.9, 279.4),
    "Legal": (215.9, 355.6),
    "Tabloid": (279.4, 431.8),
    "Arch D (24 × 36 in)": (609.6, 914.4),
    "Arch E (36 × 48 in)": (914.4, 1219.2),
}
Box = tuple[float, float, float, float]


def num(value: float) -> str:
    if not math.isfinite(value):
        raise CompressionError(tr("유효하지 않은 페이지 좌표입니다."))
    return format(Decimal(f"{value:.12f}").normalize(), "f")


@dataclass(frozen=True)
class Paper:
    width_mm: float
    height_mm: float
    zoom: float = 1
    offset_x: float = 0
    offset_y: float = 0

    def __post_init__(self):
        if not all(math.isfinite(x) and 0.1 <= x <= 5080 for x in (self.width_mm, self.height_mm)):
            raise CompressionError(tr("용지 크기는 각 변이 0.1–5080 mm여야 합니다."))
        if not math.isfinite(self.zoom) or not 0.01 <= self.zoom <= 100:
            raise CompressionError(tr("배율은 1–10000%여야 합니다."))
        if not all(math.isfinite(x) for x in (self.offset_x, self.offset_y)):
            raise CompressionError(tr("배치 좌표를 확인하세요."))

    def frame(self, source_width, source_height):
        """Displayed artwork rectangle in sheet mm, with unchanged physical aspect ratio."""
        scale = min(self.width_mm / source_width, self.height_mm / source_height) * self.zoom
        width, height = source_width * scale, source_height * scale
        x = (self.width_mm - width) / 2 + self.offset_x * self.width_mm
        y = (self.height_mm - height) / 2 + self.offset_y * self.height_mm
        return x, y, width, height

    def edges(self, source_width, source_height):
        """Signed distances on the left, right, top and bottom of the sheet in mm."""
        x, y, w, h = self.frame(source_width, source_height)
        return x, self.width_mm - x - w, y, self.height_mm - y - h


def box_values(value) -> Box:
    if value is None or len(value) != 4:
        raise CompressionError(tr("PDF 페이지 상자를 읽을 수 없습니다."))
    left, bottom, right, top = map(float, value)
    if not all(map(math.isfinite, (left, bottom, right, top))) or right <= left or top <= bottom:
        raise CompressionError(tr("PDF 페이지 상자의 좌표가 올바르지 않습니다."))
    return left, bottom, right, top


def intersect(a: Box, b: Box) -> Box:
    return box_values((max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])))


def inherited(obj, key, default=None):
    seen = set()
    while obj is not None:
        if key in obj:
            return obj[key]
        if obj.objgen in seen:
            raise CompressionError(tr("PDF 페이지 트리에 순환 참조가 있습니다."))
        seen.add(obj.objgen)
        obj = obj.get("/Parent")
    return default


@dataclass(frozen=True)
class PageGeometry:
    media: Box
    crop: Box
    rotation: int
    unit: float

    @classmethod
    def read(cls, obj):
        media = box_values(inherited(obj, "/MediaBox"))
        crop = intersect(box_values(inherited(obj, "/CropBox", media)), media)
        rotation = float(inherited(obj, "/Rotate", 0)) % 360
        unit = float(obj.get("/UserUnit", 1))
        if rotation not in (0, 90, 180, 270) or not math.isfinite(unit) or not 0 < unit <= 75000:
            raise CompressionError(tr("PDF 페이지 회전 또는 UserUnit 값이 올바르지 않습니다."))
        return cls(media, crop, int(rotation), unit)

    @property
    def points(self):
        left, bottom, right, top = self.crop
        w, h = (right - left) * self.unit, (top - bottom) * self.unit
        return (h, w) if self.rotation in (90, 270) else (w, h)

    def place(self, paper: Paper):
        w, h = self.points
        x, y, fw, fh = paper.frame(w / PT_PER_MM, h / PT_PER_MM)
        if x >= paper.width_mm or y >= paper.height_mm or x + fw <= 0 or y + fh <= 0:
            raise CompressionError(tr("이미지가 용지 밖에 있습니다. 위치를 다시 맞춰 주세요."))
        k = PT_PER_MM
        W, H = paper.width_mm * k, paper.height_mm * k
        x, y, fw, fh = x * k, y * k, fw * k, fh * k
        # Undo the viewer's clockwise page rotation before writing PDF coordinates.
        origin = {
            0: (x, H - y - fh),
            90: (y, x),
            180: (W - x - fw, y),
            270: (H - y - fh, W - x - fw),
        }
        left, bottom = origin[self.rotation]
        if self.rotation in (90, 270):
            W, H = H, W
        scale = fw / (w / self.unit)
        return Placement(
            scale,
            left - scale * self.crop[0],
            bottom - scale * self.crop[1],
            (0, 0, W, H),
            self.unit,
        )


@dataclass(frozen=True)
class Placement:
    scale: float
    tx: float
    ty: float
    sheet: Box
    source_unit: float

    def point(self, x, y):
        return float(x) * self.scale + self.tx, float(y) * self.scale + self.ty

    def box(self, rect):
        return (*self.point(*rect[:2]), *self.point(*rect[2:]))


def source_mm(asset, reference_dpi=300, page=0):
    if asset.is_pdf:
        return tuple(v / PT_PER_MM for v in asset.page_sizes[page])
    from .models import Settings

    return tuple(25.4 * v for v in asset.inches(Settings(reference_dpi=reference_dpi)))
