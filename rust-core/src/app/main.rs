#![cfg_attr(all(windows, not(test)), windows_subsystem = "windows")]

#[cfg(windows)]
mod gateway;
#[cfg(windows)]
mod icon;
#[cfg(windows)]
mod win32;

#[cfg(not(windows))]
fn main() {
    eprintln!("study-inbox-app is currently supported on Windows (WebView2) only.");
    std::process::exit(1);
}

#[cfg(windows)]
fn main() {
    std::process::exit(windows_app::run());
}

#[cfg(windows)]
mod windows_app {
    use std::env;
    use std::fs::{self, OpenOptions};
    use std::io::Write;
    use std::path::{Path, PathBuf};
    use std::process;
    use std::thread;
    use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

    use tao::dpi::LogicalSize;
    use tao::event::{Event, WindowEvent};
    use tao::event_loop::{ControlFlow, EventLoop};
    use tao::platform::windows::WindowExtWindows;
    use tao::window::WindowBuilder;
    use wry::{WebContext, WebViewBuilder, webview_version};

    use crate::gateway::{ServiceError, ServiceHandle, ensure_service};
    use crate::icon::brand_icon;
    use crate::win32::{
        InstanceAcquire, SingleInstance, activate_window, find_window_by_title, show_error_dialog,
    };

    const WINDOW_TITLE: &str = "Study Inbox · 学习事务收件箱";
    const DEFAULT_PORT: u16 = 8789;
    const DEFAULT_WORKER_PORT: u16 = 8790;

    struct Config {
        port: u16,
        worker_port: u16,
        no_dialog: bool,
        devtools: bool,
    }

    fn port_env(name: &str, default: u16) -> Result<u16, String> {
        match env::var(name) {
            Ok(s) if !s.is_empty() => s
                .parse::<u16>()
                .map_err(|_| format!("环境变量 {name} 不是合法端口号: {s}")),
            _ => Ok(default),
        }
    }

    fn parse_args() -> Result<Config, String> {
        let mut port = port_env("STUDY_INBOX_PORT", DEFAULT_PORT)?;
        let mut worker_port = port_env("STUDY_INBOX_WORKER_PORT", DEFAULT_WORKER_PORT)?;
        let mut no_dialog = env::var("STUDY_INBOX_NO_DIALOG").is_ok_and(|v| v == "1");
        let mut devtools = cfg!(debug_assertions);

        let mut args = env::args().skip(1);
        while let Some(arg) = args.next() {
            match arg.as_str() {
                "--port" => {
                    port = args
                        .next()
                        .ok_or("缺少 --port 参数值")?
                        .parse()
                        .map_err(|_| "无效的 --port 端口号")?;
                }
                "--worker-port" => {
                    worker_port = args
                        .next()
                        .ok_or("缺少 --worker-port 参数值")?
                        .parse()
                        .map_err(|_| "无效的 --worker-port 端口号")?;
                }
                "--no-dialog" => no_dialog = true,
                "--devtools" => devtools = true,
                other => return Err(format!("未知参数: {other}")),
            }
        }
        if port == 0 || worker_port == 0 || port == worker_port {
            return Err("端口与后台 worker 端口必须是非零且互不相同的数字".to_string());
        }
        Ok(Config {
            port,
            worker_port,
            no_dialog,
            devtools,
        })
    }

    fn project_root() -> Result<PathBuf, String> {
        let mut bases = Vec::new();
        if let Ok(exe) = env::current_exe() {
            bases.push(exe);
        }
        if let Ok(cwd) = env::current_dir() {
            bases.push(cwd);
        }
        for base in bases {
            for root in base.ancestors() {
                if root.join("web/index.html").is_file() && root.join("server/app.py").is_file() {
                    return Ok(root.to_owned());
                }
            }
        }
        Err("未找到 Study Inbox 项目目录（缺少 web/index.html 或 server/app.py）".to_string())
    }

    fn resolve_tmp(root: &Path) -> PathBuf {
        env::var_os("STUDY_INBOX_TMP")
            .filter(|s| !s.is_empty())
            .map(PathBuf::from)
            .unwrap_or_else(|| root.join(".cache/tmp"))
    }

    fn log_line(tmp: &Path, message: &str) {
        let secs = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .map(|d| d.as_secs())
            .unwrap_or(0);
        let line = format!("[{secs}] [pid={}] {message}\n", process::id());
        let _ = fs::create_dir_all(tmp);
        if let Ok(mut f) = OpenOptions::new()
            .create(true)
            .append(true)
            .open(tmp.join("app.log"))
        {
            let _ = f.write_all(line.as_bytes());
        }
        eprint!("{line}");
    }

    fn report_error(tmp: Option<&Path>, no_dialog: bool, title: &str, body: &str) {
        if let Some(dir) = tmp {
            log_line(dir, &format!("ERROR {title}: {body}"));
        } else {
            eprintln!("ERROR {title}: {body}");
        }
        if !no_dialog {
            show_error_dialog(title, body);
        }
    }

    fn instance_file(tmp: &Path, port: u16) -> PathBuf {
        tmp.join(format!("app-{port}.instance"))
    }

    pub(crate) fn format_instance_info(pid: u32, hwnd: isize) -> String {
        format!("{pid} {hwnd}\n")
    }

    pub(crate) fn parse_instance_info(text: &str) -> Option<(u32, isize)> {
        let mut parts = text.split_whitespace();
        let pid = parts.next()?.parse::<u32>().ok()?;
        let hwnd = parts.next()?.parse::<isize>().ok()?;
        Some((pid, hwnd))
    }

    fn write_instance_info(path: &Path, pid: u32, hwnd: isize) {
        let _ = fs::write(path, format_instance_info(pid, hwnd));
    }

    fn try_focus_existing(tmp: &Path, port: u16) -> bool {
        let file = instance_file(tmp, port);
        let deadline = Instant::now() + Duration::from_secs(2);
        while Instant::now() < deadline {
            if let Ok(content) = fs::read_to_string(&file)
                && let Some((pid, hwnd)) = parse_instance_info(&content)
                && activate_window(pid, hwnd)
            {
                return true;
            }
            if port == DEFAULT_PORT
                && let Some((pid, hwnd)) = find_window_by_title(WINDOW_TITLE)
                && activate_window(pid, hwnd)
            {
                return true;
            }
            thread::sleep(Duration::from_millis(40));
        }
        false
    }

    pub fn run() -> i32 {
        let config = match parse_args() {
            Ok(c) => c,
            Err(e) => {
                report_error(None, false, "Study Inbox · 参数错误", &e);
                return 1;
            }
        };

        let root = match project_root() {
            Ok(r) => r,
            Err(e) => {
                report_error(None, config.no_dialog, "Study Inbox · 启动失败", &e);
                return 1;
            }
        };
        let tmp = resolve_tmp(&root);
        let _ = fs::create_dir_all(&tmp);

        // 1. Single-instance check: focus existing window on hot start.
        let single_instance = match SingleInstance::acquire(config.port) {
            Ok(InstanceAcquire::Primary(guard)) => guard,
            Ok(InstanceAcquire::AlreadyRunning) => {
                let focused = try_focus_existing(&tmp, config.port);
                log_line(
                    &tmp,
                    &format!(
                        "hot-start port={} existing_window_focused={focused}",
                        config.port
                    ),
                );
                return 0;
            }
            Err(e) => {
                log_line(&tmp, &format!("WARN single-instance mutex failed: {e}"));
                // Proceed without single-instance lock only if OS mutex failed unexpectedly.
                return launch_window(&root, &tmp, &config, None);
            }
        };

        launch_window(&root, &tmp, &config, Some(single_instance))
    }

    fn launch_window(
        root: &Path,
        tmp: &Path,
        config: &Config,
        mut single_instance: Option<SingleInstance>,
    ) -> i32 {
        // 2. Verify WebView2 Runtime before launching backend services. Never fall back to browser.
        let runtime_version = match webview_version() {
            Ok(v) => v,
            Err(e) => {
                let msg = format!(
                    "未检测到 Microsoft Edge WebView2 Runtime，无法打开 Study Inbox 桌面窗口。\n\n\
                     请安装 Microsoft Edge WebView2 Runtime 后重试（本应用不会自动回退到系统浏览器）。\n\n\
                     技术信息：{e}"
                );
                report_error(Some(tmp), config.no_dialog, "Study Inbox · 缺少 WebView2 Runtime", &msg);
                return 2;
            }
        };

        // 3. Ensure Study Inbox service on target port (reuse if already running; own if started here).
        let started = Instant::now();
        let service = match ensure_service(root, tmp, config.port, config.worker_port) {
            Ok(svc) => svc,
            Err(ServiceError::PortConflict(reason)) => {
                let msg = format!(
                    "端口 {} 已被其他非 Study Inbox 程序占用，无法启动。\n\n\
                     检测结果：{reason}\n\n\
                     请先关闭占用 127.0.0.1:{} 的程序后重试，或使用 --port 指定其他端口（本应用不会回退到默认浏览器）。",
                    config.port, config.port
                );
                report_error(Some(tmp), config.no_dialog, "Study Inbox · 端口被占用", &msg);
                return 3;
            }
            Err(err) => {
                let msg = format!(
                    "无法启动 Study Inbox 本机服务（端口 {}）。\n\n\
                     详情：{err}\n\n\
                     本应用不会自动回退到系统浏览器，请检查后重试。",
                    config.port
                );
                report_error(Some(tmp), config.no_dialog, "Study Inbox · 服务启动失败", &msg);
                return 4;
            }
        };

        let mode_label = match &service {
            ServiceHandle::Owned(gw) => format!("cold-owned gateway_pid={}", gw.pid),
            ServiceHandle::External { via_gateway } => {
                format!("reuse-external via_gateway={via_gateway}")
            }
        };
        log_line(
            tmp,
            &format!(
                "service-ready port={} worker_port={} mode=({mode_label}) webview2={runtime_version} elapsed_ms={}",
                config.port,
                config.worker_port,
                started.elapsed().as_millis()
            ),
        );

        let mut service_opt = Some(service);
        let event_loop = EventLoop::new();

        let mut builder = WindowBuilder::new()
            .with_title(WINDOW_TITLE)
            .with_inner_size(LogicalSize::new(1200.0, 880.0))
            .with_min_inner_size(LogicalSize::new(760.0, 560.0))
            .with_resizable(true)
            .with_visible(true);
        if let Some(ic) = brand_icon() {
            builder = builder.with_window_icon(Some(ic));
        }

        let window = match builder.build(&event_loop) {
            Ok(w) => w,
            Err(e) => {
                if let Some(mut s) = service_opt.take() {
                    s.shutdown();
                }
                report_error(
                    Some(tmp),
                    config.no_dialog,
                    "Study Inbox · 窗口创建失败",
                    &format!("无法创建桌面窗口：{e}"),
                );
                return 5;
            }
        };

        let inst_path = instance_file(tmp, config.port);
        let hwnd = window.hwnd();
        write_instance_info(&inst_path, process::id(), hwnd);

        let data_dir = env::var_os("STUDY_INBOX_WEBVIEW_DATA")
            .filter(|s| !s.is_empty())
            .map(PathBuf::from)
            .unwrap_or_else(|| root.join(".cache/webview2"));
        let _ = fs::create_dir_all(&data_dir);

        let url = format!("http://127.0.0.1:{}/web/", config.port);
        let mut web_context = WebContext::new(Some(data_dir));
        let webview = match WebViewBuilder::new_with_web_context(&mut web_context)
            .with_url(&url)
            .with_devtools(config.devtools)
            .with_background_color((248, 250, 252, 255))
            .build(&window)
        {
            Ok(wv) => wv,
            Err(e) => {
                let _ = fs::remove_file(&inst_path);
                if let Some(mut s) = service_opt.take() {
                    s.shutdown();
                }
                let msg = format!(
                    "WebView2 初始化失败，无法打开 Study Inbox 界面。\n\n\
                     详情：{e}\n\n\
                     请确认 Microsoft Edge WebView2 Runtime 正常可用（本应用不会回退到默认浏览器）。"
                );
                report_error(Some(tmp), config.no_dialog, "Study Inbox · WebView2 初始化失败", &msg);
                return 5;
            }
        };

        log_line(
            tmp,
            &format!(
                "window-ready hwnd=0x{:x} url={url} total_ms={}",
                hwnd,
                started.elapsed().as_millis()
            ),
        );

        let mut webview_opt = Some(webview);
        let tmp_owned = tmp.to_path_buf();
        let port = config.port;

        event_loop.run(move |event, _, control_flow| {
            *control_flow = ControlFlow::Wait;
            match event {
                Event::WindowEvent {
                    event: WindowEvent::CloseRequested,
                    ..
                } => {
                    window.set_visible(false);
                    // Drop WebView before stopping local gateway so pending SSE/fetches close cleanly.
                    webview_opt.take();
                    let _ = fs::remove_file(&inst_path);
                    if let Some(mut svc) = service_opt.take() {
                        let owned = matches!(svc, ServiceHandle::Owned(_));
                        svc.shutdown();
                        log_line(
                            &tmp_owned,
                            &format!("window-closed port={port} stopped_owned_service={owned}"),
                        );
                    }
                    single_instance.take();
                    *control_flow = ControlFlow::Exit;
                }
                Event::LoopDestroyed => {
                    webview_opt.take();
                    let _ = fs::remove_file(&inst_path);
                    if let Some(mut svc) = service_opt.take() {
                        svc.shutdown();
                    }
                    single_instance.take();
                }
                _ => {}
            }
        });
    }

    #[cfg(test)]
    mod tests {
        use super::*;

        #[test]
        fn instance_info_roundtrip() {
            let text = format_instance_info(12345, 0x0012_3456);
            assert_eq!(parse_instance_info(&text), Some((12345, 0x0012_3456)));
            assert_eq!(parse_instance_info("bad data"), None);
            assert_eq!(parse_instance_info(""), None);
        }
    }
}
