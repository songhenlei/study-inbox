use std::env;
use std::fs::{self, OpenOptions};
use std::io::{self, Write};
use std::net::TcpStream;
use std::path::PathBuf;
use std::process::{Child, Command, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Mutex;
use std::thread;
use std::time::{Duration, Instant};

use crate::{Result, proxy};

#[cfg(windows)]
pub const CREATE_NO_WINDOW: u32 = 0x08000000;

#[derive(Default)]
struct State {
    pipe: bool,
    child: Option<Child>,
    retry_after: Option<Instant>,
}

pub struct Worker {
    root: PathBuf,
    db: PathBuf,
    port: u16,
    spawn: bool,
    stopping: AtomicBool,
    state: Mutex<State>,
}

impl Worker {
    pub fn new(root: PathBuf, db: PathBuf, port: u16, spawn: bool, pipe: bool) -> Self {
        let state = Mutex::new(State { pipe, ..State::default() });
        Self { root, db, port, spawn, stopping: AtomicBool::new(false), state }
    }

    fn stop_child(mut child: Child) {
        // Closing stdin signals launcher.py's watch_gateway() to stop uvicorn gracefully.
        drop(child.stdin.take());
        let deadline = Instant::now() + Duration::from_secs(2);
        while Instant::now() < deadline {
            if matches!(child.try_wait(), Ok(Some(_)) | Err(_)) {
                return;
            }
            thread::sleep(Duration::from_millis(20));
        }
        let _ = child.kill();
        let _ = child.wait();
    }

    pub fn shutdown(&self) {
        self.stopping.store(true, Ordering::SeqCst);
        let Ok(mut state) = self.state.lock() else { return };
        if let Some(child) = state.child.take() {
            Self::stop_child(child);
        }
    }

    fn launch(&self) -> Result<Child> {
        let tmp = env::var_os("STUDY_INBOX_TMP").map(PathBuf::from)
            .unwrap_or_else(|| self.root.join(".cache/tmp"));
        fs::create_dir_all(&tmp)?;
        let log = OpenOptions::new().create(true).append(true).open(tmp.join("worker.log"))?;
        #[cfg(windows)]
        let mut cmd = {
            let scripts = self.root.join(".venv/Scripts");
            let hidden = scripts.join("pythonw.exe");
            let venv = if hidden.is_file() { hidden } else { scripts.join("python.exe") };
            // Use the same interpreter and venv as the Windows redirector, with
            // one less process between the gateway's pipe and the actual worker.
            let cfg = fs::read_to_string(self.root.join(".venv/pyvenv.cfg")).unwrap_or_default();
            let exe = cfg.lines().find_map(|line| line.strip_prefix("home = "))
                .map(|home| PathBuf::from(home.trim()).join(venv.file_name().unwrap()))
                .filter(|path| path.is_absolute() && path.is_file());
            if let Some(exe) = exe {
                let mut command = Command::new(exe);
                command.env("__PYVENV_LAUNCHER__", &venv);
                command
            } else {
                Command::new(venv)
            }
        };
        #[cfg(not(windows))]
        let mut cmd = Command::new(self.root.join(".venv/bin/python"));
        #[cfg(windows)]
        {
            use std::os::windows::process::CommandExt;
            cmd.creation_flags(CREATE_NO_WINDOW);
        }
        Ok(cmd.current_dir(&self.root)
            .args(["-u", "-m", "rust-core.launcher", "--worker", "--port", &self.port.to_string()])
            .env("STUDY_INBOX_DB", &self.db)
            .env_remove("STUDY_INBOX_LAN")
            .env_remove("STUDY_INBOX_DEMO")
            .env("TMP", &tmp).env("TEMP", &tmp).env("PYTHONIOENCODING", "utf-8")
            // Only this gateway holds the write end. EOF also covers a forced exit.
            .stdin(Stdio::piped()).stdout(log.try_clone()?).stderr(log).spawn()?)
    }

    pub fn connect(&self) -> Result<TcpStream> {
        if self.stopping.load(Ordering::SeqCst) {
            return Err("gateway shutting down".into());
        }
        if let Ok(stream) = proxy::dial(self.port) {
            return proxy::verify_worker(stream);
        }
        if !self.spawn {
            return Err("worker not listening".into());
        }
        // Serialize cold startup, never the actual requests. Bound the wait for
        // a failed launch and back off instead of spawning per browser request.
        let started = Instant::now();
        let mut state = self.state.lock().map_err(|_| "worker lock poisoned")?;
        if self.stopping.load(Ordering::SeqCst) {
            return Err("gateway shutting down".into());
        }
        if let Ok(stream) = proxy::dial(self.port) {
            drop(state);
            return proxy::verify_worker(stream);
        }
        if state.retry_after.is_some_and(|t| started < t) {
            return Err("worker is unavailable".into());
        }
        state.retry_after = Some(Instant::now() + Duration::from_secs(3));
        if let Some(child) = &mut state.child && child.try_wait()?.is_some() {
            state.child = None;
        }
        if std::mem::take(&mut state.pipe) {
            // start.cmd starts the hidden interpreter alongside Rust. It waits
            // for this port before importing FastAPI, then watches for EOF.
            let mut out = io::stdout().lock();
            writeln!(out, "{}", self.port)?;
            out.flush()?;
        } else if state.child.is_none() {
            state.child = Some(self.launch()?);
        }
        while started.elapsed() < Duration::from_secs(12) {
            if self.stopping.load(Ordering::SeqCst) {
                if let Some(child) = state.child.take() {
                    Self::stop_child(child);
                }
                return Err("gateway shutting down".into());
            }
            if let Some(child) = &mut state.child && let Some(status) = child.try_wait()? {
                state.child = None;
                state.retry_after = Some(Instant::now() + Duration::from_secs(3));
                return Err(format!("worker exited with {status}").into());
            }
            if let Ok(stream) = proxy::dial(self.port) {
                state.retry_after = None;
                drop(state);
                return proxy::verify_worker(stream);
            }
            thread::sleep(Duration::from_millis(30));
        }
        state.retry_after = Some(Instant::now() + Duration::from_secs(3));
        Err("worker startup timed out".into())
    }
}
