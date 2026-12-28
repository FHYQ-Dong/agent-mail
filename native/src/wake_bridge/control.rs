//! Optional stock Codex CLI integration. The unbound MCP process owns this
//! worker. It never starts a Codex server or subscribes to / resumes threads.
use super::*;
use crate::daemon;
use anyhow::{Context, bail};
use sha2::{Digest, Sha256};
#[cfg(unix)]
use std::os::unix::net::UnixStream;
use std::{
    fs::OpenOptions,
    path::{Path, PathBuf},
    sync::atomic::{AtomicBool, Ordering},
};
use tungstenite::{Message, WebSocket};
#[cfg(windows)]
use uds_windows::UnixStream;

pub(crate) const SETTING: &str = "AGENT_MAIL_CODEX_HOME";
const POLL: Duration = Duration::from_millis(500);
const RETRY: Duration = Duration::from_secs(2);
const TIMEOUT: Duration = Duration::from_secs(2);

struct Client(WebSocket<UnixStream>);

impl Client {
    fn connect(path: &Path) -> Result<Self> {
        let stream = UnixStream::connect(path)?;
        stream.set_read_timeout(Some(TIMEOUT))?;
        stream.set_write_timeout(Some(TIMEOUT))?;
        let (socket, _) = tungstenite::client("ws://localhost/", stream)?;
        let mut client = Self(socket);
        client.request(
            "initialize",
            json!({
                "clientInfo":{"name":"agent_mail_receiver","version":env!("CARGO_PKG_VERSION")},
                "capabilities":{"experimentalApi":true}
            }),
        )?;
        client.send(json!({"method":"initialized"}))?;
        Ok(client)
    }

    fn send(&mut self, frame: Value) -> Result<()> {
        self.0.send(Message::Text(frame.to_string().into()))?;
        Ok(())
    }

    fn request(&mut self, method: &str, params: Value) -> Result<Value> {
        let id = Uuid::new_v4().to_string();
        self.send(json!({"id":id,"method":method,"params":params}))?;
        let deadline = Instant::now() + TIMEOUT;
        while Instant::now() < deadline {
            match self.0.read()? {
                Message::Text(line) => {
                    let mut frame: Value = serde_json::from_str(&line)?;
                    if frame["id"] == id && frame.get("method").is_none() {
                        ensure!(
                            frame.get("error").is_none() && frame["result"].is_object(),
                            "App Server rejected {method}"
                        );
                        return Ok(frame["result"].take());
                    }
                }
                Message::Ping(_) => self.0.flush()?,
                Message::Pong(_) => (),
                _ => bail!("App Server disconnected"),
            }
        }
        bail!("App Server timed out")
    }

    fn loaded(&mut self, stop: &AtomicBool) -> Result<BTreeSet<String>> {
        let mut found = BTreeSet::new();
        let mut cursor = Value::Null;
        for _ in 0..100 {
            if stop.load(Ordering::Acquire) {
                return Ok(BTreeSet::new());
            }
            let page = self.request("thread/loaded/list", json!({"cursor":cursor,"limit":100}))?;
            for id in page["data"].as_array().context("Invalid loaded threads")? {
                if let Some(id) = id.as_str().filter(|t| wake::valid_uuid(t)) {
                    found.insert(id.to_owned());
                }
            }
            cursor = page["nextCursor"].clone();
            if cursor.is_null() {
                return Ok(found);
            }
            ensure!(cursor.is_string(), "Invalid thread cursor");
        }
        bail!("Thread pagination limit exceeded")
    }
}

impl Drop for Client {
    fn drop(&mut self) {
        let _ = self.0.close(None);
    }
}

struct Receiver {
    observed: Observations,
    next_scan: Instant,
    db: Connection,
    acl: PathBuf,
    socket: PathBuf,
    budget: u8,
    hourly: u32,
}

impl Receiver {
    fn poll(&mut self, stop: &AtomicBool) -> Result<()> {
        let mut busy = BTreeSet::new();
        let result = self.poll_due(stop, &mut busy);
        self.observed.update(&self.db, &BTreeSet::new(), &busy);
        result
    }
    fn poll_due(&mut self, stop: &AtomicBool, busy: &mut BTreeSet<String>) -> Result<()> {
        let due = wake::grants(&self.acl)?;
        if due.mode == "off" {
            return Ok(());
        }
        let candidates=self.db.prepare("SELECT DISTINCT s.thread FROM wake_candidates m JOIN active_sessions s ON s.id=m.recipient")?
            .query_map([],|r|r.get::<_,String>(0))?.collect::<rusqlite::Result<Vec<_>>>()?;
        let mut wanted = BTreeSet::new();
        let limits = quota::effective(&self.db, (self.budget, self.hourly), None)?;
        for tid in candidates
            .iter()
            .filter(|id| wake::valid_uuid(id) && due.contains(id))
        {
            if ready(&self.db, tid, limits)? {
                wanted.insert(tid.clone());
            }
        }
        if (wanted.is_empty() && Instant::now() < self.next_scan) || stop.load(Ordering::Acquire) {
            return Ok(());
        }
        let mut client = Client::connect(&self.socket)?;
        let loaded = client.loaded(stop)?;
        if Instant::now() >= self.next_scan {
            self.next_scan = Instant::now() + Duration::from_secs(5);
            for tid in &loaded {
                bind_codex(&self.db, tid)?;
            }
        }
        for tid in loaded.into_iter().filter(|t| wanted.contains(t)) {
            if stop.load(Ordering::Acquire) {
                break;
            }
            let result =
                client.request("thread/read", json!({"threadId":tid,"includeTurns":false}))?;
            if result["thread"]["id"] == tid && result["thread"]["status"]["type"] == "active" {
                busy.insert(tid.clone());
            }
            if result["thread"]["id"] != tid || result["thread"]["status"]["type"] != "idle" {
                continue;
            }
            if !wake::grants(&self.acl)?.contains(&tid) || stop.load(Ordering::Acquire) {
                continue;
            }
            let Some(lease) = claim(&mut self.db, &tid, (self.budget, self.hourly), None)? else {
                continue;
            };
            // Never transfer a claim to another thread, even when a grant is
            // revoked or the server becomes unavailable during dispatch.
            if stop.load(Ordering::Acquire) || !wake::grants(&self.acl)?.contains(&tid) {
                break;
            }
            client.request("thread/inject_items", notification(&tid, &lease))?;
            record_acceptance(&self.db, lease);
            break;
        }
        Ok(())
    }
}

fn run(path: &Path, home: &Path, stop: &AtomicBool) -> Result<()> {
    let (budget, hourly) = cli::limits(home, path)?;
    if !(1..=10).contains(&budget) || hourly == 0 {
        return Ok(());
    }
    let socket = home.join("app-server-control/app-server-control.sock");
    let key = format!(
        "{:x}",
        Sha256::digest(socket.as_os_str().as_encoded_bytes())
    );
    let file = path.with_extension(format!("sqlite3.{}.wake.lock", &key[..16]));
    let lock = OpenOptions::new()
        .create(true)
        .truncate(false)
        .write(true)
        .read(true)
        .open(file)?;
    while !stop.load(Ordering::Acquire) {
        match lock.try_lock() {
            Ok(()) => break,
            Err(std::fs::TryLockError::WouldBlock) => daemon::wait_until(stop, POLL),
            Err(e) => return Err(e.into()),
        }
    }
    if stop.load(Ordering::Acquire) {
        return Ok(());
    }
    let mut receiver = Receiver {
        observed: Observations::default(),
        next_scan: Instant::now(),
        db: open_database(path)?,
        acl: wake::acl(path),
        socket,
        budget,
        hourly,
    };
    while !stop.load(Ordering::Acquire) {
        let failed = receiver.poll(stop).is_err();
        daemon::wait_until(stop, if failed { RETRY } else { POLL });
    }
    Ok(())
}

pub(crate) fn start(path: &Path) -> Option<daemon::Guard> {
    let home = PathBuf::from(env::var_os(SETTING)?);
    if !home.is_absolute() {
        return None;
    }
    let db = path.to_owned();
    Some(daemon::background(move |stop| {
        if run(&db, &home, &stop).is_err() {
            eprintln!(
                "Agent Mail CLI wake unavailable. Check the Codex home, data directory and budget."
            );
        }
    }))
}
