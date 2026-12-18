# 设备任务同步 v1

PC 是任务共享 hub；Android 自己登录、抓取并维护本地库，通过 Python 服务推送任务和用户操作，再接收 PC 合并结果。支持 `yiban`、`yuketang`、`jw`、`mooc`、`chaoxing`。

## 连接与鉴权

仅面向同一局域网或 Tailscale；远端访问需启用 Python LAN 模式。Rust 正常网关代理此接口；Rust `--native` 不支持。未使用 Funnel，也未加入公网部署支持。

两条写接口都复用 Agent 写鉴权：只有 peer IP、Host 和转发来源均符合现有回环判定时免 token。其他请求需要 `X-Study-Inbox-Agent-Token: <token>` 或 `Authorization: Bearer <token>`。优先读取 `STUDY_INBOX_AGENT_TOKEN`，其次读取 `.cache/agent-token`（沿用 Agent 首次生成机制）。接口不会回显 token。原有 Host、Origin、Sec-Fetch-Site 写保护继续生效；token 不绕过这些检查。Android 原生 HTTP 请求无需发送 Origin。

## GET /api/device/overview

一次读取 PC 本机数据，响应带 `Cache-Control: no-store`。鉴权沿用上面的设备同步规则，适用于 Android 和 iOS 的原生 HTTP 客户端。缺少 token 时返回 401，token 无效时返回 403，Host 校验失败时返回 400。

| 字段 | 值 |
| --- | --- |
| `ok` | `true` |
| `revision` | 与 Agent v2 和设备同步共用的 SQLite 持久化版本 |
| `generated_at` | PC 本地时间，ISO 格式，精确到秒 |
| `term` | `GET /api/term` 响应体 |
| `timetable` | `GET /api/timetable` 响应体，含 `note` |
| `schedule` | `GET /api/schedule` 响应体，返回全部事件 |
| `exams` | PC 可见任务中有 `start_at` 的考试，只包含 `id/title/course/start_at/due_at/status/url` |
| `grades` | `GET /api/grades?include_ignored=1` 响应体，每行含布尔值 `ignored` |
| `academic_summary` | `GET /api/academic-summary` 响应体 |
| `innovation_credits` | `GET /api/innovation-credits` 响应体 |
| `online_courses` | `GET /api/online-courses` 响应体 |

空库沿用各接口的空值结构，`exams` 为空数组。各部分通过现有 Store 读取，并发更新期间可能读到不同时间点的数据。

## 手机端忽略、日程和 ICS

原生客户端可在 LAN 模式下省略 Origin 和 Sec-Fetch-Site。所有 `/api/*` 写请求（POST/PUT/PATCH/DELETE）在无 Origin 时都要求 Agent Token（`POST /api/agent/v2/tasks/parse` 纯计算除外）；包括 `POST/DELETE /api/ignore`、`/api/schedule`、`/api/tasks`、`/api/timetable`、`/api/term`、`/api/import/*`、`/api/delete`、`/api/open`、`/api/login/*`、`/api/sync/*`。浏览器请求沿用现有 Origin 和 Sec-Fetch-Site 检查，带合法同源 Origin 的页面写请求不需要 Token。

- 忽略教务成绩时传 `kind=score`、`source=jw`、`course=<课程名>`。POST 使用 JSON 对象，DELETE 使用查询参数。任务忽略使用 `task_id`，课程忽略使用 `source` 和 `course`。
- 日程写入成功后递增持久化版本，并发送日程变更通知。
- `GET /api/export/schedule.ics` 仍按现有 Host 规则提供导出，客户端可以携带 Agent Token。导出需要有效的学期起始日期和上课时间设置。

## POST /api/device/sync

请求体上限 2 MiB。必填 `device_id`（非空字符串）、`platform`、`items` 数组、`ops` 数组、`client_time`（ISO 时间）；`claim` 是兼容旧客户端的可选布尔值。平台归属由 PUT 接口设置。不支持额外字段。

```json
{
  "device_id": "android-example",
  "platform": "yiban",
  "claim": false,
  "items": [{
    "id": "yiban:hw:123",
    "source": "yiban",
    "native_id": "hw:123",
    "type": "homework",
    "title": "示例作业",
    "course": "示例课程",
    "start_at": null,
    "due_at": "2099-12-20T23:59:00",
    "due_date_hint": null,
    "status": "todo",
    "url": "https://example.invalid/task/123",
    "url_kind": "detail",
    "source_state": "ok",
    "last_synced_at": "2026-12-17T09:00:00",
    "confirmed_at": null
  }],
  "ops": [{"op": "status", "id": "yiban:hw:123", "status": "done"}],
  "client_time": "2026-12-17T09:00:00+08:00"
}
```

`items` 必须发送该平台完整当前快照，字段取自 `core.store.FIELDS`，可省略可选空字段。`source` 必须等于请求 platform，类型仅 `homework|exam|notice`；不接受 `manual` 或 `course` 任务。状态、URL 类型、来源状态及时间校验沿用 PC TaskInput；元数据时间也会校验并规范化。非 done 不得携带 confirmed_at。任务字段必须为字符串或 null；标题非空；不接受未知字段或重复 ID。

ID 必须已由客户端生成并与 PC `make_id` 一致：native_id 非空时是 `source:native_id`；否则取 `json.dumps([source,title,course,type])` 的 SHA-1 前 12 个十六进制字符（空值按空字符串，沿用 Python 默认 JSON 空格与 ASCII 转义）。hash 用原始快照字段计算，先校验 ID，再规范化日期。

允许的 ops 按数组顺序执行：

| op | 字段 | 语义 |
|---|---|---|
| status | id, status | todo/done/unknown；复用 patch，done 缺少确认时间时补当前时间，非 done 清空确认时间 |
| ignore | id | ignore('task', id)，可重复 |
| unignore | id | unignore('task', id)，不存在也成功 |
| delete | id | 删除任务行、清任务忽略标记、写 deleted 永久屏蔽，可重复 |

操作目标必须属于请求平台，不能操作其他平台或 manual 任务。不存在的 status 目标返回 422；对已被 PC 永久删除的任务，旧 status/ignore 操作无效，删除标记优先，避免客户端重试复活任务。delete/ignore/unignore 沿用现有存储行为，允许只有平台前缀的尚无任务行 ID。hash ID 通过任务行、请求快照或持久来源映射识别归属。

成功响应示例：

```json
{
  "ok": true,
  "platform": "yiban",
  "owner": "pc",
  "revision": 123,
  "server_time": "2026-12-17T09:00:05+08:00",
  "items": [{
    "id": "yiban:hw:123", "source": "yiban", "native_id": "hw:123",
    "type": "homework", "title": "示例作业", "course": "示例课程",
    "start_at": null, "due_at": "2099-12-20T23:59:00", "due_date_hint": null,
    "status": "done", "url": "https://example.invalid/task/123", "url_kind": "detail",
    "source_state": "ok", "last_synced_at": "2026-12-17T09:00:00",
    "confirmed_at": "2026-12-17T09:00:05",
    "created_at": "2026-12-17T09:00:05", "updated_at": "2026-12-17T09:00:05"
  }],
  "ignored": [],
  "deleted": [],
  "status_overrides": ["yiban:hw:123"],
  "owns_platform": true
}
```

items 是事务内该平台协议覆盖的最终任务行，包含任务级忽略项，以便手机保存完整快照并单独应用 flags。ignored/deleted 只包含该平台任务级 ID，不包含课程级或课表级标记。`status_overrides` 列出当前存在的显式状态覆盖任务 ID，供移动端离线保留手动状态。`owns_platform` 为兼容字段，固定 true，归属看 `owner`。

## 平台归属

默认由电脑采集。升级后旧归属记录与手机快照中的 `claim` 字段均仅作兼容，由 PUT 写入的明确归属保存在 `meta['explicit_platform_owner']`。

`PUT /api/platform-owner/yiban` 请求 `{"owner":"pc"}` 或 `{"owner":"phone"}`，返回 `{"platform":"yiban","owner":"pc"}`。平台名和 owner 无效返回 422；鉴权、Host/Origin 写保护同上。成功持久化 revision 并发布 tasks 变更通知。

phone 归属下，电脑仍执行适配器并保存成绩、二课、课表、校历、网课等数据。作业、考试和通知由手机提供。响应带 `skipped: phone_owned`，其中 `synced` 为电脑写入流程接收的其他任务数，例如：

```json
{"synced":0,"platform":"yiban","skipped":"phone_owned"}
```

手机归属在设置时生效，每次成功的设备同步续期 15 分钟。过期时电脑恢复写入全部数据。可用同一 PUT 接口传 `{"owner":"pc"}` 立即交回。手机仍可继续交换任务。Web 连接状态可通过 `GET /api/adapters` 看到 owner 和最近同步的 skipped 标记。

## 合并、事务与冲突

先校验整批请求，再以 `BEGIN IMMEDIATE` 单事务执行：upsert_many → ops → prune_completed → prune_expired_exams → 当前平台 quiz 清理（学习通/雨课堂）→ 持久化来源映射和 revision → 读取响应快照 → commit。所有被复用的方法接受内部 `_db` 参数；在设备事务内不另行提交或递增 revision，其他原有调用保持行为。

沿用 PC 规则：永久删除的任务/课程不再写入；保留 PC 已确认 done 及确认时间；忽略任务仍入库；已完成且无截止或已过截止的作业/通知清理（被忽略项保留）；考试按原有结束时间规则保留 7 天；章节测验/练习按原有过滤规则清理。清理沿用 PC 同步的全库 completed/exam 清理范围，quiz 限本次适用平台。

手机快照通过 upsert 合并，不因缺少某条自动删 PC 行；删除必须发送 delete op。成功后手机用响应替换本地该平台任务集合并应用 ignored/deleted，再清已确认提交的 pending ops。没有增量游标，也不以 client_time 做字段时间戳竞争。

`items` 是平台快照，负责更新普通平台字段，并为新任务提供初始 `status` 和 `confirmed_at`。平台观察到 done 会推进已存在的待办。已有 done 可以抵御旧手机快照。手机首先观察到的 done 也会抵御电脑的旧待办，直到电脑适配器也观察到 done；显式状态覆盖（包括重开的 todo）优先于平台快照。升级前带确认时间的 done 继续保护。旧库未记录 todo 的来源，因此升级前普通待办和手动重开无法可靠区分。

`ops` 是手机尚待同步的显式用户操作，在合入快照后按数组顺序执行。`status` op 优先于快照合并后的状态，按 PC PATCH 规则设置或清空 `confirmed_at`。永久删除优先于快照和状态操作。手机以 PC 返回的最终状态为准。网络响应丢失可重发，revision 每个成功请求递增一次。

结构/数据/跨平台操作错误返回 422，SQLite 写入错误返回 503；均整批回滚任务、flags、归属、来源映射和 revision，失败不发 SSE。提交成功后只调用一次 `_notify_change('tasks')`，供既有 SSE 和响应缓存失效使用。SSE 与 HTTP 响应发送发生在数据库提交后；连接中断不会撤销已经提交的数据，客户端可重试。

## v1 限制

只同步 tasks（作业/考试/通知）、任务状态与任务级 ignored/deleted。课表、成绩、网课进度、学期设置、manual 任务、课程级 flags 不在协议中；手机也不接收 PC 登录 cookie。

meta.device_task_platforms 保存 hash ID 来源，支持 PC 删除后回流；普通带平台前缀的 ID 可直接归属。升级前已经删除且没有任何任务行、来源记录或手机快照的历史 hash ID 无法还原平台，因此不会猜测归属。无真机/真实平台联调保证；离线测试只验证协议、存储与中间件。
