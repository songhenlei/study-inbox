# 文档索引

> 2026-12-18 审计收口。先看 **现状** 和 **并行工作** 两页，其余按需翻。
> 状态标记：⭐ 现在有效 / 🚧 计划中 / 🕘 历史快照（只当记录，不要照它操作） / 🗂 调研资料。

## 现在先看

| 文档 | 是什么 | 状态 |
|---|---|---|
| [../README.md](../README.md) | 项目入口：一句话定位、安装、启动、平台 | ⭐ |
| [../PORTFOLIO.md](../PORTFOLIO.md) | **作品集 / 案例复盘**：缘起、截图、架构、工程难点与诚实边界（公开版） | ⭐ |
| [portfolio/CourseSail-作品说明文档.pdf](portfolio/CourseSail-作品说明文档.pdf) | 21 页作品说明文档（公开 PDF） | ⭐ |
| [总目标.md](总目标.md) | 2026-12-17 用户确认的总目标：五平台聚合、Agent 适配、Android、iOS、Windows | ⭐ |
| [进展.md](进展.md) | **当前状态 + 时间线**（每完成一块追加一条） | ⭐ |
| [并行工作.md](并行工作.md) | 谁在做什么、目录边界、共享文档怎么追加 | ⭐ |
| [启动-Rust网关.md](启动-Rust网关.md) | 正常启动、端口表、浏览器分别开在哪 | ⭐ |
| [交付说明.md](交付说明.md) | 给同学/新电脑：打包、启动、验证 | ⭐ |
| [agent-api.md](agent-api.md) | Agent 改课表/课程的接口（`/api/agent/v1`） | ⭐ |
| [agent-api-v2.md](agent-api-v2.md) | Agent 全量可编辑接口（`/api/agent/v2`，含日程）、学期设置与 CLI | ⭐ |
| [agent-assistant.md](agent-assistant.md) | Agent 页后端（Rust 网关 `/api/assistant/*`）：OpenAI 兼容、工具白名单、逻辑沙箱、预览确认与 key 配置 | ⭐ |
| [device-sync.md](device-sync.md) | 手机↔电脑任务同步（`/api/device/sync`、平台归属） | ⭐ |
| [android-local-sync.md](android-local-sync.md) | B 方案规格：Android 手机适配器 + 本地库 + 双向同步 | ⭐ |
| [skills/study-inbox-editor/SKILL.md](skills/study-inbox-editor/SKILL.md) | Study Inbox Agent Skill 草案（操作流程、红线与 CLI 示例） | ⭐ |
| [ios-web.md](ios-web.md) | iOS Safari / 添加到主屏幕的网页端计划 | 🚧 |
| [Agent页与日程表-spec.md](Agent页与日程表-spec.md) | 第三阶段：Agent 菜单页（Rust 后端 + 逻辑沙箱 + OpenAI 兼容）与日程表（真实时钟轴/日程/考试块）实现规格（已实现） | ⭐ |
| [decisions.md](decisions.md) | 架构与范围决策记录（ADR） | ⭐ |

## 平台与接口

| 文档 | 内容 |
|---|---|
| [adapters.md](adapters.md) | 适配器契约 |
| [interfaces/chaoxing.md](interfaces/chaoxing.md) | 学习通 |
| [interfaces/yiban.md](interfaces/yiban.md) | 易班优课 |
| [interfaces/yuketang.md](interfaces/yuketang.md) | 雨课堂 |
| [interfaces/mooc.md](interfaces/mooc.md) | 中国大学 MOOC |
| [interfaces/zstu-jw.md](interfaces/zstu-jw.md) | 正方教务（课表/考试/成绩/校历） |
| [interfaces/zstu.md](interfaces/zstu.md)、[zstu-net.md](interfaces/zstu-net.md) | 学校站点与网络访问记录 |
| [interfaces/zstu-sports.md](interfaces/zstu-sports.md) | 校园跑（`tygl`，未接适配器） |
| [interfaces/volunteer.md](interfaces/volunteer.md) | 志愿汇（未接） |
| [数据与授权说明.md](数据与授权说明.md) | 数据范围、只读边界、凭据说明 |

## 测试与性能

| 文档 | 内容 | 状态 |
|---|---|---|
| [验证-状态样本矩阵.md](验证-状态样本矩阵.md) | 362 条合成状态样本矩阵与覆盖说明 | ⭐ |
| [性能-基准与优化.md](性能-基准与优化.md) | 历史基准、GZip、SSE、首屏优化 | 🕘（数字未复测） |
| [评审-回归复查.md](评审-回归复查.md) | 12-16 BC 回归复查 | 🕘 |
| [验收报告.md](验收报告.md) | 12-14 验收快照 | 🕘 |

## 交付 / 答辩 / 客户端

| 文档 | 内容 | 状态 |
|---|---|---|
| [答辩速查.md](答辩速查.md) | 90 秒演示动线 + 评委追问 | ⭐ |
| [答辩提纲.md](答辩提纲.md) | 答辩叙事骨架 | ⭐ |
| [Windows-打包验收-2026-12-17.md](Windows-打包验收-2026-12-17.md) | Windows 历次分发包、干净目录安装验收与 12-18 待补记录 | ⭐ |
| [应用壳-WebView2.md](应用壳-WebView2.md) | 桌面 `study-inbox-app.exe` 壳 | ⭐ |
| [安卓-适配方案.md](安卓-适配方案.md) | Android 端方案与限制 | ⭐ |
| [Rust迁移-夜间接力.md](Rust迁移-夜间接力.md)、[Rust平台适配-第一轮.md](Rust平台适配-第一轮.md) | Rust 独立模式与适配器离线验收 | ⭐/🕘 视章节 |
| [移动端 v3 规格](mobile-v3-网页同构.md) | 与电脑版对齐的界面、操作与验收 | ⭐ |
| [Android 原生客户端](../android/README.md) | 安装、构建与模拟器验证 | ⭐ |
| [iOS 原生客户端](../ios/README.md) | v3 使用、XcodeGen 与 45 项 XCTest | ⭐ |
| [iOS 侧载指南](../ios/SIDELOAD.md) | 最终 IPA、签名安装与真机复验 | ⭐ |
| [课帆 CourseSail 品牌](../brand/README.md)、[Android 图标验收](android-品牌图标.md) | 双帆图标、设计与导出 | ⭐ |

## 调研

| 文档 | 内容 |
|---|---|
| [项目目标与平台调研.md](项目目标与平台调研.md) | 立项目标与平台取证 |
| [调研-作业发布渠道.md](调研-作业发布渠道.md) | 作业发布渠道调研 |
| [调研-账号实际使用情况.md](调研-账号实际使用情况.md) | 账号里的实际在用课程 |
| [调研-学生标准清单.md](调研-学生标准清单.md) | 学生事务清单 |
| [调研-学校官网信息清单.md](调研-学校官网信息清单.md) | 学校官网信息清单 |
| [调研-智慧树-U校园-兼容性.md](调研-智慧树-U校园-兼容性.md) | 暂不接平台的结论 |
| [调研-个人信息-2026-12-17.md](调研-个人信息-2026-12-17.md) | 校园官网个人信息全量调研（教务 50 菜单、18 个查询入口、各站点卡点与合规边界） |
| [调研-个人信息清单-2026-12-17.md](调研-个人信息清单-2026-12-17.md) | 个人信息接入清单：字段/本人零值/他人价值/只读可接 + Top 5 优先级 |
| [协作摘要.md](协作摘要.md) | 12-13 开工摘要（历史） |

## 历史文件（只读）

| 文档 | 说明 |
|---|---|
| [交接-2026-12-17.md](交接-2026-12-17.md) | 12-17 当日交接快照 |
| [交接-2026-12-16.md](交接-2026-12-16.md) | 12-16 会话交接；启动方式已被后续文档覆盖；已脱敏 |
| [待办-2026-12-16.md](待办-2026-12-16.md) | 12-16 目标待办（已完成/过期） |
| [夜间接力-2026-12-14.md](夜间接力-2026-12-14.md)、[夜间接力-2026-12-16.md](夜间接力-2026-12-16.md) | 夜间接力记录 |
| [评审-Rust重写评估与原型.md](评审-Rust重写评估与原型.md) | Rust 重写评估（历史） |
| [验收报告.md](验收报告.md) | 12-14 验收（历史） |

> 历史文件不要当现状读；看进度以 [进展.md](进展.md) 顶部为准，看分工以 [并行工作.md](并行工作.md) 为准。
