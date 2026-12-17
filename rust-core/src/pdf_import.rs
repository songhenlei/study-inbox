//! Read-only timetable extraction and atomic replacement of imported rows.

use std::collections::{HashMap, HashSet};
use std::path::Path;
use std::sync::LazyLock;
use std::time::Duration;

use regex::Regex;
use rusqlite::{Connection, TransactionBehavior, params};
use serde_json::{Map, Value, json};
use unicode_normalization::UnicodeNormalization;

type Row = Map<String, Value>;
type InputResult<T> = std::result::Result<T, String>;
type RouteResult<T> = std::result::Result<T, (u16, String)>;

pub const MAX_BODY: usize = 10 * 1024 * 1024;
const TOO_LARGE: &str = "导入内容过大，请使用小于 10 MB 的课表";
const MAX_ROWS: usize = 1000;
const ROW_COUNT: &str = "请提供 1–1000 条课表记录";
const JSON_INVALID: &str = "课表 JSON 格式有误";
const ROOM_KEYS: [&str; 4] = ["场地", "教室", "地点", "上课地点"];
const TEACHER_KEYS: [&str; 3] = ["教师", "任课教师", "老师"];
static DAY: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r"^(?:星期|礼拜|周)\s*([一二三四五六日天1-7])").unwrap());
static PERIOD: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r"\(\s*(?:第\s*)?([0-9]{1,2})(?:\s*[-~至—–]\s*([0-9]{1,2}))?\s*节\s*\)").unwrap()
});
static WEEK: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r"^第?([0-9]{1,2})(?:[-~至—–]([0-9]{1,2}))?周?(?:\(([单双])周?\)|([单双])周?)?$")
        .unwrap()
});
static WEEK_FRAGMENT: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r"^[0-9\s第每周单双(),、;~至—–-]+$").unwrap());
static LABEL: LazyLock<Regex> = LazyLock::new(|| {
    let names = ROOM_KEYS
        .into_iter()
        .chain(TEACHER_KEYS)
        .map(|key| {
            key.chars()
                .map(|c| c.to_string())
                .collect::<Vec<_>>()
                .join(r"\s*")
        })
        .collect::<Vec<_>>()
        .join("|");
    // Match the space itself rather than requiring a lookbehind.
    Regex::new(&format!(r"(?:/\s*|\s)({names})\s*:")).unwrap()
});
static DECIMAL_END: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"[0-9]+\.[0-9]+$").unwrap());

fn day_number(raw: &str) -> InputResult<u8> {
    let raw = raw.trim();
    let label = DAY
        .captures(raw)
        .filter(|c| c[0].len() == raw.len())
        .and_then(|c| c.get(1))
        .map_or(raw, |m| m.as_str());
    match label {
        "一" | "1" => Ok(1),
        "二" | "2" => Ok(2),
        "三" | "3" => Ok(3),
        "四" | "4" => Ok(4),
        "五" | "5" => Ok(5),
        "六" | "6" => Ok(6),
        "日" | "天" | "7" => Ok(7),
        _ => Err("请在课程前标明星期（如周一），或选择未标星期的上课日".into()),
    }
}

fn week_check(raw: &str) -> InputResult<()> {
    let canonical: String = raw.nfkc().filter(|c| !c.is_whitespace()).collect();
    let mut seen = false;
    for part in canonical.split([',', '、', ';']) {
        let part = match part {
            "每周" => "1-53周",
            "单周" => "1-53周单",
            "双周" => "1-53周双",
            other => other,
        };
        let cap = WEEK
            .captures(part)
            .ok_or("周次格式有误，请使用 3-14周,18周 或 1-16周(双) 等格式")?;
        let first = cap[1].parse::<u8>().unwrap();
        let last = cap
            .get(2)
            .map_or(first, |v| v.as_str().parse::<u8>().unwrap());
        if first == 0 || first > last || last > 53 {
            return Err("周次范围应在 1 到 53 之间".into());
        }
        let parity = cap
            .get(3)
            .or_else(|| cap.get(4))
            .map(|v| u8::from(v.as_str() == "单"));
        seen |= (first..=last).any(|week| parity.is_none_or(|p| week % 2 == p));
    }
    if seen {
        Ok(())
    } else {
        Err("所选周次没有符合条件的上课周".into())
    }
}

fn is_truthy(value: Option<&Value>) -> bool {
    match value {
        None | Some(Value::Null) | Some(Value::Bool(false)) => false,
        Some(Value::String(s)) => !s.is_empty(),
        Some(Value::Array(v)) => !v.is_empty(),
        Some(Value::Object(v)) => !v.is_empty(),
        Some(Value::Number(v)) => v.as_f64() != Some(0.0),
        _ => true,
    }
}

fn field(value: Option<&Value>, label: &str) -> InputResult<String> {
    match value {
        None | Some(Value::Null) => Ok(String::new()),
        Some(Value::String(v)) if !v.contains('\0') && v.chars().count() <= 256 => {
            Ok(v.trim().into())
        }
        _ => Err(format!("{label}内容无效或过长")),
    }
}

fn as_int(value: Option<&Value>) -> Option<u8> {
    let digits = match value? {
        Value::Number(n) if n.is_u64() => return n.as_u64()?.try_into().ok(),
        Value::String(v) if (1..=2).contains(&v.len()) && v.bytes().all(|c| c.is_ascii_digit()) => {
            v
        }
        _ => return None,
    };
    digits.parse().ok()
}

fn entry(raw: &Row) -> InputResult<Row> {
    let name = field(raw.get("name"), "课程名")?;
    let name = name.trim_end_matches(['★', '☆', '◇', '◆', '●', '○', ' ', '\t']);
    if name.is_empty() {
        return Err("缺少课程名".into());
    }
    let start = as_int(raw.get("start"));
    let end = as_int(raw.get("end").or_else(|| raw.get("start")));
    let (start, end) = match (start, end) {
        (Some(start), Some(end)) if (1..=12).contains(&start) && start <= end && end <= 12 => {
            (start, end)
        }
        _ => return Err(format!("请检查「{name}」的节次（1–12 节）")),
    };
    let weeks = field(raw.get("weeks"), "周次")?;
    week_check(&weeks)?;
    let day = match raw.get("day") {
        Some(Value::String(v)) => day_number(v)?,
        v => day_number(&as_int(v).map_or_else(String::new, |v| v.to_string()))?,
    };
    let room = raw.get("room").filter(|v| is_truthy(Some(v))).or_else(|| {
        ROOM_KEYS
            .iter()
            .filter_map(|key| raw.get(*key))
            .find(|v| is_truthy(Some(v)))
    });
    let teacher = raw.get("teacher").or_else(|| raw.get("教师"));
    let mut row = json!({
        "day": day, "start": start, "end": end, "name": name, "weeks": weeks,
        "room": field(room, "场地")?, "teacher": field(teacher, "教师")?,
    })
    .as_object()
    .unwrap()
    .clone();
    for (key, label) in [("kch", "课程代码"), ("credit", "学分")] {
        let normalized = match raw.get(key) {
            Some(Value::Number(n)) => n.to_string(),
            value => field(value, label)?,
        };
        row.insert(
            key.into(),
            if normalized.is_empty() {
                Value::Null
            } else {
                json!(normalized)
            },
        );
    }
    Ok(row)
}

fn cell_lines(raw: &str) -> Vec<String> {
    let nfkc: String = raw.nfkc().collect();
    let periods = PERIOD.replace_all(&nfkc, |capture: &regex::Captures<'_>| {
        capture[0]
            .chars()
            .filter(|c| !c.is_whitespace())
            .collect::<String>()
    });
    let labels = LABEL.replace_all(&periods, |capture: &regex::Captures<'_>| {
        format!(
            "/{}:",
            capture[1]
                .chars()
                .filter(|c| !c.is_whitespace())
                .collect::<String>()
        )
    });
    labels
        .split([
            '\n', '\r', '\x0b', '\x0c', '\x1c', '\x1d', '\x1e', '\u{85}', '\u{2028}', '\u{2029}',
        ])
        .map(str::trim)
        .filter(|x| !x.is_empty())
        .map(str::to_owned)
        .collect()
}

fn cell(day: &Value, text: &str) -> InputResult<Row> {
    let cap = PERIOD
        .captures(text)
        .ok_or("未识别到节次，请使用「课程名 (1-2节)5-8周/场地:教室/教师:老师」")?;
    let marker = cap.get(0).unwrap();
    let suffix = &text[marker.end()..];
    if PERIOD.is_match(suffix) {
        return Err("同一行有多组节次，请将每门课单独写一行".into());
    }
    let mut fields = suffix.split('/');
    let weeks: String = fields
        .next()
        .unwrap_or_default()
        .chars()
        .filter(|c| !c.is_whitespace())
        .collect();
    let mut row = json!({
        "day": day, "name": &text[..marker.start()], "start": &cap[1],
        "end": cap.get(2).map_or(&cap[1], |m| m.as_str()), "weeks": weeks,
    })
    .as_object()
    .unwrap()
    .clone();
    for field in fields {
        let (key, value) = field.split_once(':').unwrap_or((field, ""));
        if ROOM_KEYS.contains(&key) && !value.trim().is_empty() {
            row.insert("room".into(), json!(value));
        }
        if TEACHER_KEYS.contains(&key) {
            row.insert("teacher".into(), json!(value));
        }
    }
    entry(&row)
}

fn parse_text(raw: &str, mut day: Value) -> InputResult<Vec<Row>> {
    let lines = cell_lines(raw);
    let mut cells: Vec<(Value, String)> = Vec::new();
    let mut current = false;
    let mut pending_name = String::new();
    for (i, line) in lines.iter().enumerate() {
        let mut line = line.as_str();
        if let Some(cap) = DAY.captures(line) {
            if !pending_name.is_empty() {
                return Err("请在课程名后标明节次和周次".into());
            }
            day = json!(day_number(&cap[1])?);
            current = false;
            line = line[cap[0].len()..].trim_start_matches([' ', ':', '|', '/', '\t']);
        }
        if line.is_empty() {
            continue;
        }
        if PERIOD.is_match(line) {
            pending_name.push_str(line);
            cells.push((day.clone(), std::mem::take(&mut pending_name)));
            if cells.len() > MAX_ROWS {
                return Err(ROW_COUNT.into());
            }
            current = true;
            continue;
        }
        if current && pending_name.is_empty() {
            let before_period = lines
                .get(i + 1)
                .and_then(|s| PERIOD.find(s))
                .is_some_and(|m| m.start() == 0);
            let previous = if let Some(cap) = DAY.captures(&lines[i - 1]) {
                lines[i - 1][cap[0].len()..].trim_start_matches([' ', ':', '|', '/', '\t'])
            } else {
                &lines[i - 1]
            };
            let last_piece = previous.rsplit('/').next().unwrap_or_default();
            let last_key = last_piece.split(':').next().unwrap_or_default();
            if line.contains('/')
                || line.starts_with(':')
                || WEEK_FRAGMENT.is_match(line)
                || (!before_period
                    && (previous.ends_with(['/', ':'])
                        || ROOM_KEYS.contains(&last_key)
                        || TEACHER_KEYS.contains(&last_key)))
            {
                cells.last_mut().unwrap().1.push_str(line);
                continue;
            }
        }
        pending_name.push_str(line);
    }
    if !pending_name.is_empty() || cells.is_empty() {
        return Err("未识别到完整课程，请检查课程名、节次和周次".into());
    }
    cells
        .into_iter()
        .map(|(weekday, text)| cell(&weekday, &text))
        .collect()
}

fn parse_json(mut data: Value) -> InputResult<Vec<Row>> {
    if let Some(text) = data.get("text") {
        let raw = text.as_str().ok_or("请粘贴课表文本")?;
        if !raw.trim_start().starts_with(['[', '{']) {
            return parse_text(raw, data.get("day").cloned().unwrap_or_default());
        }
        data = serde_json::from_str(raw).map_err(|_| JSON_INVALID)?;
    }
    let list = match data {
        Value::String(text) => return parse_text(&text, Value::Null),
        Value::Object(mut obj) => match obj.remove("items") {
            Some(Value::Array(rows)) => rows,
            Some(_) => return Err(ROW_COUNT.into()),
            None => vec![Value::Object(obj)],
        },
        Value::Array(items) => items,
        _ => return Err(ROW_COUNT.into()),
    };
    if !(1..=MAX_ROWS).contains(&list.len()) {
        return Err(ROW_COUNT.into());
    }
    let mut rows = Vec::with_capacity(list.len());
    for item in list {
        let item = item.as_object().ok_or("课表记录格式有误")?;
        let alternates: &[Value] = match item.get("alternates") {
            None => &[],
            Some(Value::Array(v)) => v,
            _ => return Err("课表记录格式有误".into()),
        };
        if rows.len() + 1 + alternates.len() > MAX_ROWS {
            return Err(ROW_COUNT.into());
        }
        rows.push(entry(item)?);
        for alt in alternates {
            let alt = alt.as_object().ok_or("分周授课记录格式有误")?;
            let mut merged = item.clone();
            for key in ["weeks", "teacher"] {
                merged.insert(key.into(), alt.get(key).cloned().unwrap_or_default());
            }
            rows.push(entry(&merged)?);
        }
    }
    Ok(rows)
}

fn column(day: u8, lines: &[String]) -> InputResult<Vec<Row>> {
    let lines = cell_lines(&lines.join("\n"));
    let mut starts = Vec::new();
    for (i, line) in lines.iter().enumerate() {
        let Some(m) = PERIOD.find(line) else { continue };
        let mut first = i;
        if line[..m.start()].trim().is_empty() {
            first = i
                .checked_sub(1)
                .ok_or("无法识别 PDF 中的课程名，请改用粘贴文本")?;
            while first > 0 {
                let previous = &lines[first - 1];
                if previous.contains(['/', '：', ':'])
                    || DECIMAL_END.is_match(previous)
                    || PERIOD.is_match(previous)
                    || WEEK_FRAGMENT.is_match(previous)
                {
                    break;
                }
                first -= 1;
            }
        }
        if starts.last().is_some_and(|last| first <= *last) {
            return Err("无法识别 PDF 中的课程名，请改用粘贴文本".into());
        }
        starts.push(first);
    }
    starts
        .iter()
        .enumerate()
        .map(|(i, first)| {
            let end = starts.get(i + 1).copied().unwrap_or(lines.len());
            cell(&json!(day), &lines[*first..end].concat())
        })
        .collect()
}

fn replace(db: &mut Connection, rows: Vec<Row>) -> rusqlite::Result<usize> {
    let stamp = crate::local_write::now();
    let txn = db.transaction_with_behavior(TransactionBehavior::Immediate)?;
    // Native imports share the Python fingerprint so deleted rows stay deleted after a migration.
    let mut count_keys = HashSet::new();
    let slot = |row: &Value| {
        ["day", "start", "end", "name", "weeks", "room", "teacher"].map(|key| row[key].clone())
    };
    let mut notes_by_ref = HashMap::new();
    let mut notes_by_slot = HashMap::new();
    for row in crate::store::rows(&txn, "SELECT day,start,end,name,weeks,room,teacher,kch,source_ref,note
            FROM timetable WHERE source <> 'manual' AND note IS NOT NULL ORDER BY id")
        .map_err(|err| rusqlite::Error::ToSqlConversionFailure(err))?
    {
        let reference = row["source_ref"].as_str().map(str::to_owned)
            .unwrap_or_else(|| crate::local_write::timetable_ref(row.as_object().unwrap()));
        notes_by_ref.insert(reference, row["note"].clone());
        notes_by_slot.insert(slot(&row), row["note"].clone());
    }
    {
        let mut ignored =
            txn.prepare("SELECT 1 FROM ignored WHERE kind = 'timetable' AND ref = ?1")?;
        let mut delete_loose = txn.prepare("DELETE FROM timetable WHERE source <> 'manual'
                      AND day=?1 AND start=?2 AND end=?3 AND name=?4 AND weeks=?5 AND room=?6 AND teacher=?7")?;
        let mut insert = txn.prepare("INSERT INTO timetable
            (day, start, end, name, weeks, room, teacher, kch, credit, source, updated_at, source_ref, note)
            VALUES (?1,?2,?3,?4,?5,?6,?7,?8,?9,'import',?10,?11,?12)")?;
        txn.execute("DELETE FROM timetable WHERE source = 'import'", [])?;
        let mut accepted = Vec::with_capacity(rows.len());
        for row in rows {
            let source_ref = crate::local_write::timetable_ref(&row);
            if !ignored.exists([&source_ref])? {
                delete_loose.execute(params![
                    row["day"].as_i64(),
                    row["start"].as_i64(),
                    row["end"].as_i64(),
                    row["name"].as_str(),
                    row["weeks"].as_str(),
                    row["room"].as_str(),
                    row["teacher"].as_str()
                ])?;
                accepted.push((row, source_ref));
            }
        }
        for (row, source_ref) in accepted {
            let row = Value::Object(row);
            let note = notes_by_ref.get(&source_ref).or_else(|| notes_by_slot.get(&slot(&row)))
                .unwrap_or(&row["note"]);
            insert.execute(params![
                row["day"].as_i64(),
                row["start"].as_i64(),
                row["end"].as_i64(),
                row["name"].as_str(),
                row["weeks"].as_str(),
                row["room"].as_str(),
                row["teacher"].as_str(),
                row["kch"].as_str(),
                row["credit"].as_str(),
                stamp,
                source_ref,
                note.as_str()
            ])?;
            count_keys.insert(
                ["day", "start", "end", "name", "room", "kch", "credit"]
                    .map(|key| row[key].clone()),
            );
        }
    }
    txn.commit()?;
    Ok(count_keys.len())
}

fn multipart_boundary(content_type: &str) -> Option<String> {
    content_type.split(';').skip(1).find_map(|param| {
        let (key, value) = param.trim().split_once('=')?;
        let value = value.trim();
        let value = value
            .strip_prefix('"')
            .and_then(|s| s.strip_suffix('"'))
            .unwrap_or(value);
        (key.trim().eq_ignore_ascii_case("boundary")
            && (1..=70).contains(&value.len())
            && value
                .bytes()
                .all(|c| c.is_ascii_alphanumeric() || b"'()+_,-./:=?".contains(&c)))
        .then(|| value.to_owned())
    })
}

fn multipart_file<'a>(content_type: &str, body: &'a [u8]) -> InputResult<&'a [u8]> {
    const MALFORMED: &str = "请上传一份课表 PDF";
    let boundary = multipart_boundary(content_type).ok_or(MALFORMED)?;
    let first = format!("--{boundary}\r\n");
    let between = format!("\r\n--{boundary}");
    let mut rest = body.strip_prefix(first.as_bytes()).ok_or(MALFORMED)?;
    let mut file = None;
    loop {
        let header_end = rest
            .windows(4)
            .take(16 * 1024)
            .position(|w| w == b"\r\n\r\n")
            .ok_or(MALFORMED)?;
        let header = String::from_utf8_lossy(&rest[..header_end]);
        let is_file = header
            .split("\r\n")
            .filter_map(|line| line.split_once(':'))
            .any(|(key, value)| {
                key.eq_ignore_ascii_case("content-disposition")
                    && value.split(';').skip(1).any(|field| {
                        field.trim().split_once('=').is_some_and(|(k, _)| {
                            k.eq_ignore_ascii_case("filename")
                                || k.eq_ignore_ascii_case("filename*")
                        })
                    })
            });
        let payload = &rest[header_end + 4..];
        let marker = payload
            .windows(between.len())
            .enumerate()
            .find(|(pos, w)| {
                *w == between.as_bytes() && {
                    let tail = &payload[pos + between.len()..];
                    tail.starts_with(b"\r\n") || tail == b"--" || tail.starts_with(b"--\r\n")
                }
            })
            .map(|(pos, _)| pos)
            .ok_or(MALFORMED)?;
        if is_file && file.replace(&payload[..marker]).is_some() {
            return Err(MALFORMED.into());
        }
        rest = &payload[marker + between.len()..];
        if rest.starts_with(b"--") {
            return file.ok_or(MALFORMED.into());
        }
        rest = rest.strip_prefix(b"\r\n").ok_or(MALFORMED)?;
    }
}

pub fn import(db: &Path, content_type: &str, body: &[u8]) -> RouteResult<Value> {
    if body.len() > MAX_BODY {
        return Err((413, TOO_LARGE.into()));
    }
    let media = content_type
        .split(';')
        .next()
        .unwrap_or_default()
        .trim()
        .to_ascii_lowercase();
    let rows = match media.as_str() {
        "application/json" => serde_json::from_slice(body)
            .map_err(|_| JSON_INVALID.into())
            .and_then(parse_json),
        "multipart/form-data" => multipart_file(content_type, body).and_then(parse_pdf),
        _ => return Err((415, "请上传 PDF 或以 JSON 提交课表文本".into())),
    }
    .map_err(|e| (422, e))?;
    if !(1..=MAX_ROWS).contains(&rows.len()) {
        return Err((422, ROW_COUNT.into()));
    }
    let count = (|| {
        let mut db = Connection::open(db)?;
        db.busy_timeout(Duration::from_secs(5))?;
        replace(&mut db, rows)
    })()
    .map_err(|_: rusqlite::Error| (503, "课表导入失败，请稍后重试".into()))?;
    Ok(json!({"count": count}))
}

// PDF decoding is intentionally kept in a child of the same executable: malformed or
// unexpectedly costly documents must not take down, or permanently occupy, the server.
const PDF_BAD: &str = "PDF 无法读取，请重新导出课表或使用粘贴文本";
const PDF_HEADER_MISSING: &str = "未找到周一至周日的表头，请使用可复制文字的课表 PDF 或粘贴文本";
const PDF_LIMIT: &str = "请上传未加密且不超过 20 页的课表 PDF";
static PDF_SLOT: std::sync::Mutex<()> = std::sync::Mutex::new(());

fn pdf_magic(bytes: &[u8]) -> InputResult<()> {
    if bytes[..bytes.len().min(1024)]
        .windows(5)
        .any(|w| w == b"%PDF-")
    {
        Ok(())
    } else {
        Err("文件不是有效的 PDF".into())
    }
}

#[derive(Debug)]
struct PositionedLine {
    y: f64,
    x_ratio: f64,
    text: String,
}

fn from_pdf_lines(pages: Vec<Vec<PositionedLine>>) -> InputResult<Vec<Row>> {
    let mut columns: [Vec<String>; 7] = Default::default();
    let mut centers = None;
    for mut lines in pages {
        lines.sort_by(|a, b| {
            a.y.total_cmp(&b.y)
                .then_with(|| a.x_ratio.total_cmp(&b.x_ratio))
        });
        let mut headers = [None; 7];
        let mut header_top = -1.0f64;
        for line in &lines {
            if let Some(cap) = DAY
                .captures(&line.text)
                .filter(|c| c[0].len() == line.text.len())
            {
                let day = day_number(&cap[1])?;
                headers[day as usize - 1] = Some(line.x_ratio);
                header_top = header_top.max(line.y);
            }
        }
        let header_top = if headers.iter().all(Option::is_some) {
            let values = headers.map(Option::unwrap);
            if values.windows(2).any(|x| x[0] >= x[1]) {
                return Err(PDF_HEADER_MISSING.into());
            }
            centers = Some(values);
            header_top
        } else {
            // Continuation pages may not repeat the header.
            -1.0
        };
        let current = centers.as_ref().ok_or(PDF_HEADER_MISSING)?;
        let half = (current[6] - current[0]) / 12.0;
        for line in lines {
            if line.y <= header_top {
                continue;
            }
            if ["实践课程:", "其他课程:", "打印时间:"]
                .iter()
                .any(|label| line.text.starts_with(label))
            {
                break;
            }
            let nearest = current
                .iter()
                .enumerate()
                .map(|(i, x)| (i, (*x - line.x_ratio).abs()))
                .min_by(|a, b| a.1.total_cmp(&b.1));
            if let Some((day, distance)) = nearest
                && distance <= half
            {
                columns[day].push(line.text);
            }
        }
    }
    let mut rows = Vec::new();
    for (day, lines) in columns.into_iter().enumerate() {
        rows.extend(column(day as u8 + 1, &lines)?);
        if rows.len() > MAX_ROWS {
            return Err(ROW_COUNT.into());
        }
    }
    if rows.is_empty() {
        return Err("没有识别到带节次和周次的课程，请检查 PDF 或使用粘贴文本".into());
    }
    Ok(rows)
}

#[derive(Clone, Copy)]
struct PageGeometry {
    x0: f64,
    y0: f64,
    x1: f64,
    y1: f64,
    rotation: i64,
}

impl PageGeometry {
    fn to_display(self, x: f64, y: f64) -> (f64, f64) {
        match self.rotation {
            90 => (y - self.y0, x - self.x0),
            180 => (self.x1 - x, y - self.y0),
            270 => (self.y1 - y, self.x1 - x),
            _ => (x - self.x0, self.y1 - y),
        }
    }
    fn width(self) -> f64 {
        if matches!(self.rotation, 90 | 270) {
            self.y1 - self.y0
        } else {
            self.x1 - self.x0
        }
    }
}

struct Glyph {
    y: f64,
    x: f64,
    right: f64,
    size: f64,
    text: String,
}

fn join_glyphs(mut glyphs: Vec<Glyph>, width: f64) -> Vec<PositionedLine> {
    glyphs.sort_by(|a, b| a.y.total_cmp(&b.y).then_with(|| a.x.total_cmp(&b.x)));
    let Some(width) = (width.is_finite() && width > 0.0).then_some(width) else {
        return Vec::new();
    };
    let mut result = Vec::new();
    let mut queue = glyphs.into_iter().peekable();
    while let Some(first) = queue.next() {
        let baseline = first.y;
        let tolerance = (first.size * 0.13).clamp(0.35, 2.0);
        let mut line = vec![first];
        while queue.peek().is_some_and(|g| g.y - baseline <= tolerance) {
            line.push(queue.next().unwrap());
        }
        line.sort_by(|a, b| a.x.total_cmp(&b.x));
        let mut left = line[0].x;
        let mut right = left;
        let mut text = String::new();
        let mut last_size = line[0].size;
        let flush = |left, right, text: &mut String, result: &mut Vec<PositionedLine>| {
            let printable: String = text.trim().nfkc().collect();
            if !printable.is_empty() {
                result.push(PositionedLine {
                    y: baseline,
                    x_ratio: (left + right) / (2.0 * width),
                    text: printable,
                });
            }
            text.clear();
        };
        for g in line {
            let gap = g.x - right;
            let size = g.size.max(last_size);
            if !text.is_empty() && gap > (2.25 * size).max(8.0) {
                flush(left, right, &mut text, &mut result);
                left = g.x;
                right = g.x;
            } else if !text.is_empty()
                && gap > size * 0.22
                && !text.ends_with(char::is_whitespace)
                && !g.text.starts_with(char::is_whitespace)
            {
                text.push(' ');
            }
            text.push_str(&g.text);
            right = right.max(g.right);
            last_size = g.size;
        }
        flush(left, right, &mut text, &mut result);
    }
    result
}

fn inherited<'a>(
    doc: &'a lopdf::Document,
    mut page: lopdf::ObjectId,
    name: &[u8],
) -> Option<&'a lopdf::Object> {
    // Bound reference and parent traversal, including malformed cycles.
    for _ in 0..64 {
        let dictionary = doc.get_dictionary(page).ok()?;
        if let Ok(mut value) = dictionary.get(name) {
            for _ in 0..16 {
                match value.as_reference() {
                    Ok(target) => value = doc.get_object(target).ok()?,
                    Err(_) => return Some(value),
                }
            }
            return None;
        }
        page = dictionary.get(b"Parent").ok()?.as_reference().ok()?;
    }
    None
}

fn crop(value: &lopdf::Object) -> Option<[f64; 4]> {
    fn number(obj: &lopdf::Object) -> Option<f64> {
        match obj {
            lopdf::Object::Integer(n) => Some(*n as f64),
            lopdf::Object::Real(n) => Some((*n).into()),
            _ => None,
        }
        .filter(|x| x.is_finite())
    }
    let coords = value.as_array().ok()?;
    let [a, b, c, d] = coords.as_slice() else {
        return None;
    };
    Some([number(a)?, number(b)?, number(c)?, number(d)?])
}

#[derive(Default)]
struct CollectGlyphs {
    geometry: Option<PageGeometry>,
    positions: std::collections::BTreeMap<u32, (i64, Option<[f64; 4]>)>,
    glyphs: Vec<Glyph>,
    pages: Vec<Vec<PositionedLine>>,
    glyph_count: usize,
}

impl pdf_extract::OutputDev for CollectGlyphs {
    fn begin_page(
        &mut self,
        page: u32,
        box_: &pdf_extract::MediaBox,
        _: Option<(f64, f64, f64, f64)>,
    ) -> Result<(), pdf_extract::OutputError> {
        let (rotation, crop) = self.positions.get(&page).copied().unwrap_or_default();
        let [x0, y0, x1, y1] = crop.unwrap_or([box_.llx, box_.lly, box_.urx, box_.ury]);
        self.geometry = Some(PageGeometry {
            x0,
            y0,
            x1,
            y1,
            rotation,
        });
        Ok(())
    }
    fn end_page(&mut self) -> Result<(), pdf_extract::OutputError> {
        self.pages.push(join_glyphs(
            std::mem::take(&mut self.glyphs),
            self.geometry.unwrap().width(),
        ));
        Ok(())
    }
    fn output_character(
        &mut self,
        trm: &pdf_extract::Transform,
        advance: f64,
        _: f64,
        size: f64,
        ch: &str,
    ) -> Result<(), pdf_extract::OutputError> {
        let Some(geom) = self.geometry else {
            return Ok(());
        };
        if ch.is_empty() {
            return Ok(());
        }
        self.glyph_count += 1;
        if self.glyph_count > 150_000 {
            return Err(std::io::Error::other("PDF timetable text limit exceeded").into());
        }
        let (x, y) = geom.to_display(trm.m31, trm.m32);
        let (x1, y1) = geom.to_display(
            trm.m31 + trm.m11 * advance * size,
            trm.m32 + trm.m12 * advance * size,
        );
        let size = size.abs() * trm.m21.hypot(trm.m22);
        // Ignore negative/off-page or vertical running text, but keep rotated page
        // content that ends up horizontal in the viewer's coordinate system.
        if [x, y, x1, y1, size].iter().all(|v| v.is_finite())
            && x >= 0.0
            && y >= 0.0
            && x <= geom.width()
            && (x1 - x).abs() + 0.05 >= (y1 - y).abs()
        {
            self.glyphs.push(Glyph {
                x: x.min(x1),
                right: x.max(x1),
                y,
                size,
                text: ch.to_owned(),
            });
        }
        Ok(())
    }
    fn begin_word(&mut self) -> Result<(), pdf_extract::OutputError> {
        Ok(())
    }
    fn end_word(&mut self) -> Result<(), pdf_extract::OutputError> {
        Ok(())
    }
    fn end_line(&mut self) -> Result<(), pdf_extract::OutputError> {
        Ok(())
    }
}

// pdf-extract recognizes Identity-H but not the two predefined Unicode
// encodings commonly used for Simplified Chinese PDF text. In those encodings
// the BMP character codes already are Unicode. Build a decoding-only font view
// with the same default width. The original document bytes never change.
const IDENTITY_BMP_CMAP: &[u8] = b"/CIDInit /ProcSet findresource begin\n12 dict begin\nbegincmap\n/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def\n/CMapName /Adobe-Identity-UCS def\n/CMapType 2 def\n1 begincodespacerange\n<0000> <FFFF>\nendcodespacerange\n2 beginbfrange\n<0000> <D7FF> <0000>\n<E000> <FFFF> <E000>\nendbfrange\nendcmap\nCMapName currentdict /CMap defineresource pop\nend\nend";

fn normalize_direct_chinese_fonts(doc: &mut lopdf::Document) {
    let candidates = doc
        .objects
        .iter()
        .filter_map(|(id, obj)| {
            let font = obj.as_dict().ok()?;
            if font.get(b"Subtype").ok()?.as_name().ok()? != b"Type0" {
                return None;
            }
            let encoding = font.get_deref(b"Encoding", doc).ok()?.as_name().ok()?;
            if !matches!(encoding, b"UniGB-UCS2-H" | b"UniGB-UTF16-H") {
                return None;
            }
            let descendant = font
                .get_deref(b"DescendantFonts", doc)
                .ok()?
                .as_array()
                .ok()?
                .first()?;
            let descendant = doc.dereference(descendant).ok()?.1.as_dict().ok()?;
            let mut descendant = descendant.clone();
            // The original /W maps glyph CIDs, not Unicode code points. Using these
            // numbers after changing the encoding would shift unrelated course cells.
            descendant.remove(b"W");
            Some((*id, descendant))
        })
        .collect::<Vec<_>>();
    if candidates.is_empty() {
        return;
    }
    let unicode = doc.add_object(lopdf::Stream::new(
        lopdf::Dictionary::new(),
        IDENTITY_BMP_CMAP.to_vec(),
    ));
    for (id, descendant) in candidates {
        let cid_font = doc.add_object(descendant);
        if let Ok(font) = doc.get_dictionary_mut(id) {
            font.set("Encoding", lopdf::Object::Name(b"Identity-H".to_vec()));
            font.set("ToUnicode", unicode);
            font.set("DescendantFonts", vec![lopdf::Object::Reference(cid_font)]);
        }
    }
}

fn decode_pdf(bytes: &[u8]) -> InputResult<Vec<Row>> {
    pdf_magic(bytes)?;
    let mut doc = lopdf::Document::load_mem(bytes).map_err(|_| PDF_BAD)?;
    let pages = doc.get_pages();
    if doc.is_encrypted() || doc.was_encrypted() || !(1..=20).contains(&pages.len()) {
        return Err(PDF_LIMIT.into());
    }
    normalize_direct_chinese_fonts(&mut doc);
    let mut collector = CollectGlyphs {
        positions: pages
            .into_iter()
            .map(|(n, id)| {
                let rotation = inherited(&doc, id, b"Rotate")
                    .and_then(|v| v.as_i64().ok())
                    .unwrap_or_default()
                    .rem_euclid(360);
                let crop = inherited(&doc, id, b"CropBox").and_then(crop);
                (n, (rotation, crop))
            })
            .collect(),
        ..Default::default()
    };
    pdf_extract::output_doc(&doc, &mut collector).map_err(|_| PDF_BAD)?;
    from_pdf_lines(collector.pages)
}

pub fn run_pdf_worker() -> crate::Result<()> {
    use std::io::Read;
    let mut bytes = Vec::new();
    std::io::stdin()
        .take((MAX_BODY + 1) as u64)
        .read_to_end(&mut bytes)?;
    if bytes.len() > MAX_BODY {
        return Err(TOO_LARGE.into());
    }
    let reply = match decode_pdf(&bytes) {
        Ok(rows) => json!({"rows": rows}),
        Err(error) => json!({"error":error}),
    };
    serde_json::to_writer(std::io::stdout().lock(), &reply)?;
    Ok(())
}

pub(crate) fn run_assistant_pdf_worker() -> crate::Result<()> {
    use std::io::Read;
    const LIMIT: usize = 8 * 1024 * 1024;
    let mut bytes = Vec::new();
    std::io::stdin().take(LIMIT as u64 + 1).read_to_end(&mut bytes)?;
    if bytes.len() > LIMIT {
        return Err("PDF exceeds size limit".into());
    }
    serde_json::to_writer(std::io::stdout().lock(), &assistant_pdf_text(&bytes)?)?;
    Ok(())
}

fn assistant_pdf_text(bytes: &[u8]) -> InputResult<String> {
    pdf_magic(bytes)?;
    let text = pdf_extract::extract_text_from_mem(bytes).map_err(|_| PDF_BAD)?;
    if text.trim().is_empty() {
        return Err(PDF_BAD.into());
    }
    // Keep one extra character so the attachment layer can report truncation.
    Ok(text.chars().take(200_001).collect())
}

pub(crate) fn extract_assistant_text(bytes: &[u8]) -> InputResult<String> {
    #[cfg(test)]
    return assistant_pdf_text(bytes);

    #[cfg(not(test))]
    {
        let raw = pdf_subprocess(bytes, "--parse-assistant-pdf")?;
        serde_json::from_slice(&raw).map_err(|_| PDF_BAD.into())
    }
}

fn pdf_subprocess(bytes: &[u8], mode: &str) -> InputResult<Vec<u8>> {
    use std::io::{Read, Write};
    use std::process::{Command, Stdio};
    use std::thread;
    use std::time::Instant;

    pdf_magic(bytes)?;
    let _slot = PDF_SLOT
        .try_lock()
        .map_err(|_| "已有课表 PDF 正在解析，请稍后再试")?;
    let mut cmd = Command::new(std::env::current_exe().map_err(|_| PDF_BAD)?);
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        cmd.creation_flags(0x08000000);
    }
    let mut child = cmd
        .arg(mode)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .spawn()
        .map_err(|_| PDF_BAD)?;
    // A concurrent reader and writer ensure OS pipe capacity cannot block the deadline loop.
    let mut input = child.stdin.take().unwrap();
    let output = child.stdout.take().unwrap();
    let owned_pdf = bytes.to_vec();
    let send = thread::spawn(move || input.write_all(&owned_pdf));
    let recv = thread::spawn(move || {
        let mut reply = Vec::new();
        output
            .take((12 * 1024 * 1024 + 1) as u64)
            .read_to_end(&mut reply)?;
        Ok::<_, std::io::Error>(reply)
    });
    let start = Instant::now();
    let status = loop {
        match child.try_wait() {
            Ok(Some(exit)) => break Ok(exit),
            Ok(None) if start.elapsed() < Duration::from_secs(20) => {
                thread::sleep(Duration::from_millis(10))
            }
            Ok(None) => break Err("PDF 解析超时，请精简文件或粘贴文本"),
            Err(_) => break Err(PDF_BAD),
        }
    };
    if status.is_err() {
        let _ = child.kill();
        let _ = child.wait();
    }
    let sent = send.join().ok().is_some_and(|s| s.is_ok());
    let raw = recv.join().ok().and_then(Result::ok).ok_or(PDF_BAD)?;
    if !status?.success() || !sent || raw.len() > 12 * 1024 * 1024 {
        return Err(PDF_BAD.into());
    }
    Ok(raw)
}

fn parse_pdf(bytes: &[u8]) -> InputResult<Vec<Row>> {
    let raw = pdf_subprocess(bytes, "--parse-timetable-pdf")?;
    let reply: Value = serde_json::from_slice(&raw).map_err(|_| PDF_BAD)?;
    if let Some(error) = reply.get("error").and_then(Value::as_str) {
        return Err(error.into());
    }
    let rows = reply.get("rows").and_then(Value::as_array).ok_or(PDF_BAD)?;
    if !(1..=MAX_ROWS).contains(&rows.len()) {
        return Err(ROW_COUNT.into());
    }
    rows.iter()
        .map(|row| entry(row.as_object().ok_or(PDF_BAD)?))
        .collect()
}

#[cfg(test)]
pub(crate) mod tests {
    use super::*;
    use lopdf::{Dictionary, Document, Object, Stream, dictionary};

    const CELL: &str = "大学生生涯规划◇ (1-2节)5-8周/校区:校区/场地:2-S535/教师:赵老师,楼老师";

    #[test]
    fn pasted_cells_match_python_wrapped_field_cases() {
        for split in CELL.char_indices().map(|(i, _)| i) {
            let wrapped = format!("周一 {}\n{}", &CELL[..split], &CELL[split..]);
            let rows =
                parse_text(&wrapped, Value::Null).unwrap_or_else(|e| panic!("{wrapped}: {e}"));
            assert_eq!(rows.len(), 1, "{wrapped}");
            assert_eq!(rows[0]["day"], 1);
            assert_eq!(rows[0]["name"], "大学生生涯规划");
            assert_eq!(rows[0]["room"], "2-S535");
            assert_eq!(rows[0]["teacher"], "赵老师,楼老师");
        }
        let rows = parse_text(
            "周 一  大学\n物理 （ 1 -\n 2 节 ）\n 3 - 14 周，\n18 周 /\n上课地\n点 ： 2-S\n535 / 教 师 ：\n某某\n周二 英语 (3-4节) 1-15 周 （ 单 ）\n教室：A302\n写作\n（5节）第5周\n/教师:林\n老师\n星期三 体育（6-7节）5-8周",
            Value::Null,
        ).unwrap();
        assert_eq!(rows.len(), 4);
        assert_eq!(rows[0]["name"], "大学物理");
        assert_eq!(rows[0]["weeks"], "3-14周,18周");
        assert_eq!(rows[0]["room"], "2-S535");
        assert_eq!(rows[1]["room"], "A302");
        assert_eq!(rows[1]["teacher"], "");
        assert_eq!(rows[2]["teacher"], "林老师");
        assert_eq!(rows[3]["day"], 3);
        let rows = parse_text("周四\nData Science (1-2节)\n1-16周\n(双)\n上课地点：A 201\n教师：Li Ming\n周五\n操作\n系统 (3-4节)第5周", Value::Null).unwrap();
        assert_eq!(rows[0]["name"], "Data Science");
        assert_eq!(rows[0]["room"], "A 201");
        assert_eq!(rows[0]["teacher"], "Li Ming");
        assert_eq!(rows[1]["name"], "操作系统");
        let rows = parse_text(
            "周一 数学 (1-2节)5-8周/教室:A302/教师:\n物理\n(3-4节)第5周 上课地点:东楼 教师:李老师",
            Value::Null,
        )
        .unwrap();
        assert_eq!(rows[0]["teacher"], "");
        assert_eq!(rows[1]["name"], "物理");
    }

    #[test]
    fn json_alternates_room_aliases_and_range_checks() {
        let group = json!({"name":"语文", "day":"周三", "start":"2", "weeks":"1-9周(单)", "教室":"1号楼",
            "credit":3, "alternates":[{"teacher":"A", "weeks":"2-4周(双)"}]});
        let rows = parse_json(json!({"text":json!([group]).to_string()})).unwrap();
        assert_eq!(rows.len(), 2);
        assert_eq!(rows[0]["day"], 3);
        assert_eq!(rows[0]["end"], 2);
        assert_eq!(rows[1]["room"], "1号楼");
        assert_eq!(rows[1]["teacher"], "A");
        assert_eq!(rows[1]["weeks"], "2-4周(双)");
        assert_eq!(rows[1]["credit"], "3");
        assert!(parse_json(json!({"day":1, "start":2,"weeks":"2周(单)","name":"语文"})).is_err());
        assert!(parse_json(json!({"day":1, "start":2,"weeks":"8-3周","name":"语文"})).is_err());
        assert!(
            parse_json(json!({"day":1, "start":2,"weeks":"每周","name":"语文","end":13})).is_err()
        );
        assert!(parse_json(json!({"day":8, "start":2,"weeks":"每周","name":"语文"})).is_err());
        assert!(parse_json(json!({"day":1, "start":2,"weeks":"每周","name":true})).is_err());
    }

    #[test]
    fn one_binary_multipart_file_required() {
        let ty = "multipart/form-data; boundary=\"B-123\"";
        let one = b"--B-123\r\nContent-Disposition: form-data; name=\"misc\"\r\n\r\ntext\r\n--B-123\r\nContent-Disposition: form-data; name=\"file\"; filename=\"a.pdf\"\r\nContent-Type: application/pdf\r\n\r\n%PDF-\x00\r\n--B-123Z\r\nbytes\r\n--B-123--\r\n";
        assert_eq!(
            multipart_file(ty, one).unwrap(),
            b"%PDF-\x00\r\n--B-123Z\r\nbytes"
        );
        let two = b"--B-123\r\nContent-Disposition: form-data; filename=\"a.pdf\"\r\n\r\none\r\n--B-123\r\nContent-Disposition: form-data; filename=\"b.pdf\"\r\n\r\ntwo\r\n--B-123--\r\n";
        assert!(multipart_file(ty, two).is_err());
        assert!(multipart_file(ty, &one[..one.len() - 6]).is_err());
        assert_eq!(pdf_magic(b"not pdf").unwrap_err(), "文件不是有效的 PDF");
    }

    #[test]
    fn replacement_groups_alternates_and_is_atomic() {
        let mut db = Connection::open_in_memory().unwrap();
        db.execute_batch("CREATE TABLE timetable (
            id INTEGER PRIMARY KEY, day INTEGER NOT NULL, start INTEGER NOT NULL,
            end INTEGER NOT NULL, name TEXT NOT NULL CHECK(name <> 'bad'), weeks TEXT NOT NULL,
            room TEXT NOT NULL, teacher TEXT NOT NULL, kch TEXT, credit TEXT, source TEXT,
            updated_at TEXT, source_ref TEXT, note TEXT);
            CREATE TABLE ignored(kind TEXT, ref TEXT);
            INSERT INTO timetable(day,start,end,name,weeks,room,teacher,source,note)
               VALUES(1,1,2,'语文','3周','A302','Z','manual',NULL),(1,1,2,'语文','3周','A302','Z','jwgl','带课本');").unwrap();
        let original = json!({"day":1, "start":1, "end":2,"weeks":"3周","room":"A302","teacher":"Z","name":"语文",
            "alternates":[{"teacher":"Y","weeks":"4周"}]});
        assert_eq!(replace(&mut db, parse_json(original).unwrap()).unwrap(), 1);
        let counts = |db: &Connection| {
            db.query_row("SELECT sum(source='manual'), sum(source='jwgl'), sum(source='import') FROM timetable", [],
               |r| Ok((r.get::<_,i64>(0)?,r.get::<_,i64>(1)?,r.get::<_,i64>(2)?))).unwrap()
        };
        assert_eq!(counts(&db), (1, 0, 2));
        let notes: String = db.query_row("SELECT note FROM timetable WHERE source='import' AND weeks='3周'",
            [], |row| row.get(0)).unwrap();
        assert_eq!(notes, "带课本");
        let rejected = json!({"day":2, "start":2,"weeks":"每周","name":"bad"});
        assert!(replace(&mut db, parse_json(rejected).unwrap()).is_err());
        assert_eq!(counts(&db), (1, 0, 2));
        let ignored = json!({"day":2, "start":2,"weeks":"每周","name":"别再添加"});
        let rows = parse_json(ignored).unwrap();
        db.execute(
            "INSERT INTO ignored VALUES('timetable',?)",
            [crate::local_write::timetable_ref(&rows[0])],
        )
        .unwrap();
        assert_eq!(replace(&mut db, rows).unwrap(), 0);
        assert_eq!(counts(&db), (1, 0, 0));
    }

    // Small synthetic, text-layer PDF. Every test string uses Identity-H plus
    // an explicit ToUnicode map; no real school document or font is needed.
    pub(crate) fn sample_pdf(rotation: i64, page_count: usize, direct_unicode: bool) -> Vec<u8> {
        let mut doc = Document::with_version("1.5");
        let page_tree = doc.new_object_id();
        let cmap_id = doc.add_object(Stream::new(Dictionary::new(), IDENTITY_BMP_CMAP.to_vec()));
        let cid = doc.add_object(dictionary! {
            "Type" => "Font", "Subtype" => "CIDFontType2", "BaseFont" => "Synthetic",
            "FontDescriptor" => dictionary! { "Type" => "FontDescriptor", "FontName" => "Synthetic" },
            "CIDSystemInfo" => dictionary! {
                "Registry" => Object::string_literal("Adobe"), "Ordering" => Object::string_literal("Identity"), "Supplement" => 0,
            }, "DW" => 1000,
        });
        let mut font = dictionary! {
            "Type" => "Font", "Subtype" => "Type0", "BaseFont" => "Synthetic",
            "Encoding" => if direct_unicode { "UniGB-UTF16-H" } else { "Identity-H" },
            "DescendantFonts" => vec![Object::Reference(cid)],
        };
        if !direct_unicode {
            font.set("ToUnicode", cmap_id);
        }
        let font = doc.add_object(font);
        let mut pages = Vec::new();
        for i in 0..page_count {
            let mut stream = String::new();
            let mut put = |text: &str, center: i32, top: i32| {
                let hex: String = text
                    .encode_utf16()
                    .map(|word| format!("{word:04X}"))
                    .collect();
                let left = center - text.chars().count() as i32 * 4;
                let matrix = match rotation {
                    90 => format!("0 1 1 0 {top} {left}"),
                    180 => format!("-1 0 0 -1 {} {top}", 900 - left),
                    270 => format!("0 -1 -1 0 {} {}", 400 - top, 900 - left),
                    _ => format!("1 0 0 1 {left} {}", 400 - top),
                };
                stream.push_str(&format!("BT /F1 8 Tf {matrix} Tm <{hex}> Tj ET\n"));
            };
            if i == 0 {
                for (d, label) in ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]
                    .into_iter()
                    .enumerate()
                {
                    put(label, 90 + 120 * d as i32, 35);
                }
                put("Data Science", 90, 75);
                put("(1-2节)3-6周", 90, 90);
                put("/场地:A302", 90, 103);
                put("/教师:Li Ming", 90, 116);
                put("编程(2节)4周", 210, 75);
                put("打印时间:示例", 90, 220);
                put("忽略(8节)1周", 330, 250);
            } else {
                put("数学(3节)4周", 330, 60);
            }
            let contents = doc.add_object(Stream::new(Dictionary::new(), stream.into_bytes()));
            let page = doc.add_object(dictionary! {
                "Type" => "Page", "Parent" => page_tree, "Contents" => contents,
                "Resources" => dictionary! { "Font" => dictionary! { "F1" => font } },
            });
            pages.push(Object::Reference(page));
        }
        let dims = if matches!(rotation, 90 | 270) {
            [400, 900]
        } else {
            [900, 400]
        };
        doc.objects.insert(page_tree, dictionary! {
            "Type" => "Pages", "Count" => page_count as i64, "Kids" => pages,
            "Rotate" => rotation, "MediaBox" => vec![0.into(),0.into(),dims[0].into(),dims[1].into()],
        }.into());
        let root = doc.add_object(dictionary! { "Type" => "Catalog", "Pages" => page_tree });
        doc.trailer.set("Root", root);
        let mut bytes = Vec::new();
        doc.save_to(&mut bytes).unwrap();
        bytes
    }

    #[test]
    fn synthetic_pdf_text_layer_columns_and_rotation() {
        for rotation in [0, 90, 180, 270] {
            let rows = decode_pdf(&sample_pdf(rotation, 2, false))
                .unwrap_or_else(|e| panic!("{rotation}: {e}"));
            assert_eq!(rows.len(), 3, "rotation {rotation}");
            assert_eq!(rows[0]["name"], "Data Science");
            assert_eq!(rows[0]["room"], "A302");
            assert_eq!(rows[0]["teacher"], "Li Ming");
            assert_eq!(rows[1]["day"], 2);
            assert_eq!(rows[1]["name"], "编程");
            assert_eq!(rows[2]["day"], 3);
            assert_eq!(rows[2]["name"], "数学");
        }
        assert_eq!(
            decode_pdf(&sample_pdf(0, 21, false)).unwrap_err(),
            PDF_LIMIT
        );
        let direct = decode_pdf(&sample_pdf(0, 2, true)).unwrap();
        assert_eq!(direct[1]["name"], "编程");
    }
}
