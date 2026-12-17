---
name: study-inbox-editor
description: 通过 Study Inbox Agent API v2（/api/agent/v2）与 CLI 安全查询和批量编辑学习事务收件箱中的课表、课程、日程、作业/考试/通知任务、忽略列表、永久屏蔽与学期/节次设置。
---

# Study Inbox 编辑器（`study-inbox-editor`）

> 适用仓库：`study-inbox`；协议版本：`/api/agent/v2`（若目标服务仅支持 v1，降级至 `/api/agent/v1` 并告知用户当前仅支持课表/课程编辑）。

## 1. 触发与拒绝边界

### 触发场景
当用户要求对 Study Inbox 做以下操作时使用本 skill：
- 查询当前收件箱状态、作业、考试、通知、课表、课程、已忽略/永久屏蔽项、学期设置、网课进度、课程成绩、平台连接状态；
- 编辑课表/课程：加课、改教室/教师/周次/学分/课程名、删课、整门课批量修改或删除、把教务/导入排课转为持久 `manual` 排课、导入课表文本/JSON、清空课表；
- 编辑任务：自然语言解析任务草稿、新增手动任务、修改任务标题/类型/课程/开考或截止时间/日期提示/状态（含标完成/取消完成）/链接、幂等 upsert、忽略或恢复任务、彻底删除；
- 管理忽略与屏蔽：忽略/恢复单条任务或整门课、**恢复已删除排课的 `timetable` 指纹**、彻底删除整门课、解除 `deleted` 永久屏蔽；
- 日程（`schedule_events`，实际起止时钟时间）：查询、新增、修改标题/起止时间/地点/备注、删除；
- 修改学期与作息时间：设置开学第一周周一、总周数、12 节上课开始时间、每节时长，或一键切回跟随教务校历。

### 明确拒绝（红线）
以下请求必须**直接拒绝**，不得绕过 API 或直接操作文件/数据库：
- 代做作业、代考、自动答题、代签到、自动刷网课视频或伪造网课章节进度；
- 修改或伪造课程成绩（`grades` / `course_scores` 严格只读）；
- 读取、修改或泄露平台登录 Cookie（`.cache/*-cookies.json`）、Agent Token（`.cache/agent-token` / `STUDY_INBOX_AGENT_TOKEN`），或拉起平台登录窗/外链浏览器（`/api/login/*`、`/api/open`）；
- 直接用 `sqlite3` / Python 修改 `server/tasks.sqlite3`（会绕过校验、写前备份、持久化 `revision` 与 SSE 通知）。

---

## 2. 连接与鉴权

- 默认服务地址：`http://127.0.0.1:8789`（本机回环免 Token）。
- 若操作局域网（LAN）或 Tailscale 上的远程实例：
  - 优先从环境变量 `STUDY_INBOX_AGENT_TOKEN` 读取 Token，其次 `.cache/agent-token`；
  - 写入请求携带 `X-Study-Inbox-Agent-Token: <token>` 或 `Authorization: Bearer <token>`；
  - **严禁**在回复、命令日志或报错中输出 Token 明文。
- 不要在 CLI/HTTP 请求中伪造浏览器 `Origin` 或 `Sec-Fetch-Site` 头（跨站浏览器来源会被中间件拦为 `403`）。

推荐优先使用仓库自带 CLI（仅依赖标准库，默认强制预演）：
```powershell
.\.venv\Scripts\python.exe scripts\study-inbox-agent.py --help
```

---

## 3. 强制五步工作流

所有写入操作必须严格遵循以下五步，不得跳过 `dry_run` 或省略 `expected_revision`：

1. **读契约（能力探测）**
   - 首次调用先读 `GET /api/agent/v2/manifest`（CLI：`study-inbox-agent.py manifest --json`），确认端点、字段白名单与操作名。
   - 若返回 `404`，降级调用 `GET /api/agent/v1/manifest`，告知用户服务端仅支持 v1 课表编辑。
2. **读现状（获取精确 ID 与 `revision`）**
   - 按目标资源调用 `GET /api/agent/v2/state`、`/timetable`、`/schedule`、`/courses`、`/tasks?include_ignored=true`、`/ignore`、`/settings`。
   - 记录当前 `revision`、目标记录精确 `id` 与 `source`（区分 `manual` 与平台同步来源）。
3. **预演（`dry_run: true`）**
   - 构造 `operations` 与 `expected_revision`，调用 `POST /api/agent/v2/apply`（保持 `dry_run: true`；CLI 默认不加 `--commit` 即预演）。
   - 检查返回的 `summary` 与逐条 `results[].before` / `after` / `sync_overwrite_risk`。
   - **高危操作确认**：涉及 `timetable.clear`、`deleted.add_course`、`task.delete`、批量删除整门课，或存在 `sync_overwrite_risk: true` 时，先将预演 diff 与风险说明展示给用户确认后再提交。
4. **正式提交（`--commit` / `dry_run: false`）**
   - 携带同一 `expected_revision` 正式提交（CLI 加 `--commit`）。
   - 记录返回的最新 `revision` 与写前快照路径 `backup_path`（位于 `.cache/tmp/agent-backups/v2-*.json`）。
5. **回读校验**
   - 再次 GET 受影响资源，核对关键字段（如 `week_numbers`、北京时间 `YYYY-MM-DDTHH:MM:SS` 无偏移、`ignored`/`deleted` 状态、学期设置）后向用户汇报最终结果与快照路径。

---

## 4. 常用场景与操作模板

### 场景 S：日程（实际时钟时间；先 dry_run 再 `--commit`）
- 读：`GET /api/agent/v2/schedule` 返回 `{revision, count, events:[{id,title,start_at,end_at,location,note,source,created_at,updated_at}]}`。
- 操作（与其它 ops 同一 `apply` 批次，整批原子）：
```json
{"op": "schedule.add", "title": "答疑", "start_at": "2026-12-17T15:00:00", "end_at": "2026-12-17T16:00:00", "location": "图书馆", "note": ""}
{"op": "schedule.update", "id": 3, "title": "答疑（改）", "start_at": "2026-12-17T15:30:00", "end_at": "2026-12-17T16:30:00"}
{"op": "schedule.delete", "id": 3}
```
- 时间为北京时间 naive ISO（`YYYY-MM-DDTHH:MM:SS`）；`end_at > start_at`，最长 31 天；`source` 由服务端设置（Agent 写入为 `agent`）。日程表 UI 的 7 天 × 06:00–24:00 真实时钟轴会读取这里。

### 场景 A：课表增 / 改 / 删与整门课改名
```json
{
  "expected_revision": 3,
  "operations": [
    {
      "op": "timetable.add",
      "client_ref": "add-math",
      "entry": {"day": 1, "start": 1, "end": 2, "name": "离散数学", "weeks": "1-16周", "room": "2-N201", "teacher": "王老师", "credit": "3.0"}
    },
    {
      "op": "timetable.update_course",
      "name": "线性代数",
      "kch": "00123",
      "fields": {"name": "线性代数A", "teacher": "周老师"}
    }
  ]
}
```

### 场景 B：永久修改教务/导入排课（防下次同步覆盖）
对 `source != "manual"` 的排课，优先用一步原子操作 `timetable.replace_with_manual`（自动删除原行 + 写 `ignored(kind=timetable)` 指纹防复活 + 合并字段新建 `manual` 行）：
```json
{
  "expected_revision": 4,
  "operations": [
    {
      "op": "timetable.replace_with_manual",
      "id": 12,
      "fields": {"room": "2-N305", "weeks": "1-14周"}
    }
  ]
}
```

### 场景 C：文本/JSON 批量导入课表 & 清空课表
- 追加手动课表：`{"op": "timetable.import_text", "text": "周一 计算机网络 (5-6节)1-16周/场地:2-S101/教师:周老师", "mode": "append_manual"}`
- 替换 `import` 来源排课：`mode: "replace_import"`（保留所有 `manual` 行，遵守已忽略课表指纹）
- 高危清空全表（必须带确认）：`{"op": "timetable.clear", "confirm": true}`

### 场景 D：自然语言解析 & 任务增 / 改 / 标记完成 / 幂等 Upsert / 彻底删除
先用 `parse` 试解析（不落库）：
```powershell
.\.venv\Scripts\python.exe scripts\study-inbox-agent.py parse "《数据结构》作业：实验报告三，2026-12-26 23:59 前提交" --json
```
再写入计划文件（注意：`due_at` 与 `due_date_hint` 互斥；`status: "done"` 自动填 `confirmed_at`，切回 `todo`/`unknown` 自动清空；`id`/`source`/`native_id` 不可修改）：
```json
{
  "expected_revision": 5,
  "operations": [
    {
      "op": "task.add",
      "entry": {"title": "实验报告三", "type": "homework", "course": "数据结构", "due_at": "2026-12-26T23:59:00", "status": "todo"}
    },
    {
      "op": "task.update",
      "id": "chaoxing:hw-101",
      "fields": {"status": "done"}
    }
  ]
}
```

### 场景 E：忽略 / 恢复（含课表指纹）与永久屏蔽 / 解封
- 忽略单条任务：`{"op": "task.ignore", "id": "<task_id>"}`（或 `ignore.add`）
- 取消忽略单条任务：`{"op": "task.unignore", "id": "<task_id>"}`
- 忽略整门课（隐藏作业与网课）：`{"op": "ignore.add", "source": "chaoxing", "course": "高等数学"}`
- **恢复已删除的教务课表指纹**：先查 `ignore --kind timetable` 取 `ref`，再执行 `{"op": "ignore.remove", "kind": "timetable", "ref": "<12位指纹>"}`（下次同步/导入即可恢复）
- 彻底删除单条任务：`{"op": "task.delete", "id": "<task_id>"}`
- 彻底删除整门课（高危，必须 `confirm: true`）：`{"op": "deleted.add_course", "source": "chaoxing", "course": "高等数学", "confirm": true}`
- 解除永久屏蔽（下次同步可能重新出现）：`{"op": "deleted.remove", "source": "chaoxing", "course": "高等数学"}` 或 `{"op": "deleted.remove", "task_id": "<task_id>"}`

### 场景 F：学期与 12 节作息时间设置
- `start` 必须为周一（`YYYY-MM-DD`），`weeks` 为 `1–53` 或 `null`，`times` 恰好 12 个严格递增不重叠的 `HH:MM`，`duration` 为 `1–180` 分钟，末节 `minutes + duration <= 1440`。
- 不改动 `calendar_start/end/weeks`（教务同步校历保持独立）。
```json
{
  "expected_revision": 6,
  "operations": [
    {
      "op": "settings.update_term",
      "term": {"manual": true, "start": "2026-09-07", "weeks": 18, "duration": 45}
    }
  ]
}
```
切回跟随教务校历（保留 `times` 与 `duration`）：
```json
{"expected_revision": 7, "operations": [{"op": "settings.use_calendar"}]}
```

---

## 5. 同步覆盖风险（`sync_overwrite_risk`）处理规范

- **非 `manual` 任务**：v2 允许直接改所有可写字段，但返回结果会标 `sync_overwrite_risk: true`：
  - `title` / `course` / `start_at` / `due_at` / `due_date_hint` / `url` 在下次同平台同步时**可能被原平台数据覆盖**；
  - 仅 `status: "done"`（附自动生成的 `confirmed_at`）会被现有同步逻辑保留；
  - 若用户需要长期持久的自定义任务信息，建议同批执行 `task.ignore` 隐藏原条 + `task.add` 新建 `manual` 条目。
- **非 `manual` 课表**：直接 `timetable.update` / `timetable.update_course` 也会标 `sync_overwrite_risk: true`；如需持久修改，改用 `timetable.replace_with_manual`。

---

## 6. 错误码与 CLI 故障排查

| HTTP | `code` | 处理方式 |
|---|---|---|
| `409` | `revision_conflict` | 从错误 detail 读取最新 `current_revision`，重新 GET 核对目标记录未被他人修改，重跑预演后再提交（自动重试不超过 2 次，仍冲突则停下询问用户） |
| `422` | `ambiguous_match` | 读 `matched_ids`，展示候选记录后缩小 `match` 条件或改用精确 `id` |
| `422` | `validation_error` / `unknown_fields` | 回查 `manifest` 字段白名单、周次/时间/周一/互斥规则，修正后重新预演 |
| `422` | `confirmation_required` | 确认用户明确同意高危操作后补充 `"confirm": true` |
| `422` | `permanently_deleted` | 目标在 `deleted` 表；若用户确认要恢复，先 `deleted.remove` 再操作 |
| `401` / `403` | `unauthorized` / `forbidden` | 检查远程请求是否携带有效 Token，或是否误带非法 `Origin` 头 |
| `503` | `db_error` 或连接失败 | 提示用户检查 Study Inbox 服务（8789/8790）是否运行或数据库忙；**不要自行重启用户服务** |

### CLI 速查
```powershell
# 查看全局状态与 revision
.\.venv\Scripts\python.exe scripts\study-inbox-agent.py state

# 查看任务（可按 type/source/status/course/include-ignored 过滤）
.\.venv\Scripts\python.exe scripts\study-inbox-agent.py tasks --type homework --status todo --json

# 预演变更计划（默认 dry_run=true，绝不落盘）
.\.venv\Scripts\python.exe scripts\study-inbox-agent.py apply plan.json

# 正式提交（显式 --commit）
.\.venv\Scripts\python.exe scripts\study-inbox-agent.py apply plan.json --commit

# 连接局域网/Tailscale 服务（Token 从环境变量读取，不写命令行历史）
$env:STUDY_INBOX_AGENT_TOKEN = "<token>"
.\.venv\Scripts\python.exe scripts\study-inbox-agent.py --base http://192.168.1.10:8789 state
```
