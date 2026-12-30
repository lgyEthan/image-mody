<h1 align="center">Image Mody</h1>

<p align="center">
  <strong>Compress images and PDFs on Mac and Windows.</strong><br>
  Set a DPI or a file size limit, make a quick crop, or combine several files into one PDF.
</p>

<p align="center">
  <strong>English</strong> · <a href="README.ko.md">한국어</a>
</p>

<p align="center">
  <strong>Download Image Mody 1.0.8</strong><br>
  <a href="https://github.com/lgyEthan/image-mody/releases/download/v1.0.8/Image-Mody-v1.0.8-macOS-arm64.dmg">Mac (Apple silicon)</a> ·
  <a href="https://github.com/lgyEthan/image-mody/releases/download/v1.0.8/Image-Mody-v1.0.8-macOS-Intel.dmg">Mac (Intel)</a> ·
  <a href="https://github.com/lgyEthan/image-mody/releases/download/v1.0.8/Image-Mody-v1.0.8-Windows-x64-Setup.exe">Windows (x64)</a>
</p>

<p align="center">
  <img src="docs/image-mody-preview.png" width="800" alt="Image Mody showing an A0 print layout and a side-by-side compression preview.">
</p>

<p align="center">
  <a href="#install">Install</a> · <a href="#compress-files">Compress</a> · <a href="#edit-a-photo">Edit photos</a> · <a href="#set-the-print-size">Print size</a> · <a href="#combine-files-into-a-pdf">Combine PDFs</a>
</p>

## Install

- **Mac (Apple silicon / Intel, macOS 15 or later)** — Open the DMG and drag **Image Mody.app** to **Applications** in the same window. Open the copied app from Applications. Both the disk image and app are notarized.
- **Windows 10 or 11 (x64)** — Open the unsigned installer and follow the prompts. Then open Image Mody from the Start menu. For portable use, extract the entire [ZIP](https://github.com/lgyEthan/image-mody/releases/download/v1.0.8/Image-Mody-v1.0.8-Windows-x64.zip) and open `Image Mody.exe`.

The release notes include checksums, Windows build verification, and third-party source code. [Image Mody 1.0.8](https://github.com/lgyEthan/image-mody/releases/tag/v1.0.8)

Choose **언어 / Language → English** to use the English interface. The app remembers your choice. The steps below include the Korean labels for reference.

## Preview and compare

Applied edits, paper settings, and compression appear in the main preview. Use **원본**, **결과**, or **나란히** (Original, Result, or Compare) to inspect the change. PDFs have page controls and a zoom view. For batch jobs, the file list opens beneath the preview and can be collapsed from the toolbar.

Choose **설정…** (Settings) in the toolbar to switch between Korean and English.

## Compress files

1. Drop in your files or use **파일 추가** (Add files) or **폴더 추가** (Add folder). Common inputs include JPEG, PNG, HEIC, TIFF, BMP, WebP, AVIF, and PDF.
2. Choose **파일 압축** (Compress files). Use **화질 프리셋** (Quality Preset: Low / Medium / High) for everyday photos and screenshots, **DPI 지정** to change resolution while keeping the print size, or **최대 파일 크기** to set a size limit for each output. Pick the output format directly in the sidebar (**원본 유지 (자동)**, JPEG, WebP, PNG, AVIF, or TIFF).
3. Select a file to inspect the estimated size and savings, or run **시험 압축** (Trial Compression) to verify the exact output.
4. For multiple files, all items are checked by default so you can preview individual files without losing the batch selection. Click **N개 압축 저장…** (Compress & Save) directly to save the checked files to a folder, or click **적용** (Apply) first to preview and chain steps. Enable **저장 시 파일명 편집** (Edit output names) when you want to rename outputs before saving.

For PDFs, **이미지 DPI…** shows the effective resolution of each placed image. Use **PDF · 페이지를 이미지로** to make each page a single sRGB image at the chosen DPI. Text, links, and forms become part of the picture.

The default mode is **화질 프리셋 · 중화질** (Medium quality, 2,048 px max edge). Metadata and encoder details are under **고급 설정** (Advanced settings). Files stay on your device throughout.

## Edit a photo

Double-click an image in the list or select it and click **편집** (Edit). Drag a crop by hand or pick a ratio such as **1:1** or **4:5**. You can also pixelate a selected area, resize by pixel dimensions, rotate, and straighten. Straightening crops away the exposed corners by default.

Apply the edit to return to the list. You can reopen it to make changes before saving.

## Set the print size

Select a file, choose **인쇄 용지** (Print Paper) in the sidebar, and open **인쇄 용지 설정…** (Set Paper Size). Pick an A or B size, a photo or poster preset, or enter your dimensions. Drag the artwork to move it and drag a corner to scale it. The preview shows the margin or crop on each edge in millimetres.

Apply the paper settings and continue to **파일 압축** (Compress Files) if needed. Click a step in **변경 기록** (History) to restore the job at that point. **작업 초기화…** (Reset Workspace) returns to the start screen after confirmation. For a JPEG, PNG, or TIFF, **인쇄 크기만 변경** sets the print dimensions while keeping the encoded pixels and file format.

PDF sizing uses an incremental update. The original file stays at the beginning of the copy. Text, fonts and embedded pictures retain their detail, and supported links and form fields follow the artwork. Signed documents and features such as scripted forms are checked before export.

**색상** (Color) defaults to keeping the original colors. Select **CMYK** to use the bundled APTEC coated-offset profile or choose your own ICC under **고급 색상 설정** (Advanced color settings). Embedded input profiles take priority. Untagged RGB and gray default to sRGB. Complex print PDFs with output intents, spot colors, shadings or transparency groups can be sized with their existing colors.

## Combine files into a PDF

Choose **PDF로 합치기** (Combine into PDF) and put the files in page order. You can mix images, multi-page TIFFs, and PDFs. Apply the merge and export when ready. A size limit applies to the entire merged PDF.

When compressing an existing PDF, Image Mody keeps the text, vector artwork, and page dimensions intact. It can shrink eligible embedded images, so a document made mostly of text or vectors may already be close to its smallest size.

## Documentation

- [Detailed guide in Korean](docs/user-guide.ko.md) for supported formats, export limits, CLI examples, and building from source.
- [Changelog](CHANGELOG.md) for release notes.
- [Third-party dependencies](docs/dependencies.md) for codecs, source archives, and license information.

## Contributors

[Codex](https://github.com/codex) contributed to image editing and compression, testing, and release preparation for Mac and Windows.
