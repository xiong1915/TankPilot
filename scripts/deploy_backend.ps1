<#
.SYNOPSIS
    Manual production deployment script for TankPilot Cloudflare Workers + D1 backend.
    NEVER runs automatically without explicit CLOUDFLARE_API_TOKEN, CLOUDFLARE_ACCOUNT_ID,
    and explicit interactive operator confirmation.
#>
[CmdletBinding()]
param(
    [string]$DatabaseName = "tankpilot-db",
    [string]$Environment = "production"
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest

$CandidateRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$RepoRoot = if (Test-Path (Join-Path $CandidateRoot "backend\wrangler.jsonc")) { $CandidateRoot } elseif (Test-Path "D:\TankPilot\backend\wrangler.jsonc") { "D:\TankPilot" } else { throw "Cannot locate TankPilot backend." }
$BackendDir = Join-Path $RepoRoot "backend"

if (-not $env:CLOUDFLARE_API_TOKEN -or -not $env:CLOUDFLARE_ACCOUNT_ID) {
    Write-Host "外部条件阻塞: 未检测到 CLOUDFLARE_API_TOKEN 或 CLOUDFLARE_ACCOUNT_ID，严禁执行线上部署。请先配置真实生产凭据。" -ForegroundColor Yellow
    exit 2
}

Write-Host "=== TankPilot Cloudflare Workers + D1 生产部署预检 ===" -ForegroundColor Cyan
Write-Host "目标目录      : $BackendDir"
Write-Host "目标 D1 数据库 : $DatabaseName"
Write-Host "目标环境      : $Environment"
Write-Host "提示: 请确认已在 wrangler.jsonc 中配置真实线上 database_id，且通过 'npx.cmd wrangler secret put' 注入生产独立私钥（严禁复用 .dev_keys）！" -ForegroundColor Yellow

$Confirm = Read-Host "输入 DEPLOY-BACKEND-PROD 确认执行线上 D1 迁移与 Worker 部署"
if ($Confirm -ne "DEPLOY-BACKEND-PROD") {
    Write-Host "已取消部署。" -ForegroundColor Yellow
    exit 1
}

Push-Location $BackendDir
try {
    & npx.cmd wrangler whoami
    if ($LASTEXITCODE -ne 0) { throw "wrangler whoami 鉴权失败" }

    & npx.cmd wrangler d1 migrations apply $DatabaseName --remote
    if ($LASTEXITCODE -ne 0) { throw "D1 远程迁移失败" }

    & npx.cmd wrangler deploy
    if ($LASTEXITCODE -ne 0) { throw "Worker 部署失败" }
} finally {
    Pop-Location
}

Write-Host "Cloudflare Workers + D1 部署完成。" -ForegroundColor Green
