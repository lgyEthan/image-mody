import io
from pathlib import Path

import pikepdf as p
import pytest
from PIL import Image, ImageChops, ImageCms

from image_mody.imaging import probe
from image_mody.models import CompressionError
from image_mody.paper import PT_PER_MM, PageGeometry, Paper
from image_mody.pdf import render_preview
from image_mody.print_color import SRGB, ColorChoice
from image_mody.print_pdf import layout_pdf
from image_mody.service import save_print


def document(pdf, stream=False):
    out = io.BytesIO()
    pdf.save(
        out,
        object_stream_mode=p.ObjectStreamMode.generate if stream else p.ObjectStreamMode.disable,
        fix_metadata_version=False,
    )
    return out.getvalue()


@pytest.mark.parametrize("stream", [True, False])
def test_incremental_poster_keeps_original_objects(stream):
    with p.Pdf.new() as pdf:
        page = pdf.add_blank_page()
        page.MediaBox = page.CropBox = page.TrimBox = page.BleedBox = [0, 8.250051, 1190.25, 1692]
        page.Contents = pdf.make_stream(b"0 0 1 rg 50 70 80 40 re f")
        pdf.docinfo.Title = "Document title"
        profile = pdf.make_stream(SRGB)
        profile.N = 3
        pdf.Root.OutputIntents = [p.Dictionary(DestOutputProfile=profile, S=p.Name.GTS_PDFA1)]
        pdf.Root.Metadata = pdf.make_stream(b'<x:xmpmeta xmlns:x="adobe:ns:meta/"/>')
        pdf.Root.Metadata.Type, pdf.Root.Metadata.Subtype = p.Name.Metadata, p.Name.XML
        src = document(pdf, stream)
    result = layout_pdf(src, Paper(841, 1189))
    assert result.startswith(src)
    with (
        p.open(io.BytesIO(src)) as before,
        p.open(io.BytesIO(result), attempt_recovery=False) as after,
    ):
        a, b = before.pages[0], after.pages[0]
        assert not after.get_warnings()
        assert a.obj.objgen == b.obj.objgen and a.Contents.objgen == b.Contents[1].objgen
        assert a.Contents.read_raw_bytes() == b.Contents[1].read_raw_bytes()
        assert bytes(after.trailer.ID[0]) == bytes(before.trailer.ID[0])
        assert bytes(after.trailer.ID[1]) != bytes(before.trailer.ID[1])
        assert before.docinfo.unparse(resolved=True) == after.docinfo.unparse(resolved=True)
        assert after.Root.OutputIntents[0].DestOutputProfile.read_bytes() == SRGB
        assert before.Root.Metadata.read_raw_bytes() == after.Root.Metadata.read_raw_bytes()
        assert b"2.001718665405 0 0 2.001718665405" in b.Contents[0].read_bytes()
        for box in (b.mediabox, b.cropbox, b.trimbox, b.bleedbox):
            assert list(map(float, box)) == pytest.approx([0, 0, 841 * PT_PER_MM, 1189 * PT_PER_MM])
        old, new = before.get_xref_table(), after.get_xref_table()
        assert [key for key, entry in old.items() if str(entry) != str(new[key])] == [a.obj.objgen]
    assert layout_pdf(result, Paper(210, 297)).startswith(result)


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_rotation_units_inheritance_and_distinct_boxes(tmp_path, rotation):
    with p.Pdf.new() as pdf:
        page = pdf.add_blank_page()
        page.obj.Parent.MediaBox = [-30, 0, 180, 350]
        del page.obj["/MediaBox"]
        page.obj.Parent.CropBox = [-10, 10, 150, 330]
        page.obj.Parent.Rotate = rotation
        page.UserUnit = 2
        page.TrimBox = [0, 12, 148, 320]
        src = document(pdf)
    path = tmp_path / "rotated.pdf"
    path.write_bytes(src)
    expected = (640, 320) if rotation in (90, 270) else (320, 640)
    assert probe(path).page_sizes == (expected,)
    paper = Paper(125, 205, 1, 0.02, -0.04)
    with p.open(io.BytesIO(src)) as before, p.open(io.BytesIO(layout_pdf(src, paper))) as after:
        old = PageGeometry.read(before.pages[0].obj)
        place = old.place(paper)
        new = after.pages[0]
        assert PageGeometry.read(new.obj).points == pytest.approx(
            (125 * PT_PER_MM, 205 * PT_PER_MM)
        )
        assert list(map(float, new.trimbox)) == pytest.approx(place.box((0, 12, 148, 320)))
        assert new.obj.get("/UserUnit", 1) == 1
        left, bottom, right, top = place.box(old.crop)
        w, h = place.sheet[2:]
        x, y = {
            0: (left, h - top),
            90: (bottom, left),
            180: (w - right, bottom),
            270: (h - top, w - right),
        }[rotation]
        desired = paper.frame(*(v / PT_PER_MM for v in expected))
        assert (x / PT_PER_MM, y / PT_PER_MM) == pytest.approx(desired[:2], abs=1e-8)


def test_links_bookmarks_widget_and_original_appearance():
    with p.Pdf.new() as pdf:
        page = pdf.add_blank_page(page_size=(100, 200))
        target = pdf.add_blank_page(page_size=(200, 100))
        link = pdf.make_indirect(
            p.Dictionary(
                Type=p.Name.Annot,
                Subtype=p.Name.Link,
                Rect=[10, 20, 40, 35],
                QuadPoints=[10, 35, 40, 35, 10, 20, 40, 20],
                BS=p.Dictionary(W=1, D=[2, 3]),
                A=p.Dictionary(S=p.Name.URI, URI="https://example.org/article"),
            )
        )
        to = pdf.make_indirect(
            p.Dictionary(
                Type=p.Name.Annot,
                Subtype=p.Name.Link,
                Rect=[50, 20, 80, 35],
                Dest=[target.obj, p.Name.XYZ, 15, 75, 2],
            )
        )
        app = pdf.make_stream(b"0 g 0 0 10 10 re f")
        app.Type, app.Subtype, app.BBox = p.Name.XObject, p.Name.Form, [0, 0, 10, 10]
        field = pdf.make_indirect(
            p.Dictionary(FT=p.Name.Tx, T="Author", V="A. Author", DA=p.String(b"/F1 9 Tf 0 g"))
        )
        widget = pdf.make_indirect(
            p.Dictionary(
                Type=p.Name.Annot,
                Subtype=p.Name.Widget,
                Rect=[5, 5, 80, 15],
                Parent=field,
                AP=p.Dictionary(N=app),
                P=page.obj,
            )
        )
        field.Kids = [widget]
        pdf.Root.AcroForm = p.Dictionary(
            Fields=[field],
            DR=p.Dictionary(
                Font=p.Dictionary(
                    F1=p.Dictionary(
                        Type=p.Name.Font, Subtype=p.Name.Type1, BaseFont=p.Name.Helvetica
                    )
                )
            ),
        )
        page.Annots = [link, to, widget]
        pdf.Root.Names = p.Dictionary(
            Dests=p.Dictionary(
                Names=[
                    p.String("figure"),
                    p.Dictionary(D=[target.obj, p.Name.FitR, 5, 10, 135, 70]),
                ]
            )
        )
        pdf.Root.OpenAction = p.Dictionary(S=p.Name.GoTo, D=[page.obj, p.Name.FitH, 150])
        src = document(pdf, True)
    paper = Paper(100, 200)
    with p.open(io.BytesIO(src)) as before, p.open(io.BytesIO(layout_pdf(src, paper))) as after:
        first, second = (PageGeometry.read(page.obj).place(paper) for page in before.pages)
        link, to, widget = after.pages[0].Annots
        assert str(link.A.URI) == "https://example.org/article"
        assert list(map(float, link.Rect)) == pytest.approx(first.box([10, 20, 40, 35]))
        assert list(map(float, link.QuadPoints[:2])) == pytest.approx(first.point(10, 35))
        assert list(map(float, link.BS.D)) == pytest.approx([2 * first.scale, 3 * first.scale])
        assert list(map(float, to.Dest[2:])) == pytest.approx(
            [*second.point(15, 75), 2 / second.scale]
        )
        assert list(map(float, after.Root.Names.Dests.Names[1].D[2:])) == pytest.approx(
            second.box([5, 10, 135, 70])
        )
        assert float(after.Root.OpenAction.D[2]) == pytest.approx(first.point(0, 150)[1])
        assert widget.AP.N.objgen == before.pages[0].Annots[2].AP.N.objgen
        assert widget.AP.N.read_raw_bytes() == before.pages[0].Annots[2].AP.N.read_raw_bytes()
        assert widget.Parent.objgen == after.Root.AcroForm.Fields[0].objgen
        assert str(widget.Parent.V) == "A. Author"
        assert float(bytes(widget.Parent.DA).split()[1]) == pytest.approx(9 * first.scale)


def test_page_pattern_uses_the_new_page_coordinate_system():
    with p.Pdf.new() as pdf:
        page = pdf.add_blank_page(page_size=(72, 72))
        pattern = pdf.make_stream(b"0 0 1 rg 0 0 6 10 re f")
        for key, val in dict(
            Type=p.Name.Pattern,
            PatternType=1,
            PaintType=1,
            TilingType=1,
            BBox=[0, 0, 10, 10],
            XStep=10,
            YStep=10,
            Resources=p.Dictionary(),
        ).items():
            pattern["/" + key] = val
        page.Resources = p.Dictionary(Pattern=p.Dictionary(P1=pattern))
        page.Contents = pdf.make_stream(b"/Pattern cs /P1 scn 0 0 72 72 re f")
        src = document(pdf)
    actual = layout_pdf(src, Paper(50.8, 50.8))
    with (
        Image.open(io.BytesIO(render_preview(src, 144))) as a,
        Image.open(io.BytesIO(render_preview(actual, 144))) as b,
    ):
        assert not ImageChops.difference(a, b).getbbox()


@pytest.mark.parametrize("feature", ["script", "signature", "measure", "encrypted"])
def test_unsafe_layout_never_publishes_partial_pdf(tmp_path, feature):
    with p.Pdf.new() as pdf:
        page = pdf.add_blank_page()
        if feature == "measure":
            page.VP = [p.Dictionary(Type=p.Name.Viewport)]
        if feature == "script":
            pdf.Root.OpenAction = p.Dictionary(S=p.Name.JavaScript, JS=p.String("this.pageNum = 0"))
        if feature == "signature":
            pdf.Root.Perms = p.Dictionary(
                DocMDP=pdf.make_indirect(p.Dictionary(Type=p.Name.Sig, ByteRange=[0, 1, 3, 4]))
            )
        path = tmp_path / "original.pdf"
        pdf.save(
            path,
            encryption=p.Encryption(owner="owner", user="") if feature == "encrypted" else False,
        )
    from image_mody.models import Asset

    with pytest.raises(CompressionError):
        save_print(Asset(path, "PDF", path.stat().st_size), Paper(841, 1189), tmp_path / "output")
    assert not (tmp_path / "output").exists()


def test_photo_pixel_identity_density_padding_and_collision(png, tmp_path):
    photo = probe(png)
    folder = tmp_path / "export"
    paper = Paper(210, 297)
    a = save_print(photo, paper, folder, output="tiff")
    b = save_print(photo, paper, folder, output="tiff")
    assert a.output != b.output
    assert len(list(folder.iterdir())) == 2
    with Image.open(png) as original, Image.open(a.output) as printed:
        assert printed.info["icc_profile"] == original.info["icc_profile"]
        assert printed.width == original.width
        assert printed.size[0] / printed.info["dpi"][0] * 25.4 == pytest.approx(210)
        assert printed.size[1] / printed.info["dpi"][1] * 25.4 == pytest.approx(297)
        top = round((297 - 140) / 2 * (original.width / 210))
        assert (
            printed.crop((0, top, original.width, top + original.height)).tobytes()
            == original.tobytes()
        )


def test_jpeg_placed_without_reencoding_or_double_orientation(tmp_path):
    source = tmp_path / "original.jpg"
    image = Image.new("RGB", (96, 48), "white")
    image.paste("red", (0, 0, 36, 36))
    exif = Image.Exif()
    exif[274] = 6
    image.save(source, exif=exif, icc_profile=SRGB, dpi=(100, 100))
    result = save_print(probe(source), Paper(50, 100), tmp_path)
    with p.open(result.output) as pdf:
        xobject = pdf.pages[0].Resources.XObject.Im0
        assert xobject.read_raw_bytes() == source.read_bytes()
        assert xobject.ColorSpace[1].read_bytes() == SRGB
        assert (xobject.Width, xobject.Height) == (96, 48)
    with Image.open(io.BytesIO(render_preview(result.output, 192))) as shown:
        assert shown.getpixel((82, 15))[0] > 200 and shown.getpixel((82, 15))[1] < 50
        assert shown.getpixel((8, 15))[1] > 200


def test_color_conversion_uses_profiles_and_preserves_alpha(tmp_path):
    src = tmp_path / "masked.png"
    im = Image.new("RGBA", (20, 10), (61, 200, 13, 38))
    im.save(src)
    with pytest.raises(CompressionError, match="ICC"):
        save_print(probe(src), Paper(50, 25), tmp_path, colors=ColorChoice("srgb"))
    result = save_print(
        probe(src), Paper(50, 25), tmp_path, colors=ColorChoice("srgb", assume_srgb=True)
    )
    with p.open(result.output) as pdf:
        paint = pdf.pages[0].Resources.XObject.Im0
        assert paint.SMask.read_bytes() == bytes([38]) * 200
        assert paint.ColorSpace[1].read_bytes() == SRGB
    wrong = tmp_path / "ink.icc"
    wrong.write_bytes(SRGB)
    with pytest.raises(CompressionError, match="채널"):
        save_print(probe(src), Paper(50, 25), tmp_path, colors=ColorChoice("cmyk", wrong))


def test_pdf_color_changes_paint_and_preserves_text_paths_and_pixels(pdf_file):
    src = pdf_file.read_bytes()
    result = layout_pdf(src, Paper(210, 297), ColorChoice("srgb", assume_srgb=True))
    assert result.startswith(src)
    with p.open(io.BytesIO(result)) as pdf:
        page = pdf.pages[0]
        assert b"Publication text 123" in page.Contents.read_bytes()
        assert b" Tj" in page.Contents.read_bytes()
        image = page.Resources.XObject.Im0
        assert (image.Width, image.Height) == (720, 480)
        assert image.ColorSpace[1].read_bytes() == SRGB
        assert page.Resources.ColorSpace.ImageModyPrintICC[1].read_bytes() == SRGB


def test_cmyk_matches_independent_lcms_reference_when_system_press_icc_available(tmp_path):
    profile = Path("/System/Library/ColorSync/Profiles/Generic CMYK Profile.icc")
    if not profile.exists():
        pytest.skip("No system press profile on this host")
    src = tmp_path / "sample.png"
    im = Image.new("RGB", (30, 20), (62, 125, 218))
    im.save(src, icc_profile=SRGB)
    choice = ColorChoice("cmyk", profile)
    result = save_print(probe(src), Paper(30, 20), tmp_path, output="tiff", colors=choice)
    ref = ImageCms.profileToProfile(
        im,
        io.BytesIO(SRGB),
        str(profile),
        renderingIntent=1,
        outputMode="CMYK",
        flags=ImageCms.Flags.BLACKPOINTCOMPENSATION,
    )
    with Image.open(result.output) as actual:
        assert actual.mode == "CMYK" and actual.tobytes() == ref.tobytes()
        assert actual.info["icc_profile"] == profile.read_bytes()
    to_rgb = save_print(probe(result.output), Paper(30, 20), tmp_path, colors=ColorChoice("srgb"))
    with p.open(to_rgb.output) as pdf:
        assert pdf.pages[0].Resources.XObject.Im0.ColorSpace[1].N == 3


@pytest.mark.parametrize("fmt,ext", [("PNG", "png"), ("JPEG", "jpg"), ("TIFF", "tif")])
def test_native_photo_preserves_encoded_pixels_tags_and_fractional_print_density(
    tmp_path, fmt, ext
):
    source = tmp_path / f"input.{ext}"
    original = Image.new("RGB", (160, 120), (39, 86, 145))
    exif = Image.Exif()
    exif[315] = "Test author"
    original.save(source, fmt, dpi=(300, 300), icc_profile=SRGB, exif=exif)
    before = source.read_bytes()
    width = 137.25
    paper = Paper(width, width * 0.75)
    saved = save_print(probe(source), paper, tmp_path / "out", output="photo").output
    assert source.read_bytes() == before and saved.suffix == source.suffix
    with Image.open(saved) as out, Image.open(source) as initial:
        assert out.tobytes() == initial.tobytes() and out.info["icc_profile"] == SRGB
        assert out.getexif()[315] == "Test author"
        if fmt == "TIFF":
            assert out.tag_v2[273] == initial.tag_v2[273]
        if fmt == "JPEG":
            assert saved.read_bytes().split(b"\xff\xda", 1)[1] == before.split(b"\xff\xda", 1)[1]
    a = probe(saved)
    assert a.width * 25.4 / a.dpi_x == pytest.approx(width, abs=0.04)


def test_color_converts_shared_images_and_nested_forms_and_preserves_fonts(tmp_path, photo):
    from conftest import make_pdf

    for nested in (True, False):
        path = make_pdf(tmp_path / "paint.pdf", photo, nested=nested, shared=not nested)
        result = layout_pdf(
            path.read_bytes(), Paper(210, 297), ColorChoice("srgb", assume_srgb=True)
        )
        with p.open(io.BytesIO(result)) as doc:
            pg = doc.pages[0]
            res = pg.Resources.XObject.Fm0.Resources if nested else pg.Resources
            assert res.XObject.Im0.ColorSpace[1].read_bytes() == SRGB
            assert pg.Resources.Font.F1.BaseFont == p.Name.Helvetica


def test_unsupported_color_features_leave_no_output(tmp_path):
    with p.Pdf.new() as pdf:
        page = pdf.add_blank_page()
        page.Group = p.Dictionary(S=p.Name.Transparency, CS=p.Name.DeviceRGB)
        path = tmp_path / "blend.pdf"
        pdf.save(path)
    with pytest.raises(CompressionError, match="투명도"):
        save_print(
            probe(path),
            Paper(841, 1189),
            tmp_path / "out",
            colors=ColorChoice("srgb", assume_srgb=True),
        )
    assert not (tmp_path / "out").exists()


@pytest.mark.parametrize("orientation", list(range(2, 9)))
def test_tiff_mirrors_and_rotations_are_applied_only_once(tmp_path, orientation):
    source = tmp_path / "oriented.tiff"
    image = Image.new("RGB", (96, 48), "white")
    image.paste("red", (0, 0, 30, 30))
    exif = Image.Exif()
    exif[274] = orientation
    image.save(source, exif=exif, dpi=(100, 100))
    transpose = (
        Image.Transpose.FLIP_LEFT_RIGHT,
        Image.Transpose.ROTATE_180,
        Image.Transpose.FLIP_TOP_BOTTOM,
        Image.Transpose.TRANSPOSE,
        Image.Transpose.ROTATE_270,
        Image.Transpose.TRANSVERSE,
        Image.Transpose.ROTATE_90,
    )
    expected = image.transpose(transpose[orientation - 2])
    asset = probe(source)
    assert asset.pixel_size == expected.size
    paper = Paper(*(v * 25.4 / 96 for v in expected.size))
    out = save_print(asset, paper, tmp_path)
    with Image.open(io.BytesIO(render_preview(out.output, 96))) as rendered:
        for fx, fy in ((0.14, 0.14), (0.86, 0.14), (0.14, 0.86), (0.86, 0.86)):
            xy = (int(expected.width * fx), int(expected.height * fy))
            assert rendered.getpixel(xy)[:3] == expected.getpixel(xy)
    native = save_print(asset, paper, tmp_path, output="photo")
    recorded = probe(native.output)
    assert recorded.dpi_x == pytest.approx(96) and recorded.pixel_size == expected.size
