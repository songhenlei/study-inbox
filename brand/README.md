# 课帆 CourseSail

**五个平台，一张学习清单。** 「课」点出学生每天面对的事，「帆」指向下一步。英文 Course 同时指课程和航向。手机桌面用「课帆」，网页、电脑窗口和快捷方式用「课帆 CourseSail」。

![课帆在浅色和深色背景上的图标，含实际尺寸的 64、48、32 和 16 像素图](preview.png)

## 图形

[矢量原稿](coursesail.svg) 只有三块前景。两页书一高一低，翻起时形成双帆。下方的折角同时是书脊和船底。两道蓝色留白将三块分开，缩小后仍保留完整轮廓。图形不依赖字体或外部素材。

底色从 `#17ADFF` 经网页主蓝 `#007AFF` 过渡到 `#1647D9`。白色主帆与浅青色副帆落在同一条折线上。预览使用网页背景 `#F2F2F7` 和深墨 `#1C1C1E`。

| 用途 | 文件和尺寸（像素） |
|---|---|
| 透明圆角 PNG | [16](../web/icons/coursesail-16.png) · [32](../web/icons/coursesail-32.png) · [48](../web/icons/coursesail-48.png) · [64](../web/icons/coursesail-64.png) · [128](../web/icons/coursesail-128.png) · [180](../web/icons/coursesail-180.png) · [192](../web/icons/coursesail-192.png) · [256](../web/icons/coursesail-256.png) · [512](../web/icons/coursesail-512.png) · [1024](../web/icons/coursesail-1024.png) |
| Windows 和网页 | [ICO](../web/icons/coursesail.ico) 内含 16、20、24、32、40、48、64、96、128、256 十帧 |
| Apple | [触控图标](../web/icons/apple-touch-icon.png) 180 和 [iOS AppIcon](../ios/StudyInbox/Assets.xcassets/AppIcon.appiconset/AppIcon.png) 1024 为不透明方图，圆角由系统裁切 |
| Android | [启动器资源](../android/app/src/main/res/)含 48、72、96、144、192 五档，另有自适应图标，彩色和主题图标共用 432 前景的轮廓 |

## 重新导出

在仓库根目录运行 `node brand/export.cjs`。脚本通过项目虚拟环境中的 Playwright 调用本机 Edge。虚拟环境在其他位置时，用环境变量 `PLAYWRIGHT_PACKAGE` 指向其中的 `Lib/site-packages/playwright/driver/package`。脚本只在开发时使用，安装包已带图标。

保留 SVG 的 `tile` 底板和 `sails` 图形组。调整渐变色时同步更新 Android 的 `drawable/ic_launcher_background.xml`。修改后检查预览中的两档小图和双帆之间的留白。

Windows 用 `cargo build --offline --locked --release --manifest-path rust-core/Cargo.toml` 重建两个 EXE，再将发布版同步到 `rust-core/bin/`。MSVC 构建会查找 Windows SDK 的 `rc.exe`，也可用环境变量 `RC` 指定路径。Android 和 iOS 从各自资源目录构建。
