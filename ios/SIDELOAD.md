# 课帆 CourseSail · iOS 侧载指南（iPhone 自用体验）

> **2026-12-18 状态**。iOS 原生 v3 与 12-18 审计修复已合入 main。GitHub Actions run `50274599946`（`work/ios/20261218-final-ci`）编译并通过 45 项 XCTest。用户 12-17 17:44 在 iPhone 侧载 v3 并验证五平台抓取成功，12-18 最终品牌 IPA 待真机复验。最终未签名 IPA 为 `下载目录\CourseSail-final-unsigned.ipa`（1,272,505 字节，SHA256 `787B4D0A715DC4ACC36E66A1B1256F78CE4A4EA85BB683003D9570C77DC20441`）。

## 一、构建与 CI

Windows 本机无 Xcode。GitHub Actions macOS runner 使用 XcodeGen 生成工程，构建未签名设备 App，上传 IPA 并在模拟器跑 XCTest。最终 CI 使用 `work/ios/20261218-final-ci`，主分支的工作流模板是 [ios-build.workflow.yml](ios-build.workflow.yml)。只有新增或修改远程工作流才涉及相应写权限。真机安装需要签名后的设备 IPA。

## 二、拿到 IPA 的两种方式

1. **GitHub Actions（Windows 可下载）**
   - 使用下载目录里的最终 IPA，或在 Actions run `50274599946` 下载 artifact `StudyInbox-unsigned-ipa`，解压得到 `StudyInbox-unsigned.ipa`。
2. **有 Mac**
   ```bash
   brew install xcodegen
   cd ios && xcodegen generate && cd ..
   # 跑测试（可选）
   xcodebuild test -project ios/StudyInbox.xcodeproj -scheme StudyInbox -destination 'platform=iOS Simulator,name=iPhone 16' CODE_SIGNING_ALLOWED=NO
   # 构建未签名设备包（可选）
   xcodebuild -project ios/StudyInbox.xcodeproj -scheme StudyInbox -configuration Release -sdk iphoneos -destination 'generic/platform=iOS' -derivedDataPath ios/build CODE_SIGNING_ALLOWED=NO CODE_SIGNING_REQUIRED=NO CODE_SIGN_IDENTITY="" build
   ```

## 三、Windows + Sideloadly 安装（本机已有 Sideloadly）

本机 Sideloadly：`%LOCALAPPDATA%\Sideloadly\sideloadly.exe`。

1. 电脑上确认有 Apple 手机驱动（iTunes / Apple Devices）；若 Sideloadly 识别不到 iPhone，先安装 Microsoft Store 的「Apple Devices」或 iTunes + Apple Mobile Device Support。
2. USB 连接 iPhone，解锁并在手机上点「信任此电脑」。
3. iPhone 设置 → 隐私与安全性 → 开发者模式 → 打开（iOS 16+；首次安装后可能要重启）。
4. 打开 Sideloadly：
   - 把 `CourseSail-final-unsigned.ipa` 拖进 IPA 框；
   - Apple ID 填自己的 Apple ID（免费账号即可，7 天过期；付费开发者 1 年）；
   - 点 Start，输入 Apple ID 密码 + 双重认证验证码；等待签名/安装完成。
   - 免费 Apple ID 每次签名后 7 天到期需重签；一个免费账号同时最多 3 个自签 App。
5. 手机桌面出现「课帆」图标。首次打开若提示未受信任：设置 → 通用 → VPN 与设备管理 → 开发者 App → 信任自己的 Apple ID。
6. 装好后在 App 设置里填：
   - **设置 → 连接电脑（可选）**中的**电脑地址**（手机预览/电脑 LAN 服务地址，如 `http://192.168.0.100:8792`）+ **同步令牌**（与电脑同一 Wi-Fi/Tailscale 才可用）；
   - **设置 → Agent 模型**中的 **base URL / model / key**（iPhone 自己填，OpenAI 兼容，key 存本机 Keychain）。
   - 五平台登录在 「设置 → 平台」各自 WebView 登录一次（独立登录态，不复用官方 App/电脑 cookie）。

## 四、侧载状态与最终包复验

- 用户已于 12-17 验证 v3 在 iPhone 上侧载及五平台抓取。12-18 最终品牌 IPA 尚待真机复验，CI 已完成编译和 45 项 XCTest。
- App 页面为「学习 / 日程表 / 课程成绩 / Agent / 设置」。「连接电脑」里的「电脑版（备用）」可打开电脑界面。手机需与电脑同网或通过 Tailscale 连接才能使用电脑服务。
- [ ] 用最终 IPA 签名安装，检查图标和五个平台登录、同步。
- [ ] 检查日程表选 PDF、iCloud 文件、大字体、VoiceOver、连接电脑与 Agent 预览确认。
