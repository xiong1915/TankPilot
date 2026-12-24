# TankPilot（巅峰坦克助手）工程规格与接口契约 (`SPEC.md`)

> **项目根目录**: `D:\TankPilot`（发布目录 `D:\TankPilot\release`）
> **状态**: Greenfield（规格冻结文档；M0–M7 实施基线，已合入 Spec Review 修订）
> **环境基线**: Windows 11 x64；`uv` (`D:\Apps\uv\uv.exe`) + `cpython-3.12.16` -> `D:\TankPilot\.venv`；`node` `v24.22.3` + `npm.cmd` `11.19.1`（`npm.ps1` 受 ExecutionPolicy 限制，所有脚本与文档统一使用 `npm.cmd` / `npx.cmd`）；`Windows.Media.Ocr` (`zh-Hans-CN`) 可用；`ISCC.exe`（Inno Setup）未安装；无 Cloudflare API Token / Account ID。

---

## 1. 不可协商约束与技术红线（源自 `ORIGINAL_REQUEST.md`）

1. **目录与环境隔离**:
   - 所有文件集中于 `D:\TankPilot`（发布产物汇总至 `D:\TankPilot\release`），严禁修改无关项目。
   - Python `cpython-3.12.16` 与全部依赖必须隔离在 `D:\TankPilot\.venv`（通过 `D:\Apps\uv\uv.exe` 管理），严禁污染系统全局 Python。
   - PyWinRT 模块化依赖必须在 M0 `pyproject.toml` / `requirements.lock` 中锁定：`winrt-runtime`、`winrt-Windows.Media.Ocr`、`winrt-Windows.Graphics.Capture`、`winrt-Windows.Graphics.DirectX.Direct3D11`、`winrt-Windows.Storage.Streams`。
2. **禁止引入的初期依赖**:
   - 初期严禁引入 `YOLO`、`ONNX Runtime`、`TensorRT`、`CUDA Toolkit`、`Torch`、大型深度学习框架或任何外部/本地 LLM（零 API Key、零 Token 消耗）。
   - 兼容普通 Windows 11 x64 游戏电脑，不强制 NVIDIA GPU。仅授权验证、协议拉取与软件更新允许联网。
3. **安全、合规与安装红线**:
   - **严禁**: 游戏内存读写/修改、DLL/驱动/内核级注入、反作弊绕过、网络协议截获/篡改、未授权访问游戏服务器、采集游戏账密、自动执行付费/充值/购买等不可逆操作。
   - **严禁**: 隐藏运行行为、未授权上传画面或隐私数据、开机自启（Task Scheduler / Run 注册表 / 隐藏服务）、静默捆绑、广告、无法退出的后台常驻、修改浏览器/代理/DNS/网络配置、修改 Windows Defender 或添加排除项、禁用系统安全功能、安装未授权服务/驱动、擅自重启电脑。
   - 仅支持软件主动运行期间的会话内定时启动；优先免管理员权限安装；用户数据存于 `%APPDATA%\TankPilot` / `%LOCALAPPDATA%\TankPilot`（测试模式支持环境变量覆盖隔离目录）。
4. **环境缺失诚实处理**:
   - `ISCC.exe` 缺失：完整生成 `packaging/TankPilot.iss` 脚本并执行 `PyInstaller --onedir` 打包，交付明确标注为便携测试包的目录与 `.zip`（严禁冒充已签名 EXE 安装包）。
   - 无 Cloudflare Token / Account ID：使用 `wrangler dev --local` + 本地 D1 完成全套开发、集成测试与部署脚本/文档编写，严禁部署线上资源。
   - 无真实游戏截图：`assets/templates/mock` 与 `assets/templates/real` 严格分离并明确标注 `MOCK` vs `REAL`，未实测的分辨率/独占全屏模式标为 `未支持/未测`。
5. **诚实标注原则**:
   - 所有测试结论必须附实际命令与输出，严格使用五类标签之一：`真实环境测试通过` / `模拟环境测试通过` / `测试失败` / `未执行测试` / `外部条件阻塞`。

---

## 2. 开源定向调研（硬上限 ≤ 12 个核心源码文件）

### 2.1 已检视核心源码清单（总计 12/12 个文件，调研已终止）

| # | 仓库 | Commit SHA (Branch) | 检视文件精确路径 | 提取的核心模式与结论 |
|---|---|---|---|---|
| 1 | `ok-oldking/ok-script` | `2224f97cd66134aaa99eaefe769b93277ad9779c` (`master`) | `ok/capture/windows/python_wgc.py` | **采纳**: `Direct3D11CaptureFramePool.CreateFreeThreaded` + `FrameArrived` 事件驱动单帧请求 (`request/wait/cancel`) + `ContentSize` 变化重建帧池 + `RLock` 防关闭竞态 + BGRA->BGR 连续内存复制。<br>**拒绝**: 自研 `ok.rotypes` COM 绑定在复杂 WinRT 版本上的维护成本，优先评估轻量 `winrt` 或最小化 `ctypes` D3D11/WGC 封装。 |
| 2 | `ok-oldking/ok-script` | `2224f97cd66134aaa99eaefe769b93277ad9779c` (`master`) | `ok/device/capture_methods/windows_graphics.py` | **采纳**: `WGC_NO_BORDER_MIN_BUILD` 版本判断无边框捕获；`connected()` 自愈重启逻辑与 `_gpu_retry_at` 退避冷却；`_frame_cancel_generation` 代际防陈旧帧。<br>**拒绝**: 隐式依赖闭源 `_native` C++ 扩展（TankPilot 保持纯 Python+OpenCV+Win32/WinRT 可审计交付）。 |
| 3 | `ok-oldking/ok-script` | `2224f97cd66134aaa99eaefe769b93277ad9779c` (`master`) | `ok/device/capture_methods/bitblt.py` | **采纳**: `BitBltCaptureMethod` 作为 WGC 不可用时的标准回退；`close()` 显式加锁释放 GDI DC/Bitmap 防止退出期访问违例；`test_is_not_pure_color()` 黑屏/纯色异常检测。<br>**拒绝**: 依赖桌面前景截屏的 `ForegroundBitBlt` 作为主路径（易被遮挡）。 |
| 4 | `ok-oldking/ok-script` | `2224f97cd66134aaa99eaefe769b93277ad9779c` (`master`) | `ok/device/capture_methods/hwnd_window.py` | **采纳**: 独立窗口追踪状态（`hwnd`, `client_width/height`, `real_x/y_offset`, `scaling`, `exists`, `is_foreground`）与 `stop_event` 优雅退出。<br>**拒绝**: 自动强行 `--resize` 游戏窗口与后台自动静音 Hook（TankPilot 不强改游戏窗口样式，以适配与安全暂停为主）。 |
| 5 | `ok-oldking/ok-script` | `2224f97cd66134aaa99eaefe769b93277ad9779c` (`master`) | `ok/feature/FeatureSet.py` | **采纳**: `cv2.matchTemplate` (`TM_CCOEFF_NORMED`) + Mask 支持 + ROI 边界裁剪 + 高分辨率下采样 (`frame_height >= 1.5 * target_height` 时 `cv2.INTER_AREA` 缩放到参考基准高度后映射回原坐标 `scale_box`)。<br>**拒绝**: 依赖 COCO JSON 标注管线绑定深度学习目标检测。 |
| 6 | `ok-oldking/ok-script` | `2224f97cd66134aaa99eaefe769b93277ad9779c` (`master`) | `ok/task/TaskExecutor.py` | **采纳**: 独立执行线程 + 保留最近帧 `_last_frame` 用于故障自动截屏 (`error/error_<Task>_<Error>.png`) + `ExecutorJob` 单次互斥作业与取消标志。<br>**拒绝**: 与全局 `ok` 单例强耦合的注册模型及 CUDA 12 环境探测逻辑。 |
| 7 | `ok-oldking/ok-script` | `2224f97cd66134aaa99eaefe769b93277ad9779c` (`master`) | `ok/task/task.py` | **采纳**: 按键白名单校验 `VALID_NAMED_KEYS` + 标准化屏幕相对区域 `SCREEN_REGIONS` + `exit_is_set()` 协作式中断检查。<br>**拒绝**: 动态修改全局剪贴板与扩展插件动态代码执行通道。 |
| 8 | `ok-oldking/ok-wuthering-waves` | `5f5d58f31bf7d23aaf177919d0eb76dcf4aa87bf` (`master`) | `config.py` | **采纳**: 按键与任务配置分层 (`ConfigOption`) 与安全路径查找降级链。<br>**拒绝**: 扫描 Windows `UserAssist` ROT13 注册表追踪用户游戏启动历史（隐私最小化原则）。 |
| 9 | `ok-oldking/ok-wuthering-waves` | `5f5d58f31bf7d23aaf177919d0eb76dcf4aa87bf` (`master`) | `src/task/BaseWWTask.py` | **采纳**: 统一异常/弹窗/断线正则检测与稳定等待时间常量 (`LOGIN_CLICK_SETTLE_TIME`)；交互按钮悬停变形导致匹配分数下降的规避思路（优先锚定静态非悬停参照物）。<br>**拒绝**: 特定动作游戏战斗连招与自动登录逻辑。 |
| 10 | `ok-oldking/ok-wuthering-waves` | `5f5d58f31bf7d23aaf177919d0eb76dcf4aa87bf` (`master`) | `src/task/DailyTask.py` | **采纳**: 明确任务前置条件检查 + 禁止误点高风险按钮的关键词护栏 (`GIFT_RESTRICTIONS`: 购买/消耗/充值/兑换)。<br>**拒绝**: 自动兑换码消费类耦合流程。 |
| 11 | `LmeSzinc/AzurLaneAutoScript` | `d6b0e87e0ae7783231e77919d0eb76dcf4aa87bf` (`master`) | `module/base/template.py` | **采纳**: 模板资源懒加载与可释放缓存 (`image`, `image_binary` Otsu 二值化, `image_luma` 亮度通道) + 多通道预处理抽象。<br>**拒绝**: 针对手游模拟器 GIF 多帧动画的专用逻辑。 |
| 12 | `LmeSzinc/AzurLaneAutoScript` | `d6b0e87e0ae7783231e77919d0eb76dcf4aa87bf` (`master`) | `module/base/timer.py` | **采纳**: 双重计时器 `Timer(limit, count)`（同时约束时间上限与最小帧检查次数，防止慢设备仅凭单帧超时误判）。<br>**拒绝**: 依赖阻塞 `sleep` 的轮询模式。 |

---

### 2.2 `ARCHITECTURE.md` 选型结论定稿（可直接原文置入，严格 ≤ 1500 字）

```markdown
## 开源定向调研与技术选型结论

为确保 TankPilot 在普通 Windows 11 x64 电脑上低开销、零深度学习重依赖稳定运行，项目对 `ok-oldking/ok-script`、`ok-oldking/ok-wuthering-waves` 与 `LmeSzinc/AzurLaneAutoScript` 共 12 个核心源码文件完成定向调研，选型结论如下：

1. **画面捕获与窗口管理**：采纳 `ok-script` 的 **WGC 为主、Win32 `BitBlt/PrintWindow` 为备** 的双栈架构。通过 `Direct3D11CaptureFramePool` 单帧请求-等待模型抓取客户区帧，`ContentSize` 变化重建帧池并以代际计数丢弃陈旧帧；内置纯色/黑屏检测与退避重连，退出时加锁释放 D3D/GDI 句柄。**拒绝**强改游戏窗口样式、扫描 `UserAssist` 注册表及闭源原生扩展。
2. **DPI / 分辨率适配与模板识别**：采纳 `ok-script` 与 `ALAS` 结合的**归一化参考坐标系 + 多通道模板匹配**。所有 ROI 基于 `1920×1080`（16:9）定义，1440p/4K 经 `cv2.INTER_AREA` 缩放后执行 `TM_CCOEFF_NORMED` 匹配并映射回原坐标；结合亮度/Otsu 二值化懒加载缓存并避开悬停变形按钮。仅在实测通过的窗口化/无边框模式标注支持，未测模式（如独占全屏）标为不支持。
3. **轻量离线 OCR（零 ONNX / YOLO / CUDA）**：**拒绝** PaddleOCR、ONNX Runtime 与 YOLO 路径，采用 **Windows 11 原生 `Windows.Media.Ocr`（`zh-Hans-CN`）** 为主，**确定性 OpenCV 数字模板匹配**为金币/经验/倒计时高速兜底。
4. **状态机、调度器与安全护栏**：采纳独立执行器线程与 `ALAS` 双重计时器 `Timer(limit, count)`（防单帧耗时误判超时），吸收不可逆操作关键词护栏（拦截购买/充值/消耗/兑换），并实现紧急停止（立即清空输入队列并抬键）与授权门禁。
5. **UI 解耦与诊断**：通过 PySide6 信号槽解耦后台线程与 GUI 主线程；保留最近稳定帧并在异常暂停/安全停止时按用户开关落盘带磁盘配额的本地诊断图与轮转日志，绝不自动上传。
```

---

## 3. `D:\TankPilot` 与 `D:\TankPilot\release` 目录布局

```text
D:\TankPilot\
├── AGENTS.md                        # M0: 工程协作准则、运行命令、红线、模型分配策略与测试标准
├── ARCHITECTURE.md                  # M0: 架构设计 + 2.2 节选型结论 + 数据流与安全边界
├── PROGRESS.md                      # M0: M0-M7 里程碑进度、模型记录与验证证据账本
├── .gitignore                       # M0: 忽略 .venv, *.db, 真实密钥, dist, build, release 二进制等
├── .env.example                     # M0: 全部配置/密钥环境变量模板（含 dev PKCS#8 公私钥生成说明）
├── pyproject.toml                   # M0: Python 3.12 包元数据、PyWinRT 精确包名、ruff/pytest 配置、入口点
├── requirements.lock                # M0: uv pip freeze 锁定全量版本
├── .venv\                           # M0: uv 创建的 cpython-3.12.16 隔离环境
│
├── assets\
│   ├── TERMS_DEFAULT.md             # M0: R4 逐字内置《TankPilot 用户服务协议与全面免责声明》
│   ├── CAPTURE_CHECKLIST.md         # M0: 真实游戏待采集画面清单（大厅/匹配/战斗/结算/弹窗等）
│   ├── icons\                       # M6A: 应用图标 (.ico / .svg)
│   └── templates\
│       ├── mock\                    # M1B: Mock 游戏模板 + manifest.json (明确标注 source_mode="mock")
│       └── real\                    # M2B: 真实游戏热加载目录 + schema_readme.md + manifest.example.json
│
├── tankpilot\
│   ├── __init__.py                  # M0: __version__, APP_NAME, BUILD_CHANNEL
│   ├── core\                        # M1A: 配置、路径、日志轮转、加密/DPAPI、SQLite、Fail-Closed 门禁接口
│   │   ├── __init__.py
│   │   ├── paths.py                 # %APPDATA%/TankPilot, %LOCALAPPDATA%/TankPilot（支持 env 覆盖）
│   │   ├── config.py                # 强类型 AppConfig / TaskConfig / Preset 加载保存
│   │   ├── logging_setup.py         # RotatingFileHandler + 脱敏过滤器（禁止明文激活码/密码）+ 内存环形缓冲
│   │   ├── crypto.py                # Ed25519 验签/签名（Base64url 无填充 + PKCS#8）、SHA-256、CSPRNG
│   │   ├── dpapi.py                 # Windows DPAPI CryptProtectData/UnprotectData + 非敏感设备指纹 + clock_state.dpapi
│   │   ├── license_gate.py          # LicenseGate 协议 + Fail-Closed UnlicensedGate + 仅单测可用 TestBypassGate
│   │   ├── models.py                # 数据类（ConsentRecord, RunSession, BattleRecord, LicenseState 等）
│   │   ├── migrations.py            # SQLite 版本化 Schema 迁移
│   │   └── db.py                    # 线程安全 SQLite Repository（WAL 模式、聚合统计、CSV 导出）
│   │
│   ├── mock_game\                   # M1B: 独立 Mock 游戏窗口（用于开发、测试、短/长时压测）
│   │   ├── __init__.py
│   │   ├── __main__.py              # python -m tankpilot.mock_game 模块入口
│   │   ├── window.py                # PySide6 MockGameWindow（响应点击/按键、多分辨率/DPI、故障注入）
│   │   ├── state.py                 # 模拟大厅/匹配/战斗/结算/日常奖励/弹窗/断网状态机与数值
│   │   └── cli.py                   # CLI 启动辅助
│   │
│   ├── capture\                     # M2A: 窗口发现、WGC / BitBlt 捕获、帧统计
│   │   ├── __init__.py
│   │   ├── window_finder.py         # EnumWindows, GetClientRect, DwmGetWindowAttribute, GetDpiForWindow
│   │   ├── base.py                  # CaptureBackend 抽象与 FramePacket（BGR ndarray, ts, dpi, size）
│   │   ├── wgc_backend.py           # Windows Graphics Capture 实现（WinRT/ctypes D3D11 + 断流恢复）
│   │   ├── bitblt_backend.py        # PrintWindow / BitBlt 回退实现 + 纯色/黑屏检测 + GDI 安全释放
│   │   ├── manager.py               # 动态 FPS 调控（空闲低占用/战斗高帧率）、重复帧 dHash/pHash 过滤、性能统计
│   │   └── process_monitor.py       # 进程/窗口存活、UIPI 权限检测与最小化/缩放检测
│   │
│   ├── capture_tool\                # M2A: 独立素材采集工具 (TankPilot Capture)
│   │   ├── __init__.py
│   │   ├── service.py               # 原始分辨率 PNG 保存、分类标签 JSON、去重过滤、诊断包导出
│   │   ├── window.py                # PySide6 CaptureWindow（窗口列表、实时预览、手动/定时截屏、性能统计）
│   │   └── main.py                  # tankpilot-capture 入口
│   │
│   ├── vision\                      # M2B: 模板匹配、DPI 适配、WinRT OCR 与场景识别
│   │   ├── __init__.py
│   │   ├── scaler.py                # 1920x1080 参考坐标映射、1080p/1440p/4K 支持矩阵与未知模式拦截
│   │   ├── templates.py             # 热加载 TemplateRegistry（mock/real 切换、Otsu/Luma/BGR 缓存）
│   │   ├── ocr_winrt.py             # Windows.Media.Ocr (zh-Hans-CN) 异步/线程安全封装（兼容中英混排）
│   │   ├── ocr_digits.py            # OpenCV 确定性数字/符号模板匹配兜底引擎
│   │   ├── recognizer.py            # 场景识别、关键数字 OCR、置信度管理、未知界面检测
│   │   └── safety_guard.py          # 不可逆操作关键词与危险 ROI 拦截器（防充值/购买/账密输入）
│   │
│   ├── engine\                      # M3A: FSM、5 任务模式、停止条件、异常恢复与系统资源采集
│   │   ├── __init__.py
│   │   ├── fsm.py                   # 有限状态机定义、合法转移校验与 LicenseGate 强制检查
│   │   ├── timer.py                 # 双重计时器 Timer(limit, count) 与会话内定时启动器（纯会话内）
│   │   ├── stop_conditions.py       # 组合停止条件 AST（ANY/ALL + 6 类条件）
│   │   ├── input_ctrl.py            # Per-Monitor V2 DPI -> Virtual Desktop SendInput + UIPI 检测 + 紧急停止 + LicenseGate 检查
│   │   ├── modes.py                 # 5 种任务模式（comprehensive/gold_target/exp_target/daily_tasks/custom）
│   │   ├── anomaly.py               # 进程退出/窗口丢失/UIPI受限/网络异常/未知弹窗/无进展/连续失败检测与恢复
│   │   ├── metrics.py               # 真实 CPU/内存/GPU(DXGI可用时或显式不可用)/FPS/延迟采样器
│   │   └── runner.py                # TaskRunner（LicenseGate 门禁、状态机循环、SQLite 持久化、WM_CLOSE、低资源模式）
│   │
│   ├── licensing\                   # M5A: 设备绑定、授权校验、远程条款与 Ed25519 自动更新
│   │   ├── __init__.py
│   │   ├── device_identity.py       # Ed25519 设备密钥生成、DPAPI 存取、Proof-of-Possession 签名、DPAPI 时钟状态
│   │   ├── verifier.py              # SignedLicenseGate 实现、Ed25519 凭证验签、离线宽限(<=24h 且 <=到期)、15m 轮询
│   │   ├── client.py                # HTTPS 客户端（激活/心跳/条款/更新清单），内置公钥常量（dev/prod 隔离）
│   │   ├── terms_service.py         # 远程条款签名/生效时间/防回滚校验、本地缓存回退、内置默认正文兜底
│   │   ├── updater.py               # 独立更新 Ed25519 验签、SHA-256 校验、防降级、staging 准备与触发切换
│   │   └── update_helper.py         # 独立短生命周期无窗口换包与失败自动回滚程序（15s 健康检查）
│   │
│   └── ui\                          # M6A (先完成) -> M6B (后实施): PySide6 桌面端（Linear/Raycast 风格）
│       ├── __init__.py
│       ├── theme.py                 # M6A: 深/浅色 Design Tokens、中文字体栈、高 DPI QSS
│       ├── viewmodels.py            # M6A: Qt 信号桥接层（Engine/Licensing/Capture -> UI）
│       ├── widgets\                 # M6A: 状态徽章、卡片、统计图表、确认框、Toast、Mock/Real 标牌
│       ├── eula_dialog.py           # M6A: 冷启动强制用户协议弹窗（滚底+勾选+拒绝退出）
│       ├── main_window.py           # M6A: 侧边栏导航、快捷键、托盘/运行结束通知、关闭保护、8 页面容器
│       ├── app.py                   # M6A: 主应用入口（先 EULA 后主窗口；支持 --post-update-check 健康标记）
│       └── pages\                   # M6B: 8 个业务页面（依赖 M6A）
│           ├── __init__.py
│           ├── dashboard.py         # 1. 总览仪表盘
│           ├── tasks_config.py      # 2. 任务与模式配置
│           ├── run_control.py       # 3. 运行控制
│           ├── stats.py             # 4. 数据统计（SQLite 聚合 + CSV 导出）
│           ├── logs.py              # 5. 实时日志
│           ├── license_page.py      # 6. 授权管理
│           ├── settings.py          # 7. 软件设置
│           └── about_update.py      # 8. 关于与更新
│
├── backend\                         # M4A: Cloudflare Workers + D1 + TypeScript 授权与运营后端
│   ├── package.json
│   ├── tsconfig.json
│   ├── wrangler.jsonc               # 本地 D1 绑定 + dev/prod 环境分离（无真实 Secret）
│   ├── migrations\
│   │   └── 0001_init.sql
│   ├── src\
│   │   ├── index.ts                 # Hono/Router 入口、安全响应头、统一错误处理、敏感响应体日志抑制
│   │   ├── types.ts                 # Env, D1 表类型, Session/SignedToken DTO
│   │   ├── crypto.ts                # WebCrypto Ed25519 (PKCS#8 导入/Base64url)、PBKDF2/SHA-256、TOTP (RFC 6238)、HMAC-SHA256
│   │   ├── middleware\
│   │   │   ├── auth.ts              # Admin HttpOnly Session + CSRF + TOTP 强校验 + 可选 CF Access 附加验证
│   │   │   ├── client_pop.ts        # 设备 Proof-of-Possession 验签、D1 Nonce 防重放、Device-Id/Key 冲突拦截
│   │   │   └── rate_limit.ts        # D1 滑动/固定窗口限流（登录、激活、心跳）
│   │   ├── routes\
│   │   │   ├── client.ts            # activate / heartbeat / terms/latest / updates/manifest
│   │   │   └── admin.ts             # 全部管理员 API（含 licenses/:id/rebind, disable, enable）
│   │   └── cli\
│   │       └── seed_admin.ts        # 生成本地测试管理员 SQL（支持确定性测试 TOTP Secret 播种）
│   └── tests\
│       ├── crypto.test.ts
│       └── worker.integration.test.ts
│
├── admin-web\                       # M4B: Vue 3 + TypeScript + Vite 管理员控制台
│   ├── package.json
│   ├── tsconfig.json
│   ├── vite.config.ts
│   ├── index.html
│   └── src\
│       ├── main.ts
│       ├── App.vue
│       ├── router\index.ts
│       ├── api\client.ts            # Fetch 封装（credentials: include, X-CSRF-Token 自动携带）
│       ├── stores\auth.ts
│       ├── styles\tokens.css        # Linear 极简风格深/浅色
│       └── views\                   # 登录(含TOTP)、总览、批次与激活码、激活与设备、审计与API统计、更新发布、条款管理
│
├── packaging\                       # M0 (dev keys) + M7A (打包与签名工具)
│   ├── generate_dev_keys.py         # M0: 生成严格隔离的开发测试 Ed25519 PKCS#8 密钥对（license / update / terms）
│   ├── TankPilot.spec               # M7A: PyInstaller --onedir 主客户端（含 assets/TERMS_DEFAULT.md 等）
│   ├── TankPilotCapture.spec        # M7A: PyInstaller --onedir 独立采集工具
│   ├── TankPilot.iss                # M7A: Inno Setup 脚本（免管理员 per-user 安装、快捷方式、覆盖保留配置、卸载）
│   ├── sign_release.py              # M7A: 对打包产物计算 SHA-256 并用独立 Update 私钥签发 manifest.json
│   ├── build_portable.ps1           # M7A: 构建 PyInstaller --onedir + 便携测试 ZIP + SHA256SUMS.txt
│   └── build_installer.ps1          # M7A: 检测 ISCC.exe 并构建安装包（未安装时明确提示并回退便携包）
│
├── scripts\                         # M7A: 自动化验证、长时压测与部署脚本
│   ├── run_unit_tests.ps1           # 全部单元测试（单项 <= 30s）
│   ├── run_smoke.ps1                # 端到端冒烟（<= 30s）
│   ├── run_short_stress.ps1         # 60-120s 短时压测 + 内存/句柄/资源增长基线断言
│   ├── stress_30m.ps1               # 可手动一键运行的 30 分钟长时压测脚本
│   ├── stress_8h.ps1                # 可手动一键运行的 8 小时超长压测脚本
│   ├── deploy_backend.ps1           # 需人工明确确认且提供 CF Token 方可执行的 D1 迁移与 Worker 部署脚本
│   └── deploy_admin.ps1             # Vue 3 构建与 Cloudflare Pages 部署脚本
│
├── tests\
│   ├── conftest.py                  # M0: 公共测试夹具（临时数据目录隔离、TestBypassGate fixture）
│   ├── unit\                        # M1-M6 各自负责对应模块单测
│   └── integration\                 # M3, M5, M7 端到端集成测试
│
└── release\                         # M7A: 最终交付汇总目录（D:\TankPilot\release）
    ├── README_RELEASE.md            # 版本标注（如 v0.1.0-alpha.1）、SmartScreen 说明、校验说明
    ├── SHA256SUMS.txt
    ├── update_manifest.json         # Ed25519 签名更新清单
    ├── TankPilot-v0.1.0-alpha.1-portable-win64.zip
    ├── TankPilotCapture-v0.1.0-alpha.1-portable-win64.zip
    ├── TankPilot.iss
    ├── scripts\                     # 部署、压测与校验脚本副本
    ├── docs\                        # ARCHITECTURE.md, CAPTURE_CHECKLIST.md, 部署手册
    └── source_snapshot_note.txt     # 源码位于 D:\TankPilot（或打包源码归档）
```

---

## 4. 核心数据模型与接口契约

### 4.1 本地 SQLite Schema（`tankpilot/core/migrations.py`）

默认路径：`%LOCALAPPDATA%\TankPilot\data\tankpilot.db`（测试/便携可通过 `TANKPILOT_DATA_DIR` 覆盖）。开启 `PRAGMA journal_mode=WAL; PRAGMA foreign_keys=ON; PRAGMA busy_timeout=5000;`。

1. `schema_migrations`:
   - `version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL`
2. `consent_records`（仅存本地，严禁上传服务端）:
   - `id INTEGER PRIMARY KEY AUTOINCREMENT`
   - `accepted_at TEXT NOT NULL` (UTC ISO-8601)
   - `terms_version TEXT NOT NULL`
   - `terms_sha256 TEXT NOT NULL`
   - `source TEXT NOT NULL CHECK(source IN ('remote_verified','cached_verified','embedded_default'))`
   - `app_version TEXT NOT NULL`
3. `run_sessions`:
   - `id INTEGER PRIMARY KEY AUTOINCREMENT`
   - `session_uuid TEXT NOT NULL UNIQUE`
   - `mode TEXT NOT NULL CHECK(mode IN ('comprehensive','gold_target','exp_target','daily_tasks','custom'))`
   - `source_mode TEXT NOT NULL CHECK(source_mode IN ('mock','real'))`
   - `preset_name TEXT NOT NULL DEFAULT ''`
   - `started_at TEXT NOT NULL`
   - `ended_at TEXT`
   - `status TEXT NOT NULL CHECK(status IN ('running','paused','completed','stopped','emergency_stopped','faulted'))`
   - `stop_reason TEXT NOT NULL DEFAULT ''`
   - `battles_total INTEGER NOT NULL DEFAULT 0`
   - `battles_win INTEGER NOT NULL DEFAULT 0`
   - `battles_loss INTEGER NOT NULL DEFAULT 0`
   - `gold_delta INTEGER NOT NULL DEFAULT 0`
   - `exp_delta INTEGER NOT NULL DEFAULT 0`
   - `tasks_completed INTEGER NOT NULL DEFAULT 0`
   - `duration_seconds REAL NOT NULL DEFAULT 0.0`
4. `battle_records`:
   - `id INTEGER PRIMARY KEY AUTOINCREMENT`
   - `session_uuid TEXT NOT NULL REFERENCES run_sessions(session_uuid) ON DELETE CASCADE`
   - `started_at TEXT NOT NULL`
   - `ended_at TEXT NOT NULL`
   - `duration_seconds REAL NOT NULL`
   - `result TEXT NOT NULL CHECK(result IN ('win','loss','draw','aborted','unknown'))`
   - `gold_delta INTEGER NOT NULL DEFAULT 0`
   - `exp_delta INTEGER NOT NULL DEFAULT 0`
   - `source_mode TEXT NOT NULL CHECK(source_mode IN ('mock','real'))`
   - `confidence REAL NOT NULL DEFAULT 0.0`
5. `daily_mode_stats`（按本地自然日+模式+素材模式聚合，随对局结束事务递增）:
   - `stat_date TEXT NOT NULL` (`YYYY-MM-DD`)
   - `mode TEXT NOT NULL`
   - `source_mode TEXT NOT NULL CHECK(source_mode IN ('mock','real'))`
   - `total_duration_s REAL NOT NULL DEFAULT 0.0`
   - `battles_total INTEGER NOT NULL DEFAULT 0`
   - `battles_win INTEGER NOT NULL DEFAULT 0`
   - `battles_loss INTEGER NOT NULL DEFAULT 0`
   - `gold_delta INTEGER NOT NULL DEFAULT 0`
   - `exp_delta INTEGER NOT NULL DEFAULT 0`
   - `tasks_completed INTEGER NOT NULL DEFAULT 0`
   - `PRIMARY KEY (stat_date, mode, source_mode)`
6. `local_license_cache`:
   - `id INTEGER PRIMARY KEY CHECK(id = 1)`
   - `license_id TEXT NOT NULL`
   - `device_id TEXT NOT NULL`
   - `license_type TEXT NOT NULL`
   - `credential_json TEXT NOT NULL`（完整已签名凭证 JSON）
   - `last_verified_server_at TEXT NOT NULL`
   - `last_seen_utc TEXT NOT NULL`（并同步写入 DPAPI 保护的 `%LOCALAPPDATA%\TankPilot\identity\clock_state.dpapi`，用于跨重启检测系统时钟回拨）
   - `offline_grace_until TEXT NOT NULL`
   - `expires_at TEXT`（NULL 表示永久）
   - `license_version INTEGER NOT NULL`
   - `updated_at TEXT NOT NULL`
7. `terms_cache`:
   - `id INTEGER PRIMARY KEY CHECK(id = 1)`
   - `version TEXT NOT NULL`
   - `version_code INTEGER NOT NULL`
   - `title TEXT NOT NULL`
   - `content_text TEXT NOT NULL`
   - `content_sha256 TEXT NOT NULL`
   - `effective_at TEXT NOT NULL`
   - `manifest_json TEXT NOT NULL`
   - `verified_at TEXT NOT NULL`
8. `diagnostic_records`:
   - `id INTEGER PRIMARY KEY AUTOINCREMENT`
   - `created_at TEXT NOT NULL`
   - `session_uuid TEXT`
   - `error_code TEXT NOT NULL`
   - `message TEXT NOT NULL`
   - `screenshot_path TEXT`
   - `size_bytes INTEGER NOT NULL DEFAULT 0`
9. `app_settings`:
   - `key TEXT PRIMARY KEY, value_json TEXT NOT NULL, updated_at TEXT NOT NULL`
10. `preset_configs`:
   - `name TEXT PRIMARY KEY, mode TEXT NOT NULL, config_json TEXT NOT NULL, updated_at TEXT NOT NULL`

---

### 4.2 Cloudflare D1 Schema（`backend/migrations/0001_init.sql`）

1. `admin_users`:
   - `id TEXT PRIMARY KEY` (UUID)
   - `username TEXT NOT NULL UNIQUE`
   - `password_hash TEXT NOT NULL` (`pbkdf2_sha256$<iters>$<salt_b64>$<hash_b64>`, `iters >= 310000`)
   - `totp_secret_enc TEXT` (AES-GCM 加密存储，密钥来自 Worker Secret `ADMIN_DATA_KEY`)
   - `totp_enabled INTEGER NOT NULL DEFAULT 0`
   - `role TEXT NOT NULL DEFAULT 'superadmin'`
   - `is_active INTEGER NOT NULL DEFAULT 1`
   - `created_at TEXT NOT NULL`, `last_login_at TEXT`
2. `admin_sessions`:
   - `id TEXT PRIMARY KEY`
   - `admin_id TEXT NOT NULL REFERENCES admin_users(id) ON DELETE CASCADE`
   - `token_hash TEXT NOT NULL UNIQUE` (SHA-256 of opaque 256-bit token)
   - `csrf_token TEXT NOT NULL`
   - `totp_verified INTEGER NOT NULL DEFAULT 0`
   - `ip_hash TEXT NOT NULL`, `user_agent TEXT NOT NULL`
   - `expires_at TEXT NOT NULL`, `created_at TEXT NOT NULL`, `revoked_at TEXT`
3. `batches`:
   - `id TEXT PRIMARY KEY`
   - `name TEXT NOT NULL`
   - `note TEXT NOT NULL DEFAULT ''`
   - `license_type TEXT NOT NULL CHECK(license_type IN ('day','week','month','quarter','year','permanent','custom'))`
   - `duration_days INTEGER`（`permanent` 时为 NULL，`custom` 必填正整数）
   - `quantity INTEGER NOT NULL`
   - `created_by TEXT NOT NULL REFERENCES admin_users(id)`
   - `created_at TEXT NOT NULL`
4. `licenses`:
   - `id TEXT PRIMARY KEY`
   - `batch_id TEXT REFERENCES batches(id)`
   - `code_hmac TEXT NOT NULL UNIQUE` (`HMAC-SHA256(ACTIVATION_CODE_HMAC_KEY, canonical_code)`；**严禁保存明文激活码**)
   - `code_prefix TEXT NOT NULL`（仅前 4 位如 `TP-A1` 用于后台脱敏展示，如 `TP-A1**-****-****`）
   - `license_type TEXT NOT NULL`
   - `duration_days INTEGER`
   - `status TEXT NOT NULL CHECK(status IN ('unused','active','revoked','expired','disabled'))`
   - `bound_device_id TEXT REFERENCES devices(id)`
   - `activated_at TEXT`
   - `expires_at TEXT`（首次激活时按服务端 UTC 时间 + `duration_days` 计算；永久为 NULL；换绑/同机重装恢复不重置此字段）
   - `license_version INTEGER NOT NULL DEFAULT 1`（每次延期/换绑/重装恢复/禁用/启用/撤销递增）
   - `rebind_count INTEGER NOT NULL DEFAULT 0`
   - `created_at TEXT NOT NULL`, `updated_at TEXT NOT NULL`
5. `devices`:
   - `id TEXT PRIMARY KEY`
   - `device_fingerprint_hash TEXT NOT NULL`
   - `device_public_key_b64 TEXT NOT NULL UNIQUE`（**Base64url 无填充** 32B Ed25519 公钥）
   - `device_label TEXT NOT NULL DEFAULT ''`（非敏感 OS 版本/架构摘要，不含用户名、MachineGuid 明文或硬件序列号）
   - `status TEXT NOT NULL CHECK(status IN ('active','revoked'))`
   - `first_seen_at TEXT NOT NULL`, `last_seen_at TEXT NOT NULL`
6. `device_nonces`（PoP 防重放存储，中间件每次写入时清理过期记录 `DELETE FROM device_nonces WHERE expires_at < ?`）:
   - `nonce TEXT PRIMARY KEY`
   - `device_id TEXT NOT NULL`
   - `expires_at INTEGER NOT NULL` (Unix 秒)
7. `activations`:
   - `id TEXT PRIMARY KEY`
   - `license_id TEXT NOT NULL REFERENCES licenses(id)`
   - `device_id TEXT NOT NULL REFERENCES devices(id)`
   - `action TEXT NOT NULL CHECK(action IN ('activate','idempotent_recover','reinstall_recover','rebind','revoke','disable','enable','extend'))`
   - `ip_hash TEXT NOT NULL`, `app_version TEXT NOT NULL`, `created_at TEXT NOT NULL`
8. `audit_logs`:
   - `id TEXT PRIMARY KEY`
   - `actor_type TEXT NOT NULL CHECK(actor_type IN ('admin','system','client'))`
   - `actor_id TEXT NOT NULL`
   - `action TEXT NOT NULL`
   - `target_type TEXT NOT NULL`, `target_id TEXT NOT NULL`
   - `detail_json TEXT NOT NULL`（脱敏，严禁明文激活码/密钥/TOTP）
   - `ip_hash TEXT NOT NULL`, `created_at TEXT NOT NULL`
9. `api_metrics`:
   - `id INTEGER PRIMARY KEY AUTOINCREMENT`
   - `bucket_hour TEXT NOT NULL` (`YYYY-MM-DDTHH:00:00Z`)
   - `route TEXT NOT NULL`, `status_code INTEGER NOT NULL`
   - `count INTEGER NOT NULL DEFAULT 0`
   - `UNIQUE(bucket_hour, route, status_code)`
10. `app_releases`:
   - `id TEXT PRIMARY KEY`
   - `version TEXT NOT NULL`
   - `version_code INTEGER NOT NULL`（严格递增整数防降级）
   - `channel TEXT NOT NULL CHECK(channel IN ('stable','beta'))`
   - `download_url TEXT NOT NULL`
   - `sha256 TEXT NOT NULL`
   - `size_bytes INTEGER NOT NULL`
   - `min_supported_version_code INTEGER NOT NULL DEFAULT 1`
   - `changelog_md TEXT NOT NULL`
   - `manifest_payload_json TEXT NOT NULL`（离线签名的不可变规范 JSON 载荷，发布时禁止修改）
   - `manifest_signature_b64 TEXT NOT NULL`（由独立 **Update Ed25519 私钥** 离线对 `manifest_payload_json` 签发的 Base64url 无填充签名）
   - `is_published INTEGER NOT NULL DEFAULT 0`
   - `published_at TEXT`, `created_at TEXT NOT NULL`
11. `terms_versions`:
    - `id TEXT PRIMARY KEY`
    - `version TEXT NOT NULL UNIQUE`
    - `version_code INTEGER NOT NULL UNIQUE`
    - `title TEXT NOT NULL`
    - `content_text TEXT NOT NULL`
    - `content_sha256 TEXT NOT NULL`
    - `effective_at TEXT NOT NULL`
    - `status TEXT NOT NULL CHECK(status IN ('draft','published','archived'))`
    - `signature_b64 TEXT NOT NULL`（发布时由 **Terms Ed25519 私钥** 签发的 Base64url 无填充签名；草稿期可为空字符串）
    - `published_at TEXT`, `created_at TEXT NOT NULL`
12. `rate_limit_buckets`:
    - `bucket_key TEXT PRIMARY KEY, count INTEGER NOT NULL, reset_at INTEGER NOT NULL`

---

### 4.3 加密、密钥隔离与签名 JSON 契约

#### 4.3.1 统一编码标准与密钥严格隔离矩阵
- **统一编码标准**: 跨 Python 与 Cloudflare Workers WebCrypto 的全部公钥、签名及 PoP 头字段（`X-Device-Public-Key`, `X-Device-Signature`, `signature_b64`, `device_public_key_b64`, `manifest_signature_b64`）**统一采用 Base64url 无填充格式（RFC 4648 §5，`[A-Za-z0-9_-]`，无 `=` 填充）**。
- **Worker 私钥格式**: 服务端及离线签名私钥（`*_PKCS8_B64`）统一采用 **PKCS#8 DER** 编码的 Base64url（无填充）字符串，确保 Cloudflare Workers `crypto.subtle.importKey("pkcs8", ...)` 与 Python `cryptography` `load_der_private_key()` 无缝互通。
- **`device_public_key_sha256`**: 严格定义为 `SHA256_HEX(raw_32_byte_ed25519_public_key)`。

| 密钥用途 | 算法与格式 | 环境变量 / 存储位置 | 开发 vs 正式隔离 |
|---|---|---|---|
| **授权凭证签发** | Ed25519 (PKCS#8 DER) | 服务端 Secret `LICENSE_SIGNING_PRIVATE_KEY_PKCS8_B64`；客户端仅内嵌 `LICENSE_PUBLIC_KEY_B64` (raw 32B base64url) | `dev` 密钥仅用于本地 `wrangler dev` / 测试；构建 `release` 时通过 `TANKPILOT_ENV=prod` 注入正式公钥，严禁混用 |
| **自动更新清单签发** | Ed25519（独立密钥对, PKCS#8 DER） | 离线/构建机 `UPDATE_SIGNING_PRIVATE_KEY_PKCS8_B64`；客户端仅内嵌 `UPDATE_PUBLIC_KEY_B64` | 与授权密钥完全独立，dev/prod 隔离；更新私钥严禁写入桌面端源码或授权库 |
| **用户条款签名** | Ed25519（独立密钥对, PKCS#8 DER） | 服务端 Secret `TERMS_SIGNING_PRIVATE_KEY_PKCS8_B64`；客户端仅内嵌 `TERMS_PUBLIC_KEY_B64` | dev/prod 隔离；客户端仅校验 Ed25519 + `content_sha256`，禁止执行远程 HTML/JS |
| **激活码索引摘要** | HMAC-SHA256 | 服务端 Secret `ACTIVATION_CODE_HMAC_KEY` | 服务端只存 `code_hmac` 与前4位掩码，日志脱敏过滤器强制打码 `TP-****` |
| **设备本地私钥** | Ed25519 + Windows DPAPI | `%LOCALAPPDATA%\TankPilot\identity\device.dpapi`（`CryptProtectData`） | 每台设备独立生成；复制目录到他机因 DPAPI 解密失败而无法伪造设备签名 |

#### 4.3.2 激活码格式、设备指纹、原子核销与重装/换绑状态机
- 激活码使用 `secrets.token_bytes(16)`（128-bit CSPRNG 熵）编码为 Crockford Base32（26 字符）加 2 字符校验码，格式：`TP-XXXXX-XXXXX-XXXXX-XXXXX-XXXXX-XXX`。
- **非敏感设备指纹 (`device_fingerprint_hash`)**: 客户端本地计算 `SHA256_HEX("TankPilot:v1:" + platform_machine + ":" + cpu_arch + ":" + SHA256_HEX(local_machine_guid))`。严禁向服务端上传 `MachineGuid` 明文、硬盘/主板/BIOS 原始序列号、MAC 地址或用户名。
- **激活与重装/换绑分支**（`POST /api/v1/client/activate`）：
  1. `status = 'unused'`: D1 条件原子更新 `UPDATE licenses SET status='active', bound_device_id=?, activated_at=?, expires_at=?, updated_at=? WHERE id=? AND status='unused'`；检查 `meta.changes === 1`，若为 0 则重新查询判定并发抢占冲突返回 `409 LICENSE_ALREADY_BOUND`。
  2. `status = 'active' AND bound_device_id IS NULL`（管理员受控换绑已释放绑定槽）：原子更新 `UPDATE licenses SET bound_device_id=?, updated_at=? WHERE id=? AND status='active' AND bound_device_id IS NULL`，**保留原 `activated_at` 与 `expires_at` 不变**，记录 `activations(action='activate')`。
  3. `status = 'active' AND bound_device_id == current_device.id`: **同机激活幂等恢复**（验证 PoP 签名通过后返回最新签名凭证，不延长原 `expires_at`），记录 `activations(action='idempotent_recover')`。
  4. `status = 'active' AND bound_device_id != current_device.id`:
     - **同机重装受限恢复**: 若提交的 `device_fingerprint_hash` 与原绑定设备一致、请求包含匹配的明文激活码（已通过 `code_hmac` 验证），且该 `license_id` 在近 30 天内 `activations(action='reinstall_recover')` 次数 `< 2`：则原子将 `licenses.bound_device_id` 切换至新设备、递增 `license_version`、将旧设备 `devices.status` 设为 `'revoked'`、保留原 `activated_at`/`expires_at`，并记录 `activations(action='reinstall_recover')` 与 `audit_logs`。
     - 超过 30 天 2 次上限返回 `403 REINSTALL_RECOVERY_CAP_EXCEEDED`（需管理员审核调用 `/licenses/:id/rebind`）；若 `device_fingerprint_hash` 不匹配则拒绝并返回 `403 DEVICE_MISMATCH`。
  5. `status IN ('revoked','disabled','expired')`: 拒绝激活并返回对应错误码 `403`。

#### 4.3.3 设备持有证明（Device Proof-of-Possession）请求头
所有 `/api/v1/client/activate` 与 `/api/v1/client/heartbeat` 请求必须携带（全部采用 Base64url 无填充）：
- `X-Device-Id`: 设备 UUID（首次激活由客户端提交）
- `X-Device-Public-Key`: Base64url 无填充 32B Ed25519 公钥
- `X-Device-Timestamp`: UTC Unix 秒（服务端校验 `|now - ts| <= 300s`）
- `X-Device-Nonce`: 16 字节随机 hex（写入 D1 `device_nonces` 表防重放，重复提交返回 `401 NONCE_REPLAYED`）
- `X-Device-Signature`: 设备 Ed25519 私钥对以下规范串签名（Base64url 无填充）：
  ```text
  METHOD + "\n" + PATH + "\n" + X-Device-Timestamp + "\n" + X-Device-Nonce + "\n" + SHA256_HEX(RAW_BODY)
  ```
> **Device-Id/Key 冲突拦截**: 若 `devices` 表已存在相同 `id` 但 `device_public_key_b64` 与请求头 `X-Device-Public-Key` 不一致，立即拒绝并返回 `403 DEVICE_KEY_CONFLICT`。

#### 4.3.4 Ed25519 授权凭证 JSON Schema
```json
{
  "payload": {
    "schema_version": 1,
    "env": "dev",
    "license_id": "uuid",
    "device_id": "uuid",
    "device_public_key_sha256": "hex64_of_raw_32b_pubkey",
    "license_type": "month",
    "issued_at": "2026-12-24T10:00:00Z",
    "server_time": "2026-12-24T10:00:00Z",
    "expires_at": "2027-01-23T10:00:00Z",
    "offline_grace_until": "2026-12-25T10:00:00Z",
    "license_version": 1,
    "status": "active"
  },
  "signature_b64": "base64url_nopad_ed25519_sig_over_canonical_json_payload"
}
```
> **不变量**: `offline_grace_until = min(server_time + 24h, expires_at)`（永久授权则 `server_time + 24h`）；`canonical_json` 使用按字典序排序、无多余空白的 UTF-8 JSON (`json.dumps(..., sort_keys=True, separators=(",", ":"))`)。客户端将 `last_seen_utc` 持久化于 DPAPI 保护的 `clock_state.dpapi` 与 `local_license_cache`，跨重启仍可检测 OS 时钟回拨；一旦检测到系统时钟倒退超过容差（60s）或超出 `offline_grace_until`，立即拒绝离线放行并安全停止核心功能。

#### 4.3.5 Ed25519 更新清单与安全换包回滚协议
```json
{
  "payload": {
    "schema_version": 1,
    "channel": "stable",
    "version": "0.1.0-alpha.1",
    "version_code": 100,
    "min_supported_version_code": 100,
    "download_url": "https://downloads.tankpilot.example/TankPilot-0.1.0-alpha.1-portable-win64.zip",
    "sha256": "hex64",
    "size_bytes": 12345678,
    "changelog_md": "- Initial alpha release",
    "published_at": "2026-12-24T10:00:00Z"
  },
  "signature_b64": "base64url_nopad_update_ed25519_sig"
}
```
- **发布不可变性**: `app_releases` 在 D1 中完整保存离线签发的 `manifest_payload_json` 与 `manifest_signature_b64`；`publish` 操作仅更新 `is_published=1` 与 D1 `published_at`，绝不改动 `manifest_payload_json`。
- **拒绝条件**: 签名无效 / 渠道不匹配 / `version_code < current_version_code`（非法降级）/ `current_version_code < min_supported_version_code` / 非 HTTPS URL（本地 `127.0.0.1` 测试模式仅由显式 `TANKPILOT_ALLOW_LOCALHOST_HTTP=1` 放行）/ SHA-256 或 `size_bytes` 不匹配 -> 一律拒绝安装并保留当前版本。
- **Windows `--onedir` 离线更新包与原子换包回滚协议**:
  1. 更新包为便携 `.zip` 归档，内含完整新版本 `--onedir` 应用树（同步更新 `TankPilot.exe` 与 `TankPilotCapture.exe`）。
  2. 客户端下载至 `%LOCALAPPDATA%\TankPilot\updates\staging\<version>\`，严格校验 Ed25519 签名、大小、`sha256` 及 `version_code` 后提示用户确认（严禁静默安装）。
  3. 用户确认后，客户端以 `subprocess.CREATE_NO_WINDOW` 启动独立短生命周期换包程序（`update_helper.py` / 内置 helper exe）并主动退出主进程；用户配置与数据库（`%APPDATA%\TankPilot` 与 `%LOCALAPPDATA%\TankPilot\data`）全程不移动、不覆盖。
  4. `update_helper` 等待原 PID 退出 -> 将当前安装目录重命名为 `backup_<prev_version>` -> 将 staging 新目录移入安装目录 -> 启动 `TankPilot.exe --post-update-check`。
  5. 新版进程必须在 15 秒内写入启动健康标记文件（`%LOCALAPPDATA%\TankPilot\updates\health_<version>.ok`）并正常退出检查或进入运行；若超时未写入或非零退出，`update_helper` 自动将 `backup_<prev_version>` 恢复至原安装目录并记录失败回滚日志。

#### 4.3.6 Ed25519 条款清单 JSON Schema
```json
{
  "payload": {
    "schema_version": 1,
    "version": "1.0.0",
    "version_code": 1,
    "title": "《TankPilot 用户服务协议与全面免责声明》",
    "content_text": "...",
    "content_sha256": "hex64",
    "effective_at": "2026-12-24T00:00:00Z",
    "published_at": "2026-12-24T00:00:00Z"
  },
  "signature_b64": "base64url_nopad_terms_ed25519_sig"
}
```
- **发布时签名与客户端校验**: `POST /api/v1/admin/terms/:id/publish` 在服务端事务中设置 `published_at`、计算 `content_sha256`、用 `TERMS_SIGNING_PRIVATE_KEY_PKCS8_B64` 签发规范 JSON 签名，并将历史 `published` 记录原子更新为 `archived`。若尚无已发布条款，`GET /api/v1/client/terms/latest` 返回 `404 { code: "NO_PUBLISHED_TERMS" }`。客户端校验通过后还须检查 `effective_at <= server_time`（取自服务端响应头 `Date` 或清单 `published_at`）且拒绝 `version_code < terms_cache.version_code` 的非法回滚。

---

### 4.4 REST API 契约

#### 4.4.1 客户端 API (`/api/v1/client/*`)
- `POST /api/v1/client/activate` (PoP 鉴权 + 激活限流 10次/分钟/IP)：Body `{ activation_code, device_fingerprint_hash, device_label, app_version }` -> `200 { credential }`
- `POST /api/v1/client/heartbeat` (PoP 鉴权 + 限流)：Body `{ license_id, app_version }` -> `200 { credential }` 或 `403 { code: "LICENSE_REVOKED" | "LICENSE_DISABLED" | "LICENSE_EXPIRED" | "DEVICE_REBOUND" }`
- `GET /api/v1/client/terms/latest` (公开只读)：-> `200 { terms_manifest }` 或 `404 { code: "NO_PUBLISHED_TERMS" }`
- `GET /api/v1/client/updates/manifest?channel=stable|beta` (公开只读)：-> `200 { payload, signature_b64 }` 或 `404`
- `GET /api/v1/health` -> `200 { ok: true, server_time }`

#### 4.4.2 管理员 API (`/api/v1/admin/*`)
- **鉴权与 TOTP 强约束**:
  - `POST /api/v1/admin/auth/login` 验证 `username` + `password`；若管理员已启用 TOTP (`totp_enabled=1`)，则必须同时提供有效 `totp_code`（缺少返回 `403 { code: "TOTP_REQUIRED" }`，错误返回 `401 { code: "INVALID_TOTP" }`）；验证通过后写入 `HttpOnly; SameSite=Strict; Path=/` Cookie (`tp_admin_session`)，返回 `{ admin, csrf_token, totp_enabled }`。
  - 若尚未启用 TOTP (`totp_enabled=0`)，登录后仅允许访问 `/auth/me`、`/auth/logout`、`/auth/totp/setup`、`/auth/totp/enable`（若部署策略要求强开启 TOTP 则对其余业务路由按 `REQUIRE_ADMIN_TOTP` 返回 `403 TOTP_SETUP_REQUIRED`）。`seed_admin.ts` 支持本地测试确定性播种带预设 TOTP Secret 的管理员账号。
  - 所有非 `GET/HEAD/OPTIONS` 的 `/api/v1/admin/*` 请求强制校验 `X-CSRF-Token === session.csrf_token`。未登录或会话过期返回 `401`，权限不足返回 `403`。
- **安全响应头与日志抑制**: `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, `Cache-Control: no-store`, `Content-Security-Policy: default-src 'self'`。Worker 日志与 `audit_logs` 明确抑制 `POST /api/v1/admin/licenses/generate` 响应体，防止明文激活码落入日志。
- 端点列表：
  - `POST /api/v1/admin/auth/login`（限流 5次/5分钟/IP+用户名）
  - `POST /api/v1/admin/auth/logout`
  - `GET /api/v1/admin/auth/me`
  - `POST /api/v1/admin/auth/totp/setup` & `POST /api/v1/admin/auth/totp/enable`
  - `GET /api/v1/admin/overview`
  - `GET/POST /api/v1/admin/batches`
  - `POST /api/v1/admin/licenses/generate`（返回明文激活码数组 **仅此一次**，随后服务端仅存 `code_hmac`）
  - `GET /api/v1/admin/licenses?status=&batch_id=&page=`（仅返回脱敏 `code_prefix`）
  - `POST /api/v1/admin/licenses/:id/revoke` / `POST /api/v1/admin/licenses/:id/extend`
  - `POST /api/v1/admin/licenses/:id/disable`（`active`/`unused` -> `disabled`，递增 `license_version`，记录 `activations(action='disable')`）
  - `POST /api/v1/admin/licenses/:id/enable`（`disabled` -> 有绑定设备恢复 `active` 否则 `unused`，递增 `license_version`，记录 `activations(action='enable')`）
  - `POST /api/v1/admin/licenses/:id/rebind`（可选 `{ reason }`：清空 `bound_device_id=NULL`、保持 `status='active'` 与原到期时间、递增 `license_version` 与 `rebind_count`、记录 `activations(action='rebind')`；原设备下次心跳立即返回 `DEVICE_REBOUND`）
  - `GET /api/v1/admin/licenses/export`（CSV 脱敏导出）
  - `GET /api/v1/admin/activations`
  - `GET /api/v1/admin/devices` & `POST /api/v1/admin/devices/:id/revoke`
  - `GET /api/v1/admin/audit-logs`
  - `GET /api/v1/admin/metrics`
  - `GET/POST /api/v1/admin/releases` & `POST /api/v1/admin/releases/:id/publish`（仅翻转 `is_published=1` 与 `published_at`，不重签）
  - `GET/POST /api/v1/admin/terms` & `POST /api/v1/admin/terms/:id/publish`（服务端签发并原子归档旧版）

---

### 4.5 视觉识别、DPI/UIPI 坐标契约、FSM、5 种任务模式与 UI 契约

1. **分辨率、Per-Monitor V2 DPI 与 UIPI 坐标契约**:
   - 参考基准：`1920x1080` (16:9)，所有模板与 ROI 以归一化坐标 `[x1, y1, x2, y2]`（0.0–1.0）存储于 `manifest.json`。
   - 明确支持并验证的模式：`1920x1080`、`2560x1440`、`3840x2160`（100%/125%/150%/200% DPI 缩放下的窗口化与无边框窗口模式）。非 16:9 比例或独占全屏模式明确标记为 `unsupported` 并安全暂停。
   - **输入坐标映射链**: 捕获得到的物理客户区像素坐标 `(px, py)` -> 调用 Win32 `ClientToScreen(hwnd, (px, py))` 转换为多屏虚拟桌面物理坐标 `(sx, sy)` -> 读取 `GetSystemMetrics(SM_XVIRTUALSCREEN / SM_YVIRTUALSCREEN / SM_CXVIRTUALSCREEN / SM_CYVIRTUALSCREEN)` 归一化为 `[0, 65535]` 并使用 `SendInput` (`MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK`)。
   - **UIPI 权限隔离检测**: 若 `SendInput` 返回 `0` 或目标窗口进程句柄/完整性级别检测触发访问拒绝 (`GetLastError() == 5`)，立即安全暂停并输出明确中文诊断提示：`"目标窗口权限高于助手，请以普通权限运行游戏或匹配运行权限，禁止提权绕过"`。
2. **模板热加载与双引擎 OCR (`assets/templates/{mock,real}/manifest.json`)**:
   ```json
   {
     "schema_version": 1,
     "source_mode": "mock",
     "reference_size": [1920, 1080],
     "scenes": {
       "LOBBY": { "required_templates": ["lobby_start_btn"], "roi": [0.0, 0.0, 1.0, 1.0], "threshold": 0.85 },
       "IN_BATTLE": { "required_templates": ["battle_hud_hp"], "threshold": 0.82 }
     },
     "ocr_regions": {
       "gold_counter": [0.70, 0.02, 0.82, 0.07],
       "exp_counter": [0.83, 0.02, 0.95, 0.07]
     },
     "forbidden_keywords": ["购买", "充值", "消费", "钻石兑换", "Confirm Purchase"]
   }
   ```
   `Windows.Media.Ocr` (`zh-Hans-CN`) 可同时识别简体中文与 ASCII 英文（覆盖 `"Confirm Purchase"`），并辅以 OpenCV 数字/关键词模板兜底与正则过滤。运行中切换 `source_mode` 或点击 UI“重载模板”立即生效，UI 顶部及日志明确标记 `[MOCK]` 或 `[REAL]`。
3. **FSM 状态与 Fail-Closed 授权门禁**:
   - 状态：`IDLE` -> `CHECKING_LICENSE` -> `FINDING_WINDOW` -> `LOBBY` -> `ENTERING_QUEUE` -> `MATCHMAKING` -> `IN_BATTLE` -> `BATTLE_SETTLEMENT` -> `CLAIMING_REWARDS` -> `LOBBY`；异常分支：`HANDLING_POPUP`、`RECOVERING`、`PAUSED`、`STOPPING`、`EMERGENCY_STOPPED`、`FAULTED`。
   - **Fail-Closed 门禁**: `TaskRunner`、`FSM` 状态转移与 `InputController` 每次执行动作前强制调用 `LicenseGate.require_valid()`；未注册真实门禁时默认 `UnlicensedGate` 直接拒绝放行。仅单元测试夹具在 `TANKPILOT_ALLOW_TEST_BYPASS=1` 下显式注入 `TestBypassGate`。
4. **5 种任务模式与 R3 运行操作契约**:
   - 5 种模式：`comprehensive`、`gold_target`、`exp_target`、`daily_tasks`、`custom`。
   - **`custom` 自定义模式步骤契约**: `steps: list[{ "action": "wait_scene" | "click_roi" | "press_key" | "sleep_ms", "target": str | list[float], "timeout_ms": int }]`，执行前及执行中每步经 `safety_guard` 校验禁止命中高危关键词或危险 ROI。
   - **会话内定时启动 (`scheduled_start`)**: `{ "enabled": bool, "target_time_hhmm": "HH:MM" }`，仅在 TankPilot 主动运行期间由内存调度器轮询触发，程序退出即清除，严禁写入 Task Scheduler、注册表或后台服务。
   - **运行结束动作**: 支持桌面/应用内结束通知（Qt 系统托盘通知 + 界面横幅 + 可选提示音开关）及可选 `close_game_on_finish: bool`（仅发送安全 `WM_CLOSE` 消息并等待超时，严禁强制注入或暴力杀进程）。
5. **组合停止条件 AST**:
   - `{ "operator": "ANY" | "ALL", "conditions": [ { "type": "duration_seconds" | "max_battles" | "gold_delta" | "exp_delta" | "tasks_completed" | "end_time_hhmm", "value": ... } ] }`
6. **强制 EULA 弹窗与 8 个 UI 页面**:
   - 启动入口 `tankpilot/ui/app.py` 必须先弹出 `EulaDialog`（加载远程验签条款 -> 本地 verified cache -> 内置 `assets/TERMS_DEFAULT.md` 原文）；仅当滚动条到达底部且勾选 `我已阅读并理解上述全部风险，自愿承担由此产生的一切后果` 后启用“同意并继续”；点击“不同意并退出”或关闭按钮立即退出 `sys.exit(0)`，此时绝未启动捕获或任务线程。
   - 8 个页面：`DashboardPage`、`TasksConfigPage`、`RunControlPage`、`StatsPage`、`LogsPage`、`LicensePage`、`SettingsPage`、`AboutUpdatePage`。

---

## 5. 里程碑分工与严格不相交文件所有权（M0–M7）

> **并行与顺序硬规则**:
> 1. 同一 Milestone 内并行启动的 `teamwork_implementer` 仅可写入分配给自己的文件集合，严禁越界修改公共文件或对方目录。
> 2. **M6A 与 M6B 必须严格顺序执行**（先完成 M6A 的 `theme.py`、`viewmodels.py`、`widgets/`，再启动 M6B 的 `pages/`）。
> 3. **模型分配策略**（记录于 M0 `AGENTS.md` / `PROGRESS.md`）：核心代码开发、联调、测试与审查使用 `Gemini Neon (High)`；常规打包、文档整理与脚本辅助可使用 `Gemini Helium (Medium)`。

| Milestone | Worker ID / 角色 | 独家文件所有权（严格不相交） | 核心交付与退出门禁 |
|---|---|---|---|
| **M0** | Worker 0 (Bootstrap) | `D:\TankPilot\AGENTS.md`, `ARCHITECTURE.md`, `PROGRESS.md`, `.gitignore`, `.env.example`, `pyproject.toml`, `requirements.lock`, `.venv\`, `assets\TERMS_DEFAULT.md`, `assets\CAPTURE_CHECKLIST.md`, `tankpilot\__init__.py`, `packaging\generate_dev_keys.py`, `tests\conftest.py` | `uv` 安装 Python 3.12.16 与锁定依赖（含 PyWinRT 模块包）至 `.venv`；生成 dev PKCS#8 密钥对工具；置入 2.2 节选型结论与 R4 协议原文；`pytest --version` 就绪 |
| **M1** | Worker 1A (Core & SQLite) | `tankpilot\core\**`, `tests\unit\test_core_*.py` | SQLite 10 表迁移与 CRUD/统计/CSV；Ed25519(Base64url+PKCS#8)/CSPRNG/HMAC；DPAPI 与时钟回拨状态；`LicenseGate` 接口与 Fail-Closed 默认实现；脱敏日志轮转 |
| **M1** | Worker 1B (Mock Game) | `tankpilot\mock_game\**`, `assets\templates\mock\**`, `tests\unit\test_mock_game.py` | 独立 Mock 游戏窗口（含 `__main__.py`、4 种分辨率可切、点击/快捷键响应、弹窗/断网/关闭注入）+ Mock 模板 `manifest.json` |
| **M2** | Worker 2A (Capture & Tool) | `tankpilot\capture\**`, `tankpilot\capture_tool\**`, `tests\unit\test_capture*.py` | WGC + BitBlt 捕获与自愈；UIPI 探测；动态帧率与重复帧过滤；`TankPilot Capture` 独立 GUI 可预览/截屏/去重/导出诊断 |
| **M2** | Worker 2B (Vision & OCR) | `tankpilot\vision\**`, `assets\templates\real\**`, `tests\unit\test_vision*.py` | 1080p/1440p/4K 适配缩放；模板热加载；`Windows.Media.Ocr` (`zh-Hans-CN`) + OpenCV 数字兜底；危险关键词拦截 |
| **M3** | Worker 3A (Task Engine) | `tankpilot\engine\**`, `tests\unit\test_engine*.py`, `tests\integration\test_mock_engine_e2e.py` | FSM + 独立调度器 + `LicenseGate` 强制校验；5 种模式（含 `custom` 步骤）全通；VirtualDesk `SendInput` + UIPI 安全暂停；组合停止条件；紧急停止；异常检测；真实 psutil 资源采集 |
| **M4** | Worker 4A (CF Backend) | `backend\**` | D1 迁移（含 `device_nonces`、`manifest_payload_json`）+ Workers TS API；原子核销/重装恢复/换绑/disable/enable；PoP+Nonce 防重放；Admin 会话+CSRF+TOTP+限流+敏感响应体抑制；`wrangler dev --local` 集成测试全过 |
| **M4** | Worker 4B (Admin Web) | `admin-web\**` | Vue 3 + TS 管理后台（登录+TOTP、总览、批次、激活码生成与脱敏导出、设备与授权换绑/禁用/启用/撤销、审计、API 统计、更新与条款发布）；`npm.cmd run build` & 单测通过 |
| **M5** | Worker 5A (Client Licensing & Updater) | `tankpilot\licensing\**`, `tests\unit\test_licensing*.py`, `tests\integration\test_client_backend_e2e.py` | DPAPI 设备密钥与时钟回拨防篡改；`SignedLicenseGate` 接入；与本地 `wrangler dev` 联调激活/幂等/重装恢复/防重/换绑/disable/离线宽限/心跳停机；远程条款验签+生效时间+防回滚；独立更新 Ed25519+SHA256+防降级+`update_helper.py` 15s 健康检查与自动回滚 |
| **M6** | Worker 6A (UI Shell & EULA，先序执行) | `tankpilot\ui\theme.py`, `tankpilot\ui\viewmodels.py`, `tankpilot\ui\widgets\**`, `tankpilot\ui\eula_dialog.py`, `tankpilot\ui\main_window.py`, `tankpilot\ui\app.py`, `assets\icons\**` | Linear/Raycast 深浅色主题；冷启动强制 EULA（滚底+勾选+拒退）；主窗口导航、快捷键、结束通知与 `--post-update-check` 健康标记；授权门禁串联 |
| **M6** | Worker 6B (8 UI Pages，依赖 M6A) | `tankpilot\ui\pages\**`, `tests\unit\test_ui_*.py` | 8 个页面全部绑定真实业务逻辑与 SQLite/Engine/Licensing ViewModel，禁用态注明原因，danger 二次确认 |
| **M7** | Worker 7A (Packaging, Stress & Release) | `packaging\TankPilot.spec`, `packaging\TankPilotCapture.spec`, `packaging\TankPilot.iss`, `packaging\sign_release.py`, `packaging\build_portable.ps1`, `packaging\build_installer.ps1`, `scripts\**`, `tests\integration\test_packaging_and_update.py`, `D:\TankPilot\release\**` | `PyInstaller --onedir` 打包客户端与采集工具；生成 `TankPilot.iss` 与便携测试 ZIP + SHA-256 + Ed25519 `update_manifest.json`；完成 60-120s 短时压测与覆盖升级/回滚/卸载实测；交付 30m/8h 压测脚本；整理 `D:\TankPilot\release` |

---

## 6. 全量验证与验收矩阵

| 类别 | 覆盖点 | 超时预算 | 目标标注规则 |
|---|---|---|---|
| **单元测试 (`scripts/run_unit_tests.ps1`)** | Core/Crypto/DPAPI/SQLite/LicenseGate；Capture/Vision/WinRT OCR；FSM/5模式/停止AST/异常/DPI坐标/UIPI/安全拦截；Licensing/Terms/Updater；UI EULA/8页控件状态；Backend Crypto/TOTP/Admin Web | 单项 `≤ 30s` | Mock/离线单测标 `模拟环境测试通过`；本地真实 WinRT OCR / DPAPI / WGC 测试标 `真实环境测试通过` |
| **冒烟测试 (`scripts/run_smoke.ps1`)** | 启动 Mock 窗口 -> 冷启动拒绝协议退出 -> 同意协议 -> 本地 `wrangler dev --local` 激活 -> 运行 1 个任务模式闭环 -> SQLite 落库校验 | `≤ 30s` | 桌面+本地Worker联调标 `模拟环境测试通过`（注明游戏画面为 Mock，授权服务端为本地 Wrangler D1） |
| **安全与越权专项集成测试** | 激活码并发双花(`409`)、PoP Nonce 重放(`401`)、Device-Id/Key 冲突(`403`)、跨设备复制目录失效、重装恢复上限(`403`)、DPAPI 时钟回拨拒载、撤销/禁用/换绑后心跳立即停机、24h 离线宽限边界、Admin 未登录(`401`)/缺 CSRF(`403`)/缺或错 TOTP 拒载、Update 篡改/降级拒绝与 15s 健康失败自动回滚 | 单项 `≤ 30s` | 实测通过后附命令与 HTTP/异常结果 |
| **短时压测与资源基线 (`scripts/run_short_stress.ps1`)** | Mock 窗口下持续运行 60–120 秒，采样 RSS 内存、句柄数、CPU、FPS、OCR 延迟与诊断图配额，断言无异常泄漏与无界增长 | `60–120s` | `模拟环境测试通过` |
| **长时压测脚本交付 (`scripts/stress_30m.ps1`, `stress_8h.ps1`)** | 可手动一键独立运行，输出 CSV 时序指标（CPU/内存/句柄/FPS/延迟/成功率） | 手动 30m / 8h | 交付脚本并运行短程校验，30m/8h 全程标注 `未执行测试`（待人工/长测执行） |
| **打包与安装生命周期测试** | `PyInstaller --onedir` 生成便携包 -> 临时独立目录解压启动 -> EULA -> 本地激活 -> 覆盖升级保留配置（含失败自动回滚验证） -> 卸载清理；检测 `ISCC.exe` 缺失并如实声明 | 构建 `≤ 20m` | 便携包与本地安装模拟流标 `真实环境测试通过`（本机实测启动与升级）；Inno Setup EXE 编译因缺 `ISCC.exe` 标 `外部条件阻塞`；线上 Cloudflare 部署因无 Token 标 `外部条件阻塞` |
字面原文见下，记录在第 12 节末尾截断。执行优先级为用户最新指令、V3.1 原文、工程规格。旧团队分工仅作历史参考。
# TankPilot (巅峰坦克助手) 完整软件开发任务书 V3.1

## 1. 角色与执行模式
你是本项目的首席架构师、Windows 客户端开发、CV 工程师、后端工程师、UI/UX 设计师、安全及测试工程师。
- **交付目标**：交付真实可运行、可安装、可分发、可授权管理的完整软件产品，严禁仅输出开发计划、示例代码、静态外壳或虚假功能。
- **执行模式**：**一次授权、分阶段自主执行、持久化进度**。除不可逆操作、外部账户授权、付费服务、敏感权限或必须由用户完成的游戏操作外，禁止在阶段间停顿等待确认。
- **阻塞策略**：遇到外部条件阻塞时，记录阻塞项并立即并行/顺延推进其他独立模块，严禁停止整个项目。
- **目录保护**：若 `D:\TankPilot` 已存在文件，必须先检查现有内容，严禁擅自删除或覆盖已有工作。

---

## 2. 项目基础配置
- **软件名称**：TankPilot / 巅峰坦克助手（简体中文）
- **项目目录**：`D:\TankPilot`（所有项目文件集中于此，严禁修改其他项目）
- **发布目录**：`D:\TankPilot\release`
- **目标平台**：Windows 11 x64（独立桌面应用，EXE 安装包分发）
- **目标游戏**：巅峰坦克电脑版
- **开发机环境**：AMD Ryzen 7 9800X3D / RTX 5070 Ti 16GB / 32GB DDR5
- **运行兼容要求**：兼容普通 Windows 游戏电脑，不得强制依赖开发机同级硬件或 NVIDIA 高端显卡。
- **离线/联网边界**：运行时**严禁依赖任何外部 LLM**（无 API Key、无 Token 消耗）。仅授权验证、协议条款更新、软件更新允许联网；核心视觉识别与任务逻辑全部本地运行。

---

## 3. 技术架构与环境隔离

### 3.1 推荐技术栈（可基于真实测试调整，须在 `ARCHITECTURE.md` 记录理由）
| 模块 | 技术选型与硬约束 |
| :--- | :--- |
| **Python 环境** | Python 3.12 x64（或验证兼容版本）；**所有依赖必须隔离安装在 `D:\TankPilot\.venv`，严禁污染系统全局环境** |
| **桌面 UI** | PySide6 |
| **画面捕获** | Windows Graphics Capture (WGC) 或经验证的受支持 Windows 接口 |
| **图像/计算** | OpenCV + NumPy |
| **本地 OCR** | 轻量、准确、可离线运行的本地方案 |
| **任务调度** | 有限状态机 (FSM) + 独立任务调度器 |
| **本地存储** | SQLite |
| **密码学** | `cryptography` 等成熟标准库（严禁自研加密算法） |
| **授权后端** | Cloudflare Workers + Cloudflare D1 |
| **管理后台** | Vue 3 + TypeScript（Cloudflare Pages 部署） |
| **客户端打包** | `PyInstaller --onedir` + `Inno Setup`（Nuitka 仅作后续可选优化） |
| **更新校验** | HTTPS + 独立 Ed25519 数字签名 + SHA-256 哈希校验 |

### 3.2 最小依赖与解耦原则
- **禁止过度依赖**：初期严禁强制引入 YOLO、TensorRT、CUDA Toolkit、ONNX Runtime、大型深度学习框架或本地大模型。仅在传统 CV 经实测无法满足需求时再评估引入，且必须提供普通电脑兼容方案。
- **强制模块解耦**：清晰划分为：桌面客户端、窗口捕获、视觉识别、任务引擎、运行统计、授权客户端、授权服务端、管理员后台、更新模块、素材采集工具、构建与测试工具。UI 不得承担复杂业务逻辑；游戏适配与授权/统计/安装彻底解耦。

---

## 4. 开源项目定向调研（硬上限约束）
- **优先参考**：`ok-oldking/ok-script`、`ok-oldking/ok-wuthering-waves`、`LmeSzinc/AzurLaneAutoScript`
- **按需补充参考**（仅遇具体技术问题时定向检索）：`babalae/better-genshin-impact`、`LmeSzinc/StarRailCopilot`、`MaaXYZ/MaaFramework`
- **调研重点**：Windows 窗口捕获、图像/模板匹配架构、本地 OCR 集成、分辨率/DPI 适配、状态机与调度、长时稳定性、异常恢复、资源管理、桌面 UI 架构、打包与更新机制。
- **硬上限规则**：
  1. 严禁仅看 README 选型，也严禁通读全仓。使用定向检索、浅克隆或稀疏检出。
  2. **累计最多读取 12 个核心源码文件**，记录版本号/Commit 及关键路径，在 `ARCHITECTURE.md` 输出 **不超过 1500 字的选型结论**后，**立即停止调研并开始编码**。

---

## 5. 客户端功能规格

### 5.1 独立素材采集工具 (`TankPilot Capture`)
缺少真实游戏素材时，严禁盲写识别坐标、伪造截图或虚构识别准确率。优先开发独立采集工具：
- **功能**：自动发现/手动选择游戏窗口、实时预览、手动截图、用户可控的定时截图、原始分辨率保存、分类与标签、本地目录管理、重复截图过滤、捕获性能统计、诊断信息导出。
- **无真机素材兜底方案**：所有素材默认仅存本地不上传。缺少真实游戏截图时，开发**独立模拟环境（Mock 游戏窗口）**完整验证视觉识别、状态机与任务引擎；真实游戏模板与坐标留出可热加载配置目录。清晰标注模拟素材与真实素材，集中列出待用户采集的画面清单。

### 5.2 游戏识别模块
- 自动发现游戏窗口、窗口状态检测、实时画面捕获、窗口尺寸与 DPI 自适应。
- 适配常见分辨率（1080p / 1440p / 4K）及窗口化、无边框窗口模式（严禁将未测模式标为已支持）。
- 界面识别、关键文字/数字 OCR、任务状态识别、置信度管理、未知界面检测、捕获失败检测、识别性能统计。
- **安全兜底**：置信度不足或遇到未知界面时，默认暂停或安全停止，严禁盲目点击。

### 5.3 模块化任务引擎与运行控制
- **5 种任务模式**（每种拥有独立配置、状态管理、停止条件与统计数据；在 Mock 环境中全部完整跑通，严禁空接口）：
  1. 综合任务模式
  2. 金币目标模式
  3. 经验目标模式
  4. 日常任务模式
  5. 自定义任务模式
- **运行控制**：一键启动、暂停/继续、正常停止、紧急停止（立即中断所有待执行操作并释放输入控制状态）。
- **停止条件与组合**：指定运行时长、目标场次、金币目标、经验目标、任务完成条件、指定结束时间；支持多条件组合（任一满足停止 / 全部满足停止）。
- **辅助控制**：定时启动（仅在软件主动运行期间生效，严禁创建开机自启或隐藏后台服务）、配置方案保存与切换、运行结束通知、可选运行结束后关闭游戏。

### 5.4 异常处理与运行统计
- **异常处理**：检测进程退出、窗口丢失、网络异常、未知弹窗、长时间无进展、重复失败；具备超时管理、有限次数重试（严禁无限循环）、异常自动暂停、连续失败安全停止、本地诊断截图（用户可关闭）。
- **操作禁令**：严禁未经授权自动输入账号密码；严禁自动执行付费、充值、购买等不可逆操作。
- **运行统计**（全部源自真实 SQLite 记录，无数据显示“暂无数据/不可用”，模拟数据明确标记）：当前状态与任务、累计时长、完成场次、成败次数、金币/经验变化、每小时平均收益、任务进度、历史记录、日/周/月统计、CSV 导出、CPU/GPU/内存占用、捕获帧率、识别延迟。

### 5.5 桌面 UI/UX 设计
- **视觉体系**：参考 Linear / Raycast 的现代极简专业风格；支持深/浅色模式；清晰中文字体；支持 Windows 高 DPI 缩放与不同窗口尺寸自适应；避免廉价游戏辅助风、过度渐变、霓虹灯、无意义卡片堆砌和 AI 生成感。
- **必备 8 个页面**：
  1. 总览仪表盘（突出运行状态、任务进度、剩余时间、完成场次、收益与核心操作按钮）
  2. 任务与模式配置
  3. 运行控制
  4. 数据统计
  5. 实时日志
  6. 授权管理
  7. 软件设置
  8. 关于与更新
- **交互硬要求**：严禁静态 UI，所有可用控件必须绑定真实业务逻辑；未实现/不可用功能须明确禁用并注明原因；不阻塞 UI 主线程；危险操作须二次确认；支持常用快捷键与清晰中文错误提示。

### 5.6 启动前强制用户协议与免责声明
- **强制拦截机制**：
  - 每次冷启动进入主界面及任何核心功能前强制弹窗，**不提供“不再提示”**。
  - 完整展示正文并支持滚动；提供复选框：`我已阅读并理解上述全部风险，自愿承担由此产生的一切后果`。
  - 默认禁用“同意并继续”按钮；**仅当滚动至底部且勾选复选框后**才启用。
  - 点击“不同意并退出”或关闭弹窗时，立即安全退出，严禁启动捕获或业务线程。
  - 本地 SQLite 记录同意时间戳、条款版本号及正文摘要（不上传服务端）。
- **条款远程更新**：支持管理员后台配置版本号、正文、生效时间、发布状态及历史版本；客户端通过 HTTPS 拉取并校验签名/完整性，断网回退至最近验证缓存或内置默认版；**严禁渲染远程 HTML 或执行脚本**。
- **内置默认正文（原样内置）**：
> **《TankPilot 用户服务协议与全面免责声明》**
>
> **重要提示：在点击“同意并继续”或使用本软件前，请您务必审慎阅读并充分理解以下全部内容。您一旦点击同意或开始使用本软件，即视为您已完全接受本协议的全部约束，并自愿承担由此产生的一切后果。**
>
> **一、软件性质与“按现状”提供**
> 1. 本软件（TankPilot）仅为本地辅助工具，严格按“现状（AS IS）”及“现有可用（AS AVAILABLE）”状态提供。
> 2. 开发者不对本软件的准确性、稳定性、连续性、安全性、兼容性、无错误、无漏洞、不中断、不侵权或适用于任何特定目的作出任何明示或默示的保证与承诺。
>
> **二、全面风险告知与自担声明**
> 您充分知悉并同意，使用本软件存在包括但不限于以下全部风险，且**一切风险及后果均由您本人独立承担**：
> 1. **游戏账号与虚拟财产风险**：本软件涉及对第三方客户端的画面识别与自动化交互，可能违反目标游戏或第三方平台的用户协议、行为准则及反作弊机制。使用本软件可能导致您的游戏账号被警告、禁言、限制功能、扣除/清空虚拟货币与道具、回档、临时封禁或永久封禁，且无法申诉或恢复。
> 2. **误操作与收益不确定风险**：受分辨率、DPI、界面改动、网络波动、弹窗干扰或识别误差影响，软件可能出现误点击、非预期消耗/购买道具、异常退出对局等行为。软件不保证任何胜率、金币、经验或其他收益结果。
> 3. **系统与硬件风险**：因游戏更新、Windows 系统更新、驱动程序冲突、安全软件拦截或硬件负载，可能导致软件崩溃、游戏闪退、系统异常、数据丢失或硬件损耗。
> 4. **网络与授权中断风险**：因服务器维护、网络波动、不可抗力、设备变更或授权到期/撤销导致的服务中断或功能停用。
>
> **三、最大程度责任豁免与赔偿上限**
> 1. 在适用法律允许的最大范围内，无论基于合同、侵权（包括过失）、严格责任或其他任何法律理论，开发者及其关联方均不对您或任何第三方因使用或无法使用本软件而产生的任何**直接、间接、附带、特殊、惩罚性或后果性损失**承担任何赔偿责任，包括但不限于：游戏账号损失、虚拟财产损失、数据丢失、利润损失、时间成本、设备损坏或其他无形损失。
> 2. 在任何情况下，若经有管辖权的司法机关最终生效裁决认定开发者需承担赔偿责任的，**开发者的累计最高赔偿总额在任何情况下均不超过您在引发争议前 30 日内就本软件实际支付的授权费用（若为免费使用，则赔偿上限为人民币 0 元）**。
>
> **四、用户兜底赔偿**
> 如因您使用本软件引发任何第三方索赔、纠纷或损失，导致开发者面临任何索赔、诉讼、处罚、律师费或其他损失的，您同意独立承担全部责任，并向开发者全额赔偿因此产生的一切直接与间接损失。
>
> **五、服务变更、中断与随时终止权**
> 1. 开发者保留随时修改、暂停、限制或永久终止本软件全部或部分功能（包括但不限于因目标游戏更新、反作弊升级、技术架构调整或运营决策）的权利，且无需事先通知，亦不构成违约。
> 2. 因上述原因导致软件无法继续使用或部分功能失效的，已核销的激活码及已支付的授权费用不予退还。
>
> **六、条款可分割性与更新**
> 1. 若本协议中的任何条款被认定为无效或不可执行，该条款应在允许的最大范围内按最接近原意的方式解释，且**不影响本协议其余条款的效力与可执行性**。
> 2. 开发者有权随时更新本协议，软件在每次启动时均会展示最新版本，您继续使用即视为接受更新后的全部条款。

---

## 6. 授权系统、设备绑定与管理员后台

### 6.1 激活码与设备绑定
- **激活码**：密码学安全随机数生成（熵 ≥ 128 位）；一码一用、原子化防并发重复核销；支持天/周/月/季/年/永久/自定义期限（激活后起算）；支持批量生成、批次备注、撤销与禁用。日志严禁记录明文激活码；服务端保存安全摘要或服务端密钥 HMAC，明文仅生成时展示/导出。
- **激活幂等性**：若服务端已核销但因网络中断未返回，同一设备合法重试须恢复原授权，但严禁不同设备共享同一码。
- **设备绑定**：一机一码；基于设备密钥对 + 最小化非敏感设备标识（不上传原始硬件序列号及无关隐私）；使用 Windows DPAPI（或经验证的系统保护机制）存储设备私钥，TPM 可选不强制。普通系统更新不失效；同机重装支持合理恢复，密钥丢失走管理员审核恢复；换机需管理员受控换绑且原设备立即失效；复制软件目录/授权文件到他机无效。

### 6.2 Ed25519 授权签名与验证策略
- **密钥隔离**：服务端持有私钥，客户端仅内置公钥；严禁将服务端私钥、管理员密钥或数据库密钥写入客户端、安装包或 Git。开发密钥与正式密钥严格隔离。
- **凭证载荷**：授权唯一 ID、设备公钥/摘要、授权类型、签发时间、到期时间、离线凭证到期时间、撤销/授权版本号、Ed25519 签名。
- **验证规则**：
  - 未激活禁止启动核心功能；校验必须贯穿 UI、任务引擎及底层执行入口，严禁仅隐藏按钮。
  - 以服务端时间为准；服务端校验设备密钥持有证明；激活接口具备限流与防爆破。
  - 默认参数：在线轮询间隔 15 分钟，离线宽限上限 24 小时（不得超过实际到期时间）。授权失效立即安全停止核心功能，断网给予清晰提示。

### 6.3 Web 管理员后台 (Vue 3 + TS + Cloudflare Workers/D1/Pages)
- **功能全集**：管理员登录 + MFA、授权总览、激活码批量生成/列表/筛选/有效期配置、激活记录、已绑定设备管理、授权撤销/延期/换绑、批次管理、数据导出、操作审计日志、API 请求统计、软件版本/更新公告/下载链接管理、用户条款版本与正文管理。
- **认证与安全（本地与线上行为一致）**：
  - 采用**服务端内置管理员账号体系**（密码安全哈希 + HttpOnly Token/Session + TOTP 动态口令），确保本地 `wrangler dev --local` 完整跑通；Cloudflare Access 仅作线上可选附加层。
  - 所有接口必须在服务端鉴权；具备会话过期、登录限流、输入校验、CSRF 防护、安全响应头、敏感操作二次确认与审计日志；严禁硬编码或默认弱密码；严禁收集用户游戏账密或聊天记录。
- **本地开发策略**：缺少 Cloudflare API Token / Account ID 时，使用本地 `wrangler dev --local` 与本地 D1 完成全部开发、联调、测试及部署脚本，未经授权严禁部署线上资源。

---

## 7. 打包分发与自动更新

### 7.1 安装包规范 (`PyInstaller --onedir + Inno Setup`)
- **要求**：免安装 Python、含全部运行依赖、可选安装目录/桌面快捷方式、开始菜单入口、正常卸载、覆盖升级保留用户配置、版本管理、输出 SHA-256 校验值与更新日志、控制体积。
- **权限与数据路径**：优先无需管理员权限安装；用户数据存储在标准 Windows 用户数据目录（如 `%APPDATA%` / `%LOCALAPPDATA%`），严禁依赖安装目录写入权限。
- **构建容错**：同一构建错误最多针对性修复 3 次；单次打包初始超时 20 分钟；若 Inno Setup 暂不可用，可先交付便携运行目录/ZIP 测试包但须明确标注，不得冒充正式 EXE 安装包。

### 7.2 自动更新机制
- 使用**独立于授权系统的 Ed25519 密钥对**签发更新清单（含版本、渠道、下载地址、文件大小、SHA-256、发布时间、兼容性）。
- 客户端支持稳定版/测试版渠道、主动检测与日志展示；下载前校验来源，下载后严格校验签名、大小与 SHA-256，校验失败或非法降级立即拒绝。
- 更新失败支持回滚且不破坏用户配置；严禁未经用户同意静默安装。
- **商业签名说明**：Windows Authenticode 商业签名非首次交付强制要求，不因此阻塞开发，在说明文档中注明可能触发 SmartScreen 提示即可。

---

## 8. 工程红线、性能与持久化机制

### 8.1 技术实现与安装行为红线
- **技术边界**：严格基于画面捕获、本地 CV 与常规桌面交互。**严禁**：游戏内存读写/修改、DLL/驱动/内核级注入、反作弊绕过、网络协议截获/篡改、未授权访问游戏服务器、采集游戏账密、隐藏运行行为、未授权上传画面或隐私数据。
- **安装行为禁令**：**严禁**：开机自启、静默捆绑软件、广告、无法退出的后台常驻、修改浏览器/代理/DNS/网络配置、修改 Windows Defender 或添加杀软排除项、禁用系统安全功能、安装未授权服务/驱动、擅自重启电脑。

### 8.2 性能要求
- 空闲低占用；按任务状态动态调整捕获帧率，避免无意义高频截图与持续满载 GPU；避免影响游戏帧率、内存持续增长及 UI 阻塞；支持低资源模式、本地日志轮转与诊断截图空间上限。所有数据须真实测量，不可用项标记“不可用”。

### 8.3 上下文持久化（严格精简为 3 个核心文件）
在 `D:\TankPilot` 根目录维护以下 3 个文件，禁止制造大量重复文档：
1. `AGENTS.md`：长期开发规则、目录约定与技术红线。
2. `ARCHITECTURE.md`：开源调研结论（≤1500字）、技术架构、接口规范与关键决策。
3. `PROGRESS.md`：M0–M7 任务清单、当前进度、阻塞项（问题/已尝试方案/影响/外部条件/下一步）、真实测试记录与恢复指南。

- **检查点机制**：每完成一个独立模块，立即更新 `PROGRESS.md`、执行对应测试并创建 Git Commit。上下文将尽或会话结束前必须保存当前进度与下一步指令；新会话优先读取上述 3 文件与 `git status`，不得重复已完成工作或无故重写已通过测试的模块。
- **失败熔断**：同一问题最多进行 3 次有新依据的针对性修复，严禁死循环执行相同失败命令；超限后切替代方案或记入阻塞并继续其他模块。
- **环境变量**：提供 `.gitignore` 与 `.env.example`，严禁提交真实密钥，锁定所有依赖版本。

---

## 9. 分阶段执行路线图 (M0 - M7)
1. **M0 初始化与定向调研**：检查环境与目录 -> 初始化 Git 与 `D:\TankPilot\.venv` -> 创建 3 个持久化文件 -> 完成 ≤12 文件的开源定向调研与技术选型。
2. **M1 捕获与素材工具**：开发 `TankPilot Capture`、验证 WGC 捕获与分辨率/DPI 适配、构建素材目录管理与基础视觉识别。
3. **M2 核心任务引擎**：开发 FSM 状态机、调度器、5 种模式、多组合停止条件、异常管理与 SQLite 统计系统，并在 Mock 游戏窗口中完整跑通。
4. **M3 桌面客户端**：构建深/浅色商业级 UI、8 个完整页面、启动前强制协议弹窗、业务全链路绑定与 UI 交互测试。
5. **M4 授权服务与管理后台**：开发 Cloudflare Workers API、D1 迁移脚本、激活码原子核销与幂等、DPAPI 设备绑定、Ed25519 签发/撤销/换绑、内置 TOTP 认证的 Vue 3 后台，完成 `wrangler dev --local` 全链路联调与安全测试。
6. **M5 更新与打包**：开发 Ed25519 更新校验与回滚机制、构建 `PyInstaller --onedir` 与 `Inno Setup` EXE 安装包、产出部署与发布脚本。
7. **M6 集成测试与修复**：执行单元测试、集成测试、授权安全测试、60–120 秒短时压测，修复问题并验证本机安装、启动、条款确认、授权、覆盖升级与卸载。
8. **M7 真机适配与长时压测准备**：完善真实游戏模板热加载规范、提供 30 分钟/8 小时一键长时压测脚本，整理 `D:\TankPilot\release` 最终交付物。

---

## 10. 测试矩阵与验收标准
- **必测项**：条款强制弹窗/拒绝退出/版本更新；激活码有效/无效/重复/并发/幂等；跨设备复制授权拒绝/过期/撤销/换绑/离线宽限；断网/服务端不可用/后台接口越权与 TOTP 校验；游戏窗口关闭/画面识别/分辨率适配/停止条件组合/紧急停止；配置保存/数据库异常/资源增长；安装包安装/更新包签名与篡改拒绝/覆盖升级/卸载。
- **自动化测试时限（防终端超时）**：
  - **Agent 自动执行**：单元测试单项超时 30 秒；冒烟测试 30 秒；压力与资源增长检查限定 **60–120 秒**；并发核销用自动化脚本验证。
  - **交付长时脚本**：提供独立的 30 分钟与 8 小时一键压测脚本（自动记录 CPU/内存/GPU/错误数，支持超时与紧急停止）由用户手动运行，Agent 不在终端挂机等待。短时测试不得宣称已彻底排除长期内存泄漏。
- **三级安装验证**：一级（必做）当前开发机全流程验证；二级（若可用）独立临时目录/已有 Windows Sandbox；三级（交付后由用户执行）全新虚拟机或他机。严禁擅自开启 Windows 功能或重启电脑。
- **测试真实性标注**：每项测试必须如实标记为 `真实环境测试通过` / `模拟环境测试通过` / `测试失败` / `未执行测试` / `外部条件阻塞`，附实际命令与结果，严禁造假。

---

## 11. 最终交付物与汇报要求
- **发布目录 `D:\TankPilot\release`**：完整源码（客户端、Capture 工具、授权服务端、管理后台）、Windows EXE 安装包与便携运行版（附 SHA-256）、D1 迁移与 Cloudflare 部署脚本、更新配置、构建脚本、一键长时压测脚本、核心文档（`AGENTS.md`、`ARCHITECTURE.md`、`PROGRESS.md`、`README.md` 含使用/管理/部署及已知问题）。未完成真机素材适配或线上部署的版本明确标记为 Alpha/Beta/RC。
- **最终中文汇报必含内容**：已完成功能、真实测试 vs 模拟测试结果、未完成项及原因、安装包路径、管理后台与授权服务本地/线上使用与部署方式、用户后续待办清单（真机截图采集、Cloudflare 凭证配置等）及优化建议。

---

## 12. 立即执行指令
现在立即开始执行开发任务，**不要仅回复开发计划**：
1. 检查本机环境与 `D:\TankPilot` 现有目录状态；
2. 初始化 Git 仓库与 `D:\TankPilot\.venv` 虚拟环境；
3. 创建 `AGENTS.md`、`ARCHITECTURE.md`、`PROGRESS.md`；
4. 按 M0 -> M7 顺序自主推进全部可执行阶段，直至产出当前条件下真实
