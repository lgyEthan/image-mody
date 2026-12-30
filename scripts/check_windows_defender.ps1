[CmdletBinding()]
param(
    [Parameter(Mandatory)]
    [Alias('Archive')]
    [string] $Package,
    [Parameter(Mandatory)]
    [string] $AppDirectory
)

$ErrorActionPreference = 'Stop'
$packageFile = Get-Item -LiteralPath $Package
$app = Get-Item -LiteralPath $AppDirectory
$exe = Join-Path $app.FullName 'Image Mody.exe'
if ($packageFile.PSIsContainer -or -not $app.PSIsContainer -or -not (Test-Path -LiteralPath $exe -PathType Leaf)) {
    throw 'Provide the final Windows package and its application directory.'
}

$status = Get-MpComputerStatus
if (-not $status.AntivirusEnabled -or -not $status.RealTimeProtectionEnabled -or $status.AMRunningMode -ne 'Normal') {
    Write-Host "Defender mode: $($status.AMRunningMode), antivirus: $($status.AntivirusEnabled), real-time protection: $($status.RealTimeProtectionEnabled)"
    throw 'Microsoft Defender Antivirus must be active with real-time protection enabled.'
}
Update-MpSignature -UpdateSource MMPC
$status = Get-MpComputerStatus
Write-Host "Defender engine $($status.AMEngineVersion), definitions $($status.AntivirusSignatureVersion)"
if ($status.DefenderSignaturesOutOfDate) {
    throw 'Microsoft Defender Antivirus definitions are out of date.'
}

# Prefer the executable that matches the running Defender platform version.
$platform = Join-Path $env:ProgramData "Microsoft\Windows Defender\Platform\$($status.AMProductVersion)-0\MpCmdRun.exe"
$fallback = Join-Path $env:ProgramFiles 'Windows Defender\MpCmdRun.exe'
$scanner = @($platform, $fallback) | Where-Object { Test-Path -LiteralPath $_ -PathType Leaf } | Select-Object -First 1
if (-not $scanner) {
    throw 'Could not find Microsoft Defender MpCmdRun.exe.'
}

$hash = (Get-FileHash -LiteralPath $packageFile.FullName -Algorithm SHA256).Hash
foreach ($target in @($packageFile, $app)) {
    # Custom scan with reporting only so a detection makes the scan fail even
    # if it would otherwise be remediated. Real-time protection stays enabled.
    & $scanner -Scan -ScanType 3 -File $target.FullName -DisableRemediation
    if ($LASTEXITCODE -ne 0) {
        throw "Microsoft Defender scan failed or found a threat in $($target.Name) (exit $LASTEXITCODE)."
    }
}
if ((Get-FileHash -LiteralPath $packageFile.FullName -Algorithm SHA256).Hash -ne $hash) {
    throw 'The Windows package changed during verification.'
}
Write-Host "Microsoft Defender scan passed for package SHA-256 $hash and application directory."
