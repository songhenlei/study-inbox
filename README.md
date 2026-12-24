# 课帆 CourseSail

<img align="right" src="web/icons/coursesail-128.png" width="88" height="88" alt="课帆的双帆与书页图标">

**五个平台，一张学习清单。**

> **作品集 / Portfolio**：这是一个从真实学习场景出发、完整走完设计—实现—审计—交付的本地优先学习工具。项目最初为 **浙理 AI 校园黑客松大赛** 参赛作品，比赛告一段落后整理为公开作品集。
> [作品集正文（含截图、架构、工程复盘）→ PORTFOLIO.md](PORTFOLIO.md) · [作品说明文档 PDF](docs/portfolio/CourseSail-作品说明文档.pdf) · [演示视频 / Releases](https://github.com/songhenlei/study-inbox/releases/latest)

课帆把散落在学习通、易班优课、雨课堂、中国大学 MOOC、教务系统里的**作业、考试、通知、网课进度、课表和教务官方成绩**，
收进一个本机列表：按截止时间整理，打开官方入口；不支持直达时回课程页。自考型考试只给出官方考试入口/须知页，需要用户自己点击，不自动开考、不代考；固定场次考试只给考试通知。

> 课帆旧称 Study Inbox（学习事务收件箱）。在原目录升级无需迁移数据。重新运行 `install.cmd` 会创建新快捷方式，保留旧快捷方式。仓库、命令、程序文件名和数据目录沿用 `study-inbox` 的原有约定。[查看图标和设计说明](brand/README.md)

## 快速开始（给别人用）

准备好 Windows、[Python 3.10 或更高版本](https://www.python.org/downloads/windows/) 和 [Microsoft Edge](https://www.microsoft.com/edge)。把压缩包完整解压到自己能写入的文件夹。首次安装需要联网，无需另装 Git、Node.js 或 Playwright 浏览器。

1. 双击 `install.cmd`，等窗口提示安装完成。脚本会在桌面创建快捷方式「课帆 CourseSail」。
2. **双击桌面图标「课帆 CourseSail」**（快捷方式经 `wscript → start-app.vbs → 隐藏 cmd` 拉起 `rust-core\bin\study-inbox-app.exe`，避免无签名 exe 的启动安全提示；不建议在升权终端里直接运行 exe，WebView2 会报 0x80070005），即可直接打开独立的原生桌面应用窗口（基于系统 WebView2，不依赖默认浏览器，关闭窗口自动清理本应用拉起的服务）。
   - 如需命令行启动、局域网/手机访问或演示模式，仍可运行 `start.cmd` / `start.cmd lan` / `start.cmd demo`。
3. 在「设置」中选择要连接的平台，逐个点「登录」，在弹出的独立登录窗口用自己的账号登录。
4. 打开「日程表」→「导入课表」，选择教务系统导出的文字版 PDF 或「粘贴文本」，再点「确认导入」。

命令行入口 `start.cmd` 在后台启动网关与隐藏 worker，默认浏览器打开 http://127.0.0.1:8789/web/，用 `stop.cmd` 退出。平台登录使用独立 Edge 登录窗，状态保存在本机。

启动、端口、`lan` / `demo` 和失败回退的细节在 `docs/启动-Rust网关.md`。

文档地图见 [`docs/README.md`](docs/README.md)；当前状态与时间线见 [`docs/进展.md`](docs/进展.md) 顶部；并行分工与目录边界见 [`docs/并行工作.md`](docs/并行工作.md)。

**数据保存在本机。** 登录状态在 `.cache/`（cookie 是明文 JSON，没有应用层加密），事项、课表、成绩、网课、日程在 `server/tasks.sqlite3`；Agent 页的模型 key 在 `.cache/assistant-config.json`（明文、本机）。应用不会上传这些文件。分享项目时排除 `.cache/`、`.venv/`、`server/tasks.sqlite3*`。

**教务系统公网 IP 返回 483（仅限内网）。** 同步教务需要校园网或学校零信任 VPN（aTrust）。2026-12-15 曾记录过公网直连，当天晚上起已经不行，不要再按「免 VPN」操作。

## 定位

一句话：**不搬内容，只搬「待办」和排课、成绩、网课进度这类元数据**。

- 作业和通知只存标题、课程、时间、来源、链接；正文留在原平台
- 本地优先，数据不出本机
- 一个学校先跑通。适配器按 `adapters/registry.py` 注册，目前是下面五家

## 项目缘起

本项目最初为 **浙理 AI 校园黑客松大赛** 参赛作品，赛题一「教育教学与学习支持」（学习事务提醒）。比赛结束后整理为公开作品集继续维护；这里保留的是作品本身、工程过程与诚实的边界。完整复盘见 [PORTFOLIO.md](PORTFOLIO.md)。

## 架构

```
start.cmd
  └─ rust-core 网关 :8789  （/web/ + 6 个只读 GET，直接读 SQLite）
        └─ 隐藏的 Python worker（默认 :8790）
              ├─ 其余 /api/* ：同步、登录、打开链接、写入、SSE
              └─ adapters/  每个平台一个只读脚本
                    └─ server/tasks.sqlite3
```

`start.cmd lan` 和 `start.cmd demo` 不经过网关，直接起 Python。见 `docs/启动-Rust网关.md`。

## Agent 可编辑接口（v1 / v2 + CLI + Skill）

面向本机或授权远程 LLM / CLI Agent 提供：
- `/api/agent/v1`（课表与课程编辑，保持兼容）：见 [`docs/agent-api.md`](docs/agent-api.md)；
- `/api/agent/v2`（全量接口：课表/课程/日程/作业与考试任务/忽略与课表指纹/永久屏蔽/学期设置；默认 `dry_run` 预演、跨资源单事务原子写入、持久化 `revision` 乐观锁与非回环 Token 鉴权；成绩/网课进度/凭据严格只读）：见 [`docs/agent-api-v2.md`](docs/agent-api-v2.md)；
- 命令行工具 [`scripts/study-inbox-agent.py`](scripts/study-inbox-agent.py) 与 Skill [`docs/skills/study-inbox-editor/SKILL.md`](docs/skills/study-inbox-editor/SKILL.md)（已装到本机 skills）。

手机端为原生 v3。[Android 客户端](android/README.md)支持手机登录、本地库和[可选电脑同步](docs/device-sync.md)。Android 原生 v3 与 12-18 审计修复已合入 main。Android 15 模拟器已用合成后端复验，真机验收按用户决定略过。[iOS 客户端](ios/README.md)提供[侧载指南](ios/SIDELOAD.md)。iOS 原生 v3 与 12-18 审计修复已合入 main。GitHub Actions run `50274599946`（`work/ios/20261218-final-ci`）编译并通过 45 项 XCTest。用户 12-17 17:44 在 iPhone 侧载 v3 并验证五平台抓取成功，12-18 最终品牌 IPA 待真机复验。

成绩页另提供只读接口 `GET /api/academic-summary`：教务官方平均学分绩点（GPA）与已获/要求/未获学分，来自教务「学生学业情况查询」页面；页面不自行计算累计绩点。

## 手动启动（开发用）

日常使用直接双击桌面图标「课帆 CourseSail」（快捷方式指向 `wscript.exe //B //Nologo start-app.vbs`，由它隐藏 cmd 拉起 `rust-core\bin\study-inbox-app.exe`）即可打开原生 WebView2 桌面应用窗口，自动管理本机 8789 网关与隐藏 Python worker（8790），架构与退出机制见 `docs/应用壳-WebView2.md`。`start.cmd` 仍保留作为传统网关/LAN/Demo 启动入口；下方命令仍可单独用 8788 做开发。

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -r server\requirements.txt
.\.venv\Scripts\python -m server.launch --open-browser
# 浏览器打开 http://127.0.0.1:8789/web/
```

8788 只是旧的开发端口，CORS 仍放行，不是现在的默认入口。

- 有浏览器缓存就先显示待办，再读本机数据库和平台状态，不会等平台同步完才出第一屏。没有本机服务、也没有缓存时，才显示合成样例。2026-12-16 的本机基准里，热缓存首屏约 75.5 ms（`docs/性能-基准与优化.md`）。这次整理文档没有重跑该基准。
- **近实时同步（不是平台推送）**：平台没有官方推送。前端默认轻量平台（易班、教务）2 分钟、重量平台（学习通、雨课堂、MOOC）8 分钟轮询一次；同步或本地改动后由 `/api/events`（SSE）刷新已打开的页面。手机远程查看不会自己发起这轮轮询。

## 手机查看（iPhone / 局域网）

默认只听 `127.0.0.1:8789`。要给同一 Wi-Fi 或 Tailscale 上的手机看：

1. 如果刚才已经双击过 `start.cmd`，先运行 `stop.cmd`。8789 上已有网关时，`start.cmd lan` 只会发现「已经在运行」，**不会**改成局域网监听。
2. 运行 `.\start.cmd lan`（或先设 `STUDY_INBOX_LAN=1` 再运行 `python -m server.launch --lan`）。这是 Python 进程，绑定 `0.0.0.0:8789`；窗口会打印**配对链接** `http://<局域网IP>:8789/web/?pair=<访问码>`（以及访问码/同步令牌）。防火墙提示时只允许专用网络。
3. iPhone 用 Safari 打开窗口里的**配对链接**（或访问 `http://<IP>:8789/web/` 后输入访问码），配对 cookie 生效后可用「添加到主屏幕」。未配对时页面只显示配对表单，非回环的 `/api/*` 读写/导出/SSE 都要求配对 cookie 或 Agent Token；本机回环不受影响。原生客户端见 [Android](android/README.md) 和 [iOS](ios/README.md)，可选连接电脑同步（首次同步令牌在本机设置的「连接手机与局域网配对」查看/复制，或见启动窗口）。
4. 电脑和手机在同一个 Tailscale 账号下时，若本机能跑通 `tailscale ip -4`，窗口会多打一行 Tailscale 地址。

手机端可以看作业、考试、网课、日程表、成绩、已忽略，并做忽略、删除和手动导入。登录按钮在远程页面上不可用。点开原平台链接会在手机浏览器打开，不带电脑上的 cookie。「全部同步」打的是电脑上的服务。用完执行 `stop.cmd`。公网来源的写请求会被拒绝；**非回环访问一律需要配对**：浏览器须先打开启动窗口打印的 `?pair=` 配对链接取得 HttpOnly cookie；原生客户端、脚本、`curl` 须携带 `X-Study-Inbox-Agent-Token` 或 `Authorization: Bearer <token>`（token 优先取 `STUDY_INBOX_AGENT_TOKEN`，否则 `.cache/agent-token`）。写请求仍校验同源 `Origin`；只有本机回环来源免配对。要轮换访问码，删除 `.cache/lan-token` 后重启 `start.cmd lan`。iOS 网页端的真机验收清单和 PWA 待办见 [`docs/ios-web.md`](docs/ios-web.md)（**尚未在真机 Safari 验收**）。

## 无真实账号的演示

Windows 运行 `.\start.cmd demo`，打开 [http://127.0.0.1:8791/web/](http://127.0.0.1:8791/web/)。页头应是「演示数据 · 不连接平台」。这是临时库和 4 条按当天生成的合成事项，不读课程账号，不连接平台。

`python -m server.demo` 和 `python -m server.launch --demo` 仍是 **8790**，不要和 `start.cmd demo` 的 8791 记混。演示窗口用 Ctrl+C 结束；`stop.cmd` 只处理 8789。

## 平台状态

「已注册」表示 `adapters/registry.py` 里有适配器，设置页可以登录并同步。条数随账号和时间变，下表的实账号情况来自 `docs/interfaces/` 里已写下的日期，**这次没有重新登录各平台**。

| 平台 | 代码 | 文档里最近一次实账号记录 | 文档 |
|---|---|---|---|
| 学习通（超星） | 已注册。作业/考试/通知；含视频或章节测验的课进「网课」。章节测验不算作业 | 2026-12-16：12 门课里 3 门进入网课页（线性代数、高等数学、国家安全教育） | `docs/interfaces/chaoxing.md` |
| 易班 / 优课 | 已注册。作业与考试列表。个人是否提交没有证据时，状态是 `unknown`，界面「未交」只统计 `todo` | 2026-12-14：1 个课群、22 条 | `docs/interfaces/yiban.md` |
| 雨课堂 | 已注册。课程、学习日志、待办、考试、慕课章节（**2026-12-17 起不再抓取成绩**）。`type=9` 公告不再当成作业 | 2026-12-16：18 门课；核实过一条公告；含视频/测验的网课 0 门。不是「只验证了空目录」 | `docs/interfaces/yuketang.md` |
| 教务（正方） | 已注册。课表、考试、成绩、校历。HTTP 483 或连不上时返回 `NEEDS_VPN`（HTTP 503） | 2026-12-15 在校园网/aTrust 下同步过；公网直连后来返回 483 | `docs/interfaces/zstu-jw.md` |
| 中国大学 MOOC | 已注册。视频/章节测验进网课，考试列表只读。登录看 `STUDY_SESS` / `STUDY_INFO`，不能只看 `P_INFO` | 2026-12-16 接口说明写过已同步；同日复查 cookie 已过期，需要重新扫码 | `docs/interfaces/mooc.md` |
| 闪动校园 | 未接。没有学生网页端 | 只做了调研，不做自动同步 | `docs/interfaces/zstu-sports.md` |

智慧树、U 校园的结论是暂不接，见 `docs/调研-智慧树-U校园-兼容性.md`。

## 每个用户跑的是自己的数据

- 登录：每个平台各登录一次，cookie 在本机 `.cache/<平台>-cookies.json`（已 gitignore）
- 适配器：课程和课群动态枚举，代码里没有写死个人 id
- 数据库：本机 `server/tasks.sqlite3`，不进仓库
- 换一个人用，就是换一份登录态

## 边界（写进答辩）

- 只读、本人账号、不代做、不代考、不签到
- 不复制题目、视频、教材；成绩页只显示教务官方返回的分数、学分和学业汇总（平台网课成绩不抓取）
- 凭据只在本机 `.cache/`，可以删掉这些文件清空登录。文件本身不是加密的
- 平台改版会让适配器失效。适配器可插拔
- 教务在校外依赖校园网或 aTrust，不承诺公网直连

## 目录

```
adapters/     各平台适配器（registry.py 注册）
core/         归一化 schema、SQLite、粘贴解析、课表
server/       FastAPI：任务、同步、登录、课表、成绩、网课、忽略/删除、导出
web/          单页前端（无构建、无 CDN）
rust-core/    8789 网关与 WebView2 桌面壳，bin/ 下含 study-inbox-gateway.exe 和 study-inbox-app.exe
android/      Kotlin / Jetpack Compose 原生客户端，APK 在仓库外
ios/          SwiftUI 原生客户端、XcodeGen 工程与 XCTest
scripts/      Agent CLI 等开发工具
docs/         决策、接口、启动说明、答辩材料
tests/        pytest。当前测试数与证据见 docs/进展.md 顶部
samples/      合成样例（不含真实数据）
```

侧栏页面：作业、考试、网课、**日程表**（原「课表」）、课程成绩、已忽略、设置、**Agent**。筛选是全部 / 未完成 / 7 天内；历史开关作业页显示「显示已完成」、考试页显示「显示已考完」，状态共用。没有「待确认」筛选，也没有卡片上的「完成」按钮。

**日程表**：7 天 × 06:00–24:00 真实时钟轴，课程按节次换算成时间；可新建/编辑/删除日程，拖动改开始时间（时长不变）、底部手柄改结束时间（最短 1 分钟），也可跨天；有起止时间的固定考试只读显示在对应时间。**Agent 页**：填自己的 OpenAI 兼容 base URL / model / key，让模型根据你给的信息、通知链接、文件等修改日程表/课表——只通过本应用的 Agent 接口改数据、先预览后确认，key 只存本机 `.cache/assistant-config.json`、不回显；详见 [`docs/agent-assistant.md`](docs/agent-assistant.md)。

## 测试

2026-12-18 审计收口（最终验证）：pytest **468 passed, 1 skipped**，Rust **69 项**（桌面壳 8 + 网关 61），Android **core 70 + app 4**，iOS **45 项 XCTest**（GitHub Actions run `50274599946`），Web 四资源 `?v=20261218e`。`check_grades_ui.cjs`、`check_schedule_ui.py`、`check_agent_chat_ui.py`（12 组）、`check_audit_web_ui.py`（11 组）均通过。pytest 跳过项为 `tests/test_timetable.py::test_sample_pdf`（需要有效的 `STUDY_INBOX_SAMPLE_PDF`）。当前提交以 `git log -1` 为准，历史 hash 说明见 [进展](docs/进展.md)。

Windows 最终分发包待主会话重打，`final4` 和 `fixed.zip` 为 12-17 历史包。[分发包与验收记录](docs/Windows-打包验收-2026-12-17.md)
