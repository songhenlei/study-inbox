//! HTTP/1.1 to one fixed loopback Uvicorn endpoint. Never follows redirects or
//! consults the system proxy. The validated public Host keeps same-origin checks
//! and FastAPI's redirects correct, even when the gateway runs on a test port.
use std::io::{self, BufRead, BufReader, Read, Write};
use std::net::{Ipv4Addr, SocketAddr, TcpStream};
use std::time::Duration;

use chunked_transfer::{Decoder, Encoder};
use tiny_http::{Header, Method, Request, Response, StatusCode};

use crate::{Result, error, worker::Worker};

fn hop(headers: &[Header], h: &Header) -> bool {
    let name = h.field.as_str().as_str();
    ["Connection", "Keep-Alive", "Proxy-Authenticate", "Proxy-Authorization",
     "Proxy-Connection", "TE", "Trailer", "Transfer-Encoding", "Upgrade"]
        .iter().any(|s| name.eq_ignore_ascii_case(s))
        || headers.iter().filter(|v| v.field.equiv("Connection")).any(|v| {
            v.value.as_str().split(',').any(|s| s.trim().eq_ignore_ascii_case(name))
        })
}

fn value<'a>(headers: &'a [Header], name: &'static str) -> Option<&'a str> {
    headers.iter().find(|h| h.field.equiv(name)).map(|h| h.value.as_str())
}

struct Upstream {
    status: StatusCode,
    headers: Vec<Header>,
    body: BufReader<TcpStream>,
}

impl Upstream {
    fn parse(stream: TcpStream) -> Result<Self> {
        let mut body = BufReader::new(stream);
        let mut lines = body.by_ref().take(64 * 1024).lines();
        let status_line = lines.next().ok_or("no worker response")??;
        let mut parts = status_line.split_whitespace();
        if !matches!(parts.next(), Some("HTTP/1.0" | "HTTP/1.1")) {
            return Err("unexpected worker protocol".into());
        }
        let status = StatusCode(parts.next().ok_or("missing status")?.parse()?);
        let mut headers = vec![];
        for line in lines {
            let line = line?;
            if line.is_empty() {
                return Ok(Self { status, headers, body });
            }
            headers.push(line.parse::<Header>().map_err(|_| "invalid worker header")?);
        }
        Err("missing or oversized worker headers".into())
    }

    fn length(&self) -> Result<Option<usize>> {
        if let Some(te) = value(&self.headers, "Transfer-Encoding") {
            if !te.eq_ignore_ascii_case("chunked") {
                return Err("unsupported worker transfer coding".into());
            }
            return Ok(None);
        }
        Ok(value(&self.headers, "Content-Length").map(str::parse).transpose()?)
    }

    fn send(self, req: Request) -> Result<()> {
        let len = self.length()?;
        let chunked = value(&self.headers, "Transfer-Encoding").is_some();
        let events = value(&self.headers, "Content-Type")
            .is_some_and(|v| v.starts_with("text/event-stream"));
        let headers: Vec<_> = self.headers.iter()
            .filter(|h| !hop(&self.headers, h) && !h.field.equiv("Content-Length"))
            .cloned().collect();
        let mut body: Box<dyn Read + Send> = match len {
            Some(n) => Box::new(self.body.take(n as u64)),
            None if chunked => Box::new(Decoder::new(self.body)),
            None => Box::new(self.body),
        };
        if events && self.status == 200 && req.method() != &Method::Head {
            // tiny_http normally buffers up to 8 KiB. An SSE ready/update can
            // be just a few bytes and must arrive before the next heartbeat.
            let mut client = req.into_writer();
            write!(client, "HTTP/1.1 200 OK\r\n")?;
            for h in headers {
                write!(client, "{h}\r\n")?;
            }
            write!(client, "Transfer-Encoding: chunked\r\n\r\n")?;
            client.flush()?;
            {
                let mut chunks = Encoder::with_flush_after_write(&mut client);
                let mut buf = [0; 8192];
                loop {
                    let n = body.read(&mut buf)?;
                    if n == 0 {
                        break;
                    }
                    chunks.write_all(&buf[..n])?;
                    chunks.get_mut().flush()?;
                }
            }
            client.flush()?;
        } else {
            req.respond(Response::new(self.status, headers, body, len, None)
                .with_chunked_threshold(usize::MAX))?;
        }
        Ok(())
    }
}

pub fn dial(port: u16) -> io::Result<TcpStream> {
    let addr = SocketAddr::from((Ipv4Addr::LOCALHOST, port));
    let stream = TcpStream::connect_timeout(&addr, Duration::from_millis(50))?;
    stream.set_nodelay(true)?;
    stream.set_write_timeout(Some(Duration::from_secs(30)))?;
    Ok(stream)
}

// Probe only small JSON responses. Verify on the same connection before
// forwarding a request to an existing process on the worker port.
fn probe(mut stream: TcpStream, path: &str) -> Result<(TcpStream, Vec<Header>, serde_json::Value)> {
    stream.set_read_timeout(Some(Duration::from_secs(2)))?;
    let peer = stream.peer_addr()?;
    write!(stream, "GET {path} HTTP/1.1\r\nHost: {peer}\r\n\r\n")?;
    let mut response = Upstream::parse(stream)?;
    let len = response.length()?.ok_or("missing probe length")?;
    if response.status != 200 || len > 1024 {
        return Err("unexpected probe response".into());
    }
    let mut body = vec![0; len];
    response.body.read_exact(&mut body)?;
    Ok((response.body.into_inner(), response.headers, serde_json::from_slice(&body)?))
}

pub fn is_gateway(port: u16) -> bool {
    let Ok(stream) = dial(port) else { return false };
    probe(stream, "/api/health").is_ok_and(|(_, headers, json)| {
        value(&headers, "X-Study-Inbox-Gateway") == Some("1")
            && value(&headers, "X-Study-Inbox-Native").is_none()
            && json["ok"] == true
    })
}

/// Avoid launching the wrong mode if the selected port is already occupied.
pub fn is_native(port: u16, demo: bool) -> bool {
    let Ok(stream) = dial(port) else { return false };
    probe(stream, "/api/health").is_ok_and(|(_, headers, json)| {
        value(&headers, "X-Study-Inbox-Native") == Some("1")
            && (value(&headers, "X-Study-Inbox-Demo") == Some("1")) == demo
            && json["ok"] == true
    })
}

pub fn verify_worker(stream: TcpStream) -> Result<TcpStream> {
    let (stream, headers, json) = probe(stream, "/api/health")?;
    if json["ok"] != true || value(&headers, "X-Study-Inbox-Gateway").is_some()
        || value(&headers, "X-Study-Inbox-Demo").is_some()
    {
        return Err("expected a non-demo Study Inbox worker".into());
    }
    if value(&headers, "X-Study-Inbox-Worker") == Some("1") {
        return Ok(stream);
    }
    // Also support an independently launched python -m server.launch.
    let (stream, _, revision) = probe(stream, "/api/revision")?;
    if !revision["rev"].is_number() || !revision["store_version"].is_number() {
        return Err("unrecognized worker".into());
    }
    Ok(stream)
}

fn exchange(req: &mut Request, worker: &Worker) -> Result<Upstream> {
    let mut stream = worker.connect()?;
    stream.set_read_timeout(Some(Duration::from_secs(930)))?;
    let mut head = format!("{} {} HTTP/1.1\r\n", req.method(), req.url());
    let headers = req.headers();
    for h in headers {
        // Reframe the body. tiny_http handles Expect and decodes chunks.
        if h.field.equiv("Content-Length") || h.field.equiv("Expect") || hop(headers, h) {
            continue;
        }
        head.push_str(&format!("{h}\r\n"));
    }
    head.push_str("Connection: close\r\n");
    if let Some(n) = req.body_length() {
        write!(stream, "{head}Content-Length: {n}\r\n\r\n")?;
        let copied = io::copy(req.as_reader(), &mut stream)?;
        if copied != n as u64 {
            return Err("short request body".into());
        }
    } else if value(headers, "Transfer-Encoding").is_some() {
        write!(stream, "{head}Transfer-Encoding: chunked\r\n\r\n")?;
        let mut chunks = Encoder::new(&mut stream);
        io::copy(req.as_reader(), &mut chunks)?;
    } else {
        write!(stream, "{head}\r\n")?;
    }
    // Never retry after sending a mutation, even if the worker disconnects.
    Upstream::parse(stream)
}

pub(crate) fn agent_request(
    worker: &Worker,
    path: &str,
    body: Option<&serde_json::Value>,
    token: &str,
) -> Result<(u16, serde_json::Value)> {
    let mut stream = worker.connect()?;
    stream.set_read_timeout(Some(Duration::from_secs(30)))?;
    let peer = stream.peer_addr()?;
    let method = if body.is_some() { "POST" } else { "GET" };
    write!(stream, "{method} {path} HTTP/1.1\r\nHost: {peer}\r\nConnection: close\r\n")?;
    if !token.is_empty() {
        if !token.bytes().all(|b| b.is_ascii_graphic()) {
            return Err("invalid agent token".into());
        }
        write!(stream, "X-Study-Inbox-Agent-Token: {token}\r\n")?;
    }
    if let Some(body) = body {
        let body = body.to_string();
        write!(stream, "Content-Type: application/json\r\nContent-Length: {}\r\n\r\n{body}", body.len())?;
    } else {
        write!(stream, "\r\n")?;
    }
    let upstream = Upstream::parse(stream)?;
    let length = upstream.length()?;
    let chunked = value(&upstream.headers, "Transfer-Encoding").is_some();
    let mut reader: Box<dyn Read> = match length {
        Some(n) => Box::new(upstream.body.take(n as u64)),
        None if chunked => Box::new(Decoder::new(upstream.body)),
        None => Box::new(upstream.body),
    };
    const LIMIT: usize = 2 * 1024 * 1024;
    let mut bytes = Vec::new();
    reader.by_ref().take(LIMIT as u64 + 1).read_to_end(&mut bytes)?;
    if bytes.len() > LIMIT || length.is_some_and(|n| n != bytes.len()) {
        return Err("invalid agent response length".into());
    }
    let json = if (200..300).contains(&upstream.status.0) {
        serde_json::from_slice(&bytes)?
    } else {
        serde_json::from_slice(&bytes).unwrap_or(serde_json::Value::Null)
    };
    Ok((upstream.status.0, json))
}

pub fn forward(mut req: Request, worker: &Worker) -> io::Result<()> {
    let headers = req.headers();
    if headers.iter().any(|h| h.field.equiv("Upgrade")
        || (h.field.equiv("Connection") && h.value.as_str().to_ascii_lowercase().contains("upgrade"))
        || (h.field.equiv("Transfer-Encoding") && !h.value.as_str().eq_ignore_ascii_case("chunked"))
        || (hop(headers, h) && ["Host", "Origin", "Sec-Fetch-Site"].iter().any(|n| h.field.equiv(n))))
    {
        return req.respond(error(400, "Invalid proxy headers"));
    }
    match exchange(&mut req, worker) {
        Ok(response) => response.send(req).map_err(io::Error::other),
        Err(e) => {
            eprintln!("Python worker request failed: {e}");
            req.respond(error(503, "Python 后台服务暂不可用，请稍后重试或查看 .cache/tmp/worker.log"))
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::field;

    #[test]
    fn strips_connection_tokens_but_keeps_end_to_end_headers() {
        let headers = [field("Connection", "keep-alive, X-Private"), field("X-PRIVATE", "x"),
            field("Transfer-Encoding", "chunked"), field("Keep-Alive", "timeout=5"),
            field("Origin", "http://localhost:8789"), field("Last-Event-ID", "3")];
        let kept: Vec<_> = headers.iter().filter(|h| !hop(&headers, h))
            .map(|h| h.field.to_string()).collect();
        assert_eq!(kept, ["Origin", "Last-Event-ID"]);
    }
}
