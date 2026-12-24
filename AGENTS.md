# TankPilot 工程协作规范 (`AGENTS.md`)

> **项目根目录**: `D:\TankPilot`（交付目录 `D:\TankPilot\release`）  
> **目标平台**: Windows 11 x64（普通游戏电脑兼容，无独显/无 CUDA 强制依赖）

---

## 1. 环境与常用命令

- **Python 隔离环境**（严禁污染全局 Python）：
  - 解释器：`D:\TankPilot\.venv\Scripts\python.exe`（`cpython-3.12.16`）
  - 包管理器：`D:\Apps\uv\uv.exe`
  - 同步/冻结依赖：`D:\Apps\uv\uv.exe pip freeze --python D:\TankPilot\.venv\Scripts\python.exe`
- **测试命令**：
  - 全量/指定单元测试：`D:\TankPilot\.venv\Scripts\python.exe -m pytest`
  - 单项测试默认超时：`<= 30s`（配置于 `pyproject.toml` `[tool.pytest.ini_options]`）
- **Node.js / Cloudflare Workers / Vue 3 命令（重要）**：
  - Windows PowerShell 下 `npm.ps1` / `npx.ps1` 受 ExecutionPolicy 限制，**所有终端脚本与人工命令一律使用 `npm.cmd` 和 `npx.cmd`**，严禁调用 `npm.ps1` / `npx.ps1`。
  - 本地后端调试：`npx.cmd wrangler dev --local`（仅本地 D1，未经明确授权禁止线上部署）。

---

## 2. 技术与安全红线（R1 / R6，不可违背）

1. **严禁引入的重依赖**：
   - 初期严禁引入 `YOLO`、`ONNX Runtime`、`TensorRT`、`CUDA Toolkit`、`Torch`、大型深度学习框架及任何外部/本地 LLM SDK（零 API Key、零 Token 消耗）。
   - 仅授权验证、用户条款拉取、版本更新清单检查与更新包下载允许联网；本地截图与日志严禁自动上传。
2. **游戏与系统安全红线**：
   - **严禁**：游戏内存读写/修改、DLL/驱动/内核级注入、反作弊绕过、网络协议截获/篡改、未授权访问游戏服务器、采集游戏账密、自动执行购买/充值/消费/兑换等不可逆操作。
   - **严禁**：隐藏运行、开机自启（Run 注册表 / Task Scheduler / 隐藏后台服务）、静默捆绑、广告、无法退出的后台常驻、修改浏览器/代理/DNS/网络配置、修改 Windows Defender 或添加排除项、禁用系统安全功能、安装未授权服务/驱动、擅自重启电脑。
   - **定时启动**：仅支持软件主动运行期间的会话内定时启动（`scheduled_start`），程序退出即失效。
   - **权限最小化**：优先免管理员权限安装与运行；遇 UIPI 权限隔离时安全暂停并提示用户，严禁自动提权绕过。
3. **数据与密钥红线**：
   - 严禁将 `.env`、`.dev_keys/`、`.dev.vars`、真实签名私钥、HMAC 密钥、Cloudflare Token 或明文激活码写入代码、日志或 Git 仓库。
   - 客户端运行时数据存于 `%APPDATA%\TankPilot` 与 `%LOCALAPPDATA%\TankPilot`（测试时通过 `TANKPILOT_CONFIG_DIR` / `TANKPILOT_DATA_DIR` / `TANKPILOT_IDENTITY_DIR` 隔离到临时目录）。
   - 开发与生产 Ed25519 密钥对严格隔离；授权、更新、条款三套密钥彼此独立。
4. **冷启动强制用户协议（R4）**：
   - 每次冷启动进入主界面及任何核心功能前必须弹窗展示《用户服务协议与全面免责声明》，不设“不再提示”；必须滚动到底部并勾选 `我已阅读并理解上述全部风险，自愿承担由此产生的一切后果` 后方可启用“同意并继续”；拒绝或关闭弹窗立即退出，绝不启动捕获或任务线程。
5. **素材与环境诚实原则**：
   - `assets/templates/mock` 与 `assets/templates/real` 严格分离并明确标注 `[MOCK]` / `[REAL]`。
   - 未实测的分辨率或独占全屏模式一律标为 `不支持/未测`。
   - `ISCC.exe`（Inno Setup）未安装时仅交付明确标注的便携测试包与 `.iss` 脚本，不得冒充已签名安装包。

---

## 3. 测试状态诚实标注规范

所有里程碑验收与测试报告必须附**实际执行的命令与真实输出**，并严格使用以下五类标签之一：
- `真实环境测试通过`
- `模拟环境测试通过`
- `测试失败`
- `未执行测试`
- `外部条件阻塞`

---

## 4. 模型分配策略（方案 A，已激活）

- **核心开发、联调、UI/UX 设计、测试及代码审查**：统一显式指定 `Model="Gemini Neon (High)"`。
- **常规构建、打包及脚本整理等低难度任务**：可使用 `Model="Gemini Helium (Medium)"`（若运行时不可用则回退至 `"Gemini Neon (High)"`）。
- **高难度专项攻坚**：当遇到 Neon 无法解决的复杂问题时，升级调用 `Model="Gemini Carbon (High)"`。

## 5. Codex ↔ Antigravity 单写者协议
适用于双方和全部子代理。第 4 节仅适用于 Antigravity。先读 HANDOFF、TASKS、TEST_REPORT 最近条目，执行 git status -sb、git log -1，再按任务读取 SPEC 和源码。禁止自动重启旧任务。
交出方停止派发并收齐子任务，停止写入和构建，记录未提交文件、测试、阻塞和下一步。按授权逐项暂存，检查 git diff --cached 和敏感文件，建本地检查点，HANDOFF 写 RELEASED 后释放 .git/tankpilot.writer。未经授权不推送、不部署。
接入方核对状态及活动进程，确认前任已停写，在根目录用 New-Item .git/tankpilot.writer -ItemType File -Value '工具名/会话' 独占创建，不用 -Force。文件已存在则只读，先查明持有者。异常退出必须核实旧进程、任务和文件变化，保留未提交成果后才可清理失效锁。锁是协作约定，不能阻止其他编辑器。持锁后更新 HANDOFF。每个模块实测并同步进度、任务和报告，检查点以 git log 为准。
