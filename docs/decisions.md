# 决策记录（ADR）

一条决策三行：**决定 / 原因 / 替代方案**。只增不改；要改就新开一条并写原因。

D0 是 2026-12-13 立项时的决定。现在以 D1 为准，D0 正文不改。

---

## D0-01 · 产品形态：学习事务收件箱，不做内容聚合

- 决定：只聚合"作业 / 考试 / 通知"的元数据，正文留在原平台，点击深链跳转。
- 原因：内容聚合要授权且碰著作权；事务聚合的输入是用户自己的账号，天然有护城河。
- 替代：课程资料问答、错题诊断、AI 课堂 —— 输入不私有，通用 AI 可替代。

## D0-02 · 技术栈待定

- 决定：待定（本地桌面 / 本地 Web 二选一）。
- 原因：本地 Web 开发快、演示方便；桌面端更符合"数据不出本机"的故事。
- 替代：Electron / Tauri / 纯本地 FastAPI + 浏览器。

## D0-03 · 一期适配器只做两个

- 决定：学习通 + 正方教务系统。
- 原因：覆盖"作业/考试"两类最高频事务，7 天做得完。
- 替代：一次上五个平台 —— 集成风险不可控。

## D1-01 · 运行形态：本机网页，正常启动用 Rust 网关

- 决定：产品是本机网页。`start.cmd` 用 `rust-core` 网关听 8789（页面和六个只读 GET），其余 API 交给隐藏的 Python worker。`lan` 和 `demo` 仍直接起 Python。主界面用 `cmd /c start` 打开默认浏览器。
- 原因：D0-02 把技术栈留成待定。后面的实现已经固定，再写「待定」会让人去找 8788 和独立 Edge 窗口。
- 替代：继续只跑一个 Python 进程（网关缺失时的回退）；或把同步也迁到 Rust（还没做）。

## D1-02 · 适配器范围：五个只读来源

- 决定：注册学习通、易班优课、雨课堂、教务、中国大学 MOOC。闪动校园、智慧树、U 校园不自动同步。
- 原因：D0-03 的「一期只做学习通 + 教务」是 12-13 的范围。代码里另外三家已经接上，文档如果仍写「未接 / 暂缓」会和设置页不一致。
- 替代：维持两个平台，把其余入口藏起来。

## D1-03 · 教务不承诺公网直连

- 决定：教务同步以校园网或 aTrust 为前提。公网返回 483 时向用户报 `NEEDS_VPN`，不把 2026-12-15 白天的公网探测写成可用方案。
- 原因：当天晚些时候和 12-16 的实测是 483。代码仍会探测公网再失败，探测不等于成功。
- 替代：删掉 `zstu_net.py`。它还被用来描述其他校园站的解析，所以保留文件，但文档不再承诺教务免 VPN。

## D1-04 · 新增 Agent 专用课表/课程编辑命名空间（`/api/agent/v1`）

- 决定：在 Python worker 侧新增 `/api/agent/v1`（`manifest` / `timetable` / `courses` / `timetable/apply`），提供扁平稳定 ID、默认 `dry_run` 预演、单事务原子批量写入、`expected_revision` 409 乐观并发、落盘前备份快照与「本机回环免 token、非回环强鉴权」策略，不改动现有 `/api/timetable*` 与前端编辑接口。
- 原因：现有 `/api/timetable` 返回折叠 `alternates` 形态且仅支持单条 CRUD，不适合 LLM/CLI Agent 安全批量改课表或按课程批量维护；独立命名空间能保持向后兼容并提供自描述契约与原子回滚。
- 替代：直接改造 `/api/timetable` 响应结构或给前端写接口加批处理 —— 会破坏现有前端/Rust 网关只读契约与既有测试。

## D1-05 · 扩展 Agent 全量接口（`/api/agent/v2`）、持久化 `revision`、服务端学期设置与 CLI/Skill

- 决定：保留 `/api/agent/v1` 不变，新增 `/api/agent/v2` 全量接口（覆盖课表/课程/任务/忽略含课表指纹/永久屏蔽/学期设置，支持跨资源单事务 `POST /api/agent/v2/apply` 与只读查询 `online-courses/grades/adapters`），将 `store.version` 持久化到 `meta['store_revision']`，新增 `GET/PUT /api/term` 读写 `meta['term_settings']`（与 `jw` 校历分键隔离），并提供纯标准库 CLI（`scripts/study-inbox-agent.py`）和 Skill 草案（`docs/skills/study-inbox-editor/SKILL.md`）。允许修改非 `manual` 同步任务但标记 `sync_overwrite_risk: true`，成绩/网课进度/凭据/打开外链/同步触发保持严格只读或禁止。
- 原因：v1 仅覆盖课表且内存 `store.version` 重启归零、学期设置仅在浏览器 `localStorage`；全量扩展可让 Agent 统一维护收件箱待办/课表/作息表，同时通过持久化乐观锁、默认 `dry_run` 与写前快照保障安全。
- 替代：仅放开部分 UI 已有按钮对应的单条接口，或把学期设置继续留在浏览器 —— 无法满足 Agent 跨资源批量维护与多端共享作息表需求；前端 `web/` 迁移与 SSE 课表刷新留待下一单 BY，避免跨工作流混改。

## D1-06 · Android 走 B 方案：手机端适配器 + 本地库 + 手机↔电脑任务同步

- 决定：Android App 自己在 App 内 WebView 登录 5 个平台、自己跑只读平台适配器、写手机本地库；PC 只做共享/中转 hub（给 iOS 网页和电脑浏览器看）。手机通过 `POST /api/device/sync` 把任务 items/ops 推给 PC、拿回合并结果；PC 用 `meta['platform_owner']` 区分平台归属，owner=phone 时 PC 不再抓该平台。v1 只同步 tasks + 任务级状态/忽略/删除，双向。
- 原因：官方 App 的登录态不能复用（Android 沙箱）；用户要手机不依赖电脑登录和数据，同时 iOS 网页仍看电脑状态。A 方案（PR #2 纯 PC 客户端）登录仍只在电脑，不满足这一点，只保留作 Compose UI/工程底座。
- 替代：A（保留纯 PC 客户端）更简单但不满足手机独立；或手机/电脑各自抓同一平台 → 数据会分叉，不采用。详见 [android-local-sync.md](android-local-sync.md)。

## D1-07 · 日程事件独立成表，并由 Agent v2 原子维护

- 决定：新增 `schedule_events`（本地 naive 起止时间）与 Worker `GET/POST /api/schedule`、`PATCH/DELETE /api/schedule/{id}`；`/api/agent/v2` 增加只读 `GET /schedule` 与 `schedule.add/update/delete`（默认 `dry_run`、单事务、`source=agent`）。不改课表表，不改 v1。
- 原因：日程是时钟轴上的一次性事件，和按周重复的课表行、收件箱任务不是同一模型。Agent 需要先预览再确认，并与现有 revision / 备份 / 鉴权共用一条写入通道。
- 替代：把日程塞进 `tasks` 或 `timetable`。那样会和作业同步、周课表语义缠在一起，也会碰到现有前端和 Rust 只读契约。

## 模板

## D?-?? · 标题

- 决定：
- 原因：
- 替代：
