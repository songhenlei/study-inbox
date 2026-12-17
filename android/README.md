# 学习收件箱 · 安卓客户端（B 版）

手机自己登录五个平台，只读同步作业、考试和通知，写入本机 SQLite。不连电脑也能看收件箱、改完成状态、忽略和删除。电脑是可选的共享中转：给电脑浏览器和 iOS 网页看同一份任务。默认数据源是本地库，不是电脑上的 `/api/tasks`。

包名 `org.studyinbox.mobile`，`versionName` 0.3.0，最低 Android 9（API 28）。

## 手机上的用法

1. 打开「平台」。每个平台点「登录」，在应用自己的 WebView 里登录一次。登录态是系统 `CookieManager` 里这个应用的 cookie，不读取官方 App，也不需要 root。
2. 点「同步已登录的平台」，或下拉收件箱。应用用本机 cookie 拉取任务，按与电脑相同的 ID、去重、完成保留和清理规则写入本地库，然后刷新列表。
3. 应用回到前台时只重新读本地库，不会每次都打平台。进程启动时，如果已有登录平台，会再同步一次。系统还会注册一个至少 15 分钟一次的 WorkManager 任务（需要网络），唯一名称 `study-inbox-local-sync`。
4. 「清除登录」会清掉该平台相关域名的 cookie，并记一条本地退出标记。平台返回需要重新登录时，卡片上显示 `needs_reauth`。教务连不上校园网或零信任时显示 `needs_vpn`，旧任务保留。

教务是否登录不看匿名 `JSESSIONID`，只看 WebView 是否到达 `.../jwglxt/xtgl/index_initMenu.html`。易班是否登录看 `.yiban.cn` 的 `yiban_user_token`，或 `.yooc.me` 的 `user_token`、`sessionid`、`yiban_id`、`user_id`。`https://www.yiban.cn/login`（含 `?`、`#`、末尾 `/`）不算登录成功；到达 `https://www.yiban.cn/`（非 `/login`）或 `https://www.yooc.me/group/...`、`https://www.yooc.me/dashboard...` 才算。登录成功后会再打开一次优课「我的课群」。清除登录会清掉这些 cookie，包括带 Domain 的那一份。登录页保留桌面 UA，并打开宽视口、概览缩放和双指缩放。雨课堂官网把 viewport 锁在设备宽度且禁止缩放，主文档会在解析前改成按屏幕缩好的 1200 宽视口，并把「登录网页版」留在当前 WebView；`/web` 登录壳不改。页面把状态栏和导航条的 insets 垫在内容外面，提示和底部按钮不再被系统栏挡住。

## 可选：推到电脑

电脑上：

1. 若 8789 上已有只听本机的网关，先 `stop.cmd`，再 `start.cmd lan`（绑定 `0.0.0.0:8789`）。
2. 设置 `STUDY_INBOX_AGENT_TOKEN`。手机和电脑在同一 Wi-Fi 或同一 Tailscale。不要把 8789 暴露到公网。HTTP 没有加密。

手机「设置」里保存电脑根地址（不要带 `/web/`）和 token，例如 `http://192.168.1.8:8789`。模拟器访问电脑本机用 `http://10.0.2.2:8789`。地址留空表示只用本地库。

同步成功后，手机会 `POST /api/device/sync`，只带该平台里类型为作业、考试、通知的任务，以及这些任务尚未推送的状态/忽略/删除操作，还有 `claim: true`。雨课堂留下的 `course` 行只留在手机上，不发给电脑。成功时用响应替换这三类本地任务，并清掉对应的待推送操作；`course` 行和它们的待推送操作保留。失败时本地任务和操作都保留，下次再试。同一字段两边都改过时，以电脑合并后的响应为准。

连电脑的客户端在空闲连接被服务端关掉后会换一条新连接再发一次。健康检查和设备同步都可以安全重放，不会因为这一次重试多出任务。超时不会自动再等一轮。

请求在 token 非空时同时带 `X-Study-Inbox-Agent-Token` 和 `Authorization: Bearer`。响应必须包含 `items`；缺少任务列表时手机不会把本地平台任务清空。

## 本地库

数据库文件是应用私有目录里的 `study_inbox.db`（SQLiteOpenHelper，无 Room）。表：

| 表 | 内容 |
|---|---|
| `tasks` | 与电脑 `FIELDS` 相同的任务列 |
| `ignored` | 任务级忽略（v1 不同步课程级忽略） |
| `deleted` | 任务级彻底删除，同步时不再复活 |
| `meta` | 各平台同步状态、电脑 revision |
| `pending_ops` | 还没成功推到电脑的 status / ignore / unignore / delete |

任务 ID：有 `native_id` 时是 `平台:native_id`；否则对 Python `json.dumps([source, title, course, type])`（`ensure_ascii`，分隔符 `", "`）做 SHA1，取前 12 位十六进制。已确认完成（`status=done` 且有 `confirmed_at`）不会被下一次平台快照改回未完成。已完成且截止已过的作业/通知会清掉，已忽略的保留。考试在结束满 7 天后清掉。学习通和雨课堂标题里的章节测验、练习、测试会丢掉；标题含作业、实验、报告、论文、设计、汇报的保留。

## 五个平台实际抓什么

| 平台 | 登录后读取 | 上限 | 这一版做不到 |
|---|---|---|---|
| 易班优课 | 已加入课群的作业和考试 | 30 个课群，每群最多 40 份作业详情 | 不读课表 |
| 雨课堂 | 课程列表、待办、即将考试 | 12 个班级 | `course` 行只留在手机上，不推给电脑。不是课表功能 |
| 教务 | 当前猜测学期的考试；成绩只用来判断考试是否已考完 | 一个学期：8 月及以后是当年 3，否则是上一年 12 | 成绩和课表不入库、不同步 |
| 中国大学 MOOC | 已学课程里的考试 | 4 页课程、12 门课 | 章节视频和测验进度不在 v1 |
| 学习通 | 课程、作业列表、考试列表 | 12 门课 | 缺 `workEnc` 时再用 WebView 取页面；旧课拿不到 enc 时该课没有作业列表。未在真机上对过页面 |

学习通优先走 HTTP。解析逻辑在 `android/core` 的 `PlatformParsers.kt`，抓取在 `AndroidPlatformFetcher`。没有 Playwright。

## 不在这一版

课表、成绩单、网课进度、学期设置、课程级忽略/删除、手工添加的任务。设置页和平台页会直接说明这些没有同步。打开任务链接用系统浏览器，WebView 里的 cookie 不会带过去。

## 在这台开发机上编译

工具链在主仓库的 `android\.gradle\tools` 下：

```powershell
$env:JAVA_HOME='<repo>\android\.gradle\tools\jdk17'
$env:ANDROID_HOME='<repo>\android\.gradle\tools\sdk'
$env:GRADLE_USER_HOME='<repo>\android\.gradle\home\.gradle'
$env:TEMP=$env:TMP='<repo>\.cache\tmp'   # 需可写
cd <repo>\android
& '<repo>\android\.gradle\tools\gradle-8.9\bin\gradle.bat' --offline "-Dkotlin.compiler.execution.strategy=in-process" :core:test :app:testDebugUnitTest :app:assembleDebug
```

Debug APK 在 `android/app/build/outputs/apk/debug/app-debug.apk`。明文 HTTP 仍由 `network_security_config.xml` 允许，只用于连自己的电脑。

## 本次实际跑过的检查（2026-12-17）

- `:core:test` **43 项** + `:app:testDebugUnitTest` **4 项**全过，`:app:assembleDebug` 成功（APK 最近一次 28,347,413 字节；调试 APK 不入库，本机在 `android/dist/study-inbox-debug.apk`）。
- Windows 上的 Android 15 模拟器（emulator 37.3.10 + `system-images;android-35;google_apis;x86_64`，WHPX）验收通过：安装/启动、收件箱/平台/已忽略/设置四页、本地 SQLite 与冷重启持久化、五平台只读同步（易班 3、雨课堂 34 仅本地 course、教务 4、MOOC 0、学习通 25）、手机↔电脑双向同步（含 PC `done→todo`）、登录页 UI（易班不误报、安全区、视口/文案）均通过。教务 WebView 登录页在模拟器里白屏（宿主 aTrust 不覆盖模拟器网络），已登录态直接抓 API 正常。
- **没有真机验收**，也没有在模拟器里输入真实平台密码（用本机有效 cookie 注入）；模拟器与测试服务已停、cookie 已清空。
- 证据：`<repo-external-tmp>\emu-acceptance\复验-报告.md`（及 `报告.md`、`da3-*`、`20~24-login-*`）；早先构建记录 `<repo-external-tmp>\sync-probe\IMPL-BY.md`。
