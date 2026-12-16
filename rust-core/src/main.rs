mod courses;
mod store;
mod timetable;

use std::io::Cursor;
use std::path::{Path, PathBuf};
use std::{env, fs};

use percent_encoding::percent_decode_str;
use tiny_http::{Header, Method, Request, Response, Server};

use store::Store;

type Result<T> = std::result::Result<T, Box<dyn std::error::Error + Send + Sync>>;
type Reply = Response<Cursor<Vec<u8>>>;

const ORIGINS: [&str; 4] = [
    "http://127.0.0.1:8788",
    "http://localhost:8788",
    "http://127.0.0.1:8789",
    "http://localhost:8789",
];

fn main() -> Result<()> {
    let mut args = env::args().skip(1);
    let mut port = 18789;
    while let Some(arg) = args.next() {
        match arg.as_str() {
            "--port" => port = args.next().ok_or("missing port")?.parse::<u16>()?,
            _ => return Err("usage: study-inbox-readonly [--port PORT]".into()),
        }
    }
    let root = Path::new(env!("CARGO_MANIFEST_DIR")).parent().unwrap();
    let web = root.join("web").canonicalize()?;
    let db = env::var_os("STUDY_INBOX_DB")
        .filter(|s| !s.is_empty())
        .map(PathBuf::from)
        .unwrap_or_else(|| root.join("server/tasks.sqlite3"));
    let mut store = Store::open(&db)?;
    let server = Server::http(("127.0.0.1", port))?;
    println!("Study Inbox (read only) http://{}/web/", server.server_addr());
    for request in server.incoming_requests() {
        let response = handle(&request, &mut store, &web);
        // All replies have a known length, even the larger course and task lists.
        if let Err(e) = request.respond(response.with_chunked_threshold(usize::MAX)) {
            eprintln!("HTTP response failed: {e}");
        }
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

fn handle(req: &Request, store: &mut Store, web: &Path) -> Reply {
    let mut hosts = req.headers().iter().filter(|h| h.field.equiv("Host"));
    let host = hosts.next().map(|h| h.value.as_str()).unwrap_or_default();
    if !valid_host(host) || hosts.next().is_some() {
        return Response::from_string("Invalid host header").with_status_code(400);
    }
    let (path, query) = req.url().split_once('?').unwrap_or((req.url(), ""));
    let origin = header(req, "Origin");
    let cors = origin.filter(|o| ORIGINS.contains(o));
    let preflight = header(req, "Access-Control-Request-Method");
    // As in server/app.py, GET is protected by the Host check and browser CORS.
    // No cross-origin write permissions are advertised by this read-only server.
    let mut reply = match req.method() {
        Method::Get => get(req, store, web, path, query).unwrap_or_else(|e| {
            eprintln!("Read failed: {e}");
            error(503, "读取数据失败")
        }),
        Method::Head if path.starts_with("/web/") => static_file(web, path, query),
        Method::Options if origin.is_some() && preflight.is_some() => {
            let allowed = cors.is_some() && preflight == Some("GET");
            Response::from_string(if allowed { "OK" } else { "Disallowed CORS request" })
                .with_status_code(if allowed { 200 } else { 400 })
                .with_header(field("Access-Control-Allow-Methods", "GET"))
                .with_header(field("Access-Control-Allow-Headers", "Content-Type"))
        }
        method => {
            let denied = match origin {
                Some(o) => cors.is_none() && o != format!("http://{host}"),
                None => !matches!(
                    header(req, "Sec-Fetch-Site"),
                    None | Some("none" | "same-origin")
                ),
            };
            if path.starts_with("/api/") && !matches!(method, Method::Head | Method::Options) && denied
            {
                error(403, "请从学习事务收件箱的本机页面操作")
            } else {
                error(405, "Method Not Allowed").with_header(field("Allow", "GET"))
            }
        }
    };
    if let Some(o) = cors {
        reply.add_header(field("Access-Control-Allow-Origin", o));
        reply.add_header(field("Vary", "Origin"));
    }
    reply
}

fn get(req: &Request, store: &mut Store, web: &Path, path: &str, query: &str) -> Result<Reply> {
    match path {
        "/" | "/web" => {
            return Ok(Response::from_data(Vec::new())
                .with_status_code(307)
                .with_header(field("Location", "/web/")));
        }
        "/api/health" => return Ok(json(br#"{"ok":true}"#.to_vec())),
        _ if path.starts_with("/web/") => return Ok(static_file(web, path, query)),
        _ => {}
    }
    let Some(payload) = store.read(path)? else {
        return Ok(error(404, "Not Found"));
    };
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
    use super::valid_host;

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
