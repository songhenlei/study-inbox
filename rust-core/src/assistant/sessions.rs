use std::cmp::Reverse;
use std::fs;
use std::io::{BufWriter, Write};
use std::path::Path;
use std::sync::Mutex;

use serde_json::{Value, json};

use super::{ApiError, ApiResult, random_id, redact_text};

const FILE: &str = "assistant-sessions.json";
const DEFAULT_TITLE: &str = "新会话";
const HISTORY_LIMIT: usize = 40;

#[derive(Default)]
pub(super) struct Sessions(Mutex<()>);

impl Sessions {
    fn read(&self, cache: &Path, action: impl FnOnce(&[Value]) -> ApiResult<Value>) -> ApiResult<Value> {
        let _guard = self.0.lock().unwrap();
        action(&load(cache)?)
    }

    fn update(&self, cache: &Path, action: impl FnOnce(&mut Vec<Value>) -> ApiResult<Value>) -> ApiResult<Value> {
        let _guard = self.0.lock().unwrap();
        let mut sessions = load(cache)?;
        let result = action(&mut sessions)?;
        save(cache, sessions)?;
        Ok(result)
    }

    pub(super) fn scrub(&self, cache: &Path, secrets: &[&str]) -> ApiResult<()> {
        let _guard = self.0.lock().unwrap();
        let mut sessions = load(cache)?;
        let mut changed = false;
        for session in &mut sessions {
            let title = session["title"].as_str().unwrap().to_owned();
            let mut clean_title = redact_text(&title, secrets);
            let messages = session["messages"].as_array_mut().unwrap();
            if let Some(first) = messages.iter().find(|message| message["role"] == "user") {
                let content = first["content"].as_str().unwrap();
                let clean = redact_text(content, secrets);
                // Older auto-titles can contain a truncated prefix of a credential.
                if clean != content && title == auto_title(content) {
                    clean_title = auto_title(&clean);
                }
            }
            for message in messages {
                changed |= scrub_text(&mut message["content"], secrets);
            }
            if clean_title != title {
                session["title"] = json!(clean_title);
                changed = true;
            }
        }
        if changed {
            save(cache, sessions)?;
        }
        Ok(())
    }

    pub(super) fn list(&self, cache: &Path) -> ApiResult<Value> {
        self.read(cache, |sessions| {
            let mut ordered: Vec<_> = sessions.iter().collect();
            ordered.sort_by_key(|session| Reverse((session["updated_at"].as_u64(), session["created_at"].as_u64())));
            Ok(json!({"sessions": ordered.into_iter().map(summary).collect::<Vec<_>>()}))
        })
    }

    pub(super) fn create(&self, cache: &Path, title: Option<&Value>, secrets: &[&str]) -> ApiResult<Value> {
        let title = redact_text(checked_title(title, true)?, secrets);
        self.update(cache, |sessions| {
            let id = loop {
                let id = random_id("无法生成会话编号")?;
                if sessions.iter().all(|session| session["id"] != id) {
                    break id;
                }
            };
            let now = now();
            let session = json!({"id":id, "title":title, "created_at":now, "updated_at":now, "messages":[]});
            let result = summary(&session);
            sessions.push(session);
            Ok(result)
        })
    }

    pub(super) fn get(&self, cache: &Path, id: &str) -> ApiResult<Value> {
        self.read(cache, |sessions| Ok(sessions[index(sessions, id)?].clone()))
    }

    pub(super) fn rename(&self, cache: &Path, id: &str, title: Option<&Value>, secrets: &[&str]) -> ApiResult<Value> {
        self.update(cache, |sessions| {
            let index = index(sessions, id)?;
            let session = &mut sessions[index];
            session["title"] = json!(redact_text(checked_title(title, false)?, secrets));
            session["updated_at"] = json!(now());
            Ok(summary(session))
        })
    }

    pub(super) fn delete(&self, cache: &Path, id: &str) -> ApiResult<Value> {
        self.update(cache, |sessions| {
            sessions.remove(index(sessions, id)?);
            Ok(json!({"deleted":true}))
        })
    }

    pub(super) fn history(&self, cache: &Path, id: &str) -> ApiResult<Value> {
        self.read(cache, |sessions| {
            let messages = sessions[index(sessions, id)?]["messages"].as_array().unwrap();
            Ok(json!(messages[messages.len().saturating_sub(HISTORY_LIMIT)..]))
        })
    }

    pub(super) fn append(&self, cache: &Path, id: &str, message: &str, reply: &str) -> ApiResult<Value> {
        self.update(cache, |sessions| {
            let index = index(sessions, id)?;
            let session = &mut sessions[index];
            let default_title = matches!(session["title"].as_str(), Some("" | DEFAULT_TITLE));
            let messages = session["messages"].as_array_mut().unwrap();
            let first_user = !messages.iter().any(|message| message["role"] == "user");
            let now = now();
            messages.extend([
                json!({"role":"user", "content":message, "created_at":now}),
                json!({"role":"assistant", "content":reply, "created_at":now}),
            ]);
            let title = message.trim();
            if first_user && default_title && !title.is_empty() {
                session["title"] = json!(auto_title(title));
            }
            session["updated_at"] = json!(now);
            Ok(session["title"].clone())
        })
    }
}

fn auto_title(message: &str) -> String {
    message.trim().chars().take(30).collect::<String>().trim_end().to_owned()
}

fn scrub_text(value: &mut Value, secrets: &[&str]) -> bool {
    let text = value.as_str().unwrap();
    let clean = redact_text(text, secrets);
    if clean == text {
        return false;
    }
    *value = json!(clean);
    true
}

fn index(sessions: &[Value], id: &str) -> ApiResult<usize> {
    sessions.iter().position(|session| session["id"] == id)
        .ok_or_else(|| ApiError::new(404, "会话不存在"))
}

fn checked_title(title: Option<&Value>, creating: bool) -> ApiResult<&str> {
    match title {
        None if creating => Ok(DEFAULT_TITLE),
        Some(Value::String(title)) if creating && title.trim().is_empty() => Ok(DEFAULT_TITLE),
        Some(Value::String(title)) if (1..=100).contains(&title.trim().chars().count()) => Ok(title.trim()),
        _ => Err(ApiError::new(422, "title 去除首尾空白后须为 1 至 100 字")),
    }
}

fn summary(session: &Value) -> Value {
    json!({
        "id":session["id"], "title":session["title"],
        "created_at":session["created_at"], "updated_at":session["updated_at"],
        "message_count":session["messages"].as_array().unwrap().len()
    })
}

fn now() -> u64 {
    std::time::UNIX_EPOCH.elapsed().unwrap_or_default().as_secs()
}

fn load(cache: &Path) -> ApiResult<Vec<Value>> {
    let failed = || ApiError::new(500, "无法读取本机 Agent 会话");
    let bytes = match fs::read(cache.join(FILE)) {
        Ok(bytes) => bytes,
        Err(err) if err.kind() == std::io::ErrorKind::NotFound => return Ok(Vec::new()),
        Err(_) => return Err(failed()),
    };
    let mut data: Value = serde_json::from_slice(&bytes).map_err(|_| failed())?;
    let Some(Value::Array(sessions)) = data.get_mut("sessions").map(Value::take) else {
        return Err(failed());
    };
    if !sessions.iter().all(valid_session) {
        return Err(failed());
    }
    Ok(sessions)
}

fn valid_session(session: &Value) -> bool {
    session["id"].is_string()
        && session["title"].is_string()
        && session["created_at"].is_u64()
        && session["updated_at"].is_u64()
        && session["messages"].as_array().is_some_and(|messages| messages.iter().all(|message| {
            matches!(message["role"].as_str(), Some("user" | "assistant"))
                && message["content"].is_string()
                && message["created_at"].is_u64()
        }))
}

fn save(cache: &Path, sessions: Vec<Value>) -> ApiResult<()> {
    let failed = || ApiError::new(500, "无法保存本机 Agent 会话");
    fs::create_dir_all(cache).map_err(|_| failed())?;
    let mut temp = tempfile::NamedTempFile::new_in(cache).map_err(|_| failed())?;
    // Buffer serialization before syncing and replacing the previous snapshot.
    {
        let mut writer = BufWriter::new(temp.as_file_mut());
        let data = Value::Object([("sessions".into(), Value::Array(sessions))].into_iter().collect());
        serde_json::to_writer(&mut writer, &data).map_err(|_| failed())?;
        writer.flush().map_err(|_| failed())?;
    }
    temp.as_file().sync_all().map_err(|_| failed())?;
    temp.persist(cache.join(FILE)).map_err(|_| failed())?;
    Ok(())
}
