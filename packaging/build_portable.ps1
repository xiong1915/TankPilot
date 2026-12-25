<#
.SYNOPSIS
    Builds TankPilot PyInstaller --onedir packages, portable ZIPs, admin-web dist,
    update_manifest.json, SHA256SUMS.txt, and assembles D:\TankPilot\release.
#>
[CmdletBinding()]
param(
    [switch]$SkipAdminWeb,
    [switch]$SkipSourceZip,
    [string]$Version = "0.1.0-alpha.1",
    [int]$VersionCode = 100,
    [ValidateSet("stable", "beta")]
    [string]$Channel = "stable"
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest

$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$VenvPython = Join-Path $RepoRoot ".venv\Scripts\python.exe"
$PyInstallerExe = Join-Path $RepoRoot ".venv\Scripts\pyinstaller.exe"
$DistDir = Join-Path $RepoRoot "dist"
$BuildDir = Join-Path $RepoRoot "build"
$ReleaseDir = Join-Path $RepoRoot "release"

if (-not (Test-Path $VenvPython)) {
    throw "Isolated Python venv not found at $VenvPython"
}
if (-not (Test-Path $PyInstallerExe)) {
    throw "PyInstaller not found at $PyInstallerExe"
}

function Invoke-TempPython {
    param([string]$Code, [string[]]$Arguments = @())
    $tmp = [System.IO.Path]::Combine([System.IO.Path]::GetTempPath(), "tp_build_$([guid]::NewGuid().ToString('N')).py")
    try {
        [System.IO.File]::WriteAllText($tmp, $Code, [System.Text.UTF8Encoding]::new($false))
        & $VenvPython $tmp @Arguments
        if ($LASTEXITCODE -ne 0) {
            throw "Python helper failed (rc=$LASTEXITCODE)"
        }
    } finally {
        Remove-Item -LiteralPath $tmp -Force -ErrorAction SilentlyContinue
    }
}

$swTotal = [System.Diagnostics.Stopwatch]::StartNew()
Write-Host "=== TankPilot Portable Build (v$Version / code=$VersionCode) ===" -ForegroundColor Cyan

# 1. Clean old PyInstaller work/dist directories (never touch user data)
foreach ($dir in @($BuildDir, $DistDir)) {
    if (Test-Path $dir) {
        Write-Host "[1/7] Cleaning $dir ..."
        Remove-Item -LiteralPath $dir -Recurse -Force
    }
}

# 2. Build TankPilotUpdateHelper.exe (--onefile --noconsole)
Write-Host "[2/7] Building TankPilotUpdateHelper.exe ..."
& $PyInstallerExe --noconfirm --clean --distpath $DistDir --workpath $BuildDir (Join-Path $RepoRoot "packaging\TankPilotUpdateHelper.spec")
if ($LASTEXITCODE -ne 0) { throw "TankPilotUpdateHelper PyInstaller build failed (rc=$LASTEXITCODE)" }
$HelperExe = Join-Path $DistDir "TankPilotUpdateHelper.exe"
if (-not (Test-Path $HelperExe)) { throw "Missing built $HelperExe" }

# 3. Build TankPilot (--onedir --noconsole) & TankPilotCapture (--onedir --noconsole)
Write-Host "[3/7] Building TankPilot (--onedir) ..."
& $PyInstallerExe --noconfirm --clean --distpath $DistDir --workpath $BuildDir (Join-Path $RepoRoot "packaging\TankPilot.spec")
if ($LASTEXITCODE -ne 0) { throw "TankPilot PyInstaller build failed (rc=$LASTEXITCODE)" }

Write-Host "[3/7] Building TankPilotCapture (--onedir) ..."
& $PyInstallerExe --noconfirm --clean --distpath $DistDir --workpath $BuildDir (Join-Path $RepoRoot "packaging\TankPilotCapture.spec")
if ($LASTEXITCODE -ne 0) { throw "TankPilotCapture PyInstaller build failed (rc=$LASTEXITCODE)" }

$AppDistDir = Join-Path $DistDir "TankPilot"
$CaptureDistDir = Join-Path $DistDir "TankPilotCapture"
if (-not (Test-Path (Join-Path $AppDistDir "TankPilot.exe"))) {
    throw "Missing TankPilot.exe in $AppDistDir"
}
if (-not (Test-Path (Join-Path $CaptureDistDir "TankPilotCapture.exe"))) {
    throw "Missing TankPilotCapture.exe in $CaptureDistDir"
}

# 4. Security & Dependency Hygiene Audit (zero YOLO/ONNX/Torch/CUDA/TensorRT, zero .dev_keys/.env)
Write-Host "[4/7] Auditing built dist directories for prohibited packages and secrets ..."
$AuditScript = @'
import json
import sys
from pathlib import Path

prohibited_names = ("yolo", "ultralytics", "onnxruntime", "torch", "tensorrt", "cudart", "cublas", "cudnn")
secret_names = (".dev_keys", ".prod_keys", "dev_keys.json", "prod_keys.json", "worker.dev.vars", "worker_secrets_bulk.json", "seed_prod.sql", ".dev.vars", ".env")
forbidden_json_keys = (
    "private_pkcs8",
    "private_pkcs8_b64",
    "private_pkcs8_b64u",
    "activation_code_hmac_key",
    "admin_data_key",
    "license_signing_private_key_pkcs8_b64",
    "update_signing_private_key_pkcs8_b64",
    "terms_signing_private_key_pkcs8_b64",
)

for dist_root in [Path(p) for p in sys.argv[1:]]:
    for item in dist_root.rglob("*"):
        low = item.name.lower()
        rel_low = str(item.relative_to(dist_root)).lower()
        if any(tok in low for tok in prohibited_names):
            raise SystemExit(f"PROHIBITED_DEPENDENCY_FOUND: {item}")
        if any(sec == low or f"\\{sec}\\" in f"\\{rel_low}\\" for sec in secret_names):
            raise SystemExit(f"PROHIBITED_SECRET_FOUND: {item}")

    pub_dev = dist_root / "_internal" / "assets" / "public_keys_dev.json"
    if dist_root.name == "TankPilot" and not pub_dev.is_file():
        raise SystemExit(f"MISSING_PUBLIC_KEYS: {pub_dev}")
    for pub_file in (pub_dev, dist_root / "_internal" / "assets" / "public_keys_prod.json"):
        if pub_file.is_file():
            data = json.loads(pub_file.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise SystemExit(f"INVALID_PUBLIC_KEYS_JSON: {pub_file}")
            lowered_keys = {str(k).lower() for k in data.keys()}
            for bad_k in forbidden_json_keys:
                if bad_k in lowered_keys or any("private" in k or "hmac" in k or "secret" in k for k in lowered_keys):
                    raise SystemExit(f"PROHIBITED_PRIVATE_KEY_IN_BUNDLE: {pub_file} ({sorted(lowered_keys)})")
            for req_pub in ("license_public_key_b64", "update_public_key_b64", "terms_public_key_b64"):
                if not str(data.get(req_pub, "")).strip():
                    raise SystemExit(f"MISSING_PUBLIC_KEY_FIELD: {req_pub} in {pub_file}")
print("Dist audit PASSED: zero prohibited ML/CUDA deps, zero private/HMAC/admin secrets, public keys verified.")
'@
Invoke-TempPython -Code $AuditScript -Arguments @($AppDistDir, $CaptureDistDir)

# 5. Prepare release directory & portable ZIP archives
Write-Host "[5/7] Packaging portable ZIPs and assembling $ReleaseDir ..."
if (-not (Test-Path $ReleaseDir)) {
    New-Item -ItemType Directory -Path $ReleaseDir -Force | Out-Null
}

$AppZipName = "TankPilot-v$Version-portable-win64.zip"
$CaptureZipName = "TankPilotCapture-v$Version-portable-win64.zip"
$SourceZipName = "TankPilot-v$Version-source.zip"
$AppZipPath = Join-Path $ReleaseDir $AppZipName
$CaptureZipPath = Join-Path $ReleaseDir $CaptureZipName
$SourceZipPath = Join-Path $ReleaseDir $SourceZipName

$ZipHelperPy = @'
import sys, zipfile
from pathlib import Path

src_dir = Path(sys.argv[1]).resolve()
zip_path = Path(sys.argv[2]).resolve()
root_name = sys.argv[3]
zip_path.parent.mkdir(parents=True, exist_ok=True)
with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
    for item in sorted(src_dir.rglob("*")):
        arcname = Path(root_name) / item.relative_to(src_dir)
        if item.is_dir():
            continue
        zf.write(item, arcname=arcname.as_posix())
print(f"Created {zip_path} ({zip_path.stat().st_size} bytes)")
'@

Invoke-TempPython -Code $ZipHelperPy -Arguments @($AppDistDir, $AppZipPath, "TankPilot")

Invoke-TempPython -Code $ZipHelperPy -Arguments @($CaptureDistDir, $CaptureZipPath, "TankPilotCapture")

# 6. Build admin-web & copy static dist + release docs/scripts/migrations/source archive
Write-Host "[6/7] Building admin-web and copying release collateral ..."
if (-not $SkipAdminWeb) {
    $AdminDir = Join-Path $RepoRoot "admin-web"
    Push-Location $AdminDir
    try {
        & npm.cmd run build
        if ($LASTEXITCODE -ne 0) { throw "admin-web build failed (rc=$LASTEXITCODE)" }
    } finally {
        Pop-Location
    }
    $ReleaseAdminDist = Join-Path $ReleaseDir "admin-web-dist"
    if (Test-Path $ReleaseAdminDist) {
        Remove-Item -LiteralPath $ReleaseAdminDist -Recurse -Force
    }
    Copy-Item -Path (Join-Path $AdminDir "dist") -Destination $ReleaseAdminDist -Recurse -Force
}

# Copy TankPilot.iss, migrations, scripts, docs
Copy-Item -Path (Join-Path $RepoRoot "packaging\TankPilot.iss") -Destination (Join-Path $ReleaseDir "TankPilot.iss") -Force

$ReleaseMigrations = Join-Path $ReleaseDir "migrations"
New-Item -ItemType Directory -Path $ReleaseMigrations -Force | Out-Null
Copy-Item -Path (Join-Path $RepoRoot "backend\migrations\0001_init.sql") -Destination (Join-Path $ReleaseMigrations "0001_init.sql") -Force

$ReleaseScripts = Join-Path $ReleaseDir "scripts"
if (Test-Path $ReleaseScripts) { Remove-Item -LiteralPath $ReleaseScripts -Recurse -Force }
New-Item -ItemType Directory -Path $ReleaseScripts -Force | Out-Null
Get-ChildItem -Path (Join-Path $RepoRoot "scripts") -Filter "*.ps1" -File | ForEach-Object {
    Copy-Item -Path $_.FullName -Destination (Join-Path $ReleaseScripts $_.Name) -Force
}
Copy-Item -Path (Join-Path $RepoRoot "packaging\sign_release.py") -Destination (Join-Path $ReleaseScripts "sign_release.py") -Force

$ReleaseDocs = Join-Path $ReleaseDir "docs"
New-Item -ItemType Directory -Path $ReleaseDocs -Force | Out-Null
foreach ($docPair in @(
    @("ARCHITECTURE.md", "ARCHITECTURE.md"),
    @("AGENTS.md", "AGENTS.md"),
    @("SPEC.md", "SPEC.md"),
    @("README.md", "README.md"),
    @("HANDOFF.md", "HANDOFF.md"),
    @("TEST_REPORT.md", "TEST_REPORT.md"),
    @("TASKS.md", "TASKS.md"),
    @("PROGRESS.md", "PROGRESS.md"),
    @("assets\CAPTURE_CHECKLIST.md", "CAPTURE_CHECKLIST.md"),
    @("assets\TERMS_DEFAULT.md", "TERMS_DEFAULT.md")
)) {
    $srcDoc = Join-Path $RepoRoot $docPair[0]
    if (Test-Path $srcDoc) {
        Copy-Item -Path $srcDoc -Destination (Join-Path $ReleaseDocs $docPair[1]) -Force
    }
}

if (-not $SkipSourceZip) {
    $SourceZipPy = @'
import sys, zipfile
from pathlib import Path

repo = Path(sys.argv[1]).resolve()
out_zip = Path(sys.argv[2]).resolve()

exclude_dirs = {
    ".venv", "node_modules", ".dev_keys", ".prod_keys", "dist", "build", "release",
    "logs", "diagnostics", ".wrangler", "__pycache__", ".pytest_cache", ".ruff_cache", ".mypy_cache", ".git"
}
exclude_files = {".env", ".dev.vars"}
exclude_suffixes = {".db", ".db-wal", ".db-shm", ".sqlite", ".sqlite3", ".dpapi", ".log", ".pyc", ".pyo"}

with zipfile.ZipFile(out_zip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
    for item in sorted(repo.rglob("*")):
        rel = item.relative_to(repo)
        if any(part in exclude_dirs or part.endswith(".egg-info") for part in rel.parts):
            continue
        if item.is_dir():
            continue
        if item.name.endswith(".dev.vars") or item.suffix.lower() in {".pem", ".key", ".pfx", ".p12"} or item.name in exclude_files or item.name.startswith(".env.") and item.name != ".env.example":
            continue
        if item.suffix.lower() in exclude_suffixes or item.name.endswith(".egg-info"):
            continue
        if any(part.endswith(".egg-info") for part in rel.parts):
            continue
        zf.write(item, arcname=(Path("TankPilot") / rel).as_posix())
print(f"Created clean source archive {out_zip} ({out_zip.stat().st_size} bytes)")
'@
    Invoke-TempPython -Code $SourceZipPy -Arguments @($RepoRoot, $SourceZipPath)
}

# Write CHANGELOG.md, README_RELEASE.md, source_note.txt
$BuildDateUtc = (Get-Date).ToUniversalTime().ToString("yyyy-MM-dd")
$ChangelogContent = @'
# Changelog

## v__VERSION__ (__DATE__)
- Initial Alpha release (`VERSION_CODE = __VERSION_CODE__`, portable `--onedir` build).
- **Desktop Client (`TankPilot.exe`)**:
  - PySide6 Linear/Raycast UI with dark/light theme, cold-start mandatory EULA (`TERMS_DEFAULT.md` + remote Ed25519 terms verification).
  - Dual capture stack (Windows Graphics Capture + BitBlt fallback), UIPI elevation boundary guard, 1080p/1440p/4K DPI scaling.
  - Windows native `Windows.Media.Ocr` (`zh-Hans-CN`) + deterministic OpenCV digit fallback, plus high-risk keyword safety guard.
  - 5 FSM task modes (`comprehensive`, `gold_target`, `exp_target`, `daily_tasks`, `custom`) validated on `MockGameWindow`.
  - Fail-closed Ed25519 licensing + Windows DPAPI device identity + offline grace (`<= 24h`) + clock rollback detection.
  - Independent Ed25519 update verification + detached `TankPilotUpdateHelper.exe` atomic swap & 15s healthcheck automatic rollback.
- **Standalone Capture Tool (`TankPilotCapture.exe`)**:
  - Original-resolution PNG capture, deduplication, categorization, and local diagnostics export.
- **Backend & Admin Web**:
  - Cloudflare Workers + D1 (`migrations/0001_init.sql`) and Vue 3 + TypeScript admin console (`admin-web-dist/`).
'@
$ChangelogContent = $ChangelogContent.Replace("__VERSION__", $Version).Replace("__VERSION_CODE__", "$VersionCode").Replace("__DATE__", $BuildDateUtc)
[System.IO.File]::WriteAllText((Join-Path $ReleaseDir "CHANGELOG.md"), $ChangelogContent + "`n", [System.Text.UTF8Encoding]::new($false))

$ReadmeReleaseContent = @'
# TankPilot v__VERSION__ 发布说明 (`README_RELEASE.md`)

> **版本状态**: `v__VERSION__`（Alpha 测试版，`VERSION_CODE = __VERSION_CODE__`）
> **打包形式**: PyInstaller `--onedir` 便携测试包（`.zip`）

---

## 1. 重要声明与环境诚实标注

1. **Inno Setup (`ISCC.exe`) 未安装 -> 便携测试包交付**:
   - 当前构建环境未安装 Inno Setup (`ISCC.exe`)，因此本目录交付明确标注的便携运行压缩包（`__APP_ZIP__`、`__CAPTURE_ZIP__`）及完整的 Inno Setup 6 脚本 `TankPilot.iss`（严禁冒充已编译 EXE 安装包）。
2. **Windows Defender SmartScreen 未商业签名提示**:
   - 本 Alpha 测试包的二进制文件（`TankPilot.exe`、`TankPilotCapture.exe`、`TankPilotUpdateHelper.exe`）**未使用商业 EV/OV 代码签名证书签名**，在 Windows 11 上首次启动时可能触发 SmartScreen 提示（“Windows 已保护你的电脑”）。
   - 使用前请务必核对 `SHA256SUMS.txt`，确认哈希完全一致后再点击“更多信息 -> 仍要运行”。
3. **Mock 模板 vs 真实游戏素材**:
   - 当前内置模板位于 `assets/templates/mock/`（明确标注 `MOCK`），已完成 `MockGameWindow` 全套自动化与短时压测验证。
   - `assets/templates/real/` 预留为真实《巅峰坦克》客户端热加载目录；请使用 `TankPilotCapture.exe` 按 `docs/CAPTURE_CHECKLIST.md` 采集真实画面后替换并执行“重载模板”。
4. **Cloudflare 后端与管理后台**:
   - 授权后端与管理后台已通过本地 `wrangler dev --local` + 本地 D1 集成联调验证；未提供线上 `CLOUDFLARE_API_TOKEN` / `CLOUDFLARE_ACCOUNT_ID` 前不执行线上部署。
   - 本目录已附带 `migrations/0001_init.sql`、`admin-web-dist/` 与需人工确认的 `scripts/deploy_backend.ps1`、`scripts/deploy_admin.ps1`。

---

## 2. 交付物清单

| 文件 / 目录 | 说明 |
|---|---|
| `__APP_ZIP__` | TankPilot 主程序便携运行包（PyInstaller `--onedir`，含 `TankPilot.exe`、`TankPilotUpdateHelper.exe`、`assets/`） |
| `__CAPTURE_ZIP__` | 独立素材采集工具便携包（`TankPilotCapture.exe`） |
| `TankPilot.iss` | Inno Setup 6 免管理员安装脚本（保留 `%APPDATA%\TankPilot` 与 `%LOCALAPPDATA%\TankPilot`） |
| `update_manifest.json` | 独立 Ed25519 签名的更新清单（含 `sha256`、`size_bytes`） |
| `SHA256SUMS.txt` | 核心交付产物 SHA-256 校验清单 |
| `CHANGELOG.md` | 版本更新日志 |
| `migrations/0001_init.sql` | Cloudflare D1 数据库初始化迁移脚本 |
| `admin-web-dist/` | 已构建的 Vue 3 管理后台静态产物（可直接用于 Cloudflare Pages 部署） |
| `scripts/` | 单元测试、冒烟测试、60-120s 短时压测、30m/8h 一键长时压测、签名与部署脚本 |
| `docs/` | `ARCHITECTURE.md`、`AGENTS.md`、`PROGRESS.md`、`CAPTURE_CHECKLIST.md`、`TERMS_DEFAULT.md` |
| `__SOURCE_ZIP__` | 清洁源码归档（排除 `.venv`、`node_modules`、`.dev_keys`、`dist`、`build`、`release`） |
| `source_note.txt` | 完整源码位置与说明 |

---

## 3. 快速校验与运行

```powershell
# 1. 校验压缩包 SHA-256
Get-FileHash .\__APP_ZIP__ -Algorithm SHA256
Get-Content .\SHA256SUMS.txt

# 2. 解压至普通用户目录（如 D:\Apps\TankPilot）后运行
.\TankPilot.exe
```

> 所有用户配置与数据写入 `%APPDATA%\TankPilot` 与 `%LOCALAPPDATA%\TankPilot`，严禁写入安装目录或系统敏感区，卸载/升级不会覆盖用户配置。
'@
$ReadmeReleaseContent = $ReadmeReleaseContent.Replace("__VERSION__", $Version).Replace("__VERSION_CODE__", "$VersionCode").Replace("__APP_ZIP__", $AppZipName).Replace("__CAPTURE_ZIP__", $CaptureZipName).Replace("__SOURCE_ZIP__", $SourceZipName)
[System.IO.File]::WriteAllText((Join-Path $ReleaseDir "README_RELEASE.md"), $ReadmeReleaseContent + "`n", [System.Text.UTF8Encoding]::new($false))

$SourceNoteContent = @"
TankPilot 完整源码位于本地工作区：D:\TankPilot\
本发布目录同时附带清洁源码归档：$SourceZipName
（归档已严格排除 .venv、node_modules、.dev_keys、.dev.vars、.env、dist、build、release、.wrangler 及本地数据库/日志。）
"@
[System.IO.File]::WriteAllText((Join-Path $ReleaseDir "source_note.txt"), $SourceNoteContent + "`n", [System.Text.UTF8Encoding]::new($false))

# 7. Sign update_manifest.json and generate SHA256SUMS.txt
Write-Host "[7/7] Signing update_manifest.json and generating SHA256SUMS.txt ..."
$SignArgs = @(
    (Join-Path $RepoRoot "packaging\sign_release.py"),
    "--file", $AppZipPath,
    "--version", $Version,
    "--version-code", "$VersionCode",
    "--min-supported-version-code", "$VersionCode",
    "--channel", $Channel,
    "--download-url", "https://downloads.tankpilot.example/$AppZipName",
    "--changelog-file", (Join-Path $ReleaseDir "CHANGELOG.md"),
    "--output", (Join-Path $ReleaseDir "update_manifest.json")
)
if (-not $env:UPDATE_SIGNING_PRIVATE_KEY_PKCS8_B64) {
    $SignArgs += "--allow-dev-key-fallback"
}
& $VenvPython @SignArgs
if ($LASTEXITCODE -ne 0) { throw "sign_release.py failed (rc=$LASTEXITCODE)" }

$ShaScript = @'
import hashlib, sys
from pathlib import Path

release_dir = Path(sys.argv[1]).resolve()
targets = [
    p for p in sorted(release_dir.rglob("*"))
    if p.is_file()
    and p.name != "SHA256SUMS.txt"

]
lines = []
for f in targets:
    h = hashlib.sha256(f.read_bytes()).hexdigest().lower()
    rel = f.relative_to(release_dir).as_posix()
    lines.append(f"{h}  {rel}")
(release_dir / "SHA256SUMS.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
print(f"Wrote SHA256SUMS.txt ({len(lines)} entries)")
'@
Invoke-TempPython -Code $ShaScript -Arguments @($ReleaseDir)

$swTotal.Stop()
Write-Host "=== Build completed in $([math]::Round($swTotal.Elapsed.TotalSeconds, 1))s ===" -ForegroundColor Green
