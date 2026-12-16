#![cfg_attr(all(windows, not(test)), windows_subsystem = "windows")]

mod courses;
mod proxy;
mod store;
mod timetable;
mod worker;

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
            if root.join("web/index.html").is_file() && root.join("server/app.py").is_file() {
                return Ok(root.to_owned());
            }
        }
    }
    Err("cannot locate web/index.html and server/app.py".into())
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

fn main() -> Result<()> {
    let mut args = env::args().skip(1);
    let mut port = port_env("STUDY_INBOX_PORT", 8789)?;
    let mut upstream = port_env("STUDY_INBOX_WORKER_PORT", 8790)?;
    let (mut browser, mut spawn, mut readonly, mut pipe, mut exit_on_eof) =
        (false, true, false, false, false);
    while let Some(arg) = args.next() {
        match arg.as_str() {
            "--port" => port = args.next().ok_or("missing port")?.parse()?,
            "--worker-port" => upstream = args.next().ok_or("missing worker port")?.parse()?,
            "--open-browser" => browser = true,
            "--no-spawn" => spawn = false,
            "--worker-pipe" => pipe = true,
            "--read-only" => readonly = true,
            "--exit-on-stdin-eof" => exit_on_eof = true,
            _ => return Err(format!("unknown argument: {arg}").into()),
        }
    }
    if port == 0 || (!readonly && (upstream == 0 || port == upstream)) {
        return Err("expected distinct non-zero ports".into());
    }
    let root = project_root()?;
    let web = root.join("web").canonicalize()?;
    let db = env::var_os("STUDY_INBOX_DB")
        .filter(|s| !s.is_empty())
        .map(std::path::absolute)
        .transpose()?
        .unwrap_or_else(|| root.join("server/tasks.sqlite3"));
    let listener = match TcpListener::bind((Ipv4Addr::LOCALHOST, port)) {
        Ok(l) => l,
        Err(e) if e.kind() == io::ErrorKind::AddrInUse && proxy::is_gateway(port) => {
            if browser {
                open_browser(port);
            }
            return Ok(());
        }
        Err(e) => return Err(e.into()),
    };
    let server = Arc::new(Server::from_listener(listener, None)?);
    let worker = (!readonly).then(|| Worker::new(root, db.clone(), upstream, spawn, pipe));
    let app = Arc::new(Gateway { web, db, store: Mutex::new(None), worker });
    if exit_on_eof {
        let server_watch = server.clone();
        thread::spawn(move || {
            let mut stdin = io::stdin();
            let mut buf = [0u8; 16];
            while matches!(stdin.read(&mut buf), Ok(n) if n > 0) {}
            server_watch.unblock();
        });
    }
    if spawn && !readonly {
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
    eprintln!("Study Inbox gateway http://127.0.0.1:{port}/web/");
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
    fn serve(&self, req: Request) -> io::Result<()> {
        let mut hosts = req.headers().iter().filter(|h| h.field.equiv("Host"));
        let host = hosts.next().map(|h| h.value.as_str()).unwrap_or_default();
        if !valid_host(host) || hosts.next().is_some() {
            return req.respond(error(400, "Invalid host header"));
        }
        let (path, query) = req.url().split_once('?').unwrap_or((req.url(), ""));
        let origin = header(&req, "Origin");
        let cors = origin.filter(|o| ORIGINS.contains(o));
        let api = path.starts_with("/api/");
        let mut reply = if api && !matches!(req.method(), Method::Get | Method::Head | Method::Options)
            && (!allowed_write(origin, header(&req, "Sec-Fetch-Site"), host)
                || req.headers().iter().filter(|h| h.field.equiv("Origin")).count() > 1)
        {
            error(403, "请从学习事务收件箱的本机页面操作")
        } else if local_api(req.method(), path) {
            if path == "/api/health" {
                json(br#"{"ok":true}"#.to_vec()).with_header(field("X-Study-Inbox-Gateway", "1"))
            } else {
                match self.read(&req, path) {
                    Ok(reply) => reply,
                    // Only Python initializes/migrates the DB. On first install let
                    // this request wait for it. The next read retries read-only SQL.
                    Err(_) if self.worker.is_some() => {
                        return proxy::forward(req, self.worker.as_ref().unwrap());
                    }
                    Err(_) => error(503, "读取数据失败"),
                }
            }
        } else if api && let Some(worker) = &self.worker {
            return proxy::forward(req, worker);
        } else if matches!(req.method(), Method::Get | Method::Head) {
            match path {
                "/" | "/web" => Response::from_data(Vec::new())
                    .with_status_code(307).with_header(field("Location", "/web/")),
                _ if path.starts_with("/web/") => static_file(&self.web, path, query),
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
        if let Some(o) = cors {
            reply.add_header(field("Access-Control-Allow-Origin", o));
            reply.add_header(field("Vary", "Origin"));
        }
        req.respond(reply.with_chunked_threshold(usize::MAX))
    }

    fn read(&self, req: &Request, path: &str) -> Result<Reply> {
        let mut store = self.store.lock().map_err(|_| "database lock poisoned")?;
        if store.is_none() {
            *store = Some(Store::open(&self.db)?);
        }
        let payload = store.as_mut().unwrap().read(path, store::query(path).unwrap())?;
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

fn static_file(web: &Path, path: &str, query: &str) -> Reply {
    let Some(file) = web_path(web, path) else {
        return error(404, "Not Found");
    };
    let Ok(body) = fs::read(&file) else {
        return error(404, "Not Found");
    };
    let ext = file.extension().and_then(|s| s.to_str()).unwrap_or_default();
    let mime = match ext {
        "html" => "text/html; charset=utf-8",
        "js" => "text/javascript; charset=utf-8",
        "css" => "text/css; charset=utf-8",
        "json" => "application/json",
        "svg" => "image/svg+xml",
        "png" => "image/png",
        "ico" => "image/x-icon",
        _ => "application/octet-stream",
    };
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
