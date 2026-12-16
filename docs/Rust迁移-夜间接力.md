# Study Inbox Rust 迁移：本地功能先脱离 Python

此分支以 `98d2b3f` 为起点，不替换主分支的兼容入口。保留 `start.cmd` 和五平台既有登录/同步实现；新增 `start-native.cmd` 进入 Rust 独立实验模式。**独立模式不是完整五平台客户端。**

| 路径 | Rust 独立模式 | 兼容模式 |
|---|---|---|
| 网页、任务/网课/成绩/课表/日历读取 | Rust | 沿用原网关 |
| 建库、旧库迁移、课表与任务增删改、忽略/恢复/彻底删除 | Rust | 沿用原 Python |
| PDF/JSON 课表导入 | Rust；PDF 在限时子进程内解析 | 沿用原 Python |
| 粘贴通知、变更截止日确认、iCalendar 导出 | Rust | 沿用原 Python |
| SQLite 写入后的网页实时刷新 | Rust SSE | 沿用原 Python |
| 学习通、雨课堂、易班、教务、MOOC 登录与同步 | 未迁；明确不请求平台 | 保留原有实现 |
| 局域网与手机接入、Android | 未迁；默认仅本机 | 保持原状 |

## 试用

1. 在另一个目录检出此分支、先停旧版。试独立模式优先用演示，不要用真实账号或在两个版本中同时编辑同一个数据库。
2. `cargo build --release --locked --manifest-path rust-core/Cargo.toml`（编译需 Rust，运行不需 Python）；Windows 运行 `start-native.cmd demo`。也可直接用编译好的 `study-inbox-gateway --demo`。
3. 打开 http://127.0.0.1:8791/web/，确认页头为「演示数据 · 不连接平台」。演示用独立临时库，覆盖不了常规库。正常 Rust 模式用 `--native`，默认 8789，与普通模式不同时启动。可用 `STUDY_INBOX_DB` 指向一份旧库的测试副本，再检查历史数据；不要直接试在唯一生产副本。
4. Windows 的 `start-native.cmd` 只使用当前编译结果，不误启仓库里旧的预编译 EXE。以 Linux 编译和 HTTP 验收代替不了 Windows 快捷方式、应用启动/关闭或真实账号验收。

## 验证说明

- `cargo test --locked --manifest-path rust-core/Cargo.toml`；`cargo build --locked --manifest-path rust-core/Cargo.toml`。
- `python tests/check_native.py rust-core/target/debug/study-inbox-gateway`（Windows 文件名加 `.exe`）。Python 只用作测试驱动：它将二进制和网页复制到没有 Python 运行路径的目录，启动真实服务，数据均为合成。可另外运行 `python tests/check_native_ui.py <二进制路径>`（测试环境安装 Playwright/Chromium），实际走一遍浏览器里的粘贴、改期确认和日历下载。
- 粘贴与压测用合成材料，日历导出和旧格式保持一致；未验证手机日历实机或真实教务导出 PDF。PDF 目前验证的是合成文字层（含测试中文字体）；扫描件或不兼容字体优先粘贴/JSON。已有 0.78 秒数字只是之前 Windows 健康检查，不能拿来宣称本分支首条任务渲染耗时。
- 下一步先跑干净 Windows 展示链路及兼容性，再逐个用平台允许的读取入口和固定样本迁移适配器。保留必要的人工登录，不用接触学生密码、绕过认证或自动提交学习事务。

## Windows 便携包候选

在 Windows PowerShell 执行 `./package-native.ps1` 可构建独立预览包。它只打包新编 Rust EXE、网页和启动/停止脚本，不携带数据库、登录态、旧 EXE、Python 或源代码。解压到可写目录后选 `Demo.cmd` 或 `Start.cmd`；使用 `Stop.ps1` 停止自己的安装目录下的进程。升级前保留 `server` 下的本地数据。此脚本未在 Windows 实机执行，不能当作已验收的安装包。

## 从本地 JSON 导入任务

在独立 Rust 或演示模式，打开「手动导入 → 从本地 JSON 批量导入」。选择不超过 2 MB 的本地文件，先预览，再确认新增。支持任务数组或包在 `tasks` 中的数组；格式与仓库 `samples/tasks.json` 的归一化任务字段兼容。例如：

```json
[
  {
    "source": "manual",
    "type": "homework",
    "title": "整理本周课堂笔记",
    "course": "合成课程",
    "due_date_hint": "2027-01-08"
  }
]
```

- 认可五个已有平台标识和 `manual`，同源同 `native_id` 用旧版 ID 规则去重；手动无原始 ID 时按源、标题、课程和类型生成 ID。时间字段使用 ISO；仅知道日期时用 `due_date_hint`。
- 导入只新增，不覆盖已保存的截止日、完成状态、忽略标记或历史，彻底删除的任务/课程也不会重现。同 ID 不同内容的行会列为冲突而跳过；非法字段先拒绝整批。重复提交不会多生成任务。
- 文件不会触发登录、打开链接或联网。链接、完成/同步声明和凭据不是导入字段；仅本地新增的任务状态为待确认。这不是直接识别任意平台的下载格式，也不是平台账号同步。
- 本机开发者接口 `POST /api/import/tasks-json` 接收 `{"mode":"preview","tasks":[...]}`，默认只预览；用 `mode: "apply"` 才在单个事务中添加新行。接口只在 Rust 独立模式（含演示）启用，保持原兼容入口不变。

## 迁移前备份旧库

先用 Rust 的在线 SQLite 备份做快照，再用快照试新版，比单独复制主数据库文件稳妥：备份会包含 WAL 中已提交的记录，但不包含未提交的事务。备份写到指定的新文件位置（不会覆盖同名文件），成功前先检查数据库。文件含本地学业记录，请留在自己的设备，不要放进 Git 或答辩素材。

```powershell
$env:STUDY_INBOX_DB = 'D:\备份测试\旧版任务.sqlite3'
$backup = Start-Process -Wait -PassThru -FilePath '.\rust-core\target\release\study-inbox-gateway.exe' -ArgumentList '--backup-db', '"D:\备份测试\验收副本.sqlite3"'
if ($backup.ExitCode -eq 0) {
    $env:STUDY_INBOX_DB = 'D:\备份测试\验收副本.sqlite3'
    .\start-native.cmd
}
Remove-Item Env:STUDY_INBOX_DB
```

备份命令不会启动服务或执行旧库结构迁移。默认源是当前安装目录的 `server/tasks.sqlite3`；设置 `STUDY_INBOX_DB` 可指定另一份库。真正启动独立模式时才会升级所选数据库。已用旧格式合成库验证「备份 → 副本升级 → 保留完成状态 → 原库结构不变」，未用真实学生库。

## 独立模式的平台入口

「设置」和已有平台来源的任务卡可打开固定平台官网首页，新标签页由使用者自己登录。页面不会自动请求平台，也不使用任务文件里的链接；考试卡片同样只去平台首页，不会打开考试详情。演示隐藏平台外链。实际校内可用性、平台登录与同步仍由兼容版及真实环境验收，本次离线测试不代表已完成迁移。

## 可解压运行的预览 ZIP

`scripts/package_native.py` 可以在 Linux 或 Windows 打包已编出的二进制。它核对目标架构，只放入 EXE/二进制、固定网页资源、启动脚本、说明和文件校验清单，不会把数据库、浏览器配置、项目日志或构建机路径发进包。Python 只在打包机上用，不是应用依赖。与实际待打包二进制匹配的完整提交 SHA 放入 `build.json`。

```text
python scripts/package_native.py --target windows-x64 --binary rust-core/target/x86_64-pc-windows-gnu/release/study-inbox-gateway.exe --output Study-Inbox-Rust-Windows-x64.zip --revision <编译源代码的完整提交SHA>
```

- Windows 预览请完整解压，在可写目录中先双击 `Demo.cmd`；确认浏览器里显示「演示数据 · 不连接平台」。`Start.cmd` 打开正常本地预览。正常模式已有另一实例占用默认端口时，先停旧实例，不能把旧程序页面当成新版本。
- Linux 构建时将目标改为 `linux-x64`、二进制改为 `rust-core/target/release/study-inbox-gateway`；解压后 `./start.sh demo`，页面地址在终端上。Linux 打包版只在本次构建所用环境验证，未覆盖各发行版。
- Windows 交叉编译、静态文件审计与真实 Windows 启动是不同的事。请先在 Windows 用合成演示测启动、退出和二次启动；真实账号同步依然保留兼容版。

### 本次打包实测

- 以应用提交 `b980813` 交叉编译 Windows x64 release；检查为 PE32+ x86-64，导入表只有 Windows 系统库，没有 Python／SQLite 外置 DLL。ZIP 内容和 SHA-256 清单一致。未在真实 Windows 执行 EXE、启动或停止脚本。
- 同一应用提交的 Linux x64 ZIP 解压到含空格和中文的路径后，实际用随包脚本启动、生成干净 SQLite 库并退出；完整 HTTP 与 Chromium 合成演练通过。未在包中分发任何测试数据库。
