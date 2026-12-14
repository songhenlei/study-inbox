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
| 课程列表 | `GET /v2/api/web/courses/list?identity=1` | `data.list`（本账号为空） |
| 待考考试 | `GET /api/v3/classroom/on-lesson-upcoming-exam` | `data.onLessonClassrooms` / `data.upcomingExam` |
| 基础信息 | `GET /api/v3/user/basic-info` | 用户资料 |

`identity=0` 会报 400000（取值非法），学生视角固定为 1。

## 当前限制

- 本账号在雨课堂上**没有课程**，`courses/list` 返回空数组，因此：
  - 无法确认真实的**作业/课件/测验**接口路径（需要进到课程页才会发请求）
  - 目前适配器只接了「待考考试」，课程列表留作后续
- 雨课堂的作业多在课程页里，且部分功能偏微信端；网页版能看，但接口要进课程后抓。

## 适配器现状

`adapters/yuketang.py`：

- `sync()` 拉 `upcomingExam`，映射为 `type=exam`、`url_kind=notice`（不直接进考场，避免一打开就开始计时）
- 没有课程时返回空数组，不报错
- 等账号里出现雨课堂课程后，再补作业接口

## 接上之后怎么用

1. `python adapters/login.py --platform yuketang`
2. 界面上「已连接」会多一个雨课堂
3. 「全部同步」会把它一起跑（0 条也不会失败）
