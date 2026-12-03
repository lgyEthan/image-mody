"""Append selected PDF objects without rewriting the previous revision."""

from __future__ import annotations

import hashlib
import io
import re
from itertools import groupby

import pikepdf as p

from .language import tr
from .models import CompressionError


class Revision:
    def __init__(self, pdf: p.Pdf, source: bytes):
        self.pdf = pdf
        self.source = source
        self.changed = {}
        match = re.search(rb"startxref\s+([0-9]+)\s+%%EOF\s*\Z", source[-4096:])
        if not match:
            raise CompressionError(tr("PDF의 마지막 교차 참조 위치를 확인할 수 없습니다."))
        self.previous = int(match[1])
        self.previous_stream = source[self.previous : self.previous + 4] != b"xref"
        if self.previous >= len(source) or (
            self.previous_stream
            and not re.match(rb"\d+\s+\d+\s+obj\b", source[self.previous : self.previous + 50])
        ):
            raise CompressionError(tr("PDF 교차 참조가 손상되어 변경을 저장할 수 없습니다."))

    def mark(self, obj):
        if not obj.is_indirect:
            raise CompressionError(tr("독립 PDF 객체를 찾을 수 없습니다."))
        self.changed[obj.objgen] = obj
        return obj

    def stream(self, data):
        return self.mark(self.pdf.make_stream(data))

    def finish(self) -> bytes:
        if not self.changed:
            return self.source
        out = io.BytesIO()
        out.write(self.source)
        out.write(b"\n")
        offsets = {}
        for (number, generation), obj in sorted(self.changed.items()):
            offsets[number] = (out.tell(), generation)
            out.write(f"{number} {generation} obj\n".encode())
            if isinstance(obj, p.Stream):
                raw = obj.read_raw_bytes()
                dictionary = p.Dictionary(obj.stream_dict)
                dictionary.Length = len(raw)
                out.write(dictionary.unparse() + b"\nstream\n" + raw + b"\nendstream")
            else:
                out.write(obj.unparse(resolved=True))
            out.write(b"\nendobj\n")
        xref = out.tell()
        trailer = p.Dictionary(self.pdf.trailer)
        for key in (
            "/Type",
            "/Length",
            "/Filter",
            "/DecodeParms",
            "/Index",
            "/W",
            "/XRefStm",
            "/DL",
        ):
            if key in trailer:
                del trailer[key]
        trailer.Prev = self.previous
        size = max(int(trailer.Size), max(offsets) + 1)
        if "/ID" in trailer:
            digest = hashlib.sha256(out.getbuffer()[len(self.source) :]).digest()[:16]
            trailer.ID = p.Array([trailer.ID[0], p.String(digest)])
        if self.previous_stream:
            offsets[size] = (xref, 0)
            trailer.Size = size + 1
        else:
            trailer.Size = size
        sections = [
            list(items)
            for _, items in groupby(enumerate(sorted(offsets)), lambda item: item[1] - item[0])
        ]
        if self.previous_stream:
            trailer.Type = p.Name.XRef
            trailer.W = p.Array([1, 8, 2])
            trailer.Index = p.Array([n for group in sections for n in (group[0][1], len(group))])
            raw = b"".join(
                b"\x01" + addr.to_bytes(8, "big") + gen.to_bytes(2, "big")
                for _, (addr, gen) in sorted(offsets.items())
            )
            trailer.Length = len(raw)
            out.write(
                f"{size} 0 obj\n".encode()
                + trailer.unparse()
                + b"\nstream\n"
                + raw
                + b"\nendstream\nendobj\n"
            )
        else:
            out.write(b"xref\n")
            for group in sections:
                out.write(f"{group[0][1]} {len(group)}\n".encode())
                for _, number in group:
                    addr, gen = offsets[number]
                    if addr >= 10**10:
                        raise CompressionError(
                            tr("기존 PDF 교차 참조 형식의 크기 한도를 초과합니다.")
                        )
                    out.write(f"{addr:010} {gen:05} n \n".encode())
            out.write(b"trailer\n" + trailer.unparse() + b"\n")
        out.write(f"startxref\n{xref}\n%%EOF\n".encode())
        return out.getvalue()
