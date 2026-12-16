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
