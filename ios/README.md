# 学习收件箱 · iPhone 原生客户端（v2）

iOS 17.0 起。保留 v1 的本地五平台只读抓取与手机↔电脑任务同步能力，并在 v2 新增**日程表 / 成绩（含二课 & 忽略编辑）/ 网课**本地缓存视图、**电脑端完整视图**（`WKWebView`）以及**手机内置 Agent**（手机自己配 Base URL / Model / Key 直连 OpenAI 兼容模型，预览确认后改本机任务）。

## 核心功能

### 1. 任务与五平台本地同步（v1 保留）
- 在「平台」使用 App 内置 `WKWebView`（桌面 UA）登录易班优课、雨课堂、教务、中国大学 MOOC、学习通，cookie 存 WebKit 与本机 Keychain；抓取结果写入私有 SQLite（`tasks`、`ignored`、`deleted`、`meta`、`pending_ops`）。
- 在「设置」填电脑根地址（如 `http://192.168.1.8:8789`）与 Agent Token 后可同步任务至电脑 `POST /api/device/sync` 并申领平台归属。地址留空时仅使用手机本地库。

### 2. 电脑总览本地缓存视图（v2 新增，入口在「更多」）
- 拉取电脑端 `GET /api/device/overview`（带现有 `X-Study-Inbox-Agent-Token` 与 `Authorization: Bearer` 头），成功后将快照持久化到 Application Support（`overview_cache.json`）。离线或刷新失败时保留并显示上次缓存，并标明获取时间与「离线缓存」；若旧电脑端返回 404，提示「电脑端版本太旧，请更新电脑端」并保留旧缓存。
- **日程表**：按周横滑展示课表课程（结合 `term` 作息与周次）、自定义日程与固定时间考试（考试结束取更晚的 `due_at`，否则默认 `+120` 分钟）；课程和日程备注显示在块内文字下方（小字截断不撑破）；支持周切换/回到本周、新建/编辑/删除日程（写电脑 `/api/schedule`，含备注）、导出 `.ics`（`GET /api/export/schedule.ics` 后调系统分享面板）。不支持拖动编辑。
- **成绩**：展示教务官方学业汇总（大号 GPA + 学分进度条）、创新创业/二课学分（`0` 如实显示、缺失显示 `—`）、单科成绩卡片；支持「编辑」模式忽略/恢复单科成绩（写电脑 `POST/DELETE /api/ignore`，忽略项编辑时灰显、完成后隐藏，不影响汇总与二课；离线时禁用写操作）。
- **网课**：只读展示网课标题、完成进度、下一待办（视频/测验）与可展开的章节明细。

### 3. 电脑端完整视图（v2 新增）
- 在「更多」中点击「电脑端完整视图」，以全屏 `WKWebView` 打开 `<pcAddress>/web/`，可使用电脑 Web 端全功能（含电脑端 Agent、课表导入/编辑、导出等）；带返回、刷新、关闭按钮与加载失败提示。

### 4. 内置 Agent（手机直连 OpenAI 兼容模型，v2 新增）
- **手机独立配置**：在「更多 → 内置 Agent」或「设置 → 内置 Agent」填写 `Base URL`（支持到 `/v1` 或完整 `/chat/completions`）、`Model`、`API Key`。配置全局一份；`API Key` 保存在本机 Keychain，界面永不回显（仅显示 `key_saved` 状态）；网络请求直接从 iPhone 发往模型服务（60s 超时），不经过电脑端。
- **DeepSeek 加速**：模型名含 `deepseek` 或地址为 `api.deepseek.com` 时自动附加 `"reasoning_effort": "low"`；其他模型不附加。
- **工具与安全边界**：
  - 只读工具：`get_state`、`get_tasks`（本地任务），`get_schedule`、`get_timetable`（读取本地保存的电脑总览缓存，仅作参考）。
  - 写工具：`propose_task_ops`（白名单 `task.add` / `task.update` / `task.delete` / `task.ignore` / `task.unignore`），**仅做 dry-run 校验与预览**，登记内存待确认计划（10 分钟 / 最多 20 条）；仅当用户点击「确认应用」后，才在单事务内原子写入本地 SQLite（失败回滚）；模型不能自行确认。
  - 会话历史保存在 Application Support（`agent_session.json`），支持「新对话」清空。

## 生成和测试

在装有 Xcode、XcodeGen 和 iOS 模拟器的 Mac 上，从仓库根目录运行：

```sh
(cd ios && xcodegen generate)
open ios/StudyInbox.xcodeproj
xcrun simctl list devices available
xcodebuild test -project ios/StudyInbox.xcodeproj -scheme StudyInbox \
  -destination 'platform=iOS Simulator,name=<可用 iPhone 名称>' CODE_SIGNING_ALLOWED=NO
```

在 Xcode 选 `StudyInbox` scheme 和可用 iPhone 模拟器。XCTest 使用合成数据、内存 Keychain 替身、Mock Transport 和临时数据库，包含原有 10 项 v1 测试与新增 v2 逻辑测试（overview 解码/缓存、term 映射/备注/考试时长、Agent 请求体/`reasoning_effort`/响应解析、task ops 校验/dry-run/pending/回滚）。

## 验证状态与限制

- **本机 Windows 无 Xcode，本次 v2 未编译、未运行 XCTest；待 macOS / CI 编译与运行验证，以及真机侧载复验。**
- iPhone 内置 Agent v1 **仅修改手机本地任务**；不直接修改电脑端日程或课表（请使用日程表页表单、电脑端完整视图或电脑端 Agent）。受限于 iOS 沙盒，不提供外部 CLI/文件控制接口。
- 手机内置 Agent 新增的 `manual` 任务保留在手机本地库（不推送到 `/api/device/sync` 平台同步）。
- 电脑端 `GET /api/device/overview` 由 PC 端并行提供；连接旧版电脑端时返回 404，App 会给出升级提示并保留本地缓存。
- HTTP 局域网地址会明文传输任务、总览与 Agent Token；建议在可信局域网或 Tailscale 下使用。
