# Agent 页 + 日程表：实现规格（2026-12-17 用户确认）

> 用户 2026-12-17 追加的第三阶段目标，前两阶段（交付、调研）已收口。本文件是并行施工的**接口契约**；各工作流只改自己的目录，契约字段别改，确需扩展先停下报主会话。

## 0. 用户已确认的 4 个选择

| 问题 | 选择 |
|---|---|
| Rust 落点 | Agent **后端**放 `rust-core` 网关（工具调用/沙箱/config）；页面沿用现有 web 前端 |
| 沙箱边界 | **逻辑沙箱**：Agent 只能通过应用自己的 Agent API 改课表/日程/课程/任务，默认预览后确认；不能跑本机命令、不能任意读写文件/访问其他网络；key 只存本机 |
| 日程表规则 | 真实时钟轴：默认 06:00–24:00；拖动改开始时间、时长不变；拉底部手柄改结束时间；有起止时间的固定考试作为块显示在对应时间 |
| 模型接入 | OpenAI 兼容：用户填 base URL + model + key；用 function calling 调工具 |

范围：Windows/PC 端（web 前端 + Rust 网关 + Python worker）；Android B 版 v1 不纳入日程同步。

## 1. 数据模型与 Python API（worktree：schedule-api）

### 1.1 新表 `schedule_events`

```sql
CREATE TABLE IF NOT EXISTS schedule_events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  title TEXT NOT NULL,
  start_at TEXT NOT NULL,   -- 本地北京时间，naive ISO 'YYYY-MM-DDTHH:MM:SS'
  end_at TEXT NOT NULL,     -- 同上，必须 > start_at
  location TEXT,
  note TEXT,
  source TEXT NOT NULL DEFAULT 'manual',  -- manual | agent
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
```

校验：`title` trim 后 1..200 字；`start_at/end_at` 合法本地时间且 `end_at > start_at`、时长 ≤ 31 天；`location/note` ≤ 1000 字（缺省 null/空串统一）。时间格式沿用 `core.store.normalize_due` 的本地 naive 规范。

### 1.2 Worker HTTP API（`server/app.py`）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/schedule` | 返回数组（按 `start_at, id`）。可选 `?from=YYYY-MM-DD&to=YYYY-MM-DD`：与 `[from 00:00, to 24:00)` 有交集的才返回 |
| POST | `/api/schedule` | 201，建一条；body `{title,start_at,end_at,location?,note?}` |
| PATCH | `/api/schedule/{id}` | 部分更新 `{title?,start_at?,end_at?,location?,note?}`；404 不存在；422 校验失败 |
| DELETE | `/api/schedule/{id}` | `{"deleted":true}` |

- 写接口沿用现有本机写保护（Host/Origin/回环，参照 `/api/timetable` 的做法）；成功后 `_notify_change('schedule')`。
- 校验失败返回 422，detail 结构跟现有通道一致（便于前端显示）。
- 新建/改的时间按同一事务写，不与其他资源混。

### 1.3 Agent v2 扩展（`server/agent_api_v2.py`）

- `GET /api/agent/v2/schedule` → `{revision, count, events:[...]}`（只读，同 v2 鉴权）。
- `POST /api/agent/v2/apply` 新增 ops（默认 `dry_run=true`；整批单事务；成功后 revision+1、SSE reason=`schedule`；沿用 v2 的 `expected_revision`/备份/错误码）：
  - `schedule.add` `{title,start_at,end_at,location?,note?}`（`source='agent'`）
  - `schedule.update` `{id, title?,start_at?,end_at?,location?,note?}`
  - `schedule.delete` `{id}`
- `manifest` 的 operations 清单补上这三项；`state` 可带 `schedule_count`（不必塞全量事件）。
- 测试：store 往返/校验/重叠不禁止、API CRUD/范围过滤、agent v2 add/update/delete + dry_run + 原子回滚 + revision + 鉴权；全量 pytest 走隔离 basetemp。
- 文档：更新 `docs/agent-api-v2.md`（schedule 端点与 ops）与 `docs/decisions.md` 追加一条（如需）。**不要改** `docs/进展.md`、`README.md`、`docs/交付说明.md`、`docs/并行工作.md`、`docs/Agent页与日程表-spec.md`、`web/**`、`android/**`、`rust-core/**`。

## 2. 前端（worktree：schedule-ui）

只改 `web/**`（可加 tests 下前端专用检查脚本，文件名别和 Python 测试撞）。改 `web/` 必须把 `web/index.html` 四个 `?v=` 统一升到同一个新值。

### 2.1 文案与导航
- 所有用户可见的「课表」→「日程表」（侧栏、页标题、弹窗、空状态、导入区标题等；路由/内部 id 仍用 `timetable` 不动）。
- 侧栏新增「**Agent**」入口（放在「日程表」附近或管理组）；新增 Agent 页。

### 2.2 日程表（真实时钟轴）
- 数据来源：`GET /api/timetable`（课程，`week_numbers` + `day` 1..7 + `start/end` 节次 + name/room/teacher/kch/credit）、`GET /api/schedule`（日程）、`GET /api/tasks`（`type='exam'` 且有 `start_at`）、`GET /api/term`（`start` 学期第一周周一 YYYY-MM-DD、`times` 每节开始时间数组、`duration` 每节分钟数）。
- 轴线：7 天列 × 06:00–24:00 小时轴（1h 网格；拖动吸附 5 或 15 分钟，自定）；若某块超出 06:00–24:00 则轴自动向整点扩展（不要截掉内容），默认仍是 06:00–24:00。
- 选周：沿用现有周选择/学期设置；由 `term.start` 算该周周一日期。
- 课程块（timetable）：当 `week_numbers` 含当前周才显示；时间 = `times[start-1]` 到 `times[end-1]+duration`；高度与时间成比例。保留现有拖动（换天/换节，吸附到节次）与底部拉伸（改 end 节次）语义，视觉按真实时间排。
- 日程块（schedule）：`start_at` 所在日期在所选周内才显示；顶部按真实时间、高度 = end-start。**拖动改开始时间（时长不变，垂直吸附；可跨天列则改日期）**；**底部手柄拉伸改结束时间（最短 1 分钟）**；点击打开编辑（标题/日期+起止时间/location/note）可改可删；「新建日程」按钮同表单走 `POST /api/schedule`。
- 考试块（tasks，`type='exam'`）：有 `start_at` 且该日期在所选周才显示；`end` 用 `due_at`（若 `due_at > start_at`）否则 `start_at + 120 分钟`；只读（不可拖），样式与课程/日程区分，点击走现有任务详情/打开链接；无 `start_at` 的考试不上网格（列表照旧）。
- 重叠块要能分辨（横向错开或堆叠，自定）；块内文字至少显示标题与时间/地点。空状态照常。
- SSE：`app.js` 处理 reason=`schedule` 时如果当前在日程表页就刷新日程（可 150ms 防抖）；timetable 的刷新行为保持。
- 窄屏/手机：页面仍可用（可横向滚动或简化），别把按钮挤出屏。
- 版本号：`web/index.html` 四个资源一起升，例如 `?v=20261217ag`。

### 2.3 Agent 页（前端）
- 配置卡：Base URL、Model、API Key（password 输入；已保存时显示「已保存 key（本机）」不回显 key）；保存调 `PUT /api/assistant/config`；初始读 `GET /api/assistant/config`（`{configured, base_url, model, key_saved}`）。
- 对话区：输入框 + 「发送」+ 附件（`accept=".txt,.md,.json,.csv,.ics,.pdf"`，≤8MB，读成 base64）+ 可粘贴链接（后端识别）。显示用户/助手消息（用 textContent，别 innerHTML 注入）；忙碌态、错误提示。
- `POST /api/assistant/chat` 请求：`{ "message": "...", "files": [{"name":"a.txt","content_base64":"..."}], "history": [{"role":"user"|"assistant","content":"..."}] }`（history 可空）；响应：`{"reply":"...", "pending": null | {"id":"...", "summary":"...", "operations":[...]}}`。
- 有 `pending` 时显示预览卡：summary/operations 摘要 + 「确认应用」「取消」；确认 `POST /api/assistant/confirm {"id":"..."}` → 成功后提示并刷新日程表/课表；取消 `POST /api/assistant/cancel {"id":"..."}`。失败显示服务端 `detail`/message（兼容 detail 对象/字符串）。
- 页面说明一行：Agent 只通过本应用的接口改数据、先预览后确认、key 只存本机；不显示 key；刷新后会话可丢（不要求持久化聊天）。
- 静态资源版本一起升。

## 3. Rust Agent 后端（worktree：rust-agent）

只改 `rust-core/**`（+ 需要时 `docs/` 下新建 `docs/agent-assistant.md`）。`Cargo.toml/Cargo.lock` 可加依赖；需要 HTTPS 客户端（OpenAI 兼容是 https）。可选 `ureq`(rustls) / `reqwest`(blocking+rustls) 或 Windows WinHTTP（windows-sys 加 `Win32_Networking_WinHttp` 特性，系统栈）；选能**离线/可拉取并构建成功**的，报告写清理由。工具链：`<rust-toolchain>\cargo\bin`（cargo.exe），`RUSTUP_HOME=<rust-toolchain>\rustup`、`CARGO_HOME=<rust-toolchain>\cargo`，`TMP/TEMP` 指可写目录。构建 `cargo build --release --locked`（如新增依赖需先更新 lock 并确保 `--locked` 通过）。

### 3.1 路由（网关自己的 HTTP 服务，在代理 `/api/*` 到 Python worker 之前处理）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/assistant/config` | `{configured, base_url, model, key_saved}`；**绝不返回 key** |
| PUT | `/api/assistant/config` | body `{base_url, model, key?}`（key 空/缺省=保留原值）；保存到 `.cache/assistant-config.json`（本机、不进 git）；校验 base_url 为 http/https、model 非空 |
| POST | `/api/assistant/chat` | 见 2.3 的请求；调模型+工具循环；返回 `{reply, pending}` |
| POST | `/api/assistant/confirm` | `{id}`：把挂起的 dry-run 计划真正应用（worker agent v2 `dry_run=false`） |
| POST | `/api/assistant/cancel` | `{id}`：丢弃挂起计划 |

- 写接口（PUT/chat/confirm/cancel）沿用现有本机写入保护（Host/Origin/回环，参照仓库已有做法；非回环必须有 agent token）。
- 读 `.cache/assistant-config.json` 里的 key 只在调用模型时用；任何日志/响应/错误都不带 key。

### 3.2 输入处理（逻辑沙箱）
- **文件**：请求里 `files`（base64）：`.txt/.md/.json/.csv/.ics` 直接解 UTF-8 文本；`.pdf` 用已依赖的 `pdf-extract` 抽文本；单文件 ≤8MB，抽出的文本每文件截到 200k 字符、总 400k；不认的扩展名返回明确错误。**不得按名字读本机路径**。
- **链接**：从 message 里找 http(s) URL（最多 3 个）：只取公网 http/https（解析后拒绝回环/私网/链路本地/169.254.169.254/metadata 等；拒绝 file://、非 http 协议），超时 10s、≤1MB、只接受 text/html/plain/json，html 粗剥标签转文本，每个截 20k 字；失败写进上下文说明，不中断。**不发送本机 cookie/token**。用户链接获取失败就让用户粘贴正文。
- **上下文**：把当前 `schedule/timetable` 摘要（或通过工具读取）给模型。

### 3.3 模型与工具循环
- OpenAI 兼容：`POST {base_url}/chat/completions`（base_url 去掉尾部 `/`，已含 `/chat/completions` 则直接用；兼容用户填 `.../v1`），headers `Authorization: Bearer <key>`、`Content-Type: application/json`；body `{model, messages, tools, tool_choice:"auto"}`；解析 `choices[0].message`（content + tool_calls）。超时 60s、最多 6 轮工具调用。错误（401/429/5xx/网络）变成可读中文错误，不回显 key。
- **工具白名单**（Rust 执行，全部经 worker 的 agent v2 HTTP，不直接写库；worker 端口/基地址用启动参数已知值，token 读 `.cache/agent-token` 如有）：
  - `get_state`：读状态（`/api/agent/v2/state`）
  - `get_timetable`：`/api/agent/v2/timetable`
  - `get_schedule`：`/api/agent/v2/schedule`
  - `get_tasks`：`/api/agent/v2/tasks`（可选 type 过滤）
  - `propose_timetable_ops`：把 ops 走 `/api/agent/v2/apply` `dry_run=true`；成功则登记 pending
  - `propose_schedule_ops`：同上，ops 用 `schedule.*`
  - 不允许 shell、文件系统任意读写、任意 URL 抓取、任意 API。
- **pending 计划**：内存存储 `id → {ops, expected_revision?, created_at}`，TTL 10 分钟、最多 20 条；`chat` 的最后一次 dry-run 成功计划作为 pending 返回（`summary` 可给中文摘要 + `operations` 原样）；`confirm` 校验 revision 后用 `dry_run=false` 提交，冲突/错误如实返回并保留或清理（写清规则）；`cancel` 直接删。确认前**不落库**。
- 系统提示词写清：只读/只通过工具改数据、先提方案、不要编造、数据范围、当前日期、用户给的偏好；本版不做多会话持久化。

### 3.4 测试与交付
- `cargo test`：config 读写（不回显 key）、文件文本/PDF 提取、URL 提取与 SSRF 拒绝、OpenAI 响应/工具调用解析（可用本地 mock `tiny_http` 服务；provider 允许 http://127.0.0.1 用于测试）、pending/confirm/cancel 逻辑（mock worker 或可注入）、写保护。
- 构建：`cargo test` + `cargo build --release --locked` 通过；把新 `rust-core/bin/study-inbox-gateway.exe`（以及如需要 `study-inbox-app.exe`）替换为本次构建产物（这些是入库文件；报告写字节数/SHA256）。确保未配置 key 时既有功能/健康检查不受影响。
- 报告：`<repo-external-tmp>\rust-agent\报告.md`（允许覆盖）+ `work.log`；写 commit、改动文件、测试结果、构建大小、未做项。

## 4. 并行规则
- 三个 worktree 各自只改自己目录（见上）；不改 spec 文档；不 merge/push；各自分支提交并报告 commit。
- 完成后主会话合并、联调（真实 mock/真实 API）、文档与打包。
- 测试隔离：Python 用 `.cache/tmp` + `--basetemp`；Rust 用可写 `TMP`；前端 `node --check` + 现有 UI 检查；不要碰生产 8789/8790/生产库。

## 5. 2026-12-17 14:xx 追加（覆盖 2.3 / 3.3 的旧口径）

- 用户追加：Agent 页改成 **DSH 风格会话式界面**——左侧会话列表可新建/切换/重命名/删除，右侧聊天；会话历史**要持久化**（Rust 网关 `.cache/assistant-sessions.json`，接口见 `docs/agent-assistant.md`「会话」一节）；**模型 key 仍然全局只有一份**（`GET/PUT /api/assistant/config`），不按会话配置。
- 原 2.3 的「刷新后会话可丢（不要求持久化聊天）」已作废；`/api/assistant/chat` 带 `session_id` 时后端用会话历史，不再用前端 `history`。
- 前端会话界面实现：`48b433c`（合 `2b1c7ed`）；后端会话接口：`ef027a0`（合 `96eff60`）。详见 `docs/进展.md`。
