# 课帆 CourseSail · Android 图标验收

2026-12-18 在 HD 品牌工作树中离线构建。应用名为「课帆」，包名仍为 `org.studyinbox.mobile`。设置页底部显示图标和中英文名，文件桥保留原文件名与协议。

- [矢量源与导出](../brand/README.md)生成五档 mipmap 和透明前景。自适应图标在 108 dp 画布中居中缩放，前景轮廓同时用于系统主题图标。
- JDK 17、Gradle 8.9、SDK 35，运行 `gradle --offline :core:test :app:testDebugUnitTest :app:assembleDebug`。core 66 项、app 4 项通过，没有跳过项。HD2 合入 `3e80d6d` 后以 `--rerun-tasks` 复跑，结果及 APK SHA-256 相同。
- `aapt2 dump badging` 读到「课帆」和原包名，`dump xmltree` 确认 APK 包含背景、前景、单色三层声明。`apksigner verify` 验签通过。
- 本次 `android/app/build/outputs/apk/debug/app-debug.apk` 为 28,823,154 字节，SHA-256 为 `0FA5A09B94C81772FDE4481650F09943AB81CA6489726FDBB5E6FA9DC59EDF26`。调试签名由本工作树生成，覆盖旧安装需要相同签名。APK 和签名文件不入库。
- 未跑真机和模拟器，未验证各厂商桌面裁切效果。
