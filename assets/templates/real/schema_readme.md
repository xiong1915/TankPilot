# TankPilot 真实游戏模板接入指南 (`assets/templates/real/`)

> **状态说明**：本目录用于存放真实《巅峰坦克》客户端的静态特征模板与配置文件。当前仅随仓提供模板示例 `manifest.example.json`（标记为 `source_mode: "real"`, `status: "placeholder_needs_real_captures"`），**不包含任何未经授权的真实游戏截图**。

---

## 1. 使用流程（5 步接入真实画面）

1. **设置游戏窗口模式与分辨率**：
   - 将游戏客户端设置为 **窗口化** 或 **无边框窗口**（**禁止独占全屏**）。
   - 推荐使用已验证的 16:9 分辨率：`1920x1080`（首选基准）、`2560x1440`、`2625x1470`（175% DPI 窗口化实测）或 `3840x2160`。
   - **重要验收边界**：在尚未补齐并验证「胜利结算、取消匹配、日常任务与网络/商城/未知异常弹窗」真实素材及跨分辨率在线切换前，**严禁**将 `manifest.json` 的 `status` 设为 `"ready"`。
2. **使用 `TankPilot Capture` 采集原始客户区截图**：
   - 启动 `tankpilot-capture`，选中游戏窗口并确认预览无黑屏/裁剪。
   - 按 `assets/CAPTURE_CHECKLIST.md` 清单采集大厅、模式选择、匹配中、战斗中、结算、日常任务及各类弹窗的无损 PNG 原始截图。
3. **裁切静态模板图像**：
   - 从 `1920x1080` 基准原始截图中裁切 **静态、无鼠标悬停变形、无动态流光遮挡** 的按钮或 HUD 锚点区域，保存为 PNG 到 `assets/templates/real/`（例如 `lobby_start_btn.png`、`battle_hud_hp.png`）。
   - 若使用 `2560x1440` 或 `3840x2160` 采集，建议先等比缩放到 `1920x1080` 基准尺寸再裁切模板，或将 `reference_size` 与对应坐标保持一致。
4. **生成并填写 `assets/templates/real/manifest.json`**：
   - 复制 `manifest.example.json` 为 `manifest.json`。
   - 将顶层 `"status"` 从 `"placeholder_needs_real_captures"` 修改为 `"ready"`。
   - 按归一化坐标 `[x1, y1, x2, y2]`（范围 `0.0` ~ `1.0`，相对于客户区宽高）填写每个模板的 `roi`、`click_roi`、各场景 `scenes` 的 `required_templates` / `threshold`，以及 `ocr_regions`（金币、经验、日常进度、血量、战斗倒计时、结算收益）。
   - 若需启用 OpenCV 数字兜底，将 `0-9`、`+`、`/` 字符单字切片放入 `assets/templates/real/digits/` 并配置 `digit_templates`。
5. **切换与热加载验证**：
   - 在 TankPilot 设置或运行控制中将素材模式切换为 `real`，或点击 **“重载模板”** 即可热生效（无需重启进程）。
   - 运行界面及日志将明确显示 `[REAL]` 标识；若 `manifest.json` 未配置完成或模板缺失，识别器会自动安全输出 `UNKNOWN` 并暂停，不会盲目点击。

---

## 2. 坐标系与字段规范

- **`reference_size`**：固定推荐 `[1920, 1080]`。高分辨率（1440p/4K）画面会先通过 `cv2.INTER_AREA` 缩放至基准尺寸进行快速匹配，再按物理像素比例反向映射回客户端实际点击坐标。
- **归一化 ROI 计算公式**：
  - `x1 = 区域左上角 X / 画面宽度`
  - `y1 = 区域左上角 Y / 画面高度`
  - `x2 = 区域右下角 X / 画面宽度`
  - `y2 = 区域右下角 Y / 画面高度`
- **`priority`（场景优先级）**：
  - 弹窗场景（`POPUP_UNKNOWN`、`POPUP_NETWORK_ERROR`、`POPUP_SHOP_GUARD`）必须设置高于常规场景的优先级（推荐 `100` vs `50`），确保遮挡弹窗永远先于底层按钮被识别处理。
- **`forbidden_keywords`（安全护栏关键词）**：
  - `SafetyGuard` 在执行任何点击前都会对目标 ROI 及其邻近区域执行离线 OCR；命中 `购买`、`充值`、`消费`、`钻石兑换`、`Confirm Purchase`、`Pay`、`Buy`、`账号`、`密码` 等高危词时立即拦截。请勿移除默认安全词，可按真实游戏商城文本追加补充词条。
