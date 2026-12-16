# 浙江理工大学 信息源调研

> **2026-12-15 未登录探测。** 登录后的课表、考试、成绩接口后来写在 `docs/interfaces/zstu-jw.md`，不要再按下文「待抓包」来做。教务公网直连在当天晚上起返回 HTTP 483，不能免 VPN，见 `docs/interfaces/zstu-net.md`。

调研日期：2026-12-15｜方式：Playwright（系统 Edge headless，校园网零信任 VPN 环境）只读探测，未登录账号、未提交任何表单。

## 结论

1. **教务系统真实入口是正方 V-9.0**（`https://jwglxt.zstu.edu.cn/sso/jasiglogin` / `/jwglxt/xtgl/login_slogin.html`），个人课表和考场必须先过 `sso.zstu.edu.cn`（支持微信/钉钉扫码），未登录全部 302 拦截，登录后具体 XHR 接口待用户扫码抓包确认。
2. **校历与校内/教务公告可直接免登录抓取**：`s.zstu.edu.cn` 提供结构化 JSON 接口（含学期起止日与周数、校内/教育教学公告），`jwc.zstu.edu.cn` 提供静态 HTML 公告与全校总课表 Excel 附件。
3. **调停课独立公开页面未查到**（调课在教务系统内部流转）；另实测当前零信任 VPN 环境下 Python `requests` 直连 `*.zstu.edu.cn` 均超时，必须通过 Playwright（系统浏览器）发起访问。

## 入口清单表

| 系统 | URL | 公开? | 登录方式 | 可抓内容 |
|---|---|---|---|---|
| 教务管理系统（正方 V-9.0） | `https://jwglxt.zstu.edu.cn/sso/jasiglogin`（SSO）<br>`https://jwglxt.zstu.edu.cn/jwglxt/xtgl/login_slogin.html`（直登） | 否（业务页均 302 到登录页） | CAS 统一认证（微信/钉钉扫码、密码、短信、人脸）或正方原生学号+RSA密码 | 个人课表、考试安排、成绩、调课结果（均需登录，接口待登录后抓包） |
| 统一身份认证（CAS） | `https://sso.zstu.edu.cn/login` | 登录页公开 | 学工号/手机/证件号+密码、微信扫码、钉钉扫码、短信验证码、人脸识别 | 无个人业务数据；仅作各系统单点登录入口 |
| 校内信息门户 & 校历 API | `https://s.zstu.edu.cn/#/home`<br>`https://s.zstu.edu.cn/zstu-portal-card-web/#/curriculum` | **是（JSON 免登录）** | 无需登录（读公开资讯与校历） | **当前学期校历 JSON**（开学/结束日、总周数、校历图）、校内公告/教育教学/学生管理等 7 栏目 JSON |
| 教务处官网 | `https://jwc.zstu.edu.cn/`<br>学生公告：`/xsgg.htm`<br>通知公告：`/tzgg.htm`<br>考试/选课/排课：`/jxyx1/{ksgl,xkgl,pkgl}.htm` | **是（静态 HTML）** | 无需登录 | 四六级/省计算机/期中考试通知、选课通知、体测/缓考通知、行事历 PDF、每学期全校总课表 `.xlsx` |
| 校历（教务处/主站） | `https://jwc.zstu.edu.cn/index/lgxl.htm`<br>`https://jwc.zstu.edu.cn/index/jwcxsrl.htm`<br>`https://www.zstu.edu.cn/xl.htm`（旧） | **是** | 无需登录 | 教务处嵌入 2026-2027 校历 PDF 与本科教学行事历 PDF；主站 `xl.htm` 停留在 2024-2025（不推荐） |
| 学院官网（以计算机学院为例） | `https://jsjxy.zstu.edu.cn/`（完整列表见主站「学院链接」） | **是（静态 HTML）** | 无需登录 | 各学院本科生教学与通知公告（VSB 模板，各学院域名与栏目路径不统一） |
| 网上办事大厅 | `https://one.zstu.edu.cn/zjlg_portal/index.do` | 流程目录公开，待办需登录 | CAS 统一认证 | 公开办事指南；个人待办（`tasksTodo.do`）需登录 |
| 体育工作系统 | `http://tygl.zstu.edu.cn/` | 否（302 到 CAS） | CAS 统一认证 | 推测含体测预约/查询，未登录未查到内部接口 |
| 学在浙理（超星校内门户） | `https://zstu.mh.chaoxing.com/` | 首页公开 | 超星账号 / 校内入口 | 实际作业与课程已在 Study Inbox 超星适配器（`adapters/chaoxing.py`）接入 |
| 校内资源（VPN 说明） | `https://www.zstu.edu.cn/zhzl1/xnzy.htm` | **是** | 无需登录 | 零信任 VPN（2026-05 更新）/ sslvpn / webvpn 入口说明（旧 `vpn.zstu.edu.cn` 已不可连） |

## 逐个说明

### 教务系统

- **入口**：
  - 官网与教务处首页指向的官方入口为 `http://jwglxt.zstu.edu.cn/sso/jasiglogin`（实测 307 跳 HTTPS → 302 跳 `https://sso.zstu.edu.cn/login?service=https%3A%2F%2Fjwglxt.zstu.edu.cn%2Fsso%2Fjasiglogin`）。
  - 注意不是 `jwxt.zstu.edu.cn`（不可达），且 `https://jwglxt.zstu.edu.cn/` 根路径返回 Tomcat 404；应用上下文路径为 **`/jwglxt/`**。
  - 实测存在正方原生直登页：`https://jwglxt.zstu.edu.cn/jwglxt/xtgl/login_slogin.html`（HTTP 200，标题「教学管理信息服务平台」）。
  - 系统指纹：**正方软件股份有限公司 版本 V-9.0**，前端框架 `zftal-ui-v5-1.0.2`。
- **登录**：
  - 方式一（推荐）：经 `https://jwglxt.zstu.edu.cn/sso/jasiglogin` 走统一身份认证 CAS（支持微信/钉钉扫码），回跳后获得 `jwglxt.zstu.edu.cn` 会话 Cookie。
  - 方式二（原生直登）：在 `/jwglxt/xtgl/login_slogin.html` 提交表单（含隐藏 `#csrftoken`，初始无验证码，支持 `/jwglxt/kaptcha` 刷新；密码用 RSA 加密）。
  - 已验证的未登录公开接口：
    - `GET https://jwglxt.zstu.edu.cn/jwglxt/xtgl/login_getPublicKey.html`（无需 Cookie）
    - 返回字段示例：`{"modulus": "AKjEHJrHQj66...", "exponent": "AQAB"}`
- **课表接口**：
  - **未登录不可读取**：实测未登录 GET 以下正方标准路径均被拦截并 **302 重定向到 `/jwglxt/xtgl/login_slogin.html`**（而不存在的静态路径返回自定义 404「您访问的页面不存在哦」）：
    - `GET https://jwglxt.zstu.edu.cn/jwglxt/kbcx/xskbcx_cxXskbcxIndex.html?gnmkdm=N2151` → 302 登录页
    - `GET https://jwglxt.zstu.edu.cn/jwglxt/kbcx/xskbcx_cxXsgrkb.html?gnmkdm=N2151` → 302 登录页
    - `GET https://jwglxt.zstu.edu.cn/jwglxt/kwgl/kscx_cxXsksxxIndex.html?gnmkdm=N358105` → 302 登录页
    - `GET https://jwglxt.zstu.edu.cn/jwglxt/xtgl/index_initMenu.html` → 302 登录页
  - **登录后接口与字段：本次未登录，尚未抓包实测**。按正方 V-9.0 惯例及上述 302 路由特征，个人课表高度可能走 `/jwglxt/kbcx/xskbcx_cxXsgrkb.html`（带 `xnm`/`xqm` 学年学期参数、需会话 Cookie 返回 JSON），但**确切方法、参数、字段（周次/星期/节次/课程/教师/场地）须在用户本人扫码登录后通过 Playwright 监听 XHR 实测确认**。
  - 补充：教务处《关于公示2026-2027学年第二学期课程表的通知》（`https://jwc.zstu.edu.cn/info/1062/19084.htm`）确认教务系统课表包含课程名称、考试形式、学时、教室类型、教学场地（含下沙/临平校区）、上课时间、任课老师；另排课管理页每学期会公开挂出全校总课表 Excel（如 `2026-2027学年第一学期总课表.xlsx`，位于 `https://jwc.zstu.edu.cn/info/1017/18970.htm`），但为全校大表、不含个人选课记录。
- **来源**：`https://jwc.zstu.edu.cn/` 底部「教务管理系统」链接、`https://www.zstu.edu.cn/`「在校生」导航、实测重定向链与登录页源码。

### 统一身份认证（CAS）

- **入口**：`https://sso.zstu.edu.cn/login`（支持 `?service=<目标系统URL>`）。
- **认证体系**：标准 CAS 协议 + LinkID Angular SPA 前端（`/public/cas-login/`）。
- **登录方式**（页面说明与可见 `.authIcon` 图标实测确认）：
  1. **账号密码**：支持学工号、绑定手机、证件号（`authmethod/username/dictconfig/get` 返回配置）；前端加载 `jsencrypt.min.js` + `crypto-merged.min.js` 加密密码，表单 POST `/login` 携带 `username`、`password`（密文）、`execution`、`type`、`_eventId`、`captcha_code`。
  2. **微信扫码**（`Wechat.png`）
  3. **钉钉扫码**（`dingDingQr.png`）
  4. **手机短信验证码**（`smsLogin.png`）
  5. **人脸识别**（`faceOneToOne.png`）
- **未登录可获取内容**：仅公开页面配置与认证方式字典（如 `GET https://sso.zstu.edu.cn/public/deploy/domain/domain.json`、`POST /linkid/protected/api/dictconfig/get`），无任何学生个人数据。
- **说明**：`domain.json` 中提到的 `https://myapp.zstu.edu.cn` 实测返回 `ERR_CONNECTION_CLOSED`，不可访问。

### 校内信息门户与校历（推荐公开 JSON 源）

`https://s.zstu.edu.cn/`（校内信息门户）为前后端分离 Vue SPA，**公开只读接口均无需 Cookie**，结构规整：

1. **当前学期校历 JSON**（解决学期第 1 周起始日问题）
   - 方法与 URL：`GET https://s.zstu.edu.cn/portal-api/homepage/schoolCalendar/get`
   - 是否需要 Cookie：否
   - 页面入口：`https://s.zstu.edu.cn/zstu-portal-card-web/#/curriculum`（`ie.zstu.edu.cn` 对应链接会跳至此页）
   - 实测返回字段示例：
     ```json
     {
       "state": 200,
       "isSuccess": true,
       "data": {
         "id": "2064247697662734338",
         "year": 2026,
         "semester": 1,
         "startTime": "2026-09-14 00:00:00",
         "endTime": "2027-01-22 00:00:00",
         "fileUrl": "http://ie.zstu.edu.cn//zbpfile/zbp_portal/2026/06/09/4864d1eb0e394372baab4b644a7f2d05.png",
         "weeksCount": 19,
         "meetingWeeks": null
       }
     }
     ```
2. **门户栏目列表 JSON**
   - 方法与 URL：`GET https://s.zstu.edu.cn/portal-api/contentFile/getList`
   - 是否需要 Cookie：否
   - 实测返回：`[{"id":"1","name":"校内公告"}, {"id":"2","name":"理工要闻"}, {"id":"5","name":"教育教学"}, {"id":"9","name":"科学研究"}, {"id":"6","name":"组织人事"}, {"id":"7","name":"学生管理"}, {"id":"8","name":"综合服务"}]`
3. **门户分栏目公告列表 JSON**
   - 方法与 URL：`GET https://s.zstu.edu.cn/portal-api/contentFile/getPage?columnId={id}&page=1&size=10`
   - 是否需要 Cookie：否
   - 推荐栏目：`columnId=1`（校内公告，实测含四六级教学楼封闭管理、放假安排、无线网暂停等）、`columnId=5`（教育教学，实测同步教务处课表公示、期末出卷、专业分流等）、`columnId=7`（学生管理）。
   - 实测返回 `data.list[]` 字段示例：
     ```json
     {
       "id": "dd4544a7-370f-4a10-ad7c-16f84e192097",
       "title": "关于大学外语四六级考试期间教学楼封闭管理的通知",
       "detailUrl": "https://s.zstu.edu.cn/#/information/dd4544a7-370f-4a10-ad7c-16f84e192097?columnId=1",
       "deptName": "教务处",
       "publishDay": "2026-12-08 22:10",
       "topFlag": 0
     }
     ```
   - 备注：`detailUrl` 对应的正文详情 JSON 接口本次点击未捕获到独立 XHR，暂未查到。

### 教务处与学院官网公告（公开静态 HTML）

- **技术架构**：博达（VSB）静态 CMS，无需登录、无验证码，HTML 服务端直出，列表容器为 `.list_con`，每条含发布日期（`YYYY-MM-DD`）与 `info/{栏目号}/{文章号}.htm` 链接，正文容器 `#vsb_content`，附件走 `/system/_content/download.jsp?...`。
- **关键栏目清单**：
  - **学生公告（首选）**：`GET https://jwc.zstu.edu.cn/xsgg.htm`（共 1133 条，每页 15 条；实测覆盖体测/补测、四六级笔试/口语、省计算机等级考试、期中考试查询通知、课程缓考与放弃考核申请、校际选修课、第二课堂学分）。
  - **通知公告**：`GET https://jwc.zstu.edu.cn/tzgg.htm`（共 2910 条；课表公示、学生评教、专业分流、毕业设计等）。
  - **考试管理**：`GET https://jwc.zstu.edu.cn/jxyx1/ksgl.htm`（等级考试报名/考前提示/成绩查询）。
  - **选课管理**：`GET https://jwc.zstu.edu.cn/jxyx1/xkgl.htm`（各轮选课与选教材安排）。
  - **排课管理**：`GET https://jwc.zstu.edu.cn/jxyx1/pkgl.htm`（课表公示及全校总课表 `.xlsx` 附件）。
  - **教务处校历 / 行事历**：`https://jwc.zstu.edu.cn/index/lgxl.htm`（内嵌 PDF 预览）、`https://jwc.zstu.edu.cn/index/jwcxsrl.htm`（直接提供 `2627-1本科教学工作行事历.pdf` 下载）。
- **学院官网**：从 `www.zstu.edu.cn` 提取的学院站点（如计算机科学与技术学院 `https://jsjxy.zstu.edu.cn/`、信息学院 `https://sise.zstu.edu.cn/`、理学院 `https://sci.zstu.edu.cn/`）同样是公开 VSB 静态 HTML，但各学院路径不统一，如需抓取建议按用户所属学院配置单个入口。

### 考试安排与调停课通知

- **考试安排**：
  - **公共考务时间/报名/提示**：可直接从 `jwc.zstu.edu.cn/xsgg.htm` 与 `jxyx1/ksgl.htm` 抓取。
  - **个人考场与座位**：根据教务处通知 `https://jwc.zstu.edu.cn/info/1192/19037.htm`，需登录教务管理系统 →「信息查询」→「考试信息查询」，选择学年、学期、考试名称查询。接口需登录，待抓包。
- **调停课通知**：
  - **未查到**公开的独立「调停课」查询页或接口。教务处《关于公示2026-2027学年第二学期课程表的通知》（`19084.htm`）明确调课申请与结果均在教务系统内部流转；仅有全校级封楼/考试停课通知会发在 `s.zstu.edu.cn`（`columnId=1`）和 `jwc.zstu.edu.cn`。

### 网络访问约束（重要实测发现）

- 当前机器开启校园网零信任 VPN 时，**Python `requests` 直连 `www.zstu.edu.cn`、`jwc.zstu.edu.cn`、`sso.zstu.edu.cn`、`jwglxt.zstu.edu.cn`、`s.zstu.edu.cn` 全部 `ReadTimeout`**，而 **Playwright 启动系统 Edge（`channel="msedge"`）访问上述所有站点均在 1–2 秒内返回 200**。
- 原因推测为零信任 VPN 客户端按浏览器进程或系统网络栈代理流量。若后续写适配器，建议统一基于 Playwright（系统 Edge/Chrome）或在确认本机代理端口后再评估直连 `requests`。

## 对 Study Inbox 的建议

- **课表能不能直接抓**：**可行性很高，但必须走用户登录态（无法免登录）**。
  - 教务系统是标准正方 V-9.0，且 `sso.zstu.edu.cn` 支持**微信/钉钉扫码登录**——可以完全复用项目现有的「`adapters/login.py` 弹浏览器扫码保存 Cookie → Playwright 只读同步」模式，不需要保存用户教务密码。
  - 配合 `s.zstu.edu.cn/portal-api/homepage/schoolCalendar/get` 免登录校历接口拿到 `startTime`（开学第一周周一），就能把正方课表的「第 N 周、星期 X、第 A-B 节」精确换算为真实日历日期，彻底替代手动导入课表 PDF。
- **优先级**：
  1. **P0（立即低成本可做）**：接入 `s.zstu.edu.cn/portal-api/homepage/schoolCalendar/get` 自动校准学期起始周与当前周次。
  2. **P1（核心高价值，需用户配合一次扫码抓包）**：做 `adapters/zstu_jw.py`（只读），扫码登录 `jwglxt.zstu.edu.cn/sso/jasiglogin` 后抓包确认个人课表 + 个人考试信息查询两个 XHR 接口，一并替代手动导入课表并补齐期末/期中考试日程。
  3. **P2（锦上添花）**：接入 `jwc.zstu.edu.cn/xsgg.htm`（学生公告）与 `s.zstu.edu.cn` `columnId=1,5`（按关键词过滤四六级/补考/缓考/体测/封楼停课），作为通知卡片展示，不混入必做作业列表以免噪音过多。

## 未解决

1. **教务系统登录后课表与考试接口未实测**：本次未登录学生账号，尚未抓包确认 `jwglxt.zstu.edu.cn` 登录后学生个人课表（及选课/调课后最新课表）与「考试信息查询」的真实 URL、请求参数、Cookie 名称及 JSON 字段结构。需用户本人通过 Playwright 扫码登录一次并录下只读 XHR。
2. **Cookie 有效期与零信任 VPN 依赖**：尚不确定教务系统 Cookie 离线（关闭零信任 VPN 后）是否能直连 `jwglxt.zstu.edu.cn` 和 `s.zstu.edu.cn`，以及会话过期时长（正方通常 20–30 分钟无操作过期，更适合「开学/选课后手动点同步课表」而非高频轮询）。
3. **调停课动态通知未查到**：公开站点无独立调停课列表，需在登录后确认教务系统内是否存在「调停课查询」菜单或站内消息接口。
4. **`s.zstu.edu.cn` 公告正文详情接口未查到**：列表页 JSON 已拿到 `detailUrl`，但正文详情 API 路径未在本次捕获，若需抓正文摘要可再抓一次点击详情页的 XHR（或直接外链跳转 `detailUrl`）。
5. **体育工作系统（`tygl.zstu.edu.cn`）**：需 CAS 登录，未查到内部体测预约/成绩接口。
