# 学习收件箱 · iPhone 原生客户端

iOS 17.0 起。应用在自己的 WKWebView 中登录五个平台，使用桌面 UA，将登录态保存在 WebKit 和本机 Keychain，并将按域筛选的 cookie 桥接到抓取会话。URLSession 只查询平台原有列表、详情及必要的只读 RPC。抓取结果写入手机私有 SQLite。学习通 HTTP 页面缺少作业 enc 时，尝试在隐藏 WKWebView 中读取渲染后的 HTML。

## 使用方法

- 在「平台」登录，再点「同步已登录的平台」。收件箱下拉也可同步。教务需要校园网或零信任；连接失败时保留旧任务。
- 在「设置」填电脑根地址和 Agent Token 可启用设备同步。使用电脑的 LAN 服务入口，例如 `http://192.168.1.8:8789`。HTTP 会明文传输任务和 token。地址留空时仅使用手机库。
- 手机向电脑发送作业、考试、通知以及这些任务的待推送操作，并申领平台抓取归属。以电脑返回的任务状态为准；网络或解析出错时保留本地数据与操作。雨课堂课程留在手机。
- 手机库包含 `tasks`、`ignored`、`deleted`、`meta`、`pending_ops` 五张表，按行存储 JSON 数据并使用 SQLite 事务保存。「清除登录」从 WebKit 和 Keychain 清理平台 cookie，已有任务仍可查看。

## 生成和测试

在装有 Xcode、XcodeGen 和 iOS 模拟器的 Mac 上，从仓库根目录运行：

```sh
(cd ios && xcodegen generate)
open ios/StudyInbox.xcodeproj
xcrun simctl list devices available
xcodebuild test -project ios/StudyInbox.xcodeproj -scheme StudyInbox \
  -destination 'platform=iOS Simulator,name=<可用 iPhone 名称>' CODE_SIGNING_ALLOWED=NO
```

在 Xcode 选 `StudyInbox` scheme 和可用 iPhone 模拟器。XCTest 使用合成数据和临时数据库。macOS CI 在 `work/ios/**` push 或手动触发时生成工程并运行测试。

## 验证状态与限制

- 本机未编译（Windows 无 Xcode）；CI 由主会话触发。未做真机和真实平台联调，未做分发签名。
- 冷启动检查登录态并尝试同步一次，回前台只重读本地库。后台使用 BGAppRefreshTask，提交时设定最早 15 分钟后，系统决定实际调度时间和可用运行时长。后台刷新不保证执行。
- 雨课堂 viewport 通过 WebKit 文档启动脚本调整，实际缩放和登录跳转有待设备验证。学习通的隐藏 WebView 已接入，平台页面渲染及 enc 可用性未验证，仍缺 enc 时跳过该课作业。
- 本版仅处理任务、雨课堂课程和任务级操作。教务成绩用于判断考试完成；课表、成绩明细、网课进度和学期设置不入库。任务链接交给系统打开。
