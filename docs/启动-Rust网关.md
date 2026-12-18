# 课帆 CourseSail · 启动说明（Rust 网关 + Python worker）

对照仓库里的 `install.cmd`、`start.cmd`、`start-hidden.vbs`、`stop.cmd`、`server/launch.py`、`server/demo.py`、`rust-core/launcher.py`、`rust-core/src/main.rs`。双击 `start.cmd` 走 Rust 网关；`lan` 和 `demo` 仍走 Python。页面地址是 `http://127.0.0.1:8789/web/`。

更早的「用 `.cache\ui-edge` 开一个独立 Edge 窗口当主界面」已经不用了。`start.cmd` 用系统默认浏览器打开页面。桌面图标「课帆 CourseSail」经 `start-app.vbs` 打开 WebView2 应用，详见 [桌面应用壳](应用壳-WebView2.md)。Edge 仍要装，因为登录和同步走 Playwright 的 `channel=msedge`。

独立 Rust 预览用 `start-native.cmd` 或 `start-native.cmd demo`，需要先构建 release。平台同步和登录使用兼容入口。预览模式的功能见 [Rust 平台适配](Rust平台适配-第一轮.md)。

## 安装

电脑需要 Windows、[Python 3.10+](https://www.python.org/downloads/windows/)（勾选 Add Python to PATH，或能用 `py -3`）和 [Microsoft Edge](https://www.microsoft.com/edge)。不需要另装 Git、Node.js 或 Playwright 的浏览器。

1. 解压到自己能写的目录。
2. 双击 `install.cmd`。它在项目里建 `.venv`，按 `server/requirements.txt` 装依赖（含读课表 PDF 的 PyMuPDF），并把临时文件放在 `.cache\tmp`。
3. 找不到 Python 3.10+ 或 Edge 时，脚本会停下来并写明要装什么。

## 正常启动与退出

双击 `start.cmd`（不要加参数）：

1. 已有 `rust-core\bin\study-inbox-gateway.exe`（没有则找 `rust-core\target\release\study-inbox-gateway.exe`）时走网关。仓库里跟踪的是前者：Windows x64 GUI 程序。`.gitignore` 写了 `*.exe`，这份文件是例外、已经在 git 里。
2. 虚拟环境或 fastapi / uvicorn / requests / playwright / pymupdf / httpx 缺了，会先跑 `install.cmd -y`。安装失败只打印警告，网关仍会尝试起来，这时写操作可能不可用。
3. `start.cmd` 再用 `start-hidden.vbs` 隐藏启动 `start.cmd hidden`。正常双击**没有要留着的黑窗口**，也不能靠关掉某个窗口退出。
4. 隐藏进程先请求 `http://127.0.0.1:8789/api/health`。已经是自己的服务（正文里有 `ok`）就执行 `start "" http://127.0.0.1:8789/web/` 并退出，不会再抢日志文件。
5. 否则把网关的标准输出接到 `pythonw -m rust-core.launcher --worker-pipe`：
   - 网关听 `127.0.0.1:8789`（可用 `STUDY_INBOX_PORT` 改）。
   - 网关直接读 SQLite，回答 6 个 GET：`/api/health`、`/api/tasks`、`/api/online-courses`、`/api/grades`、`/api/timetable`、`/api/calendar`，并托管 `/web/`；另在网关内处理 Agent 页后端 `/api/assistant/config|chat|confirm|cancel`（见 `docs/agent-assistant.md`）。
   - 其余 `/api/*`（同步、登录、打开链接、忽略、删除、导入、导出、SSE、`/api/schedule`、Agent v2 等）反代到 Python worker。worker 端口默认 **8790**（`STUDY_INBOX_WORKER_PORT`）。网关把这个端口写到管道，由 launcher 拉起 uvicorn。不是每次扫描一个空闲端口。
   - 网关用 `cmd.exe /c start "" <url>` 打开**默认浏览器**。
6. 网关文件不存在，或上面的启动失败，才退回 Python：`python -m rust-core.launcher`（没有 `rust-core/launcher.py` 时是 `python -m server.launch`），仍是本机 8789。

日志追加在 `.cache\tmp\gateway.log` 和 `.cache\tmp\worker.log`。

退出用 `stop.cmd`。它只结束本项目在 `8789`（或 `STUDY_INBOX_PORT`）上的监听，且进程必须是本目录的 `study-inbox-gateway`，或命令行里带 `-m server.launch` / `-m rust-core.launcher` 且不是 `--worker`。认不出就不杀。网关退出后，管道断开，worker 跟着停。`stop.cmd` **不会**停掉演示用的 8791。

安装脚本创建「课帆 CourseSail」桌面快捷方式。以前自行创建的启动和停止快捷方式仍可指向上述脚本。

## 端口

| 怎么开 | 谁在听 | 页面 |
|---|---|---|
| `start.cmd` | Rust 网关 `127.0.0.1:8789`，Python worker 默认 `127.0.0.1:8790` | `http://127.0.0.1:8789/web/` |
| `start.cmd lan` 或 `STUDY_INBOX_LAN=1` | **不走网关**。Python 绑 `0.0.0.0:8789` | 窗口打印局域网地址和 Tailscale 地址（探测到 `tailscale ip -4` 时） |
| `start.cmd demo` | **不走网关**。`rust-core/launcher.py` 的 `DEMO_PORT` 是 **8791** | `http://127.0.0.1:8791/web/` |
| `python -m server.demo`，或 `python -m server.launch --demo` | Python，端口 **8790** | `http://127.0.0.1:8790/web/` |
| 开发时单独 `uvicorn ... --port 8788` | 只是开发端口。CORS 仍允许 8788 / 8789 | 不是 `start.cmd` 的默认 |

`lan` 和 `demo` 留在可见的命令行窗口里，用 Ctrl+C 或关窗口结束。演示是临时库和当天生成的 4 条合成事项（两门示例作业、一条示例考试、一条示例通知），页头为「演示数据 · 不连接平台」。不读正式库、不读 `.cache` 登录文件、不同步平台。关掉进程后演示数据就没了。

仓库里有 `rust-core/launcher.py` 时，`start.cmd demo` 才是 8791。若这份文件不在，`start.cmd` 会改调 `python -m server.launch --demo`，端口回到 8790。

8789 上如果已经有网关，再跑 `start.cmd lan` **不会**改成局域网监听：健康检查认为服务已在，Python 直接返回。要给手机用，先 `stop.cmd`，再 `start.cmd lan`。防火墙若询问，只放行专用网络的 8789。**LAN 模式访问需要配对**：窗口打印 `http://<局域网IP>:8789/web/?pair=<访问码>`，手机打开后设置 HttpOnly 配对 cookie；未配对非回环访问只看到最小配对页，除 `/api/health` 外所有 `/api/*`（含读、写、SSE、导出）要求配对 cookie 或 Agent Token；写请求仍校验同源 Origin。本机回环不受影响；访问码在 `.cache/lan-token`（删除并重启可轮换），同步令牌在 `.cache/agent-token`（本机设置的「连接手机与局域网配对」可查看/复制，或见启动窗口）。用完执行 `stop.cmd`。

## 浏览器分别开在哪

| 动作 | 实际窗口 |
|---|---|
| 打开收件箱页面 | 默认浏览器，`cmd /c start`（网关、`start.cmd` 热启动、`server/launch.py` 的 `open_page`） |
| 设置里点「登录」 | 可见 Edge（Playwright `channel=msedge`），配置在 `.cache\profile-<平台>`，cookie 写到 `.cache\<平台>-cookies.json` |
| 电脑上点作业 / 网课链接 | `adapters/open.py` 再用 Edge 开 `.cache\open-<平台>`，带上已保存的 cookie。支持学习通、易班、MOOC、雨课堂及教务（`jw`）。教务需要校园网或 aTrust，打开失败时页面提示原因并回退系统浏览器 |
| 手机 / 远程页面上的外链 | 普通 `<a target="_blank">`，不带电脑上的登录态 |

`start.cmd lan`、`start.cmd demo` 以及网关失败后的 Python 路径，打开页面的代码在 `rust-core/launcher.py` 的 `open_when_ready`，Windows 上仍是直接启动 `explorer.exe`。网关、`start.cmd` 热启动和 `server/launch.py` 的 `open_page` 已经改成 `cmd /c start`。这三处和 launcher 不一致，这次没有改代码。

## 开发时手动起 Python

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -r server\requirements.txt
.\.venv\Scripts\python -m server.launch --open-browser
# 页面 http://127.0.0.1:8789/web/
```

这是单进程 Python，不经过 Rust 网关。端口已被占用且带了 `--open-browser` 时，`server/launch.py` 会先尝试 `.cache\ui-chrome` 或 `.cache\ui-edge` 的独立窗口，失败再用系统默认浏览器。`start.cmd` 的正常路径不会走这里。
