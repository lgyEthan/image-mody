"""Place PDF pages in their original document, retaining content streams and resources."""

from __future__ import annotations

import io
from decimal import Decimal

import pikepdf as p

from .language import tr
from .models import CompressionError
from .paper import PT_PER_MM, PageGeometry, Paper, box_values, inherited, num
from .pdf import _check_signatures
from .pdf_revision import Revision


def numbers(values):
    return p.Array([Decimal(num(v)) for v in values])


def unsupported(feature):
    raise CompressionError(
        tr("{0}의 인쇄 좌표를 안전하게 변경할 수 없어 저장을 중단했습니다.", feature)
    )


def _coords(values, place):
    if len(values) % 2:
        unsupported(tr("PDF 주석"))
    return numbers(
        n for x, y in zip(values[::2], values[1::2], strict=True) for n in place.point(x, y)
    )


def _annotation(obj, place):
    subtype = str(obj.get("/Subtype"))
    supported = {
        "/Link",
        "/Widget",
        "/Square",
        "/Circle",
        "/Highlight",
        "/Underline",
        "/Squiggly",
        "/StrikeOut",
        "/Ink",
        "/Line",
        "/Polygon",
        "/PolyLine",
        "/Stamp",
        "/FreeText",
        "/Caret",
        "/Text",
        "/Popup",
        "/FileAttachment",
    }
    if subtype not in supported or any(k in obj for k in ("/Measure", "/FixedPrint", "/Path")):
        unsupported(tr("PDF 주석 {0}", subtype))
    if int(obj.get("/F", 0)) & (8 | 16) or "/NoZoom" in obj:
        unsupported(tr("화면 배율 또는 회전에 고정된 주석"))
    if (
        subtype in {"/FreeText", "/Widget", "/Stamp", "/Text", "/FileAttachment"}
        and "/AP" not in obj
    ):
        unsupported(tr("모양이 지정되지 않은 주석·양식"))
    if "/Rect" not in obj:
        unsupported(tr("위치 정보가 없는 주석"))
    for key in ("/Rect", "/QuadPoints", "/Vertices", "/L", "/CL"):
        if key in obj:
            obj[key] = _coords(list(obj[key]), place)
    if "/InkList" in obj:
        obj.InkList = p.Array([_coords(list(line), place) for line in obj.InkList])
    if "/RD" in obj:
        obj.RD = numbers(float(v) * place.scale for v in obj.RD)
    for key in ("/LL", "/LLE", "/LLO"):
        if key in obj:
            obj[key] = Decimal(num(float(obj[key]) * place.scale))
    if "/CO" in obj:
        obj.CO = numbers(float(v) * place.scale for v in obj.CO)
    if "/BS" in obj:
        bs = p.Dictionary(obj.BS)
        bs.W = Decimal(num(float(bs.get("/W", 1)) * place.scale))
        if "/D" in bs:
            bs.D = numbers(float(v) * place.scale for v in bs.D)
        obj.BS = bs
    if "/Border" in obj:
        border = list(obj.Border)
        adjusted = numbers(float(v) * place.scale for v in border[:3])
        if len(border) > 3:
            adjusted.append(numbers(float(v) * place.scale for v in border[3]))
        obj.Border = adjusted
    elif subtype == "/Link" and "/BS" not in obj:
        obj.Border = numbers((0, 0, place.scale))


def _dest(dest, placements):
    if not isinstance(dest, p.Array):
        return None  # Named destination or an action dictionary.
    if len(dest) < 2 or getattr(dest[0], "objgen", None) not in placements:
        unsupported(tr("문서 내부 목적지"))
    place = placements[dest[0].objgen]
    kind = str(dest[1])
    if kind in ("/Fit", "/FitB"):
        return None
    args = {
        "/XYZ": "xyz",
        "/FitH": "y",
        "/FitBH": "y",
        "/FitV": "x",
        "/FitBV": "x",
        "/FitR": "xyxy",
    }.get(kind)
    if args is None or len(dest) != 2 + len(args):
        unsupported(tr("PDF 목적지 ") + kind)
    result = p.Array(list(dest)[:2])
    for axis, val in zip(args, list(dest)[2:], strict=True):
        value = None
        if val is not None:
            scale = place.scale
            value = (
                float(val) * place.source_unit / scale
                if axis == "z"
                else float(val) * scale + (place.tx if axis == "x" else place.ty)
            )
            value = Decimal(num(value))
        result.append(value)
    return result


def _document_coordinates(pdf, revision, placements):
    # Visit direct children under their nearest indirect owner so inline link actions,
    # legacy destinations and name trees are written to the correct object.
    visited = set()

    def visit(obj, owner, context=""):
        if not isinstance(obj, (p.Dictionary, p.Array, p.Stream)):
            return
        if obj.is_indirect:
            if obj.objgen in visited:
                return
            visited.add(obj.objgen)
            owner = obj
        if isinstance(obj, p.Array):
            for i, item in enumerate(obj):
                if (
                    context == "namepairs"
                    and i % 2
                    and (new := _dest(item, placements)) is not None
                ):
                    obj[i] = new
                    revision.mark(owner)
                else:
                    visit(
                        item,
                        owner,
                        "named"
                        if context == "namepairs" and i % 2
                        else "desttree"
                        if context == "desttree"
                        else "",
                    )
            return
        action = str(obj.get("/S", ""))
        if (
            action in {"/JavaScript", "/GoTo3DView", "/Rendition", "/Movie", "/Thread"}
            or "/JS" in obj
            or "/XFA" in obj
        ):
            unsupported(tr("스크립트 또는 동적 PDF 콘텐츠"))
        if "/ByteRange" in obj or obj.get("/Type") == p.Name.Sig:
            unsupported(tr("전자서명"))
        if obj.get("/Type") == p.Name.Pages:
            # The pages are visited independently, not through the parent chain.
            return
        for key, value in list(obj.items()):
            if key in {
                "/Parent",
                "/P",
                "/Pg",
                "/Pages",
                "/Resources",
                "/Contents",
                "/AP",
                "/Metadata",
            }:
                continue
            if (
                key in {"/Dest", "/OpenAction"}
                or (key == "/D" and (action == "/GoTo" or context in {"named", "legacy"}))
                or context == "legacy"
            ) and isinstance(value, p.Array):
                if (new := _dest(value, placements)) is not None:
                    obj[key] = new
                    revision.mark(owner)
                continue
            ctx = (
                "legacy"
                if key == "/Dests" and obj.objgen == pdf.Root.objgen
                else "desttree"
                if key == "/Dests" or (context == "desttree" and key == "/Kids")
                else "namepairs"
                if context == "desttree" and key == "/Names"
                else "named"
                if context == "legacy"
                else ""
            )
            visit(value, owner, ctx)

    visit(pdf.Root, pdf.Root)
    for page in pdf.pages:
        visit(page.obj, page.obj)


def _structure_boxes(pdf, revision, placements):
    root = pdf.Root.get("/StructTreeRoot")
    if root is None:
        return
    seen_attrs, seen_elements = {}, set()

    def walk(elem, pg, owner):
        if isinstance(elem, p.Array):
            for child in elem:
                walk(child, pg, owner)
            return
        if not isinstance(elem, p.Dictionary):
            return
        if elem.is_indirect:
            if elem.objgen in seen_elements:
                return
            seen_elements.add(elem.objgen)
            owner = elem
        pg = elem.get("/Pg", pg)
        attrs = elem.get("/A")
        for attr in attrs if isinstance(attrs, p.Array) else [attrs]:
            if (
                not isinstance(attr, p.Dictionary)
                or attr.get("/O") != p.Name.Layout
                or "/BBox" not in attr
            ):
                continue
            place = placements.get(pg.objgen if pg is not None else None)
            if place is None and len(placements) == 1:
                place = next(iter(placements.values()))
            if place is None:
                unsupported(tr("태그의 페이지 위치"))
            if attr.is_indirect:
                prev = seen_attrs.get(attr.objgen)
                if prev is not None and prev != place:
                    unsupported(tr("서로 다른 페이지가 공유하는 레이아웃 태그"))
                if prev is not None:
                    continue
                seen_attrs[attr.objgen] = place
            attr.BBox = _coords(list(attr.BBox), place)
            revision.mark(
                attr
                if attr.is_indirect
                else attrs
                if getattr(attrs, "is_indirect", False)
                else owner
            )
        if "/K" in elem:
            walk(elem.K, pg, owner)

    walk(root, None, root)


def _page_patterns(page, place, rev):
    # Pattern matrices are relative to the initial page space, even inside q/cm.
    # A page-local copy avoids changing patterns shared with other pages or forms.
    resources = inherited(page.obj, "/Resources", p.Dictionary())
    patterns = resources.get("/Pattern")
    if not patterns:
        return
    used = set()
    for item in p.parse_content_stream(page, operators="SCN scn"):
        if (
            isinstance(item, p.ContentStreamInstruction)
            and len(item.operands)
            and isinstance(item.operands[-1], p.Name)
        ):
            used.add(str(item.operands[-1]))
    if not used:
        return
    for _, form in resources.get("/XObject", p.Dictionary()).items():
        if form.get("/Subtype") == p.Name.Form and "/Resources" not in form:
            unsupported(tr("페이지의 패턴을 상속하는 Form"))
    local = p.Dictionary(patterns)
    for name in used:
        if name not in patterns:
            unsupported(tr("참조가 없는 페이지 패턴"))
        old = patterns[name]
        if isinstance(old, p.Stream):
            new = rev.mark(rev.pdf.make_stream(old.read_raw_bytes(), p.Dictionary(old.stream_dict)))
        else:
            new = rev.mark(rev.pdf.make_indirect(p.Dictionary(old)))
        a, b, c, d, e, f = map(float, old.get("/Matrix", (1, 0, 0, 1, 0, 0)))
        s = place.scale
        new.Matrix = numbers((a * s, b * s, c * s, d * s, e * s + place.tx, f * s + place.ty))
        local[name] = new
    copy = p.Dictionary(resources)
    copy.Pattern = local
    page.obj.Resources = copy


def _field_size(annot, pdf, place, rev, fields):
    owner = annot if "/FT" in annot or "/Parent" not in annot else annot.Parent
    if inherited(owner, "/FT") not in (p.Name.Tx, p.Name.Ch):
        return
    if not owner.is_indirect:
        unsupported(tr("직접 객체로 저장된 텍스트 양식"))
    previous = fields.get(owner.objgen)
    if previous is not None:
        if previous != place.scale:
            unsupported(tr("배율이 다른 페이지가 공유하는 입력 양식"))
        return
    fields[owner.objgen] = place.scale
    da = inherited(owner, "/DA", pdf.Root.get("/AcroForm", {}).get("/DA"))
    if da is None:
        unsupported(tr("글꼴 정보가 없는 입력 양식"))
    tokens = []
    changed = False
    for item in p.parse_content_stream(pdf.make_stream(bytes(da))):
        if str(item.operator) == "Tf" and len(item.operands) == 2 and float(item.operands[1]) != 0:
            font, size = item.operands
            item = p.ContentStreamInstruction(
                [font, Decimal(num(float(size) * place.scale))], item.operator
            )
            changed = True
        elif str(item.operator) not in {"g", "rg", "k", "G", "RG", "K", "Tf"}:
            unsupported(tr("사용자 정의 텍스트 양식 모양"))
        tokens.append(item)
    if changed:
        owner.DA = p.String(p.unparse_content_stream(tokens))
        rev.mark(owner)


def _page(page, geo, place, rev, annotations, fields):
    obj = page.obj
    if any(k in obj for k in ("/VP", "/B", "/SeparationInfo", "/PresSteps", "/PieceInfo")):
        unsupported(tr("측정·기사·별색 분판 또는 응용 프로그램 전용 페이지"))
    depth = 0
    for instruction in p.parse_content_stream(page, operators="q Q"):
        depth += 1 if str(instruction.operator) == "q" else -1
        if depth < 0:
            unsupported(tr("불완전한 PDF 그래픽 상태"))
    if depth:
        unsupported(tr("불완전한 PDF 그래픽 상태"))
    _page_patterns(page, place, rev)
    if "/UserUnit" in obj:
        del obj["/UserUnit"]
    s, tx, ty = place.scale, place.tx, place.ty
    crop = geo.crop
    prefix = f"q\n{num(s)} 0 0 {num(s)} {num(tx)} {num(ty)} cm\n"
    left, bottom, right, top = crop
    prefix += f"{num(left)} {num(bottom)} {num(right - left)} {num(top - bottom)} re\n"
    # Keep genuine bleed outside the new visible sheet. Exclude hidden artwork
    # from any white margins introduced inside the sheet.
    sheet = place.sheet
    ml, mb, mr, mt = place.box(geo.media)
    media = (
        (min(0, ml), min(0, mb), max(sheet[2], mr), max(sheet[3], mt))
        if geo.media != crop
        else sheet
    )
    if media != sheet:
        for x, y, w, h in (
            (media[0], media[1], -media[0], media[3] - media[1]),
            (sheet[2], media[1], media[2] - sheet[2], media[3] - media[1]),
            (0, media[1], sheet[2], -media[1]),
            (0, sheet[3], sheet[2], media[3] - sheet[3]),
        ):
            if w > 0 and h > 0:
                prefix += f"{num((x - tx) / s)} {num((y - ty) / s)} {num(w / s)} {num(h / s)} re\n"
    prefix += "W n\n"
    contents = obj.get("/Contents")
    streams = (
        list(contents)
        if isinstance(contents, p.Array)
        else ([contents] if contents is not None else [])
    )
    if not all(isinstance(v, p.Stream) and v.is_indirect for v in streams):
        unsupported(tr("PDF 콘텐츠 스트림"))
    obj.Contents = p.Array([rev.stream(prefix.encode()), *streams, rev.stream(b"\nQ\n")])
    obj.MediaBox, obj.CropBox = numbers(media), numbers(sheet)
    for key in ("/BleedBox", "/TrimBox", "/ArtBox"):
        if key in obj:
            old = box_values(obj[key])
            if old == crop:
                box = sheet
            elif old == geo.media:
                box = media
            else:
                box = place.box(old)
                if not (
                    media[0] <= box[0] < box[2] <= media[2]
                    and media[1] <= box[1] < box[3] <= media[3]
                ):
                    unsupported(tr("새 용지 경계를 벗어나는 도련·재단 상자"))
            obj[key] = numbers(box)
    rev.mark(obj)
    annots = obj.get("/Annots", [])
    for annot in annots:
        if annot.is_indirect:
            if annot.objgen in annotations:
                unsupported(tr("여러 페이지에서 공유하는 주석"))
            annotations.add(annot.objgen)
        if annot.get("/Subtype") == p.Name.Widget:
            _field_size(annot, rev.pdf, place, rev, fields)
        rect = (
            box_values(annot.Rect)
            if "/Rect" in annot and list(annot.Rect) != [0, 0, 0, 0]
            else None
        )
        if rect and any(
            (rect[0] < crop[0], rect[1] < crop[1], rect[2] > crop[2], rect[3] > crop[3])
        ):
            # Padding must not reveal a hit target hidden outside the old CropBox.
            x0, y0, x1, y1 = place.box(rect)
            clipped = (max(0, x0), max(0, y0), min(sheet[2], x1), min(sheet[3], y1))
            source_visible = place.box(crop)
            if (
                clipped[0] < clipped[2]
                and clipped[1] < clipped[3]
                and any(
                    (
                        clipped[0] < source_visible[0] - 0.000001,
                        clipped[1] < source_visible[1] - 0.000001,
                        clipped[2] > source_visible[2] + 0.000001,
                        clipped[3] > source_visible[3] + 0.000001,
                    )
                )
            ):
                unsupported(tr("원본 표시 영역 밖에 숨겨진 주석"))
        _annotation(annot, place)
        rev.mark(
            annot if annot.is_indirect else annots if getattr(annots, "is_indirect", False) else obj
        )


def _xref_location(entry):
    return entry.type, entry.offset, entry.obj_stream_number, entry.obj_stream_index


def _refresh_thumbnails(pdf, pages, rev, laid_out):
    import zlib

    from PIL import Image

    from .pdf import render_preview

    for index in pages:
        page = pdf.pages[index].obj
        edge = max(16, min(256, max(int(page.Thumb.Width), int(page.Thumb.Height))))
        preview = render_preview(laid_out, edge, index)
        with Image.open(io.BytesIO(preview)) as source, source.convert("RGB") as thumb:
            stream = rev.stream(zlib.compress(thumb.tobytes(), 1))
            stream.Filter, stream.ColorSpace = p.Name.FlateDecode, p.Name.DeviceRGB
            stream.Type, stream.Subtype = p.Name.XObject, p.Name.Image
            stream.Width, stream.Height, stream.BitsPerComponent = thumb.width, thumb.height, 8
            page.Thumb = stream


def layout_pdf(source: bytes, paper: Paper, colors=None) -> bytes:
    try:
        with p.Pdf.open(
            io.BytesIO(source), attempt_recovery=False, inherit_page_attributes=False
        ) as pdf:
            if pdf.is_encrypted:
                unsupported(tr("암호화 PDF"))
            _check_signatures(pdf)
            if pdf.Root.get("/Perms") is not None or pdf.Root.get("/Threads") is not None:
                unsupported(tr("문서 권한·기사 스레드"))
            locations = {key: _xref_location(entry) for key, entry in pdf.get_xref_table().items()}
            thumbnails = [i for i, page in enumerate(pdf.pages) if "/Thumb" in page.obj]
            rev = Revision(pdf, source)
            placements = {}
            annotations = set()
            fields = {}
            for page in pdf.pages:
                geo = PageGeometry.read(page.obj)
                place = geo.place(paper)
                placements[page.obj.objgen] = place
                _page(page, geo, place, rev, annotations, fields)
            if not placements:
                raise CompressionError(tr("페이지가 없는 PDF입니다."))
            _document_coordinates(pdf, rev, placements)
            _structure_boxes(pdf, rev, placements)
            if colors is not None:
                from .print_color import convert_pdf_colors

                convert_pdf_colors(pdf, rev, colors)
            if pdf.get_warnings():
                unsupported(tr("복구가 필요한 PDF"))
            result = rev.finish()
            if thumbnails:
                _refresh_thumbnails(pdf, thumbnails, rev, result)
                result = rev.finish()
            if not result.startswith(source):
                unsupported(tr("원본 PDF 바이트"))
        with p.Pdf.open(
            io.BytesIO(result), attempt_recovery=False, inherit_page_attributes=False
        ) as saved:
            if len(saved.pages) != len(placements) or saved.get_warnings():
                unsupported(tr("저장한 PDF의 페이지 트리"))
            active = saved.get_xref_table()
            for key, location in locations.items():
                if key not in rev.changed and (
                    key not in active or _xref_location(active[key]) != location
                ):
                    unsupported(tr("보존 대상 PDF 객체의 교차 참조"))
            for page in saved.pages:
                w, h = PageGeometry.read(page.obj).points
                if (
                    abs(w / PT_PER_MM - paper.width_mm) > 0.00001
                    or abs(h / PT_PER_MM - paper.height_mm) > 0.00001
                ):
                    unsupported(tr("저장한 PDF의 페이지 치수"))
        return result
    except (p.PdfError, p.PasswordError) as exc:
        raise CompressionError(
            tr("PDF를 복구 없이 열 수 없습니다. 암호·파일 상태를 확인하세요.")
        ) from exc
