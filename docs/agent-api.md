# Agent 可编辑接口（`/api/agent/v1`）

> 全量可编辑接口（任务、忽略/课表指纹、永久屏蔽、学期设置、CLI 与 Skill）请见 [`docs/agent-api-v2.md`](agent-api-v2.md)。本页描述的 `/api/agent/v1` 保持向后兼容、完全不变。

面向本机或授权远程 Agent（LLM / CLI / 脚本）的课表与课程编辑接口。特点：

- **自描述**：`GET /api/agent/v1/manifest` 返回完整字段规范、操作列表、错误码与 `curl` 示例（永不泄露 token）。
- **稳定 ID 与聚合视图**：`GET /api/agent/v1/timetable` 返回扁平数据库行（不折叠 `alternates`）；`GET /api/agent/v1/courses` 按 `(name, kch)` 聚合课程。
- **默认预演（`dry_run: true`）**：只有显式传 `"dry_run": false` 才落盘。
- **原子提交与并发保护**：所有操作先全量校验、后在单事务 `BEGIN IMMEDIATE` 内原子写入；支持 `expected_revision` 乐观锁（冲突返回 HTTP `409`）。
- **落盘前自动快照**：每次 `dry_run: false` 提交前，自动备份当前 `timetable` 与 `ignored` 到 `.cache/tmp/agent-backups/timetable-<UTC>.json`。

---

## 端点总览

默认入口为本机 `http://127.0.0.1:8789`（Rust 网关自动把 `/api/agent/v1/*` 转发给隐藏 Python worker）。

| 方法 | 路径 | 说明 | 鉴权 |
|---|---|---|---|
| `GET` | `/api/agent/v1/manifest` | 机器可读契约、字段/操作/错误码说明与示例 | 本机回环免 token；非回环需 Agent Token 或 LAN 配对 Cookie |
| `GET` | `/api/agent/v1/timetable` | 返回 `{revision, count, entries}`（扁平数据库行，含 `id` 与 `week_numbers`）；支持可选查询参数 `name`、`kch`、`source`、`day` | 本机回环免 token；非回环需 Agent Token 或 LAN 配对 Cookie |
| `GET` | `/api/agent/v1/courses` | 按 `(name, kch)` 聚合课程 `{revision, count, courses}`；支持可选查询参数 `name`、`kch`；无匹配返回空数组 | 本机回环免 token；非回环需 Agent Token 或 LAN 配对 Cookie |
| `GET` | `/api/agent/pairing` | 返回本机同步令牌与局域网配对链接（`Cache-Control: no-store`） | 仅限本机回环（非回环返回 401/403） |
| `POST` | `/api/agent/v1/timetable/apply` | 批量校验/预演/原子写入课表与课程 | 本机回环免 token；其余来源需 Agent Token |

---

## 鉴权规则

- **本机回环免 token**：仅当请求的 peer IP 与 `Host` 头均为回环地址（`127.0.0.1` / `::1` / `localhost`）且未携带非回环 `X-Forwarded-For` / `Forwarded` / `X-Forwarded-Host` 时免 token。
- **非回环请求（含 LAN / Tailscale / 反向代理）**：
  - 除 `/api/health` 外的所有 `/api/*` 读写接口均要求鉴权；写请求继续强制 `Origin` / `Sec-Fetch-Site` 同源检查（伪造 `Origin` 不能绕过鉴权）。
  - 手机 App / 外部 Agent / 脚本须携带以下任一请求头：
    - `X-Study-Inbox-Agent-Token: <token>`
    - `Authorization: Bearer <token>`
  - 局域网浏览器可通过启动窗口打印的配对链接 `http://<lan-ip>:<port>/web/?pair=<lan-token>` 或 `/web/` 配对页表单完成配对，获取 `HttpOnly; SameSite=Lax` Cookie（独立于 Agent Token，保存在 `STUDY_INBOX_LAN_TOKEN` / `.cache/lan-token`）。
- **Token 来源优先级**：
  1. 环境变量 `STUDY_INBOX_AGENT_TOKEN`
  2. 项目内文件 `.cache/agent-token`（不存在时在 `start.cmd lan` 启动、首次非回环鉴权、或本机访问 `/api/agent/pairing` 时自动生成随机 token 并写入；`.cache/` 已 gitignore）
- 缺少凭据返回 HTTP `401`（`unauthorized`），token 不匹配返回 HTTP `403`（`forbidden`）。响应与日志中永不回显 token。
- 跨站浏览器请求（含非白名单 `Origin` 或 `Sec-Fetch-Site`）仍会被原有中间件拦截为 `403`；`/api/open`、`/api/login/*` 与 `/api/agent/pairing` 仅限本机回环。

---

## 字段说明

| 字段 | 类型 | 可写 | `add` 必填 | 说明 |
|---|---|---|---|---|
| `id` | `int` | 否 | 否 | 稳定数据库主键 ID |
| `day` | `int \| str` | 是 | 是 | 星期 `1–7`（1=周一），也接受 `周一..周日` / `星期一..星期天` |
| `start` | `int` | 是 | 是 | 开始节次 `1–12` |
| `end` | `int` | 是 | 否 | 结束节次 `1–12`（`>= start`；`add` 省略时默认等于 `start`） |
| `name` | `string` | 是 | 是 | 课程名（1–256 字符，会自动去除末尾 `★☆◇◆●○`） |
| `weeks` | `string` | 是 | 是 | 上课周次（1–53 周），例：`1-16周`、`3-14周,18周`、`1-16周(双)`、`1-15周(单)`、`第5周`、`每周`、`单周`、`双周` |
| `room` | `string` | 是 | 否 | 教室/地点，默认 `""` |
| `teacher` | `string` | 是 | 否 | 任课教师，默认 `""` |
| `kch` | `string \| null` | 是 | 否 | 课程代码，空串归一化为 `null` |
| `credit` | `string \| number \| null` | 是 | 否 | 学分，数字自动转为字符串存储 |
| `source` | `string` | 否 | 否 | 数据来源：`manual` / `jw` / `import` 等 |
| `updated_at` | `string \| null` | 否 | 否 | 北京时间 ISO 时间戳 |
| `week_numbers` | `int[]` | 否 | 否 | 由 `weeks` 解析出的周次列表 |

> **重要：`manual` 与同步来源（`jw` / `import`）的差异**
> - 通过 `add` 或 `upsert`（新建）写入的记录固定为 `source="manual"`，在后续教务同步或课表导入中**持久保留**。
> - 对 `source="jw"` 或 `"import"` 的记录直接执行 `update` / `update_course` 会立即生效，但**下次同平台同步或重新导入时会被新数据覆盖**。
> - 对非 `manual` 记录执行 `delete` / `delete_course` 时，系统会把该记录的原始排课指纹写入 `ignored(kind='timetable')`，防止后续同步/导入重新复活。
> - **若要对同步/导入课程做永久自定义修改**：请在同一个 `apply` 批次中先 `delete` 原记录，再 `add` 一条新的 `manual` 记录。

---

## `POST /api/agent/v1/timetable/apply`

### 请求体

```json
{
  "dry_run": true,
  "expected_revision": 3,
  "operations": [
    {
      "op": "add",
      "client_ref": "op-1",
      "entry": {
        "day": 1,
        "start": 1,
        "end": 2,
        "name": "离散数学",
        "weeks": "1-16周",
        "room": "2-N201",
        "teacher": "王老师",
        "credit": "3.0"
      }
    }
  ]
}
```

- `dry_run`：布尔值，**默认 `true`**。传 `true`（或省略）时只做校验并返回预计结果（`applied: false`，状态为 `would_add` / `would_update` / `would_delete`），不写库、不建备份、不递增 `revision`、不推 SSE。
- `expected_revision`：可选非负整数（或 `null`）。先从 `GET /api/agent/v1/timetable` 或 `/courses` 读取 `revision` 并原样回传；若期间课表被界面/同步/其他 Agent 修改，将返回 HTTP `409`（含当前 `revision`）。
- `operations`：1–500 条操作数组，按顺序执行（后续操作可见前序操作的变更），整批原子提交——任意一条失败即全部回滚。每条操作可选带 `client_ref`（字符串，原样回显）。

### 支持的 Operation

1. **`add`**：新增人工课表记录（`source="manual"`）。
   ```json
   {"op": "add", "entry": {"day": 1, "start": 1, "end": 2, "name": "离散数学", "weeks": "1-16周"}}
   ```
2. **`update`**：按稳定 `id` 局部更新。
   ```json
   {"op": "update", "id": 12, "fields": {"room": "2-N305", "weeks": "1-14周"}}
   ```
3. **`delete`**：按稳定 `id` 删除（非 `manual` 行自动记录 `ignored` 指纹）。
   ```json
   {"op": "delete", "id": 12}
   ```
4. **`upsert`**：按 `match` 条件查找唯一行，实现幂等写入。
   - 匹配 `0` 行：合并 `match` 中的可写字段与 `entry`，新增一条 `manual` 行；
   - 匹配 `1` 行：用 `entry` 更新该行；
   - 匹配 `>1` 行：拒绝执行并返回 HTTP `422`（`ambiguous_match` + `matched_ids`），避免误改。
   ```json
   {
     "op": "upsert",
     "match": {"name": "操作系统", "day": 3, "start": 1},
     "entry": {"end": 2, "weeks": "1-16周", "room": "B201", "teacher": "陈老师"}
   }
   ```
5. **`update_course`**：批量更新某门课程的所有行。按 `name` 匹配；提供非空 `kch` 时同时限定 `kch`（省略或传 `null`/`""` 仅按 `name` 匹配）。找不到返回 `422 not_found`。
   ```json
   {"op": "update_course", "name": "线性代数", "kch": "00123", "fields": {"teacher": "周老师", "credit": "2.5"}}
   ```
6. **`delete_course`**：批量删除某门课程的所有行（规则同 `update_course`；非 `manual` 行自动记录 `ignored` 指纹）。找不到返回 `422 not_found`。
   ```json
   {"op": "delete_course", "name": "线性代数", "kch": "00123"}
   ```

### 响应格式

```json
{
  "ok": true,
  "dry_run": false,
  "applied": true,
  "revision": 4,
  "previous_revision": 3,
  "backup_path": ".cache/tmp/agent-backups/timetable-20261217T003000_123456Z.json",
  "summary": {
    "operations": 1,
    "added": 1,
    "updated": 0,
    "deleted": 0,
    "ignored_recorded": 0
  },
  "results": [
    {
      "index": 0,
      "client_ref": "op-1",
      "op": "add",
      "status": "added",
      "id": 15,
      "before": null,
      "after": { "...": "..." }
    }
  ]
}
```

成功提交（`applied: true`）后，`store.version`（即 `revision`）递增 1，并向 `/api/events`（SSE）广播一次 `reason="timetable"` 事件，已打开的桌面/手机页面自动刷新。

---

## 推荐工作流（安全、幂等）

1. 先读 `GET /api/agent/v1/manifest`（首次了解协议）和 `GET /api/agent/v1/timetable`（获取 `revision` 与准确 `id`）。
2. 发送 `POST /api/agent/v1/timetable/apply`（保持 `"dry_run": true`）检查 `summary` 与 `results` 是否符合预期。
3. 确认无误后，带着同一 `expected_revision` 发送 `"dry_run": false` 提交；若返回 `409`，重新读取课表再重试。

---

## `curl` 示例

```bash
# 1. 读取自描述契约
curl -s http://127.0.0.1:8789/api/agent/v1/manifest

# 2. 读取扁平课表行与当前 revision
curl -s http://127.0.0.1:8789/api/agent/v1/timetable

# 3. 按课程聚合读取
curl -s http://127.0.0.1:8789/api/agent/v1/courses

# 4. 预演（dry_run 默认 true，不写库）
curl -s -X POST http://127.0.0.1:8789/api/agent/v1/timetable/apply \
  -H "Content-Type: application/json" \
  -d '{"dry_run":true,"expected_revision":0,"operations":[{"op":"add","client_ref":"new-1","entry":{"day":1,"start":1,"end":2,"name":"离散数学","weeks":"1-16周","room":"2-N201","teacher":"王老师","credit":"3.0"}}]}'

# 5. 正式新增（dry_run: false）
curl -s -X POST http://127.0.0.1:8789/api/agent/v1/timetable/apply \
  -H "Content-Type: application/json" \
  -d '{"dry_run":false,"expected_revision":0,"operations":[{"op":"add","client_ref":"add-math","entry":{"day":1,"start":1,"end":2,"name":"离散数学","weeks":"1-16周","room":"2-N201","teacher":"王老师","credit":"3.0"}}]}'

# 6. 按 id 局部更新
curl -s -X POST http://127.0.0.1:8789/api/agent/v1/timetable/apply \
  -H "Content-Type: application/json" \
  -d '{"dry_run":false,"expected_revision":1,"operations":[{"op":"update","id":1,"fields":{"room":"2-N305","weeks":"1-14周"}}]}'

# 7. 按 id 删除（非 manual 自动写 ignored 防复活）
curl -s -X POST http://127.0.0.1:8789/api/agent/v1/timetable/apply \
  -H "Content-Type: application/json" \
  -d '{"dry_run":false,"expected_revision":2,"operations":[{"op":"delete","id":1}]}'

# 8. 远程（LAN / Tailscale）带 Token 调用
curl -s -X POST http://192.168.1.10:8789/api/agent/v1/timetable/apply \
  -H "Content-Type: application/json" \
  -H "X-Study-Inbox-Agent-Token: <TOKEN>" \
  -d '{"dry_run":true,"operations":[{"op":"update_course","name":"线性代数","fields":{"teacher":"李老师"}}]}'
```

---

## 错误码

错误响应采用结构化 `detail`：`{"detail": {"code": "...", "message": "...", "index": 0, ...}}`。

| HTTP | `code` | 含义 |
|---|---|---|
| `401` | `unauthorized` | 非回环写请求缺少 Agent Token |
| `403` | `forbidden` | 非回环写请求的 Agent Token 无效 |
| `409` | `revision_conflict` | `expected_revision` 与当前 `revision` 不一致（响应含 `current_revision` / `revision`） |
| `413` | `payload_too_large` | 请求体超过 2 MB 上限 |
| `422` | `invalid_request` | JSON 解析失败或顶层/操作结构错误 |
| `422` | `empty_operations` | `operations` 为空数组 |
| `422` | `too_many_operations` | 单批操作超过 500 条上限 |
| `422` | `unknown_op` | 不支持的 `op` 名称 |
| `422` | `unknown_fields` | 存在拼写错误或不可写字段 |
| `422` | `empty_fields` | `fields` 为空对象 |
| `422` | `validation_error` | 字段值不合法（星期/节次/周次/课程名等） |
| `422` | `not_found` | 指定的 `id` 或课程不存在 |
| `422` | `ambiguous_match` | `upsert` 的 `match` 命中多行（返回 `matched_ids`） |
| `503` | `db_error` | SQLite 写入失败（整批已回滚） |
