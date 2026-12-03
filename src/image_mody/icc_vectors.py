"""Floating-point PDF operands through Little CMS's public transform API."""

from __future__ import annotations

import ctypes as c
import os
import sys
from functools import cache
from pathlib import Path
from weakref import finalize

from PIL import _imagingcms

from .language import tr
from .models import CompressionError


@cache
def library():
    # Unix wheel extensions expose the symbols of their linked Little CMS.
    # DLL-based wheels may put the library beside PIL or in pillow.libs.
    module = Path(_imagingcms.__file__)
    paths = [module]
    if os.name == "nt":
        for root in (
            Path(__file__).parent,
            Path(__file__).resolve().parents[2] / "build/heif-decoder/prefix/bin",
            module.parent,
            module.parent.parent / "pillow.libs",
            Path(getattr(sys, "_MEIPASS", module.parent)),
        ):
            paths.extend(root.glob("*lcms*.dll"))
    for path in paths:
        try:
            lib = c.CDLL(str(path))
            for name, args, result in (
                ("cmsOpenProfileFromMem", [c.c_void_p, c.c_uint32], c.c_void_p),
                ("cmsCloseProfile", [c.c_void_p], c.c_int),
                (
                    "cmsFormatterForColorspaceOfProfile",
                    [c.c_void_p, c.c_uint32, c.c_int],
                    c.c_uint32,
                ),
                (
                    "cmsCreateTransform",
                    [c.c_void_p, c.c_uint32, c.c_void_p, c.c_uint32, c.c_uint32, c.c_uint32],
                    c.c_void_p,
                ),
                ("cmsDeleteTransform", [c.c_void_p], None),
                ("cmsDoTransform", [c.c_void_p, c.c_void_p, c.c_void_p, c.c_uint32], None),
            ):
                fn = getattr(lib, name)
                fn.argtypes, fn.restype = args, result
            return lib
        except (AttributeError, OSError):
            continue
    return None


class VectorTransform:
    def __init__(self, lib, source, target, intent, flags):
        self.lib = lib
        handles = []
        try:
            for data in (source, target):
                handle = lib.cmsOpenProfileFromMem(data, len(data))
                if not handle:
                    raise CompressionError(tr("ICC 프로파일을 읽을 수 없습니다."))
                handles.append(handle)
            src, dst = handles
            self.handle = lib.cmsCreateTransform(
                src,
                lib.cmsFormatterForColorspaceOfProfile(src, 0, 1),
                dst,
                lib.cmsFormatterForColorspaceOfProfile(dst, 0, 1),
                intent,
                flags,
            )
            if not self.handle:
                raise CompressionError(tr("벡터 색상 변환을 구성할 수 없습니다."))
            finalize(self, lib.cmsDeleteTransform, self.handle)
        finally:
            for h in handles:
                lib.cmsCloseProfile(h)

    def apply(self, values, source_mode, target_mode):
        factor = 100 if source_mode == "CMYK" else 1
        inputs = (c.c_double * len(values))(*(x * factor for x in values))
        count = {"RGB": 3, "CMYK": 4}[target_mode]
        outputs = (c.c_double * count)()
        self.lib.cmsDoTransform(self.handle, inputs, outputs, 1)
        unit = 100 if target_mode == "CMYK" else 1
        return [min(1, max(0, v / unit)) for v in outputs]
