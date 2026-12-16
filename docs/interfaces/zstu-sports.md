# 浙理工 跑步/闪动校园 内网替代 调研

> **调研，没有适配器。** 闪动校园和体育系统都没进 `adapters/registry.py`。文中用 `zstu_net.py` 访问 `tygl.zstu.edu.cn` 是当天的抓取方法，不是「教务可以免 VPN」，也没有做成同步功能。教务公网 483 见 `docs/interfaces/zstu-net.md`。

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


---

## 复查（2026-12-15 晚）

> 复查背景：用户已在「闪动校园」App 跑完 120 公里，但上次抓取 `tygl.zstu.edu.cn` 的 `stu_sun_score` 显示 `0`。本次复用有效登录态（经 `adapters/zstu_net.py` 公网直连 `tygl.zstu.edu.cn`，只读访问）对 `stu_sun_score` 的全部 `year` 参数、源码/JS、全站其余栏目逐一复核，并补充调研「闪动校园」App 数据路线。

### 结论

1. **已排除「查错页面 / 传错学期 / 漏抓 XHR / 登录态异常」**：同一会话下 `stu_ht_order` 仍能拉回本人真实体测预约（`12月16日下沙室内体测`），说明登录态与身份完全正确；但 `stu_sun_score` 为纯服务端 PHP 渲染 HTML（**无任何独立 XHR 异步加载里程**），无论传何种 `year` 参数或 POST 表单，全部返回 `学期有效公里总数 = 0` 且 9 张明细表均为「查询不到记录！」。全站其他 7 个学生栏目也**没有任何跑步里程数据**。
2. **矛盾根因判断**：`tygl.zstu.edu.cn`（北京知行灵动）与「闪动校园」（杭州闪动信息服务有限公司）是**两家不同厂商的系统**。目前正值学期中后期（期末体测尚在预约中、`stu_pe_score` 暂未开放、`stu_sun_addapply` 里程申诉尚未开放），极大概率是**体育部尚未执行本学期闪动校园数据向 `tygl.zstu.edu.cn` 的批量导入**（另一个需用户顺手核对的小概率原因是 App 内学号绑定有误）。
3. **「闪动校园」无合法公开学生网页端/API**：官方仅提供移动端 App，不开放学生 Web 查数或数据导出，且具备强风控（检测 Root/模拟器/Hook/异常定位）。因此 Study Inbox **不建议走逆向/模拟登录抓取 App 协议**，更推荐「`tygl` 官方结算监控（查体测预约 + 盯期末入账）+ App 截图/手动更新实时进度」的零风险组合方案。

### stu_sun_score 复查记录（每个 year 的返回）

- **登录态交叉验证**：同一会话访问 `stu_ht_order` 并请求 `getSessionList`（`periodno=115`），返回 HTTP `200`，`bookinginfo_count = 1`（`12月16日下沙室内体测`，`万人体育场118（体测中心）-下沙`，`2026-12-16 18:00–21:00`），证实会话与本人身份 100% 正常。
- **HTML 源码与 JS 核查**：
  - 剔除全站公共页头/通用脚本后，`stu_sun_score` 页面正文仅约 `10 KB` 纯静态 HTML，**没有 `<select>`、没有 `<form>`、没有页面专属 `<script>` 或 XHR/Ajax 请求**（此前看到的大段 JS 均为全站公共头部里的角色切换与通用 Excel 导出代码）。
  - 学期切换栏仅渲染了一个链接标签：`<a href='?module=stu&title=stu_sun_score&year=2026-2027_1'>2026-2027-1</a>`（与大一新生入学首学期一致）。
  - 页面正文中**完全没有任何**提及「闪动」「同步」「说明」「注意」的规则提示文字（关键词扫描命中数均为 `0`），仅有 9 张空表的表题。
  - **9 张明细表分工**：第 1 张 `群体活动记录`（组织类型/名称/里程/生效时间）用于活动抵扣；其余 8 张（均位于 `<div class='sundetail 2026-2027-1'>` 下，列头统一为 `序号 | 日期 | 距离(km) | 速度(min/km) | 状态`）中，`校内定向跑记录`、`区域内运动记录`、`1-12周记录`、`13周及以后记录` 承接分类/分阶段阳光跑明细，`运动队导入记录`、`其它奖励导入记录` 承接人工导入加分，`上限控制记录`、`求和项目记录` 承接按规则截断与汇总——当前 9 张表全部为空。
- **各 `year` 参数实测结果**（GET 与 POST `year=...` 均测试）：

| 请求方式与参数 | HTTP 状态 | 页面渲染学期 Tab | 阳光跑及抵扣 / 其他有效 | 学期有效公里总数 | 学期课外锻炼成绩 | 9 张明细表 |
| --- | --- | --- | --- | --- | --- | --- |
| GET 不传 `year`（默认） | `200` | `2026-2027-1` | 空 / 空 | `0` | `0` | 全空（「查询不到记录！」） |
| GET `year=2026-2027_1` | `200` | `2026-2027-1` | 空 / 空 | `0` | `0` | 全空 |
| GET `year=2025-2026_2` | `200` | `2026-2027-1` | 空 / 空 | `0` | `0` | 全空 |
| GET `year=2025-2026_1` | `200` | `2026-2027-1` | 空 / 空 | `0` | `0` | 全空 |
| GET `year=2026-2027_2` | `200` | `2026-2027-1` | 空 / 空 | `0` | `0` | 全空 |
| POST `year=2026-2027_1` / `2025-2026_2` / `2025-2026_1` | `200` | `2026-2027-1` | 空 / 空 | `0` | `0` | 全空 |

### 其它页面检查

遍历 `/main.php` 顶部全部菜单（`《体育课》`/`《教学活动》`、`《体质测试》`、`《课外锻炼》`、`《在线考试》`、`《通知&反馈》`、`《综合测评》`）及对应 Ajax 只读接口，结果如下：

| 页面 / 接口 | 实测内容 | 是否有跑步里程 |
| --- | --- | --- |
| `stu_pe_synth`（综合测评） | 正文区域完全空白（仅有前端 Tab 切换脚本，后端未输出任何学期测评表） | 无 |
| `stu_pe_score`（体育课成绩） | 直接显示「`当前页面暂未开放！`」 | 无 |
| `stu_ht_score`（体测成绩） | 有 `2026年(1)` 基本信息与空成绩表（`最后更新 2026-09-17 11:06:41`，室内体测尚未进行） | 无 |
| `stu_exam`（体育理论考） | 显示本学期体育班 `体育基础((2026-2027-1)-03441-42)`、剩余答题次数 `1`、尚未考试（页内提示仍为旧考试窗 `2025-05-26` 至 `2025-06-01`） | 无 |
| `stu_sun_special`（免跑申请） | `getBaseCondition` 返回 `{"status":"ERROR","msg":"当前不允许申请特殊情况"}`；`getStuSpeApplyLeftInfo` 返回 `null`；`getStuSpeApplyList` 返回 HTTP `500` | 无 |
| `stu_sun_addapply`（里程申诉） | `getBaseCondition` 返回 `{"status":"ERROR","msg":"当前不允许里程申诉"}`；`getStuAddApplyLeftInfo` 返回 `null`；`getStuAddApplyList` 返回 HTTP `500` | 无 |
| `stu_notice`（通知公告） | `getNoticeList`（`ifopen=1` 与 `ifopen=0`）均返回 `{"msg":"无数据","count":0,"status":1}` | 无 |
| `stu_feedback`（反馈） | 反馈类型下拉含「课外锻炼」「综合评价-课外锻炼相关问题」等项，本人历史反馈为空 | 无 |
| `s.zstu.edu.cn` 门户栏目 1/5/7 | 检索最近 50 条公告，未见闪动校园/阳光长跑导入时间说明 | 无 |

### 闪动校园数据来源调查

- **App 与开发主体**：
  - 名称：**闪动校园**（及「闪动校园Pro」），Android 包名 `com.huachenjie.shandong_school`。
  - 开发/运营方：**杭州闪动信息服务有限公司**（官网 `https://www.huachenjie.cn/`，协议/H5 域名 `https://mh5.huachenjie.com/`，浙ICP备2022027251号）。
- **网页端 / 小程序 / 官方接口与导出**：
  - **无面向学生的公开网页端**：Web 管理端仅面向高校体育教师/管理员。
  - **无官方全功能微信小程序**：核心打卡与记录查询均在 iOS/Android App 内（Microsoft Store 曾上架适配版，但不提供公开 Web API）。
  - **无官方公开学生 API，无自助 CSV/Excel/GPX 导出**：个人留存通常只能通过 App 内跑步记录页截图。
- **凭据与认证要求**：
  - 手机端使用 **手机号 + 短信验证码（或密码）** 登录，并在校方通道完成 **学号/实名绑定** 后才与学校体育数据关联。
  - 公开技术资料显示，其客户端通信普遍带有请求签名/时间戳/设备指纹校验，且防作弊检测严格（检测 Root、模拟器、Xposed/Hook、虚拟定位、异常轨迹等，误触会导致成绩无效或封号）。
- **可复刻的只读抓包调研路线（仅方案与风险，未对用户设备操作）**：
  1. **非越狱 iOS 真机 + 局域网代理（风险最低）**：同局域网电脑运行 mitmproxy / Charles（或 iOS 端 Reqable/Stream），手机 Wi-Fi 设代理并信任自签 CA，仅打开 App「跑步记录/总里程」页观察只读请求 URL、鉴权头与 JSON 结构。**前提**：App 未开启 SSL Pinning；若开启证书固定，非越狱环境无法直接解密 HTTPS。
  2. **非 Root Android 真机 + 局域网代理**：同样受限于 Android 7+ 不信任用户 CA 与 SSL Pinning；**强烈不建议用模拟器 / Root / Hook 环境登录本人真实账号**，极易触发闪动校园防作弊风控导致已跑的 120 公里成绩被清零。
  3. **合法只读判定**：技术上若能不触发风控拿到短期只读 Token，可以只读查询；但因为缺少官方开放授权（无 OAuth / 无 API Key），Token 续期、请求签名算法迭代与风控误杀风险均不可控，**不适合作为普通用户默认自动同步方案**。

### 路线与建议

1. **先确认内网同步周期（低成本、高收益）**：
   - 由于 `stu_sun_score` 的 9 张表结构明确面向系统结算（且 `stu_sun_addapply` 里程申诉与 `stu_pe_score` 均未开放），大概率为**期末集中导入**而非实时同步。
   - 建议用户下一次打开闪动校园时顺手核对两件事：① App 个人资料页绑定的学校与学号是否准确；② 体育课群/老师通知里是否写明了「闪动校园数据什么时候导入体育系统 / 申诉窗口何时开放」。
   - 待本学期末（如体测完成后 / 考试周前）再跑一次只读抓取 `stu_sun_score`，即可拿到真实非空样本并实测同步周期。
2. **Study Inbox 推荐产品形态（分层落地，零风控）**：
   - **第一层（直接可接，高确定性）**：接入 `tygl.zstu.edu.cn` 的 `stu_ht_order`（体测预约 JSON → 日程/考试提醒）+ 每日一次只读轮询 `stu_sun_score`（一旦期末导入即显示官方认定公里数与成绩，并在出现「App 已跑 120km 但官方仍为 0」时提醒用户在申诉期提交申诉）。
   - **第二层（平时查进度替代开 App，推荐方案）**：采用 **手动快录 / App 截图导入**（类似课表 PDF 导入与文本粘贴解析）——用户跑完或每隔几天把闪动校园总里程页截图拖进 Study Inbox，提取「累计公里数 / 目标公里数 / 更新时间」展示进度条。优点：**零封号风险、不碰 App 逆向与 SSL Pinning、立即可用**。
   - **第三层（可选实验，不默认启用）**：仅在用户明确愿意用非越狱真机配合做一次局域网只读抓包，且确认无 SSL Pinning / 无强动态签名时，再评估是否写独立的只读本地同步脚本。

### 未确认

1. **本学期闪动校园 → `tygl.zstu.edu.cn` 的官方同步/导入时间点**：`tygl` 站内通知与门户近期公告均未写明，需看体育课通知群或期末再复测确认。
2. **用户闪动校园 App 内的实际学号绑定状态与是否显示「有效里程 120km」**：需用户本人在 App 内确认（排除绑定偏差或「总里程 vs 有效里程」口径差异）。
3. **闪动校园最新客户端是否开启 SSL Pinning 与请求体加密签名**：未对用户真机抓包，尚无法确认纯代理抓包能否明文看到跑步列表接口。
