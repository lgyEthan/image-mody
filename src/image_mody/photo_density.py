"""Write a new print density while retaining encoded pixels and opaque metadata."""

from __future__ import annotations

import math
import struct
import zlib
from fractions import Fraction

from .language import tr
from .models import CompressionError


def _tiff(data, dpi):
    # Append an IFD instead of reconstructing EXIF. MakerNotes, image strips, tiles,
    # embedded previews and private tags keep their original offsets within the TIFF.
    endian = {b"II": "<", b"MM": ">"}.get(data[:2])
    if not endian or data[2:4] != struct.pack(endian + "H", 42) or len(data) < 8:
        raise CompressionError(
            tr("기본 TIFF 디렉터리를 읽을 수 없습니다. 용지 배치 형식으로 저장하세요.")
        )
    pos = struct.unpack_from(endian + "I", data, 4)[0]
    if pos + 2 > len(data):
        raise CompressionError(tr("TIFF 디렉터리의 위치가 올바르지 않습니다."))
    count = struct.unpack_from(endian + "H", data, pos)[0]
    end = pos + 2 + count * 12
    if end + 4 > len(data):
        raise CompressionError(tr("TIFF 디렉터리가 불완전합니다."))
    entries = {}
    for off in range(pos + 2, end, 12):
        tag = struct.unpack_from(endian + "H", data, off)[0]
        entries[tag] = data[off : off + 12]
    result = bytearray(data)
    if len(result) % 2:
        result.append(0)
    for tag, value in zip((282, 283), dpi, strict=True):
        rational = Fraction(value).limit_denominator(
            min(1_000_000, max(1, int((2**32 - 1) / value)))
        )
        entries[tag] = struct.pack(endian + "HHII", tag, 5, 1, len(result))
        result.extend(struct.pack(endian + "II", rational.numerator, rational.denominator))
    entries[296] = struct.pack(endian + "HHIH", 296, 3, 1, 2) + b"\0\0"
    struct.pack_into(endian + "I", result, 4, len(result))
    result.extend(struct.pack(endian + "H", len(entries)))
    for tag in sorted(entries):
        result.extend(entries[tag])
    result.extend(data[end : end + 4])
    return bytes(result)


def _jpeg(data, dpi):
    if data[:2] != b"\xff\xd8":
        raise CompressionError(tr("JPEG 헤더를 읽을 수 없습니다."))
    result = bytearray(data[:2])
    pos = 2
    exif = False

    def segment(marker, payload):
        if len(payload) > 65533:
            raise CompressionError(tr("JPEG 메타데이터가 세그먼트 한도를 초과합니다."))
        result.extend(marker + struct.pack(">H", len(payload) + 2) + payload)

    while pos + 4 <= len(data) and data[pos] == 255:
        start = pos
        while pos < len(data) and data[pos] == 255:
            pos += 1
        kind = data[pos]
        pos += 1
        marker = data[start:pos]
        if kind == 0xDA:
            if not exif:
                segment(b"\xff\xe1", b"Exif\0\0" + _tiff(b"II*\0\x08\0\0\0\0\0\0\0\0\0", dpi))
            result.extend(data[start:])
            return bytes(result)
        size = struct.unpack_from(">H", data, pos)[0]
        if size < 2 or pos + size > len(data):
            break
        payload = data[pos + 2 : pos + size]
        pos += size
        if kind == 0xE2 and payload.startswith(b"MPF\0"):
            raise CompressionError(
                tr("연결된 이미지가 있는 JPEG의 메타데이터를 변경할 수 없습니다.")
            )
        if kind == 0xE1 and payload.startswith(b"Exif\0\0"):
            if exif:
                raise CompressionError(tr("EXIF 디렉터리가 여러 개인 JPEG입니다."))
            exif = True
            payload = payload[:6] + _tiff(payload[6:], dpi)
        if kind == 0xE0 and payload.startswith(b"JFIF\0") and len(payload) >= 14:
            # EXIF keeps rational precision. Choose the closest representable JFIF unit.
            choices = []
            for unit, factor in ((1, 1), (2, 2.54)):
                vals = [round(v / factor) for v in dpi]
                if min(vals) > 0 and max(vals) <= 65535:
                    choices.append(
                        (
                            max(abs(n * factor / v - 1) for n, v in zip(vals, dpi, strict=True)),
                            unit,
                            *vals,
                        )
                    )
            unit, x, y = min(choices)[1:] if choices else (0, 1, 1)
            payload = payload[:7] + struct.pack(">BHH", unit, x, y) + payload[12:]
        if kind == 0xED and payload.startswith(b"Photoshop 3.0\0"):
            payload = _photoshop_density(payload, dpi)
        segment(marker, payload)
    raise CompressionError(tr("JPEG 이미지 스트림을 찾을 수 없습니다."))


def _photoshop_density(payload, dpi):
    out = bytearray(payload)
    pos = len(b"Photoshop 3.0\0")
    while pos + 12 <= len(out):
        if out[pos : pos + 4] != b"8BIM":
            raise CompressionError(tr("Photoshop 이미지 리소스를 읽을 수 없습니다."))
        tag = struct.unpack_from(">H", out, pos + 4)[0]
        name_size = 1 + out[pos + 6]
        offset = pos + 6 + name_size + (name_size % 2)
        length = struct.unpack_from(">I", out, offset)[0]
        start = offset + 4
        if start + length > len(out):
            raise CompressionError(tr("Photoshop 이미지 리소스 길이가 올바르지 않습니다."))
        if tag == 1005:
            if length != 16 or max(dpi) >= 65536:
                raise CompressionError(tr("Photoshop 인쇄 해상도 범위를 벗어납니다."))
            for at, value in zip((start, start + 8), dpi, strict=True):
                struct.pack_into(">IH", out, at, round(value * 65536), 1)
        pos = start + length + (length % 2)
    return bytes(out)


def _png(data, dpi):
    result = bytearray(data[:8])
    pos = 8
    stored = False

    def chunk(kind, body):
        return (
            struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))
        )

    while pos + 12 <= len(data):
        length, kind = struct.unpack_from(">I4s", data, pos)
        end = pos + length + 12
        if end > len(data):
            break
        if kind in (b"pHYs", b"IDAT") and not stored:
            ppm = [round(v / 0.0254) for v in dpi]
            if min(ppm) < 1 or max(ppm) > 2**32 - 1:
                raise CompressionError(tr("PNG의 인쇄 해상도 범위를 벗어납니다."))
            result.extend(chunk(b"pHYs", struct.pack(">IIB", *ppm, 1)))
            stored = True
        if kind == b"eXIf":
            result.extend(chunk(kind, _tiff(data[pos + 8 : end - 4], dpi)))
        elif kind != b"pHYs":
            result.extend(data[pos:end])
        pos = end
        if kind == b"IEND" and stored:
            result.extend(data[pos:])
            return bytes(result)
    raise CompressionError(tr("PNG 이미지 스트림이 불완전합니다."))


def set_photo_density(asset, paper):
    if asset.frames != 1 or asset.edits.active or asset.format not in {"TIFF", "PNG", "JPEG"}:
        raise CompressionError(
            tr("원본 형식 인쇄 크기는 편집 전의 단일 JPEG·PNG·TIFF에 적용할 수 있습니다.")
        )
    if paper.zoom != 1 or paper.offset_x or paper.offset_y:
        raise CompressionError(tr("사진 크기 태그에는 배율이나 위치를 적용할 수 없습니다."))
    width, height = asset.pixel_size
    dpi = (25.4 * width / paper.width_mm, 25.4 * height / paper.height_mm)
    original_ratio = (asset.dpi_x or 1) / (asset.dpi_y or 1)
    if not math.isclose(dpi[0] / dpi[1], original_ratio, rel_tol=0.0002):
        raise CompressionError(tr("원본 사진 비율을 유지하는 치수를 입력하세요."))
    if asset.orientation in (5, 6, 7, 8):
        dpi = dpi[::-1]
    if not all(0 < v < 2**32 for v in dpi):
        raise CompressionError(tr("이미지에 기록할 수 있는 DPI 범위를 벗어납니다."))
    data = asset.path.read_bytes()
    return {"TIFF": _tiff, "PNG": _png, "JPEG": _jpeg}[asset.format](data, dpi)
