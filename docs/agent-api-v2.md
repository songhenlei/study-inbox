# Agent 全量可编辑接口（`/api/agent/v2`）

面向本机或授权远程 LLM / CLI Agent 的全量数据查询与原子批处理编辑接口。**原有 [`/api/agent/v1`](agent-api.md) 保持完全不变。**

核心特性：
- **全量覆盖可编辑面**：课表、课程、日程事件、作业/考试/通知任务、忽略列表（含课表指纹与成绩显隐偏好）、永久屏蔽表、学期/12 节作息设置。
- **严格只读红线**：课程成绩（`course_scores`）、创新创业/二课学分、网课章节进度（`online_courses`）、平台登录态/Cookie、`/api/open`、`/api/sync/*` 均无写操作。
- **持久化 `revision`**：`store.version` 持久化保存在 SQLite `meta['store_revision']`，worker 重启不归零；v1 与 v2 共用同一版本号与 `expected_revision`（冲突返回 `409`）。
- **默认预演 + 跨资源单事务原子提交**：`POST /api/agent/v2/apply` 默认 `dry_run: true`；先全量内存校验预演，正式提交前自动写入快照 `.cache/tmp/agent-backups/v2-<UTC>.json`，在单事务 `BEGIN IMMEDIATE` 内原子提交并只递增一次 `revision`，成功后按受影响资源广播 SSE（`/api/events`）。
- **鉴权沿用 v1**：读取受 Host 策略保护，默认仅允许本机 Host，`STUDY_INBOX_LAN=1` 时额外放行私网与 Tailscale Host。`apply` 受 Host 与浏览器 Origin 写保护。回环写请求（peer IP 与 Host 均回环且无非回环 `X-Forwarded-For`）免 Token，其余写请求必须携带 `X-Study-Inbox-Agent-Token` 或 `Authorization: Bearer <token>`（优先 `STUDY_INBOX_AGENT_TOKEN`，否则 `.cache/agent-token`）。

---

## 端点总览

默认本机入口为 `http://127.0.0.1:8789`（Rust 网关自动把 `/api/agent/v2/*` 与 `/api/term` 透传给隐藏 Python worker；Rust `--native` 独立模式暂不提供 Agent 接口）。

| 方法 | 路径 | 说明 | 写权限 / 鉴权 |
|---|---|---|---|
| `GET` | `/api/agent/v2/manifest` | 机器可读全量契约（端点、字段、操作、只读边界、错误码、示例；不泄露 Token） | 只读 |
| `GET` | `/api/agent/v2/state` | 全局 `revision` + 各表计数 + `calendar`/`term` 概览 | 只读 |
| `GET` | `/api/agent/v2/timetable` | 扁平课表行 + `revision`（支持 `name/kch/source/day/include_ignored`） | 只读 |
| `GET` | `/api/agent/v2/schedule` | `{revision, count, events}`，事件按 `start_at, id` 排序 | 只读 |
| `GET` | `/api/agent/v2/schedule.ics` | 日程表 ICS 附件（排课、日程、固定时间考试） | 只读 |
| `GET` | `/api/agent/v2/courses` | 按 `(name, kch)` 聚合课程 + `revision`（支持 `name/kch`） | 只读 |
| `GET` | `/api/agent/v2/tasks` | 扁平任务行 + `revision`（支持 `type/source/status/course/include_ignored`，每行带 `ignored` 布尔） | 只读 |
| `GET` | `/api/agent/v2/ignore` | 返回 `{revision, ignored_count, deleted_count, ignored, deleted}`（支持 `kind=task\|course\|timetable\|score`） | 只读 |
| `GET` | `/api/agent/v2/settings` | 返回 `{revision, calendar, term}` | 只读 |
| `GET` | `/api/agent/v2/online-courses` | 网课列表与章节进度 + `revision` | **严格只读** |
| `GET` | `/api/agent/v2/grades` | 教务成绩列表 + `revision`（每行含 `ignored`，支持 `include_ignored`） | **严格只读** |
| `GET` | `/api/agent/v2/innovation-credits` | 创新创业/二课学分同步快照 + `revision` | **严格只读** |
| `GET` | `/api/agent/v2/adapters` | 5 平台登录布尔与同步状态（绝不返回 cookie/token） | **严格只读** |
| `POST` | `/api/agent/v2/tasks/parse` | 调用 `core/paste.py` 将自然语言解析为任务草稿（不落库） | 只读 / 纯计算 |
| `POST` | `/api/agent/v2/apply` | 统一跨资源原子批处理（1–500 条，≤ 2 MB，默认 `dry_run: true`） | 回环免 Token / 非回环需 Token |

### 成绩显隐、创新创业/二课学分与日程导出

成绩记录严格只读。成绩忽略只写入 UI 显隐偏好，`kind=score` 仅接受 `source="jw"` 与非空 `course`，也可直接传 `ref="jw|课程名"`。以下操作可放入 `POST /api/agent/v2/apply` 的 `operations` 数组。提交时传 `dry_run: false`。

```json
{"op":"ignore.add","kind":"score","source":"jw","course":"示例课程"}
```

```json
{"op":"ignore.remove","kind":"score","ref":"jw|示例课程"}
```

- `GET /api/agent/v2/ignore?kind=score` 返回成绩偏好记录，例如 `{"kind":"score","ref":"jw|示例课程","created_at":"2026-12-17T12:00:00"}`。`state.counts.ignored.score` 是该类偏好计数。
- `GET /api/agent/v2/grades` 默认返回全部教务成绩，每行带 `ignored: true/false`。加 `?include_ignored=0` 排除已忽略成绩。`count` 始终为本次返回行数。
- `GET /api/agent/v2/innovation-credits` 与 PC 端 `/api/innovation-credits` 共用同步快照和状态，返回 `{source, items, fetched_at, status, revision}`。`items` 每项包含 `category`、`required`、`earned`、`returned`。该接口严格只读。
- `GET /api/agent/v2/schedule.ics` 返回 `text/calendar; charset=utf-8`，附件名为 `study-inbox-schedule.ics`，含 `Asia/Shanghai` 时区。可用 `curl.exe -f -o study-inbox-schedule.ics http://127.0.0.1:8789/api/agent/v2/schedule.ics` 下载。学期或节次设置缺失时返回 `409`，`detail` 为与 PC 导出一致的中文字符串，提示补全设置。

### 配套学期设置端点（供前端后续迁移）

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/api/term` | 返回 `{configured, manual, start, weeks, times, duration, calendar}`（存在 `meta['term_settings']`，不动 `calendar_start/end/weeks`） |
| `PUT` | `/api/term` | 按与 `web/timetable.js` 相同规则校验后写入 `meta['term_settings']`，推进持久化 `revision` 并 `_notify_change('term')` |
| `GET` | `/api/schedule` | 日程数组，按 `start_at, id`。可选 `?from=YYYY-MM-DD&to=YYYY-MM-DD`，只返回与 `[from 00:00, to 次日 00:00)` 相交的事件 |
| `POST` | `/api/schedule` | 201，body `{title, start_at, end_at, location?, note?}`，`source=manual` |
| `PATCH` | `/api/schedule/{id}` | 局部更新；不存在 404，校验失败 422 |
| `DELETE` | `/api/schedule/{id}` | `{"deleted": true}` |

写接口沿用本机 Host/Origin 保护。成功后 `_notify_change('schedule')` 并递增持久化 `revision`。校验失败的 `detail` 是字符串，与 `/api/timetable` 相同。`location` / `note` 缺省、`null` 和空白统一存 `null`。时间重叠不禁止。

---

## `POST /api/agent/v2/apply` 操作清单

请求体：`{"dry_run": true, "expected_revision": 3, "operations": [...]}`（`dry_run` 默认 `true`；每条操作可选带 `client_ref`）。

### 1. 课表与课程（`timetable.*`）

| 操作 `op` | 关键参数 | 说明 |
|---|---|---|
| `timetable.add` | `entry` | 新增 `source="manual"` 课表行（同 v1 `add`） |
| `timetable.update` | `id`, `fields` | 按 `id` 局部更新；改非 `manual` 行标 `sync_overwrite_risk: true` |
| `timetable.delete` | `id` | 按 `id` 删除；非 `manual` 行自动写入 `ignored(kind='timetable')` 防复活 |
| `timetable.upsert` | `match`, `entry` | 0 条新增 `manual`、1 条更新、多条报 `422 ambiguous_match` |
| `timetable.update_course` | `name`, `kch?`, `fields` | 按课程名（+可选 `kch`）批量更新整门课 |
| `timetable.delete_course` | `name`, `kch?` | 按课程名（+可选 `kch`）批量删除整门课 |
| `timetable.replace_with_manual` | `id`, `fields?` | **一步持久自定义**：删除指定非 `manual` 排课 + 写 `ignored` 指纹防复活 + 按合并字段新增 `manual` 行（对已是 `manual` 的行报 `422`） |
| `timetable.import_text` | `text`, `day?`, `mode?` | 经 `core.timetable` 解析文本或 JSON（1–1000 条）；`mode` 默认 `append_manual`（追加 `manual`），也支持 `replace_import`（替换 `import` 来源并跳过已忽略指纹） |
| `timetable.clear` | `confirm: true` | **高危**：清空 `timetable` 与 `ignored(kind='timetable')`；未传 `confirm: true` 返回 `422 confirmation_required` |

### 2. 任务（`task.*`）

可写字段：`title`、`type`（`homework|exam|course|notice`）、`course`、`start_at`、`due_at`、`due_date_hint`、`status`（`todo|done|unknown`）、`url`（仅 `http/https`）、`url_kind`（`detail|course|notice|none`）。**不允许**修改 `id`、`source`、`native_id`（传了报 `422 unknown_fields`）。

时间与状态规则：
- `start_at` / `due_at` 经 `normalize_due` 校验并统一为北京时间 ISO（`YYYY-MM-DDTHH:MM:SS`）；`due_date_hint` 经 `normalize_date_hint` 校验为 `YYYY-MM-DD`。
- `due_at` 与 `due_date_hint` 互斥：同一请求同时给非空值报 `422`；更新其中之一会自动清空另一个。
- `status` 置为 `done` 自动填 `confirmed_at`；置为 `todo` / `unknown` 自动清空 `confirmed_at`。
- **同步覆盖说明**：允许修改非 `manual` 同步任务的全部可写字段，结果会标 `sync_overwrite_risk: true`。下次同平台同步可能覆盖 `title/course/due_at/start_at` 等平台字段，仅 `status=done` + `confirmed_at` 会被同步保留；如需长期持久修改，建议先 `task.ignore` 隐藏原条，再 `task.add` 新建 `manual` 条目。

| 操作 `op` | 关键参数 | 说明 |
|---|---|---|
| `task.add` | `entry` | 新增 `source="manual"` 任务（必填 `title`、`type`） |
| `task.update` | `id`, `fields` | 按 `id` 更新任意可写字段；非 `manual` 标 `sync_overwrite_risk: true` |
| `task.upsert` | `id` 或 `match`, `entry` | `match` 支持 `source/type/title/course/native_id`；0 条新增 `manual`、1 条更新、多条报 `422 ambiguous_match` |
| `task.delete` | `id` | 彻底删除：删 `tasks` 行 + 清 `ignored` + 写 `deleted(kind='task')` 永久屏蔽 |
| `task.ignore` | `id` | 快捷忽略单条任务（写 `ignored(kind='task')`） |
| `task.unignore` | `id` | 快捷取消忽略单条任务 |

### 3. 忽略与永久屏蔽（`ignore.*` / `deleted.*`）

| 操作 `op` | 关键参数 | 说明 |
|---|---|---|
| `ignore.add` | `kind`+`ref`（或 `task_id` / `source`+`course`） | 写入 `ignored`，支持 `task` / `course` / `timetable` / `score`，命中 `deleted` 报 `422 permanently_deleted` |
| `ignore.remove` | `kind`+`ref`（或 `task_id` / `source`+`course`） | 从 `ignored` 移除，支持 `score` 和恢复 `timetable` 指纹（下次同步/导入即可恢复排课） |
| `deleted.add_course` | `source`, `course`, `confirm: true` | **高危**：删该课全部 `tasks` 与 `online_courses`、清相关 `ignored`、写 `deleted(kind='course')` 永久屏蔽 |
| `deleted.remove` | `kind`+`ref`（或 `task_id` / `source`+`course`） | 从 `deleted` 移除 `task` 或 `course` 永久屏蔽；下次平台同步时对应记录可能重新出现 |

### 4. 学期与节次设置（`settings.*`）

校验口径（与 `web/timetable.js` 一致）：
- `manual: true` 时 `start` 必填且必须为周一（`YYYY-MM-DD`）；
- `weeks` 为 `1–53` 整数或 `null`；
- `times` 恰好 12 个 `HH:MM` 且严格递增不重叠；
- `duration` 为 `1–180` 分钟整数；
- 最后一节 `minutes + duration <= 1440`。

| 操作 `op` | 关键参数 | 说明 |
|---|---|---|
| `settings.update_term` | `term: {manual?, start?, weeks?, times?, duration?}` | 校验后写入 `meta['term_settings']`，未传的 `times/duration` 沿用已有值或默认值；不动 `jw` 校历 |
| `settings.use_calendar` | 无 | 将 `term.manual` 置为 `false`（清空 `start/weeks`，保留 `times` 与 `duration`） |

### 5. 日程（`schedule.*`）

字段直接写在操作对象上（不套 `entry` / `fields`）。`start_at` / `end_at` 经 `normalize_due` 收成北京时间 `YYYY-MM-DDTHH:MM:SS`。`end_at` 必须晚于 `start_at`，时长不超过 31 天（恰好 31 天可以）。`title` trim 后 1–200 字；`location` / `note` 最多 1000 字，空白视为 `null`。不改 `source`。时间重叠不拒绝。

| 操作 `op` | 关键参数 | 说明 |
|---|---|---|
| `schedule.add` | `title`, `start_at`, `end_at`, `location?`, `note?` | 新增 `source="agent"` 日程 |
| `schedule.update` | `id`, 以及任一可写字段 | 按 `id` 局部更新；没有可写字段返回 `422 empty_fields`；不存在返回 `422 not_found` |
| `schedule.delete` | `id` | 按 `id` 删除；不存在返回 `422 not_found` |

`GET /api/agent/v2/state` 带 `schedule_count`，并在 `counts.schedule` 放同一数字，不返回全量事件。正式提交前的备份快照包含 `schedule_events`。成功后 SSE reason 为 `schedule`，整批只把 `revision` 加 1。

---

## 错误码

`apply` 的操作错误返回 `{"detail": {"code": "...", "message": "...", "index": 0, ...}}`：

| HTTP | `code` | 含义 |
|---|---|---|
| `401` | `unauthorized` | 非回环写请求缺少 Agent Token |
| `403` | `forbidden` | Agent Token 无效 |
| `409` | `revision_conflict` | `expected_revision` 与当前 `revision` 不一致（含 `current_revision` / `revision`） |
| `413` | `payload_too_large` | 请求体超过 2 MB（或 `/tasks/parse` 超过 256 KB） |
| `422` | `invalid_request` / `empty_operations` / `too_many_operations` | 请求体或操作数组结构/数量不合法 |
| `422` | `unknown_op` / `unknown_fields` / `empty_fields` | 操作名或字段名非法/不可写 |
| `422` | `validation_error` | 字段值校验失败（日期、周次、互斥、学期规则、URL、日程起止时间等） |
| `422` | `confirmation_required` | 高危操作（`timetable.clear` / `deleted.add_course`）缺少 `confirm: true` |
| `422` | `not_found` | 目标 ID、课程、忽略项、永久屏蔽项或日程不存在 |
| `422` | `ambiguous_match` | `upsert` 匹配多条记录（含 `matched_ids`） |
| `422` | `already_exists` | `task.add` 目标 ID 已存在 |
| `422` | `permanently_deleted` | 目标在 `deleted` 永久屏蔽列表中 |
| `503` | `db_error` | SQLite 写入失败（整批已回滚） |

---

## CLI 与 Skill

- CLI 脚本：[`scripts/study-inbox-agent.py`](../scripts/study-inbox-agent.py)（仅标准库，`apply` 默认 `dry_run: true`，需 `--commit` 落盘，永不打印 Token）。
- Agent Skill 草案：[`docs/skills/study-inbox-editor/SKILL.md`](skills/study-inbox-editor/SKILL.md)。

```powershell
# 查看全局状态与 revision
.\.venv\Scripts\python.exe scripts\study-inbox-agent.py state

# 预演变更计划（不写库）
.\.venv\Scripts\python.exe scripts\study-inbox-agent.py apply plan.json

# 显式提交变更计划
.\.venv\Scripts\python.exe scripts\study-inbox-agent.py apply plan.json --commit
```
