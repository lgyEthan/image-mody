#!/bin/bash
# pikepdf has no Intel macOS wheel. Its CMake build needs both headers and libqpdf.
set -euo pipefail
prefix="${1:?Specify a build directory for qpdf}"
mkdir -p "$prefix"
cd "$prefix"
version=12.4.4
base="https://github.com/qpdf/qpdf/releases/download/v$version/qpdf-$version"
curl --fail --silent --show-error --location --retry 3 "$base-bin-macos-x86_64.zip" -o binary.zip
curl --fail --silent --show-error --location --retry 3 "$base.tar.gz" -o source.tar.gz
shasum -a 256 -c <<'CHECKSUMS'
4f0619fcb8acf8554034b1d7bfc9fd569cdca89d93beb393f257d88fba0e8472  binary.zip
a01a144904e591f075ffb9e9e559efb52996279badd88ac46d662d3bbc5e36ef  source.tar.gz
CHECKSUMS
unzip -qo binary.zip 'lib/*'
tar -xzf source.tar.gz --strip-components=1 "qpdf-$version/include"
ln -sf libqpdf.30.dylib lib/libqpdf.dylib
lipo lib/libqpdf.dylib -verify_arch x86_64
