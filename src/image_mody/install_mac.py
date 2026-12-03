"""Copy the verified Mac bundle into the current user's Applications folder."""

from __future__ import annotations

import ctypes
import os
import plistlib
import subprocess
import sys
import tempfile
from pathlib import Path

from .language import tr


def user_applications() -> Path:
    return Path.home() / "Applications"


def running_bundle() -> Path:
    return Path(sys.executable).parents[2]


def _version(bundle):
    with (bundle / "Contents/Info.plist").open("rb") as file:
        metadata = plistlib.load(file)
    if metadata.get("CFBundleIdentifier") != "com.lgyethan.imagemody":
        raise ValueError(tr("설치 폴더에 같은 이름의 다른 앱이 있습니다."))
    return tuple(map(int, metadata["CFBundleShortVersionString"].split(".")))


def _assess(bundle):
    subprocess.run(
        ["/usr/bin/codesign", "--verify", "--deep", "--strict", str(bundle)],
        check=True,
        capture_output=True,
        timeout=45,
    )


def _swap(bundle, destination):
    swap = ctypes.CDLL(None, use_errno=True).renameatx_np
    swap.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
    swap.restype = ctypes.c_int
    if swap(-2, os.fsencode(bundle), -2, os.fsencode(destination), 2):
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error))


def install_for_user(source: Path) -> Path:
    folder = user_applications()
    if not folder.resolve().is_relative_to(Path.home().resolve()):
        raise ValueError(tr("개인 응용 프로그램 폴더가 홈 폴더 밖을 가리킵니다."))
    destination = folder / "Image Mody.app"
    if source.resolve() == destination.resolve():
        return destination
    if destination.is_symlink():
        raise ValueError(tr("기존 앱이 바로가기입니다. Finder에서 위치를 확인하세요."))
    if destination.exists():
        if _version(destination) >= _version(source):
            _assess(destination)
            return destination
        process = subprocess.run(
            ["/bin/ps", "-ax", "-o", "comm="], check=True, capture_output=True, text=True
        )
        if str(destination / "Contents/MacOS/Image Mody") in process.stdout.splitlines():
            raise ValueError(tr("현재 계정에 설치된 Image Mody를 닫은 뒤 설치하세요."))
    _assess(source)
    folder.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".image-mody-install-", dir=folder) as staging:
        staged = Path(staging) / destination.name
        subprocess.run(
            ["/usr/bin/ditto", str(source), str(staged)],
            check=True,
            capture_output=True,
            timeout=120,
        )
        _assess(staged)
        if destination.exists():
            _swap(staged, destination)
        else:
            staged.rename(destination)
    return destination
