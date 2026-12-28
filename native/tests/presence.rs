use serde_json::{Value, json};
use std::{
    io::{BufRead, BufReader, Write},
    path::Path,
    process::{Child, Command, Stdio},
};
fn cmd(dir: &Path) -> Command {
    let mut c = Command::new(env!("CARGO_BIN_EXE_agent-mail"));
    c.arg("--data-dir")
        .arg(dir)
        .env_remove("CLAUDE_CODE_SESSION_ID");
    c
}
fn read(dir: &Path, args: &[&str]) -> Value {
    let result = cmd(dir).args(args).output().unwrap();
    assert!(
        result.status.success(),
        "{}",
        String::from_utf8_lossy(&result.stderr)
    );
    serde_json::from_slice(&result.stdout).unwrap()
}
struct Link(Child);
impl Link {
    fn new(dir: &Path) -> Self {
        let mut link = Self(
            cmd(dir)
                .args([
                    "channel",
                    "--harness",
                    "deepseek",
                    "--session",
                    "local-test",
                ])
                .stdin(Stdio::piped())
                .stdout(Stdio::piped())
                .spawn()
                .unwrap(),
        );
        link.send(json!({"id":1,"method":"initialize","params":{}}));
        link
    }
    fn send(&mut self, mut msg: Value) {
        msg["jsonrpc"] = json!("2.0");
        writeln!(self.0.stdin.as_mut().unwrap(), "{msg}").unwrap();
        if msg.get("id").is_some() {
            let mut line = String::new();
            BufReader::new(self.0.stdout.as_mut().unwrap())
                .read_line(&mut line)
                .unwrap();
            assert!(
                serde_json::from_str::<Value>(&line)
                    .unwrap()
                    .get("result")
                    .is_some(),
                "{line}"
            );
        }
    }
    fn ready(&mut self, listen: bool) {
        self.send(json!({"method":"notifications/initialized","params":{"listening":listen}}));
        self.send(json!({"method":"tools/list","id":2}));
    }
}
impl Drop for Link {
    fn drop(&mut self) {
        let _ = self.0.kill();
        let _ = self.0.wait();
    }
}
#[test]
fn live_bindings_deduplicate_and_survive_other_process_crash() {
    let d = tempfile::tempdir().unwrap();
    let path = d.path();
    let status = || read(path, &["sessions"])["sessions"][0]["presence"].clone();
    let mut cold = Link::new(path);
    assert_eq!(status(), "disconnected");
    cold.ready(true);
    assert_eq!(status(), "listening");
    let mut a = Link::new(path);
    a.ready(false);
    let mut b = Link::new(path);
    b.ready(false);
    assert_eq!(
        read(path, &["sessions", "--online"])["counts"]["connected"],
        1
    );
    drop(a);
    assert_eq!(status(), "connected");
    drop(b);
    assert_eq!(status(), "listening");
    assert_eq!(read(path, &["sessions", "--online"])["sessions"], json!([]));
    cold.send(json!({"method":"notifications/agent_mail/presence","params":{"listening":false}}));
    cold.send(json!({"method":"tools/list","id":3}));
    assert_eq!(status(), "connected");
    drop(cold);
    assert_eq!(status(), "disconnected");
}
#[test]
fn manager_is_scoped_to_one_database() {
    let d = tempfile::tempdir().unwrap();
    let other = tempfile::tempdir().unwrap();
    let path = d.path();
    let start = read(path, &["manager", "start"]);
    let again = read(path, &["manager", "start"]);
    let different = read(other.path(), &["manager", "status"]);
    let stop = read(path, &["manager", "stop"]);
    assert_eq!(start["running"], true);
    assert_eq!(again, start);
    assert_eq!(different["running"], false);
    assert_eq!(stop["running"], false);
}

#[test]
fn shared_mcp_activity_is_distinct_from_a_fixed_connection() {
    let d = tempfile::tempdir().unwrap();
    let path = d.path();
    let id = uuid::Uuid::new_v4().to_string();
    let start = |args: &[&str]| {
        let mut link = Link(
            cmd(path)
                .env_remove("AGENT_MAIL_CODEX_HOME")
                .arg("mcp")
                .args(args)
                .stdin(Stdio::piped())
                .stdout(Stdio::piped())
                .spawn()
                .unwrap(),
        );
        link.send(json!({"id":1,"method":"initialize","params":{}}));
        link.ready(false);
        link
    };
    let mut shared = start(&[]);
    shared.send(json!({"id":3,"method":"tools/call","params":{"name":"register_session","arguments":{"title":"Local"},"_meta":{"threadId":id}}}));
    let state = || read(path, &["sessions", &id])["sessions"][0]["presence"].clone();
    assert_eq!(state(), "recent");
    let fixed = start(&["--harness", "codex", "--session", &id]);
    assert_eq!(state(), "connected");
    drop(fixed);
    assert_eq!(state(), "recent");
    drop(shared);
    assert_eq!(state(), "disconnected");
}

#[test]
fn snapshot_does_not_migrate_or_overwrite() {
    let tmp = tempfile::tempdir().unwrap();
    let path = tmp.path();
    let db = rusqlite::Connection::open(path.join("agent-mail.sqlite3")).unwrap();
    db.execute_batch("CREATE TABLE old(v);INSERT INTO old VALUES(42);")
        .unwrap();
    let copy = path.join("backup.sqlite3");
    let save = || {
        cmd(path)
            .args(["manager", "snapshot"])
            .arg(&copy)
            .output()
            .unwrap()
    };
    assert!(save().status.success());
    assert!(!db.table_exists(None, "sessions").unwrap());
    assert!(!save().status.success());
    assert_eq!(
        rusqlite::Connection::open(&copy)
            .unwrap()
            .query_row("SELECT v FROM old", [], |r| r.get::<_, i32>(0))
            .unwrap(),
        42
    );
}
