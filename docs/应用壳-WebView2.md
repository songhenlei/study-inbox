# 课帆 CourseSail 桌面应用壳（WebView2）

本文档说明 `rust-core/bin/study-inbox-app.exe`（Windows 原生桌面窗口壳）的架构、启动链、服务归属与退出机制、冷/热启动实测数据、失败处理以及已知限制。

## 为什么做桌面应用壳

此前桌面快捷方式通过 `wscript → start-hidden.vbs` 最终调用默认浏览器打开 `http://127.0.0.1:8789/web/`。当用户的系统默认 Microsoft Edge 正在以**管理员身份**运行时，普通权限的网关尝试通过系统默认浏览器打开 URL 会触发 Edge 弹窗（「Microsoft Edge 未响应，因为现有实例正在以提升的权限运行」）。

新的桌面应用入口 `study-inbox-app.exe` 基于 **Rust `tao` + `wry`（内嵌 Microsoft Edge WebView2）** 实现：

- 普通权限独立原生窗口，标题为「`课帆 CourseSail`」，默认逻辑尺寸 `1200×880`（最小 `760×560`），无地址栏、无标签页；
- 使用独立 WebView2 数据目录 `.cache/webview2`，与用户的默认 Edge/Chrome profile 完全隔离，任何路径均**不调用默认浏览器**、不执行 `explorer.exe URL` 或 `cmd /c start URL`；
- 与现有 Rust 网关同仓构建（`rust-core/Cargo.toml` 新增 `study-inbox-app` 二进制目标），2026-12-18 品牌版为 `1,075,200` 字节，无需 .NET 运行时，仅依赖 Windows 系统自带的 WebView2 Runtime。

Windows 构建从 [多尺寸 ICO](../web/icons/coursesail.ico) 生成资源，嵌入桌面壳和网关。资源管理器和快捷方式读取第一组图标，窗口和任务栏由 Tao 从同组资源加载。重新生成和编译见[品牌说明](../brand/README.md)。

## 架构与启动链

```text
桌面快捷方式 (课帆 CourseSail.lnk)
  ├─ wscript.exe //B //Nologo start-app.vbs   (系统签名宿主，避免 ShellExecute 安全提示)
  │    └─ cmd.exe /d /c (隐藏窗口) → study-inbox-app.exe   (CreateProcess 拉起，不经 Explorer/ShellExecute)
  └─ study-inbox-app.exe (Rust tao + wry, windows_subsystem="windows")
       ├─ 1. 单实例互斥体 (Local\StudyInboxApp-v1-Port-8789)
       │     └─ 若已有本应用窗口在运行 → 恢复/置前已有窗口并退出 (热启动 ~20ms)
       ├─ 2. 检测系统 WebView2 Runtime (wry::webview_version)
       │     └─ 缺失 → 弹窗提示安装并退出，不回退浏览器
       ├─ 3. 探测 127.0.0.1:8789 (HTTP /api/health & /api/revision)
       │     ├─ 已有课帆服务 → 直接复用 (owned=false)
       │     ├─ 被其他程序或 Demo 占用 → 弹窗报错并退出，不回退浏览器
       │     └─ 端口空闲 → 拉起 study-inbox-gateway.exe --port 8789 --worker-port 8790 --exit-on-stdin-eof (owned=true)
       │                   └─ 网关后台异步拉起隐藏 Python worker (pythonw.exe, 127.0.0.1:8790)
       └─ 4. 创建原生窗口 + WebView2 加载 http://127.0.0.1:8789/web/
```

保留兼容性：
- `rust-core/bin/study-inbox-gateway.exe` 仍可单独运行；
- `start.cmd`、`start.cmd lan`、`start.cmd demo` 及 `stop.cmd` 全部保留可用（网关继续监听 `8789`，`stop.cmd` 仍可识别并停止 `study-inbox-gateway.exe`）。

## 启动器与启动上下文（2026-12-16）

- 桌面快捷方式的目标是 `C:\Windows\System32\wscript.exe`，参数 `//B //Nologo "<仓库根>\start-app.vbs"`；`start-app.vbs` 用隐藏 `cmd.exe /d /c "<app exe>"` 拉起应用。**不要**改回 Explorer 直接 ShellExecute 未签名 exe，否则会触发 SmartScreen /「打开文件 - 安全警告（无法验证发布者）」。
- 本机 exe 未签名（`Get-AuthenticodeSignature` 为 `NotSigned`）；16:51 曾试过本机自签名，因 Windows 拒绝非交互导入 Root 信任库而失败，签名和证书残留已被清理，不再使用。
- **WebView2 必须在普通（非升权）Token 下启动**。本会话的 DSH shell 当前是高完整性（管理员）进程，直接从 DSH shell / 升权 PowerShell 启动 exe 会得到 `WebView2 error: HRESULT(0x80070005) 拒绝访问`；这是启动上下文问题，不是应用/证书问题。用桌面快捷方式，或在正常桌面 Explorer 中派发快捷方式即可正常打开。测试时不要用升权终端启动 app。
- `start-hidden.vbs` 保持原样（仅 `start.cmd` 传统入口使用）；新桌面入口走 `start-app.vbs`。

## 谁拥有服务与退出行为

遵循「**谁起的谁负责**」原则：

1. **冷启动（本应用拉起服务，`owned = true`）**：
   - `study-inbox-app.exe` 以 `stdin(Stdio::piped())` 启动 `study-inbox-gateway.exe --exit-on-stdin-eof`，并将网关进程加入带 `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE | JOB_OBJECT_LIMIT_SILENT_BREAKAWAY_OK` 标志的 Windows Job Object。
   - 网关同样以 `stdin(Stdio::piped())` 启动隐藏的 `pythonw.exe -u -m rust-core.launcher --worker --port 8790`（`launcher.py` 后台线程监听 stdin EOF）。
   - **正常关闭窗口**（点击右上角关闭 / `WM_CLOSE`）：
     1. 立即隐藏窗口并销毁 WebView2 实例；
     2. 关闭网关的 stdin 写端管道；
     3. 网关收到 EOF 后立即 `server.unblock()` 释放 `8789`，随后调用 `worker.shutdown()` 关闭 Python worker 的 stdin 管道并等待 uvicorn 优雅退出释放 `8790`（超时 2s 兜底强杀）；
     4. 应用等待网关退出（超时 2.5s 兜底强杀）并关闭 Job Object 句柄后退出。
   - **异常崩溃 / 被强杀（`TerminateProcess`）**：
     - 操作系统内核立即关闭管道写端并销毁 Job Object 句柄，网关进程及其子进程（`pythonw.exe` worker）自动被内核回收，实测 `8789` / `8790` 在约 `200ms` 内全部释放，不会留下孤儿 worker。
   - `JOB_OBJECT_LIMIT_SILENT_BREAKAWAY_OK` 允许 worker 在登录同步时启动的 Chromium/Playwright 沙箱子进程正常脱离 Job，不受权限拦截。

2. **复用已有服务（`owned = false`）**：
   - 若启动应用前用户已通过 `start.cmd`、`start.cmd lan` 或直接运行 `study-inbox-gateway.exe` 启动了 `8789` 上的课帆服务，本应用仅连接该服务打开窗口；
   - 关闭应用窗口时只退出窗口进程本身，**绝不停止**外部网关与 worker。

3. **热启动（应用窗口已打开时再次点击图标）**：
   - 二次启动检测到命名互斥体 `Local\StudyInboxApp-v1-Port-{port}` 已存在，读取 `.cache/tmp/app-{port}.instance` 中记录的 `PID + HWND`（默认端口兜底按窗口标题查找），调用 `AllowSetForegroundWindow` + `ShowWindowAsync(SW_RESTORE/SW_SHOW)` + `SetForegroundWindow` 恢复并聚焦已有窗口，随后以退出码 `0` 退出。不会新开第二个窗口，也不会报端口占用。

## 失败处理（无浏览器回退）

所有失败路径均记录到 `.cache/tmp/app.log` 并弹出原生 Windows 错误提示框（支持 `--no-dialog` 或 `STUDY_INBOX_NO_DIALOG=1` 供自动化测试静默捕获），**均不回退打开默认浏览器**：

| 场景 | 退出码 | 行为 |
|---|---|---|
| 参数/项目目录错误 | `1` | 弹窗说明原因并退出 |
| 缺少 WebView2 Runtime | `2` | 弹窗提示安装 Microsoft Edge WebView2 Runtime，不启动网关、不开浏览器 |
| `8789` 被其他程序或 Demo 占用 | `3` | 弹窗显示具体探测原因（如 HTTP 404 / 非 HTTP 协议 / Demo 模式），提示关闭占用进程或改用 `--port` |
| 网关缺失或启动超时/提前退出 | `4` | 清理已拉起子进程，弹窗提示查看 `.cache/tmp/gateway.log` |
| 窗口或 WebView2 初始化失败 | `5` | 若为本进程拉起的网关则立即停止并释放端口，弹窗报错 |

## 本机实测数据（2026-12-16）

测试环境：Windows x64，WebView2 Runtime `159.0.4402.55`，`rust-core/bin/study-inbox-app.exe`（release）。
测量方法：每轮冷启动前均确认 `8789` 与 `8790` 无监听；外部脚本记录 `subprocess.Popen` 时刻 `t0`，以 5ms 轮询 `http://127.0.0.1:8789/api/health` 返回 200 与 Win32 `EnumWindows` 检测到可见标题窗口的时间；同时记录 `app.log` 中 WebView2 控制器初始化完成（`window-ready`）以及 `/api/revision`（Python worker 就绪）耗时。

| 指标 | Round 1（首次冷盘） | Round 2 | Round 3 | 中位数（p50） |
|---|---:|---:|---:|---:|
| 启动进程 → `/api/health` 200 | 269.4 ms | 67.4 ms | 64.7 ms | **67.4 ms** |
| 启动进程 → 原生窗口可见（标题可见） | 261.2 ms | 91.9 ms | 91.1 ms | **91.9 ms** |
| WebView2 控制器初始化完成（`window-ready`） | 500 ms | 413 ms | 403 ms | **413 ms** |
| Python worker `/api/revision` 就绪（后台异步） | 857.8 ms | 864.8 ms | 957.5 ms | **864.8 ms** |
| 热启动（聚焦已有窗口 / 最小化恢复） | 20.4 ms / 23.4 ms | — | — | **~22 ms** |
| 正常关闭窗口并释放 `8789`/`8790` | 1348.3 ms | 1443.8 ms | 1383.9 ms | **1383.9 ms** |
| 强杀应用后内核回收 `8789`/`8790` | 202.4 ms | — | — | **202.4 ms** |

瓶颈说明：
- 原生窗口与本地只读网关在 **~92 ms** 内即可就绪；
- WebView2 首次拉起 `msedgewebview2.exe` 宿主进程组约需 **320–350 ms**（`window-ready` 中位数约 `413 ms`），属于系统 WebView2 引擎冷启动固有开销；
- 正常关闭时窗口会立即隐藏，后台约 `1.38 s` 耗时来自 Python uvicorn 对长连接 SSE（`/api/events`）的优雅退出等待（`timeout_graceful_shutdown=1`）。

## 桌面入口复测（2026-12-16 17:50）

经桌面快捷方式（Explorer 普通权限）派发 `wscript → start-app.vbs → 隐藏 cmd → app exe`，两轮实测：
- WebView2 就绪（app 内部计时）：**324 / 307 ms**；
- Explorer 派发到探针首次读到 `/api/health` 200：**594 / 520 ms**；
- 热启动聚焦已有窗口（`existing_window_focused=true`）：**169 / 171 ms**；
- 关窗到 app 退出（同时释放 8789/8790）：**1,340 / 362 ms**；
- 窗口采样未出现安全警告或 WebView2 错误窗口。

旧测法（直接从 Python `Popen` 启动）得到的 67ms 是“进程内 health gate”口径；用户从桌面点击看到窗口的实际入口到 HTTP 200 是上表约 0.52–0.59s。

## 命令行参数与环境变量

- `--port <端口>` / `STUDY_INBOX_PORT`：服务端口，默认 `8789`
- `--worker-port <端口>` / `STUDY_INBOX_WORKER_PORT`：Python 后台 worker 端口，默认 `8790`
- `--devtools`：启用 WebView2 开发者工具（发布版默认关闭）
- `--no-dialog` / `STUDY_INBOX_NO_DIALOG=1`：错误仅写日志不弹窗（用于自动化脚本）
- `STUDY_INBOX_TMP`：日志与实例锁文件目录，默认 `.cache/tmp`
- `STUDY_INBOX_WEBVIEW_DATA`：WebView2 用户数据目录，默认 `.cache/webview2`

## 已知限制

1. 仅支持 Windows（依赖系统安装的 Microsoft Edge WebView2 Runtime）；Windows 10/11 通常已预装，精简版系统需手动安装。
2. 平台账号「登录」与「打开作业」仍按原有架构由 Python 后台 worker 触发隔离的 Playwright/Edge 登录流程，不在本单改动范围内。
3. 首次冷启动时 WebView2 进程组初始化约 0.35s；若电脑刚开机或杀软扫描新 exe，首轮耗时可能略高（如上表 Round 1）。
4. 若前端页面通过 `localStorage` 缓存数据，缓存保存在 `.cache/webview2`（与原 Edge 浏览器缓存独立），首次切换到桌面应用窗口后会重新从本机 SQLite 拉取并建立缓存。
