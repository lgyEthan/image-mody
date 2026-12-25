from __future__ import annotations

import io
import random

import pikepdf
import pypdfium2
import pytest
from conftest import make_pdf
from pikepdf import Array, Dictionary, Name
from PIL import Image

from image_mody.imaging import probe
from image_mody.models import CompressionError, Settings
from image_mody.pdf import PDFIUM_LOCK, compress_pdf, merge_pdf, raster_report, render_preview


def text_content(data: bytes) -> str:
    with PDFIUM_LOCK, pypdfium2.PdfDocument(data) as pdf:
        return pdf[0].get_textpage().get_text_range()


def test_pdf_resizes_images_but_retains_text_and_page_size(pdf_file):
    original = pdf_file.read_bytes()
    result = compress_pdf(pdf_file, Settings(target_dpi=150))
    assert len(result.data) < len(original) * 0.3
    assert "Publication text 123" in text_content(result.data)
    with pikepdf.Pdf.open(io.BytesIO(result.data)) as pdf:
        assert tuple(pdf.pages[0].mediabox) == (0, 0, 360, 360)
        image = pdf.pages[0].Resources.XObject.Im0
        assert (int(image.Width), int(image.Height)) == (450, 300)
    assert result.dpi_x == pytest.approx(150)


@pytest.mark.parametrize("nested,inherited", [(True, False), (False, True)])
def test_form_and_inherited_resources(photo, tmp_path, nested, inherited):
    path = make_pdf(tmp_path / "form.pdf", photo, nested=nested, inherited=inherited)
    result = compress_pdf(path, Settings(target_dpi=100))
    assert result.dpi_x == pytest.approx(100, abs=1)
    assert "Publication text 123" in text_content(result.data)


def test_shared_image_uses_largest_rotated_placement(photo, tmp_path):
    path = make_pdf(tmp_path / "shared.pdf", photo, shared=True)
    result = compress_pdf(path, Settings(target_dpi=100))
    with pikepdf.Pdf.open(io.BytesIO(result.data)) as pdf:
        image = pdf.pages[0].Resources.XObject.Im0
        assert image.Width == 400  # 288 pt placement = 4 inches
        assert image.Height in (266, 267)
    assert result.dpi_x == pytest.approx(100, abs=1)


def test_transparency_mask_untouched(photo, tmp_path):
    path = make_pdf(tmp_path / "masked.pdf", photo, mask=True)
    result = compress_pdf(path, Settings(target_dpi=72, content="artwork"))
    with pikepdf.Pdf.open(path) as original, pikepdf.Pdf.open(io.BytesIO(result.data)) as output:
        old = original.pages[0].Resources.XObject.Im0
        new = output.pages[0].Resources.XObject.Im0
        assert (new.Width, new.Height) == (old.Width, old.Height)
        assert new.read_bytes() == old.read_bytes()
        assert new.SMask.read_bytes() == old.SMask.read_bytes()
    assert any("보존" in warning for warning in result.warnings)


def test_mask_photo_encoding_keeps_alpha_and_the_pixel_grid(photo, tmp_path):
    path = make_pdf(tmp_path / "masked.pdf", photo, mask=True)
    result = compress_pdf(path, Settings(target_dpi=72))
    with pikepdf.Pdf.open(path) as original, pikepdf.Pdf.open(io.BytesIO(result.data)) as output:
        old = original.pages[0].Resources.XObject.Im0
        new = output.pages[0].Resources.XObject.Im0
        assert new.Filter == Name.DCTDecode
        assert (new.Width, new.Height) == (old.Width, old.Height)
        assert new.SMask.read_bytes() == old.SMask.read_bytes()
    assert "투명도 마스크 1개 유지" in result.details


def test_report_distinguishes_two_placements_and_rasterized_pdf_has_one_image(photo, tmp_path):
    path = make_pdf(tmp_path / "shared.pdf", photo, shared=True)
    rows, notes = raster_report(path)
    assert not notes and len(rows) == 2
    assert rows[0].object_name == rows[1].object_name
    assert [row.dpi_x for row in rows] == pytest.approx([240, 180])
    with pikepdf.Pdf.open(path, allow_overwriting_input=True) as original:
        page = original.pages[0]
        page.CropBox = [30, 12, 318, 228]
        page.Rotate = 90
        page.UserUnit = 2
        original.save(path, min_version="1.6")
    result = compress_pdf(path, Settings(target_dpi=300, rasterize_pdf=True))
    with pikepdf.Pdf.open(io.BytesIO(result.data)) as output:
        page = output.pages[0]
        assert list(map(float, page.MediaBox)) == [0, 0, 432, 576]
        assert len(page.Resources.XObject) == 1
        image = page.Resources.XObject.Im0
        assert (image.Width, image.Height) == (1800, 2400)
    assert not text_content(result.data).strip()


def test_pdf_size_target_and_failure(pdf_file):
    result = compress_pdf(pdf_file, Settings(mode="size", max_bytes=20000, min_quality=60))
    assert result.target_met
    assert result.size_bytes <= 20000
    assert "Publication text 123" in text_content(result.data)
    # An incompressible, valid PDF comment is document content, not image DPI.
    # Preserving it makes a 1 KiB cap truly impossible even at one-pixel images.
    with pikepdf.Pdf.open(pdf_file, allow_overwriting_input=True) as pdf:
        content = pdf.pages[0].Contents.read_bytes()
        content += b"\n%" + random.Random(7).randbytes(8192).hex().encode() + b"\n"
        pdf.pages[0].Contents = pdf.make_stream(content)
        pdf.save(pdf_file)
    impossible = compress_pdf(pdf_file, Settings(mode="size", max_bytes=1024))
    assert not impossible.target_met


def test_vector_only_pdf_has_no_invented_dpi(tmp_path):
    path = tmp_path / "vector.pdf"
    with pikepdf.Pdf.new() as pdf:
        page = pdf.add_blank_page()
        page.Contents = pdf.make_stream(b"0 0 1 rg 10 10 300 300 re f")
        pdf.save(path)
    result = compress_pdf(path, Settings())
    assert result.dpi_x is None
    assert result.dpi_y is None
    assert render_preview(result.data).startswith(b"\x89PNG")


def test_merge_all_frames_in_order_and_keep_print_size(tmp_path):
    path = tmp_path / "frames.tiff"
    images = [Image.new("RGB", (300, 600), "red"), Image.new("RGB", (300, 600), "blue")]
    images[0].save(path, save_all=True, append_images=images[1:], dpi=(300, 300))
    result = merge_pdf([probe(path)], Settings(target_dpi=150))
    with pikepdf.Pdf.open(io.BytesIO(result.data)) as pdf:
        assert len(pdf.pages) == 2
        assert tuple(pdf.pages[0].mediabox) == (0, 0, 72, 144)
    with Image.open(io.BytesIO(render_preview(result.data, edge=100, page_number=0))) as im:
        assert im.getpixel((25, 50))[0] > 240
    with Image.open(io.BytesIO(render_preview(result.data, edge=100, page_number=1))) as im:
        assert im.getpixel((25, 50))[2] > 240


def test_merged_pdf_cap_applies_to_entire_document(png):
    result = merge_pdf(
        [probe(png), probe(png)], Settings(mode="size", max_bytes=30000, min_quality=60)
    )
    assert result.target_met
    assert result.pages == 2
    assert result.size_bytes <= 30000


def test_encrypted_pdf_not_silently_decrypted(tmp_path):
    path = tmp_path / "encrypted.pdf"
    with pikepdf.Pdf.new() as pdf:
        pdf.add_blank_page()
        pdf.save(path, encryption=pikepdf.Encryption(owner="owner", user=""))
    with pytest.raises(CompressionError, match="암호"):
        probe(path)


def test_signed_pdf_refused(tmp_path):
    path = tmp_path / "signed.pdf"
    with pikepdf.Pdf.new() as pdf:
        pdf.add_blank_page()
        pdf.Root.TestSignature = pdf.make_indirect(
            Dictionary(Type=Name.Sig, ByteRange=[0, 1, 2, 3])
        )
        pdf.save(path)
    with pytest.raises(CompressionError, match="서명"):
        compress_pdf(path, Settings())


def test_pdf_nonimage_content_and_document_features_survive(pdf_file, tmp_path):
    path = tmp_path / "annotated.pdf"
    with pikepdf.Pdf.open(pdf_file) as pdf:
        pdf.docinfo["/Title"] = "Research figure"
        pdf.Root.AcroForm = Dictionary(Fields=Array([]))
        with pdf.open_outline() as outline:
            outline.root.append(pikepdf.OutlineItem("Chapter", 0))
        page = pdf.pages[0]
        page.Rotate = 90
        page.CropBox = [10, 10, 350, 350]
        page.Annots = [
            pdf.make_indirect(
                Dictionary(
                    Type=Name.Annot,
                    Subtype=Name.Text,
                    Rect=[20, 20, 40, 40],
                    Contents="Keep this note",
                )
            )
        ]
        content = page.Contents.read_bytes()
        pdf.save(path)
    original = path.read_bytes()
    result = compress_pdf(path, Settings(target_dpi=120))
    with pikepdf.Pdf.open(io.BytesIO(result.data)) as output:
        page = output.pages[0]
        assert page.Contents.read_bytes() == content
        assert page.Rotate == 90
        assert list(page.CropBox) == [10, 10, 350, 350]
        assert str(page.Annots[0].Contents) == "Keep this note"
        assert str(output.docinfo["/Title"]) == "Research figure"
        assert "/AcroForm" in output.Root
        with output.open_outline() as outline:
            assert outline.root[0].title == "Chapter"
    assert path.read_bytes() == original
    with pytest.raises(CompressionError, match="문서 구조"):
        merge_pdf([probe(path)], Settings())


def test_direct_pdf_embedding_preserves_alpha_icc_and_page_geometry(tmp_path):
    from PIL import ImageCms

    path = tmp_path / "alpha.png"
    source = Image.new("RGBA", (100, 200), (30, 90, 180, 80))
    source.putpixel((0, 0), (90, 30, 10, 0))
    profile = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    source.save(path, icc_profile=profile, dpi=(100, 100))
    result = merge_pdf([probe(path)], Settings(mode="original"))
    with pikepdf.Pdf.open(io.BytesIO(result.data)) as pdf:
        page = pdf.pages[0]
        assert tuple(float(v) for v in page.MediaBox) == pytest.approx((0, 0, 72, 144), abs=0.01)
        image = page.Resources.XObject.Im0
        assert image.read_bytes() == source.convert("RGB").tobytes()
        assert image.SMask.read_bytes() == source.getchannel("A").tobytes()
        assert image.ColorSpace[1].read_bytes() == profile


def test_pdf_quality_mode_caps_embedded_image_edge(photo, tmp_path):
    path = make_pdf(tmp_path / "big.pdf", photo.resize((1800, 1200)))
    result = compress_pdf(path, Settings(mode="quality", max_edge=900, quality=80))
    assert "Publication text 123" in text_content(result.data)
    with pikepdf.Pdf.open(io.BytesIO(result.data)) as pdf:
        image = pdf.pages[0].Resources.XObject.Im0
        assert (int(image.Width), int(image.Height)) == (900, 600)


def test_pdf_size_mode_does_not_collapse_photo_with_high_dpi_protected_outlier():
    photo = Image.effect_noise((1200, 800), 60).convert("RGB")
    icon = Image.new("RGB", (100, 100), (200, 40, 40))
    mask = Image.new("L", (100, 100), 128)
    with pikepdf.Pdf.new() as pdf:
        page = pdf.add_blank_page(page_size=(400, 400))
        im_photo = pdf.make_stream(photo.tobytes())
        im_photo.Type, im_photo.Subtype = Name.XObject, Name.Image
        im_photo.Width, im_photo.Height, im_photo.BitsPerComponent = 1200, 800, 8
        im_photo.ColorSpace = Name.DeviceRGB

        im_icon = pdf.make_stream(icon.tobytes())
        im_icon.Type, im_icon.Subtype = Name.XObject, Name.Image
        im_icon.Width, im_icon.Height, im_icon.BitsPerComponent = 100, 100, 8
        im_icon.ColorSpace = Name.DeviceRGB
        sm = pdf.make_stream(mask.tobytes())
        sm.Type, sm.Subtype = Name.XObject, Name.Image
        sm.Width, sm.Height, sm.BitsPerComponent = 100, 100, 8
        sm.ColorSpace = Name.DeviceGray
        sm.Matte = [0, 0, 0]
        im_icon.SMask = sm

        page.Resources = Dictionary(XObject=Dictionary(ImPhoto=im_photo, ImIcon=im_icon))
        page.Contents = pdf.make_stream(
            b"q 288 0 0 192 20 20 cm /ImPhoto Do Q q 0.72 0 0 0.72 5 5 cm /ImIcon Do Q"
        )
        buf = io.BytesIO()
        pdf.save(buf)
        src = buf.getvalue()

    full = compress_pdf(src, Settings(mode="original", quality=85, min_quality=85))
    cap = int(full.size_bytes * 0.75)
    result = compress_pdf(src, Settings(mode="size", max_bytes=cap, min_quality=85))
    assert result.target_met and result.size_bytes <= cap
    assert result.size_bytes >= cap * 0.80
    with pikepdf.Pdf.open(io.BytesIO(result.data)) as out:
        ph = out.pages[0].Resources.XObject.ImPhoto
        assert int(ph.Width) >= 800 and int(ph.Height) >= 500
