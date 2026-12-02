from __future__ import annotations

import argparse
from pathlib import Path

from .imaging import discover, probe
from .models import CompressionError
from .paper import PAPERS, Paper, source_mm
from .print_color import ColorChoice
from .service import save_print


def main(argv):
    parser = argparse.ArgumentParser(prog="image-mody-cli print", description="인쇄 크기 확인 및 배치")
    parser.add_argument("files", type=Path, nargs="+")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--info", action="store_true", help="현재 인쇄 크기만 표시")
    mode.add_argument("--paper", choices=PAPERS)
    mode.add_argument("--mm", nargs=2, type=float, metavar=("WIDTH", "HEIGHT"))
    parser.add_argument("--landscape", action="store_true")
    parser.add_argument("--zoom", type=float, default=1, help="용지 맞춤 배율의 배수")
    parser.add_argument(
        "--offset",
        nargs=2,
        type=float,
        default=(0, 0),
        metavar=("X", "Y"),
        help="용지 폭·높이 기준 이동, 오른쪽·아래쪽이 양수",
    )
    parser.add_argument("--reference-dpi", type=float, default=300)
    parser.add_argument("--output", "-o", type=Path, default=Path("print"))
    parser.add_argument("--format", choices=("pdf", "tiff", "photo"), default="pdf")
    color = parser.add_mutually_exclusive_group()
    color.add_argument("--srgb", action="store_true")
    color.add_argument("--cmyk", type=Path, metavar="PRESS.icc")
    parser.add_argument("--input-icc", type=Path)
    parser.add_argument("--assume-srgb", action="store_true")
    args = parser.parse_args(argv)
    if not 1 <= args.reference_dpi <= 9600:
        parser.error("--reference-dpi 값은 1–9600 사이여야 합니다.")
    if (args.input_icc or args.assume_srgb) and not (args.srgb or args.cmyk):
        parser.error("입력 색상 지정에는 --srgb 또는 --cmyk가 필요합니다.")
    if args.landscape and not args.paper:
        parser.error("--landscape는 --paper 프리셋에 적용됩니다.")
    if args.info and (
        args.cmyk or args.srgb or args.zoom != 1 or any(args.offset) or args.format != "pdf"
    ):
        parser.error("--info는 크기 조회 전용입니다.")
    colors = (
        ColorChoice("cmyk" if args.cmyk else "srgb", args.cmyk, args.input_icc, args.assume_srgb)
        if args.srgb or args.cmyk
        else None
    )
    paper = None
    if not args.info:
        dims = PAPERS[args.paper] if args.paper else args.mm
        try:
            paper = Paper(*(dims[::-1] if args.landscape else dims), args.zoom, *args.offset)
        except CompressionError as exc:
            parser.error(str(exc))
    count = errors = 0
    for path in discover(args.files):
        count += 1
        try:
            asset = probe(path)
            if args.info:
                for index in range(asset.frames if asset.is_pdf else 1):
                    w, h = source_mm(asset, args.reference_dpi, index)
                    basis = (
                        f" · {index + 1}/{asset.frames}쪽"
                        if asset.is_pdf
                        else f" · {asset.width} × {asset.height} px · "
                        + ("기록된 DPI" if asset.dpi_x else f"{args.reference_dpi:g} DPI 가정")
                    )
                    print(f"{path.name}  {w:.3f} × {h:.3f} mm{basis}")
            else:
                saved = save_print(
                    asset, paper, args.output, args.reference_dpi, args.format, colors
                )
                print(f"저장: {saved.output}")
        except (OSError, ValueError, CompressionError) as exc:
            errors += 1
            print(f"{path.name}: {exc}")
    return int(not count or bool(errors))
