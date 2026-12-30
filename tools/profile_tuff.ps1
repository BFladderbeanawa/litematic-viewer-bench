[CmdletBinding()]
param(
  [ValidateSet('configure', 'run', 'trace')]
  [string]$Mode = 'run',
  [string]$Scenario = 'S4_EntityLayers',
  [ValidateRange(2, 10001)][int]$Frames = 201,
  [ValidateRange(1, 3600)][int]$TimeoutSeconds = 120,
  [switch]$OpenProfile
)

$ErrorActionPreference = 'Stop'
$Root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$Build = Join-Path $Root 'build-tuff-profile'
$Exe = Join-Path $Build 'tuff\tuff_interactive.exe'
$Jar = Join-Path $Root 'tuff-deps\1.20.1.jar'
$Suite = Join-Path $Root 'bench_suite'
$OutputDir = Join-Path $Suite 'profile'
$ScenarioPath = Join-Path $Suite "$Scenario.litematic"
$Ninja = Join-Path $Root 'build-tools\bin\ninja.exe'
$Vulkan = Join-Path $Root 'tuff-deps\SDK'

if (-not (Test-Path $ScenarioPath)) { throw "Unknown benchmark scene: $Scenario" }
if (-not (Test-Path $Jar)) { throw "Missing material jar: $Jar" }
New-Item -ItemType Directory -Force $OutputDir | Out-Null

function Invoke-Native([string]$File, [string[]]$Arguments) {
  & $File @Arguments
  if ($LASTEXITCODE -ne 0) { throw "$File failed with exit code $LASTEXITCODE" }
}

if ($Mode -eq 'configure') {
  $env:VULKAN_SDK = $Vulkan
  Invoke-Native 'cmake' @('-S', (Join-Path $Root 'tuff_interactive'), '-B', $Build, '-G', 'Ninja',
    "-DCMAKE_MAKE_PROGRAM=$Ninja", '-DCMAKE_BUILD_TYPE=RelWithDebInfo', '-DTUFF_PROFILE=ON',
    '-DCMAKE_CXX_COMPILER=g++', '-DCMAKE_C_COMPILER=gcc')
  exit 0
}

if (-not (Test-Path $Exe)) { throw "Missing $Exe; run the configure/build task first" }
$stamp = Get-Date -Format 'yyyyMMdd_HHmmss_fff'
$Report = Join-Path $OutputDir "tuff_${Scenario}_$stamp.json"
$Trace = Join-Path $OutputDir "$Scenario`_$stamp.etl"
$env:VULKAN_SDK = $Vulkan
$env:TUFF_BENCH_FILE = $Report
$env:TUFF_BENCH_FRAMES = "$Frames"
$arguments = @('--jar', ('"' + $Jar + '"'), ('"' + $ScenarioPath + '"'))
$session = "TuffProfile$PID"
$wprStarted = $false
$process = $null
try {
  if ($Mode -eq 'trace') {
    # WPR is the supported Windows system sampler. VS Code is the launcher;
    # open the resulting ETL in WPA after the task completes.
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    if (-not ([Security.Principal.WindowsPrincipal]::new($identity)).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
      throw 'WPR requires elevation. Use the VS Code frame profile task without administrator rights.'
    }
    Invoke-Native 'wpr.exe' @('-start', 'CPU.verbose', '-start', 'GPU.verbose', '-filemode', '-instancename', $session)
    $wprStarted = $true
  }
  $process = Start-Process -FilePath $Exe -ArgumentList $arguments -WorkingDirectory (Split-Path $Exe) -PassThru
  if (-not $process.WaitForExit($TimeoutSeconds * 1000)) {
    Stop-Process -Id $process.Id -Force -ErrorAction SilentlyContinue
    throw "Tuff benchmark timed out after $TimeoutSeconds seconds"
  }
  if ($process.ExitCode -ne 0) { throw "Tuff benchmark exited with code $($process.ExitCode)" }
  if (-not (Test-Path $Report)) { throw "Tuff did not write $Report" }
} finally {
  if ($wprStarted) {
    Invoke-Native 'wpr.exe' @('-stop', $Trace, "Tuff $Scenario $stamp", '-skipPdbGen', '-compress', '-instancename', $session)
  }
}

Write-Host "Report: $Report"
Invoke-Native 'python' @('-B', (Join-Path $PSScriptRoot 'frame_profile.py'), $Report, "$Frames")
if ($OpenProfile) {
  Invoke-Native 'code.cmd' @('--reuse-window', [IO.Path]::ChangeExtension($Report, 'gpu.cpuprofile'), [IO.Path]::ChangeExtension($Report, 'cpuprofile'))
}
if ($Mode -eq 'trace') { Write-Host "Trace:  $Trace" }
