# 中国大学 MOOC（icourse163.org）接口与适配器说明

> 更新日期：2026-12-16 | 状态：**适配器已接入注册（待用户重新扫码生成有效 `.cache/mooc-cookies.json` 后可一键同步）**

## 1. 登录与会话判据

- 登录命令：
  ```powershell
  python adapters/login.py --platform mooc
  ```
- 登录方式：App 扫码 / 微信扫码，登录态保存在 `.cache/mooc-cookies.json`。
- **鉴权 Cookie**：App 扫码登录后可能不含 `P_INFO`，实际有效鉴权票据为 **`STUDY_SESS` / `STUDY_INFO`**（`NTESSTUDYSI` 为匿名会话与 CSRF Key，不可单独作为登录判据）。
- **页面判据**：首页 `https://www.icourse163.org/` 不出现「登录 | 注册」，且 `mocMemberFollowBean.userInfo.rpc` 返回非 `null`；若出现「登录 | 注册」或返回 `null`，适配器输出 `NEEDS_REAUTH` 并以退出码 `2` 退出。
- **2026-12-16 复查**：`.cache/` 各 profile 中无 MOOC 会话；此前 `<repo-external-tmp>\mooc-cookies.json`（2026-12-14 导出）已在服务端过期（首页显示「登录 | 注册」，`userInfo.rpc` 返回 `null`，`/learn/ZSTU-1002603073` 跳回课程详情页），需用户重新扫码。

## 2. 课程入口与发现

- 「我的学习」页对部分账号返回无权访问，因此适配器打开首页 `https://www.icourse163.org/`，从「我的课程」区块提取 `course/<school>-<courseId>` 或 `learn/<school>-<courseId>` 链接（已知账号课程：`ZSTU-1002603073`《中国近现代史纲要》、`ZJU-9001`《C语言程序设计》）。
- 学习页地址：
  ```
  https://www.icourse163.org/learn/<school>-<courseId>?tid=<termId>#/learn/content
  ```

## 3. 核心只读接口

| 用途 | 方法 + URL | 关键参数 | 返回字段 |
|---|---|---|---|
| 鉴权检查 | `POST /web/j/mocMemberFollowBean.userInfo.rpc?csrfKey=<csrf>` | Cookie | `result`（未登录为 `null`） |
| 章节与任务点 | `POST /web/j/courseBean.getLastLearnedMocTermDto.rpc?csrfKey=<csrf>` | `termId=<tid>` | `result.mocTermDto.chapters[].lessons[].units[]`、`chapters[].quizs[]` |
| 考试列表 | `POST /web/j/courseBean.getNewExamList.rpc?csrfKey=<csrf>` | `termId=<tid>` | `result[]` / `result.list[]`（`id`, `name`, `startTime`, `deadline`, `finished`） |

`csrfKey` 从页面任一 `.rpc` 请求 query 或 Cookie `NTESSTUDYSI` 实时读取，不硬编码缓存。

## 4. 任务点与网课页映射规则

`adapters/mooc.py` 解析 `mocTermDto` 后输出到 `online_courses`（与学习通/雨课堂同款 schema）：

| 原始字段 | 映射 |
|---|---|
| `unit.contentType == 1` | `kind = "video"`；深链 `#/learn/content?type=detail&id={unitId}&cid={lessonId}` |
| `unit.contentType == 5` 或 `chapter.quizs[]` | `kind = "quiz"`；深链 `#/learn/testlist`（安全列表页，不自动进入作答） |
| `contentType ∈ {3, 4, 6}`（文档 / 富文本 / 讨论） | 忽略，不计入视频/章节测验 |
| 完成状态 | `finished=true` / `viewStatus>=5` / `learnProgress>=100` / `learnStatus=1` / `submitted=true` / `userScore!=null` → `done`；明确未完成字段 → `todo`；字段缺失 → `unknown`（不编造） |
| 过滤与保留 | 仅保留含至少 1 个视频或章节测验的课程；**全部刷完的课程同样保留显示**（`next = null`，网课页显示「全部视频与章节测验已完成」） |

## 5. 适配器用法

```powershell
# 1. 首次或会话过期后扫码登录（保存 .cache/mooc-cookies.json）
python adapters/login.py --platform mooc

# 2. 手动测试同步输出
python adapters/mooc.py --cookies .cache/mooc-cookies.json --out <repo-external-tmp>\mooc-out.json

# 3. 经本地服务同步
curl.exe -X POST -H "Origin: http://127.0.0.1:8789" http://127.0.0.1:8789/api/sync/mooc
```

## 6. 边界

- 严格只读：不播放视频刷进度、不提交测验/作业、不打开考试作答页。
- `getLastLearnedMocTermDto.rpc` 未登录时返回 `result: null`，因此真实字段与完成率需在有效扫码登录后由适配器实时读取。
