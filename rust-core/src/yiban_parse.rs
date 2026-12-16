//! Offline parser for user-provided 易班优课 list HTML. No network or answer pages.
use chrono::{NaiveDate, NaiveDateTime};
use regex::Regex;
use serde_json::{Value, json};
use std::{collections::HashSet, sync::LazyLock};

const MAX_HTML: usize = 4 * 1024 * 1024;
const BASE: &str = "https://www.yooc.me";

#[derive(Debug, PartialEq, Eq)]
pub enum ParseError {
    TooLarge,
    InvalidGroup,
    InvalidCourse,
}

impl std::fmt::Display for ParseError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str(match self {
            Self::TooLarge => "列表 HTML 文件过大",
            Self::InvalidGroup => "课程群 ID 必须是数字",
            Self::InvalidCourse => "缺少有效的课程名",
        })
    }
}
impl std::error::Error for ParseError {}

macro_rules! re {
    ($pattern:literal) => {{
        static RE: LazyLock<Regex> = LazyLock::new(|| Regex::new($pattern).unwrap());
        &*RE
    }};
}

fn entity(s: &str) -> String {
    re!(r"&(#x[0-9a-fA-F]{1,6}|#[0-9]{1,7}|amp|lt|gt|quot|apos|nbsp);")
        .replace_all(s, |c: &regex::Captures| {
            let v = &c[1];
            let ch = match v {
                "amp" => Some('&'),
                "lt" => Some('<'),
                "gt" => Some('>'),
                "quot" => Some('"'),
                "apos" => Some('\''),
                "nbsp" => Some(' '),
                _ if v.starts_with("#x") => u32::from_str_radix(&v[2..], 16)
                    .ok()
                    .and_then(char::from_u32),
                _ => v[1..].parse::<u32>().ok().and_then(char::from_u32),
            };
            ch.filter(|x| !x.is_control())
                .map(|x| x.to_string())
                .unwrap_or_default()
        })
        .into_owned()
}
fn plain(s: &str) -> String {
    let stripped = re!(r"(?is)<!--.*?-->|<[^>]*>").replace_all(s, " ");
    entity(&stripped)
        .split_whitespace()
        .collect::<Vec<_>>()
        .join(" ")
}
fn val(rx: &Regex, s: &str) -> String {
    rx.captures(s).map(|c| plain(&c[1])).unwrap_or_default()
}
fn iso(s: &str) -> Option<String> {
    NaiveDateTime::parse_from_str(s, "%Y.%m.%d %H:%M")
        .ok()
        .map(|d| d.format("%Y-%m-%dT%H:%M:%S+08:00").to_string())
}
fn status(s: &str) -> &'static str {
    match s.trim_matches(|c: char| c.is_whitespace() || matches!(c, '【' | '】' | '[' | ']')) {
        "已提交" | "已交" | "已提交作业" | "考试已提交" | "已交卷" => "done",
        "未提交" | "未交" | "未提交作业" | "未交卷" | "未参加" => "todo",
        _ => "unknown",
    }
}

/// Only reads list metadata. Does not follow any links or inspect answers.
/// Empty / unrecognized listings emit no rows; these are incremental imports, never snapshots.
pub fn parse(html: &str, course: &str, group_id: &str) -> Result<Vec<Value>, ParseError> {
    if html.len() > MAX_HTML {
        return Err(ParseError::TooLarge);
    }
    if group_id.is_empty() || group_id.len() > 20 || !group_id.bytes().all(|c| c.is_ascii_digit()) {
        return Err(ParseError::InvalidGroup);
    }
    let course = course.trim();
    if course.is_empty() || course.chars().count() > 200 || course.chars().any(char::is_control) {
        return Err(ParseError::InvalidCourse);
    }
    // Discard page sections that can contain text or HTML unrelated to the rendered list.
    let excluded = re!(
        r"(?is)<!--.*?-->|<script\b[^>]*>.*?</script\s*>|<style\b[^>]*>.*?</style\s*>|<template\b[^>]*>.*?</template\s*>|<textarea\b[^>]*>.*?</textarea\s*>"
    );
    let html = excluded.replace_all(html, "");
    let mut out = Vec::new();
    let mut seen = HashSet::new();
    for li in re!(r"(?is)<li\b([^>]*)>(.*?)</li\s*>").captures_iter(&html) {
        let (attrs, block) = (&li[1], &li[2]);
        let explicit = val(
            re!(r#"(?is)<span\b[^>]*\bclass\s*=\s*["']status["'][^>]*>(.*?)</span\s*>"#),
            block,
        );
        let (kind, id, title, start, due, hint, url) = if let Some(ex) =
            re!(r#"(?i)(?:^|\s)data-exam-id\s*=\s*["']([0-9]{1,20})["']"#).captures(attrs)
        {
            let title = val(
                re!(r#"(?is)<p\b[^>]*\btitle\s*=\s*["']([^"']*)["']"#),
                block,
            );
            let period = re!(r#"(?is)<p\b[^>]*\bclass\s*=\s*["']bgc[^"']*["'][^>]*>(.*?)</p\s*>"#)
                .captures_iter(block).find_map(|p| {
                    let text = plain(&p[1]);
                    let m = re!(r"([0-9]{4}\.[0-9]{2}\.[0-9]{2} [0-9]{2}:[0-9]{2})\s*[-–至]\s*([0-9]{4}\.[0-9]{2}\.[0-9]{2} [0-9]{2}:[0-9]{2})").captures(&text)?;
                    Some((iso(&m[1])?, iso(&m[2])?))
                });
            let (start, due) = match period {
                Some((a, b)) if a <= b => (Some(a), Some(b)),
                _ => (None, None),
            };
            (
                "exam",
                format!("exam:{group_id}:{}", &ex[1]),
                title,
                start,
                due,
                None,
                format!("{BASE}/group/{group_id}/exams"),
            )
        } else {
            let title = val(
                re!(r#"(?is)<p\b[^>]*\bclass\s*=\s*["']hw-title["'][^>]*>(.*?)</p\s*>"#),
                block,
            );
            if title.is_empty() {
                continue;
            }
            let Some(ln) = re!(r#"(?i)<a\b[^>]*\s+href\s*=\s*["'](?:https://(?:www\.)?yooc\.me)?/?group/([0-9]{1,20})/homework/([0-9]{1,20})/detail["']"#)
                .captures(block) else { continue };
            if &ln[1] != group_id {
                continue;
            }
            let number = &ln[2];
            let flow = val(
                re!(r#"(?is)<p\b[^>]*\bclass\s*=\s*["']flow["'][^>]*>(.*?)</p\s*>"#),
                block,
            );
            let date = re!(
                r"截止时间\s*[:：]\s*([0-9]{4}\.[0-9]{2}\.[0-9]{2})(?:[ \t]+([0-9]{2}:[0-9]{2}))?"
            )
            .captures(&flow);
            let due = date.as_ref().and_then(|m| {
                m.get(2)
                    .and_then(|clock| iso(&format!("{} {}", &m[1], clock.as_str())))
            });
            let hint = date.as_ref().filter(|m| m.get(2).is_none()).and_then(|m| {
                NaiveDate::parse_from_str(&m[1], "%Y.%m.%d")
                    .ok()
                    .map(|d| d.to_string())
            });
            (
                "homework",
                format!("hw:{group_id}:{number}"),
                title,
                None,
                due,
                hint,
                format!("{BASE}/group/{group_id}/homework/{number}/detail"),
            )
        };
        if title.is_empty() || title.chars().count() > 500 || !seen.insert(id.clone()) {
            continue;
        }
        out.push(json!({
            "source":"yiban", "native_id":id, "type":kind, "title":title, "course":course,
            "status": status(&explicit), "start_at": start, "due_at":due, "due_date_hint": hint,
            "url":url, "url_kind":if kind == "exam" { "notice" } else { "detail" },
            "source_state":"ok"
        }));
    }
    Ok(out)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn metadata_only_and_date_only() {
        let html = r#"<li><p class="hw-title">函数 &amp; 图像</p><p class="flow">截止时间：2026.12.31</p>
         <span class="status">已过期</span><textarea>已提交</textarea>
         <a href="/group/5/homework/7/detail">打开</a></li>
         <li><p class="hw-title">练习 2</p><p class="flow">截止时间：2026.12.31 09:25</p>
         <span class="status">【已提交】</span><a href="https://www.yooc.me/group/5/homework/8/detail">打开</a></li>"#;
        let rows = parse(html, "数学", "5").unwrap();
        assert_eq!(rows.len(), 2);
        assert_eq!(rows[0]["title"], "函数 & 图像");
        assert_eq!(rows[0]["native_id"], "hw:5:7");
        assert_eq!(rows[0]["status"], "unknown");
        assert_eq!(rows[0]["due_date_hint"], "2026-12-31");
        assert!(rows[0]["due_at"].is_null());
        assert_eq!(rows[1]["status"], "done");
        assert_eq!(rows[1]["due_at"], "2026-12-31T09:25:00+08:00");
    }
    #[test]
    fn no_exam_detail_link_or_untrusted_homework_link() {
        let html = r#"<li data-exam-id="7"><p title="期末"></p>
          <span class="status">已结束</span><p class="bgc1">2026.12.20 08:00 - 2026.12.20 09:00</p>
          <a href="/group/5/exam/7/detail">详情</a></li>
          <li><p class="hw-title">错误课程</p><a href="/group/6/homework/2/detail"></a></li>
          <li><p class="hw-title">外链</p><a href="https://invalid.example/group/5/homework/2/detail"></a></li>"#;
        let rows = parse(html, "数学", "5").unwrap();
        assert_eq!(rows.len(), 1);
        assert_eq!(rows[0]["url"], "https://www.yooc.me/group/5/exams");
        assert_eq!(rows[0]["status"], "unknown");
        assert_eq!(rows[0]["start_at"], "2026-12-20T08:00:00+08:00");
        assert_eq!(parse(html, "数学", "../5"), Err(ParseError::InvalidGroup));
    }
}
