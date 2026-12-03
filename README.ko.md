<h1 align="center">Image Mody · 이미지 모디</h1>

<p align="center">
  <strong>Mac과 Windows에서 이미지와 PDF를 압축하세요.</strong><br>
  DPI나 최대 용량을 정해 파일을 줄이고, 사진을 자르거나 여러 파일을 한 PDF로 합칠 수 있습니다.
</p>

<p align="center">
  <a href="README.md">English</a> · <strong>한국어</strong>
</p>

<p align="center">
  <strong>Image Mody 1.0.0 다운로드</strong><br>
  <a href="https://github.com/lgyEthan/image-mody/releases/download/v1.0.0/Image-Mody-v1.0.0-macOS-arm64-notarized.zip">Mac (Apple silicon)</a> ·
  <a href="https://github.com/lgyEthan/image-mody/releases/download/v1.0.0/Image-Mody-v1.0.0-macOS-Intel-notarized.zip">Mac (Intel)</a> ·
  <a href="https://github.com/lgyEthan/image-mody/releases/download/v1.0.0/Image-Mody-v1.0.0-Windows-x64.zip">Windows (x64)</a>
</p>

<p align="center">
  <img src="docs/image-mody-preview.png" width="800" alt="이미지 모디에서 여러 이미지를 불러와 최대 용량을 지정하고 원본과 압축 결과를 나란히 비교하는 화면.">
</p>

<p align="center">
  <a href="#설치">설치</a> · <a href="#파일-압축">파일 압축</a> · <a href="#사진-편집">사진 편집</a> · <a href="#인쇄-크기">인쇄 크기</a> · <a href="#pdf로-합치기">PDF로 합치기</a>
</p>

## 설치

- **Mac (macOS 15 이상)** — ZIP을 풀고 `Image Mody.app`을 응용 프로그램 폴더로 옮기세요. 두 Mac용 앱 모두 Apple 공증을 받았습니다.
- **Windows 10 또는 11 (x64)** — ZIP 전체를 풀고 `Image Mody` 폴더 안의 `Image Mody.exe`를 여세요. 실행 파일은 미서명 상태입니다.

체크섬, Windows 빌드 검증 방법, 외부 라이브러리의 소스 코드는 [릴리스 안내](https://github.com/lgyEthan/image-mody/releases/tag/v1.0.0)에서 확인할 수 있습니다.

## 파일 압축

1. 파일을 끌어다 놓거나 **파일 추가**, **폴더 추가**를 누릅니다. JPEG, PNG, HEIC, TIFF, BMP, WebP, AVIF, PDF 등을 열 수 있습니다.
2. **파일 압축**을 선택합니다. 인쇄 크기를 유지하면서 해상도를 바꾸려면 **DPI 지정**, 파일마다 용량 상한을 정하려면 **최대 파일 크기**를 고릅니다. 용량 모드에서는 화질과 해상도를 자동으로 조절합니다.
3. 파일을 선택하면 예상값을 볼 수 있습니다. 저장 전 실제 용량과 DPI를 확인하려면 **결과 확인**을 누릅니다.
4. **저장…**을 누르고 시스템 창에서 폴더를 고릅니다. 결과는 이름 뒤에 `_small`이 붙은 새 파일로 저장됩니다.

기본 품질은 **균형**입니다. 출력 형식과 메타데이터 설정은 **고급 설정**에서 바꿀 수 있습니다. 파일은 작업하는 동안 기기 안에만 머무릅니다.

## 사진 편집

목록에서 이미지를 두 번 클릭하거나, 파일을 선택하고 **편집**을 누릅니다. 직접 자를 영역을 잡거나 **1:1**, **4:5** 같은 비율을 고를 수 있습니다. 모자이크, 픽셀 크기 조절, 회전과 기울기 보정도 가능합니다. 기울기를 보정할 때 생기는 빈 모서리는 기본적으로 잘라냅니다.

편집을 적용하면 목록으로 돌아갑니다. 저장하기 전에 편집 창을 다시 열어 수정할 수 있습니다.

## 인쇄 크기

파일을 선택한 뒤 왼쪽 **인쇄 크기**에서 **배치 설정…**을 여세요. A0–A6, 사진 규격, Letter 또는 사용자 지정 크기를 선택할 수 있습니다. 사진이나 페이지를 끌어 위치를 옮기고 모서리를 끌어 확대하세요. **전체 맞춤**은 전체를 보여 주고, **가득 채우기**는 용지 가장자리에서 잘리는 부분을 미리 보여 줍니다.

**적용**을 누르면 왼쪽 아래 작업 순서에 인쇄 배치가 추가됩니다. **파일 압축**이나 **PDF로 합치기**로 이동해 배치를 그대로 사용하거나, **인쇄 사본 저장…**으로 배치만 저장할 수 있습니다. JPEG·PNG·TIFF의 **인쇄 크기만 변경**은 인코딩된 픽셀과 파일 형식을 유지합니다.

기존 PDF는 원본 바이트 뒤에 배치 변경분을 추가합니다. 글꼴·벡터·그림의 디테일이 유지되고, 지원하는 링크와 양식도 그림과 함께 이동합니다. 전자서명이나 동적 스크립트처럼 변경 후 보존을 검증할 수 없는 구조는 저장 전에 알려줍니다.

**색상**의 기본값은 **원본 유지**입니다. **CMYK**를 고르면 내장 APTEC 코팅지 프로파일을 사용합니다. 인쇄소에서 받은 프로파일이 있다면 **고급 색상 설정**에서 지정하세요. 원본에 내장 ICC가 있으면 우선 사용하고, ICC가 없는 RGB·회색조는 기본적으로 sRGB로 해석합니다. 출력 인텐트, 별색, 그라데이션, 투명도 그룹이 있는 인쇄 PDF는 기존 색상을 유지하면서 크기를 바꿀 수 있습니다.

## PDF로 합치기

**PDF로 합치기**를 선택하고 파일을 원하는 페이지 순서로 정렬합니다. 이미지, 여러 페이지 TIFF, PDF를 섞어서 넣을 수 있습니다. 최대 용량을 지정하면 합친 PDF 전체에 적용됩니다.

기존 PDF를 압축할 때는 텍스트, 벡터 그림, 페이지 크기를 유지합니다. 줄일 수 있는 내장 이미지를 압축하는 방식이라 텍스트와 벡터 위주의 PDF는 용량이 크게 줄지 않을 수 있습니다.

## 문서

- [상세 사용 및 빌드 가이드](docs/user-guide.ko.md)에서 지원 형식, 저장 제약, CLI 예제, 소스 빌드 방법을 확인할 수 있습니다.
- [변경 기록](CHANGELOG.md)에서 버전별 변경 사항을 확인할 수 있습니다.
- [외부 라이브러리 안내](docs/dependencies.md)에 코덱, 소스 묶음, 라이선스를 정리했습니다.

## 기여

[Codex](https://github.com/codex)는 이미지 편집과 압축 기능, 테스트, Mac·Windows 배포 준비에 기여했습니다.
