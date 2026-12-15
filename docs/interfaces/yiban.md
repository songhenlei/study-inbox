# 易班优课（yooc.me）接口清单

实测日期：2026-12-14，账号：用户本人，只读。
抓包方式：Playwright（msedge），先登 yiban.cn，再走 SSO。

## 1. 登录链路

```
1) https://www.yiban.cn/login            账号密码 / 易班APP扫码
2) https://www.yooc.me/yiban_account/sso?access_token=<token>
```

- 第 1 步的 `access_token` 从易班首页「易班优课」链接里取，**每次会话不同，不能缓存**。
- 走完 SSO 后，`www.yooc.me` 才有 `sessionid`；只登 yiban.cn 不登 yooc。
- 登好后的判据：首页出现用户名（如 `易友xxxx`），页面不再有「登录 注册」。

## 2. 我的课群

```
GET https://www.yooc.me/dashboard/mygroup
```

返回 HTML（服务端渲染）。课群用锚点给出：

```html
<a href="https://www.yooc.me/group/10759183">课群名</a>
```

正则：`/group/(\d+)`。别写死课群 id —— 每个学生不一样。

## 3. 实践作业

```
GET https://www.yooc.me/group/{gid}/homeworks
```

```html
<ul>
  <li>
    <p class="hw-title">个人心理成长报告</p>
    <span class="status">【进行中】</span>
    <p class="flow">...截止时间：2026.12.18 23:59，剩余<span>4</span>天</p>
    <a href="https://www.yooc.me/group/10759183/homework/299305/detail">进入作业</a>
  </li>
</ul>
```

| 字段 | 取法 |
|---|---|
| 标题 | `.hw-title` |
| 状态 | `.status` 去掉【】；进行中→todo，已完成→done |
| 截止 | `.flow` 里 `截止时间：YYYY.MM.DD HH:MM` |
| 深链 | `a[href*="/homework/"]` |

## 4. 习题测试（考试）

```
GET https://www.yooc.me/group/{gid}/exams
```

```html
<li data-exam-id="598569">
  <div class="board-title"><p title="选抽--期末考试题库">...</p>
    <span class="status">【已完成】</span></div>
  <p class="bgc">2026.11.02 00:00 - 2026.11.23 19:01</p>
</li>
```

| 字段 | 取法 |
|---|---|
| 标题 | `.board-title p[title]` |
| 状态 | `.status` |
| 时效 | `.bgc` 里含 ` - ` 的那条；取**结束时间**做 `due_at` |
| 深链 | **不给**：只回 `.../group/{gid}/exams`，`url_kind=notice` |

**为什么不给考试深链**：易班考试页可能一点开就开始计时，也可能有次数限制。只回到考试列表，用户自己决定点不点。

## 5. 稳定性与边界

- 页面是服务端渲染，没有 XHR，解析靠 DOM 选择器；改版会影响选择器。
- 作业 `li` 的 class 随状态变（`released` 等），**不要按 class 过滤**，按 `.hw-title` 取。
- 考试 `li[data-exam-id]` 稳定。
- 未登录会 302 到 `/login?next=...`，标 `needs_reauth`。
- 不读题目正文、不打开试卷、不提交。

## 6. 落地

`adapters/yiban.py`：`list_groups()` + `parse_homeworks()` + `parse_exams()`。
实测 1 个课群 → 22 条（2 作业 + 20 考试），全量约 45 秒。


---

## 7. 个人作业提交状态判定（2026-12-15 复修）

列表页 `/group/{gid}/homeworks` 中的 `.status`（`【进行中】`/`【已结束】`）仅反映活动状态，不反映个人是否提交。现已恢复并发只读抓取详情页 `/group/{gid}/homework/{hid}/detail`（纯 `requests` 直连，绕过异常本地代理，3 条详情总耗时 ~3.4 秒）：

| 详情页 HTML 实测证据 | 映射状态 | 说明 |
|---|---|---|
| 存在 `<input class="submit-hw" value="重新提交">`（或 `修改提交`） | `done` | 平台仅对已提交作业展示「重新提交」按钮 |
| `<textarea name="content">`（`class="wygiwys"`）回填纯文本长度 > 0 | `done` | 实测两项心理报告分别为 2937 字、3252 字；**绝不保存或输出正文内容** |
| `<textarea>` 为空，或页面含 `no-work` / `未提交` / `value="提交作业"` | `todo` | 实测应聘作业（`290898`）无编辑框、含 `correcting no-work`，并从详情页补齐 `due_at` |
| 详情页抓取失败或结构不可识别 | `unknown` | 保守回退 |
