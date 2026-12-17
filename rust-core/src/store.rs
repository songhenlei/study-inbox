use std::collections::{HashMap, HashSet};
use std::hash::{DefaultHasher, Hash, Hasher};
use std::path::Path;

use rusqlite::{Connection, OpenFlags, types::ValueRef};
use serde_json::{Value, json};

use crate::{Result, courses, timetable};

pub struct Payload {
    pub body: Vec<u8>,
    pub etag: Option<String>,
}

pub struct Store {
    db: Connection,
    version: i64,
    cache: HashMap<String, Payload>,
}

type ReadQuery = fn(&Connection) -> Result<Value>;

pub fn query(path: &str) -> Option<ReadQuery> {
    match path {
        "/api/tasks" => Some(tasks),
        "/api/online-courses" => Some(courses::list),
        "/api/grades" => Some(grades),
        "/api/timetable" => Some(timetable::list),
        "/api/calendar" => Some(calendar),
        _ => None,
    }
}

impl Store {
    pub fn open(path: &Path) -> Result<Self> {
        let db = Connection::open_with_flags(path, OpenFlags::SQLITE_OPEN_READ_ONLY)?;
        if !db.is_readonly("main")? {
            return Err("expected a read-only database".into());
        }
        db.execute_batch("PRAGMA query_only=ON; PRAGMA temp_store=MEMORY;")?;
        // A new or old database may still be getting initialized by Python.
        db.prepare("SELECT due_date_hint FROM tasks LIMIT 0")?;
        Ok(Self {
            db,
            version: 0,
            cache: HashMap::new(),
        })
    }

    pub fn read(&mut self, path: &str, build: ReadQuery) -> Result<&Payload> {
        // Compare on the same connection. A commit by another process (including
        // a WAL commit) invalidates all cached responses, even for equal-size edits.
        let version = self.db.query_row("PRAGMA data_version", [], |r| r.get(0))?;
        if self.version != version {
            self.cache.clear();
            self.version = version;
        }
        // The calendar depends on today's local date as well as the database.
        if path == "/api/calendar" || !self.cache.contains_key(path) {
            let body = serde_json::to_vec(&build(&self.db)?)?;
            let etag = (path == "/api/tasks").then(|| {
                let mut hash = DefaultHasher::new();
                body.hash(&mut hash);
                format!("\"t-{:016x}-{}\"", hash.finish(), body.len())
            });
            self.cache.insert(path.to_owned(), Payload { body, etag });
        }
        Ok(&self.cache[path])
    }
}

// Only the columns explicitly selected by the read endpoints become JSON fields.
pub fn rows(db: &Connection, sql: &str) -> Result<Vec<Value>> {
    let mut stmt = db.prepare(sql)?;
    let names: Vec<_> = stmt.column_names().into_iter().map(str::to_owned).collect();
    let mut cursor = stmt.query([])?;
    let mut result = Vec::new();
    while let Some(row) = cursor.next()? {
        let mut object = serde_json::Map::new();
        for (i, key) in names.iter().enumerate() {
            let value = match row.get_ref(i)? {
                ValueRef::Null => Value::Null,
                ValueRef::Text(s) => Value::from(std::str::from_utf8(s)?),
                ValueRef::Integer(n) => Value::from(n),
                _ => return Err(format!("unexpected SQLite type in {key}").into()),
            };
            object.insert(key.clone(), value);
        }
        result.push(Value::Object(object));
    }
    Ok(result)
}

fn tasks(db: &Connection) -> Result<Value> {
    let mut tasks = rows(db, "
        WITH hidden AS (
            SELECT kind, ref FROM ignored WHERE kind IN ('task','course')
            UNION SELECT kind, ref FROM deleted WHERE kind IN ('task','course')
        )
        SELECT id, source, native_id, type, title, course, start_at, due_at, due_date_hint,
               status, url, url_kind, source_state, last_synced_at, confirmed_at, created_at, updated_at
        FROM tasks t
        WHERE NOT EXISTS (SELECT 1 FROM hidden WHERE kind='task' AND ref=t.id)
          AND NOT EXISTS (SELECT 1 FROM hidden WHERE kind='course'
              AND ref=coalesce(t.source,'None') || '|' || coalesce(t.course,'None'))
        ORDER BY due_at IS NULL, due_at, id")?;
    // Python prunes historical quizzes on startup. Never delete them here.
    tasks.retain(|t| !is_quiz(t));
    Ok(Value::Array(tasks))
}

fn is_quiz(task: &Value) -> bool {
    if task["type"] != "homework"
        || !matches!(task["source"].as_str(), Some("chaoxing" | "yuketang"))
    {
        return false;
    }
    let title = task["title"].as_str().unwrap_or_default();
    let contains = |words: &[&str]| words.iter().any(|w| title.contains(w));
    if contains(&["作业", "实验", "报告", "论文", "设计", "汇报"]) {
        return false;
    }
    contains(&[
        "章节测验", "章节测试", "章节练习", "随堂测验", "随堂测试", "随堂练习",
        "课堂测验", "课堂测试", "课堂练习", "单元测验", "单元测试", "小测", "自测",
    ]) || (task["due_at"].as_str().is_none_or(str::is_empty)
        && contains(&["练习", "测验", "测试", "习题"]))
}

fn score_text<'a>(value: &'a Value, field: &str) -> Option<&'a str> {
    let text = value.as_str()?.trim();
    let number = if field == "attendance" {
        text.strip_suffix('%').unwrap_or(text)
    } else {
        text
    };
    if !number.is_ascii() {
        return None;
    }
    let n = number.trim().parse::<f64>().ok()?;
    (n.is_finite() && (field != "score" || n > 0.0)).then_some(text)
}

fn grades(db: &Connection) -> Result<Value> {
    grade_rows(db, false)
}

pub fn grades_with_ignored(db: &Connection) -> Result<Value> {
    grade_rows(db, true)
}

fn grade_rows(db: &Connection, include_ignored: bool) -> Result<Value> {
    let mut statement = db.prepare("SELECT ref FROM ignored WHERE kind='score'")?;
    let hidden = statement.query_map([], |row| row.get::<_, String>(0))?
        .collect::<rusqlite::Result<HashSet<_>>>()?;
    let mut scores = rows(db, "
        SELECT source, course, score, max_score, class_avg, attendance, gpa, gpa_credit, credit, updated_at
        FROM course_scores WHERE source = 'jw' ORDER BY course, source")?;
    scores.retain_mut(|row| {
        let course = row["course"].as_str().unwrap_or_default().trim();
        if course.is_empty() || course.contains('\0') {
            return false;
        }
        let Some(score) = score_text(&row["score"], "score") else {
            return false;
        };
        let ignored = hidden.contains(&format!("jw|{course}"));
        if ignored && !include_ignored {
            return false;
        }
        let score = Value::from(score);
        row["course"] = Value::from(course);
        row["score"] = score;
        if include_ignored {
            row["ignored"] = json!(ignored);
        }
        for key in ["max_score", "class_avg", "attendance", "gpa", "gpa_credit", "credit"] {
            row[key] = json!(score_text(&row[key], key));
        }
        true
    });
    Ok(Value::Array(scores))
}

fn calendar(db: &Connection) -> Result<Value> {
    // Stored dates are ISO YYYY-MM-DD. Jump to Sunday and back six days to get
    // the Monday of week one. SQLite's localtime follows the machine, as date.today() does.
    let mut stmt = db.prepare("
        WITH dates AS (
            SELECT (SELECT value FROM meta WHERE key='calendar_start') AS start,
                   nullif((SELECT value FROM meta WHERE key='calendar_end'),'') AS end,
                   (SELECT value FROM meta WHERE key='calendar_weeks') AS weeks
        )
        SELECT start, end, weeks,
               CASE WHEN date(start,'+0 days')=start AND substr(start,1,4)<>'0000'
                    THEN CAST(julianday(date('now','localtime'))
                              - julianday(start,'weekday 0','-6 days') AS INTEGER)
               END
        FROM dates")?;
    Ok(stmt.query_row([], |row| {
        let start: Option<String> = row.get(0)?;
        let end: Option<String> = row.get(1)?;
        let weeks = row
            .get::<_, Option<String>>(2)?
            .filter(|s| s.bytes().all(|b| b.is_ascii_digit()))
            .and_then(|s| s.parse::<i64>().ok());
        let days: Option<i64> = row.get(3)?;
        Ok(json!({
            "start": days.and(start),
            "end": end,
            "weeks": weeks,
            "current_week": days.map(|n| if n < 0 { 0 } else { n / 7 + 1 })
        }))
    })?)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn quiz_exclusions_keep_exams_assignments_and_timed_exercises() {
        let mut task = json!({"type": "homework", "source": "chaoxing", "title": "单元练习"});
        assert!(is_quiz(&task));
        task["due_at"] = json!("2030-01-01T09:00:00");
        assert!(!is_quiz(&task));
        task["title"] = json!("随堂测验");
        assert!(is_quiz(&task));
        task["title"] = json!("随堂测验报告");
        assert!(!is_quiz(&task));
        task["title"] = json!("随堂测验");
        task["type"] = json!("exam");
        assert!(!is_quiz(&task));
    }

    #[test]
    fn grades_only_returns_official_jw_scores() {
        let db = Connection::open_in_memory().unwrap();
        db.execute_batch("CREATE TABLE course_scores (source TEXT NOT NULL, course TEXT NOT NULL, score TEXT, max_score TEXT, class_avg TEXT, attendance TEXT, gpa TEXT, gpa_credit TEXT, credit TEXT, updated_at TEXT); CREATE TABLE ignored(kind TEXT, ref TEXT);").unwrap();
        db.execute("INSERT INTO course_scores(source,course,score) VALUES ('jw',' 高等数学 ','92')", []).unwrap();
        db.execute("INSERT INTO course_scores(source,course,score) VALUES ('yuketang','近现代史纲要','98')", []).unwrap();
        let out = grades(&db).unwrap();
        let scores = out.as_array().unwrap();
        assert_eq!(scores.len(), 1);
        assert_eq!(scores[0]["source"], "jw");
        assert_eq!(scores[0]["course"], "高等数学");
        assert!(scores[0].get("ignored").is_none());
        assert_eq!(grades_with_ignored(&db).unwrap()[0]["ignored"], false);
        db.execute("INSERT INTO ignored VALUES('score','jw|高等数学')", []).unwrap();
        assert_eq!(grades(&db).unwrap(), json!([]));
        assert_eq!(grades_with_ignored(&db).unwrap()[0]["ignored"], true);
    }

    #[test]
    fn score_strings_preserve_precision_and_exclude_metadata() {
        assert_eq!(score_text(&json!(" 88.50 "), "score"), Some("88.50"));
        assert_eq!(score_text(&json!("90%"), "attendance"), Some("90%"));
        assert_eq!(score_text(&json!("0"), "class_avg"), Some("0"));
        for text in ["0", "-1", "1_0", "NaN", "inf", "90%", "private"] {
            assert_eq!(score_text(&json!(text), "score"), None);
        }
    }
}
