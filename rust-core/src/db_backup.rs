//! A consistent local snapshot, including committed pages still in the WAL.
use rusqlite::{Connection, OpenFlags, backup::{Backup, StepResult}};
use std::{fs, path::Path, thread, time::{Duration, Instant}};
use crate::Result;

pub(crate) fn export(source: &Path, destination: &Path) -> Result<()> {
    let destination = std::path::absolute(destination)?;
    let parent = destination.parent().ok_or("备份文件路径无效")?;
    if destination.symlink_metadata().is_ok() {
        return Err("备份目标已存在，未覆盖".into());
    }
    let source = Connection::open_with_flags(source, OpenFlags::SQLITE_OPEN_READ_ONLY)?;
    source.busy_timeout(Duration::from_millis(300))?;
    // Do not accept an arbitrary SQLite file as an Inbox backup.
    let is_inbox: bool = source.query_row(
        "SELECT EXISTS(SELECT 1 FROM sqlite_master WHERE name='tasks' AND type='table')", [], |r| r.get(0),
    )?;
    if !is_inbox {
        return Err("所选数据库不是 Study Inbox 数据库".into());
    }

    // Build in the destination directory; a failed backup never publishes a
    // partial result at the requested filename. The final publish is no-clobber.
    let tmp = tempfile::Builder::new().prefix(".study-inbox-backup-").tempfile_in(parent)?.into_temp_path();
    let mut target = Connection::open_with_flags(&tmp, OpenFlags::SQLITE_OPEN_READ_WRITE)?;
    let deadline = Instant::now() + Duration::from_secs(25);
    {
        let backup = Backup::new(&source, &mut target)?;
        loop {
            if Instant::now() >= deadline {
                return Err("数据库备份超时；原库及目标文件未改动".into());
            }
            match backup.step(256)? {
                StepResult::Done => break,
                StepResult::Busy | StepResult::Locked => thread::sleep(Duration::from_millis(30)),
                _ => {}
            }
        }
    }
    // Publish one SQLite file, not a database that still needs a sidecar.
    let mode: String = target.query_row("PRAGMA journal_mode=DELETE", [], |r| r.get(0))?;
    if mode.to_ascii_lowercase() != "delete" {
        return Err("无法生成独立 SQLite 备份".into());
    }
    let check: String = target.query_row("PRAGMA quick_check(1)", [], |r| r.get(0))?;
    if check != "ok" {
        return Err("备份校验失败；未发布备份文件".into());
    }
    target.close().map_err(|(_, e)| e)?;
    fs::OpenOptions::new().read(true).write(true).open(&tmp)?.sync_all()?;
    tmp.persist_noclobber(destination)?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn online_snapshot_copies_committed_wal_not_pending_write() {
        let dir = tempfile::tempdir().unwrap();
        let source = dir.path().join("current.sqlite3");
        let output = dir.path().join("snapshot.sqlite3");
        let original = Connection::open(&source).unwrap();
        original.execute_batch("PRAGMA journal_mode=WAL; PRAGMA wal_autocheckpoint=0;
            CREATE TABLE tasks(id TEXT PRIMARY KEY); INSERT INTO tasks VALUES('committed');").unwrap();
        assert!(source.with_extension("sqlite3-wal").is_file());
        original.execute_batch("BEGIN IMMEDIATE; INSERT INTO tasks VALUES('pending');").unwrap();
        export(&source, &output).unwrap();
        let copied = Connection::open_with_flags(&output, OpenFlags::SQLITE_OPEN_READ_ONLY).unwrap();
        let all: Vec<String> = copied.prepare("SELECT id FROM tasks").unwrap()
            .query_map([], |r| r.get(0)).unwrap().collect::<rusqlite::Result<_>>().unwrap();
        assert_eq!(all, ["committed"]);
        assert!(export(&source, &output).is_err());
        assert!(export(&source, &source).is_err());
        original.execute_batch("ROLLBACK").unwrap();
    }

    #[test]
    fn missing_and_unrelated_sqlite_sources_do_not_create_output() {
        let dir = tempfile::tempdir().unwrap();
        let source = dir.path().join("unrelated.sqlite3");
        let output = dir.path().join("snapshot.sqlite3");
        assert!(export(&source, &output).is_err());
        assert!(!source.exists());
        Connection::open(&source).unwrap().execute("CREATE TABLE other(id TEXT)", []).unwrap();
        assert!(export(&source, &output).is_err());
        assert!(!output.exists());
    }
}
