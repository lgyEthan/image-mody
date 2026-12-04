from __future__ import annotations

import os
import tempfile
from contextlib import ExitStack, contextmanager
from dataclasses import replace
from pathlib import Path
from threading import Event

from .imaging import EXTENSIONS, compress_image, probe, select_format
from .language import tr
from .models import (
    Asset,
    CompressionError,
    Encoded,
    PrintLayout,
    SavedResult,
    Settings,
    TrialCache,
    check_cancel,
    file_stamp,
    human_bytes,
    source_fingerprints,
)
from .pdf import compress_pdf, merge_pdf


def atomic_output(
    folder: Path, stem: str, extension: str, data: bytes, *, destination: Path | None = None
) -> Path:
    """Publish a complete file, reserving a unique name for folder exports."""
    folder.mkdir(parents=True, exist_ok=True)
    reserved = destination is None
    if reserved:
        index = 0
        while True:
            suffix = f"_{index}" if index else ""
            destination = folder / f"{stem}{suffix}{extension}"
            try:
                fd = os.open(destination, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
                os.close(fd)
                break
            except FileExistsError:
                index += 1
    temp = None
    try:
        with tempfile.NamedTemporaryFile(
            prefix=".image-mody-", suffix=".tmp", dir=folder, delete=False
        ) as stream:
            temp = Path(stream.name)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, destination)
    except BaseException:
        if reserved:
            destination.unlink(missing_ok=True)
        raise
    finally:
        if temp:
            temp.unlink(missing_ok=True)
    return destination


def require_target(result: Encoded) -> None:
    if not result.target_met:
        raise CompressionError(
            tr(
                "목표 용량 초과: 최소 픽셀까지 축소한 결과가 {0}입니다. 파일 구조·색상 프로파일 또는 PDF 보존 요소가 상한보다 큽니다. 용량 상한을 늘리거나 DPI 지정을 사용하세요. 파일은 저장하지 않았습니다.",
                human_bytes(result.size_bytes),
            )
        )


def check_destination(destination: Path, assets: list[Asset]) -> None:
    for asset in assets:
        if destination.resolve() == asset.path.resolve() or (
            destination.exists() and destination.samefile(asset.path)
        ):
            raise CompressionError(tr("원본과 다른 파일 이름을 선택하세요."))


@contextmanager
def print_input(asset, result):
    with tempfile.TemporaryDirectory(prefix="image-mody-print-") as directory:
        path = Path(directory) / (asset.path.stem + result.extension)
        path.write_bytes(result.data)
        yield probe(path)


def measure(asset: Asset, settings: Settings, cancel: Event | None = None) -> Encoded:
    if asset.print_layout:
        validate_workflow(asset, settings)
        result = render_print(asset, asset.print_layout, cancel)
        if result.extension.lower() == ".pdf":
            return compress_pdf(result.data, settings, cancel)
        with print_input(asset, result) as prepared:
            return compress_image(prepared, replace(settings, print_width_mm=None), cancel)
    return (
        compress_pdf(asset.path, settings, cancel)
        if asset.is_pdf
        else compress_image(asset, settings, cancel)
    )


def compression_extension(asset, settings):
    if asset.is_pdf or (asset.print_layout and asset.print_layout.output == "pdf"):
        return ".pdf"
    if asset.print_layout and asset.print_layout.output == "tiff":
        return EXTENSIONS[select_format(replace(asset, format="TIFF"), settings)]
    return EXTENSIONS[select_format(asset, settings)]


def _cmyk_layout(asset):
    layout = asset.print_layout
    return bool(layout and layout.colors and layout.colors.target == "cmyk")


def validate_workflow(asset, settings):
    if not _cmyk_layout(asset):
        return
    if settings.rasterize_pdf and asset.print_layout.output == "pdf":
        raise CompressionError(
            tr("CMYK를 유지하려면 압축에서 ‘PDF · 문서 구조 유지’를 선택하세요.")
        )
    if asset.print_layout.output == "tiff" and settings.output_format not in {"auto", "tiff"}:
        raise CompressionError(tr("CMYK를 유지하려면 출력 형식에서 자동 또는 TIFF를 선택하세요."))


def working_extension(asset):
    if asset.compression:
        return compression_extension(asset, asset.compression)
    if asset.print_layout:
        return asset.print_layout.extension(asset.path)
    return compression_extension(asset, Settings(mode="original"))


def measure_merged(assets, settings, cancel=None, progress=None):
    with ExitStack() as stack:
        fixed_sizes = set()
        prepared = []
        for asset in assets:
            validate_workflow(asset, settings)
            if asset.compression:
                result = measure(asset, asset.compression, cancel)
                require_target(result)
                asset = stack.enter_context(print_input(asset, result))
                fixed_sizes.add(asset.path)
            elif asset.print_layout:
                result = render_print(asset, asset.print_layout, cancel)
                asset = stack.enter_context(print_input(asset, result))
                fixed_sizes.add(asset.path)
            prepared.append(asset)
        return merge_pdf(prepared, settings, cancel, progress, fixed_sizes=fixed_sizes)


def save_asset(
    asset: Asset,
    settings: Settings,
    folder: Path,
    cancel: Event | None = None,
    on_saved=None,
    cached: TrialCache | None = None,
    *,
    destination: Path | None = None,
    stem: str | None = None,
) -> list[SavedResult]:
    results = []
    cached_result = cached.read([asset], settings, False) if cached else None
    check_cancel(cancel)
    result = cached_result or measure(asset, settings, cancel)
    require_target(result)
    check_cancel(cancel)
    if destination is not None:
        check_destination(destination, [asset])
        if destination.suffix.lower() != result.extension.lower():
            raise CompressionError(
                tr("출력 형식은 {0}입니다. 저장 이름을 확인하세요.", result.extension)
            )
    if stem is not None and (stem in {"", ".", ".."} or "/" in stem or "\\" in stem):
        raise CompressionError(tr("저장 이름에는 폴더 경로를 넣을 수 없습니다."))
    path = atomic_output(
        folder,
        stem if stem is not None else f"{asset.path.stem}_small",
        result.extension,
        result.data,
        destination=destination,
    )
    saved = SavedResult(
        asset.path, path, asset.size_bytes, result.size_bytes, result.dpi_x, result.warnings
    )
    results.append(saved)
    if on_saved:
        on_saved(saved)
    return results


def save_working(asset, folder, cancel=None, on_saved=None, cached=None, *,
                 destination=None, stem=None):
    if asset.print_layout and not asset.compression:
        result = save_print_layout(
            asset, asset.print_layout, folder, cancel, destination, stem, cached=cached
        )
        if on_saved:
            on_saved(result)
    else:
        save_asset(
            replace(asset, compression=None),
            asset.compression or Settings(mode="original"),
            folder, cancel, on_saved, cached, destination=destination, stem=stem,
        )


def save_merged(
    assets: list[Asset],
    settings: Settings,
    folder: Path,
    name: str,
    cancel: Event | None = None,
    progress=None,
    cached: TrialCache | None = None,
    destination: Path | None = None,
) -> SavedResult:
    if Path(name).name != name or name in {"", ".", ".."}:
        raise CompressionError(tr("병합 파일 이름에는 폴더 경로를 넣을 수 없습니다."))
    if destination is not None:
        check_destination(destination, assets)
    result = (cached.read(assets, settings, True) if cached else None) or measure_merged(
        assets, settings, cancel, progress
    )
    require_target(result)
    check_cancel(cancel)
    stem = Path(name).stem if name.lower().endswith(".pdf") else name
    path = atomic_output(folder, stem, ".pdf", result.data, destination=destination)
    return SavedResult(
        assets[0].path,
        path,
        sum(a.size_bytes for a in assets),
        result.size_bytes,
        result.dpi_x,
        result.warnings,
    )


def render_print(asset, layout: PrintLayout, cancel=None) -> Encoded:
    from .print_image import print_image
    from .print_pdf import layout_pdf

    stamp = file_stamp(asset.path)
    if layout.source_stamp != stamp:
        raise CompressionError(
            tr("미리본 뒤 원본 파일이 변경되었습니다. 목록에서 다시 불러오세요.")
        )
    check_cancel(cancel)
    if asset.is_pdf:
        if layout.output != "pdf":
            raise CompressionError(tr("PDF 인쇄 배치는 PDF로 저장합니다."))
        data = layout_pdf(asset.path.read_bytes(), layout.paper, layout.colors)
    elif layout.output == "photo":
        from .photo_density import set_photo_density

        if layout.colors:
            raise CompressionError(tr("색상 변환은 PDF 또는 TIFF 배치에서 사용할 수 있습니다."))
        data = set_photo_density(asset, layout.paper)
    else:
        data = print_image(asset, layout.paper, layout.reference_dpi, layout.output, layout.colors)
    check_cancel(cancel)
    if file_stamp(asset.path) != stamp:
        raise CompressionError(tr("배치 중 원본 파일이 변경되었습니다. 다시 불러오세요."))
    return Encoded(data, layout.extension(asset.path))


def save_print_layout(
    asset, layout, folder, cancel=None, destination=None, stem=None, *, cached=None
) -> SavedResult:
    if destination is not None:
        check_destination(destination, [asset])
    check_cancel(cancel)
    result = cached.read([asset], Settings(mode="original"), False) if cached else None
    result = result or render_print(asset, layout, cancel)
    check_cancel(cancel)
    path = atomic_output(
        folder, stem or f"{asset.path.stem}_print", result.extension, result.data,
        destination=destination
    )
    return SavedResult(asset.path, path, asset.size_bytes, result.size_bytes, None)


def save_print(
    asset,
    paper,
    folder,
    reference_dpi=300,
    output="pdf",
    colors=None,
    cancel=None,
    source_stamp=None,
):
    if source_stamp is not None and source_stamp != source_fingerprints([asset]):
        raise CompressionError(
            tr("미리본 뒤 원본 파일이 변경되었습니다. 목록에서 다시 불러오세요.")
        )
    layout = PrintLayout(paper, reference_dpi, output, colors, file_stamp(asset.path))
    return save_print_layout(asset, layout, folder, cancel)
