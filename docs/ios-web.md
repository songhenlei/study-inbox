# iOS 网页端（Safari / 添加到主屏幕）

> 2026-12-17 新建，**计划文档，尚未真机验收**。目标不是做 iOS 原生 App，而是让 iPhone 用 Safari 打开现有 `web/` 页面，体验接近 App。
> 并行分工见 [并行工作.md](并行工作.md)；进度记在 [进展.md](进展.md) 的 iOS 小节。

## 目标

- iPhone Safari 通过 HTTPS（Tailscale）或同一 Wi-Fi 打开课帆 CourseSail 网页。
- 页面：作业 / 考试 / 网课 / 日程表 / 成绩 / 已忽略 / 设置。
- 手机端允许的本地操作可用：忽略/恢复/彻底删除、手动导入、日程表编辑里的复制/添加；平台登录与带电脑 cookie 的平台页仍只在电脑端。
- 能「添加到主屏幕」，打开后是全屏网页（standalone），不是普通浏览器标签的缩小版。
- 只读边界在手机上保持不变：不登录平台、不提交作业、不自动开考。

## 现状（仓库已有，标注是否真机验过）

| 项 | 现状 | 证据/说明 |
|---|---|---|
| 访问方式 | `start.cmd lan` / `python -m server.launch --lan` 绑 `0.0.0.0:8789`，打印局域网和 Tailscale 地址 | ✅ 文档与测试有；**未真机 iPhone 验收** |
| Host / Origin | LAN 模式放行私网 IPv4 和 `*.ts.net`，持续拒绝公网来源 | 代码在 `server/app.py`；测试 `tests/test_lan_mode.py` |
| 响应式布局 | 375/390 宽有移动布局、底部 tab、`viewport-fit=cover`、底部 `env(safe-area-inset-bottom)` | `web/index.html`、`web/style.css`；390×844 headless 验证过作业页/日程表/编辑模式 |
| 远程查看模式 | 手机打开时 `isRemoteViewer=true`：隐藏平台登录/带 cookie 打开，停止自动同步轮询；外链是普通 `<a target="_blank">` | `web/app.js` |
| PWA | 2026-12-18 已配置课帆 manifest、apple-touch-icon、theme-color 和 standalone | 仍待真机验收 |
| Rust 网关 | 网关只接受 `127.0.0.1`/`localhost` 的 Host；`tailscale serve` 直接指到 8789 网关会 400 | 手机预览目前走 Python LAN 实例（例如 8792），不是网关 |
| 真机 | 未在真实 iPhone Safari 上验收 | 需要用户手机 + Tailscale 在线 |

开发预览配方（只用于开发，不是交付入口）：

```powershell
# 另一个终端，不要占 8789
.\.venv\Scripts\python.exe -m server.launch --lan --port 8792
# 另一终端（tailnet 内可访问）
tailscale serve --bg --https=8443 http://127.0.0.1:8792
# 手机 Safari 打开 https://<机器名>.<tailnet>.ts.net:8443/web/
```

## 待办（按优先级）

### P0 · 先真机跑一遍

1. iPhone Safari 打开 HTTPS 地址：首屏时间、白屏、刷新、断网/恢复。
2. 底部 tab 是否被 Home indicator 遮挡；横竖屏；刘海/安全区；底栏固定位置。
3. 日程表：切周/回到本周/编辑模式/复制/添加课程；拖拽和拉伸在手机端本来就不可用，提示是否清楚。
4. 作业/考试：筛选、显示已完成/已考完、忽略/恢复、彻底删除确认框。
5. 导出 `.ics` 在 iOS Safari 的下载行为（文件 App / 日历），手动导入 PDF 从「文件」选择。
6. 输入框聚焦是否触发 Safari 自动放大（字号 <16px 会放大）、键盘是否遮住输入框。
7. 关闭电脑侧服务/切后台再回来，页面缓存和错误提示是否符合预期。

### P0 · PWA 外观复验

- `web/manifest.webmanifest`：`display: standalone`、`start_url`、`display`、主题/背景色、192/512 图标。
- `apple-touch-icon`、`apple-mobile-web-app-capable`、`apple-mobile-web-app-status-bar-style`、`theme-color`。
- 图标资源放 `web/`，随仓库一起；不要用外部 CDN。
- iOS 对 `manifest` 支持不完整，`apple-*` 系列 meta 要同时给。

### P1 · 体验与兼容

- 输入控件统一 ≥16px 字号（防聚焦放大）；`inputmode`/`enterkeyhint` 合理设置。
- 底部导航 `padding-bottom: env(safe-area-inset-bottom)` 真机核对；`100dvh` 替代 `100vh` 的滚动问题（如存在）。
- iOS 下载 `.ics` 的 Content-Disposition/文件名中文兼容；必要时提供「复制链接」。
- `start.cmd lan` 的防火墙提示文案和端口占用提示确认；`lan` 与 `start.cmd` 互斥。
- 远程模式下的写操作安全：确认同源、Origin、Host 校验在 `https://*.ts.net:<port>` 下都通过。

### P2 · 以后再说（不在本轮）

- Service Worker / 离线缓存（本机服务场景收益有限，容易和版本缓存打架）。
- 给 Rust 网关加 LAN Host 支持，让 `tailscale serve` 能直接指 8789（涉及网关 Host 校验与安全测试）。
- 二维码/一键配对页（手机扫码直接打开地址）。
- iOS 原生壳（不做；网页优先）。

## 验收口径

- 真机 iPhone Safari + 至少一台电脑，记录 iOS 版本、网络环境（同一 Wi-Fi / Tailscale）、服务启动方式。
- 每条改动写清「跑了什么命令 / 在真机看到了什么」；没跑的就写未跑。
- 改 `web/` 时同步升 `web/index.html` 的四项 `?v=` 版本号，避免用户拿到旧缓存。
- 不把真机截图里含课程、学号、姓名等个人信息的内容提交进仓库。
