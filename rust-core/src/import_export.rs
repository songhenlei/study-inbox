use std::fmt::Write as _;
use std::path::Path;
use std::sync::LazyLock;
use std::time::Duration;

use chrono::{Datelike, Days, FixedOffset, Local, NaiveDate, NaiveTime, TimeZone, Utc};
use regex::Regex;
use rusqlite::{Connection, OpenFlags};
use serde_json::{Value, json};
use sha1::{Digest, Sha1};
use tiny_http::{Method, Response};

use crate::{Reply, Result, error, field, json as json_reply};

static DEADLINE: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(concat!(
        r"(?P<label>(?:截止(?:时间|日期)?[为至到]?|请于)[ \t：:]*)?",
        r"(?P<day>\d{4}-\d{1,2}-\d{1,2}|(?:\d{4}年)?\d{1,2}月\d{1,2}日|今天|明天|后天|下?周[一二三四五六日天])",
        r"(?:(?:T|[ \t]*)(?P<hour>\d{1,2})[:：](?P<minute>\d{2})",
        r"(?::(?P<second>\d{2})(?:\.\d+)?)?(?P<zone>Z|[+-]\d{2}:\d{2})?)?"
    )).unwrap()
});
static ACTION: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r"^[ \t]*[（(]?(?:之前|前)?[ \t]*(?:提交|完成|截止)[)）]?").unwrap()
});
static SUBMIT: LazyLock<Regex> = LazyLock::new(|| {
    // Rust's regex crate has no lookahead; the whitespace check is done below.
    Regex::new(r"^[ \t]*[（(]?(?:之前|前)?[ \t]*交").unwrap()
});
static COURSE: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(concat!(
        r"(?:课程[：:][ \t]*)?《(?P<book>[^》\n]+)》",
        r"|课程[：:][ \t]*(?:(?P<long>[^，,；;\r\n]+)(?P<end>[，,；;\r\n])|(?P<short>[^\s，,；;]+))"
    ))
    .unwrap()
});
static HOMEWORK: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r"作业|练习|习题|提交\s*实验报告").unwrap());
static TITLE_LABEL: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r"(?:作业|考试|通知)\s*[：:]").unwrap());
static SPACE: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"\s+").unwrap());
static ISO: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(concat!(
        r"\A(?P<date>[0-9]{4}-[0-9]{2}-[0-9]{2})[T ](?P<h>[0-9]{2}):(?P<m>[0-9]{2})",
        r"(?::(?P<s>[0-9]{2})(?:\.[0-9]+)?)?(?P<zone>Z|[+-][0-9]{2}:[0-9]{2})?\z",
    ))
    .unwrap()
});

fn beijing() -> FixedOffset {
    FixedOffset::east_opt(8 * 3600).expect("UTC+08:00 is a valid fixed offset")
}

pub(crate) fn normalize_due(value: &str) -> Option<String> {
    let caps = ISO.captures(value)?;
    let day = NaiveDate::parse_from_str(&caps["date"], "%Y-%m-%d").ok()?;
    if day.year() < 1 {
        return None;
    }
    let naive = day.and_time(NaiveTime::from_hms_opt(
        caps["h"].parse().ok()?,
        caps["m"].parse().ok()?,
        caps.name("s")
            .map(|s| s.as_str())
            .unwrap_or("00")
            .parse()
            .ok()?,
    )?);
    let normalized = if let Some(zone) = caps.name("zone") {
        let zone = zone.as_str();
        let offset = if zone == "Z" {
            0
        } else {
            let hours: i32 = zone.get(1..3)?.parse().ok()?;
            let minutes: i32 = zone.get(4..6)?.parse().ok()?;
            let sign = if zone.starts_with('-') { -1 } else { 1 };
            sign * (hours * 3600 + minutes * 60)
        };
        FixedOffset::east_opt(offset)?
            .from_local_datetime(&naive)
            .single()?
            .with_timezone(&beijing())
            .naive_local()
    } else {
        naive
    };
    (1..=9999)
        .contains(&normalized.year())
        .then(|| normalized.format("%Y-%m-%dT%H:%M:%S").to_string())
}

// Python json.dumps uses ensure_ascii=True and inserts spaces after commas.
// Keep that byte representation so draft IDs still find existing manual items.
fn python_json_string(out: &mut String, text: &str) {
    out.push('"');
    for unit in text.encode_utf16() {
        match unit {
            0x22 => out.push_str(r#"\""#),
            0x5c => out.push_str(r"\\"),
            0x08 => out.push_str(r"\b"),
            0x09 => out.push_str(r"\t"),
            0x0a => out.push_str(r"\n"),
            0x0c => out.push_str(r"\f"),
            0x0d => out.push_str(r"\r"),
            0x20..=0x7e => out.push(char::from_u32(u32::from(unit)).expect("ASCII")),
            _ => write!(out, "\\u{unit:04x}").expect("writing to String cannot fail"),
        }
    }
    out.push('"');
}

pub(crate) fn make_id(source: &str, title: &str, course: Option<&str>, kind: &str) -> String {
    let mut value = String::from("[");
    for (i, text) in [source, title, course.unwrap_or_default(), kind]
        .iter()
        .enumerate()
    {
        if i > 0 {
            value.push_str(", ");
        }
        python_json_string(&mut value, text);
    }
    value.push(']');
    format!("{:x}", Sha1::digest(value.as_bytes()))[..12].to_owned()
}

fn action_end(tail: &str) -> Option<usize> {
    ACTION.find(tail).map(|action| action.end()).or_else(|| {
        let m = SUBMIT.find(tail)?;
        tail[m.end()..]
            .chars()
            .next()
            .is_none_or(char::is_whitespace)
            .then(|| m.end())
    })
}

fn localized_uint(text: &str) -> Option<u32> {
    // Unicode Nd characters are grouped into runs of ascending sets of ten.
    // Python int() accepts those characters, not just ASCII/full-width digits.
    static DECIMAL: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"\A\p{Nd}\z").unwrap());
    let decimal = |ch: char| DECIMAL.is_match(ch.encode_utf8(&mut [0; 4]));
    text.chars().try_fold(0u32, |acc, ch| {
        let digit = if let Some(digit) = ch.to_digit(10) {
            digit
        } else if decimal(ch) {
            let code = ch as u32;
            let mut first = code;
            while first
                .checked_sub(1)
                .and_then(char::from_u32)
                .is_some_and(decimal)
            {
                first -= 1;
            }
            (code - first) % 10
        } else {
            return None;
        };
        acc.checked_mul(10)?.checked_add(digit)
    })
}

fn parse_day(word: &str, today: NaiveDate) -> Option<NaiveDate> {
    if word.contains('-') {
        let mut fields = word.split('-');
        let year = localized_uint(fields.next()?)? as i32;
        let month = localized_uint(fields.next()?)?;
        let day = localized_uint(fields.next()?)?;
        return (year > 0)
            .then(|| NaiveDate::from_ymd_opt(year, month, day))
            .flatten();
    }
    if word.contains('月') {
        let (year, rest) = if let Some((year, rest)) = word.split_once('年') {
            (localized_uint(year)? as i32, rest)
        } else {
            (today.year(), word)
        };
        let (month, rest) = rest.split_once('月')?;
        let day = rest.strip_suffix('日')?;
        return (year > 0)
            .then(|| NaiveDate::from_ymd_opt(year, localized_uint(month)?, localized_uint(day)?))
            .flatten();
    }
    match word {
        "今天" => Some(today),
        "明天" => today.checked_add_days(Days::new(1)),
        "后天" => today.checked_add_days(Days::new(2)),
        _ => {
            let day = match word.chars().last()? {
                '一' => 0,
                '二' => 1,
                '三' => 2,
                '四' => 3,
                '五' => 4,
                '六' => 5,
                '日' | '天' => 6,
                _ => return None,
            };
            let offset = day - i64::from(today.weekday().num_days_from_monday())
                + if word.starts_with('下') { 7 } else { 0 };
            today.checked_add_signed(chrono::TimeDelta::days(offset))
        }
    }
}

pub(crate) fn parse_paste(raw: &str, today: NaiveDate) -> Value {
    let mut text = raw.to_owned();
    let mut course = None;
    if let Some(caps) = COURSE.captures(&text) {
        let whole = caps.get(0).unwrap();
        let end = caps.name("end").map_or(whole.end(), |m| m.start());
        course = caps
            .name("book")
            .or_else(|| caps.name("long"))
            .or_else(|| caps.name("short"))
            .map(|m| m.as_str().trim().to_owned());
        text.replace_range(whole.start()..end, " ");
    }

    let kind = if text.contains("考试") {
        "exam"
    } else if HOMEWORK.is_match(&text) {
        "homework"
    } else {
        "notice"
    };

    let mut first = None;
    let mut preferred = None;
    let mut last_end = 0;
    for captures in DEADLINE.captures_iter(&text) {
        let whole = captures.get(0).unwrap();
        // Do not re-match text consumed by a prior match's action.
        if whole.start() < last_end {
            continue;
        }
        let action = action_end(&text[whole.end()..]);
        last_end = whole.end() + action.unwrap_or(0);
        if captures.name("label").is_some() || action.is_some() {
            preferred = Some((captures, last_end));
            break;
        }
        if first.is_none() {
            first = Some((captures, last_end));
        }
    }
    let mut due = None;
    let mut hint = None;
    if let Some((caps, end)) = preferred.or(first) {
        if let Some(day) = parse_day(&caps["day"], today).filter(|d| (1..=9999).contains(&d.year()))
        {
            let day = day.format("%Y-%m-%d").to_string();
            if let Some(h) = caps.name("hour") {
                let h = localized_uint(h.as_str());
                let m = localized_uint(&caps["minute"]);
                let s = caps
                    .name("second")
                    .map_or(Some(0), |sec| localized_uint(sec.as_str()));
                if let (Some(h), Some(m), Some(s)) = (h, m, s) {
                    let zone = caps.name("zone").map_or("", |m| m.as_str());
                    due = normalize_due(&format!("{day}T{h:02}:{m:02}:{s:02}{zone}"));
                }
            }
            if due.is_none() {
                hint = Some(day);
            }
        }
        let mut before = text[..caps.get(0).unwrap().start()].trim_end();
        let mut after = text[end..].trim_start();
        if let Some(without) = before.strip_suffix(['（', '(']) {
            before = without;
            after = after.trim_start_matches(['）', ')']);
        }
        text = format!("{before} {after}");
    }

    let first_line = text
        .split([
            '\n', '\r', '\u{000b}', '\u{000c}', '\u{001c}', '\u{001d}', '\u{001e}', '\u{0085}',
            '\u{2028}', '\u{2029}',
        ])
        .map(|line| {
            SPACE
                .replace_all(line, " ")
                .trim_matches([' ', '，', ',', '；', ';', '。', '-', '—', '/'])
                .to_owned()
        })
        .find(|line| !line.is_empty())
        .unwrap_or_default();
    let cleaned = TITLE_LABEL.replace_all(&first_line, " ");
    let mut title = cleaned.trim_matches([' ', '：', ':']);
    if title.is_empty() {
        title = first_line.trim_matches([' ', '：', ':']);
    }
    if title.is_empty() {
        title = "未命名事项";
    }
    let id = make_id("manual", title, course.as_deref(), kind);
    let timestamp = Utc::now()
        .with_timezone(&beijing())
        .format("%Y-%m-%dT%H:%M:%S")
        .to_string();
    json!({
        "id": id, "source": "manual", "native_id": null, "type": kind,
        "title": title, "course": course, "start_at": null, "due_at": due, "due_date_hint": hint,
        "status": "unknown", "url": null, "url_kind": "none", "source_state": "manual",
        "last_synced_at": null, "confirmed_at": null,
        "created_at": &timestamp, "updated_at": &timestamp,
    })
}

fn escape_ics(s: &str) -> String {
    s.replace("\r\n", "\n")
        .replace('\r', "\n")
        .replace('\\', r"\\")
        .replace(';', r"\;")
        .replace(',', r"\,")
        .replace('\n', r"\n")
}

fn ics_body(db: &Connection, now_stamp: &str) -> Result<String> {
    let mut body = String::from(
        "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//Study Inbox//CN\r\nCALSCALE:GREGORIAN\r\nX-WR-CALNAME:课帆 CourseSail\r\n",
    );
    let mut stmt = db.prepare(
        "WITH hidden AS (
             SELECT kind, ref FROM ignored WHERE kind IN ('task','course')
             UNION SELECT kind, ref FROM deleted WHERE kind IN ('task','course')
         )
         SELECT id, title, course, source, url, due_at FROM tasks t
         WHERE due_at IS NOT NULL AND status IS NOT 'done'
           AND NOT EXISTS (SELECT 1 FROM hidden WHERE kind='task' AND ref=t.id)
           AND NOT EXISTS (
               SELECT 1 FROM hidden WHERE kind='course'
                AND ref=coalesce(t.source,'None') || '|' || coalesce(t.course,'None'))
         ORDER BY due_at, id",
    )?;
    let mut rows = stmt.query([])?;
    while let Some(row) = rows.next()? {
        let due = row.get::<_, String>(5)?;
        let Some(due) = normalize_due(&due) else {
            continue;
        };
        let stamp = due.replace(['-', ':'], "");
        let id = escape_ics(&row.get::<_, String>(0)?);
        let title = escape_ics(&row.get::<_, String>(1)?);
        let course = row.get::<_, Option<String>>(2)?;
        let source = row.get::<_, Option<String>>(3)?.unwrap_or_default();
        let url = row.get::<_, Option<String>>(4)?.unwrap_or_default();
        let summary = if let Some(course) = course.filter(|s| !s.is_empty()) {
            format!("{title}（{}）", escape_ics(&course))
        } else {
            title
        };
        write!(
            body,
            "BEGIN:VEVENT\r\nUID:{id}@study-inbox.local\r\nDTSTAMP:{now_stamp}\r\nDTSTART;TZID=Asia/Shanghai:{stamp}\r\nSUMMARY:{summary}\r\nDESCRIPTION:{} · {}\r\n",
            escape_ics(&source),
            escape_ics(&url)
        )?;
        if !url.is_empty() && !url.contains(['\r', '\n']) {
            write!(body, "URL:{url}\r\n")?;
        }
        write!(
            body,
            "BEGIN:VALARM\r\nTRIGGER:-PT24H\r\nACTION:DISPLAY\r\nDESCRIPTION:{summary}\r\nEND:VALARM\r\nEND:VEVENT\r\n"
        )?;
    }
    body.push_str("END:VCALENDAR\r\n");
    Ok(body)
}

pub(crate) fn matches(method: &Method, path: &str) -> bool {
    matches!(
        (method, path),
        (&Method::Post, "/api/import/paste") | (&Method::Get, "/api/export/ics")
    )
}

pub(crate) fn route(db: &Path, method: &Method, path: &str, body: &[u8]) -> Option<Reply> {
    if !matches(method, path) {
        return None;
    }
    if *method == Method::Post {
        let draft = serde_json::from_slice::<Value>(body).ok().and_then(|v| {
            v.get("text")
                .and_then(Value::as_str)
                .map(|s| parse_paste(s, Local::now().date_naive()))
        });
        return Some(match draft {
            Some(draft) => json_reply(json!({ "draft": draft }).to_string().into_bytes()),
            None => error(422, "Expected an object with a text string"),
        });
    }
    let result = (|| -> Result<String> {
        let conn = Connection::open_with_flags(db, OpenFlags::SQLITE_OPEN_READ_ONLY)?;
        conn.busy_timeout(Duration::from_secs(5))?;
        let stamp = Utc::now().format("%Y%m%dT%H%M%SZ").to_string();
        ics_body(&conn, &stamp)
    })();
    Some(match result {
        Ok(ics) => Response::from_data(ics.into_bytes())
            .with_header(field("Content-Type", "text/calendar; charset=utf-8"))
            .with_header(field(
                "Content-Disposition",
                "attachment; filename=\"study-inbox.ics\"",
            )),
        Err(err) => {
            eprintln!("iCalendar export failed: {err}");
            error(503, "日历导出失败")
        }
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn pasted_notices_keep_title_course_deadline_and_kind() {
        let today = NaiveDate::from_ymd_opt(2026, 12, 14).unwrap();
        type Case<'a> = (
            &'a str,
            &'a str,
            &'a str,
            Option<&'a str>,
            Option<&'a str>,
            Option<&'a str>,
        );
        let examples: [Case<'_>; 22] = [
            (
                "高数作业：12月20日 23:59 前提交",
                "高数",
                "homework",
                Some("2026-12-20T23:59:00"),
                None,
                None,
            ),
            (
                "第3章 作业 12月18日 23:59",
                "第3章 作业",
                "homework",
                Some("2026-12-18T23:59:00"),
                None,
                None,
            ),
            (
                "《大学物理》实验报告 12月19日 截止",
                "实验报告",
                "notice",
                None,
                Some("2026-12-19"),
                Some("大学物理"),
            ),
            (
                "明天交材料",
                "交材料",
                "notice",
                None,
                Some("2026-12-15"),
                None,
            ),
            (
                "高数考试 12月22日 09:00",
                "高数考试",
                "exam",
                Some("2026-12-22T09:00:00"),
                None,
                None,
            ),
            (
                "第二章练习 2026-12-18",
                "第二章练习",
                "homework",
                None,
                Some("2026-12-18"),
                None,
            ),
            (
                "12月20日前提交 实验报告",
                "实验报告",
                "homework",
                None,
                Some("2026-12-20"),
                None,
            ),
            (
                "明天 交 英语作业",
                "英语作业",
                "homework",
                None,
                Some("2026-12-15"),
                None,
            ),
            (
                "《大学物理》期末考试 12月22日 09:00",
                "期末考试",
                "exam",
                Some("2026-12-22T09:00:00"),
                None,
                Some("大学物理"),
            ),
            (
                "课程：高数，第三章作业 截止：12月19日 18:00",
                "第三章作业",
                "homework",
                Some("2026-12-19T18:00:00"),
                None,
                Some("高数"),
            ),
            (
                "截止时间：12月21日 15:30 数据结构作业",
                "数据结构作业",
                "homework",
                Some("2026-12-21T15:30:00"),
                None,
                None,
            ),
            (
                "课程：大学英语\n口语考试\n12月18日 9：30截止",
                "口语考试",
                "exam",
                Some("2026-12-18T09:30:00"),
                None,
                Some("大学英语"),
            ),
            (
                "《高数》作业：12月20日",
                "作业",
                "homework",
                None,
                Some("2026-12-20"),
                Some("高数"),
            ),
            (
                "课程：Linear Algebra，练习（明天截止）",
                "练习",
                "homework",
                None,
                Some("2026-12-15"),
                Some("Linear Algebra"),
            ),
            (
                "今天的作业 明天 23:00 截止",
                "今天的作业",
                "homework",
                Some("2026-12-15T23:00:00"),
                None,
                None,
            ),
            (
                "作文 请于2026年12月19日 21:30 前完成",
                "作文",
                "notice",
                Some("2026-12-19T21:30:00"),
                None,
                None,
            ),
            (
                "化学作业 截止：2026-02-30",
                "化学作业",
                "homework",
                None,
                None,
                None,
            ),
            (
                "交互设计练习 明天 20:00 前完成",
                "交互设计练习",
                "homework",
                Some("2026-12-15T20:00:00"),
                None,
                None,
            ),
            ("提交材料清单", "提交材料清单", "notice", None, None, None),
            ("乱写一行", "乱写一行", "notice", None, None, None),
            (
                "课程：物理\n考试截止到٢月٢٠日２：４１",
                "考试",
                "exam",
                Some("2026-02-20T02:41:00"),
                None,
                Some("物理"),
            ),
            (
                "作业：下周三 21:30Z",
                "作业",
                "homework",
                Some("2026-12-24T05:30:00"),
                None,
                None,
            ),
        ];
        for (text, title, kind, due, hint, course) in examples {
            let draft = parse_paste(text, today);
            assert_eq!(draft["title"], title, "{text}");
            assert_eq!(draft["type"], kind, "{text}");
            assert_eq!(draft["due_at"], json!(due), "{text}");
            assert_eq!(draft["due_date_hint"], json!(hint), "{text}");
            assert_eq!(draft["course"], json!(course), "{text}");
            assert_eq!(draft["source"], "manual", "{text}");
            assert_eq!(draft["status"], "unknown", "{text}");
        }
    }

    #[test]
    fn normalized_dates_and_existing_python_draft_keys() {
        assert_eq!(
            normalize_due("2026-12-31 23:59Z").as_deref(),
            Some("2027-01-01T07:59:00")
        );
        assert_eq!(
            normalize_due("2027-01-01T00:01:02.123456789+09:00").as_deref(),
            Some("2026-12-31T23:01:02")
        );
        assert_eq!(normalize_due("2026-12-18"), None);
        assert_eq!(normalize_due("2026-02-30T23:59:00"), None);
        assert_eq!(normalize_due("9999-12-31T23:59:00Z"), None);
        assert_eq!(make_id("manual", "高数", None, "homework"), "3d48a443b33d");
        assert_eq!(
            make_id(
                "manual",
                "第3章 \"复习\" 🐉\n\\",
                Some("大学物理"),
                "notice"
            ),
            "cf87d87643c5"
        );
    }

    #[test]
    fn export_uses_only_visible_exact_dated_incomplete_items_and_escapes_fields() -> Result<()> {
        let db = Connection::open_in_memory()?;
        db.execute_batch(
            "CREATE TABLE tasks(id TEXT, title TEXT, course TEXT, source TEXT, url TEXT, due_at TEXT, status TEXT);
             CREATE TABLE ignored(kind TEXT,ref TEXT);
             CREATE TABLE deleted(kind TEXT,ref TEXT);
             INSERT INTO ignored VALUES('task','ignored'),('course','manual|Other');
             INSERT INTO deleted VALUES('task','deleted');
             INSERT INTO tasks VALUES
             ('good','数据;结构,\n作业','高数','manual','https://example.invalid/u','2030-01-01T00:00:00','unknown'),
             ('danger','标题\r\nSUMMARY:injected',NULL,'manual','https://example.invalid/\r\nSUMMARY:injected','2030-01-01T00:40Z','todo'),
             ('ignored','ignored',NULL,'manual',NULL,'2030-01-01T12:00:00','todo'),
             ('course-hidden','course-hidden','Other','manual',NULL,'2030-01-01T12:00:00','todo'),
             ('deleted','deleted',NULL,'manual',NULL,'2030-01-01T12:00:00','todo'),
             ('date-only','date-only',NULL,'manual',NULL,'2030-01-01','todo'),
             ('hint-only','hint-only',NULL,'manual',NULL,NULL,'todo'),
             ('done','done',NULL,'manual',NULL,'2030-01-01T12:00:00','done');",
        )?;
        let body = ics_body(&db, "20261216T000000Z")?;
        assert_eq!(body.matches("BEGIN:VEVENT").count(), 2);
        assert_eq!(body.matches("\r\nURL:").count(), 1);
        assert!(body.contains("DTSTART;TZID=Asia/Shanghai:20300101T084000\r\n"));
        assert!(body.contains("SUMMARY:数据\\;结构\\,\\n作业（高数）\r\n"));
        assert!(body.contains("SUMMARY:标题\\nSUMMARY:injected\r\n"));
        assert!(body.ends_with("END:VCALENDAR\r\n"));
        Ok(())
    }

    #[test]
    fn route_dispatch_is_pinned_to_method_and_validates_paste_body() {
        let db = Path::new("not-opened-for-paste.sqlite3");
        assert!(route(db, &Method::Get, "/api/import/paste", b"").is_none());
        assert_eq!(
            route(db, &Method::Post, "/api/import/paste", br#"{"text":null}"#)
                .unwrap()
                .status_code()
                .0,
            422
        );
    }
}
