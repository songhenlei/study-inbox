# 怎么加一个平台适配器

目标：加一个平台，改 **三个地方**（`adapters/login.py`、新的 `adapters/<platform>.py`、`adapters/registry.py`）。设置页按 `/api/adapters` 生成，一般不用改前端。

MOOC 已经接过。下面的例子如果再抄，cookie 判据要和 `login.py` 里现有的 `STUDY_SESS` / `STUDY_INFO` / `P_INFO` 一致，不要只写 `P_INFO`。

## 1. 登录（`adapters/login.py`）

在 `PLATFORMS` 里加一条：

```python
"mooc": {
    "url": "https://www.icourse163.org/member/login.htm",
    "cookies": ("STUDY_SESS", "STUDY_INFO", "P_INFO"),  # 只登录后才有；别用匿名也有的 NTESSTUDYSI
    "home": "",  # 登录页 URL 本身也以首页开头，不要用宽泛前缀
},
```

- 判据必须是**只有登录后才有**的 cookie。匿名会话也发的（如 `NTESSTUDYSI`）会把没登录误判成登录。
- `login.py` 会开一个可见浏览器，用户自己扫码/输密码，成功后写 `.cache/<platform>-cookies.json`。

## 2. 适配器脚本（`adapters/<platform>.py`）

命令行契约：

```
python adapters/<platform>.py --cookies <cookies.json> --out <tasks.json>
```

- `--cookies`：`login.py` 写出来的 cookie 数组（Playwright 格式）
- `--out`：输出 Task 数组，字段必须与 `core/store.py` 的 `FIELDS` 一致
- 退出码 0 = 成功；非 0 时 stderr 会被 API 原样返回给前端

## 3. Task 字段与硬规则

| 字段 | 规则 |
|---|---|
| `id` | 有 `native_id` → `<source>:<native_id>`；没有 → 由 source/title/course/due 哈希 |
| `native_id` | 平台稳定 id（如 `courseId:workId`），用来做去重和改期 |
| `type` | homework / exam / course / notice |
| `status` | 未交→todo；已提交/待批阅→done；不确定→unknown |
| `due_at` | ISO8601 本地时间；**拿不到就 null，绝不猜** |
| `url` | 优先深链；没有深链就回课程页，`url_kind=course` |
| `url_kind` | detail / course / notice / none |
| `source_state` | ok / stale / needs_reauth / manual |
| `last_synced_at` | 本次同步时间 |

## 4. 注册（`adapters/registry.py`）

```python
"mooc": {
    "label": "中国大学MOOC",
    "script": "adapters/mooc.py",
    "cookies": ".cache/mooc-cookies.json",
},
```

加完 `GET /api/adapters` 会返回它，`POST /api/sync/mooc` 直接可用。

## 5. 测试

把「解析」和「抓取」分开：

- 抓取函数只负责拿 rows（浏览器/HTTP）
- `map_row(row, course)` 是纯函数，单测喂假数据（参考 `tests/test_chaoxing_parse.py`）

这样平台改版时，至少解析逻辑有回归保护。

## 6. 反例（别做）

- 不要用 `enc`/`stuenc` 这类会话参数自己拼 URL —— 只能从真实页面拿
- 不要为了拿链接去访问作答页/试卷页
- 不要把登录态、真实作业数据写进仓库
