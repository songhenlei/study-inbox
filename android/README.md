# 学习收件箱 · 安卓原生客户端

这是一个 Kotlin + Jetpack Compose 客户端，直接调用电脑上已经跑起来的学习收件箱 HTTP API。界面里没有 WebView，也不在手机上登录学习通、易班、雨课堂、教务或中国大学 MOOC。平台登录和同步仍由电脑完成，手机负责查看和做已有的写操作。

包名 `org.studyinbox.mobile`，最低 Android 9（API 28）。

## 电脑上先把服务开到局域网

1. 如果 8789 上已经有只监听本机的网关，先运行 `stop.cmd`。这时候再跑 `start.cmd lan` 不会改成对外监听。
2. 运行 `start.cmd lan`（或 `python -m server.launch --lan`）。这是绑定 `0.0.0.0:8789` 的 Python 进程，窗口会打印局域网地址。
3. 防火墙若询问，只允许专用网络。
4. 手机和电脑连同一个 Wi-Fi，或同一个 Tailscale 网络。不要把 8789 暴露到公网。HTTP 没有加密。

演示数据可以用 `start.cmd demo`，地址是 `http://127.0.0.1:8791`。手机访问演示进程时，同样要把它绑到手机能够到达的地址；默认演示只听本机。

## 手机上填写的地址

在应用「设置」里保存服务根地址，不要带 `/web/`：

| 场景 | 地址 |
|---|---|
| 同一 Wi-Fi 上的电脑 | `http://<电脑局域网 IP>:8789`，例如 `http://192.168.1.8:8789` |
| Android 模拟器访问电脑本机 | `http://10.0.2.2:8789` |
| Tailscale | 窗口打印的 `http://100.x.x.x:8789`，或 `https://<名字>.ts.net:8789` |

点「保存并测试」。应用请求 `GET /api/health`，期望正文 `{"ok":true}`。成功后会再读 `GET /api/revision`。地址保存在本机，卸载应用后消失。

连不上时常见原因：电脑服务没开、`start.cmd` 没加 `lan`、手机和电脑不在同一网络、地址写成了手机自己的 `127.0.0.1`。应用里的提示按这几种情况分开写。

## 应用里有什么

- **收件箱**：`GET /api/tasks`。下拉或点刷新重新拉取。可以按状态（全部 / 未完成 / 已完成 / 待确认 / 7 天内）、分类（作业 / 考试 / 通知 / 课程）和平台筛选。默认「未完成」，并隐藏已过截止的作业和通知；考试到期后仍按后端规则保留。
- **详情**：标记完成或标回未完成走 `PATCH /api/tasks/{id}`，正文 `{"status":"done"}` 或 `{"status":"todo"}`。忽略走 `POST /api/ignore`，正文 `{"task_id":"..."}`。彻底删除走 `POST /api/delete`。有 http(s) 链接时用系统浏览器打开，不内嵌网页。
- **已忽略**：`GET /api/ignore`。恢复单条走 `DELETE /api/ignore?task_id=`，恢复整门课走 `DELETE /api/ignore?source=&course=`。
- **平台与同步**：`GET /api/adapters` 看登录和同步状态。同步走 `POST /api/sync/{platform}`，只同步电脑上已经登录的平台。概览数字来自 `GET /api/grades`、`GET /api/online-courses`、`GET /api/timetable`，读不到就显示「—」，不当成 0。

手机请求不带 `Origin`。这样局域网模式下的写操作不会被服务当成外部网页拒绝。登录接口没有接到手机上，因为登录会在电脑上打开浏览器。

明文 HTTP 由 `app/src/main/res/xml/network_security_config.xml` 允许，方便连接局域网地址。只在可信网络使用。

## 在这台开发机上编译

需要 JDK 17 或更高（本仓库用 JDK 21 跑过 Gradle）、Android SDK Platform 35 和 Build-Tools 35.0.0。

```bash
export ANDROID_HOME="$HOME/android-sdk"   # 改成你的 SDK 路径
export JAVA_HOME="/usr/lib/jvm/java-21-openjdk-amd64"
cd android
./gradlew :core:test :app:assembleDebug
```

Windows 可以用 `gradlew.bat`。Android Studio 打开 `android/` 目录，Gradle JDK 选 17 或以上，同步后运行 `app`。

Debug APK 在 `android/app/build/outputs/apk/debug/app-debug.apk`。用 USB 安装：

```bash
adb install -r app/build/outputs/apk/debug/app-debug.apk
```

签名是本机 debug 密钥。换电脑重新打包后，如果签名不同，需要先卸载手机上的旧包。

## 本次实际跑过的检查

2026-12-17 在 Linux 上：

- `./gradlew :core:test`：27 项通过，0 失败。覆盖地址规范化、任务 JSON、适配器 / 忽略 / 同步结果解析、请求路径和正文、筛选、ViewModel 的加载、标记完成、忽略、恢复和同步。
- `./gradlew :app:testDebugUnitTest`：应用模块没有额外的仪器测试，任务本身成功。
- `./gradlew :app:assembleDebug`：打出 debug APK，大约 57 MB。Compose 的 debug 包没有裁剪，比原来大约 29 KB 的 WebView 壳大很多。`aapt dump badging` 看到包名 `org.studyinbox.mobile`、`versionName=0.2.0`、`minSdk=28`、`targetSdk=35`、`usesCleartextTraffic`、`networkSecurityConfig`、入口 `MainActivity`。权限是 `INTERNET`，另外还有 AndroidX 自己的内部权限。

没有连接真机或模拟器，没有对真实账号或局域网服务做点击验收。安装、连上 `start.cmd lan`、下拉刷新、同步和忽略后的界面，需要在 Android Studio 或手机上再看一遍。
