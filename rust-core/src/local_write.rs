use chrono::{FixedOffset, NaiveDate, Utc};
use percent_encoding::percent_decode_str;
use regex::Regex;
use rusqlite::{
    Connection, OptionalExtension, Row, Transaction, TransactionBehavior, params, params_from_iter,
};
use serde_json::{Map, Value, json};
use sha1::{Digest, Sha1};
use std::{path::Path, sync::LazyLock, time::Duration};
use tiny_http::Method;
use unicode_normalization::UnicodeNormalization;

type Object = Map<String, Value>;
type ApiResult<T> = Result<T, ApiError>;

const FIELDS: [&str; 17] = [
    "id",
    "source",
    "native_id",
    "type",
    "title",
    "course",
    "start_at",
    "due_at",
    "due_date_hint",
    "status",
    "url",
    "url_kind",
    "source_state",
    "last_synced_at",
    "confirmed_at",
    "created_at",
    "updated_at",
];
const TT_COLS: &str =
    "id, day, start, end, name, weeks, room, teacher, kch, credit, note, source, updated_at";

struct ApiError(u16, Value);
impl From<rusqlite::Error> for ApiError {
    fn from(err: rusqlite::Error) -> Self {
        if matches!(
            err.sqlite_error_code(),
            Some(rusqlite::ErrorCode::DatabaseBusy | rusqlite::ErrorCode::DatabaseLocked)
        ) {
            Self(503, json!("本机数据库正忙，请稍后重试"))
        } else {
            Self(500, json!("本机数据操作失败"))
        }
    }
}
impl From<String> for ApiError {
    fn from(err: String) -> Self {
        Self(422, json!(err))
    }
}
fn bad(detail: &str) -> ApiError {
    ApiError(422, json!(detail))
}
fn missing_target() -> ApiError {
    ApiError(400, json!("需要 task_id，或 course 与 source"))
}
fn gone() -> ApiError {
    ApiError(409, json!({"code":"permanently_deleted"}))
}

fn respond(status: u16, value: Value) -> crate::Reply {
    crate::json(value.to_string().into_bytes())
        .with_status_code(status)
        .with_header(crate::field("Cache-Control", "no-store"))
}

pub(crate) fn now() -> String {
    Utc::now()
        .with_timezone(&FixedOffset::east_opt(8 * 3600).unwrap())
        .format("%Y-%m-%dT%H:%M:%S")
        .to_string()
}

pub(crate) fn normalize_due(value: Option<&str>) -> Result<Option<String>, String> {
    match value {
        None | Some("") => Ok(None),
        Some(v) => crate::import_export::normalize_due(v)
            .map(Some)
            .ok_or_else(|| "Expected ISO date and time".to_owned()),
    }
}

pub(crate) fn normalize_date_hint(value: Option<&str>) -> Result<Option<String>, String> {
    let Some(v) = value.filter(|v| !v.is_empty()) else {
        return Ok(None);
    };
    // Python date.fromisoformat also accepts compact dates and ISO week dates.
    const PATTERNS: [&str; 6] = [
        "%Y-%m-%d",
        "%Y%m%d",
        "%G-W%V-%u",
        "%GW%V%u",
        "%G-W%V",
        "%GW%V",
    ];
    for (i, pattern) in PATTERNS.iter().enumerate() {
        let expected = [10, 8, 10, 8, 8, 7][i];
        if v.len() != expected {
            continue;
        }
        let append;
        let (input, format) = match i {
            4 => {
                append = format!("{v}-1");
                (append.as_str(), PATTERNS[2])
            }
            5 => {
                append = format!("{v}1");
                (append.as_str(), PATTERNS[3])
            }
            _ => (v, *pattern),
        };
        if let Ok(d) = NaiveDate::parse_from_str(input, format) {
            let normalized = d.format("%Y-%m-%d").to_string();
            if normalized.starts_with("0000") || normalized.len() != 10 {
                break;
            }
            return Ok(Some(normalized));
        }
    }
    Err("Expected ISO date".into())
}

fn opt_str<'a>(o: &'a Object, key: &str) -> ApiResult<Option<&'a str>> {
    match o.get(key) {
        None | Some(Value::Null) => Ok(None),
        Some(Value::String(s)) => Ok(Some(s)),
        _ => Err(ApiError(422, json!(format!("{key} must be a string")))),
    }
}

fn selected<'a>(o: &'a Object, key: &str, choices: &[&str]) -> ApiResult<&'a str> {
    opt_str(o, key)?
        .filter(|s| choices.contains(s))
        .ok_or_else(|| ApiError(422, json!(format!("Invalid {key}"))))
}

fn object(body: &[u8]) -> ApiResult<Object> {
    serde_json::from_slice(body).map_err(|_| bad("Expected a JSON object"))
}

fn text_row(r: &Row<'_>) -> rusqlite::Result<Object> {
    sql_row(r, &[])
}
fn sql_row(r: &Row<'_>, numeric_cols: &[&str]) -> rusqlite::Result<Object> {
    let mut values = Object::new();
    for (i, name) in r.as_ref().column_names().into_iter().enumerate() {
        let value = if numeric_cols.contains(&name) {
            json!(r.get::<_, Option<i64>>(i)?)
        } else {
            json!(r.get::<_, Option<String>>(i)?)
        };
        values.insert(name.to_owned(), value);
    }
    Ok(values)
}

fn task_create(db: &Transaction<'_>, mut input: Object) -> ApiResult<Value> {
    selected(
        &input,
        "source",
        &["chaoxing", "yiban", "yuketang", "jw", "mooc", "manual"],
    )?;
    selected(&input, "type", &["homework", "exam", "course", "notice"])?;
    selected(&input, "status", &["todo", "done", "unknown"])?;
    selected(&input, "url_kind", &["detail", "course", "notice", "none"])?;
    selected(
        &input,
        "source_state",
        &["ok", "stale", "needs_reauth", "manual"],
    )?;
    if opt_str(&input, "title")?.is_none() {
        return Err(bad("title is required"));
    }
    for key in FIELDS {
        opt_str(&input, key)?;
    }
    let expected = match input.remove("replace_manual_deadline") {
        None | Some(Value::Null) => None,
        Some(Value::Object(obj))
            if obj.contains_key("due_at") && obj.contains_key("due_date_hint") =>
        {
            Some((
                json!(normalize_due(opt_str(&obj, "due_at")?)?),
                json!(normalize_date_hint(opt_str(&obj, "due_date_hint")?)?),
            ))
        }
        _ => {
            return Err(bad(
                "replace_manual_deadline expects due_at and due_date_hint",
            ));
        }
    };
    let mut task: Object = FIELDS
        .into_iter()
        .map(|key| (key.to_owned(), input.remove(key).unwrap_or(Value::Null)))
        .collect();
    let start = normalize_due(opt_str(&task, "start_at")?)?;
    let due = normalize_due(opt_str(&task, "due_at")?)?;
    let hint = normalize_date_hint(opt_str(&task, "due_date_hint")?)?;
    task.insert("start_at".into(), json!(start));
    task.insert(
        "due_date_hint".into(),
        if due.is_some() {
            Value::Null
        } else {
            json!(hint)
        },
    );
    task.insert("due_at".into(), json!(due));
    let source = task["source"].as_str().unwrap().to_owned();
    let id = if let Some(s) = task["id"].as_str().filter(|s| !s.is_empty()) {
        s.to_owned()
    } else if let Some(s) = task["native_id"].as_str().filter(|s| !s.trim().is_empty()) {
        format!("{source}:{s}")
    } else {
        crate::import_export::make_id(
            &source,
            task["title"].as_str().unwrap(),
            task["course"].as_str(),
            task["type"].as_str().unwrap(),
        )
    };
    let timestamp = now();
    let course_ref = format!("{source}|{}", task["course"].as_str().unwrap_or(""));
    if has_deleted(db, "task", &id)? || has_deleted(db, "course", &course_ref)? {
        return Err(gone());
    }
    task.insert("id".into(), json!(id));
    for key in ["created_at", "updated_at"] {
        if task[key].as_str().is_none_or(str::is_empty) {
            task.insert(key.into(), json!(timestamp));
        }
    }
    if let Some(old) = db
        .query_row("SELECT * FROM tasks WHERE id = ?", [&id], text_row)
        .optional()?
    {
        if source == "manual" && old["source"] == "manual" {
            let saved = (old["due_at"].clone(), old["due_date_hint"].clone());
            if saved.0 == task["due_at"] && saved.1 == task["due_date_hint"] {
                return Ok(Value::Object(old));
            }
            if expected.as_ref() != Some(&saved) {
                return Err(ApiError(
                    409,
                    json!({"code":"manual_deadline_conflict", "due_at":saved.0,"due_date_hint":saved.1}),
                ));
            }
            for key in ["status", "confirmed_at"] {
                task.insert(key.into(), old[key].clone());
            }
        }
        task.insert("created_at".into(), old["created_at"].clone());
        task.insert("updated_at".into(), json!(timestamp));
        if old["status"] == "done" && old["confirmed_at"].as_str().is_some_and(|s| !s.is_empty()) {
            task.insert("status".into(), old["status"].clone());
            task.insert("confirmed_at".into(), old["confirmed_at"].clone());
        }
    }
    let marks = ["?"; FIELDS.len()].join(",");
    let update = FIELDS
        .iter()
        .filter(|k| !matches!(**k, "id" | "created_at"))
        .map(|k| format!("{k}=excluded.{k}"))
        .collect::<Vec<_>>()
        .join(",");
    let sql = format!(
        "INSERT INTO tasks ({}) VALUES ({marks}) ON CONFLICT(id) DO UPDATE SET {update}",
        FIELDS.join(",")
    );
    db.execute(
        &sql,
        params_from_iter(FIELDS.iter().map(|k| task[*k].as_str())),
    )?;
    Ok(Value::Object(task))
}

fn task_patch(db: &Transaction<'_>, id: &str, input: Object) -> ApiResult<Value> {
    let status = if input.contains_key("status") {
        if opt_str(&input, "status")?.is_none() {
            return Err(bad("status cannot be null"));
        }
        Some(selected(&input, "status", &["todo", "done", "unknown"])?)
    } else {
        None
    };
    let new_due = if input.contains_key("due_at") {
        Some(normalize_due(opt_str(&input, "due_at")?)?)
    } else {
        None
    };
    opt_str(&input, "confirmed_at")?;
    let mut task = db
        .query_row("SELECT * FROM tasks WHERE id = ?", [id], text_row)
        .optional()?
        .ok_or(ApiError(404, json!("Task not found")))?;
    if let Some(s) = status {
        task.insert("status".into(), json!(s));
    }
    if input.contains_key("confirmed_at") {
        task.insert("confirmed_at".into(), input["confirmed_at"].clone());
    }
    let due = match new_due {
        Some(date) => date,
        None => normalize_due(task["due_at"].as_str())?,
    };
    if due.is_some() {
        task.insert("due_date_hint".into(), Value::Null);
    }
    task.insert("due_at".into(), json!(due));
    let ts = now();
    if status == Some("done") && task["confirmed_at"].as_str().is_none_or(str::is_empty) {
        task.insert("confirmed_at".into(), json!(ts));
    } else if task["status"] != "done" {
        task.insert("confirmed_at".into(), Value::Null);
    }
    task.insert("updated_at".into(), json!(ts));
    db.execute(
        "UPDATE tasks SET status=?,due_at=?,due_date_hint=?,confirmed_at=?,updated_at=? WHERE id=?",
        params![
            task["status"].as_str(),
            task["due_at"].as_str(),
            task["due_date_hint"].as_str(),
            task["confirmed_at"].as_str(),
            task["updated_at"].as_str(),
            id
        ],
    )?;
    Ok(Value::Object(task))
}

fn has_deleted(db: &Connection, kind: &str, key: &str) -> rusqlite::Result<bool> {
    Ok(db
        .query_row(
            "SELECT 1 FROM deleted WHERE kind=? AND ref=?",
            params![kind, key],
            |r| r.get::<_, i64>(0),
        )
        .optional()?
        .is_some())
}
fn task_delete(db: &Transaction<'_>, id: &str) -> ApiResult<Value> {
    let count = db.execute("DELETE FROM tasks WHERE id=?", [id])?;
    db.execute("DELETE FROM ignored WHERE kind='task' AND ref=?", [id])?;
    db.execute(
        "INSERT OR IGNORE INTO deleted(kind,ref,created_at) VALUES ('task',?,?)",
        params![id, now()],
    )?;
    Ok(json!({"deleted":true,"removed":count}))
}
fn delete_target(db: &Transaction<'_>, input: &Object) -> ApiResult<Value> {
    let (id, source, course) = target_parts(input)?;
    if let Some(id) = id {
        return task_delete(db, id);
    }
    let (Some(source), Some(course)) = (source, course) else {
        return Err(missing_target());
    };
    let key = format!("{source}|{course}");
    db.execute("DELETE FROM ignored WHERE kind='task' AND ref IN (SELECT id FROM tasks WHERE source=? AND course=?)", params![source,course])?;
    let tasks = db.execute(
        "DELETE FROM tasks WHERE source=? AND course=?",
        params![source, course],
    )?;
    let courses = db.execute(
        "DELETE FROM online_courses WHERE source=? AND name=?",
        params![source, course],
    )?;
    db.execute("DELETE FROM ignored WHERE kind='course' AND ref=?", [&key])?;
    db.execute(
        "INSERT OR IGNORE INTO deleted(kind,ref,created_at) VALUES ('course',?,?)",
        params![key, now()],
    )?;
    Ok(json!({"deleted":true,"tasks_deleted":tasks,"online_courses_deleted":courses}))
}

type TargetParts<'a> = (Option<&'a str>, Option<&'a str>, Option<&'a str>);
fn target_parts(o: &Object) -> ApiResult<TargetParts<'_>> {
    let nonempty = |s: &&str| !s.is_empty();
    Ok((
        opt_str(o, "task_id")?.filter(nonempty),
        opt_str(o, "source")?.filter(nonempty),
        opt_str(o, "course")?.filter(nonempty),
    ))
}
fn ignore_target(o: &Object) -> ApiResult<(&'static str, String)> {
    if opt_str(o, "kind")? == Some("score") {
        let course = opt_str(o, "course")?.map(str::trim).filter(|s| !s.is_empty() && !s.contains('\0'));
        return match (opt_str(o, "source")?, course) {
            (Some("jw"), Some(course)) => Ok(("score", format!("jw|{course}"))),
            _ => Err(ApiError(400, json!("忽略成绩需要教务来源和课程名"))),
        };
    }
    match target_parts(o)? {
        (Some(id), _, _) => Ok(("task", id.to_owned())),
        (None, Some(source), Some(course)) => Ok(("course", format!("{source}|{course}"))),
        _ => Err(missing_target()),
    }
}
fn ignore_list(db: &Connection) -> ApiResult<Value> {
    let mut stmt = db.prepare(
        "SELECT i.kind,i.ref,i.created_at,t.title,t.course FROM ignored i
         LEFT JOIN tasks t ON i.kind='task' AND t.id=i.ref
         WHERE i.kind NOT IN ('timetable', 'score') ORDER BY i.created_at DESC",
    )?;
    let rows = stmt.query_map([], text_row)?;
    let mut items = Vec::new();
    for row in rows {
        let mut row = row?;
        for key in ["title", "course"] {
            if row[key].as_str().is_none_or(str::is_empty) {
                row.remove(key);
            }
        }
        items.push(row);
    }
    Ok(json!({"items":items}))
}

fn field_text(o: &Object, k: &str, label: &str) -> Result<String, String> {
    match o.get(k) {
        None | Some(Value::Null) => Ok(String::new()),
        Some(Value::String(s)) if s.chars().count() <= 256 && !s.contains('\0') => {
            Ok(s.trim().to_owned())
        }
        _ => Err(format!("{label}内容无效或过长")),
    }
}

fn derived_field(v: Option<&Value>, label: &str) -> Result<Option<String>, String> {
    let s = match v {
        None | Some(Value::Null) => return Ok(None),
        Some(Value::Number(n)) => n.to_string(),
        Some(Value::String(s)) => s.clone(),
        _ => return Err(format!("{label}内容无效或过长")),
    };
    if s.chars().count() > 256 || s.contains('\0') {
        return Err(format!("{label}内容无效或过长"));
    }
    Ok(Some(s.trim().to_owned()).filter(|s| !s.is_empty()))
}

static WEEK: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r"^第?([0-9]{1,2})(?:[-~至—–]([0-9]{1,2}))?周?(?:\(([单双])周?\)|([单双])周?)?$")
        .unwrap()
});
static DAY: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r"^(?:星期|礼拜|周)\s*([一二三四五六日天1-7])$").unwrap());

fn check_weeks(value: &str) -> Result<(), String> {
    let plain: String = value.nfkc().filter(|c| !c.is_whitespace()).collect();
    let mut seen = false;
    for raw in plain.split([',', '、', ';']) {
        let part = match raw {
            "每周" => "1-53周",
            "单周" => "1-53周单",
            "双周" => "1-53周双",
            _ => raw,
        };
        let capture = WEEK
            .captures(part)
            .ok_or_else(|| "周次格式有误，请使用 3-14周,18周 或 1-16周(双) 等格式".to_owned())?;
        let first = capture[1].parse::<u8>().unwrap();
        let last = capture
            .get(2)
            .map_or(first, |m| m.as_str().parse::<u8>().unwrap());
        if first < 1 || first > last || last > 53 {
            return Err("周次范围应在 1 到 53 之间".into());
        }
        let parity = capture
            .get(3)
            .or_else(|| capture.get(4))
            .map(|m| u8::from(m.as_str() == "单"));
        seen |= (first..=last).any(|n| parity.is_none_or(|p| n % 2 == p));
    }
    if !seen {
        return Err("所选周次没有符合条件的上课周".into());
    }
    Ok(())
}

fn period(v: Option<&Value>) -> Option<u8> {
    let digits = match v? {
        Value::Number(n) => return n.as_u64().and_then(|n| u8::try_from(n).ok()),
        Value::String(s) => s.as_str(),
        _ => return None,
    };
    if digits.len() > 2 || !digits.bytes().all(|b| b.is_ascii_digit()) {
        return None;
    }
    digits.parse().ok()
}
fn day(v: Option<&Value>) -> Option<u8> {
    let s = match v? {
        Value::Number(n) => return n.as_u64().filter(|n| (1..=7).contains(n)).map(|n| n as u8),
        Value::String(s) => s.trim(),
        _ => return None,
    };
    let text = DAY
        .captures(s)
        .and_then(|m| m.get(1))
        .map_or(s, |m| m.as_str());
    match text {
        "一" | "1" => Some(1),
        "二" | "2" => Some(2),
        "三" | "3" => Some(3),
        "四" | "4" => Some(4),
        "五" | "5" => Some(5),
        "六" | "6" => Some(6),
        "日" | "天" | "7" => Some(7),
        _ => None,
    }
}
fn truthy(v: &Value) -> bool {
    match v {
        Value::Null => false,
        Value::Bool(x) => *x,
        Value::String(s) => !s.is_empty(),
        Value::Array(a) => !a.is_empty(),
        Value::Object(o) => !o.is_empty(),
        Value::Number(n) => n.as_f64() != Some(0.0),
    }
}
pub(crate) fn timetable_entry(input: &Object) -> Result<Object, String> {
    let name = field_text(input, "name", "课程名")?;
    let name = name.trim_end_matches(['★', '☆', '◇', '◆', '●', '○', ' ', '\t']);
    if name.is_empty() {
        return Err("缺少课程名".into());
    }
    let Some((start, end)) = period(input.get("start"))
        .zip(period(input.get("end").or(input.get("start"))))
        .filter(|(s, e)| 1 <= *s && s <= e && *e <= 12)
    else {
        return Err(format!("请检查「{name}」的节次（1–12 节）"));
    };
    let weeks = field_text(input, "weeks", "周次")?;
    check_weeks(&weeks)?;
    let day = day(input.get("day"))
        .ok_or_else(|| "请在课程前标明星期（如周一），或选择未标星期的上课日".to_owned())?;
    let room_key = ["room", "场地", "教室", "地点", "上课地点"]
        .into_iter()
        .find(|k| input.get(*k).is_some_and(truthy))
        .unwrap_or("场地");
    let teacher_key = if input.contains_key("teacher") {
        "teacher"
    } else {
        "教师"
    };
    let room = field_text(input, room_key, "场地")?;
    let teacher = field_text(input, teacher_key, "教师")?;
    let mut result = Object::from_iter([
        ("day".to_owned(), json!(day)),
        ("start".to_owned(), json!(start)),
        ("end".to_owned(), json!(end)),
        ("name".to_owned(), json!(name)),
        ("weeks".to_owned(), json!(weeks)),
        ("room".to_owned(), json!(room)),
        ("teacher".to_owned(), json!(teacher)),
    ]);
    for (key, label) in [("kch", "课程代码"), ("credit", "学分")] {
        result.insert(key.to_owned(), json!(derived_field(input.get(key), label)?));
    }
    let note = match input.get("note") {
        None | Some(Value::Null) => None,
        Some(Value::String(text)) if text.chars().count() <= 1000 && !text.contains('\0') => {
            Some(text.trim()).filter(|text| !text.is_empty())
        }
        _ => return Err("备注内容无效或过长".into()),
    };
    result.insert("note".into(), json!(note));
    Ok(result)
}

pub(crate) fn timetable_ref(input: &Object) -> String {
    let fragments = [
        "day", "start", "end", "name", "weeks", "room", "teacher", "kch",
    ]
    .map(|key| match input.get(key) {
        Some(Value::Number(n)) => json!(n.to_string()).to_string(),
        Some(Value::String(s)) => json!(s.trim()).to_string(),
        _ => "\"\"".to_owned(),
    });
    let encoded = format!("[{}]", fragments.join(", "));
    let hash = format!("{:x}", Sha1::digest(encoded.as_bytes()));
    hash[..12].to_owned()
}

fn timetable_row(r: &Row<'_>) -> rusqlite::Result<Object> {
    sql_row(r, &["id", "day", "start", "end"])
}

fn row_id(value: &str) -> ApiResult<i64> {
    value
        .parse()
        .map_err(|_| bad("entry_id must be an integer"))
}
fn missing_timetable() -> ApiError {
    ApiError(404, json!("未找到这条课程记录"))
}

fn timetable_create(db: &Transaction<'_>, input: &Object) -> ApiResult<Value> {
    let entry = timetable_entry(input)?;
    let ts = now();
    let vals = params![
        entry["day"].as_i64(),
        entry["start"].as_i64(),
        entry["end"].as_i64(),
        entry["name"].as_str(),
        entry["weeks"].as_str(),
        entry["room"].as_str(),
        entry["teacher"].as_str(),
        entry["kch"].as_str(),
        entry["credit"].as_str(),
        entry["note"].as_str(),
        ts
    ];
    let result = db.query_row(&format!(
        "INSERT INTO timetable(day,start,end,name,weeks,room,teacher,kch,credit,note,source,updated_at,source_ref)
         VALUES (?,?,?,?,?,?,?,?,?,?,'manual',?,NULL) RETURNING {TT_COLS}"),vals,timetable_row)?;
    Ok(Value::Object(result))
}
fn timetable_patch(db: &Transaction<'_>, id: i64, input: &Object) -> ApiResult<Value> {
    let original = db
        .query_row("SELECT * FROM timetable WHERE id=?", [id], timetable_row)
        .optional()?
        .ok_or_else(missing_timetable)?;
    let fields = [
        "day", "start", "end", "name", "weeks", "room", "teacher", "kch", "credit", "note",
    ];
    let merged = fields
        .into_iter()
        .map(|k| {
            (
                k.to_owned(),
                input
                    .get(k)
                    .or_else(|| original.get(k))
                    .cloned()
                    .unwrap_or(Value::Null),
            )
        })
        .collect();
    let entry = timetable_entry(&merged)?;
    let mut source_ref = original["source_ref"].as_str().map(str::to_owned);
    if original["source"] != "manual" && source_ref.as_deref().is_none_or(str::is_empty) {
        source_ref = Some(timetable_ref(&original));
    }
    let ts = now();
    let vals = params![
        entry["day"].as_i64(),
        entry["start"].as_i64(),
        entry["end"].as_i64(),
        entry["name"].as_str(),
        entry["weeks"].as_str(),
        entry["room"].as_str(),
        entry["teacher"].as_str(),
        entry["kch"].as_str(),
        entry["credit"].as_str(),
        entry["note"].as_str(),
        ts,
        source_ref,
        id
    ];
    let result = db.query_row(
        &format!(
        "UPDATE timetable SET day=?,start=?,end=?,name=?,weeks=?,room=?,teacher=?,kch=?,credit=?,note=?,
         updated_at=?,source_ref=? WHERE id=? RETURNING {TT_COLS}"),
        vals,
        timetable_row,
    )?;
    Ok(Value::Object(result))
}
fn timetable_delete(db: &Transaction<'_>, id: i64) -> ApiResult<Value> {
    let removed = db
        .query_row(
            "DELETE FROM timetable WHERE id=? RETURNING *",
            [id],
            timetable_row,
        )
        .optional()?
        .ok_or_else(missing_timetable)?;
    if removed["source"] != "manual" {
        let fingerprint = removed["source_ref"]
            .as_str()
            .filter(|s| !s.is_empty())
            .map(str::to_owned)
            .unwrap_or_else(|| timetable_ref(&removed));
        db.execute(
            "INSERT OR IGNORE INTO ignored(kind,ref,created_at) VALUES ('timetable',?,?)",
            params![fingerprint, now()],
        )?;
    }
    Ok(json!({"deleted":true}))
}

enum Action<'a> {
    CreateTask,
    PatchTask(&'a str),
    DeleteTask(&'a str),
    DeleteTarget,
    CreateTimetable,
    PatchTimetable(&'a str),
    DeleteTimetable(&'a str),
    ClearTimetable,
    ListIgnored,
    Ignore,
    Unignore,
}

fn one_segment<'a>(path: &'a str, prefix: &str) -> Option<&'a str> {
    path.strip_prefix(prefix)
        .filter(|s| !s.is_empty() && !s.contains('/'))
}
fn decode_path(s: &str) -> ApiResult<String> {
    let value = percent_decode_str(s)
        .decode_utf8()
        .map_err(|_| bad("Invalid path parameter"))?;
    if value.contains('/') || value.contains('\0') {
        return Err(bad("Invalid path parameter"));
    }
    Ok(value.into_owned())
}
pub(crate) fn query_params(query: &str) -> Object {
    // Last supplied value wins, matching Starlette's mapping access.
    query
        .split('&')
        .filter_map(|p| {
            let (k, v) = p.split_once('=').unwrap_or((p, ""));
            let k = k.replace('+', " ");
            let key = percent_decode_str(&k).decode_utf8_lossy();
            if !matches!(key.as_ref(), "task_id" | "source" | "course" | "kind" | "include_ignored") {
                return None;
            }
            let v = v.replace('+', " ");
            Some((
                key.into_owned(),
                json!(percent_decode_str(&v).decode_utf8_lossy()),
            ))
        })
        .collect()
}

fn resolve<'a>(method: &Method, path: &'a str) -> Option<Action<'a>> {
    Some(match (method, path) {
        (Method::Post, "/api/tasks") => Action::CreateTask,
        (Method::Post, "/api/delete") => Action::DeleteTarget,
        (Method::Post, "/api/timetable") => Action::CreateTimetable,
        (Method::Delete, "/api/timetable") => Action::ClearTimetable,
        (Method::Get, "/api/ignore") => Action::ListIgnored,
        (Method::Post, "/api/ignore") => Action::Ignore,
        (Method::Delete, "/api/ignore") => Action::Unignore,
        (Method::Patch, _) => {
            if let Some(s) = one_segment(path, "/api/tasks/") {
                Action::PatchTask(s)
            } else if let Some(s) = one_segment(path, "/api/timetable/") {
                Action::PatchTimetable(s)
            } else {
                return None;
            }
        }
        (Method::Delete, _) => {
            if let Some(s) = one_segment(path, "/api/tasks/") {
                Action::DeleteTask(s)
            } else if let Some(s) = one_segment(path, "/api/timetable/") {
                Action::DeleteTimetable(s)
            } else {
                return None;
            }
        }
        _ => return None,
    })
}

pub(crate) fn matches(method: &Method, path: &str) -> bool {
    resolve(method, path).is_some()
}

/// Match only the local endpoints owned by this module. Call after origin, mode and body
/// limits are enforced; caller initializes the Python-compatible schema and publishes events.
pub(crate) fn route(
    db: &Path,
    method: &Method,
    path: &str,
    query: &str,
    body: &[u8],
) -> Option<(crate::Reply, Option<&'static str>)> {
    let action = resolve(method, path)?;
    Some(match dispatch(db, action, query, body) {
        Ok((status, value, event)) => (respond(status, value), event),
        Err(ApiError(status, detail)) => (respond(status, json!({"detail":detail})), None),
    })
}

fn dispatch(
    db: &Path,
    action: Action<'_>,
    query: &str,
    body: &[u8],
) -> ApiResult<(u16, Value, Option<&'static str>)> {
    let mut conn = Connection::open_with_flags(db, rusqlite::OpenFlags::SQLITE_OPEN_READ_WRITE)?;
    conn.busy_timeout(Duration::from_secs(5))?;
    if matches!(action, Action::ListIgnored) {
        return Ok((200, ignore_list(&conn)?, None));
    }
    let tx = conn.transaction_with_behavior(TransactionBehavior::Immediate)?;
    let (status, value, reason) = match action {
        Action::CreateTask => (201, task_create(&tx, object(body)?)?, "tasks"),
        Action::PatchTask(id) => (
            200,
            task_patch(&tx, &decode_path(id)?, object(body)?)?,
            "tasks",
        ),
        Action::DeleteTask(id) => (200, task_delete(&tx, &decode_path(id)?)?, "tasks"),
        Action::DeleteTarget => (200, delete_target(&tx, &object(body)?)?, "delete"),
        Action::CreateTimetable => (201, timetable_create(&tx, &object(body)?)?, "timetable"),
        Action::PatchTimetable(id) => (
            200,
            timetable_patch(&tx, row_id(&decode_path(id)?)?, &object(body)?)?,
            "timetable",
        ),
        Action::DeleteTimetable(id) => (
            200,
            timetable_delete(&tx, row_id(&decode_path(id)?)?)?,
            "timetable",
        ),
        Action::ClearTimetable => {
            tx.execute("DELETE FROM timetable", [])?;
            tx.execute("DELETE FROM ignored WHERE kind='timetable'", [])?;
            (200, json!({"count":0}), "timetable")
        }
        Action::Ignore => {
            let (kind, key) = ignore_target(&object(body)?)?;
            if has_deleted(&tx, kind, &key)? {
                return Err(gone());
            }
            tx.execute(
                "INSERT OR IGNORE INTO ignored(kind,ref,created_at) VALUES (?,?,?)",
                params![kind, key, now()],
            )?;
            let n: i64 = tx.query_row(
                "SELECT COUNT(*) FROM ignored WHERE kind NOT IN ('timetable', 'score')",
                [],
                |r| r.get(0),
            )?;
            (200, json!({"ignored":n}), "ignore")
        }
        Action::Unignore => {
            let (kind, key) = ignore_target(&query_params(query))?;
            let count = tx.execute(
                "DELETE FROM ignored WHERE kind=? AND ref=?",
                params![kind, key],
            )?;
            (200, json!({"removed":count}), "ignore")
        }
        Action::ListIgnored => unreachable!("dispatched without a write transaction"),
    };
    tx.commit()?;
    Ok((status, value, Some(reason)))
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::atomic::{AtomicUsize, Ordering};

    struct Db(std::path::PathBuf);
    impl Db {
        fn new() -> Self {
            static SEQ: AtomicUsize = AtomicUsize::new(0);
            let dir = std::env::temp_dir().join(format!(
                "study-inbox-write-{}-{}",
                std::process::id(),
                SEQ.fetch_add(1, Ordering::Relaxed)
            ));
            std::fs::create_dir(&dir).unwrap();
            let db = dir.join("fixture.sqlite3");
            crate::schema::init(&db).unwrap();
            Self(db)
        }
        fn run(
            &self,
            method: Method,
            path: &str,
            input: Value,
        ) -> (u16, Value, Option<&'static str>) {
            let (path, query) = path.split_once('?').unwrap_or((path, ""));
            let (response, reason) =
                route(&self.0, &method, path, query, input.to_string().as_bytes()).unwrap();
            let status = response.status_code().0;
            let bytes = response.into_reader().into_inner();
            (status, serde_json::from_slice(&bytes).unwrap(), reason)
        }
    }
    impl Drop for Db {
        fn drop(&mut self) {
            let _ = std::fs::remove_dir_all(self.0.parent().unwrap());
        }
    }
    fn task() -> Value {
        json!({"id":"手工+作业","source":"manual","type":"homework","title":"人工测试",
               "course":"本地课","status":"todo","url_kind":"none","source_state":"manual",
               "due_date_hint":"20261216"})
    }

    #[test]
    fn create_repeat_approve_conflict_preserving_verified_completion() {
        let db = Db::new();
        let (status, first, event) = db.run(Method::Post, "/api/tasks", task());
        assert_eq!(status, 201);
        assert_eq!(event, Some("tasks"));
        assert!(first["due_at"].is_null());
        assert_eq!(first["due_date_hint"], "2026-12-16");
        let (_, patched, _) = db.run(
            Method::Patch,
            "/api/tasks/%E6%89%8B%E5%B7%A5%2B%E4%BD%9C%E4%B8%9A",
            json!({"status":"done"}),
        );
        assert_eq!(patched["status"], "done");
        let (status, unchanged, _) = db.run(Method::Post, "/api/tasks", task());
        assert_eq!(status, 201);
        assert_eq!(unchanged, patched);
        let mut edited = task();
        edited["due_at"] = json!("2026-12-17T12:30Z");
        let (status, conflict, event) = db.run(Method::Post, "/api/tasks", edited.clone());
        assert_eq!((status, event), (409, None));
        assert_eq!(
            conflict["detail"],
            json!({"code":"manual_deadline_conflict","due_at":null,"due_date_hint":"2026-12-16"})
        );
        edited["replace_manual_deadline"] = json!({"due_at":null,"due_date_hint":"2026-12-16"});
        let (status, saved, event) = db.run(Method::Post, "/api/tasks", edited);
        assert_eq!((status, event), (201, Some("tasks")));
        assert_eq!(saved["created_at"], first["created_at"]);
        assert_eq!(saved["status"], "done");
        assert_eq!(saved["confirmed_at"], patched["confirmed_at"]);
        assert_eq!(saved["due_at"], "2026-12-17T20:30:00");
        assert!(saved["due_date_hint"].is_null());
    }

    #[test]
    fn ignore_is_reversible_permanent_delete_is_not() {
        let db = Db::new();
        db.run(Method::Post, "/api/tasks", task());
        let (status, count, _) =
            db.run(Method::Post, "/api/ignore", json!({"task_id":"手工+作业"}));
        assert_eq!((status, count), (200, json!({"ignored":1})));
        let (_, data, _) = db.run(Method::Get, "/api/ignore", Value::Null);
        assert_eq!(data["items"][0]["title"], "人工测试");
        assert_eq!(data["items"][0]["course"], "本地课");
        let (_, removed, _) = db.run(
            Method::Delete,
            "/api/ignore?task_id=%E6%89%8B%E5%B7%A5%2B%E4%BD%9C%E4%B8%9A",
            Value::Null,
        );
        assert_eq!(removed, json!({"removed":1}));
        db.run(Method::Post, "/api/ignore", json!({"task_id":"手工+作业"}));
        let (_, removed, _) = db.run(
            Method::Post,
            "/api/delete",
            json!({"source":"manual","course":"本地课"}),
        );
        assert_eq!(
            removed,
            json!({"deleted":true,"tasks_deleted":1,"online_courses_deleted":0})
        );
        let (_, data, _) = db.run(Method::Get, "/api/ignore", Value::Null);
        assert_eq!(data["items"], json!([]));
        let (status, rejected, event) = db.run(Method::Post, "/api/tasks", task());
        assert_eq!((status, event), (409, None));
        assert_eq!(rejected["detail"]["code"], "permanently_deleted");
    }

    #[test]
    fn score_ignore_routes_hide_only_official_grades_and_can_restore() {
        let db = Db::new();
        let (status, _, _) = db.run(Method::Post, "/api/ignore",
            json!({"kind":"score", "source":"mooc", "course":"A"}));
        assert_eq!(status, 400);
        let (status, body, _) = db.run(Method::Post, "/api/ignore",
            json!({"kind":"score", "source":"jw", "course":"A"}));
        assert_eq!((status, body), (200, json!({"ignored": 0})));
        assert_eq!(db.run(Method::Get, "/api/ignore", Value::Null).1, json!({"items":[]}));
        let (_, body, _) = db.run(Method::Delete, "/api/ignore?kind=score&source=jw&course=A", Value::Null);
        assert_eq!(body, json!({"removed":1}));
    }

    #[test]
    fn timetable_note_round_trips_through_native_read_and_write() {
        let db = Db::new();
        let (_, created, _) = db.run(Method::Post, "/api/timetable",
            json!({"name":"合成课程", "day":1, "start":1, "end":2, "weeks":"1", "note":"  先预习  "}));
        assert_eq!(created["note"], "先预习");
        let id = created["id"].as_i64().unwrap();
        let path = format!("/api/timetable/{id}");
        assert_eq!(db.run(Method::Patch, &path, json!({"note":"字".repeat(1001)})).0, 422);
        let (_, patched, _) = db.run(Method::Patch, &path, json!({"note":"带教材"}));
        assert_eq!(patched["note"], "带教材");
        let connection = Connection::open(&db.0).unwrap();
        assert_eq!(crate::timetable::list(&connection).unwrap()[0]["note"], "带教材");
    }

    #[test]
    fn timetable_preserves_original_import_fingerprint_and_hides_its_tombstone() {
        let db = Db::new();
        let conn = Connection::open(&db.0).unwrap();
        conn.execute(
            "INSERT INTO timetable(day,start,end,name,weeks,room,teacher,updated_at,source)
           VALUES (1,1,2,'导入课','每周','甲','乙','2026-12-16T00:00:00','import')",
            [],
        )
        .unwrap();
        let original = conn
            .query_row("SELECT * FROM timetable WHERE id=1", [], timetable_row)
            .unwrap();
        let key = timetable_ref(&original);
        let (status, updated, reason) = db.run(
            Method::Patch,
            "/api/timetable/1",
            json!({"day":"星期二","weeks":"１－１６周（双）"}),
        );
        assert_eq!((status, reason), (200, Some("timetable")));
        assert_eq!(updated["day"], 2);
        assert_eq!(updated["source"], "import");
        let (status, _, event) = db.run(
            Method::Patch,
            "/api/timetable/1",
            json!({"start":5,"end":1}),
        );
        assert_eq!((status, event), (422, None));
        let (status, _, _) = db.run(Method::Delete, "/api/timetable/1", Value::Null);
        assert_eq!(status, 200);
        let actual: String = conn
            .query_row("SELECT ref FROM ignored WHERE kind='timetable'", [], |r| {
                r.get(0)
            })
            .unwrap();
        assert_eq!(actual, key);
        let (_, visible, _) = db.run(Method::Get, "/api/ignore", Value::Null);
        assert_eq!(visible["items"], json!([]));
        let (status,created,_) = db.run(Method::Post,"/api/timetable",
          json!({"name":"自选课 ★","day":7,"start":2,"weeks":"单周","教师":"丁","上课地点":"丙","credit":2.0})
        );
        assert_eq!(status, 201);
        assert_eq!(created["name"], "自选课");
        assert_eq!(created["room"], "丙");
        assert_eq!(created["credit"], "2.0");
        assert_eq!(created["source"], "manual");
        assert_eq!(
            db.run(Method::Delete, "/api/timetable", Value::Null).1,
            json!({"count":0})
        );
        let n: i64 = conn
            .query_row("SELECT COUNT(*) FROM ignored", [], |r| r.get(0))
            .unwrap();
        assert_eq!(n, 0);
    }
}
