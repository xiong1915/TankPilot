# TankPilot 0.1.0-alpha.1 本地测试版

## 首次使用
分别完整解压便携 ZIP，保留 _internal。先运行下方本地服务，再在同一个 PowerShell 会话设置 $env:TANKPILOT_ALLOW_LOCALHOST_HTTP="1" 并运行解压目录中的 .\TankPilot.exe。该开关只用于本机。每次冷启动阅读协议，自行决定是否接受。激活后选择 Mock，在项目根目录另开终端执行 .\.venv\Scripts\tankpilot-mock.exe 并绑定 Mock 窗口，配置停止条件再运行。先验证紧急停止。真实游戏需先用 TankPilotCapture.exe 按 CAPTURE_CHECKLIST 采集和裁切，未配齐模板不要启动真实任务。

## 开发机联调
本机 D:\TankPilot 已有隔离依赖和开发密钥，勿重新生成。源码归档刻意不带私钥。在全新副本中先创建 Python 3.12 虚拟环境，按 requirements.lock 安装依赖并以可编辑模式安装本项目，在 backend 和 admin-web 各执行 npm.cmd ci。新副本运行 .venv\Scripts\python.exe packaging/generate_dev_keys.py 后需用新公钥重建客户端。
1. 在 backend 下将 ..\.dev_keys\worker.dev.vars 复制为本地 .dev.vars，仅限首次且目标不存在时操作。执行 npm.cmd run db:migrate:local。
2. 仅首次初始化，在 PowerShell 中用 $env:SEED_ADMIN_PASSWORD = Read-Host -MaskInput 设置独立强密码。执行 npm.cmd run seed:admin -- --out ../.dev_keys/seed.sql，随后 Remove-Item Env:SEED_ADMIN_PASSWORD。确认是空白本地库后执行 npx.cmd wrangler d1 execute tankpilot-db --local --file ../.dev_keys/seed.sql。重复导入会重置同名管理员。保护生成的 SQL，不对外分发。
3. backend 中 npm.cmd run dev 提供 http://127.0.0.1:8787。另一终端在 admin-web 中 npm.cmd run dev -- --host 127.0.0.1，访问 http://127.0.0.1:5173，通过 Vite 代理 /api。以 admin 登录后绑定 TOTP，创建授权批次，生成激活码，在客户端激活。后台可查设备、撤销、换绑及审计记录。
4. 完成后分别 Ctrl+C 停止本地服务。30 分钟和 8 小时测试在项目根目录手动运行 ./scripts/stress_30m.ps1 或 ./scripts/stress_8h.ps1，输出 logs 目录，Esc 可中断。GPU 不可读时留空并标注状态。

## 发布限制
开发签名仅供测试，示例下载域名不能分发更新。未商业签名可能触发 SmartScreen。生产必须单独授权，配置 D1 ID、Cloudflare 凭证、独立授权/条款/更新密钥、管理员密钥、管理端来源及 HTTPS 地址，替换测试配置，审核 scripts/deploy_backend.ps1 和 scripts/deploy_admin.ps1 后发布。真机状态与未验证项见 TASKS.md 和 TEST_REPORT.md。
