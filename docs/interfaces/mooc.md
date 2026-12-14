# 中国大学 MOOC 接口勘查（未接入）

勘查日期：2026-12-14。**结论：接口能进，但这个账号没有可接的活事务，所以不启用适配器。**

## 1. 登录

- 网页登录（App 扫码 / 微信扫码）后，首页出现用户名与「我的课程」。
- 判据不是 `P_INFO`：App 扫码登录后 `P_INFO` 可能不存在，**要看页面是否还有「登录 | 注册」**。
- 扫码窗口所在的浏览器配置里保存着会话，换新配置注入 cookie 也有效。

## 2. 课程入口

「我的学习」页面对这个账号返回「您无权访问此页面」（试了 4 个 URL）。
可用路径是**课程详情页**：

```
https://www.icourse163.org/course/<school>-<courseId>
```

点「已参加，查看内容」进入学习页：

```
https://www.icourse163.org/learn/<school>-<courseId>?tid=<termId>#/learn/announce
```

本账号只有两门：`ZJU-9001`（C语言程序设计，2014 年已结束）、`ZSTU-1002603073`（中国近现代史纲要）。

## 3. 考试列表（可用）

```
GET https://www.icourse163.org/learn/<id>?tid=<tid>#/learn/examlist
```

对应 XHR：

```
POST https://www.icourse163.org/web/j/courseBean.getNewExamList.rpc?csrfKey=<csrf>
POST https://www.icourse163.org/web/j/courseBean.getLastLearnedMocTermDto.rpc?csrfKey=<csrf>
```

页面渲染出「期末考试 / 总分 100 分 / 暂无新版考试」。

## 4. 测验与作业

「测验与作业」标签的 hash 路由直接打开会落回公告页，需要在学习页里点标签切换。
该课程的测验都是 2014 年的历史测验，早已关闭。

## 5. 为什么没写适配器

1. 账号只有两门**已结束**的课程，接进来只会给演示塞进 2014 年的历史考试。
2. 「我的学习」入口无权限，拿不到在读课程列表；只能从首页两张课程卡里硬找。
3. 结论：等账号里有**正在开的课**再写 `adapters/mooc.py`，接口路径已经记录在上。

## 6. 真要接的时候怎么做

1. 从首页「我的课程」卡片拿 `course/<school>-<id>` 链接。
2. 逐个打开学习页，点「考试」标签，抓 `getNewExamList.rpc` 的响应 JSON。
3. `csrfKey` 从页面任一 rpc 请求的 query 里取，会话级，不能缓存。
4. 考试只回列表页，不给作答深链。
