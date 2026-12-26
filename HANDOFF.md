# TankPilot 双向交接
ACTIVE Codex/01a2a7c3-234a-7980-9c1a-a4e3548d434b 持有独占锁 .git/tankpilot.writer（2026-12-26 13:10）。基线 main 6f44a91，保留全部 21 个未提交修改。本轮仅核验接管，等待用户指示。
上次交出记录：RELEASED Antigravity（会话 `9c09f737-6dcf-4072-9dc8-af5dd88a9042`，于 `2026-12-26 13:08` 正式停写并交出给 Codex；`.git/tankpilot.writer` 已确认不存在，无运行中的子代理、后台任务、构建或 `TankPilot`/`wrangler` 进程）。

## 当前仓库与未提交工作区状态
- **最新已提交检查点（已推送 `origin/main` = `xiong1915/TankPilot`）**：`6f44a91`（`feat(ui,deploy): simplify desktop & mobile admin UI, wire Cloudflare prod config`）。
- **本机未提交有效改动（共 21 个已修改文件，全部通过全量静默测试；因未获新一轮 `git commit/push` 授权而保留于工作区，严禁丢弃或覆盖）**：
  1. **管理端可选 2FA（已上线 Cloudflare 生产）**：`backend/wrangler.jsonc`、`backend/src/routes/admin.ts`、`admin-web/src/types/api.ts`、`admin-web/src/stores/auth.ts`、`admin-web/src/components/AdminLayout.vue`、`admin-web/src/views/LoginView.vue`（生产环境 `REQUIRE_ADMIN_TOTP="0"`，前端按 `require_totp` 动态跳过 TOTP 引导；原线上管理员已由用户切换，详见 Cloudflare D1 `tankpilot-db`，文档与仓库严禁记录任何明文密码/密钥）。
  2. **客户端大白话改版、醒目报错与核心故障修复（已构建部署至本机桌面 `0.1.0-alpha.1-prod-ui4`）**：
     - `tankpilot/core/dpapi.py`：修复 `clock_state.dpapi` 并发覆写触发 Windows `WinError 5 / Permission denied` 误报 `LICENSE_INVALID: 本地授权缓存损坏` 故障（增加 `_DPAPI_IO_LOCK`、唯一临时文件、8 次共享锁重试与同秒去重写入）。
     - `tankpilot/capture/window_finder.py`、`tankpilot/engine/runner.py`、`tankpilot/ui/viewmodels.py`：新增 `MOCK_TITLE_PATTERNS`/`REAL_TITLE_PATTERNS`/`title_patterns_for_source_mode()` 严格隔离模拟与真实窗口（防止 `mock` 模式误连真实 `dftk_game.exe` 触发未知界面暂停）；修复 `start_task()` 遗漏启动前寻窗拦截问题；修复打包版 `launch_mock_game()`（`TankPilot.exe --mock-game`）与 `launch_capture_tool()`。
     - `tankpilot/ui/app.py`：支持 `--mock-game` 入口，新增 Windows 单实例互斥锁 `Local\TankPilotMainInstanceMutex` 防止双开冲突。
     - `tankpilot/ui/pages/dashboard.py`、`tankpilot/ui/main_window.py`、`tankpilot/ui/theme.py`、`tankpilot/ui/widgets/common.py`：清除首页开发术语，在「一键启动」正上方新增高对比持久状态/报错横幅（完整展示未检出窗口、安全暂停与运行故障的精确原因）。
  3. **新增回归单测与共享文档**：`tests/unit/test_core_crypto_dpapi.py`（8 线程并发 DPAPI 压测）、`tests/unit/test_ui_pages.py`（模拟模式拒连真机 + 暂停/故障横幅展示）、`HANDOFF.md`、`PROGRESS.md`、`TASKS.md`、`TEST_REPORT.md`。

## 已验证的构建与线上环境状态（2026-12-25 ~ 12-26）
- **最新全量静默测试（全部通过，零跳过）**：
  - `scripts/run_unit_tests.ps1`：Python **143/143** passed、Backend **12/12** passed（`tsc --noEmit` 0 错）、Admin-Web **12/12** passed + `vue-tsc && vite build` 通过。
  - 集成测试 **14/14** passed（`test_client_backend_e2e.py` 2/2、`test_mock_engine_e2e.py` 9/9、`test_packaging_and_update.py` 3/3）。
- **最新本机便携发布包（`D:\TankPilot\release\`）与桌面快捷方式**：
  - 桌面快捷方式 `C:\Users\Administrator\Desktop\TankPilot 巅峰坦克助手.lnk` → `C:\Users\Administrator\AppData\Local\Programs\TankPilot-Portable\0.1.0-alpha.1-prod-ui4\TankPilot\TankPilot.exe`（静默离屏核验主程序与 `--mock-game` 均 `ALIVE_OK`、`stderr_len=0`）。
  - `TankPilot-v0.1.0-alpha.1-portable-win64.zip` SHA-256：`453467ea960ad7c48a04bc972c2a7573d7c6a409ead0e5e4e619c95732039e12`。
  - `TankPilotCapture-v0.1.0-alpha.1-portable-win64.zip` SHA-256：`f529cbc0b0a2601b144417c32c69ec11abb7b9731e273c29bfe1a09a29565935`。
  - `update_manifest_github_prod.json`（SHA-256 `e8acf29e375abeddd2be10e882c8f2e28cd59db6a207a1eb82d9cb37e6e1f493`）已通过生产公钥 `assets/public_keys_prod.json` 验签，并与 `SHA256SUMS.txt` 同步。
- **Cloudflare 生产环境（已上线）**：
  - 域名：`https://admin.tike1099.cc.cd`（`tankpilot-admin` 静态资产 Worker + `tankpilot-backend` API Worker + 远程 D1 `tankpilot-db`，`ENVIRONMENT="prod"`、`REQUIRE_ADMIN_TOTP="0"`）。
  - 生产私钥隔离存于本机 `D:\TankPilot\.prod_keys\prod_keys.json`（已 `.gitignore` 且构建脚本严格排除，绝不可入库）。
- **GitHub 仓库与 Release**：`https://github.com/xiong1915/TankPilot`（`main` 当前在 `6f44a91`，Release `v0.1.0-alpha.1` 仍是 `ui2` 旧包，待用户授权后可提交未提交改动并 `--clobber` 刷新 Release 附件）。

## Codex 接管入口与下一步
1. **接管步骤（按 `AGENTS.md` §5）**：先核对 `git status -sb` 与 `git log -1`，确认无活跃写进程后独占创建锁：`New-Item D:\TankPilot\.git\tankpilot.writer -ItemType File -Value 'Codex/<session>'`（禁止 `-Force`），并保留上述 21 个未提交改动（获用户授权后再暂存/提交/推送）。
2. **严守红线**：保持冷启动强制 EULA、`SignedLicenseGate` Fail-Closed、`MODE_SELECT` 消耗 20 手动确认，**严禁提前将 `assets/templates/real/` 设为 `ready`**，严禁提交 `.dev_keys/`、`.prod_keys/`、明文密码或本机截图（`%LOCALAPPDATA%\TankPilot\data\captures\CUSTOM` 44 帧未入库）。
3. **剩余外部阻塞与待推进事项**：
   - ① **真机实测与补采（最高优先，用户已可运行真实 `dftk_game.exe`）**：在线复核 `2625×1470 ↔ 3840×2160` 切换重绑；补采并验证「胜利结算、取消匹配、日常任务、网络/商城/未知异常弹窗」真实画面；受控验证 `RealBattlePolicy` 与真实模式全链路（完成验收前保持 `real` 非就绪）。
   - ② **可选 Git/GitHub 同步**（需用户授权）：将本机 21 个已验证改动提交至 `main` 并刷新 GitHub Release `v0.1.0-alpha.1` 为 `ui4` 便携包。
   - ③ **`ISCC.exe` 正式安装包构建与隔离验证**（`外部条件阻塞`，本机未装 Inno Setup）。
   - ④ **30 分钟 / 8 小时离线长时压测**（`未执行测试`，由用户运行 `scripts/stress_30m.ps1` / `scripts/stress_8h.ps1`）。

上一棒历史记录：RELEASED Antigravity（`6f44a91`、`5a7ef2e`、`58d1fe1`、`f10464f`）；Codex（`8942bdf`、`724160f`）。原 Teamwork 会话 `718611cb-78ab-41fc-97c2-cc8a68d0034e` 与 `d3a3ff60-85a0-4681-b7f7-857e9abbf0a8` 均已结束且禁止并行恢复。
