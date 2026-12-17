# 浙理工教务系统（正方 V-9.0）登录后接口

实测日期：2026-12-15｜方式：Playwright（系统 Edge headless，清除代理环境变量，校园网零信任 VPN 直连）只读抓取。账号凭据见本地登录脚本/环境变量，本文档不包含任何学号、密码、姓名或 Cookie 明文。

## 结论

1. **SSO 账号密码直登畅通无阻**：通过 `https://jwglxt.zstu.edu.cn/sso/jasiglogin` 跳至 `https://sso.zstu.edu.cn/login`，填写学号与密码单次提交即可无验证码登录（实测耗时 ~10 秒），成功落至 `index_initMenu.html?jsdm=xs` 并拿到 `jwglxt.zstu.edu.cn` 的 `JSESSIONID` + `route` Cookie。
2. **个人课表、节次时间、考试信息、成绩查询全部为干净的 POST JSON 接口**：复用会话 Cookie 后，只需最小表单参数（`xnm` 学年 + `xqm` 学期）即可在 Playwright 页面上下文中直接 `POST` 拉取结构化 JSON（实测当前学期拿回 17 条排课 + 4 条实践课 + 12 节作息时间 + 2 条考试 + 3 条已出成绩）。
3. **关键限制与注意事项**：
   - 必须通过 Playwright（系统 Edge/Chrome）且**清除 `HTTP_PROXY`/`HTTPS_PROXY`**，Python `requests` 在零信任 VPN 下会超时。
   - 若直接打开教务子页面做浏览器交互，URL 须带 `&layout=default`（否则仅返回无 JS 框架的 HTML 片段，点击查询不会触发 XHR）；若已持有效 Cookie，直接在同源页面内 `fetch` 各 POST 接口最快最稳。
   - 考试信息接口已能拉回考试列表，但学校未开放考场查询窗口前，`kssj`（考试时间）、`cdmc`（地点）、`zwh`（座位号）会返回 `"未放开不可查"`。

## 登录流程（可复刻的步骤）

1. **网络准备**：启动 Playwright 前清空 `HTTP_PROXY`、`HTTPS_PROXY`、`ALL_PROXY`（大小写均清），避免流量被本机代理劫持；使用 `channel="msedge"`（或系统 Chrome），`ignore_https_errors=True`。
2. **访问 SSO 入口**：`page.goto("https://jwglxt.zstu.edu.cn/sso/jasiglogin")`
   - 自动 302 重定向到：`https://sso.zstu.edu.cn/login?service=https%3A%2F%2Fjwglxt.zstu.edu.cn%2Fsso%2Fjasiglogin`
3. **填写并提交登录表单**（由 SSO 前端 Angular SPA 自动用 `jsencrypt` 加密密码并携带 `execution`）：
   - 学工号输入框：`input[name="username"]`（placeholder：`请输入学工号`）
   - 密码输入框：`input[type="password"]`（placeholder：`请输入密码`）
   - 提交按钮：`button[type="submit"]`（文本：`登 录`）
   - 若页面出现验证码/滑块/短信提示，应**立刻中止**并提示用户手动介入，切勿循环重试导致锁号。
4. **验证登录成功与重定向链**：
   - `POST https://sso.zstu.edu.cn/login` → 302 `/sso/jasiglogin?ticket=ST-...` → 302 `/sso/jasiglogin` → 302 `/jwglxt/ticketlogin?uid=...&timestamp=...&verify=...` → 302 `/jwglxt/xtgl/login_slogin.html` → 302 `/jwglxt/xtgl/index_initMenu.html?jsdm=xs&_t=...&echarts=1`（HTTP 200）。
   - 判据：最终 URL 包含 `jwglxt.zstu.edu.cn/jwglxt/` 且不含 `login_slogin`。
5. **关键会话 Cookie**（供本地持久化复用）：
   - `jwglxt.zstu.edu.cn`：`JSESSIONID`（`path=/jwglxt`, `httpOnly=true`）、`route`（`path=/`）
   - `sso.zstu.edu.cn`：`SOURCEID_TGC`、`SESSION`（用于同一浏览器会话内免密续签）

### 学年与学期参数（`xnm` / `xqm`）取法

从 `GET /jwglxt/kbcx/xskbcx_cxXskbcxIndex.html?gnmkdm=N2151&layout=default` 的 `<select id="xnm">` 和 `<select id="xqm">` 默认选中项读取，或结合校历接口 `GET https://s.zstu.edu.cn/portal-api/homepage/schoolCalendar/get`（返回 `year` 与 `semester`）映射：

| 含义 | 参数名 | 实测取值规则 |
|---|---|---|
| 学年 | `xnm` | 学年起止年的前一年，如 `"2026"` 表示 `2026-2027` 学年；成绩/课表传 `""` 表示全部 |
| 学期 | `xqm` | `"3"` = 第 1 学期；`"12"` = 第 2 学期；`"16"` = 第 3 学期（短学期）；`""` = 全部 |
| 校区 ID | `xqh_id` | `"1"` = 下沙校区；`"D29BF2BEDEC835BEE0530100007F0F3D"` = 临平校区（可从课表 `kbList[].xqh_id` 读取） |

## 接口表

以下接口均为只读查询，请求头 `Content-Type: application/x-www-form-urlencoded;charset=UTF-8`，**必须携带登录后 `jwglxt.zstu.edu.cn` 会话 Cookie**（未登录 302 回登录页）。

| 用途 | 方法 + URL | 关键参数（实测最小可用集） | 返回字段 |
|---|---|---|---|
| **个人课表（核心）** | `POST https://jwglxt.zstu.edu.cn/jwglxt/kbcx/xskbcx_cxXsgrkb.html?gnmkdm=N2151` | `xnm=2026&xqm=3`<br>（页面完整参数附带 `&kzlx=ck&xsdm=&kclbdm=&kclxdm=`） | `kbList[]`（排课列表）：`kcmc`(课程名), `kch`(课程号), `jxbmc`(教学班), `jxb_id`, `zcd`(周次), `xqj`(星期 1-7), `xqjmc`, `jcs`/`jc`/`jcor`(节次), `xm`(教师), `cdmc`(场地), `xqmc`(校区), `xqh_id`, `lh`(教学楼), `xf`(学分), `kcxz`(课程性质), `ksfsmc`(考试方式)<br>`sjkList[]`（实践/无固定节次课）：`kcmc`, `jsxm`, `qsjsz`, `sjkcgs`, `xf`<br>`xsxx`（学生信息摘要） |
| **每节课作息时间表** | `POST https://jwglxt.zstu.edu.cn/jwglxt/kbcx/xskbcx_cxRjc.html?gnmkdm=N2151` | `xnm=2026&xqm=3&xqh_id=1` | 数组（共 12 节）：`jcmc`(节次 `"1"`~`"12"`), `qssj`(上课时间如 `"08:10"`), `jssj`(下课时间如 `"08:55"`) |
| **实验课表（补充）** | `POST https://jwglxt.zstu.edu.cn/jwglxt/xssygl/sykbcx_cxSykbcxxsIndex.html?doType=query&gnmkdm=N2151` | `xnm=2026&xqm=3&queryModel.showCount=50&queryModel.currentPage=1` | 分页对象 `items[]`（实测本学期 0 条，后续有实验排课时可并入课表） |
| **考试信息查询** | `POST https://jwglxt.zstu.edu.cn/jwglxt/kwgl/kscx_cxXsksxxIndex.html?doType=query&gnmkdm=N358105` | `xnm=2026&xqm=3&queryModel.showCount=50&queryModel.currentPage=1`<br>（可选：`ksmcdmb_id` 考试批次 ID、`kch`、`kc`、`ksrq`、`kkbm_id`） | 分页对象 `items[]`：`ksmc`(考试名称), `kcmc`(课程名), `kch`, `jxbmc`, `xf`(学分), `ksfs`(考试方式), `kssj`(考试时间), `cdmc`(考场地点), `cdbh`(场地编号), `cdxqmc`(考场校区), `zwh`(座位号), `sjbh`(试卷/考次编号), `sksj`(上课时间), `jxdd`(平时上课地点), `jsxx`(教师), `xnmc`, `xqmmc` |
| **学生成绩查询** | `POST https://jwglxt.zstu.edu.cn/jwglxt/cjcx/cjcx_cxXsgrcj.html?doType=query&gnmkdm=N305005` | `xnm=2026&xqm=3&queryModel.showCount=50&queryModel.currentPage=1`<br>（`xnm=&xqm=` 可查全部学期） | 分页对象 `items[]`：`kcmc`(课程名), `kch`, `jxbmc`, `xf`(学分), `cj`(显示成绩，数值或等级如 `"良好"`), `bfzcj`(折算百分制), `jd`(绩点), `xfjd`(学分绩点=`xf*jd`), `kcxzmc`(课程性质), `kclbmc`(课程类别), `kcbj`(主修/辅修), `ksxz`(考试性质如 `"正常考试"`), `cjsfzf`(成绩是否作废), `jsxm`(教师), `tjsj`(成绩提交时间), `xnmmc`, `xqmmc` |
| **教学日历/开课列表** | `POST https://jwglxt.zstu.edu.cn/jwglxt/jsjxrl/jsjxrl_cxJsjxrlCkIndex.html?doType=query&gnmkdm=N155015` | `xnm=2026&xqm=3&queryModel.showCount=50&queryModel.currentPage=1` | 分页对象 `items[]`：`kcmc`, `jxbmc`, `jsxm`, `qsz`(起始周), `zzz`(终止周), `sksj`, `jxdd`, `xf`, `zxs`(总学时), `lrztmc`(教学日历录入状态) |
| **首页概览卡片** | `POST https://jwglxt.zstu.edu.cn/jwglxt/xtgl/index_cxArea{One,Two,Three,Four}.html?localeKey=zh_CN&gnmkdm=index`<br>`POST .../index_cxNews.html?localeKey=zh_CN&gnmkdm=index` | 无（空 body） | HTML 片段（首页课表/成绩/考试快捷摘要与站内通知；不推荐解析，直接用上方 JSON 接口更稳） |

## 字段样例（脱敏）

### 1. 个人课表（`xskbcx_cxXsgrkb.html` → `kbList[]`）

实测返回 `kbList` 共 17 条、`sjkList` 共 4 条。注意 `zcd` 实测出现多段格式（如 `"5-8周"`、`"3-18周"`、`"3-14周,18周"`、`"15-17周"`），解析器需支持按逗号拆段及常见 `(单)`/`(双)` 后缀。

```json
{
  "kcmc": "高等数学A1",
  "kch": "63712",
  "jxb_id": "546CA87F1C388598E063085AA8C07CAB",
  "jxbmc": "(2026-2027-1)-63712-19",
  "zcd": "3-18周",
  "xqj": "1",
  "xqjmc": "星期一",
  "jcs": "3-5",
  "jc": "3-5节",
  "jcor": "3-5",
  "xm": "林加云",
  "cdmc": "3-N301",
  "cdbh": "3-N301",
  "cdlbmc": "多媒体教室",
  "lh": "3-N",
  "xqmc": "下沙校区",
  "xqh_id": "1",
  "xf": "6.0",
  "kcxz": "必修",
  "kclb": "通识课",
  "kcbj": "主修",
  "ksfsmc": "笔试",
  "kcxszc": "讲课:96",
  "xnm": "2026",
  "xqm": "3"
}
```

实践课条目（`sjkList[]`，无固定星期/节次，只有周次范围）：

```json
{
  "kcmc": "军事技能",
  "jsxm": "体军7",
  "kclb": "实践教学环节",
  "qsjsz": "1-2周",
  "sjkcgs": "军事技能●体军7(共2周)/1-2周/无",
  "sfsjk": "1",
  "xf": "2.0",
  "xqmc": "下沙校区",
  "xnmc": "2026-2027",
  "xqmmc": "1"
}
```

### 2. 作息节次表（`xskbcx_cxRjc.html`，下沙校区 `xqh_id=1` 实测 12 节）

```json
[
  {"jcmc": "1",  "qssj": "08:10", "jssj": "08:55"},
  {"jcmc": "2",  "qssj": "09:00", "jssj": "09:45"},
  {"jcmc": "3",  "qssj": "10:00", "jssj": "10:45"},
  {"jcmc": "4",  "qssj": "10:50", "jssj": "11:35"},
  {"jcmc": "5",  "qssj": "11:40", "jssj": "12:25"},
  {"jcmc": "6",  "qssj": "13:30", "jssj": "14:15"},
  {"jcmc": "7",  "qssj": "14:20", "jssj": "15:05"},
  {"jcmc": "8",  "qssj": "15:15", "jssj": "16:00"},
  {"jcmc": "9",  "qssj": "16:05", "jssj": "16:50"},
  {"jcmc": "10", "qssj": "18:30", "jssj": "19:15"},
  {"jcmc": "11", "qssj": "19:20", "jssj": "20:05"},
  {"jcmc": "12", "qssj": "20:10", "jssj": "20:55"}
]
```

### 3. 考试信息查询（`kscx_cxXsksxxIndex.html?doType=query` → `items[]`）

实测返回 2 条（学号/姓名/班级已脱敏）。当学校未放开考场安排时，时间/地点/座位号字段固定为 `"未放开不可查"`：

```json
{
  "xnm": "2026",
  "xnmc": "2026-2027",
  "xqm": "3",
  "xqmmc": "1",
  "ksmc": "2026-2027学年第一学期期中考试",
  "kch": "63712",
  "kcmc": "高等数学A1",
  "jxbmc": "(2026-2027-1)-63712-19",
  "xf": "6.0",
  "ksfs": "笔试",
  "kssj": "未放开不可查",
  "cdmc": "未放开不可查",
  "cdbh": "未放开不可查",
  "cdxqmc": "未放开不可查",
  "zwh": "未放开不可查",
  "xqmc": "下沙校区",
  "sksj": "星期一第3-5节{3-18周};星期四第3-5节{3-18周}",
  "jxdd": "3-N301;3-N301",
  "jsxx": "20120051/林加云",
  "sjbh": "2026-2027学年第一学期期中考试-63712-下沙校区-01",
  "cxbj": "否",
  "zxbj": "否",
  "xh": "<REDACTED>",
  "xm": "<REDACTED>",
  "bj": "<REDACTED>"
}
```

### 4. 学生成绩查询（`cjcx_cxXsgrcj.html?doType=query` → `items[]`）

实测返回 3 条（学号/姓名/班级/内部加密 `xh_id` 已脱敏）。注意等级制课程 `cj` 为中文等级（如 `"良好"`），同时提供折算百分制 `bfzcj`（`"85"`）与绩点 `jd`（`"3.50"`）：

```json
{
  "xnm": "2026",
  "xnmmc": "2026-2027",
  "xqm": "3",
  "xqmmc": "1",
  "kch": "04509",
  "kcmc": "大学生生涯规划",
  "jxbmc": "(2026-2027-1)-04509-92",
  "xf": "1.0",
  "cj": "89",
  "bfzcj": "89",
  "jd": "3.90",
  "xfjd": "3.90",
  "kcxzmc": "必修课",
  "kclbmc": "通识课",
  "kcbj": "主修",
  "ksxz": "正常考试",
  "cjsfzf": "否",
  "jsxm": "陆昳琴;楼乐依",
  "kkbmmc": "机关~招生就业处",
  "tjsj": "2026-12-04 10:18:20",
  "xh": "<REDACTED>",
  "xh_id": "<REDACTED>",
  "xm": "<REDACTED>",
  "bj": "<REDACTED>"
}
```

## 对适配器 `jw.py` 的建议（Playwright + 本地 cookie，只读）

1. **登录与 Cookie 持久化**：
   - 在现有 `adapters/login.py` 体系中新增 `zstu_jw` 平台：以 Playwright（`channel="msedge"`，清除代理环境变量，`headless=False`）打开 `https://jwglxt.zstu.edu.cn/sso/jasiglogin`，让用户在浏览器里自行输入学号密码（或扫码）完成 SSO 登录；检测到 URL 进入 `jwglxt.zstu.edu.cn/jwglxt/xtgl/index_initMenu.html` 后，将上下文 cookies 保存至 `.cache/zstu-jw-cookies.json`（不落盘密码）。
2. **同步方式（全量只读，约 3–5 秒）**：
   - 启动 `headless=True` Edge（清除代理），注入 `.cache/zstu-jw-cookies.json`。
   - 先访问 `https://jwglxt.zstu.edu.cn/jwglxt/kbcx/xskbcx_cxXskbcxIndex.html?gnmkdm=N2151&layout=default`：
     - 若被 302 到 `login_slogin.html` 或 `sso.zstu.edu.cn`，直接返回 `needs_reauth`（不自动尝试密码，不重试）。
     - 若 200，顺手从 `#xnm`、`#xqm` 读当前默认学年/学期。
   - 在同一页面内通过 `page.evaluate(fetch(...))` 并发发起 4 个只读 POST：
     1. `xskbcx_cxXsgrkb.html?gnmkdm=N2151`（课表）
     2. `xskbcx_cxRjc.html?gnmkdm=N2151`（节次时间）
     3. `kscx_cxXsksxxIndex.html?doType=query&gnmkdm=N358105`（考试）
     4. `cjcx_cxXsgrcj.html?doType=query&gnmkdm=N305005`（成绩，可选）
   - 另在同浏览器上下文 `GET https://s.zstu.edu.cn/portal-api/homepage/schoolCalendar/get` 获取当前学期第 1 周周一（`startTime`），即可把 `kbList` 的 `zcd` + `xqj` + `jcs` + `xskbcx_cxRjc` 精确展开为标准课表日程，无需再手动导入 PDF。
3. **考试条目映射建议**：
   - 映射到 Study Inbox schema 时：`source="zstu_jw"`、`type="exam"`、`url="https://jwglxt.zstu.edu.cn/jwglxt/kwgl/kscx_cxXsksxxIndex.html?gnmkdm=N358105&layout=default"`、`url_kind="notice"`。
   - 当 `kssj == "未放开不可查"` 时：`due_at=None`、`status="todo"`（并在副标题/备注中保留 `ksmc` + `"考场时间待放开"`，切勿猜测日期）；放开后解析 `kssj` 起止时间写入 `due_at`。
4. **安全红线**：
   - 适配器只调上述查询接口，绝不触碰 `/xsxk/`（选课）、`/xspjgl/`（评教）、`/xsxxxggl/`（个人信息维护）等写操作路由。
   - 本地可复用验证脚本已放置在 `<repo-external-tmp>\orders\zstu_probe.py`（从环境变量或已保存 Cookie 读取，不硬编码凭据）。

## 未解决

1. **考场放开后的 `kssj` 精确格式尚未见样本**：当前学期已查到的 2 门考试均返回 `"未放开不可查"`，待期末考试放开查询后需补捕一次 `kssj`（正方常见格式如 `"2027-01-12(08:30-10:30)"`）以完善日期解析正则。
2. **会话 Cookie 实际过期时长与离校/关 VPN 可用性未测**：正方 `JSESSIONID` 通常 20–30 分钟无交互失效；若 `sso.zstu.edu.cn` 的 `SOURCEID_TGC` 尚有效，可通过重新访问 `/sso/jasiglogin` 静默续签，具体续签有效期及关闭零信任 VPN 后是否可达待实测。
3. **实验课表 `sykbcx_cxSykbcxxsIndex.html` 字段样例缺失**：本学期返回 0 条，待有实验课时再补录字段映射。
4. **调停课站内通知未见独立 JSON 接口**：`kbList` 顶部返回了 `xskbsfxstkzt: "0"`（疑似是否显示调停课状态开关），但未查到独立的调停课明细接口；若后续出现临时调停课，需确认是否直接反映在 `kbList` 的周次/场地变更或首页 `index_cxNews.html` 中。


---

## 已落地适配器 `adapters/jw.py`（2026-12-15）

### 注册与可达性机制（2026-12-16 纠偏）

- 已注册到 `adapters/registry.py`（`platform="jw"`、`label="教务"`、`cookies=".cache/jw-cookies.json"`）与 `adapters/login.py`（支持 `python adapters/login.py --platform jw` 交互登录）。
- **可达性结论（2026-12-16 11:0x 实测，原「公网 IP 免 VPN 直连」结论作废）**：
  - 公网 IP `115.236.14.218` 访问 `jwglxt.zstu.edu.cn` 返回 **HTTP 483（仅限内网访问）**，**不能稳定绕过校园内网**；
  - 正常同步依赖**校园网或已开启 aTrust 零信任 VPN**（系统 DNS 解析为 `10.x` 如 `10.11.247.52`，`adapters/jw.py` 优先直连系统 DNS 内网 IP，且清除本机代理环境变量）；
  - 遇 HTTP 483 或连接超时时，适配器抛出 `NeedsVpnError`（向 `stderr` 输出 `NEEDS_VPN:`，退出码 `3`），服务端映射为 **HTTP 503** 并在前端状态栏明确提示「需要连接校园网或零信任（aTrust）」，与 Cookie 过期（`NEEDS_REAUTH` / HTTP 401）严格区分。

### 命令行用法

```powershell
# 1) 交互浏览器登录（推荐，用户自行输入账号密码）
python adapters/login.py --platform jw

# 2) 或使用环境变量单次 SSO 登录（遇验证码立即输出 NEEDS_REAUTH 退出，不重试；不落盘密码）
$env:ZSTU_JW_USER="<学号>"; $env:ZSTU_JW_PASS="<密码>"
python adapters/jw.py --login --cookies .cache/jw-cookies.json

# 3) 只读拉取课表 / 考试 / 成绩 / 校历
python adapters/jw.py --cookies .cache/jw-cookies.json --out <repo-external-tmp>\jw-out.json
# 可选覆盖学年/学期：--xnm 2026 --xqm 3
```

### 输出 JSON 结构

适配器 `--out` 输出字典：

```json
{
  "tasks": [
    {
      "source": "jw",
      "native_id": "exam:<sha1-12>",
      "type": "exam",
      "title": "<ksmc> · <kcmc>",
      "course": "<kcmc>",
      "start_at": "2027-01-12T08:30:00 | null",
      "due_at": "2027-01-12T08:30:00 | null",
      "status": "todo | done",
      "url": "https://jwglxt.zstu.edu.cn/jwglxt/kwgl/kscx_cxXsksxxIndex.html?gnmkdm=N358105&layout=default",
      "url_kind": "notice",
      "source_state": "ok",
      "last_synced_at": "2026-12-15T11:41:47"
    }
  ],
  "scores": [
    {
      "course": "<kcmc>",
      "score": "89",
      "max_score": "100",
      "class_avg": null,
      "gpa": "3.90",
      "gpa_credit": "3.90",
      "credit": "1.0",
      "raw_score": "良好（仅当原始 cj 为非数值等级时附带，score 自动取 bfzcj）"
    }
  ],
  "timetable": [
    {
      "day": 1,
      "start": 3,
      "end": 5,
      "name": "<kcmc>",
      "weeks": "3-18周",
      "room": "<cdmc>",
      "teacher": "<xm>",
      "kch": "<kch>",
      "credit": "<xf>"
    }
  ],
  "calendar": {
    "start": "2026-09-14",
    "end": "2027-01-22",
    "weeks": 19
  }
}
```

### 服务端接入与错误语义

- `POST /api/sync/jw`：调用 `adapters/jw.py`，写入：
  - `tasks` → `store.upsert_many` + `store.prune_completed`（`prune_completed` 仅清理 `type IN ('homework', 'notice')` 的已完成过期条目，`exam` 历史永久保留）；
  - `scores` → `store.replace_scores('jw', ...)`（入库 `gpa`/`gpa_credit`/`credit`，`/api/grades` 带出；前端课程成绩页展示单科绩点/学分绩点/学分；**不再自行计算累计/加权平均绩点或总学分**，累计以教务系统为准）；
  - `timetable` → 非空时调用 `store.replace_timetable(rows, source='jw')`，只替换教务排课。空列表保留原课表。课程代码 `kch` 和学分 `credit` 为可选文本，保留前导零和小数位。
  - `calendar` → `store.set_calendar(...)` 写入 `meta` 表（`calendar_start`/`calendar_end`/`calendar_weeks`），课表页打开时自动读取 `/api/calendar` 定位当前周（支持「学期设置」手动覆盖与「用校历」一键恢复，超范围显示「未开学」/「学期已结束」）。
- `GET /api/calendar`：返回 `{"start": "2026-09-14", "end": "2027-01-22", "weeks": 19, "current_week": 14}`（`current_week` 以开学周的周一为第 1 周首日按当天计算；未同步时各字段返回 `null`）。
- 登录失效或遇验证码时，适配器向 `stderr` 输出 `NEEDS_REAUTH` 并以退出码 `2` 结束，服务端统一映射为 HTTP `401`。
- 未连校园网/零信任（HTTP 483 或连接超时）时，适配器向 `stderr` 输出 `NEEDS_VPN` 并以退出码 `3` 结束，服务端统一映射为 HTTP `503`（同步状态标为 `needs_vpn`，提示「需要连接校园网或开启零信任（aTrust）后重试」）。

### 本地课表接口

- `GET /api/timetable` 返回按时段分组的课程。主记录用 `id` 定位，分周授课的 `alternates[i]` 用 `alternate_ids[i]` 定位。每段的 `week_numbers` 用于筛选教学周。
- `POST /api/timetable` 新增人工课程（`manual`）。`POST /api/timetable/import` 只替换导入的课程（`import`）。旧库中无法区分来源的记录按导入处理。
- `PATCH /api/timetable/{id}` 只改指定记录，保留来源。下次同来源导入或教务同步会覆盖该来源下的修改，人工课程会保留。
- `DELETE /api/timetable/{id}` 删除一段排课。删除教务或导入记录后，再次同步或导入会跳过原排课。匹配依据为星期、起止节、课程名、周次、教室、教师和课程代码。`DELETE /api/timetable` 清空所有来源及课表删除标记。


---

## 补充记录（2026-12-15 晚）：内网 483 自动回退与「已考完」考试判定

### 1. 公网 HTTP 483 与 aTrust 零信任自动切换

- 2026-12-15 下午实测发现：`jwglxt.zstu.edu.cn` 公网入口 `115.236.14.218` 在校外/非校园出口时会返回 **HTTP 483「本资源仅限内网访问，请您使用校园网或登录零信任（https://lxr.zstu.edu.cn）访问」**（而 `sso.zstu.edu.cn` 仍 200）。
- `adapters/jw.py` 会按网络情况选择通道。公网探测成功**不是**现在的预期结果；2026-12-16 的结论仍然是教务要校园网或 aTrust。
  - 若系统 DNS 已由 aTrust 解析为校内私有 IP（文档记录过 `10.11.247.52`），优先走系统 DNS（`trust_env=False`，不走本地代理；Playwright 登录写入内网 IP 的 `--host-resolver-rules`，避免 Edge 自己的 DoH 再绕回公网 483）。
  - 没有内网 DNS 时，代码仍会先试 `zstu_net` 的公网 IP，收到 483 再看系统 DNS。两条都是 483，或连接超时，就报 `NEEDS_VPN`。不要把「会试一次公网」说成「可以免 VPN」。

### 2. 「未放开不可查」考试的「已考完」判定依据（只读，不猜测）

当 `kscx_cxXsksxxIndex.html` 返回的 `kssj` 为 `"未放开不可查"` 时，`adapters/jw.py` 依次核对两条官方只读证据（均不触碰未来未放开考场）：

1. **已出正式成绩（`POST /jwglxt/cjcx/cjcx_cxXsgrcj.html?doType=query&gnmkdm=N305005`）**：
   - 同 `(xnm, xqm)` 且 `jxbmc` / `kch` / `kcmc` 匹配、未作废（`cjsfzf != "是"`）且存在有效分数时，判定该课程考试已完成（`status = "done"`）。
   - 实测：`计算机类学科导论`（`kch=62725`，`jxbmc=(2026-2027-1)-62725-03`）已公布总评 `70`（`tjsj=2026-12-08 12:06:48`）→ `2026-2027学年第一学期期末考试 · 计算机类学科导论` 标为 `done`。
2. **所属考试批次全部场次已结束（`POST /jwglxt/ksglcommon/common_cxKsmcByXnxq.html` + `POST /jwglxt/kwgl/kscx_cxKssjByKsmc.html`）**：
   - 仅查询该批次在考试下拉菜单中的官方场次时间列表；若该批次的**全部**场次结束时间均早于当前时间，判定该批次考试已完成（`status = "done"`）；若该批次仅 1 场，同时回填精确 `start_at`/`due_at`。
   - 实测：`2026-2027学年第一学期期中考试` 批次共 1 场 `2026-11-25 第1场(14:00-16:00)`（已结束）→ `2026-2027学年第一学期期中考试 · 高等数学A1` 标为 `done`，`due_at = 2026-11-25T14:00:00`。
   - 备注：对尚含未来场次的批次（如 `期末考试` 场次延至 `2027-01-22`），本规则不提前标记未出成绩的未来期末考。
3. **跨平台核查结论**：同步核查学习通（`高等数学` 考试页仅有 1.1–1.7 章节小测，`计算机类学科导论` 暂无考试）与雨课堂（两门课均无活动），均不含教务期中/期末考试记录。

## 学生学业情况查询

- 教务同步使用已有会话，只读 GET `https://jwglxt.zstu.edu.cn/jwglxt/xsxy/xsxyqk_cxXsxyqkIndex.html?gnmkdm=N105515&layout=default`。
- 读取页面「当前所有课程」的平均学分绩点 `gpa`，以及「要求学分」`required_credits`、「获得学分」`earned_credits`、「未获得学分」`missing_credits`。数值保留教务显示的小数位，`scope` 为「当前所有课程」。
- `GET /api/academic-summary` 返回 `source: "jw"`、`source_label: "教务官方"` 和 `summary`。摘要含 `fetched_at`（抓取成功时间）与 `updated_at`（本机入库时间），均为北京时间。首次未获取时 `summary` 为 `null`，后续读取失败保留上次成功值与原时间。
- 课程成绩页展示教务快照，数据非实时，最终以教务系统为准。系统不自行计算汇总值。`/api/grades` 仍返回单科数组，雨课堂成绩仅作为平台参考。

## 创新创业获得学分（N4780）

- 使用已有教务会话，只读表单 POST `https://jwglxt.zstu.edu.cn/jwglxt/xmfzgl/xshdfzcx_cxXshdfzcxIndex.html?gnmkdm=N4780&doType=query`。每页 `queryModel.showCount=20`，`queryModel.currentPage` 从 1 起按 `totalCount` 翻页。最多读取 10 页（200 行）。超限或分页不完整时保留上次成功快照。
- `GET /api/innovation-credits` 只读返回 `source`、`fetched_at`（上次成功获取的北京时间）、`status` 与 `items`。条目字段映射为 `category`（`xmlbmc`）、`required`（`zgfzyq`）、`earned`（`sjyxfz`）、`returned`（`thfzcz`）。保留原始字符串和数值，缺失字段为 `null`。
- 首次获取前为 `idle`，时间为空，条目为空。完整查询为 `ok`，完整空列表清空旧记录。失败时状态为 `error`、`needs_reauth` 或 `needs_vpn`，已缓存的内容与成功获取时间可继续读取。
- 成绩页展示教务认定分值汇总，独立二课活动与志愿工时不在数据范围内。
