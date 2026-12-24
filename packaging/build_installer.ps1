<#
.SYNOPSIS
    Builds TankPilot Inno Setup installer when ISCC.exe is installed.
    Honesty rule: When ISCC.exe is unavailable, explicitly reports external condition
    blocker and refuses to masquerade portable ZIPs as a signed EXE installer.
#>
[CmdletBinding()]
param(
    [switch]$BuildPortableIfMissing
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest

$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$IssPath = Join-Path $RepoRoot "packaging\TankPilot.iss"

$Candidates = @()
$Cmd = Get-Command "ISCC.exe" -ErrorAction SilentlyContinue
if ($Cmd) {
    $Candidates += $Cmd.Source
}
$Candidates += @(
    "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
    "${env:ProgramFiles}\Inno Setup 6\ISCC.exe",
    "${env:LOCALAPPDATA}\Programs\Inno Setup 6\ISCC.exe"
)

$IsccExe = $Candidates | Where-Object { $_ -and (Test-Path $_) } | Select-Object -First 1

if (-not $IsccExe) {
    Write-Host "外部条件阻塞: Inno Setup (ISCC.exe) 未安装，仅交付明确标注的便携测试包及 .iss 脚本，不冒充正式 EXE 安装包" -ForegroundColor Yellow
    if ($BuildPortableIfMissing) {
        & (Join-Path $PSScriptRoot "build_portable.ps1")
    }
    exit 2
}

if (-not (Test-Path (Join-Path $RepoRoot "dist\TankPilot\TankPilot.exe"))) {
    Write-Host "dist\TankPilot not found; running build_portable.ps1 first ..."
    & (Join-Path $PSScriptRoot "build_portable.ps1")
}

Write-Host "Compiling Inno Setup installer using $IsccExe ..." -ForegroundColor Cyan
& $IsccExe $IssPath
if ($LASTEXITCODE -ne 0) {
    throw "ISCC.exe failed with exit code $LASTEXITCODE"
}
Write-Host "Inno Setup installer compiled successfully into $RepoRoot\release" -ForegroundColor Green
