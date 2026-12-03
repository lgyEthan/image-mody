"""Place full-resolution photographs on paper without sampling the image to a new grid."""

from __future__ import annotations

import io
import math

import img2pdf
import pikepdf as p
from PIL import Image, TiffImagePlugin

from .imaging import _exif, load_image
from .language import tr
from .models import CompressionError
from .paper import PT_PER_MM, num, source_mm
from .pdf import _append_raster_page
from .print_color import SRGB, ColorTransform
from .print_pdf import numbers


def _inspect(asset):
    if asset.frames != 1:
        raise CompressionError(
            tr(
                "사진 인쇄 배치는 단일 이미지에서 사용할 수 있습니다. 여러 페이지 PDF는 전체 페이지를 지원합니다."
            )
        )
    with Image.open(asset.path) as im:
        profile = im.info.get("icc_profile")
        nclx = im.info.get("nclx_profile", {})
        if (
            not profile
            and nclx.get("color_primaries") == 1
            and nclx.get("transfer_characteristics") == 13
            and im.mode in {"RGB", "RGBA"}
        ):
            profile = SRGB
        if im.format == "PNG" and not profile:
            if "srgb" in im.info and im.mode in {"RGB", "RGBA", "P"}:
                profile = SRGB
            elif any(k in im.info for k in ("gamma", "chromaticity", "cicp", "srgb")):
                raise CompressionError(
                    tr("이 PNG의 색상 선언을 유지하려면 원본 형식으로 인쇄 크기만 변경하세요.")
                )
        if im.format in {"HEIF", "HEIC", "AVIF"}:
            if (
                im.info.get("bit_depth", 8) > 8
                or im.info.get("depth_images")
                or im.info.get("aux")
                or im.info.get("nclx_profile")
                and not profile
            ):
                raise CompressionError(
                    tr(
                        "HDR·보조 이미지 또는 NCLX 색상 정보가 있는 파일입니다. 인쇄용 ICC가 포함된 SDR 사본을 사용하세요."
                    )
                )
        if im.format == "PNG":
            with asset.path.open("rb") as f:
                header = f.read(26)
            return header[24], profile
        if im.format == "TIFF":
            bits = im.tag_v2.get(258, (8,))
            return (max(bits) if isinstance(bits, tuple) else int(bits)), profile
        return (16 if im.mode.startswith("I;16") else 8), profile


def _photo_matrix(orientation, width, height, x, y):
    # Unit-square EXIF orientation in PDF's bottom-left coordinate system.
    orientations = {
        1: (1, 0, 0, 1, 0, 0),
        2: (-1, 0, 0, 1, 1, 0),
        3: (-1, 0, 0, -1, 1, 1),
        4: (1, 0, 0, -1, 0, 1),
        5: (0, -1, -1, 0, 1, 1),
        6: (0, -1, 1, 0, 0, 1),
        7: (0, 1, 1, 0, 0, 0),
        8: (0, 1, -1, 0, 1, 0),
    }
    a, b, c, d, e, f = orientations[orientation]
    return a * width, b * height, c * width, d * height, x + e * width, y + f * height


def _image_pdf(asset, paper, ref, colors, depth, profile):
    x, y, w, h = paper.frame(*source_mm(asset, ref))
    if x + w <= 0 or y + h <= 0 or x >= paper.width_mm or y >= paper.height_mm:
        raise CompressionError(tr("사진이 용지 밖에 있습니다."))
    orientation = 1
    pdf = None
    direct = (
        not asset.edits.active
        and colors is None
        and (asset.format != "TIFF" or asset.orientation == 1)
        and asset.format in {"JPEG", "JPEG2000", "PNG", "TIFF"}
    )
    if direct:
        try:
            encoded = img2pdf.convert(
                str(asset.path),
                engine=img2pdf.Engine.internal,
                rotation=img2pdf.Rotation.none,
                layout_fun=lambda *_: (72, 72, 72, 72),
                nodate=True,
            )
            pdf = p.Pdf.open(io.BytesIO(encoded))
            image = pdf.pages[0].Resources.XObject.Im0
            if int(image.BitsPerComponent) < depth:
                raise CompressionError(tr("이 이미지는 PDF로 옮기면 비트 심도가 낮아집니다."))
            # Preserve PNG sRGB declarations and camera ICC profiles even when
            # the image-to-PDF adapter only supplies a device color space.
            if profile:
                cs = image.ColorSpace
                if isinstance(cs, p.Array) and cs[0] == p.Name.Indexed:
                    base = cs[1]
                else:
                    base = cs
                if not (
                    isinstance(base, p.Array)
                    and base[0] == p.Name.ICCBased
                    and base[1].read_bytes() == profile
                ):
                    from .print_color import CHANNELS, read_profile

                    icc = pdf.make_stream(profile)
                    icc.N = CHANNELS[read_profile(profile)[1]]
                    new = p.Array([p.Name.ICCBased, icc])
                    if isinstance(cs, p.Array) and cs[0] == p.Name.Indexed:
                        cs[1] = new
                    else:
                        image.ColorSpace = new
            orientation = asset.orientation
        except CompressionError:
            if pdf:
                pdf.close()
            raise
        except (ValueError, TypeError, OSError, NotImplementedError, img2pdf.ImageOpenError):
            if pdf:
                pdf.close()
            pdf = None
    if pdf is None:
        if depth > 8:
            raise CompressionError(tr("이 고비트 이미지의 손실 없는 PDF 배치를 지원하지 않습니다."))
        pdf = p.Pdf.new()
        try:
            im, _ = load_image(asset)
            with im:
                if profile:
                    im.info["icc_profile"] = profile
                if colors:
                    cms = ColorTransform(colors)
                    if "A" in im.getbands() and cms.mode == "CMYK":
                        # Keep the soft mask separate from the transformed color channels.
                        with (
                            im.getchannel("A") as alpha,
                            cms.pixels(im, im.info.get("icc_profile")) as ink,
                        ):
                            _append_raster_page(pdf, ink, (1, 1))
                            from zlib import compress

                            mask = pdf.make_stream(compress(alpha.tobytes(), 1))
                            mask.Type, mask.Subtype = p.Name.XObject, p.Name.Image
                            mask.Width, mask.Height, mask.BitsPerComponent = im.width, im.height, 8
                            mask.ColorSpace, mask.Filter = p.Name.DeviceGray, p.Name.FlateDecode
                            pdf.pages[0].Resources.XObject.Im0.SMask = mask
                    else:
                        with cms.pixels(im, im.info.get("icc_profile")) as out:
                            _append_raster_page(pdf, out, (1, 1))
                elif not _append_raster_page(pdf, im, (1, 1)):
                    raise CompressionError(tr("이 이미지의 채널을 유지하려면 TIFF로 저장하세요."))
        except BaseException:
            pdf.close()
            raise
    with pdf:
        page = pdf.pages[0].obj
        page.MediaBox = numbers([0, 0, paper.width_mm * PT_PER_MM, paper.height_mm * PT_PER_MM])
        page.Rotate = 0
        matrix = _photo_matrix(
            orientation,
            w * PT_PER_MM,
            h * PT_PER_MM,
            x * PT_PER_MM,
            (paper.height_mm - y - h) * PT_PER_MM,
        )
        page.Contents = pdf.make_stream(
            ("q " + " ".join(map(num, matrix)) + " cm /Im0 Do Q\n").encode()
        )
        out = io.BytesIO()
        pdf.save(out, fix_metadata_version=False)
        return out.getvalue()


def _image_tiff(asset, paper, ref, colors, depth, profile):
    if depth > 8 and (colors or asset.color_mode not in {"I;16", "I;16L", "I;16B", "I", "F"}):
        raise CompressionError(
            tr("채널당 비트 심도를 유지하려면 색상 원본 유지와 PDF 배치를 사용하세요.")
        )
    im, _ = load_image(asset)
    with im:
        if profile:
            im.info["icc_profile"] = profile
        x, y, w, h = paper.frame(*source_mm(asset, ref))
        xppm, yppm = im.width / w, im.height / h
        cw, ch = round(paper.width_mm * xppm), round(paper.height_mm * yppm)
        if min(cw, ch) < 1 or cw * ch > 100_000_000:
            raise CompressionError(
                tr(
                    "이 배치의 TIFF 캔버스가 1픽셀 미만이거나 1억 픽셀을 초과합니다. PDF로 저장하거나 배율을 조절하세요."
                )
            )
        left, top = round(x * xppm), round(y * yppm)
        if left + im.width <= 0 or top + im.height <= 0 or left >= cw or top >= ch:
            raise CompressionError(tr("사진이 용지 밖에 있습니다."))
        if colors:
            cms = ColorTransform(colors)
            if "A" in im.getbands() and cms.mode == "CMYK":
                raise CompressionError(tr("CMYK와 투명도를 함께 유지하려면 PDF로 저장하세요."))
            pixels = cms.pixels(im, im.info.get("icc_profile"))
        else:
            pixels = im
        try:
            background = {
                "RGB": (255, 255, 255),
                "CMYK": (0, 0, 0, 0),
                "RGBA": (255, 255, 255, 0),
                "LA": (255, 0),
                "1": 1,
                "L": 255,
                "I;16": 65535,
                "I;16B": 65535,
                "I;16L": 65535,
            }.get(pixels.mode, 0)
            with Image.new(pixels.mode, (cw, ch), background) as canvas:
                canvas.paste(pixels, (left, top))
                dpi = (25.4 * cw / paper.width_mm, 25.4 * ch / paper.height_mm)
                tags = TiffImagePlugin.ImageFileDirectory_v2()
                if not asset.edits.mosaics:
                    for tag, value in im.info.get("_tiff_tags", {}).items():
                        tags[tag] = value
                    if asset.format != "TIFF" and im.info.get("exif"):
                        exif = Image.Exif()
                        exif.load(_exif(dpi, im))
                        for tag in (270, 271, 272, 305, 306, 315, 33432):
                            if tag in exif:
                                tags[tag] = exif[tag]
                        for tag in (34665, 34853):
                            if tag in exif:
                                tags[tag] = dict(exif.get_ifd(tag))
                    if im.info.get("xmp"):
                        tags[700] = im.info["xmp"]
                out = io.BytesIO()
                canvas.save(
                    out,
                    "TIFF",
                    compression="tiff_adobe_deflate",
                    dpi=dpi,
                    tiffinfo=tags,
                    icc_profile=pixels.info.get("icc_profile"),
                )
                return out.getvalue()
        finally:
            if pixels is not im:
                pixels.close()


def print_image(asset, paper, reference_dpi, output, colors=None):
    if not math.isfinite(reference_dpi) or reference_dpi <= 0:
        raise CompressionError(tr("기준 DPI는 0보다 커야 합니다."))
    depth, profile = _inspect(asset)
    if output == "pdf":
        return _image_pdf(asset, paper, reference_dpi, colors, depth, profile)
    if output == "tiff":
        return _image_tiff(asset, paper, reference_dpi, colors, depth, profile)
    raise CompressionError(tr("PDF 또는 TIFF를 선택하세요."))
