<h1 align="center">Image Mody</h1>

<p align="center">
  <strong>Compress images and PDFs on Mac and Windows.</strong><br>
  Set a DPI or a file size limit, make a quick crop, or combine several files into one PDF.
</p>

<p align="center">
  <strong>English</strong> · <a href="README.ko.md">한국어</a>
</p>

<p align="center">
  <a href="https://github.com/lgyEthan/image-mody/releases/latest"><strong>Download for Mac or Windows</strong></a><br>
  macOS 15 or later · Apple silicon and Intel · Windows x64
</p>

<p align="center">
  <img src="docs/image-mody-preview.png" width="800" alt="Image Mody's Korean interface showing a batch of images, a file size limit, and a side-by-side preview.">
</p>

<p align="center">
  <a href="#install">Install</a> · <a href="#compress-files">Compress</a> · <a href="#edit-a-photo">Edit photos</a> · <a href="#set-the-print-size">Print size</a> · <a href="#combine-files-into-a-pdf">Combine PDFs</a>
</p>

## Install

Open the [latest release](https://github.com/lgyEthan/image-mody/releases/latest), pick a ZIP under **Assets**, and extract it. The app comes with everything it needs to run.

| Platform | ZIP filename ends in | Open |
| --- | --- | --- |
| Mac with Apple silicon | `macOS-arm64-notarized.zip` | `Image Mody.app` |
| Mac with Intel | `macOS-Intel-notarized.zip` | `Image Mody.app` |
| Windows x64 | `Windows-x64.zip` | `Image Mody/Image Mody.exe` |

The Mac downloads are signed with Developer ID and notarized by Apple. On Windows, keep the extracted folder together when moving the app. The Windows executable is unsigned. To verify that GitHub Actions built your ZIP from this repository, run this command in the download folder with GitHub CLI installed.

```sh
gh attestation verify Image-Mody-v1.0.0-Windows-x64.zip --repo lgyEthan/image-mody
```

The app currently uses Korean labels. The steps below show the labels to look for.

## Compress files

1. Drop in your files or use **파일 추가** (Add files) or **폴더 추가** (Add folder). Common inputs include JPEG, PNG, HEIC, TIFF, BMP, WebP, AVIF, and PDF.
2. Choose **파일 압축** (Compress files). Use **DPI 지정** to change resolution while keeping the print size, or **최대 파일 크기** to set a size limit for each output. In size-limit mode, Image Mody adjusts quality and resolution together.
3. Select a file to see an estimate. Click **결과 확인** (Check result) to run a trial compression and see the actual size and DPI before saving.
4. Choose an output folder and click **저장** (Save). Image Mody writes new files with a `_small` suffix and leaves your originals in place.

The default quality preset is **균형** (Balanced). Output format and metadata options are under **고급 설정** (Advanced settings). Files stay on your device throughout.

## Edit a photo

Double-click an image in the list or select it and click **편집** (Edit). Drag a crop by hand or pick a ratio such as **1:1** or **4:5**. You can also pixelate a selected area, resize by pixel dimensions, rotate, and straighten. Straightening crops away the exposed corners by default.

Apply the edit to return to the list. You can reopen it to make changes before saving.

## Set the print size

Select a file and click **인쇄 크기…** (Print size). The panel shows its current dimensions in millimetres. Select a paper size from A0 to A6, pick a photo size, or enter your own dimensions. Drag the artwork to move it and drag a corner to scale it. **전체 맞춤** shows the whole page. **가득 채우기** fills the sheet and previews the crop.

Click **사본 저장** to write a new file. For a JPEG, PNG, or TIFF, choose **인쇄 크기만 변경** to set its print dimensions while keeping its encoded pixels and original format. A PDF or TIFF print layout can include margins. Enlarging a photo keeps its pixels and lowers its effective print PPI, shown under the preview.

PDF sizing uses an incremental update. The original file stays at the beginning of the copy. Text, fonts and embedded pictures retain their detail, and supported links and form fields follow the artwork. Signed documents and features such as scripted forms are checked before export.

**색상 관리** (Color management) defaults to keeping the original colors. To convert, choose sRGB or supply the press's CMYK ICC profile. Untagged input needs an explicit source assignment. Conversion covers photos and ordinary PDF text, paths, images and forms. Complex print PDFs with output intents, spot colors, shadings or transparency groups can be sized with their existing colors.

## Combine files into a PDF

Choose **PDF로 합치기** (Combine into PDF) and put the files in page order. You can mix images, multi-page TIFFs, and PDFs. A size limit applies to the entire merged PDF.

When compressing an existing PDF, Image Mody keeps the text, vector artwork, and page dimensions intact. It can shrink eligible embedded images, so a document made mostly of text or vectors may already be close to its smallest size.

## Documentation

- [Detailed guide in Korean](docs/user-guide.ko.md) for supported formats, export limits, CLI examples, and building from source.
- [Changelog](CHANGELOG.md) for release notes.
- [Third-party dependencies](docs/dependencies.md) for codecs, source archives, and license information.

## Contributors

[Codex](https://github.com/codex) contributed to image editing and compression, testing, and release preparation for Mac and Windows.
