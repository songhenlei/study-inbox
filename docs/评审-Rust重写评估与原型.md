# Rust 重写评估与只读原型

> **这是 BG2 只读原型的评审，不是现在的启动方式。** 文中默认端口 `18789`、EXE 2,593,280 字节、「未接入正式启动器」「`cargo test` 5 项」「pytest 280」都是当时的结果。随后的 BH 把网关接到 `start.cmd` 的 8789，当前入库的 exe 是 2,874,368 字节，源码里的 `#[test]` 是 8 个（这次没能编译运行）。操作说明见 `docs/启动-Rust网关.md`。

2026-12-16 · BG2 · Windows x64 · 现有 Python 服务继续使用 8789

**建议保留 Python 主服务和五个平台适配器。** Rust 原型每次新建进程到健康检查成功，中位数节省 **929 ms**。服务常驻后，再读一次任务列表只省 **0.871 ms**。六个接口在正式库快照、空库和合成库上均通过完整 JSON 比对。原型适合验证本机只读体验，现阶段无法接管登录、同步和编辑。

## 本机实测

同一台机器，Python 3.12.10（项目 `.venv`）与 Rust 1.100.1（MSVC x64，release）。下表单位均为 **ms**。两端分别启动 21 次，每个新进程连续测 40 次预热后的任务请求。

| 指标 | 每端样本 | Python p50 | Rust p50 | Python p95 | Rust p95 | p50 节省 |
|---|---:|---:|---:|---:|---:|---:|
| 创建进程至 `/api/health` 返回 200 | 21 | 952.085 | 22.951 | 990.420 | 36.270 | 929.134 |
| 健康检查后的首次 `GET /api/tasks` | 21 | 4.922 | 1.812 | 6.099 | 2.818 | 3.110 |
| 预热后 `GET /api/tasks`，完整响应 | 840 | 1.324 | 0.453 | 1.876 | 0.736 | 0.871 |

- 冷启动从调用 `subprocess.Popen` 前开始，至读完健康检查响应为止。每轮交换两端启动顺序。Rust 直接启动发布版 EXE，Python 用项目虚拟环境的解释器运行 `-m server.launch`。Windows 下跳过虚拟环境转发进程，以便只结束自己启动的服务器。两端均已在计时前准备好各自的数据库副本。
- 探测使用 3 ms 连接超时，失败后约等 1 ms。短启动会受轮询粒度和系统调度影响。未清除系统文件缓存。Python 启动范围为 821.193–1,030.729 ms，Rust 为 16.856–131.916 ms。Rust 首轮即最大值，保留该样本。p50 取中位数，p95 取排序后第 `ceil(0.95 × n)` 个样本。
- 两端使用同一个 `http.client` 测量程序直连回环地址，校验 HTTP/1.1 连接复用。首个任务请求单列，再请求一次预热，然后串行测 40 次。均使用 `Accept-Encoding: identity`，每次读完 HTTP 200 的 50,527 字节正文，计时不含 JSON 解析或结果比较。两端均可命中各自的服务端缓存。
- 这里测的是两套服务在各自功能范围内的启动与响应。Python 还要加载完整应用、检查表结构并清理历史测验。测试未计入 `start.cmd`、浏览器启动、首屏渲染、首次可编辑或平台同步。与[原有基准](性能-基准与优化.md)中的客户端和压缩配置不同，两个批次的延迟不宜直接相减。

## 做了什么

[Cargo 工程](../rust-core/Cargo.toml)只绑定 `127.0.0.1`，默认端口 `18789`。从编译时项目根目录读取 `web/` 和 `server/tasks.sqlite3`，支持用 `STUDY_INBOX_DB` 指向其他已初始化的库。仅复制 EXE 到另一目录不会改变默认资源路径。

| 模块 | 内容 | 物理行数 |
|---|---|---:|
| [main.rs](../rust-core/src/main.rs) | 本机 HTTP、Host 和 Origin、静态文件与缓存头 | 226 |
| [store.rs](../rust-core/src/store.rs) | SQLite 只读连接、缓存、任务、成绩与校历 | 222 |
| [courses.rs](../rust-core/src/courses.rs) | 网课规范化、进度与下一项 | 173 |
| [timetable.rs](../rust-core/src/timetable.rs) | 周次展开、分周记录合并 | 94 |
| **Rust 合计** | 含注释和空行，服务 624 行，测试 91 行 | **715** |
| [compare.py](../rust-core/compare.py) 和 [cases.py](../rust-core/cases.py) | 独立对测、计时与合成数据 | 266 + 75 |

五个直接依赖为 `tiny_http 0.12.0`、`rusqlite 0.37.0`（bundled SQLite）、`serde_json 1.0.157`、`unicode-normalization 0.1.26` 和 `percent-encoding 2.3.2`。[Cargo.lock](../rust-core/Cargo.lock) 共锁定 33 个外部包，含间接、构建和可选依赖。发布版 EXE 为 2,593,280 字节（约 2.47 MiB），不含调试符号、前端和数据库。

### 只读边界

- 使用 `SQLITE_OPEN_READ_ONLY` 打开数据库，验证 `is_readonly("main")` 并设置连接级 `query_only=ON`。启动不建表、不迁移、不清理历史行。指定不存在的库时进程退出码为 1，未创建文件。直接读取正式库的冒烟测试前后，主文件 SHA-256 一致。
- 复用一个连接，通过 `PRAGMA data_version` 检测外部事务提交并清空已序列化的 JSON 缓存。校历每次按机器本地日期重算。使用临时 WAL 库做等长标题修改后，带旧 ETag 的请求得到 HTTP 200、新标题和新 ETag。未修改时两端都返回 304。Rust 的 ETag 取决于正文，Python 使用进程内版本号和长度，标签值不通用。
- Host 仅接受 `localhost`、`127.0.0.1` 及其合法端口。沿用 [server/app.py](../server/app.py) 的本机 GET 策略，仅向这两个主机上 8788、8789 的四个 HTTP 来源返回 CORS 许可。其他来源的 GET 仍可返回 200，但没有跨域读取许可。跨站写入被拒为 403，普通写请求返回 405。预检只允许读取。静态文件解码后检查规范化路径，禁止越出 `web/`。

## 一致性与回归

对照 [server/app.py](../server/app.py)、[core/store.py](../core/store.py) 和 [core/timetable.py](../core/timetable.py)。脚本只以 `mode=ro` 连接正式库，使用 SQLite 备份接口纳入 WAL 里已提交的内容。两端每轮从同一快照分别复制，Python 初始化只影响自己的副本。所有临时库放在 `rust-core/target/` 下，脚本结束时清理。脚本分配独立回环端口，排除 8788、8789。

**正式快照 21 轮均为 6/6，空库和合成库也各为 6/6。** 每个接口都检查 HTTP 200、JSON 媒体类型，并递归比较字段集合、数组顺序、值、类型与空值。忽略对象键顺序和 JSON 编码排版。以下为正式快照结果。

| GET 路径 | Python 与 Rust 返回 | 主要核对内容 |
|---|---|---|
| `/api/health` | `{"ok":true}` | 布尔值 |
| `/api/tasks` | 95 条原始记录，93 条可见 | 隐藏和永久删除、截止时间空值靠后、同截止时间按 ID 排序、日期提示 |
| `/api/online-courses` | 4 门，含 `generated_at` | 章节顺序、平台总数、优先待办再回退到未知、最近有效更新时间 |
| `/api/grades` | 5 条 | 成绩白名单、字符串小数位、百分号和空值 |
| `/api/timetable` | 17 行合成 16 个时段 | 周次、教师、`alternates` 和对应 `alternate_ids` |
| `/api/calendar` | `start`、`end`、`weeks`、`current_week` 四个字段 | 以开学日所在周的周一为起点，开学周前为 0，空库为 null |

- 正式快照的 Python 启动清理前后均为 95 条任务。合成库有 10 条，Python 启动后剩 8 条，Rust 只在读取时排除同两条，副本主文件哈希保持一致。另覆盖忽略与永久删除、异常成绩、损坏的网课 JSON、有效与无效平台计数、全角单双周及未来学期。
- 两端 `/web/` 和现有 6 个静态文件均与磁盘内容逐字节一致。首页 `no-cache`、版本化 JS/CSS 缓存、路径越界拦截、错误 Host 和跨域响应头均通过检查。
- 使用无头 Edge 访问 Rust 临时服务，浏览器只放行该地址的 GET。作业、考试、网课、课表和成绩均渲染出数据，没有未捕获的页面脚本错误。实测 `/api/adapters`、`/api/ignore`、`/api/events` 返回 404，平台连接状态、忽略列表与实时刷新不可用。原版页面仍显示部分操作入口。
- `cargo build --release` 成功，`cargo test --release --locked` 通过 5 项。现有 `pytest -q tests` 两次均为 **280 通过**（9.71 s、11.37 s），各有 1 条 Starlette TestClient 弃用警告。直接从根目录自动收集时，既有 `pytest-of-asus` 目录报 `PermissionError: [WinError 5]`，改为指定 `tests/` 运行完整套件。现有 Rust 工具链缺少 `cargo-fmt.exe` 和 `cargo-clippy.exe`，未安装组件，未完成这两项附加检查。

## 缺口和投入

未实现登录、打开登录态浏览器、同步、适配器状态、任务与课表写入、忽略与恢复、彻底删除、粘贴及 PDF/JSON 导入、ICS 导出、修订号或 SSE。也未实现 LAN/Tailscale、演示模式、GZip、完整静态文件条件请求、旧库迁移和正式启动器集成。当前按本机单用户、串行处理请求设计，未验证高并发、异常库恢复或跨平台打包。已有 280 项测试针对 Python，Rust 目前只验证所列范围。

以一名熟悉项目和 Rust 的工程师复用现有前端为前提。`server/` 与 `core/` 顶层 Python 文件约 2,196 行，`adapters/` 约 4,103 行。以下为后续工程估算，假定有可用的授权测试账号和校园网环境。

| 方案 | 估计投入 | 验收重点 |
|---|---:|---|
| 保留 Python，复用已启动的服务 | 无迁移工期 | 再次打开时避免重复启动，跟踪首屏和可编辑时间 |
| Rust 只读首屏与 Python 后台并存 | 约 1–2 人周 | 两端启动与交接、同源路由、写入就绪提示、数据刷新和回退 |
| 整个后端迁入 Rust | 约 6–11 人周 | 读写、迁移、冲突保护、事件和接口约 2–3 人周，五平台登录、会话、同步与浏览器自动化约 3–6 人周，导入导出、打包和回归约 1–2 人周 |

[已有实测](性能-基准与优化.md)记录五平台并行同步耗时 52.22 秒，本轮没有发起真实同步。只读请求的收益不能外推到平台等待。**近期保留 Python，优先复用常驻服务。** 如果用户频繁从完全退出状态打开应用，再用相同前端比较两种启动方式下的首张卡片可见时间和首次可编辑时间，据此决定是否维护双服务。

## 复现

在项目根目录的 PowerShell 中设置当前会话，复用现有工具链和可写临时目录。

```powershell
$env:RUSTUP_HOME = 'D:\harness\tools\rust\rustup'
$env:CARGO_HOME = 'D:\harness\tools\rust\cargo'
$env:Path = "$env:CARGO_HOME\bin;$env:Path"
$env:TMP = 'D:\harness\study-inbox\.cache\tmp'
$env:TEMP = $env:TMP
$env:HTTPS_PROXY = 'http://127.0.0.1:7897'
$env:HTTP_PROXY = $env:HTTPS_PROXY
$env:ALL_PROXY = ''
$env:PYTHONDONTWRITEBYTECODE = '1'

cargo build --release --locked --manifest-path .\rust-core\Cargo.toml
cargo test --release --locked --manifest-path .\rust-core\Cargo.toml
.\.venv\Scripts\python.exe .\rust-core\compare.py --rounds 21 --requests 40
$testDir = Join-Path '.\rust-core\target' ([guid]::NewGuid().ToString())
.\.venv\Scripts\python.exe -m pytest -q tests -p no:cacheprovider --basetemp $testDir
```

要单独查看原型，在同一会话运行下列命令，打开 [本机只读页面](http://127.0.0.1:18789/web/)。按 `Ctrl+C` 只结束这个前台进程。

```powershell
.\rust-core\target\release\study-inbox-readonly.exe --port 18789
```
