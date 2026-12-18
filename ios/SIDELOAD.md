# 课帆 CourseSail · iOS 侧载指南（iPhone 自用体验）

> 当前状态（2026-12-17）：iOS 原生代码已合 main（v1 + v2），但**还没有编译过**。需要在 GitHub Actions（macOS runner）编译出**未签名 IPA**，再用 Windows 上的 Sideloadly 用自己的 Apple ID 签名安装。不能用模拟器包给真机装。

## 一、为什么还不能直接装

- 本机是 Windows，没有 Xcode；不能本地编译 iOS。
- 仓库的 GitHub PAT **只有 `repo` scope，缺 `workflow` scope**；推送 `.github/workflows/ios-build.yml` 会被 GitHub 拒绝（"refusing to allow a Personal Access Token to create or update workflow"）。
- 因此 workflow 文件放在 `ios/ios-build.workflow.yml`（main 里）；等 PAT 加上 `workflow` 权限（GitHub → Settings → Developer settings → Personal access tokens → 编辑该 token → 勾选 `workflow`；或用新的 classic token 勾 `repo` + `workflow`），或换一台 Mac。
- 本地已准备好分支 `work/ios/20261217-ci`：它把 workflow 放到 `.github/workflows/ios-build.yml`，push 后触发 `work/ios/**` 分支的 macOS job：XcodeGen 生成工程 → 构建未签名设备 App → 打包 `StudyInbox-unsigned.ipa` 作为 artifact → 在可用 iPhone 模拟器上跑 17 项 XCTest。
- **本地 `ios/ios-build.workflow.yml` 同步了这套流程**；若在 Mac 上直接编，见下。

## 二、拿到 IPA 的两种方式

1. **GitHub Actions（推荐，Windows 上就能做）**
   - PAT 加 `workflow` scope 后，由主会话/本机执行 `git push origin work/ios/20261217-ci`；
   - 打开 GitHub → Actions → 最近的 `iOS` run；下载 artifact `StudyInbox-unsigned-ipa`（解压得到 `StudyInbox-unsigned.ipa`）；
   - 或本地用 `<仓库外临时目录>\ios_ci.py`（已改好分支）轮询/下载。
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

1. 电脑上确认有 Apple 手机驱动（iTunes / Apple Devices）；若 Sideloadly 识别不到 iPhone，先安装 Microsoft Store 的「Apple Devices」或 iTunes + Apple Mobile Device Support（本机目前未检出 Apple 驱动目录，第一次可能需要装）。
2. USB 连接 iPhone，解锁并在手机上点「信任此电脑」。
3. iPhone 设置 → 隐私与安全性 → 开发者模式 → 打开（iOS 16+；首次安装后可能要重启）。
4. 打开 Sideloadly：
   - 把 `StudyInbox-unsigned.ipa` 拖进 IPA 框；
   - Apple ID 填自己的 Apple ID（免费账号即可，7 天过期；付费开发者 1 年）；
   - 点 Start，输入 Apple ID 密码 + 双重认证验证码；等待签名/安装完成。
   - 免费 Apple ID 每次签名后 7 天到期需重签；一个免费账号同时最多 3 个自签 App。
5. 手机桌面出现「课帆」图标。首次打开若提示未受信任：设置 → 通用 → VPN 与设备管理 → 开发者 App → 信任自己的 Apple ID。
6. 装好后在 App 设置里填：
   - **电脑根地址**（手机预览/电脑 LAN 服务地址，如 `http://192.168.0.100:8792`）+ **Agent Token**（与电脑同一 Wi-Fi/Tailscale 才可用）；
   - 内置 Agent 的 **base URL / model / key**（iPhone 自己填，OpenAI 兼容，key 存本机 Keychain）。
   - 五平台登录在 App 的「平台」页各自 WebView 登录一次（独立登录态，不复用官方 App/电脑 cookie）。

## 四、已知未验证 / 风险

- iOS 代码**尚未编译**，第一次 CI 可能报编译错误，需要按日志修；17 项 XCTest 也还没跑过。
- 免费 Apple ID 侧载 7 天过期；iOS 版本太新时 Sideloadly 需要最新版和 Apple 驱动。
- 未在真机验收过：五平台登录、抓取、电脑 overview、内置 Agent 都可能还有运行时问题；有问题按日志修。
- 群晖/防火墙无需；手机与电脑同网或 Tailscale 才可连电脑；不连电脑时仍可看本地任务/内置 Agent 本地任务功能。

## 五、检查清单（用户回来时按这个走）

- [ ] PAT 加好 `workflow` scope（或给 Mac）
- [ ] push `work/ios/20261217-ci`，看 Actions 结果；修编译错直到通过
- [ ] 下载 `StudyInbox-unsigned-ipa` artifact
- [ ] Sideloadly + Apple ID 签名安装；信任开发者、开开发者模式
- [ ] 打开 App：看收件箱/更多（日程表/成绩/网课/电脑端/内置 Agent/设置）；登录至少一个平台，同步任务
- [ ] 回报实际现象，有 bug 按日志修
