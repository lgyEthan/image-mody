"""Package a signed, Apple-notarized Image Mody app in a signed disk image."""

from __future__ import annotations

import argparse
import hashlib
import plistlib
import subprocess
import tempfile
from pathlib import Path


def run(*args):
    subprocess.run(list(map(str, args)), check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--identity", required=True)
    parser.add_argument("--notary-profile")
    args = parser.parse_args()
    app, output = args.app.resolve(), args.output.resolve()
    if output.exists() or output.suffix != ".dmg" or app.name != "Image Mody.app":
        parser.error("Choose an Image Mody bundle and an unused .dmg output path.")

    with (app / "Contents/Info.plist").open("rb") as file:
        metadata = plistlib.load(file)
    if metadata.get("CFBundleIdentifier") != "com.lgyethan.imagemody":
        parser.error("The bundle identifier must belong to Image Mody.")
    version = metadata["CFBundleShortVersionString"]
    run("codesign", "--verify", "--deep", "--strict", app)
    run("xcrun", "stapler", "validate", app)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="image-mody-disk-") as directory:
        folder = Path(directory)
        run("ditto", app, folder / app.name)
        (folder / "Install Image Mody.txt").write_text(
            "Open Image Mody.app, then choose Help → Install for My Account "
            "(도움말 → 내 계정에 설치). The app goes in your own Applications folder.\n\n"
            "Image Mody.app을 열고 ‘도움말 → 내 계정에 설치…’를 선택하세요. "
            "현재 계정의 응용 프로그램 폴더에 설치됩니다.\n",
            encoding="utf-8",
        )
        run(
            "hdiutil",
            "create",
            "-format",
            "UDZO",
            "-fs",
            "HFS+",
            "-volname",
            f"Image Mody {version}",
            "-srcfolder",
            folder,
            output,
        )
    run(
        "codesign",
        "--timestamp",
        "--sign",
        args.identity,
        "--identifier",
        "com.lgyethan.imagemody.dmg",
        output,
    )
    if args.notary_profile:
        run(
            "xcrun",
            "notarytool",
            "submit",
            output,
            "--keychain-profile",
            args.notary_profile,
            "--wait",
        )
        run("xcrun", "stapler", "staple", output)
        run("xcrun", "stapler", "validate", output)
    run("codesign", "--verify", "--strict", output)
    run("hdiutil", "verify", output)
    with output.open("rb") as file:
        digest = hashlib.file_digest(file, "sha256").hexdigest()
    output.with_suffix(".dmg.sha256").write_text(f"{digest}  {output.name}\n", encoding="ascii")


if __name__ == "__main__":
    main()
