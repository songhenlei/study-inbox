# Android B v1 规格：手机端平台适配器 + 手机↔电脑任务同步

> 2026-12-17 并行实现规格（主会话定）。Android 与 PC 两端都按此对齐；实现者可在细节上补，但接口/字段/合并语义要一致。

## 0. 目标与范围

- **Android**：App 自己登录平台（App 自己的 WebView/CookieManager 会话）、自己跑 5 平台只读适配器、写手机本地库；**电脑关机也能用**。
- **PC**：共享/中转中心，给 iOS 网页和电脑浏览器看。手机负责的平台，PC 不再自己登录/抓取（避免两份数据打架）。
- **v1 同步范围**：tasks（作业/考试/通知）+ 任务级 ignored/deleted 状态 + 任务状态（done/todo/unknown）。
  - **不在 v1**：课表、成绩、网课进度、学期设置、manual 任务、课程级忽略/删除。这些后续阶段；不要在本单假装已同步。
- **平台**：`yiban`、`yuketang`、`jw`、`mooc`、`chaoxing`（5 个都要手机适配器；任务数据，只读）。
- **登录**：不能复用官方 App 的登录态，也不能复用 PC 的 cookie；手机 App 自己的 WebView 登录一次，cookie 存 App 私有存储；不 root、不无障碍、不读别的 App。
- **传输/鉴权**：手机连 PC（同一 Wi-Fi 的 LAN，或 Tailscale）的 Python LAN 服务；写请求使用与 agent 相同的 token 机制（回环免；非回环 `X-Study-Inbox-Agent-Token` 或 `Authorization: Bearer`，token 取 `STUDY_INBOX_AGENT_TOKEN` 或 `.cache/agent-token`）。v1 不依赖 Tailscale Funnel。
- **平台归属**：PC `meta['platform_owner']` JSON，如 `{"yiban":"phone"}`；缺省 `pc`。手机第一次带 `claim:true` 同步某平台时，PC 把该平台 owner 设为 `phone`。`owner=phone` 时 PC 的 `POST /api/sync/{platform}` 必须跳过（返回 200 `{"synced":0,"platform":...,"skipped":"phone_owned"}`，不要报错）。

## 1. 数据模型

- 任务字段与 PC `core/store.py` 的 `FIELDS` 一致：
  `id, source, native_id, type, title, course, start_at, due_at, due_date_hint, status, url, url_kind, source_state, last_synced_at, confirmed_at, created_at, updated_at`
- **id 规则沿用 PC `make_id`**：`native_id` 非空 → `f"{source}:{native_id}"`；否则按 PC 的 hash 规则。两端必须生成同一个 id。
- 手机本地库（Room 或 SQLiteOpenHelper 均可）：至少 `tasks`（同上字段）、`ignored(kind, ref)`、`deleted(kind, ref)`、`meta(key, value)`（last_synced_at/ops 等）。
- 手机本地用户动作先写本地并排队 `pending_ops`，同步成功后清空；离线时保留。

## 2. PC 端接口（新）

### `POST /api/device/sync`

鉴权：回环免 token；非回环必须带 Agent Token（同上）。路由放 Python worker；网关会转发非只读 `/api/*`。

**请求**：

```json
{
  "device_id": "android-<id>",
  "platform": "yiban",
  "claim": true,
  "items": [
    {
      "id": "yiban:hw:123", "source": "yiban", "native_id": "hw:123",
      "type": "homework", "title": "…", "course": "…",
      "start_at": null, "due_at": "2026-12-20T23:59:00", "due_date_hint": null,
      "status": "todo", "url": "https://…", "url_kind": "detail",
      "source_state": "ok", "last_synced_at": "2026-12-17T09:00:00",
      "confirmed_at": null
    }
  ],
  "ops": [
    {"op": "status", "id": "yiban:hw:123", "status": "done"},
    {"op": "status", "id": "yiban:hw:124", "status": "todo"},
    {"op": "ignore", "id": "yiban:hw:125"},
    {"op": "unignore", "id": "yiban:hw:126"},
    {"op": "delete", "id": "yiban:hw:127"}
  ],
  "client_time": "2026-12-17T09:00:00+08:00"
}
```

- `items` 是该平台**完整当前任务快照**（含本地已合并的用户状态），每个 `source` 必须等于 `platform`；无效数据整批 422，不做部分写（或至少返回明确错误，不静默跳过）。
- `ops` 是手机本地尚未同步的用户动作（可空）。`status` 走现有 `patch` 语义（`done` 自动补 `confirmed_at`，非 done 清掉）；`ignore/unignore` 走 `store.ignore/unignore('task', id)`；`delete` 走现有彻底删除（写 `deleted` 永久屏蔽）。
- `claim` 为 true 时把该平台 owner 设为 `phone`；缺省不改变 owner。
- PC 处理顺序：校验 → `upsert_many(items)`（沿用现有合并：保留已确认的 done、`deleted` 屏蔽、quiz 过滤/清理规则等）→ 应用 `ops` → 同现有同步一样跑 `prune_completed` / `prune_expired_exams`（以及平台 quiz 过滤，如适用）→ 组装响应。
- 失败：不留下半批（尽量单事务/失败回滚）；若做不到，写清语义并保证下次同步可修复。成功后 bump revision（持久化）并 `_notify_change('tasks')`。
- **PC 上的用户操作要能回流**：响应里的 `items/ignored/deleted` 是 PC 合并后的最终状态，包含 PC 端做的忽略/删除/状态改动。

**响应**：

```json
{
  "ok": true,
  "platform": "yiban",
  "owner": "phone",
  "revision": 123,
  "server_time": "2026-12-17T09:00:05+08:00",
  "items": [ /* PC 中该平台的任务行（含 todos/done/confirmed 等最终状态） */ ],
  "ignored": ["yiban:hw:125"],
  "deleted": ["yiban:hw:127"],
  "owns_platform": true
}
```

- `ignored`/`deleted` 是该平台相关任务 id 的当前集合（从 PC 的 `ignored`/`deleted(kind='task')` 中按 platform 前缀或 id 反查；要能支持手机应用它们）。
- `items` 以 PC 最终行返回；手机在同步成功后**用它替换本地该平台的任务集合并应用 flags**；`ops` 清空。
- 冲突规则（v1 简单版）：手机先推 items+ops，PC 合并后再把 PC 结果整包返回，手机以返回为准；同一字段双方同时改时以 PC 返回为准。写进文档。

### 平台归属接口（最小）

- `PUT /api/platform-owner/{platform}`，body `{"owner":"pc"|"phone"}`；写 `meta['platform_owner']`，返回 `{platform, owner}`；需要同样的本机/Origin/写保护。用于把手机负责的平台交回电脑。
- `GET /api/adapters` 的每项可加 `"owner": "pc"|"phone"`（可选；至少 PC 同步路由要按 owner 跳过）。

### PC 端实现位置/约束

- 新代码可放 `server/device_sync.py`（或在 `server/app.py` 内）；数据层方法加到 `core/store.py`；新增 `tests/test_device_sync.py`。**不要改 `server/agent_api.py` / `agent_api_v2.py` 的既有行为**；可复用其 token 判定逻辑（复制小函数也可以）。
- 不要改 `web/`、`android/`、`rust-core/`。Rust 正常网关会代理 `/api/device/sync`；Rust `--native` 不支持（写文档注明）。
- 文档：新增 `docs/device-sync.md`（请求/响应/归属/冲突/限制）；不要改 `docs/进展.md`/`docs/decisions.md`（主会话合并后统一写，避免多端冲突）。

## 3. Android 端（B v1）

以 PR #2（`pr-2`，Kotlin Compose 客户端）为 UI/工程底座，**改数据层**：

- 本地库：任务、ignored/deleted、meta、pending_ops；不再以 PC `/api/tasks` 为唯一数据源。
- 登录：为 5 平台各提供 App 内的 WebView 登录入口（或共用登录容器但 cookie 按域保存）；cookie 从 `CookieManager` 读取供适配器用；支持清除登录；过期提示重新登录。
- 适配器：5 个平台各一个只读适配器，产出与 PC 相同字段/ID 的 tasks；复用 PC `adapters/*.py` 的解析思路；学习通/MOOC 依赖页面/Playwright 的部分改 WebView JS 或 HTTP；不写、不提交、不刷课。
- 同步：
  - 本地同步（不依赖 PC）：App 打开/手动触发/可选 WorkManager（≥15min）→ 运行适配器 → upsert 本地 tasks（保留本地 done/ignored/deleted/confirmed）→ 本地清理规则（完成/过期/quiz 过滤与 PC 一致）。
  - 手机↔PC：设置里保存 PC 地址和 Agent Token；用户操作生成 pending_ops；同步时按规格 `POST /api/device/sync`（带 items/ops/claim），成功后用响应替换本地平台任务并清 pending_ops；失败保留本地/ops，下次重试。PC 不可达时手机仍可用本地数据。
  - 平台页显示本地登录状态/同步结果/错误，不再显示「请到电脑登录」。
- UI：保留 PR #2 的收件箱/详情/已忽略/平台/设置；平台页加登录/同步/清除登录；设置页加 PC 地址/token（可选）和本地库信息；所有原有 Compose 组件/测试尽量保留。
- 测试/构建：用本机工具：
  - `JAVA_HOME=<repo>\android\.gradle\tools\jdk17`
  - `ANDROID_HOME=<repo>\android\.gradle\tools\sdk`
  - Gradle 可用 `<repo>\android\.gradle\tools\gradle-8.9\bin\gradle.bat` 或 wrapper（`android/.gradle/tools` 在 main 工作树，不在 worktree；用 env 指向）。
  - 至少 `:core:test` 全过、`:app:assembleDebug` 能出 APK；真机没有就如实写未真机。若构建环境失败，先保证代码完整、单元测试过，报告写清卡点。
- 文档：更新 `android/README.md`（本版是 B：手机自己登录/本地库/推送电脑；PC 只做共享）；`docs/安卓-适配方案.md` 可追加 B 说明。不要改 `docs/进展.md`/`docs/decisions.md`（主会话统一写）。
- 不碰主工作树 `<repo>`；只在分配的 Android worktree 里工作并提交到自己的分支；不 push 到 main。

## 4. 验收（B v1）

1. 关闭 PC 服务，Android 仍能登录（或已有会话）并同步至少一个平台到本地库；数据在重启 App 后还在。
2. 一个平台（推荐先易班）端到端：手机登录→抓取→本地库→打开 PC（LAN）→手机点同步→PC 收到任务→iOS/电脑网页能看到；PC 上的忽略/状态再回手机。
3. 5 平台适配器都有实现；不能完成/受平台限制的在报告里列明（例如教务需 aPhone VPN/校园网）。
4. PC 的 `/api/device/sync` 有离线测试；平台 owner=phone 时 `/api/sync/{platform}` 跳过；owner 可交还。
5. 两边 id/schema/合并规则一致（PC 的 `make_id`、`FIELDS`）。
6. 不破坏现有测试；报告写清真实命令/结果/未做。

## 5. 分工与产物

- Android 单：Grok（worktree 基于 `pr-2`，分支 `work/android/20261217-local-sync`）→ 报告 `<repo-external-tmp>\sync-probe\IMPL-BY.md`。
- PC 端单：另派（worktree 基于 main，分支 `work/pc/20261217-device-sync`）→ 报告 `<repo-external-tmp>\sync-probe\IMPL-BZ.md`。
- 规格由主会话维护；有分歧以本文件为准，实现需要改规格时写进报告等主会话裁决。
