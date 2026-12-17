use std::io::Read;
use std::net::{IpAddr, SocketAddr, ToSocketAddrs};
use std::sync::{LazyLock, mpsc};
use std::time::{Duration, Instant};

use base64::{Engine, engine::general_purpose::STANDARD};
use regex::Regex;
use reqwest::{Url, blocking::Client, redirect::Policy};
use serde_json::{Value, json};

use super::{ApiError, ApiResult, redact_text};

const FILE_BYTES: usize = 8 * 1024 * 1024;
const FILE_CHARS: usize = 200_000;
const TOTAL_FILE_CHARS: usize = 400_000;
const LINK_BYTES: usize = 1024 * 1024;
const LINK_TIME: Duration = Duration::from_secs(10);

pub(super) fn client(timeout: Duration) -> reqwest::blocking::ClientBuilder {
    Client::builder()
        .no_proxy()
        .redirect(Policy::none())
        .retry(reqwest::retry::never())
        .timeout(timeout)
}

pub(super) fn bounded_body(mut response: impl Read, limit: usize) -> Result<Vec<u8>, ()> {
    let mut bytes = Vec::new();
    response.by_ref().take(limit as u64 + 1).read_to_end(&mut bytes).map_err(|_| ())?;
    (bytes.len() <= limit).then_some(bytes).ok_or(())
}

pub(super) fn http_url(raw: &str) -> Option<Url> {
    let url = Url::parse(raw).ok()?;
    (matches!(url.scheme(), "http" | "https")
        && url.host().is_some()
        && url.port_or_known_default() != Some(0)
        && url.username().is_empty()
        && url.password().is_none())
        .then_some(url)
}

fn file_text(file: &Value) -> ApiResult<(&str, String)> {
    let name = file["name"].as_str().filter(|s| !s.is_empty() && s.len() <= 512)
        .ok_or_else(|| ApiError::new(422, "附件文件名无效"))?;
    let ext = name.rsplit_once('.').map(|(_, ext)| ext.to_ascii_lowercase());
    let Some(ext @ ("txt" | "md" | "json" | "csv" | "ics" | "pdf")) = ext.as_deref() else {
        return Err(ApiError::new(422, "附件仅支持 txt、md、json、csv、ics 和 PDF"));
    };
    let encoded = file["content_base64"].as_str()
        .ok_or_else(|| ApiError::new(422, "附件缺少 Base64 内容"))?;
    if encoded.len() > FILE_BYTES.div_ceil(3) * 4 {
        return Err(ApiError::new(413, "单个附件不能超过 8 MiB"));
    }
    let bytes = STANDARD.decode(encoded).map_err(|_| ApiError::new(422, "附件 Base64 无效"))?;
    if bytes.len() > FILE_BYTES {
        return Err(ApiError::new(413, "单个附件不能超过 8 MiB"));
    }
    let text = if ext == "pdf" {
        crate::pdf_import::extract_assistant_text(&bytes)
            .map_err(|_| ApiError::new(422, "无法提取 PDF 文本，请检查文件或粘贴正文"))?
    } else {
        String::from_utf8(bytes).map_err(|_| ApiError::new(422, "文本附件须使用 UTF-8"))?
    };
    Ok((name, text))
}

pub(super) fn attachments(files: Option<&Value>) -> ApiResult<Vec<Value>> {
    let Some(files) = files else { return Ok(Vec::new()) };
    let files = files.as_array().filter(|f| f.len() <= 8)
        .ok_or_else(|| ApiError::new(422, "files 必须是数组，最多 8 个附件"))?;
    let mut remaining = TOTAL_FILE_CHARS;
    files.iter().map(|file| {
        let (name, text) = file_text(file)?;
        let mut chars = text.trim_start_matches('\u{feff}').chars();
        let text: String = chars.by_ref().take(remaining.min(FILE_CHARS)).collect();
        remaining -= text.chars().count();
        Ok(json!({"name": name, "text": text, "truncated": chars.next().is_some()}))
    }).collect()
}

pub(super) fn urls(message: &str) -> impl Iterator<Item = &str> {
    static URLS: LazyLock<Regex> = LazyLock::new(|| {
        Regex::new(r#"(?i)\bhttps?://[^\s<>"'，。！？、；：“”‘’（）【】《》]+"#).unwrap()
    });
    URLS.find_iter(message).map(|m| {
        let mut raw = m.as_str().trim_end_matches(['.', ',', ';', '!', '?', '}']);
        for (open, close) in [('(', ')'), ('[', ']')] {
            while raw.ends_with(close) && raw.matches(close).count() > raw.matches(open).count() {
                raw = raw.strip_suffix(close).unwrap();
            }
        }
        raw
    })
        .take(3)
}

fn public_ip(ip: IpAddr) -> bool {
    match ip {
        IpAddr::V4(ip) => !matches!(ip.octets(),
            [0 | 10 | 127 | 224..=255, ..] | [100, 64..=127, ..] | [169, 254, ..]
            | [172, 16..=31, ..] | [192, 0, 0 | 2, _] | [192, 88, 99, _]
            | [192, 168, ..] | [198, 18 | 19, ..] | [198, 51, 100, _] | [203, 0, 113, _]),
        IpAddr::V6(ip) => {
            let [first, second, ..] = ip.segments();
            (0x2000..0x4000).contains(&first)
                && !matches!(first, 0x2002 | 0x3ffe | 0x3fff)
                && !(first == 0x2001 && (second < 0x200 || second == 0xdb8))
        }
    }
}

pub(super) fn public_addresses(addrs: &[SocketAddr]) -> bool {
    !addrs.is_empty() && addrs.iter().all(|addr| public_ip(addr.ip()))
}

pub(super) fn public_host(url: &Url) -> bool {
    match url.host() {
        Some(url::Host::Ipv4(ip)) => public_ip(ip.into()),
        Some(url::Host::Ipv6(ip)) => public_ip(ip.into()),
        Some(url::Host::Domain(host)) => {
            let name = host.trim_end_matches('.');
            name.contains('.') && !["localhost", "local", "internal", "home.arpa", "onion"]
                .iter().any(|suffix| name == *suffix || name.ends_with(&format!(".{suffix}")))
        }
        None => false,
    }
}

fn fetch(raw: &str) -> Result<String, &'static str> {
    const BLOCKED: &str = "仅允许可公开访问的 HTTP/HTTPS 链接";
    const FAILED: &str = "链接请求失败或超时";
    let deadline = Instant::now() + LINK_TIME;
    let mut url = http_url(raw).filter(public_host).ok_or(BLOCKED)?;
    url.set_fragment(None);
    let mut builder = client(LINK_TIME);
    if let Some(domain) = url.domain() {
        let port = url.port_or_known_default().ok_or(BLOCKED)?;
        // The OS resolver is blocking. Keep DNS inside the link's deadline.
        let (send, recv) = mpsc::sync_channel(1);
        let host = domain.to_owned();
        std::thread::Builder::new().spawn(move || {
            let result = (host.as_str(), port).to_socket_addrs().map(|addrs| addrs.collect::<Vec<_>>());
            let _ = send.send(result);
        }).map_err(|_| FAILED)?;
        let addresses = recv.recv_timeout(deadline.saturating_duration_since(Instant::now()))
            .map_err(|_| FAILED)?.map_err(|_| FAILED)?;
        if !public_addresses(&addresses) {
            return Err(BLOCKED);
        }
        // Keep the original hostname for Host and TLS, and connect only to the vetted IPs.
        builder = builder.resolve_to_addrs(domain, &addresses);
    }
    let client = builder.build().map_err(|_| FAILED)?;
    let remaining = deadline.checked_duration_since(Instant::now()).ok_or(FAILED)?;
    let response = client.get(url).timeout(remaining).send().map_err(|_| FAILED)?;
    if !response.status().is_success() {
        return Err("链接未返回成功状态（重定向也会被拒绝）");
    }
    let mime = response.headers().get(reqwest::header::CONTENT_TYPE)
        .and_then(|v| v.to_str().ok()).unwrap_or("")
        .split(';').next().unwrap_or("").trim().to_ascii_lowercase();
    if !matches!(mime.as_str(), "text/plain" | "text/html" | "application/json") {
        return Err("链接仅支持 HTML、纯文本和 JSON");
    }
    let bytes = bounded_body(response, LINK_BYTES).map_err(|_| "链接读取失败或超过 1 MiB")?;
    let text = String::from_utf8_lossy(&bytes);
    if mime == "text/html" {
        static HIDDEN: LazyLock<Regex> = LazyLock::new(|| {
            Regex::new(r"(?is)<!--.*?-->|<script\b[^>]*>.*?</script\s*>|<style\b[^>]*>.*?</style\s*>").unwrap()
        });
        static TAGS: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"(?s)<[^>]*>").unwrap());
        let visible = HIDDEN.replace_all(&text, " ");
        return Ok(TAGS.replace_all(&visible, " ").chars().take(20_000).collect());
    }
    Ok(text.chars().take(20_000).collect())
}

pub(super) fn links(message: &str, secrets: &[&str]) -> Vec<Value> {
    urls(message).map(|url| {
        if secrets.iter().any(|key| !key.is_empty() && url.contains(key)) {
            return json!({"error": "链接含本机凭据，请粘贴正文"});
        }
        match fetch(url) {
            Ok(text) => json!({"url": redact_text(url, secrets), "text": text}),
            Err(error) => json!({"url": redact_text(url, secrets), "error": format!("{error}，请粘贴正文")}),
        }
    }).collect()
}
