//! Offline task intake for user-selected, normalized JSON. Never invokes a provider.
use crate::{Reply, error, import_export, json, local_write};
use rusqlite::{Connection, OpenFlags, OptionalExtension, TransactionBehavior, params};
use serde_json::{Map, Value, json as value};
use std::{collections::HashMap, path::Path, time::Duration};

pub(crate) const PATH: &str = "/api/import/tasks-json";
pub(crate) const MAX_BODY: usize = 2 * 1024 * 1024;

#[derive(Clone, Debug, PartialEq, Eq)]
struct Task {
    source: String,
    native_id: Option<String>,
    kind: String,
    title: String,
    course: Option<String>,
    start: Option<String>,
    due: Option<String>,
    date_hint: Option<String>,
}

fn text<'a>(row: &'a Map<String, Value>, key: &str, max: usize) -> Result<Option<&'a str>, String> {
    match row.get(key) {
        None | Some(Value::Null) => Ok(None),
        Some(Value::String(s)) if s.len() <= max && !s.chars().any(char::is_control) => {
            Ok((!s.trim().is_empty()).then_some(s.as_str()))
        }
        _ => Err(format!("{key} 格式或长度不正确")),
    }
}

fn required<'a>(row: &'a Map<String, Value>, key: &str, max: usize) -> Result<&'a str, String> {
    text(row, key, max)?.ok_or_else(|| format!("缺少 {key}"))
}

fn task(row: &Value) -> Result<(String, Task, bool), String> {
    let row = row.as_object().ok_or("任务必须是 JSON 对象")?;
    let source = required(row, "source", 16)?;
    if !matches!(source, "manual" | "chaoxing" | "yiban" | "yuketang" | "jw" | "mooc") {
        return Err("不支持的 source".into());
    }
    let kind = required(row, "type", 16)?;
    if !matches!(kind, "homework" | "exam" | "course" | "notice") {
        return Err("不支持的 type".into());
    }
    let title = required(row, "title", 4096)?;
    let course = text(row, "course", 2048)?;
    let native_id = text(row, "native_id", 512)?;
    let start = local_write::normalize_due(text(row, "start_at", 64)?)?;
    let due = local_write::normalize_due(text(row, "due_at", 64)?)?;
    let hint = local_write::normalize_date_hint(text(row, "due_date_hint", 32)?)?;
    if due.is_some() && hint.is_some() {
        return Err("due_at 和 due_date_hint 只能填写一个".into());
    }
    // Existing Python exports identify tasks by source/native_id or stable hash.
    // Never let a file redirect a row to an unrelated explicit primary key.
    let id = match native_id {
        Some(n) => format!("{source}:{n}"),
        None => import_export::make_id(source, title, course, kind),
    };
    if row.get("id").is_some_and(|v| !v.is_null() && v.as_str() != Some(id.as_str())) {
        return Err("id 与 source/native_id 或任务内容不匹配".into());
    }
    // Links may contain tokens or start a timed exam. Deliberately do not import
    // any URL, cookies, credentials, completion claims or last-sync metadata.
    let link_omitted = row.get("url").is_some_and(|v| !v.is_null() && v.as_str() != Some(""));
    Ok((id, Task {
        source: source.into(), native_id: native_id.map(str::to_owned),
        kind: kind.into(), title: title.into(), course: course.map(str::to_owned),
        start, due, date_hint: hint,
    }, link_omitted))
}

pub(crate) fn validate_one(row: &Value) -> Result<(), String> {
    task(row).map(|_| ())
}

#[derive(Default)]
struct Summary {
    add: usize,
    same: usize,
    conflicts: Vec<usize>,
    blocked: usize,
    links: usize,
}
impl Summary {
    fn into_json(self, apply: bool) -> Value {
        value!({
            "mode": if apply { "apply" } else { "preview" },
            "would_add": if apply { 0 } else { self.add },
            "added": if apply { self.add } else { 0 },
            "unchanged": self.same,
            "conflict_rows": self.conflicts,
            "permanently_deleted": self.blocked,
            "links_omitted": self.links,
        })
    }
}

fn process(db: &Path, tasks: Vec<(String, Task, bool)>, apply: bool) -> rusqlite::Result<Summary> {
    let flags = if apply { OpenFlags::SQLITE_OPEN_READ_WRITE } else { OpenFlags::SQLITE_OPEN_READ_ONLY };
    let mut connection = Connection::open_with_flags(db, flags)?;
    connection.busy_timeout(Duration::from_secs(3))?;
    let behavior = if apply { TransactionBehavior::Immediate } else { TransactionBehavior::Deferred };
    let tx = connection.transaction_with_behavior(behavior)?;
    let mut summary = Summary::default();
    let mut seen = HashMap::<String, Task>::new();
    let stamp = local_write::now();
    {
        let mut exists = tx.prepare("SELECT source,native_id,type,title,course,start_at,due_at,due_date_hint FROM tasks WHERE id=?1")?;
        let mut deleted = tx.prepare("SELECT EXISTS(SELECT 1 FROM deleted WHERE
            (kind='task' AND ref=?1) OR (kind='course' AND ref=?2))")?;
        // Prepare the writer only when applying; preview uses an actual read-only connection.
        let mut insert = apply.then(|| tx.prepare("INSERT INTO tasks
            (id,source,native_id,type,title,course,start_at,due_at,due_date_hint,
             status,url_kind,source_state,created_at,updated_at)
            VALUES (?1,?2,?3,?4,?5,?6,?7,?8,?9,'unknown','none',?10,?11,?11)")).transpose()?;
        for (i, (id, task, link_omitted)) in tasks.into_iter().enumerate() {
            summary.links += usize::from(link_omitted);
            let course_ref = format!("{}|{}", task.source, task.course.as_deref().unwrap_or_default());
            if deleted.query_row(params![id, course_ref], |r| r.get::<_, bool>(0))? {
                summary.blocked += 1;
                continue;
            }
            let prior = if let Some(seen) = seen.get(&id) {
                Some(seen.clone())
            } else {
                exists.query_row([&id], |r| Ok(Task {
                    source: r.get(0)?, native_id: r.get(1)?, kind: r.get(2)?, title: r.get(3)?,
                    course: r.get(4)?, start: r.get(5)?, due: r.get(6)?, date_hint: r.get(7)?,
                })).optional()?
            };
            if let Some(prior) = prior {
                if prior == task { summary.same += 1; } else { summary.conflicts.push(i + 1); }
                continue;
            }
            if let Some(insert) = &mut insert {
                let state = if task.source == "manual" { "manual" } else { "stale" };
                insert.execute(params![id, task.source, task.native_id, task.kind, task.title,
                    task.course, task.start, task.due, task.date_hint, state, stamp])?;
            }
            seen.insert(id, task);
            summary.add += 1;
        }
    }
    tx.commit()?;
    Ok(summary)
}

pub(crate) fn run(db: &Path, body: &[u8]) -> (Reply, bool) {
    let Ok(Value::Object(input)) = serde_json::from_slice::<Value>(body) else {
        return (error(422, "请提供包含 tasks 数组的 JSON 对象"), false);
    };
    let apply = match input.get("mode").and_then(Value::as_str) {
        None if !input.contains_key("mode") => false,
        Some("preview") => false,
        Some("apply") => true,
        _ => return (error(422, "mode 必须为 preview 或 apply"), false),
    };
    let Some(rows) = input.get("tasks").and_then(Value::as_array) else {
        return (error(422, "请提供 tasks 数组"), false);
    };
    if rows.is_empty() || rows.len() > 1000 {
        return (error(422, "请提供 1–1000 条任务"), false);
    }
    let mut parsed = Vec::with_capacity(rows.len());
    for (i, row) in rows.iter().enumerate() {
        match task(row) {
            Ok(row) => parsed.push(row),
            Err(detail) => return (error(422, &format!("第 {} 条：{detail}", i + 1)), false),
        }
    }
    match process(db, parsed, apply) {
        Ok(summary) => {
            let changed = apply && summary.add > 0;
            (json(summary.into_json(apply).to_string().into_bytes()), changed)
        }
        Err(_) => (error(503, "本地导入未完成；没有部分写入，请稍后重试"), false),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn native_ids_match_existing_store_and_cannot_be_redirected() {
        let mut data = value!({"source":"jw","native_id":"exam-1","type":"exam","title":"期末考试",
                               "due_at":"2027-01-08T01:00:00Z","url":"https://example.invalid/private"});
        let (id, parsed, dropped) = task(&data).unwrap();
        assert_eq!(id, "jw:exam-1");
        assert_eq!(parsed.due.as_deref(), Some("2027-01-08T09:00:00"));
        assert!(dropped);
        data["id"] = value!("manual-row");
        assert!(task(&data).is_err());
    }

    #[test]
    fn previews_and_applies_insertions_without_changing_local_history() {
        let dir = tempfile::tempdir().unwrap();
        let db = dir.path().join("fixture.sqlite3");
        crate::schema::init(&db).unwrap();
        let first = value!({"source":"jw","native_id":"hw-1","type":"homework","title":"作业","due_at":"2027-01-08T09:00:00"});
        let mut conflict = first.clone();
        conflict["due_at"] = value!("2027-01-09T09:00:00");
        let batch = vec![task(&first).unwrap(), task(&first).unwrap(), task(&conflict).unwrap()];
        let s = process(&db, batch.clone(), false).unwrap();
        assert_eq!((s.add, s.same, s.conflicts), (1, 1, vec![3]));
        let conn = Connection::open(&db).unwrap();
        assert_eq!(conn.query_row("SELECT count(*) FROM tasks", [], |r| r.get::<_, i64>(0)).unwrap(), 0);
        assert_eq!(process(&db, batch.clone(), true).unwrap().add, 1);
        conn.execute("UPDATE tasks SET status='done', confirmed_at='local' WHERE id='jw:hw-1'", []).unwrap();
        let s = process(&db, batch, true).unwrap();
        assert_eq!((s.add, s.same, s.conflicts), (0, 2, vec![3]));
        let (status, stamp): (String, String) = conn.query_row(
            "SELECT status,confirmed_at FROM tasks WHERE id='jw:hw-1'", [], |r| Ok((r.get(0)?,r.get(1)?))).unwrap();
        assert_eq!((status.as_str(), stamp.as_str()), ("done", "local"));
    }
}
