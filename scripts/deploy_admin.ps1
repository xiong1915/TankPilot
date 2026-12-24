<#
.SYNOPSIS
    Manual production build & deployment script for TankPilot Vue 3 Admin Console (Cloudflare Pages).
    NEVER runs automatically without explicit CLOUDFLARE_API_TOKEN, CLOUDFLARE_ACCOUNT_ID,
    and explicit interactive operator confirmation.
#>
[CmdletBinding()]
param(
    [string]$ProjectName = "tankpilot-admin",
    [string]$Branch = "main"
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest

$CandidateRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$RepoRoot = if (Test-Path (Join-Path $CandidateRoot "admin-web\package.json")) { $CandidateRoot } elseif (Test-Path "D:\TankPilot\admin-web\package.json") { "D:\TankPilot" } else { throw "Cannot locate TankPilot admin-web." }
$AdminDir = Join-Path $RepoRoot "admin-web"

if (-not $env:CLOUDFLARE_API_TOKEN -or -not $env:CLOUDFLARE_ACCOUNT_ID) {
    Write-Host "外部条件阻塞: 未检测到 CLOUDFLARE_API_TOKEN 或 CLOUDFLARE_ACCOUNT_ID，严禁执行 Cloudflare Pages 线上部署。" -ForegroundColor Yellow
    exit 2
}

Write-Host "=== TankPilot Admin Web (Cloudflare Pages) 部署预检 ===" -ForegroundColor Cyan
Write-Host "目标目录     : $AdminDir"
Write-Host "Pages 项目名 : $ProjectName"
Write-Host "分支         : $Branch"

$Confirm = Read-Host "输入 DEPLOY-ADMIN-PROD 确认构建并部署至 Cloudflare Pages"
if ($Confirm -ne "DEPLOY-ADMIN-PROD") {
    Write-Host "已取消部署。" -ForegroundColor Yellow
    exit 1
}

Push-Location $AdminDir
try {
    & npm.cmd run build
    if ($LASTEXITCODE -ne 0) { throw "admin-web build 失败" }

    & npx.cmd wrangler pages deploy dist --project-name $ProjectName --branch $Branch
    if ($LASTEXITCODE -ne 0) { throw "Cloudflare Pages 部署失败" }
} finally {
    Pop-Location
}

Write-Host "Admin Web (Cloudflare Pages) 部署完成。" -ForegroundColor Green
