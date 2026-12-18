#![cfg_attr(all(windows, not(test)), windows_subsystem = "windows")]

#[cfg(test)]
mod adapter_state;
mod assistant;
mod courses;
mod db_backup;
mod events;
mod import_export;
mod local_write;
mod local_provider;
mod mooc_parse;
mod pdf_import;
mod schema;
mod proxy;
mod portals;
mod store;
mod timetable;
mod task_batch;
mod worker;
mod yiban_parse;

use std::io::{self, Cursor, Read};
use std::net::{Ipv4Addr, TcpListener};
use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex};
use std::thread;
use std::{env, fs};

use percent_encoding::percent_decode_str;
use tiny_http::{Header, Method, Request, Response, Server};

use store::Store;
use worker::Worker;

type Result<T> = std::result::Result<T, Box<dyn std::error::Error + Send + Sync>>;
type Reply = Response<Cursor<Vec<u8>>>;

const ORIGINS: [&str; 4] = [
    "http://127.0.0.1:8788",
    "http://localhost:8788",
    "http://127.0.0.1:8789",
    "http://localhost:8789",
];

struct Gateway {
    web: PathBuf,
    db: PathBuf,
    store: Mutex<Option<Store>>,
    worker: Option<Worker>,
    assistant: assistant::Assistant,
    native: bool,
    demo: bool,
    events: Arc<events::Events>,
}

fn port_env(name: &str, default: u16) -> Result<u16> {
    Ok(match env::var(name) {
        Ok(s) if !s.is_empty() => s.parse()?,
        _ => default,
    })
}

fn project_root() -> Result<PathBuf> {
    // A release archive is relocatable, including paths with spaces or CJK text.
    for base in [env::current_exe()?, env::current_dir()?] {
        for root in base.ancestors() {
            if root.join("web/index.html").is_file() {
                return Ok(root.to_owned());
            }
        }
    }
    Err("cannot locate web/index.html".into())
}

fn open_browser(port: u16) {
    let url = format!("http://127.0.0.1:{port}/web/");
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        // ShellExecute through cmd `start`: avoids spawning a second explorer.exe
        // (which fails with 0xC0000142 when launched from a hidden launcher, and
        // avoids the elevated-Edge prompt caused by launching msedge directly).
        if std::process::Command::new("cmd.exe")
            .args(["/c", "start", "", &url])
            .creation_flags(worker::CREATE_NO_WINDOW)
            .spawn()
            .is_ok()
        {
            return;
        }
    }
    eprintln!("Open {url}");
}

fn db_path(root: &Path) -> Result<(PathBuf, bool)> {
    match env::var_os("STUDY_INBOX_DB").filter(|s| !s.is_empty()) {
        Some(path) => Ok((std::path::absolute(path)?, true)),
        None => Ok((root.join("server/tasks.sqlite3"), false)),
    }
}

fn main() -> Result<()> {
    if env::args_os().nth(1).as_deref() == Some(std::ffi::OsStr::new("--parse-timetable-pdf")) {
        return pdf_import::run_pdf_worker();
    }
    if env::args_os().nth(1).as_deref() == Some(std::ffi::OsStr::new("--parse-assistant-pdf")) {
        return pdf_import::run_assistant_pdf_worker();
    }
    if env::args_os().nth(1).as_deref() == Some(std::ffi::OsStr::new("--prepare-provider")) {
        return local_provider::run(env::args_os().skip(2));
    }
    let mut raw = env::args_os().skip(1);
    if raw.next().as_deref() == Some(std::ffi::OsStr::new("--backup-db")) {
        let output = raw.next().filter(|name| !name.is_empty()).ok_or("用法：--backup-db 备份文件")?;
        if raw.next().is_some() {
            return Err("备份命令不接受其他启动参数".into());
        }
        let (source, _) = db_path(&project_root()?)?;
        db_backup::export(&source, Path::new(&output))?;
        return Ok(());
    }
    let mut args = env::args().skip(1);
    let mut port_flag = None;
    let (mut native, mut demo) = (false, false);
    let mut upstream = port_env("STUDY_INBOX_WORKER_PORT", 8790)?;
    let (mut browser, mut spawn, mut readonly, mut pipe, mut exit_on_eof) =
        (false, true, false, false, false);
    while let Some(arg) = args.next() {
        match arg.as_str() {
            "--port" => port_flag = Some(args.next().ok_or("missing port")?.parse()?),
            "--native" => native = true,
            "--demo" => { native = true; demo = true; },
            "--worker-port" => upstream = args.next().ok_or("missing worker port")?.parse()?,
            "--open-browser" => browser = true,
            "--no-spawn" => spawn = false,
            "--worker-pipe" => pipe = true,
            "--read-only" => readonly = true,
            "--exit-on-stdin-eof" => exit_on_eof = true,
            _ => return Err(format!("unknown argument: {arg}").into()),
        }
    }
    let port = port_flag.unwrap_or(if demo { 8791 } else { port_env("STUDY_INBOX_PORT", 8789)? });
    if native && (pipe || !spawn || readonly) {
        return Err("native mode cannot be combined with worker/read-only flags".into());
    }
    if port == 0 || (!native && !readonly && (upstream == 0 || port == upstream)) {
        return Err("expected distinct non-zero ports".into());
    }
    let root = project_root()?;
    let web = root.join("web").canonicalize()?;
    let (mut db, db_override) = db_path(&root)?;
    let listener = match TcpListener::bind((Ipv4Addr::LOCALHOST, port)) {
        Ok(l) => l,
        Err(e) if e.kind() == io::ErrorKind::AddrInUse
            && if native { browser && proxy::is_native(port, demo) } else { proxy::is_gateway(port) } =>
        {
            if browser { open_browser(port); }
            return Ok(());
        }
        Err(e) => return Err(e.into()),
    };
    let demo_dir = demo.then(tempfile::tempdir).transpose()?;
    if let Some(dir) = &demo_dir {
        db = dir.path().join("demo.sqlite3");
        schema::seed_demo(&db)?;
    } else if native {
        if !db_override {
            fs::create_dir_all(root.join("server"))?;
        }
        schema::init(&db)?;
    }
    let server = Arc::new(Server::from_listener(listener, None)?);
    let assistant = assistant::Assistant::new(root.join(".cache"));
    let worker = (!native && !readonly).then(|| Worker::new(root, db.clone(), upstream, spawn, pipe));
    let app = Arc::new(Gateway {
        web, db, store: Mutex::new(None), worker, assistant, native, demo,
        events: Arc::new(events::Events::default()),
    });
    if exit_on_eof {
        let server_watch = server.clone();
        thread::spawn(move || {
            let mut stdin = io::stdin();
            let mut buf = [0u8; 16];
            while matches!(stdin.read(&mut buf), Ok(n) if n > 0) {}
            server_watch.unblock();
        });
    }
    if spawn && !readonly && !native {
        let app = app.clone();
        thread::spawn(move || {
            if let Err(e) = app.worker.as_ref().unwrap().connect() {
                eprintln!("Python worker unavailable: {e}");
            }
        });
    }
    if browser {
        thread::spawn(move || open_browser(port));
    }
    eprintln!("CourseSail gateway http://127.0.0.1:{port}/web/");
    for request in server.incoming_requests() {
        // Long-lived SSE connections and sync jobs never hold the SQLite lock.
        if Arc::strong_count(&app) > 96 {
            let _ = request.respond(error(503, "本机请求过多，请稍后重试"));
            continue;
        }
        let app = app.clone();
        thread::spawn(move || {
            if let Err(e) = app.serve(request) {
                eprintln!("HTTP response failed: {e}");
            }
        });
    }
    drop(server);
    if let Some(worker) = &app.worker {
        worker.shutdown();
    }
    Ok(())
}

fn valid_host(value: &str) -> bool {
    let raw = value.trim();
    let name = match raw.split_once(':') {
        None => raw,
        Some((name, port)) => {
            if port.len() > 5
                || !port.bytes().all(|c| c.is_ascii_digit())
                || !port.parse::<u16>().is_ok_and(|p| p > 0)
            {
                return false;
            }
            name
        }
    };
    name == "127.0.0.1" || name.eq_ignore_ascii_case("localhost")
}

fn header<'a>(request: &'a Request, name: &'static str) -> Option<&'a str> {
    request
        .headers()
        .iter()
        .find(|h| h.field.equiv(name))
        .map(|h| h.value.as_str())
}

fn field(name: &str, value: &str) -> Header {
    Header::from_bytes(name, value).expect("ASCII response header")
}

fn json(body: Vec<u8>) -> Reply {
    Response::from_data(body).with_header(field("Content-Type", "application/json"))
}

fn error(status: u16, detail: &str) -> Reply {
    let body = serde_json::json!({"detail": detail}).to_string();
    json(body.into_bytes()).with_status_code(status)
}

fn read_body(req: &mut Request, limit: usize) -> std::result::Result<Vec<u8>, Reply> {
    if req.body_length().is_some_and(|length| length > limit) {
        return Err(error(413, "请求体过大"));
    }
    let mut body = Vec::new();
    req.as_reader().take(limit as u64 + 1).read_to_end(&mut body)
        .map_err(|_| error(400, "读取请求失败"))?;
    if body.len() > limit {
        return Err(error(413, "请求体过大"));
    }
    Ok(body)
}

fn allowed_write(origin: Option<&str>, site: Option<&str>, host: &str) -> bool {
    match origin {
        Some(o) => ORIGINS.contains(&o) || o == format!("http://{host}"),
        None => matches!(site, None | Some("none" | "same-origin")),
    }
}

fn local_api(method: &Method, path: &str) -> bool {
    *method == Method::Get && (path == "/api/health" || store::query(path).is_some())
}

impl Gateway {
    fn serve(&self, mut req: Request) -> io::Result<()> {
        let mut hosts = req.headers().iter().filter(|h| h.field.equiv("Host"));
        let host = hosts.next().map(|h| h.value.as_str()).unwrap_or_default();
        if !valid_host(host) || hosts.next().is_some() {
            return req.respond(error(400, "Invalid host header"));
        }
        let url = req.url().to_owned();
        let (path, query) = url.split_once('?').unwrap_or((&url, ""));
        let origin = header(&req, "Origin");
        let cors = origin.filter(|o| ORIGINS.contains(o)).map(str::to_owned);
        let api = path.starts_with("/api/");
        let mut reply = if api && !matches!(req.method(), Method::Get | Method::Head | Method::Options)
            && (!allowed_write(origin, header(&req, "Sec-Fetch-Site"), host)
                || req.headers().iter().filter(|h| h.field.equiv("Origin")).count() > 1)
        {
            error(403, "请从课帆的本机页面操作")
        } else if path.starts_with("/api/assistant/") {
            self.assistant.route(&mut req, path, self.worker.as_ref())
                .with_header(field("Cache-Control", "no-store"))
        } else if local_api(req.method(), path) {
            if path == "/api/health" {
                json(br#"{"ok":true}"#.to_vec()).with_header(field("X-Study-Inbox-Gateway", "1"))
            } else {
                match self.read(&req, path, query) {
                    Ok(reply) => reply,
                    // Only Python initializes/migrates the DB. On first install let
                    // this request wait for it. The next read retries read-only SQL.
                    Err(_) if self.worker.is_some() => {
                        return proxy::forward(req, self.worker.as_ref().unwrap());
                    }
                    Err(_) => error(503, "读取数据失败"),
                }
            }
        } else if self.native && req.method() == &Method::Get && path == "/api/events" {
            let once = query.split('&').any(|entry| entry == "once=1");
            return self.events.respond(req, once);
        } else if self.native && req.method() == &Method::Get && path == "/api/revision" {
            json(serde_json::to_vec(&self.events.revision()).expect("revision serializes"))
        } else if self.native && req.method() == &Method::Post && path == "/api/timetable/import" {
            let content_type = header(&req, "Content-Type").unwrap_or_default().to_owned();
            match read_body(&mut req, pdf_import::MAX_BODY) {
                Ok(body) => match pdf_import::import(&self.db, &content_type, &body) {
                    Ok(value) => {
                        self.events.notify("timetable");
                        json(value.to_string().into_bytes())
                    }
                    Err((status, detail)) => error(status, &detail),
                },
                Err(reply) => reply,
            }
        } else if self.native && req.method() == &Method::Post && path == task_batch::PATH {
            match read_body(&mut req, task_batch::MAX_BODY) {
                Ok(body) => {
                    let (reply, changed) = task_batch::run(&self.db, &body);
                    if changed { self.events.notify("tasks"); }
                    reply
                }
                Err(reply) => reply,
            }
        } else if self.native && local_write::matches(req.method(), path) {
            let method = req.method().clone();
            match read_body(&mut req, 512 * 1024) {
                Ok(body) => match local_write::route(&self.db, &method, path, query, &body) {
                    Some((reply, reason)) => {
                        if let Some(reason) = reason { self.events.notify(reason); }
                        reply
                    }
                    None => error(404, "Not Found"),
                },
                Err(reply) => reply,
            }
        } else if self.native && import_export::matches(req.method(), path) {
            let method = req.method().clone();
            match read_body(&mut req, 512 * 1024) {
                Ok(body) => import_export::route(&self.db, &method, path, &body)
                    .unwrap_or_else(|| error(404, "Not Found")),
                Err(reply) => reply,
            }
        } else if self.native && req.method() == &Method::Get && path == "/api/platform-links" {
            json(portals::list(self.demo).to_string().into_bytes())
        } else if self.native && req.method() == &Method::Get && path == "/api/adapters" {
            json(b"[]".to_vec())
        } else if self.native && api &&
            (matches!(path, "/api/open") || path.starts_with("/api/sync/") || path.starts_with("/api/login/"))
        {
            if self.demo { error(403, "演示模式不连接平台") } else { error(501, "独立 Rust 模式暂不连接平台；如需平台同步，请使用兼容模式") }
        } else if api && let Some(worker) = &self.worker {
            return proxy::forward(req, worker);
        } else if matches!(req.method(), Method::Get | Method::Head) {
            match path {
                "/" | "/web" => Response::from_data(Vec::new())
                    .with_status_code(307).with_header(field("Location", "/web/")),
                _ if path.starts_with("/web/") => static_file(&self.web, path, query, self.demo),
                _ => error(404, "Not Found"),
            }
        } else if req.method() == &Method::Options && cors.is_some()
            && header(&req, "Access-Control-Request-Method") == Some("GET")
        {
            Response::from_string("OK")
                .with_header(field("Access-Control-Allow-Methods", "GET"))
                .with_header(field("Access-Control-Allow-Headers", "Content-Type"))
        } else {
            error(405, "Method Not Allowed").with_header(field("Allow", "GET"))
        };
        if self.native && matches!(path, "/api/health" | "/api/tasks") { reply.add_header(field("X-Study-Inbox-Native", "1")); }
        if self.demo {
            reply.add_header(field("X-Study-Inbox-Demo", "1"));
            reply.add_header(field("Cache-Control", "no-store"));
        }
        if let Some(o) = cors {
            reply.add_header(field("Access-Control-Allow-Origin", &o));
            reply.add_header(field("Vary", "Origin"));
        }
        req.respond(reply.with_chunked_threshold(usize::MAX))
    }

    fn read(&self, req: &Request, path: &str, query: &str) -> Result<Reply> {
        let mut store = self.store.lock().map_err(|_| "database lock poisoned")?;
        if store.is_none() {
            *store = Some(Store::open(&self.db)?);
        }
        let (cache_key, build) = if path == "/api/grades"
            && local_write::query_params(query).get("include_ignored").and_then(serde_json::Value::as_str) == Some("1")
        {
            ("/api/grades?include_ignored=1", store::grades_with_ignored as _)
        } else {
            (path, store::query(path).unwrap())
        };
        let payload = store.as_mut().unwrap().read(cache_key, build)?;
        if let Some(etag) = &payload.etag {
            let reply = if header(req, "If-None-Match") == Some(etag.as_str()) {
                Response::from_data(Vec::new()).with_status_code(304)
            } else {
                json(payload.body.clone())
            };
            Ok(reply.with_header(field("ETag", etag)))
        } else {
            Ok(json(payload.body.clone()).with_header(field("Cache-Control", "no-store")))
        }
    }
}

fn web_path(web: &Path, url: &str) -> Option<PathBuf> {
    let relative = percent_decode_str(url.strip_prefix("/web/")?)
        .decode_utf8()
        .ok()?;
    if relative.contains(['\\', ':', '\0'])
        || relative.starts_with('/')
        || relative.split('/').any(|s| matches!(s, "." | ".."))
    {
        return None;
    }
    let mut file = web.join(relative.as_ref());
    if relative.is_empty() || relative.ends_with('/') {
        file.push("index.html");
    }
    // Check the resolved target as well, including symlinks and Windows junctions.
    let file = file.canonicalize().ok()?;
    (file.starts_with(web) && file.is_file()).then_some(file)
}

fn static_file(web: &Path, path: &str, query: &str, demo: bool) -> Reply {
    let Some(file) = web_path(web, path) else {
        return error(404, "Not Found");
    };
    let Ok(mut body) = fs::read(&file) else {
        return error(404, "Not Found");
    };
    let ext = file.extension().and_then(|s| s.to_str()).unwrap_or_default();
    let mime = match ext {
        "html" => "text/html; charset=utf-8",
        "js" => "text/javascript; charset=utf-8",
        "css" => "text/css; charset=utf-8",
        "json" => "application/json",
        "webmanifest" => "application/manifest+json",
        "svg" => "image/svg+xml",
        "png" => "image/png",
        "ico" => "image/x-icon",
        _ => "application/octet-stream",
    };
    if demo && ext == "html" && let Ok(html) = std::str::from_utf8(&body) {
        body = html.replacen("<head>", "<head><meta name=\"study-inbox-demo\" content=\"1\">", 1).into_bytes();
    }
    let mut reply = Response::from_data(body).with_header(field("Content-Type", mime));
    if matches!(ext, "js" | "css") && query.split('&').any(|p| p.starts_with("v=") && p.len() > 2) {
        reply.add_header(field("Cache-Control", "public, max-age=86400"));
    } else if matches!(path, "/web/" | "/web/index.html") {
        reply.add_header(field("Cache-Control", "no-cache"));
    }
    reply
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_six_exact_get_routes_bypass_python() {
        for name in ["health", "tasks", "online-courses", "grades", "timetable", "calendar"] {
            let path = format!("/api/{name}");
            assert!(local_api(&Method::Get, &path));
            for m in [Method::Post, Method::Delete, Method::Patch, Method::Options, Method::Head] {
                assert!(!local_api(&m, &path));
            }
        }
        for name in ["tasks/1", "calendar/", "adapters", "events", "ignore", "export/ics"] {
            assert!(!local_api(&Method::Get, &format!("/api/{name}")));
        }
    }

    #[test]
    fn origin_checked_before_forwarding() {
        let host = "127.0.0.1:30912";
        assert!(allowed_write(Some("http://127.0.0.1:30912"), None, host));
        assert!(allowed_write(Some("http://localhost:8788"), None, host));
        assert!(!allowed_write(Some("http://127.0.0.1:8790"), None, host));
        assert!(!allowed_write(Some("https://remote.invalid"), Some("same-origin"), host));
        assert!(!allowed_write(None, Some("cross-site"), host));
    }

    #[test]
    fn loopback_hosts() {
        for value in ["localhost", "LOCALHOST:1", "127.0.0.1:65535"] {
            assert!(valid_host(value));
        }
        for value in [
            "", "localhost.evil", "localhost:0", "127.0.0.1:65536",
            "localhost:000001", "localhost:+80", "[::1]", "10.0.0.1",
        ] {
            assert!(!valid_host(value));
        }
    }
}
