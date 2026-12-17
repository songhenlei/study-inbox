# study-inbox 仓库协作约定（给编码 Agent）

先读：[docs/README.md](docs/README.md) → [docs/并行工作.md](docs/并行工作.md) → [docs/进展.md](docs/进展.md) 顶部。

## 项目一句话

学习事务收件箱：把学习通 / 易班优课 / 雨课堂 / 教务 / 中国大学 MOOC 的作业、考试、通知、网课、课表、成绩收进本机清单；只读、跳回原平台，不代做、不代考、不签到。启动与架构见 [docs/启动-Rust网关.md](docs/启动-Rust网关.md)。

## 当前状态（2026-12-17 13:1x 收口）

2026-12-17 的并行工作（Android B + DE/DE2 修复、PC 设备同步、Web 学期/SSE、JW 学业汇总、Windows 打包、日程表与 Agent 页）**均已合并进 main 并推送**；当前没有并行 agent 在工作。新任务仍按下面的规则另开分支/worktree、只改自己的范围、由主会话合并。各领域入口：

| 领域 | 目录/文档 |
|---|---|
| Android | `android/**`、`android/README.md`、`docs/android-*.md`、`docs/安卓-适配方案.md` |
| Web/桌面 | `web/**`（改 `?v=`）、`rust-core/**`、`docs/启动-Rust网关.md`、`docs/应用壳-WebView2.md` |
| 后端/接口 | `server/**`、`core/**`、`adapters/**`、`docs/agent-api*.md`、`docs/agent-assistant.md`、`docs/device-sync.md` |
| 共享文档 | `docs/进展.md`（只追加）、`docs/并行工作.md`、`docs/decisions.md`、`docs/README.md` |

状态表和规则以 [docs/并行工作.md](docs/并行工作.md) 为准，本文件只重复硬规则。当前测试：Python 428 passed, 1 skipped；Rust 66；Android core 57 + app 4；UI 检查 `check_grades_ui.cjs` / `check_schedule_ui.py` / `check_agent_chat_ui.py` 通过。iOS 原生 v3 已由 GitHub Actions 编译并通过 25 项 XCTest（run `50021659712`；IPA 在 `%USERPROFILE%\Downloads\StudyInbox-v3-unsigned.ipa`）；v3 真机待用户复验；workflow 在分支 `work/ios/20261217-ci`（PAT 已加 workflow，12-20 到期）；Android v3 已合 main（APK `%USERPROFILE%\Downloads\StudyInbox-Android-v3.apk`），真机用户明确忽略。

## 硬规则

1. **只改自己工作流的目录。** Android 任务不碰 `web/`、`server/`、`core/`；iOS / web 任务不碰 `android/`。需要跨范围改动 → 停下，先写进 `docs/并行工作.md` / 报告里，等主会话合并。
2. **共享文档只追加。** `docs/进展.md` 只往自己的小节加；`README.md`、`docs/decisions.md`、`docs/并行工作.md` 不重排、不删别人的内容。别人的内容有错就在报告里提。
3. **并行用分支 / worktree。** 分支名 `work/<stream>/<yyyymmdd>-<topic>`；不要两个 agent 同时在同一个工作树里写。`git status` 里出现不是自己改的文件 → 停手报告。
4. **提交只加自己的文件。** 禁止 `git add -A`；不改写已推送历史、不 force push；合并 main 由主会话做。
5. **不进库的东西**：`.cache/`、`server/tasks.sqlite3*`、cookie、token、真实导出的 JSON、含真名/邮箱/本机绝对路径的样例。测试用临时库和合成数据。
6. **改 `web/` 必须同步升 `web/index.html` 里的 `?v=` 版本号**（四个资源一致），否则客户端拿旧缓存。
7. **测试隔离**：临时目录用 `.cache/tmp/...` + `--basetemp`，不要指向 `server/tasks.sqlite3`（ACL 拒绝的旧目录用 `--ignore-glob` 跳过）。不要用正在运行服务的 8789/8790/8792 做写测试。
8. **收尾三件事**：① 代码 + 测试跑通（没跑的写「未跑」）② `docs/进展.md` 顶部状态/时间线追加自己那条 ③ 更新 `docs/并行工作.md` 状态并给主会话报告（改动文件、证据、风险）。

## 常用命令

```powershell
cd <repo>
New-Item -ItemType Directory -Force -Path .cache\tmp\pt | Out-Null
$env:TEMP = (Join-Path (Get-Location) '.cache\tmp\pt'); $env:TMP = $env:TEMP
.\.venv\Scripts\python.exe -m pytest tests -q -p no:cacheprovider --basetemp=.cache\tmp\pt\run `
  --ignore-glob=".tmp-*" --ignore-glob=".tmp-r1/*" --ignore-glob=".tmp-r2/*" --ignore-glob=".tmp-fresh-*/*"
```

- 端口：`8789` 网关、`8790` Python worker、`8791` demo、`8792` 手机预览临时实例、`8788` 旧开发端口。
- Android 构建/测试用 `android/` 自己的工具链，结果写 `docs/android-*.md`。
- 本机临时任务单/日志放 `<repo-external-tmp>\`，不要放进仓库。
