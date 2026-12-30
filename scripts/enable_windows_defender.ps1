$ErrorActionPreference = 'Stop'

Set-MpPreference -DisableRealtimeMonitoring $false -DisableArchiveScanning $false -DisableIOAVProtection $false
# The hosted image excludes its entire system and work drives by default.
$driveRoots = @(
  [IO.Path]::GetPathRoot($env:GITHUB_WORKSPACE)
  [IO.Path]::GetPathRoot($env:RUNNER_TEMP)
) | Select-Object -Unique
foreach ($drive in $driveRoots) {
  if ((Get-MpPreference).ExclusionPath -contains $drive) {
    Remove-MpPreference -ExclusionPath $drive
  }
}
