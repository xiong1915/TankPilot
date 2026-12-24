<#
.SYNOPSIS
    Runs all TankPilot unit test suites (Python pytest, backend Vitest/tsc, admin-web Vitest/build).
    Each Python unit test has <= 30s timeout enforced by pyproject.toml.
#>
[CmdletBinding()]
param()

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest

$CandidateRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$RepoRoot = if (Test-Path (Join-Path $CandidateRoot "tankpilot")) { $CandidateRoot } elseif (Test-Path "D:\TankPilot\tankpilot") { "D:\TankPilot" } else { throw "Cannot locate TankPilot root." }
$VenvPython = Join-Path $RepoRoot ".venv\Scripts\python.exe"

$swTotal = [System.Diagnostics.Stopwatch]::StartNew()
Write-Host "=== [1/3] Python Unit Tests (timeout <= 30s/item) ===" -ForegroundColor Cyan
& $VenvPython -m pytest (Join-Path $RepoRoot "tests\unit") -v
if ($LASTEXITCODE -ne 0) { throw "Python unit tests failed (rc=$LASTEXITCODE)" }

Write-Host "`n=== [2/3] Backend Typecheck & Vitest ===" -ForegroundColor Cyan
Push-Location (Join-Path $RepoRoot "backend")
try {
    & npm.cmd run typecheck
    if ($LASTEXITCODE -ne 0) { throw "Backend typecheck failed (rc=$LASTEXITCODE)" }
    & npm.cmd test
    if ($LASTEXITCODE -ne 0) { throw "Backend Vitest failed (rc=$LASTEXITCODE)" }
} finally {
    Pop-Location
}

Write-Host "`n=== [3/3] Admin-Web Vitest & Production Build ===" -ForegroundColor Cyan
Push-Location (Join-Path $RepoRoot "admin-web")
try {
    & npm.cmd test
    if ($LASTEXITCODE -ne 0) { throw "Admin-Web Vitest failed (rc=$LASTEXITCODE)" }
    & npm.cmd run build
    if ($LASTEXITCODE -ne 0) { throw "Admin-Web build failed (rc=$LASTEXITCODE)" }
} finally {
    Pop-Location
}

$swTotal.Stop()
Write-Host "`nAll unit test suites passed in $([math]::Round($swTotal.Elapsed.TotalSeconds, 2))s." -ForegroundColor Green
