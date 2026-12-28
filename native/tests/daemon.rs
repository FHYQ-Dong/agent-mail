//! Loopback only. Two real MCP subprocesses, one durable Windows/Linux identity,
//! no Python, external network, model, or user credentials.
use serde_json::json;
use std::{
    fs,
    io::{BufRead, BufReader, Write},
    net::{TcpListener, TcpStream},
    path::{Path, PathBuf},
    process::{Child, Command, Stdio},
    sync::{
        Arc,
        atomic::{AtomicBool, AtomicUsize, Ordering::SeqCst},
    },
    thread,
    time::{Duration, Instant},
};
use tungstenite::Message;

const BIN: &str = env!("CARGO_BIN_EXE_agent-mail");
const TENANT: &str = "测试组.Agent-1";

fn until(seconds: u64, description: &str, test: impl Fn() -> bool) {
    let deadline = Instant::now() + Duration::from_secs(seconds);
    while !test() {
        assert!(
            Instant::now() < deadline,
            "Timed out waiting for {description}"
        );
        thread::sleep(Duration::from_millis(30));
    }
}
#[derive(Default)]
struct State {
    stop: AtomicBool,
    hold_upgrade: AtomicBool,
    failure: AtomicUsize,
    upgrades: AtomicUsize,
    pulls: AtomicUsize,
    connected: AtomicUsize,
    mail: AtomicBool,
    disconnect: AtomicBool,
}

fn respond(mut stream: TcpStream, state: &State, device: &str) {
    stream
        .set_read_timeout(Some(Duration::from_secs(2)))
        .unwrap();
    // Peek only to select HTTP vs WS; the actual upgrade is validated by tungstenite.
    let mut start = [0; 16];
    loop {
        match stream.peek(&mut start) {
            Ok(0) | Err(_) => return,
            Ok(n) if n >= 14 => break,
            _ => thread::sleep(Duration::from_millis(1)),
        }
    }
    if start.starts_with(b"GET /v1/events") {
        state.upgrades.fetch_add(1, SeqCst);
        if state.hold_upgrade.load(SeqCst) {
            until(10, "upgrade shutdown", || state.stop.load(SeqCst));
            return;
        }
        let mut ws = tungstenite::accept(stream).unwrap();
        ws.get_mut()
            .set_read_timeout(Some(Duration::from_millis(40)))
            .unwrap();
        let send = |kind| Message::Text(json!({"type":kind}).to_string().into());
        ws.send(send("ready")).unwrap();
        state.connected.fetch_add(1, SeqCst);
        while !state.stop.load(SeqCst) && !state.disconnect.swap(false, SeqCst) {
            if state.mail.swap(false, SeqCst) && ws.send(send("mail")).is_err() {
                break;
            }
            match ws.read() {
                Err(tungstenite::Error::Io(e))
                    if matches!(
                        e.kind(),
                        std::io::ErrorKind::WouldBlock | std::io::ErrorKind::TimedOut
                    ) => {}
                Ok(Message::Close(_)) | Err(_) => break,
                _ => {}
            }
        }
        let _ = ws.close(None);
        state.connected.fetch_sub(1, SeqCst);
        return;
    }
    let mut reader = BufReader::new(&stream);
    let mut request = String::new();
    reader.read_line(&mut request).unwrap();
    let mut size = 0;
    let mut auth = false;
    loop {
        let mut line = String::new();
        if reader.read_line(&mut line).unwrap() == 0 {
            return;
        }
        if line == "\r\n" {
            break;
        }
        let line = line.to_lowercase();
        if let Some(len) = line.strip_prefix("content-length:") {
            size = len.trim().parse().unwrap();
        }
        if let Some(bearer) = line.strip_prefix("authorization: bearer ") {
            if !request.contains("/manage/redeem") {
                assert!(
                    bearer.trim().strip_prefix("amw_").is_some_and(|token| {
                        token.len() == 43
                            && token
                                .bytes()
                                .all(|b| b.is_ascii_alphanumeric() || b == b'_' || b == b'-')
                    }),
                    "unexpected device token format"
                );
            }
            auth = true;
        }
    }
    assert!(auth);
    std::io::Read::read_exact(&mut reader, &mut vec![0; size]).unwrap();
    let (status, data) = match request.split_whitespace().nth(1).unwrap() {
        "/manage/redeem" => ("201 Created", json!({})),
        "/v1/me" => ("200 OK", json!({"tenant":TENANT,"device":device})),
        "/v1/sync" if state.failure.load(SeqCst) == 401 => ("401 Unauthorized", json!({})),
        "/v1/sync" if state.failure.load(SeqCst) == 503 => ("503 Unavailable", json!({})),
        "/v1/sync" => ("404 Not Found", json!({"error":"not found"})),
        "/v1/messages" => {
            state.pulls.fetch_add(1, SeqCst);
            ("200 OK", json!({"messages":[]}))
        }
        _ => panic!("Unknown endpoint"),
    };
    let body = data.to_string();
    let _ = write!(
        stream,
        "HTTP/1.1 {status}\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}",
        body.len()
    );
}

struct Relay {
    state: Arc<State>,
    url: String,
}
impl Relay {
    fn new(device: String) -> Self {
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let url = format!("http://{}", listener.local_addr().unwrap());
        listener.set_nonblocking(true).unwrap();
        let state = Arc::new(State::default());
        let s = state.clone();
        thread::spawn(move || {
            while !s.stop.load(SeqCst) {
                match listener.accept() {
                    Ok((stream, _)) => {
                        let s = s.clone();
                        let device = device.clone();
                        thread::spawn(move || respond(stream, &s, &device));
                    }
                    Err(_) => thread::sleep(Duration::from_millis(10)),
                }
            }
        });
        Self { state, url }
    }
}
impl Drop for Relay {
    fn drop(&mut self) {
        self.state.stop.store(true, SeqCst)
    }
}
fn command(root: &Path) -> Command {
    let mut c = Command::new(BIN);
    c.env("XDG_CONFIG_HOME", root.join("private"))
        .env("HOME", root)
        .env_remove("AGENT_MAIL_DATA")
        .arg("--data-dir")
        .arg(root);
    c
}
struct Mcp(Child);
impl Mcp {
    fn new(root: &Path) -> Self {
        Self::with_trace(root, false)
    }
    fn with_trace(root: &Path, trace: bool) -> Self {
        Self(
            command(root)
                .env("AGENT_MAIL_SYNC_TRACE", if trace { "1" } else { "0" })
                .arg("mcp")
                .stdin(Stdio::piped())
                .stdout(Stdio::piped())
                .stderr(Stdio::piped())
                .spawn()
                .unwrap(),
        )
    }
    fn finish(mut self) -> String {
        drop(self.0.stdin.take());
        let status = self.0.wait().unwrap();
        assert!(status.success());
        let mut log = String::new();
        std::io::Read::read_to_string(self.0.stdout.as_mut().unwrap(), &mut log).unwrap();
        assert!(log.is_empty(), "Background worker polluted MCP stdout");
        std::io::Read::read_to_string(self.0.stderr.as_mut().unwrap(), &mut log).unwrap();
        log
    }
}
impl Drop for Mcp {
    fn drop(&mut self) {
        let _ = self.0.kill();
        let _ = self.0.wait();
    }
}
fn enroll(root: &Path) -> Relay {
    let out = command(root).args(["device", "init"]).output().unwrap();
    assert!(
        out.status.success(),
        "{:?}",
        String::from_utf8_lossy(&out.stderr)
    );
    let device = String::from_utf8(out.stdout)
        .unwrap()
        .split_whitespace()
        .last()
        .unwrap()
        .to_string();
    let relay = Relay::new(device);
    let mut pair = command(root)
        .args(["device", "pair", "--url", &relay.url, "--tenant", TENANT])
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .spawn()
        .unwrap();
    writeln!(pair.stdin.take().unwrap(), "{}", "t".repeat(43)).unwrap();
    assert!(pair.wait().unwrap().success());
    relay
}

#[test]
fn owner_failover_reload_and_push() {
    let root = tempfile::tempdir().unwrap();
    let p = root.path();
    let first = Mcp::new(p);
    let relay = enroll(p);
    let s = &relay.state;
    until(8, "initial restore + ready", || s.pulls.load(SeqCst) >= 2);
    until(3, "reported WS", || network(p) == "websocket");
    let other = Mcp::with_trace(p, true);
    thread::sleep(Duration::from_millis(800));
    assert_eq!(s.upgrades.load(SeqCst), 1);
    assert_eq!(s.connected.load(SeqCst), 1);
    let before = s.pulls.load(SeqCst);
    s.mail.store(true, SeqCst);
    until(3, "WSS hint reconciliation", || {
        s.pulls.load(SeqCst) > before
    });
    assert!(
        !command(p)
            .args(["sync", "--watch"])
            .output()
            .unwrap()
            .status
            .success()
    );
    drop(first); // hard termination, no cooperative cleanup
    until(8, "handover", || {
        s.upgrades.load(SeqCst) == 2 && s.connected.load(SeqCst) == 1
    });
    s.disconnect.store(true, SeqCst);
    until(8, "subscription recovery", || {
        s.upgrades.load(SeqCst) == 3 && s.connected.load(SeqCst) == 1
    });
    let config = p.join("agent-mail.sqlite3.sync.device");
    let blob = fs::read(&config).unwrap();
    fs::remove_file(&config).unwrap();
    until(4, "disable on config removal", || {
        s.connected.load(SeqCst) == 0
    });
    fs::write(&config, blob).unwrap();
    until(5, "re-enable", || s.connected.load(SeqCst) == 1);
    let before = s.pulls.load(SeqCst);
    s.mail.store(true, SeqCst);
    until(3, "mail signal accepted", || {
        !s.mail.load(SeqCst) && s.pulls.load(SeqCst) > before
    });
    let trace = other.finish();
    let expected = [
        "agent-mail: ws ready",
        "agent-mail: ws mail",
        "agent-mail: ws disconnected",
    ];
    assert!(trace.lines().all(|line| expected.contains(&line)));
    assert!(
        expected
            .iter()
            .all(|marker| trace.lines().any(|line| line == *marker))
    );
    until(3, "EOF disconnect", || s.connected.load(SeqCst) == 0);
    assert_eq!(network(p), "idle");
}

#[test]
fn hung_upgrade_does_not_stall_http() {
    let root = tempfile::tempdir().unwrap();
    let p = root.path();
    let relay = enroll(p);
    let s = &relay.state;
    s.hold_upgrade.store(true, SeqCst);
    let client = Mcp::new(p);
    until(5, "blocked upgrade", || s.upgrades.load(SeqCst) > 0);
    until(3, "reported HTTP", || network(p) == "http");
    let before = s.pulls.load(SeqCst);
    let db = rusqlite::Connection::open(PathBuf::from(p).join("agent-mail.sqlite3")).unwrap();
    db.execute("INSERT INTO sessions VALUES('x','x','x','','[]')", [])
        .unwrap();
    until(3, "local write during upgrade", || {
        s.pulls.load(SeqCst) > before
    });
    let current = s.pulls.load(SeqCst);
    until(7, "5 second fallback", || s.pulls.load(SeqCst) > current);
    assert!(client.finish().is_empty());
}

fn network(root: &Path) -> serde_json::Value {
    let output = command(root).args(["manager", "status"]).output().unwrap();
    assert!(output.status.success());
    serde_json::from_slice::<serde_json::Value>(&output.stdout).unwrap()["network"].take()
}

#[test]
fn reports_failure_without_exposing_server_content() {
    for (code, state) in [(401, "auth"), (503, "retry")] {
        let tmp = tempfile::tempdir().unwrap();
        let root = tmp.path();
        assert_eq!(network(root), "unconfigured");
        let relay = enroll(root);
        relay.state.failure.store(code, SeqCst);
        let client = Mcp::new(root);
        until(5, state, || network(root) == state);
        drop(client);
        assert_eq!(network(root), "idle");
        assert!(
            command(root)
                .args(["sync", "--pause"])
                .status()
                .unwrap()
                .success()
        );
        assert_eq!(network(root), "paused");
    }
}

#[test]
fn invalid_config_is_reported_without_credentials() {
    let tmp = tempfile::tempdir().unwrap();
    let path = tmp.path();
    let _mcp = Mcp::new(path);
    fs::write(path.join("agent-mail.sqlite3.sync.device"), b"invalid").unwrap();
    until(5, "invalid config", || network(path) == "config-error");
}
