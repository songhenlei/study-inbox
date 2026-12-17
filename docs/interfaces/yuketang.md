# 雨课堂（yuketang.cn）接口记录

日期：2026-12-14。账号：本人学生号，网页版微信扫码登录。

## 登录

- 网页版：`https://www.yuketang.cn/` → 微信扫码 → 落到 `/v2/web/index`
- 登录态：cookie `sessionid`（域 `.yuketang.cn`）
- 本项目的保存方式：`python adapters/login.py --platform yuketang` → `.cache/yuketang-cookies.json`

## 已验证的只读接口

| 用途 | 接口 | 返回 |
|---|---|---|
| 用户信息 | `GET /v2/api/web/userinfo` | 姓名、学号、user_id |
| 课程列表 | `GET /v2/api/web/courses/list?identity=2` | `data.list`（学生视角为 `identity=2`，共 18 门；`identity=1` 为教师视角） |
| 待考考试 | `GET /api/v3/classroom/on-lesson-upcoming-exam` | `data.onLessonClassrooms` / `data.upcomingExam` |
| 基础信息 | `GET /api/v3/user/basic-info` | 用户资料 |
| 课堂 SKU（待办和章节进度） | `GET /c27/online_courseware/course/classroom/{cid}/0/sku_list/?term=latest&uv_id=2962&classroom_id={cid}` | `data.data_list[].sku_id`（需 `xtbz: ykt`、`xt-agent: web`、`classroom-id` 等课堂请求头） |
| 未完成待办 | `GET /c27/online_courseware/course/classroom/{cid}/{sku}/todo_list/?client_type=web` | `data.result[]`（`name`、`type`、`link_url`、`score_deadline_ts`） |
| 学习日志 | `GET /v2/api/web/logs/learn/{cid}?actype=-1&page=0&offset=50&sort=-1` | `data.activities[]`（课堂/公告/作业/试卷活动） |
| 慕课章节树 | `GET /mooc-api/v1/lms/learn/course/chapter?cid={cid}&sign={sku}` | `data.course_chapter[].section_leaf_list[]`（含 `id`、`name`、`leaf_type`） |
| 章节完成进度 | `GET /mooc-api/v1/lms/learn/course/schedule?cid={cid}&sign={sku}` | `data.leaf_schedules`（`{leaf_id: 0|1}`） |

### 慕课章节 `leaf_type` 与网课页映射（2026-12-16 实测）

- `leaf_type = 0` → 视频（`kind="video"`，深链 `/v2/web/xcloud/video-student/{cid}/{leaf_id}`）
- `leaf_type ∈ {4, 5, 6}` → 习题/测验/试卷（`kind="quiz"`，深链给课程主页 `/v2/web/studentLog/{cid}?university_id=2962&platform_id=3`，不直接进作答页）
- `leaf_type = 8` → 课堂 PPT / 授课课件（**忽略**，不计入视频/章节测验网课）
- **实测结果（2026-12-16）**：当前学生账号 18 门雨课堂课程中，仅 2 门（`中国近现代史纲要`、`思想道德与法治`）有 `course_chapter` 数据，且全部为 `leaf_type=8`（课堂 PPT），无视频或章节测验，因此 `online_courses` 实测产出 **0 门**（按规则自动排除，不编造）。

### 课程公告 `type = 9` 溯源与修正（2026-12-16）

- 实测核查 `思想道德与法治`（`cid=31681295`）活动 `id=58612002`（标题「社会实践作业」）：
  - `logs/learn` 原始返回 `{"type": 9, "id": 58612002, "courseware_id": "28771332", "title": "社会实践作业", "hasRead": true}`；
  - 在雨课堂课程页「公告」栏中对应 2026-10-27 发布的纯文字通知（「第8-9周是社会实践周……第10周上课上交打印稿」），**并非雨课堂线上作业提交通道**。
- 修正：`adapters/yuketang.py` 中 `type == 9` 一律归为 `notice`（不再因标题含「作业」误归为 `homework` / `unknown`），并按 `hasRead` 映射 `done` / `todo`。

## 适配器现状

`adapters/yuketang.py`：

- `sync()` 输出 `{"tasks": [...], "scores": [], "scores_complete": true, "online_courses": [...], "online_courses_complete": true}`
- 不请求成绩详情和统计接口。完整的空成绩快照会清除旧雨课堂成绩。
- 仅将含 `leaf_type ∈ {0, 4, 5, 6}` 的课堂写入 `online_courses` 并挑选最靠前未完成项 `next`
- 严格只读：不播放视频、不签到、不提交作业、不进入作答页

## 接上之后怎么用

1. `python adapters/login.py --platform yuketang`
2. 界面上「已连接」会多一个雨课堂
3. 「全部同步」会把它一起跑（0 条也不会失败）
