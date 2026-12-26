# 2026-12-24 独立复核
- 真实环境测试通过。D:\Apps\uv\uv.exe pip check --python .venv\Scripts\python.exe → All installed packages are compatible，44 packages。
- 测试失败。旧包 .venv\Scripts\python.exe -m pytest -q --tb=short → Missing bundled assets/public_keys_dev.json。旧 SHA 校验一致，归档早于 dist 重建。
- 模拟环境测试通过。backend 下 npm.cmd run typecheck、npm.cmd test → 12 passed。admin-web 下 npm.cmd test → 12 passed。
- 模拟环境测试通过。./scripts/run_short_stress.ps1 -DurationSeconds 60 → Battles 69，Errors 0，RSS 增加 26.32 MB，句柄增加 43。不能据此排除长期泄漏。
- 未执行测试。完整长压按 V3.1 第 10 节由用户运行。真机、线上和安装验收见 TASKS。
- 真实环境测试通过。./packaging/build_portable.ps1 -Channel beta 首轮 106.8s，开发签名。重新执行 .venv\Scripts\python.exe -m pytest --tb=short → 111 passed in 59.53s。含模拟场景与真实进程，不能推断全链路真机通过。
- 模拟环境测试通过。./scripts/run_smoke.ps1 → 6.96s，协议拒绝/接受、本地 D1、1 局、SQLite。backend 下 npm.cmd run seed:admin 无密码返回 Missing SEED_ADMIN_PASSWORD，npm.cmd test → 12 passed。
- 模拟环境测试通过。./scripts/stress_30m.ps1 和 ./scripts/stress_8h.ps1 分别带 -DurationSeconds 6 -SampleIntervalSeconds 2，末行均为 4 局 0 错，GPU 不可用。未测人工按 Esc。
- 真实环境测试通过。Get-Process dftk_game 定位巅峰坦克。临时非激活显示，使用 .venv\Scripts\python.exe 标准输入调用 enable_per_monitor_dpi_awareness()、inspect_window、CaptureManager(backend_mode="wgc",reject_pure_color=True).attach(hwnd) 与 capture_frame()，输出 2625×1470，DPI 168，wgc，(1470,2625,3)，标准差 50.93。恢复最小化状态 1。无图像留存，无游戏输入。仅证明单帧捕获。
- 真实环境测试通过。新增最小化及助手窗口排除用例先失败后修复，.venv\Scripts\python.exe -m pytest tests/unit/test_capture_and_tool.py --tb=line → 10 passed in 1.90s。
- 外部条件阻塞。./packaging/build_installer.ps1 → Inno Setup (ISCC.exe) 未安装。未安装、升级或卸载正式安装版。线上无部署授权，真实多场景素材未齐。
- 真实环境测试通过。最终 ./packaging/build_portable.ps1 -Channel beta → Build completed in 98.4s，开发签名，30 项摘要。主客户端和采集器从 ZIP 解压并离屏启动，验证进程存活及升级健康标志、回滚和便携目录移除后数据保留，未人工操作正式安装版。
- 测试失败。.venv\Scripts\python.exe -m pytest --tb=short → 1 failed, 111 passed in 58.99s。新增检查将 certifi/cacert.pem 公共 CA 证书误判为敏感文件。
- 真实环境测试通过。改为仅允许随程序分发、与当前 certifi 根证书文件逐字节一致且不含 PRIVATE KEY 的对应证书。.venv\Scripts\python.exe -m pytest tests/integration/test_packaging_and_update.py -k hygiene --tb=short → 1 passed, 2 deselected in 0.29s。其余 111 项前次通过，未宣称同轮全绿。

2026-12-24 实机 WGC 2625×1470。主窗口离屏点击素材采集，定位巅峰坦克，预览识别左卡，PNG 回读尺寸正确，关闭主窗口后预览停止。第一次元数据误标 mock，修复后复测 real / MODE_SELECT。原帧及其 1920×1075 缩放各通过定位、替换为天梯或训练、遮挡左卡或按钮的四项拒识。未验证第二台设备，未发送游戏输入。
大厅实测纠正聊天区域误判，右下角常规战斗和进入同时出现才确认。两张本机 PNG 与各自 1920 宽缩放回放互斥识别通过。模板裁片在本机 captures/anchors_2625x1470，未启用。打包测试以外 113 项通过，补充大厅判定后定向 10 项通过。
最终便携版构建 101 秒，使用开发签名。tests/integration/test_packaging_and_update.py 三项通过。桌面主快捷方式已核对，程序启动到用户协议页。
2026-12-24 单人常规一局，用户操作，临时采集已结束。真实 CUSTOM 本地 44 帧及各自 1920×1080 缩放回放 match_phase 和 settlement_return 断言通过。每组匹配 5、战斗 15、失败结算 3、其余 21 不触发上述判定。原战斗 3840×2160、匹配和结算 2625×1470。属于同局调试样本，不能外推至胜利或其他设备。定向 test_regular、test_mock_engine_e2e、test_capture_and_tool 共 39 项通过。未发送实战输入。
单人常规版便携构建 105.1 秒，开发签名，打包与更新测试 3 项通过。校验主包 SHA256 后解压到 0.1.0-alpha.1-solo，已回读唯一桌面快捷方式。旧实例未强制关闭，新 GUI 尚未重启验收。
2026-12-24 19:59 交接复核：源码、测试及打包目录相对 8942bdf 无差异。核实本机 CUSTOM 对局时间段内有 44 张 PNG，观察到 solo 便携版主窗口标题。未复测交互或重跑测试，沿用上条 39+3 项结果。未验证完整自动对局。

# 2026-12-25 Antigravity 接管测试记录
- 真实环境测试通过（Win32 真实窗口缩放/重绑与本机 44 帧 CUSTOM 离线回放）+ 模拟环境测试通过（Mock 引擎/视觉/OCR 回归）。命令：`D:\TankPilot\.venv\Scripts\python.exe -m pytest D:\TankPilot\tests\unit\test_capture_and_tool.py D:\TankPilot\tests\unit\test_vision_ocr.py D:\TankPilot\tests\unit\test_regular.py D:\TankPilot\tests\unit\test_engine_core.py D:\TankPilot\tests\integration\test_mock_engine_e2e.py -v` → `67 passed in 29.53s`。
  - 新增真实 Win32 测试覆盖：`320×180 → 640×360 → 320×180` 实窗动态缩放（`SetWindowPos`）+ 跨分辨率 dHash 不丢帧；销毁旧 HWND 并重建同 PID+同标题窗口后 `rebind_window_target`、`ProcessMonitor`、`CaptureManager`（`rebind_count=1`）与 `CaptureWindow` 分辨率标签实时同步；本机 `%LOCALAPPDATA%\TankPilot\data\captures\CUSTOM` 44 张实机 PNG 全量通过 `ResolutionScaler(source_mode="real")` 且确认存在 `2625×1470 → 3840×2160` 与 `3840×2160 → 2625×1470` 切换边界。
  - 外部条件阻塞：当前本机未运行 `dftk_game.exe`，真机实切在线复核与完整自动对局尚未执行。
- 真实环境测试通过（本机 44 帧 CUSTOM 实机素材 WinRT OCR 互斥回放）+ 模拟环境测试通过（`RealBattlePolicy` 四重门禁与 `TaskRunner` 过渡态防误停/暂停释键）。命令：`D:\TankPilot\.venv\Scripts\python.exe -m pytest D:\TankPilot\tests\unit\test_regular.py -v` → `29 passed in 5.26s`。
  - 44 张本机实机 CUSTOM 素材精确互斥分类：`MATCHMAKING=5`、`IN_BATTLE=15`、`SETTLEMENT=3`、`BATTLE_LOADING=1`、`BATTLE_LOADOUT=1`、`LOBBY_LOADING=1`，0 歧义；战斗 HUD 速度识别命中 `>=12/15`（精确隔离左侧 `ZTZ-99A2` 车型字符）、血量识别命中 `>=7/15`，3 帧结算页银币 `13017` / 经验 `0` 全命中 `3/3`。
  - 护栏实测覆盖：未激活 `LicenseCheckError` 拦截、仅 `w/a/s/d` 短脉冲且零鼠标盲点、冷却节流、连续低速交替转向 `a`/`d`、失焦拦截、助手窗口拦截、UIPI 报错、分辨率切换过渡帧保护、非战斗场景拒发、暂停与加载过渡帧自动释键。
  - 外部条件阻塞：未向真实运行中的 `dftk_game.exe` 发送战斗输入；胜利结算、取消匹配、日常任务与异常弹窗仍待真机采集。
- 真实环境测试通过（依赖核验 + 便携包重建/卫生审计/开发签名/换包回滚）+ 模拟环境测试通过（全量 Python 单测、后端、管理后台、集成与冒烟）。执行命令与结果：
  - `D:\Apps\uv\uv.exe pip check --python D:\TankPilot\.venv\Scripts\python.exe` → `All installed packages are compatible`（44 packages）。
  - `pwsh -NoProfile -NonInteractive -ExecutionPolicy Bypass -File D:\TankPilot\scripts\run_unit_tests.ps1` → Python `130 passed in 29.59s`；Backend `tsc --noEmit` + Vitest `12 passed in 13.92s`；Admin-Web Vitest `12 passed in 1.84s` + `vue-tsc && vite build` 成功（总计 `55.92s`）。
  - `pwsh -NoProfile -NonInteractive -ExecutionPolicy Bypass -File D:\TankPilot\scripts\run_smoke.ps1` → `[SMOKE PASS] ... verified in 5.05s`（总耗时 `5.42s`）。
  - `pwsh -NoProfile -NonInteractive -ExecutionPolicy Bypass -File D:\TankPilot\packaging\build_portable.ps1 -Channel beta` → `Dist audit PASSED`、`Build completed in 103.5s`、`TankPilot-v0.1.0-alpha.1-portable-win64.zip` SHA-256 `9c77ab33f1a9e5eba31eba9b4a91a5db74aa4bfe16d8ddb3b1d44648c5615b2f`（开发签名，30 entries `SHA256SUMS.txt`）。
  - `D:\TankPilot\.venv\Scripts\python.exe -m pytest D:\TankPilot\tests\integration -v` → `14 passed in 40.88s`（含 `test_client_backend_e2e.py` 2、`test_mock_engine_e2e.py` 9、`test_packaging_and_update.py` 3）。
  - 外部条件阻塞：`ISCC.exe` 未安装（无正式 EXE 安装包）；Cloudflare 无生产凭证/部署授权；`dftk_game.exe` 未运行（未执行真机在线分辨率切换与完整实机自动对局）。
  - 未执行测试：完整 30 分钟与 8 小时离线长时压测脚本（`scripts/stress_30m.ps1` / `scripts/stress_8h.ps1`）留待用户手动执行。

## 2026-12-25 UI 精简与流程重构 Gate 1 / Gate 2 及便携包重建验证
- 真实环境测试通过（依赖一致性检查 + 便携包重建/卫生审计/开发签名/解压健康检查）。
  - `D:\Apps\uv\uv.exe pip check --python D:\TankPilot\.venv\Scripts\python.exe` → `All installed packages are compatible`（44 packages，exit `0`，`0.03s`）。
  - `pwsh -NoProfile -NonInteractive -ExecutionPolicy Bypass -File D:\TankPilot\packaging\build_portable.ps1 -Channel beta` → exit `0`（`82.99s`），`Dist audit PASSED`，主包 `TankPilot-v0.1.0-alpha.1-portable-win64.zip` SHA-256 `ae6b1835ab02c5e6497308f5b782272f4208e029a7d756cac83898da84f417dc`（`SHA256SUMS.txt` 共 `30` 项，开发签名，仅供本机测试；含离屏便携 EXE/ZIP 解压启动健康核验）。
- 模拟环境测试通过（全量单测、集成测试、后端/管理后台、冒烟测试及 Gate 2 独立审查与对抗挑战）。
  - `pwsh -NoProfile -NonInteractive -ExecutionPolicy Bypass -File D:\TankPilot\scripts\run_unit_tests.ps1` → exit `0`（`51.06s`）：Python **141/141** passed（`33.78s`，含 `tests/unit/test_ui_shell_eula.py` **11/11** 与 `tests/unit/test_ui_pages.py` **16/16**）、Backend `tsc --noEmit` + Vitest **12/12** passed（`9.63s`）、Admin-Web Vitest **12/12** passed（`1.10s`）+ `vue-tsc && vite build`（`637ms`）。
  - `D:\TankPilot\.venv\Scripts\python.exe -m pytest D:\TankPilot\tests\integration -v --tb=short` → **14/14** passed（`39.30s`）。
  - `pwsh -NoProfile -NonInteractive -ExecutionPolicy Bypass -File D:\TankPilot\scripts\run_smoke.ps1` → **1/1 PASS**（`5.40s`）。
  - Gate 2 独立审查与对抗性挑战：`GATE 2 REVIEW: PASS` & `GATE 2 CHALLENGE: PASS`（零跳测；离屏 Qt + `1080×700` 几何布局 + 便携 EXE/ZIP 解压健康检查均通过；确认 `eula_dialog.py`、`app.py`、`engine/modes.py`、`assets/templates/real/` 与红线规则零破坏）。
- 外部条件阻塞（诚实保留）：① `dftk_game.exe` 真实客户端多场景采集与在线验证；② `ISCC.exe` 正式 EXE 安装包构建；③ Cloudflare 生产部署授权与凭证。
- 未执行测试（诚实保留）：完整 30 分钟与 8 小时离线长时压测脚本（`scripts/stress_30m.ps1` / `scripts/stress_8h.ps1`）。

## 2026-12-25 Cloudflare 生产部署、手机端后台与桌面端视觉优化验证
- 真实环境测试通过（Cloudflare 生产线上实测 + 便携构建与离屏视觉/启动核验）：
  - Cloudflare 生产部署：`tankpilot-db` 远程 D1 迁移通过；`tankpilot-backend`（`ENVIRONMENT=prod`，`admin.tike1099.cc.cd/api/*`）与 `tankpilot-admin`（`admin.tike1099.cc.cd/*`，含桌面端与移动端重构）均上线；实测 `GET https://admin.tike1099.cc.cd/` → HTTP `200`（含 `viewport-fit=cover`）、`GET https://admin.tike1099.cc.cd/api/v1/health` → HTTP `200`、`POST /api/v1/admin/auth/login` 负向密码校验 → HTTP `401`。
  - 桌面端离屏视觉与启动校验：`QT_QPA_PLATFORM=offscreen` 渲染 5 核心页面核实零白底漏出与零横向溢出；`build_portable.ps1 -Channel beta` 通过（`Dist audit PASSED`，`TankPilot-v0.1.0-alpha.1-portable-win64.zip` SHA-256 `94cf7d1eb5220774933d742d347c8fa26b241f1163ffb6e90f0322da66576c0f`）；部署至桌面 `0.1.0-alpha.1-prod-ui2\TankPilot\TankPilot.exe` 离屏 2.5s 存活无错。
- 模拟环境测试通过（全量单测与集成测试）：
  - `scripts\run_unit_tests.ps1` → exit `0`（`53.69s`）：Python **141/141** passed、Backend **12/12** passed、Admin-Web **12/12** passed + `vue-tsc && vite build` 成功。
  - `pytest tests\integration -v` → **14/14** passed（`39.74s`）。
- 外部条件阻塞（诚实保留）：① `dftk_game.exe` 真机多场景采集与在线复核；② `ISCC.exe` 正式 EXE 安装包构建。
- 未执行测试（诚实保留）：30 分钟与 8 小时离线长时压测脚本（`scripts/stress_30m.ps1` / `scripts/stress_8h.ps1`）。

## 2026-12-25 客户端大白话改版、未检出窗口报错横幅与打包版 `--mock-game` 修复验证
- 真实环境测试通过（Cloudflare 线上 2FA 开关验证 + 离屏截图复核 + 便携包重建/卫生审计/生产清单验签/双模式离屏启动）：
  - Cloudflare 生产后端/前端更新 `REQUIRE_ADMIN_TOTP="0"` 并部署，线上实测免 2FA 登录 `POST /api/v1/admin/auth/login` → HTTP `200`、`GET /api/v1/admin/overview` → HTTP `200`、旧账号 → HTTP `401` 并注销测试会话。
  - `QT_QPA_PLATFORM=offscreen` 离屏截图核验 `ui_audit_v3/01_dashboard_clean.png` 与 `02_dashboard_no_window_error.png`：清晰大白话界面 + 未检测到游戏窗口时醒目红色横幅与卡片报错状态。
  - `packaging\build_portable.ps1 -Channel beta` → exit `0`（`Dist audit PASSED`，主包 `TankPilot-v0.1.0-alpha.1-portable-win64.zip` SHA-256 `f3f32adafe6991e05bda7b3a789604231050760d4d554fc9c5c3de493fad2e6b`，采集器 `TankPilotCapture-v0.1.0-alpha.1-portable-win64.zip` SHA-256 `b87ac4069ec92a37635d63307f415079fda3ca887aedf5d6cc85ca1ea972f5bc`）；离线生产私钥重签 `update_manifest_github_prod.json` 并通过 `assets/public_keys_prod.json` Ed25519 验签。
  - 桌面快捷方式更新至 `0.1.0-alpha.1-prod-ui3\TankPilot\TankPilot.exe`，静默离屏双启动核验：`TankPilot.exe` → `ALIVE_OK (stderr_len=0)`，`TankPilot.exe --mock-game` → `ALIVE_OK (stderr_len=0)`。
- 模拟环境测试通过（全量静默单测与集成测试）：
  - `scripts\run_unit_tests.ps1` → exit `0`（`56.06s`）：Python **141/141** passed（`31.72s`）、Backend **12/12** passed（`13.17s`）、Admin-Web **12/12** passed（`1.29s`）+ `vue-tsc && vite build`（`736ms`）。
  - `pytest tests\integration -v` → **14/14** passed（`36.67s`）。
- 外部条件阻塞（诚实保留）：① `dftk_game.exe` 真实客户端剩余场景采集（胜利结算/取消匹配/日常任务/异常弹窗）与实机全链路验证；② `ISCC.exe` 正式 EXE 安装包构建。
- 未执行测试（诚实保留）：30 分钟与 8 小时离线长时压测脚本（`scripts/stress_30m.ps1` / `scripts/stress_8h.ps1`）。

## 2026-12-25 `clock_state.dpapi` 并发写锁故障修复、模拟/真实窗口严格隔离与单实例保护验证 (`ui4`)
- 真实环境测试通过（便携包重建/卫生审计/生产清单验签/双模式离屏启动）：
  - `packaging\build_portable.ps1 -Channel beta` → exit `0`（`Dist audit PASSED`，主包 `TankPilot-v0.1.0-alpha.1-portable-win64.zip` SHA-256 `453467ea960ad7c48a04bc972c2a7573d7c6a409ead0e5e4e619c95732039e12`，采集器 `TankPilotCapture-v0.1.0-alpha.1-portable-win64.zip` SHA-256 `f529cbc0b0a2601b144417c32c69ec11abb7b9731e273c29bfe1a09a29565935`）；同步更新 `SHA256SUMS.txt` 并完成 `update_manifest_github_prod.json` Ed25519 生产公钥验签。
  - 桌面快捷方式更新至 `0.1.0-alpha.1-prod-ui4\TankPilot\TankPilot.exe`，静默离屏双启动核验：`TankPilot.exe` 与 `TankPilot.exe --mock-game` 均稳定存活且零 stderr。
- 模拟环境测试通过（全量静默单测与集成测试，含新增并发 DPAPI 与模拟模式拒连真机回归测试）：
  - `scripts\run_unit_tests.ps1` → exit `0`（`46.75s`）：Python **143/143** passed（`28.98s`）、Backend **12/12** passed（`8.10s`）、Admin-Web **12/12** passed（`1.13s`）+ `vue-tsc && vite build`（`637ms`）。
  - 集成测试 `test_client_backend_e2e.py` (2/2)、`test_mock_engine_e2e.py` (9/9) 与同步校验清单后的 `test_packaging_and_update.py` (3/3) 全部通过（合计 **14/14**）。
- 外部条件阻塞（诚实保留）：① `dftk_game.exe` 真实客户端剩余场景采集（胜利结算/取消匹配/日常任务/异常弹窗）与实机全链路验证；② `ISCC.exe` 正式 EXE 安装包构建。
- 未执行测试（诚实保留）：30 分钟与 8 小时离线长时压测脚本（`scripts/stress_30m.ps1` / `scripts/stress_8h.ps1`）。
