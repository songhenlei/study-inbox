# Rust 网关 Agent 接口

Agent 接口由 PC 端 Rust 网关处理。兼容模式下，网关经启动参数指定的回环端口访问 Python worker 的 `/api/agent/v2`。日程工具需要支持 Agent v2 日程契约的 worker。独立 Rust、演示和只读模式没有 worker，应用数据工具会报告服务不可用。

## 接口

| 方法与路径 | 请求 | 成功响应 |
| --- | --- | --- |
| GET `/api/assistant/config` | 无 | `{configured, base_url, model, key_saved}` |
| PUT `/api/assistant/config` | `{base_url, model, key?}` | 同 GET |
| POST `/api/assistant/chat` | `{message, files?, history?, session_id?}` | `{reply, pending}`，带 `session_id` 时另返回 `session_id` 和 `title` |
| POST `/api/assistant/confirm` | `{id}` | `{ok: true, revision}` |
| POST `/api/assistant/cancel` | `{id}` | `{cancelled: true}` |

配置文件是项目根目录下的 `.cache/assistant-config.json`，由网关在本机原子替换。API Key 在文件内以明文保存，接口只返回 `key_saved` 标志。PUT 省略 `key` 或传空字符串保留旧值。保存时需提供非空模型和 HTTP(S) Base URL，可填写 `/v1` 或完整 `/chat/completions` 路径。提供商使用 HTTPS 时，网关校验 TLS 证书。本机部署的提供商也可使用 HTTP。

网关沿用 Host、Origin 和 `Sec-Fetch-Site` 写保护。写请求的 peer 或 `X-Forwarded-For` 中有非回环来源时，须另带 `X-Study-Inbox-Agent-Token` 或 `Authorization: Bearer …`。Token 优先读取 `STUDY_INBOX_AGENT_TOKEN`，其次读取项目根目录下的 `.cache/agent-token`。

## 对话和输入

- `message` 是最多 20,000 字符的字符串。可以发送仅含附件的消息，此时 `message` 传空字符串。
- `files` 的元素为 `{name, content_base64}`。最多 8 个附件，聊天请求上限 48 MiB，每个附件解码后上限 8 MiB。支持 UTF-8 的 TXT、MD、JSON、CSV、ICS，以及有文本层的 PDF。文件名仅用于选择解析器和标记内容。附件文本每项最多 200,000 字符，总计最多 400,000 字符。PDF 在有解析超时的独立子进程中处理，扫描件需要先转文字。
- 未传 `session_id` 时，`history` 可传至多 40 条 `{role, content}`。只接受 `user` 和 `assistant`，每条最多 20,000 字符。
- 网关尝试读取当前 `message` 中前 3 个 HTTP(S) 链接。每个链接含 DNS 在内最多 10 秒、最多 1 MiB，接受 HTML、纯文本、JSON，HTML 粗略去标签，每项最多保留 20,000 字符。失败原因随上下文传给模型，可改为粘贴正文。链接请求使用直接连接，检查解析结果并固定连接地址，拒绝本地及非公网地址、重定向和带凭据的 URL。链接请求不携带 Cookie、模型 Key 或 worker Token。
- 模型提供商可收到消息、历史、提取的附件文本、链接文本和模型请求读取的学习数据。模型调用使用 Bearer Key，每次超时 60 秒，最多执行 6 轮工具调用，之后请求一次纯文本答复。每轮最多 16 个工具调用。
- 模型名以 `deepseek` 开头（忽略大小写），或配置地址的主机名为 `api.deepseek.com` 时，模型请求发送 `reasoning_effort: "low"`，以缩短生成预览时的推理时间。DeepSeek 返回的工具调用推理内容会随同轮工具结果回传给模型。其他提供商的请求省略该参数。

## 会话

| 方法与路径 | 请求 | 成功响应 |
| --- | --- | --- |
| GET `/api/assistant/sessions` | 无 | 200 `{sessions: [会话摘要, ...]}` |
| POST `/api/assistant/sessions` | `{title?}` | 201 会话摘要，新建时 `message_count` 为 0 |
| GET `/api/assistant/sessions/{id}` | 无 | 200 `{id, title, created_at, updated_at, messages}` |
| PATCH `/api/assistant/sessions/{id}` | `{title}` | 200 更新后的会话摘要 |
| DELETE `/api/assistant/sessions/{id}` | 无 | 200 `{"deleted":true}` |

- 会话摘要为 `{id, title, created_at, updated_at, message_count}`。列表按 `updated_at` 降序，同秒按 `created_at` 降序。所有时间字段都是整数 epoch 秒。消息为 `{role, content, created_at}`，按追加顺序返回。会话 ID 是随机的 32 位十六进制字符串。
- 创建时省略标题或传入空白标题会使用「新会话」。创建和改名的标题去除首尾空白后须有 1 至 100 字，标题不合法返回 422。按 ID 操作时，会话不存在返回 404。
- 聊天请求带 `session_id` 时，网关先查找会话，取已存的最后 40 条 `role/content` 消息作为模型历史，并忽略请求自带的 `history`。模型成功答复后，网关一次性追加用户消息原文和助手答复、更新 `updated_at`，并返回 `{reply, pending, session_id, title}`。模型失败时保留原错误响应和会话内容。
- 首条用户消息会为标题为空或「新会话」的会话生成标题，取去除首尾空白后的前 30 字。首条用户消息只有附件时保留原有标题。
- 省略 `session_id` 时沿用旧客户端流程，使用请求中的 `history`，返回 `{reply, pending}`，本轮对话不落盘。
- 项目根目录的 `.cache/assistant-sessions.json` 在本机明文保存会话，网关串行读写并原子替换快照。附件和链接提取的正文、工具结果及 pending 预览不随会话写入文件。会话无跨设备同步，全部会话共享现有全局模型配置。确认和取消继续使用预览 ID。

## Agent 页（前端）

`web/` 的 Agent 页是 DSH 风格的两栏聊天界面：左栏会话列表（新建、切换、内联重命名、删除确认），右栏消息流 + 底部输入区（自动增高 textarea、Enter 发送 / Shift+Enter 换行 / 输入法组合中不误发、附件 chip）。助手消息用纯 DOM 构建的安全 Markdown 渲染（不写 `innerHTML`，外链仅 http/https）。模型配置只此一份全局设置，在页面头部齿轮弹窗里改 base URL / model / key，key 不回显。`POST /api/assistant/chat` 发送时带 `session_id`、不再传 `history`。切换会话会清掉未确认的预览卡（pending 只在内存）；确认/取消后刷新日程表与任务列表。窄屏（≤760px）侧栏收成抽屉。

## 外部 Agent v2 接口

外部软件可直接调用 `/api/agent/v2` 读取教务成绩与创新创业/二课学分、通过成绩显隐偏好操作隐藏或恢复单科成绩，以及下载 `schedule.ics`。路径、请求示例和鉴权见 [Agent v2 契约](agent-api-v2.md)。

## 工具与确认

- `get_state`、`get_timetable`、`get_schedule`、`get_tasks` 读取固定的 worker Agent v2 端点，`get_tasks` 可按 `type` 筛选，传 `include_ignored: true` 可查找待取消忽略的任务。
- `propose_timetable_ops`、`propose_schedule_ops`、`propose_task_ops` 仅接受各自资源的白名单操作，提交给 worker 时固定为 `dry_run: true`。一次对话返回最后一个成功预演，格式为 `{id, summary, operations}`。没有成功预演时 `pending` 为 `null`。
- `propose_task_ops` 支持 `task.add`（`entry` 必填 `title`、`type`）、`task.update`（`id` 和 `fields`）、`task.delete`（永久删除）、`task.ignore` 和 `task.unignore`（后三者使用 `id`）。添加时未指定类型，由助手按内容判断为作业、考试或通知，无法判断时按作业处理。可写字段、校验和同步覆盖规则见 [Agent API v2 的任务操作](agent-api-v2.md#2-任务task)。worker 返回的结构化校验错误会随工具结果传给模型。
- 工具没有 shell、任意文件访问、任意 URL 或通用 API 能力。确认接口只接受网关生成的预览 ID，使用原操作与预演版本提交 `dry_run: false`，由 worker 检查版本并执行事务。
- 预览仅存在网关内存中，10 分钟过期，最多 20 条，满额淘汰最早的一条。取消直接删除。确认在请求 worker 前消耗 ID，包括冲突、校验失败及网络失败。遇到失败请先刷新数据，再生成新预览。重启网关会清空预览。

## 错误

错误响应含 `detail`，它可以是字符串，也可以是 worker 返回的结构化错误。模型提供商的原始错误正文不会转发。

| HTTP 状态 | 情况 |
| --- | --- |
| `400` / `403` | Host 或 JSON 无效，或者写保护拒绝 |
| `404` / `405` | 未知接口、会话不存在、预览过期或已消耗，或者方法不适用。worker 缺少对应端点时也可能返回 `404` |
| `409` | worker 数据版本冲突。worker 返回的 `current_revision` 等字段可用于显示冲突详情 |
| `413` / `422` | 请求或附件超限，配置或输入无效，或者 worker 校验失败 |
| `429` | 模型限流或额度不足 |
| `500` / `502` / `503` / `504` | 本机配置或会话读写异常，模型鉴权、连接或响应异常，worker 不可用，或者模型请求超时 |
