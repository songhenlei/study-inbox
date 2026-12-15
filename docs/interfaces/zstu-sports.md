# 浙理工 跑步/闪动校园 内网替代 调研

调研日期：2026-12-15｜方式：Playwright（系统 Edge headless，清除代理环境变量，校园网零信任 VPN 直连）单次 CAS 登录只读抓取 + 全网检索。凭据与原始抓取件存放在仓库外，本文档不含学号、密码、姓名或 Cookie。

## 结论

1. **内网确有官方跑步/课外锻炼查询页**：浙江理工大学体育信息管理系统（`https://tygl.zstu.edu.cn/main.php?module=stu&title=stu_sun_score`，北京知行灵动 PHP 系统，走 CAS 统一认证）包含「学期有效公里总数」「学期课外锻炼成绩」及 9 张单次跑步明细表（日期/距离 km/配速 min/km/状态），**可只读抓取 HTML 表格**。
2. **能否实时替代「闪动校园」尚存同步时效疑问**：实测账号在本学期 `stu_sun_score` 汇总为 `0`、明细为空（而同系统「体测预约」已有真实记录），且「闪动校园」无官方学生网页端；若体育部仅按周/期末批量导入 App 数据，则内网只能看官方结算里程，**未必能替代 App 看当天实时公里数**，需在有新跑记录后隔日复验。
3. **高价值副产品（可直接进 Study Inbox）**：同一系统的「体测预约」提供免解析 HTML 的结构化 JSON 接口，实测直接拉回已预约的体测时间、场次与场地，非常适合作为 Study Inbox 的「体测考试日程」。

## 系统入口表

| 系统 | URL | 登录方式 | 能看到什么 |
|---|---|---|---|
| **体育信息管理系统 · 课外锻炼（阳光长跑）** | `https://tygl.zstu.edu.cn/main.php?module=stu&title=stu_sun_score`（可带 `&year=2026-2027_1`） | CAS 统一身份认证（`http://tygl.zstu.edu.cn/` → 302 到 `sso.zstu.edu.cn/login`） | 阳光跑及抵扣公里总数、其他有效公里数、学期有效公里总数、学期课外锻炼成绩，以及 9 张明细表（群体活动/校内定向跑/区域内运动/1-12周/13周及以后/运动队/其它奖励/上限控制/求和项目） |
| **体育信息管理系统 · 体测预约** | `https://tygl.zstu.edu.cn/main.php?module=stu&title=stu_ht_order` | 同上（CAS） | **本人已预约体测时间/场地/场次**、候补记录、历史预约、开放预约场次及剩余名额（JSON API） |
| **体育信息管理系统 · 体测成绩** | `https://tygl.zstu.edu.cn/main.php?module=stu&title=stu_ht_score`（可带 `&year=2026-2027_1`） | 同上（CAS） | 测试年度、最后更新时间、总成绩与等级，及 BMI/肺活量/50米/1000米/坐位体前屈/立定跳远/引体向上/加分明细（HTML） |
| **体育信息管理系统 · 其他栏目** | `stu_pe_score`（体育课成绩）、`stu_exam`（体育理论考）、`stu_sun_special`（免跑申请）、`stu_sun_addapply`（里程申诉）、`stu_ht_special`（免测申请）、`stu_notice`（公告）、`stu_feedback`（反馈）、`stu_pe_synth`（综合测评） | 同上（CAS） | 实测 `stu_pe_score` 显示「当前页面暂未开放！」；`stu_exam` 可见体育班与考试时间窗；`stu_sun_special`/`stu_sun_addapply` 当前未开放申请；`stu_notice` 为空 |
| **闪动校园 App** | 无官方学生网页端（仅移动端 App；Microsoft Store 有「闪动校园Pro」但核心跑步数据绑定手机端） | 手机端独立登录 | 实时 GPS 轨迹、当日打卡记录与 App 内目标进度（未在网页端开放） |
| **教务处学生公告** | `https://jwc.zstu.edu.cn/xsgg.htm` | 免登录 | 全校体测/补测与室内体测 PDF 通知（不含个人公里数） |
| **网上办事大厅** | `https://one.zstu.edu.cn/zjlg_portal/service.do` | 目录公开 | 实测搜索「体育」「体测」「跑步」均返回 **0 条**流程 |

## 接口/字段（如果抓到）

### 1. 登录与会话 Cookie（所有 `tygl.zstu.edu.cn` 页面/接口通用）

- **登录链路**：`GET http://tygl.zstu.edu.cn/` → 307 HTTPS → 302 `https://sso.zstu.edu.cn/login?service=http%3A%2F%2Ftygl.zstu.edu.cn%2F` → CAS 登录后带 `ticket` 回跳 → 302 `/main.php`（HTTP 200）。
- **必需 Cookie**（域 `tygl.zstu.edu.cn`，`path=/`）：`PHPSESSID`、`userKey`（以及 `sso.zstu.edu.cn` 的 `SOURCEID_TGC` 用于续签）。
- **保活接口（页面自带）**：`POST https://tygl.zstu.edu.cn/api.php?module=exam&file=heartbeat&isAjax=1`（返回纯文本「心跳，保证session有效」）。

### 2. 课外锻炼 / 阳光长跑里程（服务端渲染 HTML，无 XHR JSON）

- **请求**：`GET https://tygl.zstu.edu.cn/main.php?module=stu&title=stu_sun_score&year=2026-2027_1`
  - 需要 Cookie：`PHPSESSID`、`userKey`（不传 `year` 默认当前学期；`year` 格式为 `YYYY-YYYY_学期`，如 `2026-2027_1`）。
- **HTML 表格字段结构**（共 12 张 `<table>`，脱敏样例）：
  1. **汇总表（`table[2]`）**：
     | 字段 | 说明 | 实测样例 |
     |---|---|---|
     | `阳光跑及抵扣公里总数` | 阳光长跑与抵扣合计里程 | `""`（空） |
     | `其他有效公里数` | 其他渠道折算里程 | `""`（空） |
     | `学期有效公里总数` | 本学期官方认定总公里数 | `"0"` |
     | `学期课外锻炼成绩` | 折算后的课外锻炼分数 | `"0"` |
  2. **群体活动记录（`table[3]`）**：列头为 `序号 | 组织类型 | 组织名称 | 锻炼里程 | 生效时间`
  3. **8 张跑步/导入明细表（`table[4]`–`table[11]`）**：表题分别为 `校内定向跑记录`、`区域内运动记录`、`1-12周记录`、`运动队导入记录`、`其它奖励导入记录`、`13周及以后记录`、`上限控制记录`、`求和项目记录`，列头统一为：
     `序号 | 日期 | 距离(km) | 速度(min/km) | 状态`
  - 备注：页面**未直接提供「有效次数」「目标公里数」「是否达标」字段**；若明细表有数据，有效次数可按「状态=有效」行数计算，是否达标可按 `学期课外锻炼成绩 >= 60`（或对照学校学期公里要求）推算。

### 3. 体测预约查询（结构化 JSON API，实测有真实数据）

- **请求**：`POST https://tygl.zstu.edu.cn/api.php?module=stu&file=ajax_stu&title=stu_ht_order&action=getSessionList&isAjax=1`
  - `Content-Type: application/x-www-form-urlencoded`
  - 请求体：`periodno=115`（当前批次号，可从 `stu_ht_order` 页面 DOM/脚本中读取）
  - 需要 Cookie：`PHPSESSID`、`userKey`
- **返回 JSON 顶层字段**：`bookinginfo`（我的有效预约）、`historybookinginfo`（历史预约）、`infoStandby`（候补）、`sessioninfo`（可预约场次列表）、`count`。
- **实测 `bookinginfo[0]` 样例**（无个人身份敏感字段）：
  ```json
  {
    "sessionno": "910101952",
    "sessionname": "12月16日下沙室内体测",
    "placename": "万人体育场118（体测中心）-下沙",
    "placelocation": "万人体育场118（体测中心）",
    "teststarttimestamp": "2026-12-16 18:00",
    "testendtimestamp": "21:00",
    "bookingtimestamp": "2026-12-14 14:59:04",
    "bookingendtimestamp": "2026-12-16 18:00:00",
    "status": "1",
    "jkcsn": "2026-2027",
    "times": "1",
    "periodno": "115"
  }
  ```

### 4. 其他已捕获只读 Ajax 接口（均需 `PHPSESSID` + `userKey`）

- 通知列表：`POST /api.php?module=stu&file=ajax_stu&title=stu_notice&action=getNoticeList&isAjax=1`（`ifopen=1&targetpage=1&pagesize=10`）
- 反馈列表：`POST /api.php?module=stu&file=ajax_stu&title=stu_feedback&action=getFeedbackList&isAjax=1`（`studentno=<学号>&targetpage=1&pagesize=20`）
- 免跑/里程申诉开放状态：`POST /api.php?module=stu&file=ajax_stu&title=stu_sun_special&action=getBaseCondition&isAjax=1`、`...title=stu_sun_addapply&action=getBaseCondition&isAjax=1`

## 可行性：能否在 Study Inbox 里显示公里数

- **结论**：**技术上完全可行（只读解析 `stu_sun_score` HTML 即可），但业务上只能做到「官方认定里程 + 体测预约日程」，暂无法保证替代「闪动校园」看实时公里数。**
  - 若确认 `tygl.zstu.edu.cn` 与闪动校园为 T+1 自动同步：可在 Study Inbox 侧栏或「课程成绩/体测」卡片中直接展示 `学期有效公里总数`、明细条数与最近一次跑步日期/配速，**基本替代开 App 查进度**（但实际跑步打卡仍必须用手机 App）。
  - 若体育部仅按月/期末集中导入数据：则 `tygl` 仅适合作为「期末达标核验 + 体测预约提醒（`bookinginfo` → `type=exam`）」，日常查公里仍需看 App。
- **需要什么登录态**：
  - 与教务系统共用**同一套浙理工统一身份认证（`sso.zstu.edu.cn`）**！如果 Study Inbox 后续接入教务系统，一次 SSO 登录后只需在同浏览器上下文顺手访问一次 `http://tygl.zstu.edu.cn/` 即可免密换取 `PHPSESSID` + `userKey`，无需额外登录一套账号。
  - 网络约束同其他校园站：在零信任 VPN 下需经 Playwright（系统 Edge，清除代理环境变量）访问。
- **刷新频率 / 过期时间**：
  - **建议刷新频率**：每天 1 次（或用户手动点击「同步」时），无需高频轮询。
  - **会话过期时间**：PHP 默认会话（`PHPSESSID`）通常 20–30 分钟无交互失效（实测考试页通过 `heartbeat` 保活）；若 `sso.zstu.edu.cn` 的 `SOURCEID_TGC` 仍有效，访问 `http://tygl.zstu.edu.cn/` 可静默重签，否则标记 `needs_reauth`。

## 未查到 / 限制

1. **未抓到非空跑步明细行的实际 HTML 样本**：实测账号本学期 `stu_sun_score` 显示 `学期有效公里总数 = 0`、全部 9 张记录表为「查询不到记录！」，未能确认单条有效/无效跑步记录的「状态」枚举值（如「有效」「配速异常」「超上限」等）及闪动校园到 `tygl.zstu.edu.cn` 的真实同步延迟周期。
2. **缺少直接的「达标目标公里数」接口**：页面只展示已完成公里数与折算成绩，未返回男/女生学期目标公里数（需查学校当学期阳光长跑细则硬编码或由用户自填）。
3. **闪动校园无官方学生网页端**：无法通过浏览器网页直接登录闪动校园查实时轨迹/里程；移动端 App 抓包不在本次内网调研范围内。
4. **其他内网途径未查到跑步数据**：`one.zstu.edu.cn` 无体育/跑步流程；教务系统 `jwglxt.zstu.edu.cn` 仅记录体育课课表与最终课程总评成绩，不含跑步里程；体育教研部无独立公开官网，微信企业号/公众号端未在 PC 浏览器内网范围查到独立公开页。
5. **只读红线**：接入时严禁触碰 `stu_ht_order` 的预约/取消操作、`stu_sun_special`/`stu_sun_addapply` 的提交表单及 `stu_exam` 的开始答题入口。
