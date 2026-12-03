"""ICC conversion for print copies. Every untagged source needs an explicit assignment."""

from __future__ import annotations

import io
import zlib
from dataclasses import dataclass
from pathlib import Path

import pikepdf as p
from PIL import ImageCms

from .language import tr
from .models import CompressionError
from .paper import inherited

DEVICE = {"/DeviceGray": "L", "/DeviceRGB": "RGB", "/DeviceCMYK": "CMYK"}
CHANNELS = {"L": 1, "RGB": 3, "CMYK": 4}
SRGB = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
DEFAULT_CMYK = Path(__file__).with_name("assets") / "APTEC_Offset_Coated_LinearCTV_2025.icc"


@dataclass(frozen=True)
class ColorChoice:
    target: str  # srgb or cmyk
    output_profile: Path | bytes | None = None
    input_profile: Path | bytes | None = None
    assume_srgb: bool = False
    intent: int = 1
    black_point: bool = True


def read_profile(data):
    try:
        profile = ImageCms.ImageCmsProfile(io.BytesIO(data))
        mode = {"RGB": "RGB", "CMYK": "CMYK", "GRAY": "L"}[profile.profile.xcolor_space.strip()]
        return profile, mode
    except (KeyError, ValueError, OSError, ImageCms.PyCMSError) as exc:
        raise CompressionError(tr("유효한 RGB·CMYK·회색조 ICC 프로파일을 선택하세요.")) from exc


class ColorTransform:
    def __init__(self, choice):
        self.choice = choice
        if choice.target == "srgb":
            self.data = SRGB
        elif choice.target == "cmyk":
            profile = choice.output_profile or DEFAULT_CMYK
            self.data = profile.read_bytes() if isinstance(profile, Path) else profile
        else:
            raise CompressionError(tr("출력 색상 모드를 확인하세요."))
        if choice.intent not in range(4):
            raise CompressionError(tr("렌더링 인텐트를 확인하세요."))
        self.profile, self.mode = read_profile(self.data)
        if self.mode != ("RGB" if choice.target == "srgb" else "CMYK"):
            raise CompressionError(tr("출력 ICC의 채널이 선택한 색상 모드와 다릅니다."))
        profile = choice.input_profile
        self.fallback = profile.read_bytes() if isinstance(profile, Path) else profile
        self.cache = {}
        self.swatches = {}
        self.vector_transforms = {}

    def source(self, mode, embedded):
        data = embedded
        if not data and self.fallback and read_profile(self.fallback)[1] == mode:
            data = self.fallback
        if not data and self.choice.assume_srgb and mode in {"RGB", "L"}:
            return SRGB, "RGB"
        if not data:
            raise CompressionError(
                tr("{0} 원본에 ICC가 없습니다. 입력 프로파일을 지정하세요.", mode)
            )
        if read_profile(data)[1] != mode:
            raise CompressionError(tr("원본 ICC의 채널이 실제 색상 데이터와 다릅니다."))
        return data, mode

    def pixels(self, image, embedded=None):
        alpha = "A" in image.getbands()
        mode = {"RGBA": "RGB", "LA": "L"}.get(image.mode, image.mode)
        if mode not in CHANNELS:
            raise CompressionError(
                tr("이 비트 심도 또는 채널 구성의 ICC 변환은 지원하지 않습니다.")
            )
        data, input_mode = self.source(mode, embedded)
        key = (data, input_mode)
        if key not in self.cache:
            try:
                self.cache[key] = ImageCms.buildTransformFromOpenProfiles(
                    read_profile(data)[0],
                    self.profile,
                    input_mode,
                    self.mode,
                    renderingIntent=self.choice.intent,
                    flags=ImageCms.Flags.BLACKPOINTCOMPENSATION if self.choice.black_point else 0,
                )
            except (ValueError, ImageCms.PyCMSError) as exc:
                raise CompressionError(
                    tr("선택한 ICC 프로파일로 변환을 구성할 수 없습니다.")
                ) from exc
        with image.convert(input_mode) as samples:
            result = ImageCms.applyTransform(samples, self.cache[key])
        if alpha and self.mode == "RGB":
            with image.getchannel("A") as mask:
                result.putalpha(mask)
        result.info["icc_profile"] = self.data
        return result

    def components(self, mode, embedded, values):
        key = (mode, embedded, tuple(values))
        if key in self.swatches:
            return self.swatches[key]
        n = CHANNELS[mode]
        if len(values) != n or any(not 0 <= v <= 1 for v in values):
            raise CompressionError(tr("범위를 벗어난 PDF 색상 값입니다."))
        from .icc_vectors import VectorTransform, library

        lib = library()
        if lib is None:
            raise CompressionError(
                tr(
                    "PDF 벡터 변환용 Little CMS를 찾을 수 없습니다. 배포용 앱을 사용하거나 빌드 가이드에 따라 구성하세요."
                )
            )
        data, source_mode = self.source(mode, embedded)
        if data not in self.vector_transforms:
            self.vector_transforms[data] = VectorTransform(
                lib,
                data,
                self.data,
                self.choice.intent,
                int(ImageCms.Flags.BLACKPOINTCOMPENSATION) if self.choice.black_point else 0,
            )
        if mode == "L" and source_mode == "RGB":
            values = values * 3
        result = self.vector_transforms[data].apply(values, source_mode, self.mode)
        if len(self.swatches) < 8192:
            self.swatches[key] = result
        return result


def color_limit(feature):
    raise CompressionError(
        tr(
            "{0}을(를) 포함한 PDF의 ICC 변환을 지원하지 않습니다. 색상을 ‘원본 유지’로 두면 인쇄 크기를 변경할 수 있습니다.",
            feature,
        )
    )


def convert_pdf_colors(pdf, rev, choice):
    """Convert simple process colors in text, paths, Form XObjects and full-size images."""
    from .print_pdf import numbers

    cms = ColorTransform(choice)
    output = rev.stream(b"")
    output.write(zlib.compress(cms.data), filter=p.Name.FlateDecode)
    output.N = CHANNELS[cms.mode]
    space = p.Array([p.Name.ICCBased, output])
    # Certification and print-condition declarations must never describe different inks.
    if pdf.Root.get("/OutputIntents") or pdf.Root.get("/AcroForm"):
        color_limit(tr("출력 인텐트·양식"))
    seen_images = {}
    seen_forms = {}

    def resolve(value, resources):
        if isinstance(value, p.Array) and value[0] == p.Name.ICCBased:
            profile = value[1].read_bytes()
            mode = read_profile(profile)[1]
            if CHANNELS[mode] != int(value[1].N) or "/Range" in value[1]:
                color_limit(tr("사용자 범위 ICC"))
            return mode, profile
        mode = DEVICE.get(str(value))
        if mode:
            default = resources.get("/ColorSpace", {}).get(
                "/Default" + {"L": "Gray"}.get(mode, mode)
            )
            if default is None:
                return mode, None
            if not isinstance(default, p.Array) or default[0] != p.Name.ICCBased:
                color_limit(tr("기본 보정 색 공간"))
            return resolve(default, resources)
        named = (
            resources.get("/ColorSpace", {}).get(str(value)) if isinstance(value, p.Name) else None
        )
        if isinstance(named, p.Array) and named[0] == p.Name.ICCBased:
            return resolve(named, resources)
        color_limit(tr("별색·패턴·보정 색 공간"))

    def image(obj, resources):
        if obj.get("/ImageMask", False):
            return
        if int(obj.BitsPerComponent) != 8 or any(
            k in obj for k in ("/Alternates", "/OPI", "/Mask", "/Matte", "/SMaskInData")
        ):
            color_limit(tr("고비트 이미지·특수 마스크"))
        previous = seen_images.get(obj.objgen)
        original = previous[0] if previous else obj.ColorSpace
        source = resolve(original, resources)
        if previous:
            if previous[1] != source:
                color_limit(tr("색상 문맥이 다른 공유 이미지"))
            return
        seen_images[obj.objgen] = original, source
        if "/SMask" in obj and "/Matte" in obj.SMask:
            color_limit(tr("매트가 적용된 투명 이미지"))
        with p.PdfImage(obj).as_pil_image(apply_mask=False) as original:
            if original.mode != source[0]:
                color_limit(tr("별도 디코드가 필요한 이미지"))
            with cms.pixels(original, source[1]) as converted:
                obj.write(zlib.compress(converted.tobytes(), 1), filter=p.Name.FlateDecode)
                obj.ColorSpace = space
                if "/Decode" in obj:
                    del obj["/Decode"]
        rev.mark(obj)

    def instruction(op, operands=()):
        return p.ContentStreamInstruction(operands, p.Operator(op))

    def content(stream, obj, inherited_resources, current, initialized, ancestors):
        resources = p.Dictionary(obj.get("/Resources", inherited_resources))
        is_page = obj.get("/Type") == p.Name.Page
        if any(k in resources for k in ("/Pattern", "/Shading")) or "/Group" in obj:
            color_limit(tr("그라데이션·패턴·투명도 그룹"))
        for font in resources.get("/Font", {}).values():
            if font.get("/Subtype") == p.Name.Type3:
                color_limit(tr("색상을 가진 Type 3 글꼴"))
        for gs in resources.get("/ExtGState", {}).values():
            if any(
                k not in {"/Type", "/CA", "/ca", "/LW", "/LC", "/LJ", "/ML", "/D", "/Font"}
                for k in gs.keys()
            ):
                color_limit(tr("오버프린트·혼합·전사 함수"))
        for ann in obj.get("/Annots", []):
            if ann.get("/Subtype") != p.Name.Link or any(k in ann for k in ("/AP", "/C", "/IC")):
                color_limit(tr("색상 또는 모양이 지정된 주석"))
        spaces = p.Dictionary(resources.get("/ColorSpace", p.Dictionary()))
        destination_name = p.Name.ImageModyPrintICC
        index = 1
        while destination_name in spaces:
            index += 1
            destination_name = p.Name(f"/ImageModyPrintICC{index}")
        result = []
        states = []

        def write_color(stroke, mode, profile, values):
            values = cms.components(mode, profile, values)
            result.append(instruction("CS" if stroke else "cs", [destination_name]))
            result.append(instruction("SCN" if stroke else "scn", numbers(values)))

        # PDF's initial paint is black. Only convert it when an operator uses it;
        # this also allows tagged RGB image-only PDFs without a separate gray profile.
        for item in p.parse_content_stream(stream):
            if isinstance(item, p.ContentStreamInlineImage):
                color_limit(tr("인라인 이미지"))
            operands, operator = item
            op = str(operator)
            if op == "q":
                states.append((current.copy(), initialized.copy()))
            elif op == "Q":
                if not states:
                    color_limit(tr("불완전한 그래픽 상태"))
                current, initialized = states.pop()
            if op == "Do":
                xobj = resources.XObject[str(operands[0])]
                if xobj.get("/Subtype") == p.Name.Image:
                    if xobj.get("/ImageMask", False) and not initialized[0]:
                        mode, profile = resolve(current[0], resources)
                        write_color(0, mode, profile, [0.0] * CHANNELS[mode])
                        initialized[0] = True
                    image(xobj, resources)
                elif xobj.get("/Subtype") == p.Name.Form:
                    if xobj.objgen in ancestors or len(ancestors) > 64:
                        color_limit(tr("순환하거나 너무 깊은 Form"))
                    # Forms inherit the caller's paint. A shared Form can only be
                    # rewritten once if its original colors have the same meaning.
                    signature = (
                        tuple(v.unparse() for v in current),
                        tuple(initialized),
                        None if "/Resources" in xobj else resources.unparse(resolved=True),
                    )
                    if xobj.objgen in seen_forms:
                        if seen_forms[xobj.objgen] != signature:
                            color_limit(tr("다른 색상 상태에서 재사용한 Form"))
                    else:
                        seen_forms[xobj.objgen] = signature
                        content(
                            xobj,
                            xobj,
                            resources,
                            current.copy(),
                            initialized.copy(),
                            ancestors | {xobj.objgen},
                        )
                else:
                    color_limit("PostScript XObject")
            if op in {"rg", "RG", "k", "K", "g", "G", "sc", "SC", "scn", "SCN", "cs", "CS"}:
                stroke = int(op.isupper())
                if op.lower() == "cs":
                    current[stroke] = operands[0]
                    mode, profile = resolve(current[stroke], resources)
                    vals = [0.0] * (CHANNELS[mode] - 1) + [1.0 if mode == "CMYK" else 0.0]
                else:
                    if op.lower() in {"g", "rg", "k"}:
                        current[stroke] = {
                            "g": p.Name.DeviceGray,
                            "rg": p.Name.DeviceRGB,
                            "k": p.Name.DeviceCMYK,
                        }[op.lower()]
                    mode, profile = resolve(current[stroke], resources)
                    vals = list(map(float, operands))
                write_color(stroke, mode, profile, vals)
                initialized[stroke] = True
                continue
            if op in {"sh", "BI", "ri"}:
                color_limit(tr("그라데이션·개별 렌더링 인텐트"))
            if op in {"B", "B*", "b", "b*", "f", "f*", "F", "S", "s", "Tj", "TJ", "'", '"'}:
                uses_fill = op not in {"S", "s"}
                uses_stroke = op in {"B", "B*", "b", "b*", "S", "s", "Tj", "TJ", "'", '"'}
                for stroke, used in enumerate((uses_fill, uses_stroke)):
                    if used and not initialized[stroke]:
                        mode, profile = resolve(current[stroke], resources)
                        write_color(stroke, mode, profile, [0.0] * CHANNELS[mode])
                        initialized[stroke] = True
            result.append(item)
        if states:
            color_limit(tr("불완전한 그래픽 상태"))
        data = p.unparse_content_stream(result)
        if is_page:
            obj.Contents = rev.stream(data)
        else:
            obj.write(zlib.compress(data, 1), filter=p.Name.FlateDecode)
        spaces[destination_name] = space
        resources.ColorSpace = spaces
        obj.Resources = resources
        rev.mark(obj)

    for page in pdf.pages:
        content(
            page,
            page.obj,
            inherited(page.obj, "/Resources", p.Dictionary()),
            [p.Name.DeviceGray, p.Name.DeviceGray],
            [False, False],
            set(),
        )
