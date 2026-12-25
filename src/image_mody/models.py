from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from pathlib import Path
from threading import Event
from typing import TYPE_CHECKING

from .edits import ImageEdits, crop_layout, edited_size
from .language import tr

if TYPE_CHECKING:
    from .paper import Paper
    from .pdf import RasterInfo
    from .print_color import ColorChoice


class CompressionError(Exception):
    """A recoverable error that can be displayed to the user."""


class Cancelled(CompressionError):
    pass


def check_cancel(cancel: Event | None) -> None:
    if cancel is not None and cancel.is_set():
        raise Cancelled(tr("작업이 취소되었습니다."))


QUALITY_PRESETS: dict[str, tuple[int | None, int]] = {
    "high": (None, 88),
    "medium": (2048, 82),
    "low": (1280, 72),
}


@dataclass(frozen=True)
class Settings:
    mode: str = "dpi"  # dpi, size, original, quality
    target_dpi: float = 300
    max_edge: int | None = None  # Longest-edge pixel cap for quality mode (None keeps pixels)
    max_bytes: int = 2 * 1024 * 1024
    quality: int = 92  # Fixed quality for DPI/original/quality modes; size mode searches up to 100
    min_quality: int = 82
    output_format: str = "auto"
    content: str = "photo"  # artwork never introduces a lossy image codec
    reference_dpi: float = 300
    print_width_mm: float | None = None
    jpeg_engine: str = "jpegli"
    strip_metadata: bool = False
    rasterize_pdf: bool = False

    def validate(self) -> None:
        if self.mode not in {"dpi", "size", "original", "quality"}:
            raise CompressionError(tr("올바른 크기 조절 모드를 선택하세요."))
        if self.max_edge is not None and (
            isinstance(self.max_edge, bool)
            or not isinstance(self.max_edge, int)
            or not 1 <= self.max_edge <= 30000
        ):
            raise CompressionError(tr("최대 픽셀 크기는 1–30,000 px 사이여야 합니다."))
        if self.rasterize_pdf and self.mode != "dpi":
            raise CompressionError(tr("페이지 이미지 변환에서는 고정 DPI를 선택하세요."))
        if self.output_format not in {"auto", "jpeg", "png", "webp", "avif", "tiff"}:
            raise CompressionError(tr("지원하지 않는 출력 형식입니다."))
        if self.content not in {"photo", "artwork"}:
            raise CompressionError(tr("올바른 이미지 유형을 선택하세요."))
        dpi_values = (
            (self.reference_dpi, self.target_dpi) if self.mode == "dpi" else (self.reference_dpi,)
        )
        for value in dpi_values:
            if not math.isfinite(value) or not 1 <= value <= 9600:
                raise CompressionError(tr("DPI는 1–9600 사이의 값이어야 합니다."))
        if not (1 <= self.min_quality <= 100 and 1 <= self.quality <= 100):
            raise CompressionError(tr("인코더 품질은 1–100 사이의 값이어야 합니다."))
        if self.mode == "size" and self.max_bytes < 1024:
            raise CompressionError(tr("목표 용량은 1 KiB 이상이어야 합니다."))
        if self.print_width_mm is not None and (
            not math.isfinite(self.print_width_mm) or self.print_width_mm <= 0
        ):
            raise CompressionError(tr("인쇄 너비는 0보다 커야 합니다."))
        if self.jpeg_engine not in {"jpegli", "pillow"}:
            raise CompressionError(tr("지원하지 않는 JPEG 인코더입니다."))
        if self.content == "artwork" and self.output_format in {"jpeg", "avif"}:
            raise CompressionError(
                tr("도표 보존 설정에서는 PNG, TIFF, WebP 또는 자동을 선택하세요.")
            )


@dataclass(frozen=True)
class PrintLayout:
    paper: Paper
    reference_dpi: float
    output: str
    colors: ColorChoice | None
    source_stamp: tuple
    preset: str = ""

    def extension(self, source: Path) -> str:
        if self.output == "photo":
            return source.suffix
        return ".tif" if self.output == "tiff" else ".pdf"


@dataclass(frozen=True)
class Asset:
    path: Path
    format: str
    size_bytes: int
    width: int = 0
    height: int = 0
    dpi_x: float | None = None
    dpi_y: float | None = None
    frames: int = 1
    has_alpha: bool = False
    color_mode: str = ""
    page_sizes: tuple[tuple[float, float], ...] = ()
    orientation: int = 1
    edits: ImageEdits = field(default_factory=ImageEdits)
    print_layout: PrintLayout | None = None
    compression: Settings | None = None

    @property
    def is_pdf(self) -> bool:
        return self.format == "PDF"

    @property
    def pixel_size(self) -> tuple[int, int]:
        return edited_size((self.width, self.height), self.edits)

    def original(self) -> Asset:
        return replace(self, edits=ImageEdits(), print_layout=None, compression=None)

    def inches(self, settings: Settings) -> tuple[float, float]:
        if settings.print_width_mm is not None:
            width = settings.print_width_mm / 25.4
            w, h = self.pixel_size
            return width, width * h / max(1, w)
        _, (x0, y0, x1, y1) = crop_layout((self.width, self.height), self.edits)
        dx, dy = self.dpi_x or settings.reference_dpi, self.dpi_y or settings.reference_dpi
        if self.edits.turns % 2:
            dx, dy = dy, dx
        return (
            (x1 - x0) / dx,
            (y1 - y0) / dy,
        )


@dataclass
class Encoded:
    data: bytes
    extension: str
    width: int = 0
    height: int = 0
    dpi_x: float | None = None
    dpi_y: float | None = None
    quality: int | None = None
    warnings: list[str] = field(default_factory=list)
    pages: int = 1
    target_met: bool = True
    details: str = ""
    image_report: tuple[list[RasterInfo], list[str]] | None = None

    @property
    def size_bytes(self) -> int:
        return len(self.data)


@dataclass
class SavedResult:
    source: Path
    output: Path
    before_bytes: int
    after_bytes: int
    dpi: float | None
    warnings: list[str] = field(default_factory=list)


def file_stamp(path: Path) -> tuple:
    stat = path.stat()
    return stat.st_size, stat.st_mtime_ns, stat.st_ino


def source_fingerprints(assets: list[Asset]) -> tuple:
    return tuple(
        (str(asset.path), *file_stamp(asset.path), asset.edits, asset.print_layout, asset.compression)
        for asset in assets
    )


@dataclass
class TrialCache:
    """A temporary encoded result; only reused for the same inputs and settings."""

    path: Path
    settings: Settings
    fingerprints: tuple
    merged: bool
    result: Encoded
    size_bytes: int

    def matches(self, assets: list[Asset], settings: Settings, merged: bool) -> bool:
        if settings != self.settings or merged != self.merged or not self.result.target_met:
            return False
        if not merged and len(assets) != 1:
            return False
        try:
            return self.fingerprints == source_fingerprints(assets)
        except OSError:
            return False

    def read(self, assets: list[Asset], settings: Settings, merged: bool) -> Encoded | None:
        if not self.matches(assets, settings, merged):
            return None
        try:
            data = self.path.read_bytes()
        except OSError:
            return None
        if len(data) != self.size_bytes or (
            settings.mode == "size" and len(data) > settings.max_bytes
        ):
            return None
        return replace(self.result, data=data)


def human_bytes(value: int | float) -> str:
    if value >= 1_000_000:
        return f"{value / 1_000_000:.2f} MB"
    if value >= 1000:
        return f"{value / 1000:.1f} kB"
    return f"{value:.0f} B"
