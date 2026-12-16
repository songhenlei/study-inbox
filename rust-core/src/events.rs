use std::io::{self, Cursor, Read, Write};
use std::sync::{Arc, Condvar, Mutex};
use std::time::Duration;
use serde_json::{Value, json};
use tiny_http::{Request, Response};
use crate::field;

// Streams carry the most recent revision so a slow reader cannot accumulate a queue.
#[derive(Default)]
pub struct Events {
    latest: Mutex<(u64, &'static str)>,
    changed: Condvar,
}
impl Events {
    pub fn notify(&self, reason: &'static str) {
        if let Ok(mut state) = self.latest.lock() {
            state.0 = state.0.saturating_add(1);
            state.1 = reason;
            self.changed.notify_all();
        }
    }
    fn current(&self) -> u64 {
        self.latest.lock().map(|s| s.0).unwrap_or_default()
    }
    pub fn revision(&self) -> Value {
        let revision = self.current();
        json!({"rev": revision, "store_version": revision})
    }
    pub fn respond(self: &Arc<Self>, req: Request, once: bool) -> io::Result<()> {
        if !once && Arc::strong_count(self) >= 25 {
            return req.respond(crate::error(503, "本机更新订阅过多"));
        }
        let revision = self.current();
        let initial = frame("ready", json!({"rev": revision}));
        if once || req.http_version().1 == 0 {
            return req.respond(Response::from_data(initial)
                .with_header(field("Content-Type", "text/event-stream"))
                .with_header(field("Cache-Control", "no-cache")));
        }
        let mut stream = Stream {
            events: self.clone(),
            revision,
            bytes: Cursor::new(initial),
        };
        // tiny_http's default response encoder buffers small chunks until the
        // buffer fills. Frame and flush each event for actual realtime updates.
        let mut writer = req.into_writer();
        writer.write_all(b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nCache-Control: no-cache\r\nTransfer-Encoding: chunked\r\nX-Accel-Buffering: no\r\nConnection: close\r\n\r\n")?;
        let mut buf = [0; 4096];
        loop {
            let n = stream.read(&mut buf)?;
            if n == 0 {
                return writer.write_all(b"0\r\n\r\n").and_then(|()| writer.flush());
            }
            write!(writer, "{n:x}\r\n")?;
            writer.write_all(&buf[..n])?;
            writer.write_all(b"\r\n")?;
            writer.flush()?;
        }
    }
}
fn frame(kind: &str, value: Value) -> Vec<u8> {
    format!("event: {kind}\ndata: {value}\n\n").into_bytes()
}
struct Stream {
    events: Arc<Events>,
    revision: u64,
    bytes: Cursor<Vec<u8>>,
}
impl Read for Stream {
    fn read(&mut self, buf: &mut [u8]) -> io::Result<usize> {
        if buf.is_empty() {
            return Ok(0);
        }
        let n = self.bytes.read(buf)?;
        if n != 0 {
            return Ok(n);
        }
        let state = self.events.latest.lock().map_err(|_| io::Error::other("event stream lock poisoned"))?;
        let (state, _) = self.events.changed.wait_timeout_while(state, Duration::from_secs(8),
            |state| state.0 == self.revision).map_err(|_| io::Error::other("event stream lock poisoned"))?;
        let packet = if state.0 == self.revision {
            b": keepalive\n\n".to_vec()
        } else {
            self.revision = state.0;
            frame("update", json!({"rev": state.0, "reason": state.1}))
        };
        drop(state);
        self.bytes = Cursor::new(packet);
        self.bytes.read(buf)
    }
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn sends_ready_and_coalesces_updates_without_stalling() {
        let events = Arc::new(Events::default());
        let mut stream = Stream {
            events: events.clone(), revision: 0,
            bytes: Cursor::new(frame("ready", json!({"rev": 0}))),
        };
        let mut buf = [0_u8; 256];
        let n = stream.read(&mut buf).unwrap();
        assert!(std::str::from_utf8(&buf[..n]).unwrap().starts_with("event: ready\n"));
        events.notify("tasks");
        events.notify("timetable");
        let n = stream.read(&mut buf).unwrap();
        let event = std::str::from_utf8(&buf[..n]).unwrap();
        assert!(event.starts_with("event: update\n") && event.contains("timetable"));
        assert_eq!(events.revision(), json!({"rev": 2, "store_version": 2}));
    }
}
