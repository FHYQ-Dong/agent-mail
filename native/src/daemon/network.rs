//! State shared by the sync owner, CLI and TUI. No endpoint or credential data.
use super::{Connection, File, OpenOptions, Path, side};
use std::{fs::TryLockError, path::PathBuf};

const STATES: [&str; 6] = [
    "config-error",
    "auth",
    "retry",
    "connecting",
    "http",
    "websocket",
];

pub(super) fn failure(error: &anyhow::Error) -> &'static str {
    match error.downcast_ref::<ureq::Error>() {
        Some(ureq::Error::StatusCode(401 | 403)) => "auth",
        _ => "retry",
    }
}

fn held(file: &Path) -> bool {
    File::open(file).is_ok_and(|f| matches!(f.try_lock_shared(), Err(TryLockError::WouldBlock)))
}

pub(crate) fn status(path: &Path) -> &'static str {
    if !crate::device::configured(path) {
        return if side(path, ".paused.device").is_file() {
            "paused"
        } else {
            "unconfigured"
        };
    }
    if !held(&side(path, ".sync.lock")) {
        return "idle";
    }
    STATES
        .into_iter()
        .find(|state| held(&path.with_extension(format!("net.{state}"))))
        .unwrap_or("unknown")
}

pub(super) struct Reporter {
    path: Option<PathBuf>,
    current: Option<(&'static str, File)>,
}
impl Reporter {
    pub(super) fn new(db: &Connection) -> Self {
        Self {
            path: db.path().map(PathBuf::from),
            current: None,
        }
    }
    pub(super) fn show(&mut self, state: &'static str) {
        if self.current.as_ref().is_some_and(|(s, _)| *s == state) {
            return;
        }
        self.current = None;
        let Some(path) = &self.path else { return };
        // Diagnostic failures must not interrupt the actual sync loop.
        self.current = mark(path, state).map(|f| (state, f));
    }
}
pub(super) fn mark(path: &Path, state: &str) -> Option<File> {
    let file = OpenOptions::new()
        .read(true)
        .write(true)
        .create(true)
        .truncate(false)
        .open(path.with_extension(format!("net.{state}")))
        .ok()?;
    file.try_lock().ok()?;
    Some(file)
}
