# 浙江理工大学校园站网络可达性说明（原「免 VPN 公网直连」调研，已纠偏）

更新日期：2026-12-16  
模块：[adapters/zstu_net.py](../../adapters/zstu_net.py) ｜ 单测：[tests/test_zstu_net.py](../../tests/test_zstu_net.py)

> **重要纠偏（2026-12-16 实测，先前「教务系统免 VPN 公网直连」结论已作废）**
>
> - **现状**：2026-12-16 11:0x 实测表明，`jwglxt.zstu.edu.cn` 的公网入口 `115.236.14.218` 返回 **HTTP 483（本资源仅限内网访问）**，无法绕过校园内网限制。
> - **真实可达路径**：目前教务同步能工作，是因为本机处于校园网或已开启 **aTrust 零信任 VPN**（系统 DNS 将 `jwglxt.zstu.edu.cn` 解析为校内私有 IP 如 `10.11.247.52`，走内网直通）。
> - **明确承诺边界**：**不能保证在校外/无 VPN 环境下稳定绕过内网访问教务系统**；当检测到 HTTP 483 或连接超时时，`adapters/jw.py` 会明确报 `NEEDS_VPN`，服务端返回 HTTP 503 提示「需要连接校园网或开启零信任（aTrust）后重试」，不再误报登录失效。
> - 以下 2026-12-15 调研记录仅作为历史技术背景保留；`www.zstu.edu.cn` / `jwc.zstu.edu.cn` / `s.zstu.edu.cn` 等公开站点公网 IP 仍可作为参考，但教务系统以**校园网 / aTrust 内网**为前提。

## 1. 原理

本机运行 aTrust 零信任 VPN 时，VPN 客户端会接管本地 DNS（split-DNS），把部分 `*.zstu.edu.cn` 域名解析为校内私有网段（如 `10.12.4.100`）：

- 走系统 DNS 的 `requests` / 普通客户端连向 `10.x`，但未进隧道或受代理干扰而超时；
- 实际上，浙理工多数核心站点已暴露在公网 IP（`115.236.14.x`），到该网段的路由直接走本机物理网卡，不经过 aTrust 隧道；
- **解决方式**：使用阿里云公共 DoH（`https://dns.alidns.com/resolve?name=<host>&type=A`）解析真实公网 A 记录，严格过滤私有/保留网段（`10./172.16-31./192.168./127./169.254.` 等），并在连接层固定公网 IP（同时保留原域名作为 HTTP `Host` 头与 HTTPS TLS SNI / 证书校验主机名），且关闭系统代理继承（`session.trust_env = False`）。

## 2. 内置公网 IP 表与 DoH 刷新

模块内置 `ZSTU_HOSTS` 作为离线回退表，同时支持通过 `resolve_public(host)` / `resolve_hosts(refresh=True)` 动态查询 alidns DoH 刷新：

| 域名 | 公网 IP | 说明 |
| --- | --- | --- |
| `www.zstu.edu.cn` | `115.236.14.218` | 学校主站 |
| `jwc.zstu.edu.cn` | `115.236.14.218` | 教务处官网 |
| `s.zstu.edu.cn` | `115.236.14.218` | 校内门户（含免登录校历/公告 API） |
| `jwglxt.zstu.edu.cn` | `115.236.14.218` | 正方教务系统（入口在 `/jwglxt/` 下） |
| `sso.zstu.edu.cn` | `115.236.14.218` | 统一身份认证平台 |
| `tygl.zstu.edu.cn` | `115.236.14.204` | 体育工作系统（HTTP 302 跳 CAS） |
| `webvpn.zstu.edu.cn` | `115.236.14.171` | WebVPN 入口 |
| `sslvpn.zstu.edu.cn` | `115.236.14.200` | SSLVPN / aTrust 门户 |
| `jxgl.zstu.edu.cn` | `115.236.14.200` | 教学管理入口（与 sslvpn 同 IP） |

另外实测以下站点也可经 `resolve_public()` 动态解析到 `115.236.14.218` 并直连：`one.zstu.edu.cn`、`lib.zstu.edu.cn`、`jsjxy.zstu.edu.cn`。

## 3. 使用方法

### 3.1 Python `requests` 直连（保留完整 TLS SNI 与证书校验）

```python
from adapters.zstu_net import make_session, requests_get

# 单次 GET（自动关闭代理、连接层固定公网 IP、verify=True）
resp = requests_get("https://jwc.zstu.edu.cn/xsgg.htm")

# 复用 Session（适合跨站点跳转，例如 tygl -> sso）
with make_session(refresh=False) as sess:
    r = sess.get("https://s.zstu.edu.cn/portal-api/homepage/schoolCalendar/get", timeout=15)
```

实现机制：`PinnedHostAdapter` 继承 `requests.adapters.HTTPAdapter`，在 `urllib3` 的 `HTTPConnection._new_conn()` 层将 TCP 建连地址替换为公网 IP，而 `self.host` 保持原域名不变，因此 HTTP `Host` 头、HTTPS TLS SNI（`server_hostname`）和证书主机名校验全部原生保持完整，无需关闭 `verify`。

### 3.2 Playwright / Chromium 启动参数

```python
from playwright.sync_api import sync_playwright
from adapters.zstu_net import playwright_host_rules

with sync_playwright() as p:
    browser = p.chromium.launch(
        channel="msedge",
        headless=True,
        args=[playwright_host_rules()],
    )
```

命令行查看生成结果：

```powershell
python adapters/zstu_net.py --playwright-rules
```

输出示例：

```text
--host-resolver-rules=MAP www.zstu.edu.cn 115.236.14.218, MAP jwc.zstu.edu.cn 115.236.14.218, MAP s.zstu.edu.cn 115.236.14.218, MAP jwglxt.zstu.edu.cn 115.236.14.218, MAP sso.zstu.edu.cn 115.236.14.218, MAP tygl.zstu.edu.cn 115.236.14.204, MAP webvpn.zstu.edu.cn 115.236.14.171, MAP sslvpn.zstu.edu.cn 115.236.14.200, MAP jxgl.zstu.edu.cn 115.236.14.200
```

### 3.3 系统 `hosts` 片段（手动或管理员脚本使用）

```powershell
python adapters/zstu_net.py --hosts-block
```

可将输出的 `IP host` 行追加到 `C:\Windows\System32\drivers\etc\hosts`。

### 3.4 `curl --resolve` 手动验证

```bash
curl -sS --noproxy '*' --resolve jwc.zstu.edu.cn:443:115.236.14.218 https://jwc.zstu.edu.cn/xsgg.htm
```

## 4. 实测验证结果（2026-12-15）

下表是 **483 收紧之前** 的记录。其中 `jwglxt.zstu.edu.cn` 后来返回 HTTP 483，**不能**把这一行的「通」当成现在还能免 VPN 进教务。公开站（主站、教务处官网、门户）没有在这次文档刷新里重测。

执行 `python adapters/zstu_net.py --check`（不走代理、不走系统 DNS、完整 HTTPS 校验）：

| Host | 解析公网 IP | 请求路径 | 状态码 | Title / 重定向 | 结论 |
| --- | --- | --- | --- | --- | --- |
| `www.zstu.edu.cn` | `115.236.14.218` | `/` | `200` | `浙江理工大学` | 通 |
| `jwc.zstu.edu.cn` | `115.236.14.218` | `/` | `200` | `浙江理工大学教务处`（`/xsgg.htm`：`学生公告-浙江理工大学教务处`） | 通 |
| `s.zstu.edu.cn` | `115.236.14.218` | `/` | `200` | `浙江理工大学` | 通 |
| `jwglxt.zstu.edu.cn` | `115.236.14.218` | `/jwglxt/xtgl/login_slogin.html` | `200` | `教学管理信息服务平台`（`/jwglxt/` 返回 `302` 到此页） | 通 |
| `sso.zstu.edu.cn` | `115.236.14.218` | `/` | `302` | `-> https://sso.zstu.edu.cn/login` \| `统一身份认证平台` | 通 |
| `tygl.zstu.edu.cn` | `115.236.14.204` | `/` | `302` | `-> https://sso.zstu.edu.cn/login?service=http%3A%2F%2Ftygl.zstu.edu.cn%2F` \| `CAS Authentication wanted!` | 通 |

扩展检测结果：

| Host | 公网 DoH IP | 实测结果 |
| --- | --- | --- |
| `webvpn.zstu.edu.cn` | `115.236.14.171` | `302 -> /users/sign_in`（`统一身份认证平台`） |
| `sslvpn.zstu.edu.cn` | `115.236.14.200` | `200`（前端壳页，~7.4 KB，无静态 `<title>`） |
| `jxgl.zstu.edu.cn` | `115.236.14.200` | `200`（同 `115.236.14.200` 前端壳页，~7.4 KB，无静态 `<title>`） |
| `one.zstu.edu.cn` | `115.236.14.218` | `302 -> https://one.zstu.edu.cn/zjlg_portal` |
| `lib.zstu.edu.cn` | `115.236.14.218` | `200`（`浙江理工大学图书馆`） |
| `jsjxy.zstu.edu.cn` | `115.236.14.218` | `200`（`计算机科学与技术学院（人工智能学院）`） |

### 反例与边界情况

1. **`jwglxt.zstu.edu.cn` 根路径 `/` 返回 Tomcat `404`**：并非公网不通，而是正方应用部署在 `/jwglxt/` 上下文下（访问 `/jwglxt/` 会 `302` 到 `/jwglxt/xtgl/login_slogin.html`，返回 `200 教学管理信息服务平台`）。
2. **`jwxt.zstu.edu.cn`**：公网 DoH 无 A 记录（返回 `None`），不是有效公网教务入口（真实入口是 `jwglxt.zstu.edu.cn`）。
3. **`vpn.zstu.edu.cn`**：公网 DoH 解析到 `220.189.211.178`，但 HTTPS 443 连接/读取超时（旧 VPN 入口不可达）。
4. **`sslvpn.zstu.edu.cn` / `jxgl.zstu.edu.cn`**：虽返回 `200`，但页面为无静态 `<title>` 的前端 SPA 壳页（aTrust 门户入口），不等同于具体业务接口。

## 5. 限制与风险（2026-12-16 实测确认）

- **教务系统已收紧为仅限内网（HTTP 483）**：2026-12-15 曾短暂观察到 `115.236.14.218` 可达，但 2026-12-15 晚与 2026-12-16 11:0x 连续实测均确认 `jwglxt.zstu.edu.cn` 公网 IP 返回 **HTTP 483「仅限内网访问」**。因此「免 VPN 直连教务」方案已作废，实际同步必须依赖校园网或开启 aTrust 零信任 VPN（系统 DNS 解析为 `10.x`，如 `10.11.247.52`）。
- **HTTPS 证书与 SNI 要求**：不能简单把 URL 改成 `https://115.236.14.218/...`（会触发 SNI 不匹配与证书校验失败），必须像 `PinnedHostAdapter`、`curl --resolve` 或 Chromium `--host-resolver-rules` 那样在连接层固定 IP，同时保持原始域名。
- **公网 IP 变更**：学校若调整公网出口/反代 IP，内置 `ZSTU_HOSTS` 会过期；调用方应周期性使用 `refresh=True` 通过 alidns DoH 刷新。
- **零信任软件本身干扰**：部分零信任客户端除了改 DNS 外，也可能拦截系统级代理变量或注入本机路由；使用 `make_session()` 时已设置 `trust_env = False` 避开代理变量，但若本机全局路由被强行劫持到隧道，则不在应用层可控范围内。
