use std::env;
use std::fmt;
use std::fs::{self, OpenOptions};
use std::io::{self, BufRead, BufReader, Read, Write};
use std::net::{Ipv4Addr, SocketAddr, TcpStream};
use std::os::windows::process::CommandExt;
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::thread;
use std::time::{Duration, Instant};

use crate::win32::JobGuard;

const CREATE_NO_WINDOW: u32 = 0x08000000;

#[derive(Debug, PartialEq, Eq)]
pub enum PortProbe {
    Free,
    StudyInbox { via_gateway: bool },
    OccupiedByOther(String),
}

#[derive(Debug)]
pub enum ServiceError {
    PortConflict(String),
    GatewayMissing(String),
    LaunchFailed(String),
}

impl fmt::Display for ServiceError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::PortConflict(msg) => write!(f, "{msg}"),
            Self::GatewayMissing(msg) => write!(f, "{msg}"),
            Self::LaunchFailed(msg) => write!(f, "{msg}"),
        }
    }
}

pub struct OwnedGateway {
    child: Child,
    job: Option<JobGuard>,
    pub pid: u32,
    stopped: bool,
}

impl OwnedGateway {
    pub fn shutdown(&mut self) {
        if self.stopped {
            return;
        }
        self.stopped = true;
        // Closing stdin notifies study-inbox-gateway (--exit-on-stdin-eof) to
        // unblock tiny_http and gracefully stop its managed Python worker.
        drop(self.child.stdin.take());
        let deadline = Instant::now() + Duration::from_millis(2500);
        while Instant::now() < deadline {
            if matches!(self.child.try_wait(), Ok(Some(_)) | Err(_)) {
                self.job.take();
                return;
            }
            thread::sleep(Duration::from_millis(20));
        }
        let _ = self.child.kill();
        let _ = self.child.wait();
        // Dropping the Job Object kills any remaining child in the job tree.
        self.job.take();
    }
}

impl Drop for OwnedGateway {
    fn drop(&mut self) {
        self.shutdown();
    }
}

pub enum ServiceHandle {
    External { via_gateway: bool },
    Owned(OwnedGateway),
}

impl ServiceHandle {
    pub fn shutdown(&mut self) {
        if let Self::Owned(gw) = self {
            gw.shutdown();
        }
    }
}

struct HttpProbeResponse {
    status: u16,
    headers: Vec<(String, String)>,
    body: Vec<u8>,
}

impl HttpProbeResponse {
    fn header(&self, name: &str) -> Option<&str> {
        self.headers
            .iter()
            .find(|(k, _)| k.eq_ignore_ascii_case(name))
            .map(|(_, v)| v.as_str())
    }
}

fn http_get_json(port: u16, path: &str) -> Result<HttpProbeResponse, (bool, io::Error)> {
    let addr = SocketAddr::from((Ipv4Addr::LOCALHOST, port));
    // Loopback SYN-ACK completes in <1ms when a listener exists; on Windows a closed
    // loopback port waits for timeout before reporting refusal, so keep this tight.
    let mut stream = TcpStream::connect_timeout(&addr, Duration::from_millis(20))
        .map_err(|e| (true, e))?;
    let res = (|| -> io::Result<HttpProbeResponse> {
        stream.set_read_timeout(Some(Duration::from_millis(1500)))?;
        stream.set_write_timeout(Some(Duration::from_millis(1500)))?;
        write!(
            stream,
            "GET {path} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nConnection: close\r\n\r\n"
        )?;
        stream.flush()?;

        let mut reader = BufReader::new(stream);
        let mut status_line = String::new();
        let n = reader.read_line(&mut status_line)?;
        if n == 0 {
            return Err(io::Error::new(io::ErrorKind::UnexpectedEof, "empty response"));
        }
        let mut parts = status_line.split_whitespace();
        let proto = parts.next().unwrap_or_default();
        if !matches!(proto, "HTTP/1.0" | "HTTP/1.1") {
            return Err(io::Error::new(
                io::ErrorKind::InvalidData,
                format!("非 HTTP 协议响应: {}", status_line.trim()),
            ));
        }
        let status: u16 = parts
            .next()
            .and_then(|s| s.parse().ok())
            .ok_or_else(|| io::Error::new(io::ErrorKind::InvalidData, "无效 HTTP 状态码"))?;

        let mut headers = Vec::new();
        let mut content_length: Option<usize> = None;
        loop {
            let mut line = String::new();
            let read = reader.read_line(&mut line)?;
            if read == 0 {
                break;
            }
            let trimmed = line.trim_end_matches(['\r', '\n']);
            if trimmed.is_empty() {
                break;
            }
            if let Some((k, v)) = trimmed.split_once(':') {
                let key = k.trim().to_string();
                let val = v.trim().to_string();
                if key.eq_ignore_ascii_case("Content-Length") {
                    content_length = val.parse().ok();
                }
                headers.push((key, val));
            }
            if headers.len() > 64 {
                return Err(io::Error::new(io::ErrorKind::InvalidData, "响应头过多"));
            }
        }

        let mut body = Vec::new();
        match content_length {
            Some(len) if len <= 4096 => {
                body.resize(len, 0);
                reader.read_exact(&mut body)?;
            }
            Some(_) => {
                return Err(io::Error::new(io::ErrorKind::InvalidData, "响应体超出探测上限"));
            }
            None => {
                reader.take(4096).read_to_end(&mut body)?;
            }
        }
        Ok(HttpProbeResponse { status, headers, body })
    })();
    res.map_err(|e| (false, e))
}

pub fn probe_port(port: u16) -> PortProbe {
    let health = match http_get_json(port, "/api/health") {
        Ok(resp) => resp,
        Err((true, _)) => return PortProbe::Free,
        Err((false, e)) => {
            return PortProbe::OccupiedByOther(format!("端口监听中但不是有效 HTTP 健康接口（{e}）"));
        }
    };
    if health.status != 200 {
        return PortProbe::OccupiedByOther(format!("/api/health 返回 HTTP {}", health.status));
    }
    let Ok(json) = serde_json::from_slice::<serde_json::Value>(&health.body) else {
        return PortProbe::OccupiedByOther("/api/health 返回了非 JSON 数据".to_string());
    };
    if json.get("ok").and_then(|v| v.as_bool()) != Some(true) {
        return PortProbe::OccupiedByOther("/api/health 未返回 {\"ok\":true}".to_string());
    }
    if health.header("X-Study-Inbox-Demo") == Some("1") {
        return PortProbe::OccupiedByOther("端口当前运行的是 Study Inbox 演示模式（Demo）".to_string());
    }
    if health.header("X-Study-Inbox-Gateway") == Some("1") {
        return PortProbe::StudyInbox { via_gateway: true };
    }
    // Support reusing a standalone Python server.launch / LAN mode on the same port.
    match http_get_json(port, "/api/revision") {
        Ok(rev) if rev.status == 200 => {
            if let Ok(val) = serde_json::from_slice::<serde_json::Value>(&rev.body)
                && val.get("rev").is_some_and(|v| v.is_number())
                && val.get("store_version").is_some_and(|v| v.is_number())
            {
                return PortProbe::StudyInbox { via_gateway: false };
            }
            PortProbe::OccupiedByOther("端口响应了 /api/health 但 /api/revision 不属于 Study Inbox".to_string())
        }
        _ => PortProbe::OccupiedByOther("端口响应了 /api/health 但无法验证为 Study Inbox 服务".to_string()),
    }
}

pub fn find_gateway_exe(root: &Path) -> Option<PathBuf> {
    if let Ok(exe) = env::current_exe()
        && let Some(dir) = exe.parent()
    {
        let sibling = dir.join("study-inbox-gateway.exe");
        if sibling.is_file() {
            return Some(sibling);
        }
    }
    for rel in [
        "rust-core/bin/study-inbox-gateway.exe",
        "rust-core/target/release/study-inbox-gateway.exe",
        "rust-core/target/debug/study-inbox-gateway.exe",
    ] {
        let candidate = root.join(rel);
        if candidate.is_file() {
            return Some(candidate);
        }
    }
    None
}

pub fn ensure_service(
    root: &Path,
    tmp: &Path,
    port: u16,
    worker_port: u16,
) -> Result<ServiceHandle, ServiceError> {
    match probe_port(port) {
        PortProbe::StudyInbox { via_gateway } => {
            return Ok(ServiceHandle::External { via_gateway });
        }
        PortProbe::OccupiedByOther(reason) => {
            return Err(ServiceError::PortConflict(reason));
        }
        PortProbe::Free => {}
    }

    let gateway_exe = find_gateway_exe(root).ok_or_else(|| {
        ServiceError::GatewayMissing(format!(
            "未找到 study-inbox-gateway.exe（目录：{}）",
            root.display()
        ))
    })?;

    fs::create_dir_all(tmp)
        .map_err(|e| ServiceError::LaunchFailed(format!("无法创建临时目录 {}: {e}", tmp.display())))?;
    let log_file = OpenOptions::new()
        .create(true)
        .append(true)
        .open(tmp.join("gateway.log"))
        .map_err(|e| ServiceError::LaunchFailed(format!("无法打开 gateway.log: {e}")))?;

    let job = JobGuard::new().ok();

    let mut cmd = Command::new(&gateway_exe);
    cmd.current_dir(root)
        .args([
            "--port",
            &port.to_string(),
            "--worker-port",
            &worker_port.to_string(),
            "--exit-on-stdin-eof",
        ])
        .env("TMP", tmp)
        .env("TEMP", tmp)
        .env("STUDY_INBOX_TMP", tmp)
        .creation_flags(CREATE_NO_WINDOW)
        .stdin(Stdio::piped())
        .stdout(Stdio::null())
        .stderr(log_file);

    let child = cmd
        .spawn()
        .map_err(|e| ServiceError::LaunchFailed(format!("启动网关失败: {e}")))?;
    let pid = child.id();
    if let Some(ref j) = job {
        let _ = j.assign_child(&child);
    }

    let mut owned = OwnedGateway {
        child,
        job,
        pid,
        stopped: false,
    };

    // Give the freshly spawned gateway a brief head start before the first loopback probe.
    thread::sleep(Duration::from_millis(15));
    let deadline = Instant::now() + Duration::from_secs(8);
    while Instant::now() < deadline {
        match owned.child.try_wait() {
            Ok(Some(status)) => {
                // Lost a startup race or failed to bind: re-probe to classify accurately.
                match probe_port(port) {
                    PortProbe::StudyInbox { via_gateway } if status.success() => {
                        owned.stopped = true;
                        owned.job.take();
                        return Ok(ServiceHandle::External { via_gateway });
                    }
                    PortProbe::OccupiedByOther(reason) => {
                        owned.stopped = true;
                        owned.job.take();
                        return Err(ServiceError::PortConflict(reason));
                    }
                    _ => {
                        owned.stopped = true;
                        owned.job.take();
                        return Err(ServiceError::LaunchFailed(format!(
                            "本机网关启动后提前退出（{status}），请查看 .cache/tmp/gateway.log"
                        )));
                    }
                }
            }
            Ok(None) => {}
            Err(e) => {
                owned.shutdown();
                return Err(ServiceError::LaunchFailed(format!("检查网关进程状态失败: {e}")));
            }
        }

        if let PortProbe::StudyInbox { .. } = probe_port(port) {
            return Ok(ServiceHandle::Owned(owned));
        }
        thread::sleep(Duration::from_millis(10));
    }

    owned.shutdown();
    Err(ServiceError::LaunchFailed(format!(
        "等待本机网关 127.0.0.1:{port} 就绪超时（8 秒），请查看 .cache/tmp/gateway.log"
    )))
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::net::TcpListener;

    fn mock_http_server(responses: Vec<&'static str>) -> (u16, thread::JoinHandle<()>) {
        use std::net::Shutdown;
        let listener = TcpListener::bind((Ipv4Addr::LOCALHOST, 0)).unwrap();
        let port = listener.local_addr().unwrap().port();
        let handle = thread::spawn(move || {
            for resp in responses {
                let Ok((mut stream, _)) = listener.accept() else {
                    break;
                };
                let mut req = Vec::new();
                let mut buf = [0u8; 256];
                while !req.windows(4).any(|w| w == b"\r\n\r\n") {
                    match stream.read(&mut buf) {
                        Ok(0) | Err(_) => break,
                        Ok(n) => req.extend_from_slice(&buf[..n]),
                    }
                }
                let _ = stream.write_all(resp.as_bytes());
                let _ = stream.flush();
                let _ = stream.shutdown(Shutdown::Write);
                let _ = stream.read(&mut buf);
            }
        });
        (port, handle)
    }

    #[test]
    fn detects_free_port() {
        let listener = TcpListener::bind((Ipv4Addr::LOCALHOST, 0)).unwrap();
        let port = listener.local_addr().unwrap().port();
        drop(listener);
        assert_eq!(probe_port(port), PortProbe::Free);
    }

    #[test]
    fn detects_rust_gateway() {
        let resp = "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nX-Study-Inbox-Gateway: 1\r\nContent-Length: 11\r\n\r\n{\"ok\":true}";
        let (port, handle) = mock_http_server(vec![resp]);
        assert_eq!(probe_port(port), PortProbe::StudyInbox { via_gateway: true });
        let _ = handle.join();
    }

    #[test]
    fn detects_python_standalone_server() {
        let health = "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: 11\r\n\r\n{\"ok\":true}";
        let rev = "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: 28\r\n\r\n{\"rev\":3,\"store_version\":10}";
        let (port, handle) = mock_http_server(vec![health, rev]);
        assert_eq!(probe_port(port), PortProbe::StudyInbox { via_gateway: false });
        let _ = handle.join();
    }

    #[test]
    fn rejects_demo_mode_server() {
        let demo = "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nX-Study-Inbox-Demo: 1\r\nContent-Length: 11\r\n\r\n{\"ok\":true}";
        let (port, handle) = mock_http_server(vec![demo]);
        assert!(matches!(probe_port(port), PortProbe::OccupiedByOther(_)));
        let _ = handle.join();
    }

    #[test]
    fn rejects_foreign_http_server() {
        let foreign = "HTTP/1.1 404 Not Found\r\nContent-Length: 9\r\n\r\nNot Found";
        let (port, handle) = mock_http_server(vec![foreign]);
        assert!(matches!(probe_port(port), PortProbe::OccupiedByOther(_)));
        let _ = handle.join();
    }

    #[test]
    fn rejects_non_http_listener() {
        let (port, handle) = mock_http_server(vec!["SSH-2.0-OpenSSH_9.0\r\n"]);
        assert!(matches!(probe_port(port), PortProbe::OccupiedByOther(_)));
        let _ = handle.join();
    }
}
