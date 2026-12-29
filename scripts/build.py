"""Build on the target OS; macOS bundles preserve symlinks inside a zip archive."""

from __future__ import annotations

import argparse
import hashlib
import os
import platform
import plistlib
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


sys.path.insert(0, str(Path(__file__).resolve().parent))
from licenses import collect_licenses  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--codesign-identity",
        help="macOS Developer ID Application certificate's full name or SHA-1 fingerprint",
    )
    parser.add_argument(
        "--windows-signing-thumbprint",
        help="build a Windows release using the specified code-signing certificate in the user store",
    )
    args = parser.parse_args()
    if args.windows_signing_thumbprint:
        if sys.platform != "win32":
            parser.error("Authenticode signing is only available on Windows")
        if not re.fullmatch(r"[0-9a-fA-F]{40}", args.windows_signing_thumbprint):
            parser.error("Provide the 40-digit thumbprint of the Windows code-signing certificate")
        signtool = shutil.which("signtool.exe")
        if signtool is None:
            parser.error("Use a Windows SDK Developer Command Prompt with SignTool in PATH")
    identity = None
    if args.codesign_identity:
        if sys.platform != "darwin":
            parser.error("Developer ID signing is only available on macOS")
        identities = subprocess.check_output(
            ["security", "find-identity", "-v", "-p", "codesigning"], text=True
        )
        matches = [
            fingerprint
            for fingerprint, name in re.findall(r'([0-9A-Fa-f]{40}) "([^"]+)"', identities)
            if name.startswith("Developer ID Application: ")
            and args.codesign_identity in {fingerprint, name}
        ]
        if len(matches) != 1:
            parser.error("Select one installed, valid Developer ID Application signing identity")
        identity = matches[0]
    os.chdir(ROOT)
    import pillow_heif

    codecs = pillow_heif.libheif_info()
    if any(name in str(codecs["encoders"]).lower() for name in ("x265", "x264")):
        raise RuntimeError("Run scripts/build_heif_decoder.py before packaging: GPL encoders found")
    from image_mody import __version__

    version = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"][
        "version"
    ]
    if __version__ != version:
        raise RuntimeError("Application and project versions do not match")
    licenses = ROOT / "build" / "third-party-licenses"
    collect_licenses(licenses)
    env = dict(os.environ)
    env.pop("IMAGE_MODY_CODESIGN_IDENTITY", None)
    if identity:
        env["IMAGE_MODY_CODESIGN_IDENTITY"] = identity
    env["PYINSTALLER_CONFIG_DIR"] = str(ROOT / "build" / "pyinstaller-cache")
    command = [
        sys.executable,
        "-I",
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        str(ROOT / "packaging" / "ImageMody.spec"),
    ]
    from PySide6.QtWidgets import QApplication

    from image_mody.app import app_icon

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    app.setApplicationName("Image Mody build")
    icon = ROOT / "build" / "app-icon.png"
    app_icon().pixmap(1024, 1024).save(str(icon))
    subprocess.run(command, check=True, env=env)
    binary = (
        ROOT
        / "dist"
        / (
            "Image Mody.app/Contents/MacOS/Image Mody"
            if sys.platform == "darwin"
            else "Image Mody/Image Mody.exe"
            if sys.platform == "win32"
            else "Image Mody/Image Mody"
        )
    )
    if sys.platform == "darwin":
        with (binary.parent.parent / "Info.plist").open("rb") as file:
            metadata = plistlib.load(file)
        expected = {
            "CFBundleName": "Image Mody",
            "CFBundleDisplayName": "Image Mody",
            "CFBundleExecutable": binary.name,
            "CFBundleIdentifier": "com.lgyethan.imagemody",
            "CFBundleShortVersionString": version,
            "CFBundleVersion": version,
        }
        if any(metadata.get(key) != value for key, value in expected.items()):
            raise RuntimeError("Mac bundle name, identifier, or version does not match the app")
        subprocess.run(
            ["codesign", "--verify", "--deep", "--strict", str(binary.parent.parent.parent)],
            check=True,
        )
        if identity:
            signature = subprocess.run(
                ["codesign", "--display", "--verbose=4", str(binary.parent.parent.parent)],
                capture_output=True,
                text=True,
                check=True,
            ).stderr
            if (
                "Authority=Developer ID Application:" not in signature
                or "(runtime)" not in signature
            ):
                raise RuntimeError(
                    "The bundle requires a Developer ID signature and hardened runtime"
                )
    elif sys.platform == "win32":
        from PyInstaller.utils.win32.versioninfo import read_version_info_from_executable

        resource = read_version_info_from_executable(str(binary))
        major, minor, patch = (int(part) for part in version.split("."))
        if resource is None or (resource.ffi.fileVersionMS, resource.ffi.fileVersionLS) != (
            (major << 16) | minor,
            patch << 16,
        ):
            raise RuntimeError("Windows executable version does not match the application")
        if args.windows_signing_thumbprint:
            subprocess.run(
                [
                    signtool,
                    "sign",
                    "/sha1",
                    args.windows_signing_thumbprint,
                    "/fd",
                    "SHA256",
                    "/tr",
                    "http://timestamp.digicert.com",
                    "/td",
                    "SHA256",
                    str(binary),
                ],
                check=True,
            )
            subprocess.run([signtool, "verify", "/pa", "/tw", str(binary)], check=True)
    report = ROOT / "build" / "self-test.txt"
    (ROOT / "build" / "self-test.json").unlink(missing_ok=True)
    check_env = dict(env, QT_QPA_PLATFORM="offscreen")
    for _ in range(3):
        completed = subprocess.run(
            [str(binary), "--self-test", str(report)], env=check_env, check=False, timeout=180
        )
        if completed.returncode:
            if report.exists():
                print(report.read_text(encoding="utf-8"), flush=True)
            completed.check_returncode()
        result = dict(
            line.split(": ", 1)
            for line in report.read_text(encoding="utf-8").splitlines()
            if ": " in line
        )
        if result["status"] != "passed" or result.get("version") != version:
            raise RuntimeError("Bundled application failed its smoke check")
    with report.open("a", encoding="utf-8") as stream:
        stream.write("verified_launches: 3\n")
    bundle = binary.parent.parent.parent if sys.platform == "darwin" else binary.parent
    subprocess.run(
        [sys.executable, "-I", str(ROOT / "scripts" / "check_privacy.py"), "--bundle", str(bundle)],
        check=True,
    )
    system = {"darwin": "macOS", "win32": "Windows"}.get(sys.platform, platform.system())
    machine = {"AMD64": "x64", "x86_64": "Intel" if sys.platform == "darwin" else "x64"}.get(
        platform.machine(), platform.machine()
    )
    name = f"Image-Mody-v{version}-{system}-{machine}"
    if identity or args.windows_signing_thumbprint:
        name += "-signed"
    archive = ROOT / "dist" / f"{name}.zip"
    if sys.platform == "darwin":
        subprocess.run(
            [
                "ditto",
                "-c",
                "-k",
                "--sequesterRsrc",
                "--keepParent",
                "dist/Image Mody.app",
                f"dist/{name}.zip",
            ],
            check=True,
        )
    elif args.windows_signing_thumbprint:
        with tempfile.TemporaryDirectory(dir=archive.parent) as staging:
            staged_archive = Path(
                shutil.make_archive(str(Path(staging) / name), "zip", ROOT / "dist", "Image Mody")
            )
            subprocess.run(
                [
                    "powershell.exe",
                    "-NoProfile",
                    "-NonInteractive",
                    "-File",
                    str(ROOT / "scripts" / "check_windows_defender.ps1"),
                    "-Archive",
                    str(staged_archive),
                    "-AppDirectory",
                    str(bundle),
                ],
                check=True,
            )
            staged_archive.replace(archive)
    else:
        shutil.make_archive(str(archive.with_suffix("")), "zip", ROOT / "dist", "Image Mody")
    with archive.open("rb") as file:
        checksum = hashlib.file_digest(file, "sha256").hexdigest()
    archive.with_suffix(".zip.sha256").write_text(f"{checksum}  {archive.name}\n", encoding="utf-8")
    print(f"Built and verified: dist/{name}.zip")


if __name__ == "__main__":
    main()
