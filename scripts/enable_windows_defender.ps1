$ErrorActionPreference = 'Stop'

Set-MpPreference -DisableRealtimeMonitoring $false -DisableArchiveScanning $false -DisableIOAVProtection $false
# The hosted image excludes its entire system and work drives by default.
$driveRoots = @(
  [IO.Path]::GetPathRoot($env:GITHUB_WORKSPACE)
  [IO.Path]::GetPathRoot($env:RUNNER_TEMP)
  [IO.Path]::GetPathRoot($env:LOCALAPPDATA)
) | Select-Object -Unique
foreach ($drive in $driveRoots) {
  if ((Get-MpPreference).ExclusionPath -contains $drive) {
    Remove-MpPreference -ExclusionPath $drive
  }
}

for ($attempt = 0; $attempt -lt 24; $attempt++) {
    $status = Get-MpComputerStatus
    if ($status.AntivirusEnabled -and $status.RealTimeProtectionEnabled -and $status.AMRunningMode -eq 'Normal') {
        Write-Host "Microsoft Defender Antivirus is active with real-time protection enabled."
        return
    }
    if ($attempt % 6 -eq 0) {
        Write-Host "Defender mode: $($status.AMRunningMode), antivirus: $($status.AntivirusEnabled), real-time protection: $($status.RealTimeProtectionEnabled)"
        Set-MpPreference -DisableRealtimeMonitoring $false -DisableArchiveScanning $false -DisableIOAVProtection $false
    }
    Start-Sleep -Seconds 5
}
Get-Service WinDefend, WdNisSvc | Format-Table -AutoSize
Get-MpPreference | Select-Object DisableRealtimeMonitoring, DisableArchiveScanning, DisableIOAVProtection | Format-List
throw 'Microsoft Defender Antivirus did not activate within two minutes.'
