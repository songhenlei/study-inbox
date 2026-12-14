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

## 4. 考试列表

点「考试」后 iframe：

```
https://mooc1.chaoxing.com/exam-ans/mooc2/exam/exam-list
  ?courseid={courseid}&clazzid={clazzid}&cpi={cpi}&ut=s&t={ts}&userId={uid}&enc2={enc}
```

同样返回 HTML，结构待二次抓包确认（当前账号 12 门课里考试为空）。

## 5. 稳定性与边界

- `enc` / `stuenc` / `t` 都是会话级参数，**只能从真实页面里取**，不能自己拼。
- 所以适配器必须走「打开课程页 → 点击 → 读 iframe」，不能纯 requests。
- 单课程约 6–8 秒（页面加载 + 点击 + iframe 渲染），12 门课约 2 分钟。
- 登录态失效会 302 到 `passport2.chaoxing.com/login`，此时标 `needs_reauth`，不重试。
- 不读题目正文、不打开作答页；深链只到 `work/task` 的作业说明/提交入口。

## 6. 落地

`adapters/chaoxing.py`：`list_courses()` + `list_works()`，输出符合 `core/store.py` 字段的数组。
实测：12 门课 → 36 条作业。
