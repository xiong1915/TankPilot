# TankPilot 里程碑进度与验证账本 (`PROGRESS.md`)

> **活跃模型分配策略（方案 A）**:
> - 核心开发、联调、UI/UX 设计、测试、代码审查：`Gemini Neon (High)`
> - 常规构建、打包、脚本整理：`Gemini Helium (Medium)`（不可用时回退至 `Gemini Neon (High)`）
> - 高难度专项攻坚：`Gemini Carbon (High)`

---

## 里程碑总览 (M0–M7)

| 里程碑 | 模块范围 | 实现状态 | 验证结论标签 | 负责模型 / 角色 | 关键交付与说明 |
|---|---|---|---|---|---|
| **M0** | Bootstrap、Python 3.12.16 隔离环境、核心文档与 Dev 密钥工具 | **已完成** | `真实环境测试通过` | Worker 0 (Bootstrap) | `.venv` (`cpython-3.12.16`)、`pyproject.toml`、`requirements.lock`、`AGENTS.md`、`ARCHITECTURE.md`、`PROGRESS.md`、`assets/TERMS_DEFAULT.md`、`assets/CAPTURE_CHECKLIST.md`、`assets/public_keys_dev.json`（仅公钥）、`packaging/generate_dev_keys.py`、`tests/conftest.py` |
| **M1** | M1A Core & SQLite / M1B Mock Game Window | **已完成** | `真实环境测试通过`（DPAPI/Crypto/SQLite）<br>`模拟环境测试通过`（MockGameWindow） | Worker 1A & 1B (`Gemini Neon (High)`) | `tankpilot/core/`（路径隔离、配置、脱敏轮转日志、Ed25519/CSPRNG/HMAC、DPAPI 与时钟回拨状态、`LicenseGate` Fail-Closed、SQLite WAL 10 表迁移与统计导出）；`tankpilot/mock_game/` + `assets/templates/mock/` |
| **M2** | M2A Capture & Tool / M2B Vision & WinRT OCR | **已完成** | `真实环境测试通过`（WinRT OCR/WGC/BitBlt 本地能力）<br>`模拟环境测试通过`（Mock 场景识别）<br>`外部条件阻塞`（真机游戏画面） | Worker 2A & 2B (`Gemini Neon (High)`) | `tankpilot/capture/`（WGC + BitBlt 双栈、UIPI 检测、动态 FPS、dHash 去重）；`tankpilot/capture_tool/`（独立 `TankPilot Capture` GUI）；`tankpilot/vision/`（1080p/1440p/4K 缩放、`Windows.Media.Ocr` `zh-Hans-CN` + OpenCV 数字兜底、高危词拦截、`assets/templates/real/`） |
| **M3** | M3A Task Engine (FSM + 5 Modes + SendInput + Metrics) | **已完成** | `模拟环境测试通过` | Worker 3A (`Gemini Neon (High)`) | `tankpilot/engine/`（FSM、5 种任务模式含 `custom`、组合停止条件 AST、会话内定时启动、VirtualDesk `SendInput` + UIPI 安全暂停、紧急停止、异常恢复与 `psutil` 真实资源采样） |
| **M4** | M4A Cloudflare Workers + D1 Backend / M4B Vue 3 Admin Web | **已完成** | `模拟环境测试通过`（本地 Wrangler D1 & Vitest）<br>`外部条件阻塞`（Cloudflare 线上部署） | Worker 4A & 4B (`Gemini Neon (High)`) | `backend/`（D1 迁移 `0001_init.sql`、PoP + Nonce 防重放、原子核销/重装恢复/换绑/禁用启用、Admin Session + CSRF + TOTP + 敏感日志抑制）；`admin-web/`（Vue 3 + TS 管理控制台及 `admin-web-dist` 构建） |
| **M5** | M5A Client Licensing, Terms Sync & Ed25519 Updater | **已完成** | `真实环境测试通过`（DPAPI 设备密钥与更新换包/回滚）<br>`模拟环境测试通过`（本地 Worker 端到端联调） | Worker 5A (`Gemini Neon (High)`) | `tankpilot/licensing/`（DPAPI 设备密钥、`SignedLicenseGate` 15m 心跳 / 24h 离线宽限、远程条款 Ed25519 验签与回滚防护、独立更新验签 + `update_helper.py` 15s 健康检查与自动回滚） |
| **M6** | M6A UI Shell & EULA -> M6B 8 Business Pages | **已完成** | `模拟环境测试通过` | Worker 6A -> 6B (`Gemini Neon (High)`) | `tankpilot/ui/`（Linear/Raycast 深浅色主题、冷启动强制 `EulaDialog` 滚底+勾选+拒退、主窗口导航与 `--post-update-check`、8 个真实业务页面全量绑定） |
| **M7** | M7A PyInstaller `--onedir` 打包、压测脚本与 Release 交付 | **已完成（便携包）** | `真实环境测试通过`（PyInstaller 便携包、SHA256、签名更新与换包回滚）<br>`外部条件阻塞`（`ISCC.exe` EXE 安装包）<br>`未执行测试`（完整 30m / 8h 长测） | Worker 7A (`Gemini Helium (Medium)` / `Neon`) | `packaging/*.spec`、`TankPilot.iss`、`sign_release.py`、`scripts/`（单测/冒烟/75s 短压测/30m & 8h 长压测/部署脚本）及 `D:\TankPilot\release\` 完整 Alpha 交付包 |

---

## 详细验证证据与命令账本

### 1. M0 环境、密钥与公共公钥清单验证 (`真实环境测试通过`)
- **隔离 Python 3.12.16 与依赖**:
  - 命令：`D:\TankPilot\.venv\Scripts\python.exe -c "import PySide6, cv2, numpy, cryptography, psutil, httpx, pytest, PyInstaller, winrt.runtime, winrt.windows.media.ocr, winrt.windows.graphics.capture, winrt.windows.graphics.directx.direct3d11, winrt.windows.storage.streams, winrt.windows.graphics.imaging; print('ALL IMPORTS OK')"` -> `ALL IMPORTS OK`。
  - WinRT OCR 语言包验证：`OcrEngine.available_recognizer_languages` + `OcrEngine.try_create_from_language(Language('zh-Hans-CN'))` -> `langs: ['zh-Hans-CN'] zh-Hans-CN supported: True`（已解析补充 `winrt-Windows.Globalization`、`winrt-Windows.Graphics`、`winrt-Windows.Graphics.DirectX` 并锁定于 `requirements.lock`）。
- **Dev 密钥隔离与 `assets/public_keys_dev.json` 生成校验**:
  - 命令：`D:\TankPilot\.venv\Scripts\python.exe D:\TankPilot\packaging\generate_dev_keys.py`
  - 结果：私钥与 HMAC/AES 密钥生成于 `.dev_keys/`（`.gitignore` 忽略），并同步输出**仅含公钥**的 `D:\TankPilot\assets\public_keys_dev.json`（仅包含 `env`, `license_public_key_b64`, `update_public_key_b64`, `terms_public_key_b64`，零私钥字段）。
  - 跨运行时验签：Python `cryptography==51.0.1` 与 Node `v24.22.3` WebCrypto `crypto.subtle.importKey('pkcs8', ...)` / `importKey('raw', ...)` 对 `license` / `update` / `terms` 三套 Ed25519 密钥对双向签名验签全部通过。

### 2. Python 全量单元测试 (`模拟环境测试通过` + 本地真实 WinRT/DPAPI/Crypto 能力 `真实环境测试通过`)
- 命令：`D:\TankPilot\.venv\Scripts\python.exe -m pytest D:\TankPilot\tests\unit -q --tb=short`
- 结果：**97 passed in 20s**（单项超时预算 `<= 30s`），覆盖 `test_core_crypto_dpapi.py` (7)、`test_core_db.py`、`test_core_logging_config.py`、`test_mock_game.py`、`test_capture_and_tool.py`、`test_vision_ocr.py` (14)、`test_engine_core.py`、`test_licensing_and_terms.py`、`test_updater.py` (6)、`test_gate2_security_regressions.py`、`test_ui_shell_eula.py`、`test_ui_pages.py`。

### 3. Python 端到端集成测试（Mock 游戏 + 本地 Wrangler D1 + PyInstaller 便携包更新回滚）(`模拟环境测试通过` / 打包换包 `真实环境测试通过`)
- 命令：`D:\TankPilot\.venv\Scripts\python.exe -m pytest D:\TankPilot\tests\integration -q --tb=short`
- 结果：**14 passed in 42s**，覆盖：
  - `tests/integration/test_mock_engine_e2e.py` (9)：Mock 游戏窗口下 5 种任务模式、组合停止条件、紧急停止、断网/窗口丢失处理与 SQLite 统计落库。
  - `tests/integration/test_client_backend_e2e.py` (2)：客户端 DPAPI 身份 + PoP 头对接本地 `wrangler dev --local` D1 完成激活、幂等、重装恢复、换绑/禁用停机、远程条款签名校验与离线宽限边界。
  - `tests/integration/test_packaging_and_update.py` (3)：本地进程真实 `--onedir` 更新包 Ed25519 + SHA-256 校验、防降级拒绝、15s 启动健康检查失败自动回滚并保留用户配置。

### 4. Cloudflare Workers + D1 后端与 Vue 3 管理后台 (`模拟环境测试通过`)
- 后端命令（`D:\TankPilot\backend`）：`npm.cmd run typecheck` & `npm.cmd test`
  - 结果：`tsc --noEmit` 零错误；Vitest **2 files, 12 passed in 13.39s**（`tests/crypto.test.ts` 6 passed + `tests/worker.integration.test.ts` 6 passed，含本地 D1 HTTP 并发抢占 `409 LICENSE_ALREADY_BOUND`、PoP Nonce 重放、Admin TOTP/CSRF 拦截与不可变更新清单验证）。
- 管理后台命令（`D:\TankPilot\admin-web`）：`npm.cmd test`
  - 结果：Vitest **3 files, 12 passed in 1.20s**（`tests/client.test.ts` 5、`tests/auth.store.test.ts` 3、`tests/views.test.ts` 4）；静态构建产物已生成于 `D:\TankPilot\release\admin-web-dist\`。

### 5. 外部条件阻塞项与未执行项（诚实声明）
- **Inno Setup EXE 安装包编译 — `外部条件阻塞`**:
  - 检查命令：`Get-Command ISCC.exe -ErrorAction SilentlyContinue` 返回空（系统未安装 Inno Setup 6 `ISCC.exe`）。
  - 处置：已交付完整免管理员安装脚本 `packaging/TankPilot.iss`（同步至 `D:\TankPilot\release\TankPilot.iss`），并以 PyInstaller `--onedir` 便携测试包（`TankPilot-v0.1.0-alpha.1-portable-win64.zip`、`TankPilotCapture-v0.1.0-alpha.1-portable-win64.zip`）+ `SHA256SUMS.txt` + `update_manifest.json` 交付，严禁冒充正式签名 EXE 安装包；文档已明确标注未商业签名可能触发 Windows Defender SmartScreen。
- **Cloudflare 线上部署 — `外部条件阻塞`**:
  - 缺少线上 `CLOUDFLARE_API_TOKEN` / `CLOUDFLARE_ACCOUNT_ID` 且未获线上部署授权；已交付 `scripts/deploy_backend.ps1`、`scripts/deploy_admin.ps1` 与 `migrations/0001_init.sql`，全部后端与管理后台验证在本地 `wrangler dev --local` + D1 完成。
- **真实《巅峰坦克》客户端画面适配 — `外部条件阻塞`**:
  - 当前环境无真实游戏客户端运行实例，所有视觉模板与任务引擎闭环基于 `assets/templates/mock/` 与 `MockGameWindow`（明确标记 `[MOCK]`）；已交付独立 `TankPilotCapture.exe`、`assets/CAPTURE_CHECKLIST.md` 与 `assets/templates/real/` 热加载目录待真机采集。
- **完整 30 分钟与 8 小时独立长时压测 — `未执行测试`**:
  - 已交付可独立一键运行的 `scripts/stress_30m.ps1` 与 `scripts/stress_8h.ps1`（以及 `scripts/run_smoke.ps1`、`scripts/run_short_stress.ps1`），受对话运行时长限制，完整 30 分钟与 8 小时全过程未在本次会话中实际跑满，标注为 `未执行测试`（待人工按需离线执行并查看输出 CSV 时序指标）。

## 2026-12-24 Codex 接管（以下更新优先于历史记录）
恢复 V3.1，建立本地 Git 和双向单写协议。修复旧 ZIP 公钥缺失、自动绑定助手或最小化窗口、管理员默认密码和冒烟输出解码。短测长压脚本已接入 GPU 状态与 Esc。真实游戏确实在运行，已验证单帧 WGC，未操作游戏。详情见 TEST_REPORT，剩余条件见 TASKS。
ca7e4d3 已重建。最后一轮 111 项通过，唯一失败的归档审计修正后单测通过。服务端与管理端各 12 项通过。保持 Alpha，尚不可声明 V3.1 全部验收。交接点见 git log -1。

主界面已复用 CaptureWindow，桌面单入口。用户指定挂机选择左侧常规模式。已采集真实 MODE_SELECT 原始 PNG 到本机 captures，未加入仓库。仅验证定位和采集，未开始匹配。
已补采大厅。常规模式页与大厅采用独立的 OCR 条件。真实素材只留本机，真实挂机仍待完整场景验证。
2026-12-24 用户手动常规对局。已采大厅→单人→常规→匹配→4K 战斗→失败结算，预览追加阶段识别。战斗尚需手动 WASD、左键。
2026-12-24 交出给 Antigravity。main 功能检查点 8942bdf，交接前工作树干净。采集、构建与测试均已结束，无待回收子任务。共享文档以仓库版本为准。

## 2026-12-25 Antigravity 接管推进
- **模块 1（跨分辨率 2625×1470 ↔ 3840×2160 窗口与采集重绑）**：**已完成**（`真实环境测试通过` Win32 动态尺寸切换与句柄重建重绑 + 本地 44 帧实机 CUSTOM 素材离线回放；`模拟环境测试通过` 视觉/引擎/E2E 回归；`外部条件阻塞` 实机 `dftk_game.exe` 未启动在线实切）。
  - 变更范围：`tankpilot/vision/scaler.py`（纳入 2625×1470 与 175% DPI 实测矩阵）、`tankpilot/capture/window_finder.py`（`rebind_window_target` + 助手窗口/通用宿主防误绑）、`tankpilot/capture/wgc_backend.py`（`ContentSize` 截断/裁剪防护 + 几何变更丢弃过期帧）、`tankpilot/capture/manager.py`（自动句柄重绑 + `rebind_count` + 跨分辨率 dHash 去重豁免）、`tankpilot/capture/process_monitor.py`（同进程重建窗口透明重绑）、`tankpilot/capture_tool/service.py` & `window.py`（跨分辨率首帧不跳过 + 实时分辨率/句柄同步）、`tankpilot/engine/runner.py`（同步重绑句柄至 `InputController`/`CaptureManager`/`ProcessMonitor`）。
  - 验证结果：67/67 passed（详情见 `TEST_REPORT.md`）。保持 `assets/templates/real/` 非就绪状态，未改动 `MODE_SELECT` 消耗手动确认约束。
- **模块 2（实机过渡界面识别、战局 HUD/结算遥测、受保护的实机战斗决策与输入保护）**：**已完成**（`真实环境测试通过` 本机 44 帧实机 CUSTOM 素材互斥回放 + WinRT OCR；`模拟环境测试通过` `RealBattlePolicy` 8 项护栏与 `TaskRunner` 过渡态防误停/暂停释键测试；`外部条件阻塞` 真机胜利结算/取消匹配/日常任务/异常弹窗及实机对局输入尚未执行）。
  - 变更范围：`tankpilot/vision/regular.py`（新增只读 `transition_phase` 识别 `BATTLE_LOADING`/`BATTLE_LOADOUT`/`LOBBY_LOADING`、`read_battle_hud` 速度与血量解析、`read_settlement_rewards` 银币/经验总获得解析，100% 保持原 `match_phase`/`settlement_return` 契约）、`tankpilot/capture_tool/window.py`（`_scene_hint` 追加过渡态只读提示）、`tankpilot/engine/battle_policy.py`（新建 `RealBattlePolicy`，四重门禁：仅 `IN_BATTLE` 二次 HUD 核验 + 前景/非助手/UIPI 窗口校验 + 跨分辨率切换保护 + `w/a/s/d` 白名单短脉冲与防卡死交替转向）、`tankpilot/engine/input_ctrl.py`（新增非中止型 `release_held_inputs`）、`tankpilot/engine/modes.py` & `runner.py`（接通 `RealBattlePolicy`、暂停/停止/切景/重绑立即释键，过渡加载不误触 `unknown_scene_patience`）、`assets/CAPTURE_CHECKLIST.md` & `assets/templates/real/schema_readme.md`（同步实测分辨率矩阵与非就绪验收边界）。
  - 验证结果：`tests/unit/test_regular.py` 29/29 passed（含 44 张本机实机 CUSTOM 素材全量互斥回放）。严格保持 `assets/templates/real/` 为 `placeholder_needs_real_captures` 与 `MODE_SELECT` 消耗手动确认。
- **模块 3（全量回归验证与便携包重建复核）**：**已完成**（`真实环境测试通过` 依赖一致性 + 便携 ZIP 重建/卫生审计/开发签名/换包回滚 + 44 帧实机离线回放；`模拟环境测试通过` 全量单测/后端/管理后台/集成测试/冒烟测试）。
  - 验证汇总：Python **130 unit + 14 integration = 144 passed**、Backend **12 passed** (`tsc --noEmit` 0 错)、Admin-Web **12 passed** (`vue-tsc` + `vite build` 成功)、`scripts/run_smoke.ps1` **PASS (5.42s)**、`uv pip check` **44 packages compatible**；`packaging/build_portable.ps1 -Channel beta` 重建耗时 **103.5s**，输出 `TankPilot-v0.1.0-alpha.1-portable-win64.zip`（SHA-256 `9c77ab33f1a9e5eba31eba9b4a91a5db74aa4bfe16d8ddb3b1d44648c5615b2f`，开发签名，仅供本机测试）。
  - 剩余外部条件阻塞（诚实保留）：① `dftk_game.exe` 未启动（在线跨分辨率实切复核、胜利结算/取消匹配/日常任务/异常弹窗采集、真实对局全链路验收未完成，`assets/templates/real/` 仍保持非就绪）；② `ISCC.exe` 未安装（未产出正式 EXE 安装包）；③ 无 Cloudflare 生产凭证/授权（未线上部署）；④ 30m/8h 长时压测脚本待用户离线执行。
  - 2026-12-25 Antigravity 安全收敛并交出写入锁：功能检查点 `f10464f`、`58d1fe1`，全部测试与构建结束，无残留后台进程；已按 `AGENTS.md` §5 置 `HANDOFF.md` 为 `RELEASED` 并释放 `.git/tankpilot.writer`。
- **模块 4（内部桌面操作 UI 精简与引导式流程重构，2026-12-25 会话 `17c8be8f-e400-4c59-b2cf-76ec41ad641d`）**：**已完成（待用户授权本地提交）**（`模拟环境测试通过` 全量 Python 141 单测 + 14 集成 + Backend 12 + Admin-Web 12 + `run_smoke.ps1` + Gate 2 Review/Challenge 零跳测；`真实环境测试通过` `uv pip check` 与便携包构建/审计/解压健康检查；`外部条件阻塞` 真机 `dftk_game.exe` 多场景实切、`ISCC.exe`、Cloudflare 线上部署；`未执行测试` 30m/8h 长压）。
  - **侧边栏与导航分组 (`tankpilot/ui/main_window.py`)**：将 8+1 扁平导航分组为 3 个高频日常入口（`开始挂机`、`任务配置`、`数据统计`）+ 默认折叠的 `更多与系统` 组（`运行详情`、`实时日志`、`授权管理`、`软件设置`、`关于与更新`、`素材采集`），提供 `more_badge` 激活提示、切换至二级页面自动展开（完整保留 `Ctrl+1..8` 与 `PAGE_SPECS` 标题）以及紧凑单行快捷键页脚与 `?` 帮助按钮。
  - **一屏引导式首页 (`tankpilot/ui/pages/dashboard.py`)**：在 `1080×700` 响应式尺寸内提供三步起飞前就绪栏（授权状态 + 未授权时显示内联 `quick_activate_bar`，含 `EchoMode.Password`、防重入提交锁、仅成功后清空且零密钥泄露；经 `auto_find_game_window()` 一键识别游戏窗口；经 `quick_apply_mode_and_stop()` 同步并持久化快捷模式与停止目标）、主操作 Hero 区、4 项核心业务 KPI 及默认折叠的 `telemetry_section`（`CollapsibleSection`）。
  - **渐进式披露与双向同步 (`widgets/common.py`、`theme.py`、`viewmodels.py`、`pages/*.py`)**：
    - 新增可复用 `CollapsibleSection`、`get_readiness_summary()`（O(1) 过期 HWND 清理，区分硬阻断与 `hwnd == 0` 软提示）、`quick_apply_mode_and_stop()`（运行态护栏、保留 `ALL` 与高级条件、持久化 `active_preset`）、`set_selected_hwnd()` 同步信号（`windows_refreshed` + `state_changed`），以及 `source_mode == "real"` 缺 `manifest.json` 时 `get_template_status()` / `toggle_start_pause()` 的安全降级处理。
    - 精简各业务页：`TasksConfigPage`（4 个折叠区块、`custom` 自动展开、快捷停止目标 ↔ AST 双向同步、`_dirty` 保护）、`RunControlPage`（3 个折叠技术区块）、`LicensePage`（操作优先 + 折叠 `tech_section`）、`SettingsPage`（常用设置前置 + 折叠 `advanced_section` + `_dirty` 保护）、`StatsPage`（`detail_tabs` `QTabWidget`）、`AboutUpdatePage`（折叠 `guidance_section`）、`LogsPage`（通俗中文诊断包导出提示）。
  - **安全红线与门禁完整保留**：零改动 `eula_dialog.py`、`app.py`、`engine/modes.py`、`assets/templates/real/`（仍为 `placeholder_needs_real_captures`），冷启动强制 EULA、Fail-Closed `LicenseGate`、`MODE_SELECT` 消耗 20 手动确认及 `AGENTS.md` §2 全部红线原样保留。
  - **Gate 1 / Gate 2 & 便携包验证汇总**：`uv pip check` (`44 packages compatible`, `0.03s`)、`scripts/run_unit_tests.ps1`（Python **141/141** 含 `test_ui_shell_eula.py` 11/11 与 `test_ui_pages.py` 16/16，Backend `tsc --noEmit` + **12/12**，Admin-Web **12/12** + `vue-tsc && vite build`）、`pytest tests/integration` (**14/14**)、`scripts/run_smoke.ps1` (**1/1 PASS**, `5.40s`)、Gate 2 Review (`PASS`) & Gate 2 Challenge (`PASS`)；`packaging/build_portable.ps1 -Channel beta` 重建成功（`82.99s`，`Dist audit PASSED`，`TankPilot-v0.1.0-alpha.1-portable-win64.zip` SHA-256 `ae6b1835ab02c5e6497308f5b782272f4208e029a7d756cac83898da84f417dc`，开发签名，30 项 `SHA256SUMS.txt`）。
- **模块 5（Cloudflare 生产上线、手机端管理后台、GitHub 首个 Release、大白话 UI 与 `clock_state.dpapi` 故障根治，2026-12-25 ~ 12-26）**：**已完成（Cloudflare 已上线，最新 `ui4` 本地已构建验证，21 项工作区改动待授权提交）**
  - **Cloudflare 生产部署（`真实环境测试通过`）**：`tankpilot-db` 远程 D1 迁移、`tankpilot-backend`（`ENVIRONMENT="prod"`、`REQUIRE_ADMIN_TOTP="0"`、`admin.tike1099.cc.cd/api/*`）与 `tankpilot-admin`（`admin.tike1099.cc.cd/*`，含桌面端升级与手机端底部 Tab/卡片列表/Bottom Sheet 重构）均已上线并通过实机 HTTPS 鉴权验证；独立生产公钥固化至 `assets/public_keys_prod.json`，私钥严格隔离于 `.prod_keys/`。
  - **GitHub 首次公开发布（`真实环境测试通过`）**：检查点 `6f44a91` 推送至公开仓库 `xiong1915/TankPilot`，发布 Release `v0.1.0-alpha.1`（当前线上附件仍为 `ui2` 版本，待授权后可刷新为 `ui4`）。
  - **桌面端大白话改版与核心故障修复（`ui4`，`真实环境测试通过` + `模拟环境测试通过`）**：修复 `dpapi.py` `clock_state.dpapi` 并发写锁 `WinError 5` 误报缓存损坏；修复 `window_finder.py` / `runner.py` / `viewmodels.py` 模拟模式误连真实 `dftk_game.exe` 与打包版 `--mock-game` 启动失败；新增 `app.py` 单实例互斥锁；新增首页醒目红/黄/绿状态与精确报错横幅。全量静默测试 **Python 143/143 + Backend 12/12 + Admin-Web 12/12 + Integration 14/14** 全绿，桌面快捷方式已更新至 `0.1.0-alpha.1-prod-ui4`（主包 SHA-256 `453467ea960ad7c48a04bc972c2a7573d7c6a409ead0e5e4e619c95732039e12`）。
  - **2026-12-26 13:08 Antigravity 交出给 Codex**：已确认无活跃写入进程与子代理，`.git/tankpilot.writer` 未持有，`HANDOFF.md` 已更新为 `RELEASED`。
