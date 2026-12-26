# 待验收工作
- M5/M6 已重建并验证便携 ZIP。下一步在真机多场景素材齐备后复验，不能沿用 Mock 结论。
- M5 在具备 ISCC 的环境编译，隔离验证安装、冷启动、授权、保留配置升级、卸载。新机由用户验证。
- M7 取得真实游戏画面后按 assets/CAPTURE_CHECKLIST.md 采集，逐状态验证模板、窗口、DPI、分辨率、输入及异常暂停。不得将 Mock 结果计入真机验收。
- 用户手动运行 30 分钟与 8 小时脚本，核查 CSV。生产环境须另行授权、配置 D1、密钥、域名和 Cloudflare 后再部署与验收。

M7 已采单人常规、匹配、战斗和失败结算。继续验证胜利、取消匹配、任务和异常弹窗。补齐真实模板、战斗决策与输入保护，保持资源消耗手动确认，完成验收前不得开启 real 就绪。
- [已完成-离线+Win32实测] 2625×1470 → 3840×2160 → 2625×1470 窗口与采集重绑（含 WGC ContentSize 缩放保护、跨分辨率 dHash 去重豁免、ProcessMonitor/CaptureManager/TaskRunner 自动重绑及 44 帧 CUSTOM 离线回放；待 `dftk_game.exe` 运行时做在线切换复核）。
- [已完成-离线+护栏单测] 真实过渡界面识别（`BATTLE_LOADING`/`BATTLE_LOADOUT`/`LOBBY_LOADING`）、战斗 HUD/结算数值只读解析与受保护的实机战斗防挂机策略 `RealBattlePolicy`（四重门禁、仅 `w/a/s/d` 白名单短脉冲、切景/失焦/暂停/重绑立即释键；仍严守 `MODE_SELECT` 消耗手动确认与 `real` 模板非就绪约束）。
- [已完成-全量回归与重建] Python 144 项（130 单测 + 14 集成）、Backend 12 项、Admin-Web 12 项与 `run_smoke.ps1` 全绿；`packaging/build_portable.ps1 -Channel beta` 重建便携包及 `SHA256SUMS.txt` 并通过 `test_packaging_and_update.py` 3/3 验收。
- [已完成-UI精简与Gate2验收] 2026-12-25 内部桌面操作 UI 精简与一屏引导式流程重构完成（侧边栏 3 日常入口 + 默认折叠 `更多与系统`、`1080×700` 三步起飞前就绪栏 + 内联安全快速激活 + 自动寻窗 + 模式/停止目标双向同步、7 页渐进式折叠区块；零改动 `eula_dialog.py`/`app.py`/`engine/modes.py`/`assets/templates/real/`）；Python 141 单测 + 14 集成 + Backend 12 + Admin-Web 12 + `run_smoke.ps1` + Gate 2 Review/Challenge 全通过，便携包重建成功（SHA-256 `ae6b1835ab02c5e6497308f5b782272f4208e029a7d756cac83898da84f417dc`）。待用户授权本地暂存/提交并按需执行 `RELEASED` 交接。
- [已完成-生产部署与首版GitHub发布] Cloudflare 生产环境 `https://admin.tike1099.cc.cd` 已上线（D1 `tankpilot-db` + `tankpilot-backend` + 桌面/移动端 `tankpilot-admin`，独立 `.prod_keys/` 密钥隔离，支持 `REQUIRE_ADMIN_TOTP="0"` 开关）；检查点 `6f44a91` 已推送 `xiong1915/TankPilot` 并发布 `v0.1.0-alpha.1`。
- [已完成-故障根治与ui4本机交付] 2026-12-25 修复 `clock_state.dpapi` 并发写锁 `WinError 5` 故障、严格隔离模拟/真实窗口、新增单实例互斥锁与首页醒目红/黄报错横幅、修复打包版 `--mock-game`；全量静默测试（Python 143/143 + Backend 12/12 + Admin-Web 12/12 + Integration 14/14）全绿，本机桌面已更新至 `0.1.0-alpha.1-prod-ui4`（主包 SHA-256 `453467ea960ad7c48a04bc972c2a7573d7c6a409ead0e5e4e619c95732039e12`）。本机 21 个改动文件保留在工作区，待用户授权后统一提交并刷新 GitHub Release。
- [外部条件阻塞-待真机运行] 下一步需在真实 `dftk_game.exe` 运行时：① 实机复核 `2625×1470 → 3840×2160 → 2625×1470` 在线窗口切换与 `CaptureManager`/`ProcessMonitor` 重绑；② 补采并验证「胜利结算、取消匹配、日常任务、网络/商城/未知异常弹窗」原始截图并补齐真实模板；③ 受控复核 `RealBattlePolicy` 在线表现与紧急停止；以上完成前严禁开启 `assets/templates/real/` 就绪状态。
- [外部条件阻塞/未执行-待外部就绪] ① `ISCC.exe` 安装包构建与安装/升级/卸载隔离验证（`外部条件阻塞`）；② 完整 30 分钟与 8 小时离线长时压测脚本执行及 CSV 核查（`未执行测试`）。
