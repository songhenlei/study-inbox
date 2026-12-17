//! Python Store-compatible SQLite schema and the isolated synthetic demo.

use std::fs::OpenOptions;
use std::path::Path;
use std::time::Duration;

use rusqlite::{Connection, TransactionBehavior, params};

use crate::Result;

const TIMETABLE: &str = "CREATE TABLE IF NOT EXISTS timetable (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    day INTEGER NOT NULL CHECK(day BETWEEN 1 AND 7),
    start INTEGER NOT NULL, end INTEGER NOT NULL,
    name TEXT NOT NULL, weeks TEXT NOT NULL, room TEXT NOT NULL,
    teacher TEXT NOT NULL, updated_at TEXT NOT NULL,
    kch TEXT, credit TEXT, note TEXT, source TEXT NOT NULL DEFAULT 'import', source_ref TEXT,
    CHECK(1 <= start AND start <= end AND end <= 12)
)";

fn columns(db: &Connection, table: &str) -> rusqlite::Result<Vec<String>> {
    // `table` is always one of our fixed identifiers, not request input.
    let mut statement = db.prepare(&format!("PRAGMA table_info({table})"))?;
    statement.query_map([], |row| row.get(1))?.collect()
}

fn ensure_columns(
    db: &Connection,
    table: &str,
    cols: &[String],
    additions: &[(&str, &str)],
) -> rusqlite::Result<()> {
    for (name, definition) in additions {
        if !cols.iter().any(|col| col == name) {
            db.execute(
                &format!("ALTER TABLE {table} ADD COLUMN {name} {definition}"),
                [],
            )?;
        }
    }
    Ok(())
}

pub(crate) fn init(db: &Path) -> Result<()> {
    let mut conn = Connection::open(db)?;
    conn.busy_timeout(Duration::from_secs(5))?;
    conn.execute_batch(
        "PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL; PRAGMA temp_store=MEMORY;",
    )?;
    let tx = conn.transaction_with_behavior(TransactionBehavior::Immediate)?;
    tx.execute_batch(
        "
        CREATE TABLE IF NOT EXISTS tasks (
            id TEXT PRIMARY KEY, source TEXT, native_id TEXT, type TEXT, title TEXT,
            course TEXT, start_at TEXT, due_at TEXT, due_date_hint TEXT, status TEXT,
            url TEXT, url_kind TEXT, source_state TEXT, last_synced_at TEXT,
            confirmed_at TEXT, created_at TEXT, updated_at TEXT
        );
        CREATE TABLE IF NOT EXISTS ignored (
            kind TEXT NOT NULL, ref TEXT NOT NULL, created_at TEXT, PRIMARY KEY(kind, ref)
        );
        CREATE TABLE IF NOT EXISTS deleted (
            kind TEXT NOT NULL, ref TEXT NOT NULL, created_at TEXT, PRIMARY KEY(kind, ref)
        );
        CREATE TABLE IF NOT EXISTS course_scores (
            source TEXT NOT NULL, course TEXT NOT NULL, score TEXT, max_score TEXT,
            class_avg TEXT, attendance TEXT, gpa TEXT, gpa_credit TEXT, credit TEXT,
            updated_at TEXT, PRIMARY KEY(source, course)
        );
        CREATE TABLE IF NOT EXISTS meta (
            key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS online_courses (
            source TEXT NOT NULL, course_id TEXT NOT NULL, name TEXT NOT NULL,
            data TEXT NOT NULL, updated_at TEXT NOT NULL, PRIMARY KEY(source, course_id)
        );
        CREATE INDEX IF NOT EXISTS idx_tasks_source_type ON tasks(source, type);
        CREATE INDEX IF NOT EXISTS idx_tasks_status_due ON tasks(status, due_at);
    ",
    )?;
    ensure_columns(
        &tx,
        "tasks",
        &columns(&tx, "tasks")?,
        &[("due_date_hint", "TEXT")],
    )?;
    ensure_columns(
        &tx,
        "course_scores",
        &columns(&tx, "course_scores")?,
        &[("gpa", "TEXT"), ("gpa_credit", "TEXT"), ("credit", "TEXT")],
    )?;
    tx.execute(TIMETABLE, [])?;
    let timetable_cols = columns(&tx, "timetable")?;
    ensure_columns(
        &tx,
        "timetable",
        &timetable_cols,
        &[
            ("kch", "TEXT"),
            ("credit", "TEXT"),
            ("note", "TEXT"),
            ("source", "TEXT NOT NULL DEFAULT 'import'"),
            ("source_ref", "TEXT"),
        ],
    )?;
    if !timetable_cols.iter().any(|col| col == "id") {
        // A pre-ID timetable used rowid in the UI. Carry it over so old
        // references still address the same entry after migration.
        tx.execute("ALTER TABLE timetable RENAME TO timetable_without_id", [])?;
        tx.execute(TIMETABLE, [])?;
        tx.execute_batch(
            "
            INSERT INTO timetable(id, day, start, end, name, weeks, room, teacher,
                                  kch, credit, note, source, updated_at, source_ref)
            SELECT rowid, day, start, end, name, weeks, room, teacher,
                   kch, credit, note, source, updated_at, source_ref FROM timetable_without_id;
            DROP TABLE timetable_without_id;
        ",
        )?;
    }
    tx.commit()?;
    Ok(())
}

/// Initialize a new synthetic demo file. Refuses *any* existing path (including
/// an empty file or symlink) to protect the user's real DB if misconfigured.
/// The caller owns the demo directory and removes it when the process stops.
pub(crate) fn seed_demo(db: &Path) -> Result<()> {
    drop(OpenOptions::new().write(true).create_new(true).open(db)?);
    init(db)?;
    let mut conn = Connection::open(db)?;
    let tx = conn.transaction_with_behavior(TransactionBehavior::Immediate)?;
    // All relative dates share one Beijing clock snapshot, including if seeded
    // right around midnight; store timestamps have no offset, like Python.
    let stamp: String = tx.query_row(
        "SELECT strftime('%Y-%m-%dT%H:%M:%S', 'now', '+8 hours')",
        [],
        |row| row.get(0),
    )?;
    let fixtures = [
        (
            "chaoxing",
            "demo-hw-1",
            "homework",
            "高等数学（示例）",
            "极限练习",
            1,
            Some("21:00:00"),
            "todo",
        ),
        (
            "chaoxing",
            "demo-hw-2",
            "homework",
            "程序设计（示例）",
            "循环与数组",
            4,
            Some("21:00:00"),
            "todo",
        ),
        (
            "yiban",
            "demo-exam-1",
            "exam",
            "程序设计（示例）",
            "期末考试安排",
            6,
            Some("14:00:00"),
            "unknown",
        ),
        (
            "manual",
            "demo-note-1",
            "notice",
            "大学物理（示例）",
            "实验报告",
            3,
            None,
            "unknown",
        ),
    ];
    for (source, native_id, kind, course, title, days, time, status) in fixtures {
        let date: String = tx.query_row(
            "SELECT date(?1, ?2)",
            params![stamp, format!("+{days} days")],
            |row| row.get(0),
        )?;
        let (due_at, due_date_hint) = match time {
            Some(time) => (Some(format!("{date}T{time}")), None),
            None => (None, Some(date)),
        };
        tx.execute(
            "INSERT INTO tasks(id, source, native_id, type, course, title, due_at, due_date_hint,
                status, url_kind, source_state, created_at, updated_at)
             VALUES(?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, 'none', 'ok', ?10, ?10)",
            params![
                format!("{source}:{native_id}"),
                source,
                native_id,
                kind,
                course,
                title,
                due_at,
                due_date_hint,
                status,
                stamp
            ],
        )?;
    }
    tx.commit()?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::fs;
    use std::path::PathBuf;
    use std::sync::atomic::{AtomicU64, Ordering};

    struct TestDir(PathBuf);
    impl TestDir {
        fn new() -> Self {
            static COUNTER: AtomicU64 = AtomicU64::new(0);
            loop {
                let p = std::env::temp_dir().join(format!(
                    "study-schema-{}-{}",
                    std::process::id(),
                    COUNTER.fetch_add(1, Ordering::Relaxed)
                ));
                match fs::create_dir(&p) {
                    Ok(()) => return Self(p),
                    Err(e) if e.kind() == std::io::ErrorKind::AlreadyExists => continue,
                    Err(e) => panic!("cannot create test directory: {e}"),
                }
            }
        }
    }
    impl Drop for TestDir {
        fn drop(&mut self) {
            let _ = fs::remove_dir_all(&self.0);
        }
    }

    #[test]
    fn fresh_schema_matches_python_columns_and_is_idempotent() -> Result<()> {
        let dir = TestDir::new();
        let path = dir.0.join("fresh.sqlite3");
        init(&path)?;
        let db = Connection::open(&path)?;
        for (table, fields) in [
            (
                "tasks",
                "id source native_id type title course start_at due_at due_date_hint status url url_kind source_state last_synced_at confirmed_at created_at updated_at",
            ),
            (
                "course_scores",
                "source course score max_score class_avg attendance gpa gpa_credit credit updated_at",
            ),
            (
                "timetable",
                "id day start end name weeks room teacher updated_at kch credit note source source_ref",
            ),
            ("ignored", "kind ref created_at"),
            ("deleted", "kind ref created_at"),
            ("meta", "key value updated_at"),
            ("online_courses", "source course_id name data updated_at"),
        ] {
            assert_eq!(
                columns(&db, table)?,
                fields.split_whitespace().collect::<Vec<_>>()
            );
        }
        assert_eq!(
            db.query_row("PRAGMA journal_mode", [], |r| r.get::<_, String>(0))?,
            "wal"
        );
        db.execute(
            "INSERT INTO meta VALUES ('calendar_weeks', '15', 'stamp')",
            [],
        )?;
        init(&path)?;
        assert_eq!(
            db.query_row("SELECT value FROM meta", [], |r| r.get::<_, String>(0))?,
            "15"
        );
        Ok(())
    }

    const OLD_SCHEMA: &str = "CREATE TABLE tasks (id TEXT PRIMARY KEY, source TEXT, native_id TEXT,
        type TEXT, title TEXT, course TEXT, start_at TEXT, due_at TEXT, status TEXT, url TEXT,
        url_kind TEXT, source_state TEXT, last_synced_at TEXT, confirmed_at TEXT, created_at TEXT, updated_at TEXT);
        CREATE TABLE course_scores(source TEXT NOT NULL, course TEXT NOT NULL, score TEXT, max_score TEXT,
            class_avg TEXT, attendance TEXT, updated_at TEXT, PRIMARY KEY(source, course));
        CREATE TABLE timetable(day INTEGER NOT NULL, start INTEGER NOT NULL, end INTEGER NOT NULL,
            name TEXT NOT NULL, weeks TEXT NOT NULL, room TEXT NOT NULL, teacher TEXT NOT NULL, updated_at TEXT NOT NULL);";

    #[test]
    fn migration_preserves_old_task_score_and_timetable_rowid() -> Result<()> {
        let dir = TestDir::new();
        let path = dir.0.join("old.sqlite3");
        let db = Connection::open(&path)?;
        db.execute_batch(OLD_SCHEMA)?;
        db.execute_batch("INSERT INTO tasks (id,source,status,due_at) VALUES ('manual:item','manual','done','2026-12-16T09:00:00');
           INSERT INTO course_scores(source,course,score) VALUES ('fixture','实验课','98.50');
           INSERT INTO timetable(rowid,day,start,end,name,weeks,room,teacher,updated_at) VALUES (42,2,3,4,'实验课','1-10','A102','','stamp');")?;
        init(&path)?;
        init(&path)?;
        let (status, due_at, date_hint): (String, String, Option<String>) =
            db.query_row("SELECT status,due_at,due_date_hint FROM tasks", [], |r| {
                Ok((r.get(0)?, r.get(1)?, r.get(2)?))
            })?;
        assert_eq!(
            (status.as_str(), due_at.as_str(), date_hint),
            ("done", "2026-12-16T09:00:00", None)
        );
        let (score, gpa): (String, Option<String>) =
            db.query_row("SELECT score,gpa FROM course_scores", [], |r| {
                Ok((r.get(0)?, r.get(1)?))
            })?;
        assert_eq!((score.as_str(), gpa), ("98.50", None));
        let tt: (i64, String, String, Option<String>) =
            db.query_row("SELECT id,source,name,source_ref FROM timetable", [], |r| {
                Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?))
            })?;
        assert_eq!(
            (tt.0, tt.1.as_str(), tt.2.as_str(), tt.3),
            (42, "import", "实验课", None)
        );
        db.execute("INSERT INTO timetable(day,start,end,name,weeks,room,teacher,updated_at) VALUES (2,3,4,'新增','1-10','','','stamp')", [])?;
        assert!(db.last_insert_rowid() > 42);
        Ok(())
    }

    #[test]
    fn failing_migration_rolls_back_without_replacing_legacy_rows() -> Result<()> {
        let dir = TestDir::new();
        let path = dir.0.join("old-invalid.sqlite3");
        let db = Connection::open(&path)?;
        db.execute_batch(OLD_SCHEMA)?;
        db.execute(
            "INSERT INTO timetable VALUES (9,3,4,'坏数据','1-10','','','stamp')",
            [],
        )?;
        assert!(init(&path).is_err());
        assert!(!columns(&db, "timetable")?.iter().any(|col| col == "id"));
        assert!(
            !columns(&db, "tasks")?
                .iter()
                .any(|col| col == "due_date_hint")
        );
        assert_eq!(
            db.query_row("SELECT day FROM timetable", [], |r| r.get::<_, i64>(0))?,
            9
        );
        Ok(())
    }

    #[test]
    fn demo_is_readable_date_only_and_never_overwrites() -> Result<()> {
        let dir = TestDir::new();
        let path = dir.0.join("demo.sqlite3");
        seed_demo(&path)?;
        let conn = Connection::open(&path)?;
        assert_eq!(
            conn.query_row("SELECT count(*) FROM tasks", [], |r| r.get::<_, i64>(0))?,
            4
        );
        assert_eq!(
            conn.query_row(
                "SELECT count(*) FROM tasks WHERE url IS NOT NULL OR last_synced_at IS NOT NULL",
                [],
                |r| r.get::<_, i64>(0)
            )?,
            0
        );
        let (due, hint, expected): (Option<String>, String, String) = conn.query_row(
            "SELECT due_at, due_date_hint, date(created_at,'+3 days') FROM tasks WHERE id='manual:demo-note-1'",
            [], |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)))?;
        assert!(due.is_none());
        assert_eq!(hint, expected);
        assert!(seed_demo(&path).is_err());
        let real = dir.0.join("existing.sqlite3");
        fs::write(&real, b"untouched")?;
        assert!(seed_demo(&real).is_err());
        assert_eq!(fs::read(&real)?, b"untouched");
        Ok(())
    }
}
