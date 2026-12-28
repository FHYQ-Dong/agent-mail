//! Advisory connection information. Never used to authorize delivery.
use rusqlite::Connection;
use sha2::{Digest, Sha256};
use std::{
    collections::HashMap,
    fs::{self, File},
    path::{Path, PathBuf},
    time::Duration,
};
use tempfile::NamedTempFile;

fn dir(db: &Connection) -> Option<PathBuf> {
    Some(Path::new(db.path()?).with_extension("connections"))
}
fn key(id: &str) -> String {
    format!("{:x}", Sha256::digest(id.as_bytes()))
}

// Every binding owns a different inode. One exit cannot clear another connection.
pub fn bind(db: &Connection, thread: &str, state: &str) -> Option<NamedTempFile> {
    let path = dir(db)?;
    fs::create_dir_all(&path).ok()?;
    let f = tempfile::Builder::new()
        .prefix(&format!("{}.{}.", key(thread), state))
        .tempfile_in(path)
        .ok()?;
    f.as_file().try_lock().ok()?;
    Some(f)
}

#[derive(Default, PartialEq)]
pub struct Snapshot(HashMap<String, &'static str>);
impl Snapshot {
    pub fn read(db: &Connection) -> Self {
        let mut snapshot = Self::local(db);
        if db.table_exists(None, "sync_presence").unwrap_or(false) {
            let _ = snapshot.load_remote(db);
        }
        snapshot
    }
    fn load_remote(&mut self, db: &Connection) -> anyhow::Result<()> {
        let mut stmt=db.prepare("SELECT d.advertised,p.states FROM sync_presence p JOIN sync_devices d ON d.device=p.device AND d.enabled=1 AND d.received=p.revision
            WHERE p.issued>unixepoch('subsec')*1000-90000 AND p.issued<=unixepoch('subsec')*1000+5000")?;
        let mut rows = stmt.query([])?;
        while let Some(row) = rows.next()? {
            let ids: Vec<String> = serde_json::from_str(row.get_ref(0)?.as_str()?)?;
            for (id, state) in ids.into_iter().zip(row.get_ref(1)?.as_str()?.bytes()) {
                self.0.insert(
                    format!("remote/{id}"),
                    match state {
                        b'c' => "remote-connected",
                        b'l' => "remote-listening",
                        b'r' => "remote-recent",
                        b'd' => "remote-disconnected",
                        _ => "remote-unknown",
                    },
                );
            }
        }
        Ok(())
    }
    pub fn local(db: &Connection) -> Self {
        Self::scan(db, false)
    }
    pub fn wake_hosts(db: &Connection) -> Self {
        Self::scan(db, true)
    }
    fn scan(db: &Connection, wake: bool) -> Self {
        let mut map = HashMap::new();
        let Some(entries) = dir(db).and_then(|p| fs::read_dir(p).ok()) else {
            return Self::default();
        };
        for entry in entries.flatten() {
            let Ok(name) = entry.file_name().into_string() else {
                continue;
            };
            let mut parts = name.split('.');
            let Some(id) = parts.next() else { continue };
            let state = match parts.next() {
                Some("wake-idle") if wake => "wake-idle",
                Some("wake-busy") if wake => "wake-busy",
                Some("connected") if !wake => "connected",
                Some("listening") if !wake => "listening",
                Some("recent") if !wake => "recent",
                _ => continue,
            };
            if id.len() != 64 || !entry.file_type().is_ok_and(|t| t.is_file()) {
                continue;
            }
            let Ok(f) = File::open(entry.path()) else {
                continue;
            };
            let age = f
                .metadata()
                .and_then(|m| m.modified())
                .ok()
                .and_then(|t| t.elapsed().ok());
            let lock = f.try_lock_shared();
            if !matches!(lock, Err(fs::TryLockError::WouldBlock)) {
                // A hard kill can leave a file. Never unlink a newly created binding.
                if lock.is_ok()
                    && id.bytes().all(|b| b.is_ascii_hexdigit())
                    && parts.next().is_some_and(|s| {
                        s.len() == 6 && s.bytes().all(|b| b.is_ascii_alphanumeric())
                    })
                    && parts.next().is_none()
                    && age.is_some_and(|d| d > Duration::from_secs(300))
                {
                    let _ = fs::remove_file(entry.path());
                }
                continue;
            }
            if state == "recent" && !age.is_some_and(|d| d < Duration::from_secs(60)) {
                continue;
            }
            let current = map.entry(id.to_string()).or_insert(state);
            if matches!(state, "connected" | "wake-idle") || *current == "recent" {
                *current = state;
            }
        }
        Self(map)
    }
    pub fn state(&self, thread: &str) -> &'static str {
        if thread.starts_with("remote/") {
            self.0.get(thread).copied().unwrap_or("remote-unknown")
        } else {
            self.0.get(&key(thread)).copied().unwrap_or("disconnected")
        }
    }
}

pub fn online(state: &str) -> bool {
    matches!(state, "connected" | "remote-connected")
}
