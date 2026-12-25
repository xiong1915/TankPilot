# TankPilot 系统架构设计 (`ARCHITECTURE.md`)

> **版本基线**: `v0.1.0-alpha.1` (`VERSION_CODE = 100`)  
> **目录边界**: `D:\TankPilot`（交付目录 `D:\TankPilot\release`）

---

## 1. 开源定向调研（12/12 核心源码文件）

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

## 开源定向调研与技术选型结论

为确保 TankPilot 在普通 Windows 11 x64 电脑上低开销、零深度学习重依赖稳定运行，项目对 `ok-oldking/ok-script`、`ok-oldking/ok-wuthering-waves` 与 `LmeSzinc/AzurLaneAutoScript` 共 12 个核心源码文件完成定向调研，选型结论如下：

1. **画面捕获与窗口管理**：采纳 `ok-script` 的 **WGC 为主、Win32 `BitBlt/PrintWindow` 为备** 的双栈架构。通过 `Direct3D11CaptureFramePool` 单帧请求-等待模型抓取客户区帧，`ContentSize` 变化重建帧池并以代际计数丢弃陈旧帧；内置纯色/黑屏检测与退避重连，退出时加锁释放 D3D/GDI 句柄。**拒绝**强改游戏窗口样式、扫描 `UserAssist` 注册表及闭源原生扩展。
2. **DPI / 分辨率适配与模板识别**：采纳 `ok-script` 与 `ALAS` 结合的**归一化参考坐标系 + 多通道模板匹配**。所有 ROI 基于 `1920×1080`（16:9）定义，1440p/4K 经 `cv2.INTER_AREA` 缩放后执行 `TM_CCOEFF_NORMED` 匹配并映射回原坐标；结合亮度/Otsu 二值化懒加载缓存并避开悬停变形按钮。仅在实测通过的窗口化/无边框模式标注支持，未测模式（如独占全屏）标为不支持。
3. **轻量离线 OCR（零 ONNX / YOLO / CUDA）**：**拒绝** PaddleOCR、ONNX Runtime 与 YOLO 路径，采用 **Windows 11 原生 `Windows.Media.Ocr`（`zh-Hans-CN`）** 为主，**确定性 OpenCV 数字模板匹配**为金币/经验/倒计时高速兜底。
4. **状态机、调度器与安全护栏**：采纳独立执行器线程与 `ALAS` 双重计时器 `Timer(limit, count)`（防单帧耗时误判超时），吸收不可逆操作关键词护栏（拦截购买/充值/消耗/兑换），并实现紧急停止（立即清空输入队列并抬键）与授权门禁。
5. **UI 解耦与诊断**：通过 PySide6 信号槽解耦后台线程与 GUI 主线程；保留最近稳定帧并在异常暂停/安全停止时按用户开关落盘带磁盘配额的本地诊断图与轮转日志，绝不自动上传。

---

## 2. 总体系统架构

```text
+-------------------------------------------------------------------+
|                   TankPilot Desktop Client (Python 3.12)          |
|                                                                   |
|  [UI Layer: PySide6 (Linear/Raycast)]                             |
|    Cold-Start EulaDialog -> MainWindow (8 Pages) <-> ViewModels   |
|                                      |                            |
|  [Core & Licensing]                  v                            |
|    SignedLicenseGate (Fail-Closed) <-+-> TaskRunner + FSM (5Modes)|
|    DPAPI DeviceKey + ClockState          |        |               |
|    SQLite WAL (Stats/Consent/Cache)      v        v               |
|                                    Vision/OCR   InputController   |
|                                    (WinRT OCR   (VirtualDesk      |
|                                     + OpenCV)    SendInput + UIPI)|
|                                          ^                        |
|                                    CaptureManager (WGC / BitBlt)  |
+------------------------------------------+------------------------+
                                           | (HTTPS + PoP + Ed25519)
                                           v
+-------------------------------------------------------------------+
|        Cloudflare Workers + D1 Backend & Vue 3 Admin Console      |
|  - /api/v1/client/* (activate, heartbeat, terms, updates)         |
|  - /api/v1/admin/*  (HttpOnly Session + CSRF + TOTP + Audit)      |
+-------------------------------------------------------------------+
```

### 模块职责划分
- `tankpilot/core/`: 目录解析（支持环境变量测试隔离）、配置、脱敏日志轮转、Ed25519/CSPRNG/HMAC 密码学工具、Windows DPAPI 与时钟回拨防护、`LicenseGate` 协议与 `UnlicensedGate` 默认拒绝实现、SQLite WAL 迁移与统计仓库。
- `tankpilot/mock_game/`: 独立 Mock 游戏窗口，支持 `1280x720`/`1920x1080`/`2560x1440`/`3840x2160` 切换、真实点击与快捷键响应、故障/弹窗/断网注入，配合 `assets/templates/mock/` 完整驱动视觉与任务测试。
- `tankpilot/capture/` & `tankpilot/capture_tool/`: WGC 主捕获 + BitBlt 回退、窗口发现、UIPI 检测、动态 FPS 调节、dHash 去重及独立素材采集工具 `TankPilot Capture`。
- `tankpilot/vision/`: 1080p/1440p/4K 缩放适配、`mock`/`real` 模板热加载、`Windows.Media.Ocr` (`zh-Hans-CN`) + OpenCV 数字兜底、高危词安全拦截器。
- `tankpilot/engine/`: FSM 状态机、5 种任务模式、组合停止条件 AST、双重计时器、VirtualDesk `SendInput`、异常检测与真实 `psutil` 性能采样。
- `tankpilot/licensing/`: DPAPI 设备私钥与非敏感指纹、Ed25519 凭证校验（15m 轮询 / 24h 离线宽限）、远程条款验签与缓存回退、独立 Ed25519 更新验签 + `update_helper` 15s 健康检查与回滚。
- `tankpilot/ui/`: Linear/Raycast 风格深浅色主题、冷启动强制 EULA 弹窗、主窗口与 8 个真实业务页面。
- `backend/` & `admin-web/`: Cloudflare Workers + D1 授权服务（原子核销、PoP + Nonce 防重放、受控换绑/重装恢复、TOTP 管理端）与 Vue 3 + TypeScript 管理后台。

---

## 3. 密钥隔离矩阵与编码规范

跨 Python `cryptography` 与 Cloudflare Workers WebCrypto 的所有 Ed25519 公钥与签名统一采用 **Base64url 无填充（RFC 4648 §5）**；服务端及离线签名私钥统一采用 **PKCS#8 DER Base64url（无填充）**；`device_public_key_sha256` 定义为 `SHA256_HEX(raw_32B_ed25519_public_key)`。

| 密钥用途 | 算法与格式 | 持有方 / 环境变量 | 隔离边界 |
|---|---|---|---|
| 授权凭证签发 | Ed25519 (`PKCS#8 DER`) | 后端 `LICENSE_SIGNING_PRIVATE_KEY_PKCS8_B64`；客户端 `LICENSE_PUBLIC_KEY_B64` | `dev` 与 `prod` 严格隔离；客户端永不持有私钥 |
| 自动更新签发 | Ed25519（独立 `PKCS#8 DER`） | 离线发布 `UPDATE_SIGNING_PRIVATE_KEY_PKCS8_B64`；客户端 `UPDATE_PUBLIC_KEY_B64` | 独立于授权与条款密钥；更新私钥不进服务端或客户端 |
| 用户条款签发 | Ed25519（独立 `PKCS#8 DER`） | 后端 `TERMS_SIGNING_PRIVATE_KEY_PKCS8_B64`；客户端 `TERMS_PUBLIC_KEY_B64` | 仅校验 Ed25519 + `content_sha256`，严禁执行远程 HTML/JS |
| 激活码摘要 | HMAC-SHA256 | 后端 `ACTIVATION_CODE_HMAC_KEY` | 数据库仅存 `code_hmac` 与前4位掩码，日志脱敏屏蔽明文 |
| 管理员敏感加密 | AES-GCM | 后端 `ADMIN_DATA_KEY` | 加密存储管理员 `totp_secret_enc` |
| 设备本地密钥 | Ed25519 + Windows DPAPI | `%LOCALAPPDATA%\TankPilot\identity\device.dpapi` | DPAPI 绑定当前 Windows 用户与本机，跨机复制无效 |

---

## 4. DPI / UIPI 坐标链路与核心数据流

### 4.1 Per-Monitor V2 DPI 与 UIPI 输入坐标链
1. **视觉归一化**: 模板与 ROI 在 `manifest.json` 中以 `1920x1080` (16:9) 归一化坐标 `[x1, y1, x2, y2]` 定义；仅支持实测通过的 `1920x1080`、`2560x1440`、`3840x2160` 窗口化/无边框模式，非 16:9 或独占全屏直接标记 `unsupported` 并安全暂停。
2. **客户区到虚拟桌面映射**: 识别命中的客户区物理像素 `(px, py)` -> `ClientToScreen(hwnd, (px, py))` 得虚拟桌面物理像素 `(sx, sy)` -> 读取 `SM_XVIRTUALSCREEN / SM_YVIRTUALSCREEN / SM_CXVIRTUALSCREEN / SM_CYVIRTUALSCREEN` 归一化为 `[0, 65535]` -> 调用 `SendInput(MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK)`。
3. **UIPI 安全边界**: 若目标进程权限/完整性级别高于助手导致 `SendInput` 返回 `0` 或句柄检测触发 `ERROR_ACCESS_DENIED (5)`，立即安全暂停并输出中文提示，严禁提权绕过。

### 4.2 核心运行与授权数据流
1. **冷启动强制协议流**: `ui/app.py` -> 拉取远程签名条款（失败回退至本地已验签 `terms_cache` -> 再回退至内置 `assets/TERMS_DEFAULT.md`）-> `EulaDialog`（滚动到底部 + 勾选确认 -> 写入本地 SQLite `consent_records`；拒绝/关闭则立即 `sys.exit(0)`，不启动任何捕获或后台线程）。
2. **授权 Fail-Closed 流**: 设备本地生成 DPAPI 保护的 Ed25519 设备密钥 -> 带 PoP 头（`X-Device-Id`, `X-Device-Public-Key`, `X-Device-Timestamp`, `X-Device-Nonce`, `X-Device-Signature`）调用 `/api/v1/client/activate` 或 `/heartbeat` -> 服务端 D1 原子校验并签发 Ed25519 凭证 -> 客户端校验签名、`clock_state.dpapi` 时钟防回拨与 24h 离线宽限 -> `SignedLicenseGate.require_valid()` 放行 `TaskRunner`、`FSM` 与 `InputController`。
3. **任务与统计流**: `CaptureManager` -> `VisionRecognizer`（场景 + OCR + `safety_guard`）-> `FSM` 驱动 5 种模式 -> 结束/异常时事务写入 SQLite `run_sessions` / `battle_records` / `daily_mode_stats` / `diagnostic_records`。

## 构建与交接边界
源码和测试由 Git 管理。dist 是 PyInstaller 工作输出，release 是独立快照。只有从 ZIP 解压后验证主程序、采集器、更新助手与三套公钥，才能认定便携交付通过。开发私钥留在 .dev_keys，客户端只分发公钥。交接锁仅存在于本地 .git，协议见 AGENTS 第 5 节。

素材采集由 MainWindow 按需创建同进程子窗口，复用独立采集器。预览线程每两秒尝试本机 OCR。真实战斗循环只在 MODE_SELECT 识别后由 vision/regular.py 复核左卡、相邻天梯标题与左侧按钮，再经 InputController 安全检查。预览提示不驱动输入，缺失真实模板时保留启动保护。
常规流程由 vision/regular.py 校验局部文字和 HUD，capture_tool/window.py 仅提示。进入常规涉及消耗，须手动点击。结算需三个统计标签和独立返回文字，受引擎原有门禁约束。
跨分辨率与句柄重绑链路：`ResolutionScaler` 将已实测的 `2625×1470`（175% DPI / 168 DPI 窗口）纳入 `VERIFIED_RESOLUTIONS`（仍拒绝未测分辨率、非 16:9 与独占全屏）。`WgcCaptureBackend` 按 `frame.content_size` 裁剪缩小过渡纹理并丢弃放大期间的截断旧纹理，且在窗口客户区/扩展边框变化时立即失效旧帧缓存；`rebind_window_target` / `ProcessMonitor` / `CaptureManager` / `TaskRunner` 在同 PID 或游戏进程重建主窗口时自动同步新 `HWND` 并重置跨分辨率 dHash 去重状态，同时严守 UIPI 检查与助手窗口排除。
实机过渡识别与战斗输入保护：`vision/regular.py` 扩展只读 `transition_phase`（识别战前 VS 加载、作战装置选择与返回大厅加载，防止 `TaskRunner` 将 10–15 秒加载误判为未知场景暂停）、`read_battle_hud` 与 `read_settlement_rewards`。`engine/battle_policy.py`（`RealBattlePolicy`）为实机 `IN_BATTLE` 提供四重输入保护：二次实帧 HUD 核验、前景非助手且通过 UIPI 的窗口检查、分辨率变更隔离、以及仅限 `w/a/s/d` 的有界短脉冲；任何切景、失焦、暂停、停止或重绑均立即调用 `InputController.release_held_inputs()` 释放按住键。
