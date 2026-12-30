$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true

$name = 'Image-Mody-v1.0.8-Windows-x64'
$work = Join-Path $env:RUNNER_TEMP 'image-mody-installer'
$output = Join-Path $PWD 'dist'
New-Item -ItemType Directory -Path $work, $output -Force | Out-Null

gh release download v1.0.8 --repo lgyEthan/image-mody --pattern "$name.zip" --dir $work
$zip = Join-Path $work "$name.zip"
$zipHash = '5da5ae42b374ec575de8a26d224015cdcadd4a9f870d840f82771fb3b23e6efe'
if ((Get-FileHash -LiteralPath $zip).Hash -ne $zipHash) {
    throw 'The release ZIP does not match the verified 1.0.8 payload.'
}
gh attestation verify $zip --repo lgyEthan/image-mody --source-digest 6c00772321b375c198c0bb059f99655cbdf2ab3f

Expand-Archive -LiteralPath $zip -DestinationPath $work
$source = Join-Path $work 'Image Mody'
$sourceExe = Get-Item -LiteralPath (Join-Path $source 'Image Mody.exe')
if ($sourceExe.VersionInfo.ProductVersion -cne '1.0.8') {
    throw 'Unexpected version in the 1.0.8 release ZIP.'
}

$compilerSetup = Join-Path $work 'innosetup-7.1.1-x64.exe'
$compilerDir = Join-Path $work 'inno'
Invoke-WebRequest -Uri 'https://github.com/jrsoftware/issrc/releases/download/is-7_1_1/innosetup-7.1.1-x64.exe' -OutFile $compilerSetup
$compilerHash = '8a5a6711c3766a6e5fb74f280ba0e3551e719ce94538d901fdbd1f8f9920b3f0'
if ((Get-FileHash -LiteralPath $compilerSetup).Hash -ne $compilerHash -or
    (Get-AuthenticodeSignature -LiteralPath $compilerSetup).Status -ne 'Valid') {
    throw 'Inno Setup failed checksum or signature verification.'
}
$silent = '/VERYSILENT /SUPPRESSMSGBOXES /NORESTART'
$process = Start-Process -FilePath $compilerSetup -ArgumentList "$silent /SP- /CURRENTUSER /DIR=""$compilerDir""" -Wait -PassThru
if ($process.ExitCode -ne 0) {
    throw "Inno Setup installation failed (exit $($process.ExitCode))."
}

$compiler = Join-Path $compilerDir 'ISCC.exe'
& $compiler /Q "/DAppSource=$source" "/O$output" 'packaging\windows-installer.iss'
$setup = Join-Path $output "$name-Setup.exe"
$hash = (Get-FileHash -LiteralPath $setup).Hash
.\scripts\check_windows_defender.ps1 -Package $setup -AppDirectory $source

$process = Start-Process -FilePath $setup -ArgumentList "$silent /SP- /LANG=english" -Wait -PassThru
if ($process.ExitCode -ne 0) {
    throw "Image Mody installation failed (exit $($process.ExitCode))."
}
$installed = Join-Path $env:LOCALAPPDATA 'Programs\Image Mody'
$shortcut = Join-Path ([Environment]::GetFolderPath('Programs')) 'Image Mody.lnk'
$exe = Join-Path $installed 'Image Mody.exe'
if ((New-Object -ComObject WScript.Shell).CreateShortcut($shortcut).TargetPath -ne $exe) {
    throw 'The Start menu shortcut does not point to the installed app.'
}
foreach ($file in (Get-ChildItem -LiteralPath $source -File -Recurse -Force)) {
    $relativePath = [IO.Path]::GetRelativePath($source, $file.FullName)
    $installedFile = Join-Path $installed $relativePath
    if ((Get-FileHash -LiteralPath $installedFile).Hash -ne (Get-FileHash -LiteralPath $file.FullName).Hash) {
        throw "Installed file differs from the release ZIP: $relativePath"
    }
}
.\scripts\check_windows_defender.ps1 -Package $setup -AppDirectory $installed

$report = Join-Path $work 'self-test.txt'
$process = Start-Process -FilePath $exe -WorkingDirectory $installed -ArgumentList "--self-test ""$report""" -Wait -PassThru
if ($process.ExitCode -ne 0 -or !(Select-String -LiteralPath $report -Pattern '^status: passed$' -Quiet)) {
    throw 'The installed app failed its self-test.'
}
Get-Content -LiteralPath $report

$process = Start-Process -FilePath (Join-Path $installed 'unins000.exe') -ArgumentList $silent -Wait -PassThru
if ($process.ExitCode -ne 0 -or (Test-Path -LiteralPath $exe) -or (Test-Path -LiteralPath $shortcut)) {
    throw 'Image Mody did not uninstall cleanly.'
}
Write-Host 'Verified installation, Start menu shortcut, installed payload, self-test and removal.'

if ((Get-FileHash -LiteralPath $setup).Hash -ne $hash) {
    throw 'The Windows installer changed during verification.'
}
"$($hash.ToLowerInvariant())  $name-Setup.exe" | Set-Content -LiteralPath "$setup.sha256" -Encoding ascii
