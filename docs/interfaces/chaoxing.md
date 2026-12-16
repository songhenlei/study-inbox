# 学习通（超星）接口清单

实测日期：2026-12-14，账号：用户本人，只读。
抓包方式：Playwright（msedge）注入登录态 → 打开课程页 → 点「作业」→ 读 iframe。

## 1. 课程列表

```
GET https://mooc1-api.chaoxing.com/mycourse/backclazzdata?view=json&rss=1
Cookie 必须：_uid, fid, JSESSIONID
```

返回 `channelList[]`，每项：

| 字段 | 含义 |
|---|---|
| `content.id` | **clazzid**（班级 id） |
| `content.cpi` | cpi（课程包 id，跨课程一般相同） |
| `content.course.data[0].id` | **courseid** |
| `content.course.data[0].name` | 课程名 |

## 2. 课程页

```
GET https://mooc1.chaoxing.com/mooc-ans/visit/stucoursemiddle
    ?courseid={courseid}&clazzid={clazzid}&vc=1&cpi={cpi}&ismooc2=1&v=2
```

会 302 到 `https://mooc2-ans.chaoxing.com/mooc2-ans/mycourse/stu?...&enc={stuenc}`。
`enc` 每次会话不同，**不要缓存**，从跳转后的 URL 里读。

## 3. 作业列表

页面里点「作业」（`a` 的 href 是 `javascript:void(0)`，只能点），
产生一个 iframe：

```
https://mooc1.chaoxing.com/mooc2/work/list
  ?courseId={courseid}&classId={clazzid}&cpi={cpi}&ut=s&t={ts}&stuenc={stuenc}&enc={enc2}
```

返回 HTML（不是 JSON），作业项结构：

```html
<li data="https://mooc1.chaoxing.com/mooc-ans/mooc2/work/task?...&workId={workId}&enc={enc3}"
    aria-label="{标题} ; {状态}">
  <p class="overHidden2 fl">{标题}</p>
  <p class="status fl">{未交|已提交|待批阅}</p>
  ...
</li>
```

| 字段 | 取法 |
|---|---|
| 标题 | `p.overHidden2` 文本 |
| 状态 | `p.status` 文本；未交→todo，已提交/待批阅→done |
| 详情深链 | `li[data]`，`url_kind=detail` |
| 截止时间 | 只在「未交」时出现：`剩余 71 小时 11 分` → `now + delta` |

**限制**：已提交/待批阅的作业不显示剩余时间，`due_at` 只能为 null（不猜）。

## 4. 章节树与网课任务点（视频 / 章节测验）

2026-12-16 实测：

1. **章节目录 iframe**（打开课程页 `stucoursemiddle` 后默认加载）：
   ```
   https://mooc2-ans.chaoxing.com/mooc2-ans/mycourse/studentcourse
     ?courseid={courseid}&clazzid={clazzid}&cpi={cpi}&ut=s&t={ts}&userId={uid}&enc2={enc2}&stuenc={stuenc}
   ```
   返回 HTML，关键结构：
   - `<input type="hidden" id="enc" value="{enc}">`：用于拼接章节学习页直达 URL。
   - `已完成任务点: <span>{done}</span>/{total}`：课程级已完成/总任务点数。
   - `.chapter_unit`（顶级章，按顺序编号 1..N）→ `.chapter_item[id="cur{knowledgeId}"]`（小节）：
     - `icon_yiwanc`：该小节全部任务点已完成；
     - `<input type="hidden" value="{N}" class="knowledgeJobCount">`：该小节未完成任务点数（`N > 0`）。
   - `已完成任务点: 0/0` 且无活跃任务点的课程（如仅传 PDF/图片的课程）视为无视频/测验网课，过滤不返回。

2. **小节卡片任务点明细**（可直接 `requests.get` 带 cookie 拉取，无需 `enc`）：
   ```
   GET https://mooc1.chaoxing.com/knowledge/cards
     ?clazzid={clazzid}&courseid={courseid}&knowledgeid={knowledgeId}&num={tabIndex}&ut=s&cpi={cpi}&v=20160407-3&mooc2=1
   ```
   HTML 内嵌 `mArg = { ... };`，读取 `attachments[]`：
   | 字段 | 含义 |
   |---|---|
   | `type` / `property.module` | `video` / `insertvideo` → `video`；`workid` / `work` → `quiz`；`document`/`insertdoc`/`insertimage` 忽略 |
   | `isPassed` / `job` / `jobid` | `isPassed=true` 或（`job!=true` 且有 `jobid`/小节 `icon_yiwanc`）→ `done`；`job=true` → `todo`；其余 `unknown` |
   | `property.name` / `property.title` | 视频文件名或章节测验标题 |

   **频控说明**：短时间高频并发请求 `knowledge/cards`（超过 ~50 次/分钟）会触发超星限流/断连；适配器采用「章节树全量解析 + 仅对最靠前未完成小节（及全完成课程前 2 节）按需探测 `knowledge/cards`」策略，全量同步 12 门课耗时约 13 秒，且跳过海外代理直连国内域名。

3. **章节学习页直达深链**（与页面 `toOld()` 一致，实测带 cookie 返回 HTTP 200「学生学习页面」）：
   ```
   https://mooc1.chaoxing.com/mycourse/studentstudy
     ?chapterId={knowledgeId}&courseId={courseid}&clazzid={clazzid}&cpi={cpi}&enc={enc}&mooc2=1&hidetype=0&fanyaVersion=0
   ```

## 5. 考试列表

点「考试」后 iframe：

```
https://mooc1.chaoxing.com/exam-ans/mooc2/exam/exam-list
  ?courseid={courseid}&clazzid={clazzid}&cpi={cpi}&ut=s&t={ts}&userId={uid}&enc2={enc}
```

同样返回 HTML，结构待二次抓包确认（当前账号 12 门课里考试为空）。

## 6. 稳定性与边界

- `enc` / `stuenc` / `t` 都是会话级参数，**只能从真实页面里取**，不能自己拼。
- 所以适配器走「单次 Playwright 并发打开课程页 → 先读默认 `studentcourse` 章节树 HTML → 再点「作业」读 `work/list` URL」，无需二次开页。
- 登录态失效会 302 到 `passport2.chaoxing.com/login`，此时报 `NEEDS_REAUTH`（退出码 2），不重试。
- 严格只读：不播放视频、不读题目正文、不提交测验；深链仅到作业说明页或章节学习页。

## 7. 落地

- `adapters/chaoxing.py`：输出 `{"tasks": [...], "online_courses": [...], "online_courses_complete": true}`。
- 服务端通过 `GET /api/online-courses` 返回过滤后的含视频/章节测验网课（每门含 `next` 最靠前未完成项直达链接与 `chapters` 列表）。
- 2026-12-16 实测：12 门课中 3 门含视频/章节测验（`线性代数`、`高等数学`、`国家安全教育（2026秋）`），其余 9 门（无章节或纯 PDF/图片课件）已自动过滤。
