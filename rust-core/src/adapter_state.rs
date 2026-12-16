//! Read-only provider contract. No production provider is registered here.
use serde_json::{Map, Value, json};
use std::{collections::HashMap, sync::Mutex};

const FIELDS: &[&str] = &[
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

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum Failure {
    Unknown,
    Busy,
    Reauth,
    Vpn,
    Timeout,
    Invalid,
    Unavailable,
    Persist,
}

impl Failure {
    pub fn http(self) -> (u16, &'static str) {
        match self {
            Self::Unknown => (404, "未知平台"),
            Self::Busy => (409, "该平台已在同步，请稍等"),
            Self::Reauth => (401, "登录已失效，请重新登录"),
            Self::Vpn => (503, "需要连接校园网或开启零信任（aTrust）后重试"),
            Self::Timeout => (504, "同步超时"),
            Self::Invalid => (502, "适配器输出无效"),
            Self::Unavailable => (502, "适配器执行失败，请检查登录状态后重试"),
            Self::Persist => (503, "同步写入失败，请稍后重试"),
        }
    }

    fn state(self) -> &'static str {
        match self {
            Self::Reauth => "needs_reauth",
            Self::Vpn => "needs_vpn",
            _ => "error",
        }
    }
}

#[derive(Default)]
pub struct SyncState(Mutex<HashMap<String, Value>>);

fn supported(source: &str) -> bool {
    matches!(source, "chaoxing" | "yiban" | "yuketang" | "jw" | "mooc")
}

impl SyncState {
    pub fn snapshot(&self, source: &str) -> Value {
        self.0
            .lock()
            .unwrap_or_else(|p| p.into_inner())
            .get(source)
            .cloned()
            .unwrap_or_else(|| json!({"state":"idle"}))
    }

    /// Provider owns the I/O deadline. Commit validates field values and persists
    /// accepted rows together, in one transaction. No mutex held during fetch/commit.
    pub fn run<F, C, N>(&self, source: &str, now: N, fetch: F, commit: C) -> Result<usize, Failure>
    where
        F: FnOnce() -> Result<Value, Failure>,
        C: FnOnce(Payload) -> Result<usize, Failure>,
        N: Fn() -> String,
    {
        if !supported(source) {
            return Err(Failure::Unknown);
        }
        let attempt = now();
        {
            let mut states = self.0.lock().unwrap_or_else(|p| p.into_inner());
            let entry = states.entry(source.to_owned()).or_insert(Value::Null);
            if entry["state"] == "running" {
                return Err(Failure::Busy);
            }
            *entry = json!({"state":"running","last_attempt_at":attempt,
                           "last_success_at":entry["last_success_at"]});
        }
        let mut guard = Attempt {
            states: self,
            source,
            result: Err(Failure::Unavailable),
            finished: None,
        };
        guard.result = fetch()
            .and_then(|raw| Payload::decode(source, raw))
            .and_then(commit);
        if guard.result.is_ok() {
            guard.finished = Some(now());
        }
        guard.result
    }
}

struct Attempt<'a> {
    states: &'a SyncState,
    source: &'a str,
    result: Result<usize, Failure>,
    finished: Option<String>,
}
impl Drop for Attempt<'_> {
    fn drop(&mut self) {
        let mut states = self.states.0.lock().unwrap_or_else(|p| p.into_inner());
        let s = states.get_mut(self.source).expect("owned attempt");
        match (self.result, self.finished.take()) {
            (Ok(count), Some(timestamp)) => {
                s["state"] = json!("ok");
                s["count"] = json!(count);
                s["last_success_at"] = json!(timestamp);
            }
            (result, _) => {
                let f = result.err().unwrap_or(Failure::Unavailable);
                s["state"] = json!(f.state());
                s["error"] = json!(f.http().1);
            }
        }
    }
}

#[derive(Default, Debug)]
pub struct Payload {
    pub tasks: Vec<Value>,
    pub scores: Option<Block>,
    pub online_courses: Option<Block>,
    pub timetable: Option<Vec<Value>>,
    pub calendar: Option<Map<String, Value>>,
}

#[derive(Debug)]
pub struct Block {
    pub rows: Vec<Value>,
    pub complete: bool,
}

impl Payload {
    pub fn decode(source: &str, raw: Value) -> Result<Self, Failure> {
        let mut out = Self::default();
        out.tasks = match raw {
            Value::Array(rows) => rows,
            Value::Object(mut map) => {
                let complete = |map: &Map<String, Value>, k| {
                    map.get(k).is_none_or(|v| v == &Value::Bool(true))
                };
                if let Some(Value::Array(rows)) = map.remove("scores") {
                    out.scores = Some(Block {
                        rows,
                        complete: complete(&map, "scores_complete"),
                    });
                }
                out.online_courses = take_rows(&mut map, "online_courses")?.map(|rows| Block {
                    rows,
                    complete: complete(&map, "online_courses_complete"),
                });
                out.timetable = take_rows(&mut map, "timetable")?;
                out.calendar = match map.remove("calendar") {
                    None | Some(Value::Null) => None,
                    Some(Value::Object(calendar)) => Some(calendar),
                    _ => return Err(Failure::Invalid),
                };
                let side = out.scores.is_some()
                    || out.online_courses.is_some()
                    || out.timetable.is_some()
                    || out.calendar.is_some();
                out.timetable = out.timetable.filter(|r| !r.is_empty());
                out.calendar = out.calendar.filter(|m| {
                    m.get("start")
                        .and_then(Value::as_str)
                        .is_some_and(|s| !s.is_empty())
                });
                match map.remove("tasks") {
                    Some(Value::Array(rows)) => rows,
                    None if side => Vec::new(),
                    _ => return Err(Failure::Invalid),
                }
            }
            _ => return Err(Failure::Invalid),
        };
        let valid = |r: &[Value]| r.len() <= 100_000 && r.iter().all(Value::is_object);
        if !valid(&out.tasks)
            || out.scores.as_ref().is_some_and(|b| !valid(&b.rows))
            || out.online_courses.as_ref().is_some_and(|b| !valid(&b.rows))
            || out.timetable.as_ref().is_some_and(|r| !valid(r))
            || out.tasks.iter().any(|r| {
                r.get("source").and_then(Value::as_str) != Some(source)
                    || r.as_object()
                        .unwrap()
                        .keys()
                        .any(|k| !FIELDS.contains(&k.as_str()))
            })
        {
            return Err(Failure::Invalid);
        }
        Ok(out)
    }
}

fn take_rows(m: &mut Map<String, Value>, key: &str) -> Result<Option<Vec<Value>>, Failure> {
    match m.remove(key) {
        None | Some(Value::Null) => Ok(None),
        Some(Value::Array(rows)) => Ok(Some(rows)),
        _ => Err(Failure::Invalid),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    fn stamp() -> String {
        "2026-12-16T16:00:00+00:00".into()
    }

    #[test]
    fn source_is_serialized_and_other_sources_continue() {
        let s = SyncState::default();
        assert_eq!(s.snapshot("jw")["state"], "idle");
        let r = s.run(
            "jw",
            stamp,
            || {
                assert_eq!(s.snapshot("jw")["state"], "running");
                assert_eq!(
                    s.run("jw", stamp, || panic!(), |_| panic!()),
                    Err(Failure::Busy)
                );
                assert_eq!(s.run("mooc", stamp, || Ok(json!([])), |_| Ok(0)), Ok(0));
                Ok(json!([]))
            },
            |_| Ok(2),
        );
        assert_eq!(r, Ok(2));
        assert_eq!(s.snapshot("jw")["count"], 2);
        let before = s.snapshot("jw")["last_success_at"].clone();
        assert_eq!(
            s.run("jw", stamp, || Err(Failure::Reauth), |_| panic!()),
            Err(Failure::Reauth)
        );
        let after = s.snapshot("jw");
        assert_eq!(after["state"], "needs_reauth");
        assert_eq!(after["last_success_at"], before);
    }

    #[test]
    fn validates_payload_shape_and_complete_flags() {
        let p = Payload::decode(
            "jw",
            json!({"scores": [], "scores_complete": false,
            "online_courses": [], "timetable": [], "calendar":{}}),
        )
        .unwrap();
        assert!(!p.scores.unwrap().complete);
        assert!(p.online_courses.unwrap().complete);
        assert!(p.timetable.is_none() && p.calendar.is_none());
        assert!(Payload::decode("jw", json!([{"source":"yiban"}])).is_err());
        assert!(Payload::decode("jw", json!({"tasks":null,"scores":[]})).is_err());
        assert!(Payload::decode("jw", json!({"tasks":[],"online_courses":"bad"})).is_err());
    }

    #[test]
    fn failed_provider_or_write_never_advances_last_success() {
        let s = SyncState::default();
        assert_eq!(s.run("jw", stamp, || Ok(json!([])), |_| Ok(5)), Ok(5));
        let before = s.snapshot("jw")["last_success_at"].clone();
        let later = || "2026-12-17T00:00:00+00:00".into();
        for (failure, status, state) in [
            (Failure::Vpn, 503, "needs_vpn"),
            (Failure::Timeout, 504, "error"),
            (Failure::Persist, 503, "error"),
        ] {
            let r = if failure == Failure::Persist {
                s.run("jw", later, || Ok(json!([])), |_| Err(failure))
            } else {
                s.run("jw", later, || Err(failure), |_| panic!("must not write"))
            };
            assert_eq!(r, Err(failure));
            assert_eq!(failure.http().0, status);
            assert_eq!(s.snapshot("jw")["state"], state);
            assert_eq!(s.snapshot("jw")["last_success_at"], before);
        }
    }

    #[test]
    fn panic_releases_inflight_slot() {
        let s = SyncState::default();
        let r = std::panic::catch_unwind(|| s.run("jw", stamp, || panic!(), |_| panic!()));
        assert!(r.is_err());
        assert_eq!(s.snapshot("jw")["state"], "error");
        assert_eq!(s.run("jw", stamp, || Ok(json!([])), |_| Ok(0)), Ok(0));
    }
}
