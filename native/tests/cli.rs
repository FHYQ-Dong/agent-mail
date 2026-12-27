use serde_json::{Value, json};
use std::{
    fs,
    io::{BufRead, BufReader, Write},
    path::Path,
    process::{Child, Command, Stdio},
};
const BIN: &str = env!("CARGO_BIN_EXE_agent-mail");

struct Session {
    child: Child,
    reader: BufReader<std::process::ChildStdout>,
}
impl Session {
    fn new(dir: &Path) -> Self {
        let mut child = Command::new(BIN)
            .arg("--data-dir")
            .arg(dir)
            .arg("mcp")
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .spawn()
            .unwrap();
        let reader = BufReader::new(child.stdout.take().unwrap());
        let mut session = Self { child, reader };
        assert_eq!(
            session.request("initialize", json!({"protocolVersion":"2025-06-18"}))["protocolVersion"],
            "2025-06-18"
        );
        session
    }
    fn request(&mut self, method: &str, params: Value) -> Value {
        writeln!(
            self.child.stdin.as_mut().unwrap(),
            "{}",
            json!({"jsonrpc":"2.0","method":method,"id":1,"params":params})
        )
        .unwrap();
        let mut line = String::new();
        self.reader.read_line(&mut line).unwrap();
        serde_json::from_str::<Value>(&line).unwrap()["result"].take()
    }
    fn tool(&mut self, t: &str, name: &str, args: Value) -> Value {
        self.request(
            "tools/call",
            json!({"name":name,"arguments":args,"_meta":{"threadId":t}}),
        )
    }
}
impl Drop for Session {
    fn drop(&mut self) {
        drop(self.child.stdin.take());
        let _ = self.child.wait();
    }
}
#[test]
fn separate_processes_share_and_authorize() {
    let root = tempfile::tempdir().unwrap();
    let (mut left, mut right) = (Session::new(root.path()), Session::new(root.path()));
    let a = &uuid::Uuid::new_v4().to_string();
    let b = &uuid::Uuid::new_v4().to_string();
    for thread in [a, b] {
        left.tool(thread, "register_session", json!({"title":"重名"}));
    }
    let mailbox=right.tool(b,"register_session",json!({"title":"重名"}))["structuredContent"]["mailbox_id"].clone();
    let mut msg = json!({"target":mailbox,"request_id":"r1","body":"Hello"});
    let mid = left.tool(a, "send_message", msg.clone())["structuredContent"]["message_id"].clone();
    assert!(mid.is_string());
    let timeline=right.tool(b,"host_timeline",json!({"title":"display","turn":"one"}))["structuredContent"].clone();
    assert_eq!(timeline["messages"][0]["id"], mid);
    assert_eq!(
        right.tool(b, "host_timeline", json!({"title":"display","turn":"two"}))["structuredContent"]
            ["messages"][0]["turn"],
        "one"
    );
    assert_eq!(
        left.tool(a, "mail_events", json!({"cursor":timeline["cursor"]}))["isError"],
        true
    );
    assert_eq!(
        right.tool(b, "mail_events", json!({"cursor":timeline["cursor"]}))["structuredContent"]["events"],
        json!([])
    );

    assert_eq!(
        left.tool(a, "send_message", msg.clone())["structuredContent"]["duplicate"],
        true
    );
    msg["body"] = json!("changed");
    assert_eq!(left.tool(a, "send_message", msg)["isError"], true);
    let arg = json!({"message_id":mid});
    assert_eq!(right.tool(b, "ack_message", arg.clone())["isError"], true);
    assert_eq!(left.tool(a, "read_message", arg.clone())["isError"], true);
    assert_eq!(
        right.tool(b, "read_message", arg.clone())["structuredContent"]["message"]["body"],
        "Hello"
    );
    right.tool(
        b,
        "reply_message",
        json!({"message_id":mid,"request_id":"r2","body":"world"}),
    );
    assert_eq!(
        right.tool(b, "ack_message", arg)["structuredContent"]["acked"],
        true
    );
    assert_eq!(
        left.tool(a, "inbox", json!({}))["structuredContent"]["messages"][0]["reply_to"],
        mid
    );
    assert_eq!(
        right.tool(b, "inbox", json!({}))["structuredContent"]["messages"],
        json!([])
    );
}
#[test]
fn discover_does_not_initialize_an_unenrolled_device() {
    let root = tempfile::tempdir().unwrap();
    let data = root.path().join("empty");
    let output = Command::new(BIN)
        .arg("--data-dir")
        .arg(&data)
        .args(["device", "discover"])
        .output()
        .unwrap();
    assert!(!output.status.success());
    assert!(!data.exists());
}

#[test]
fn config_preserves_existing_settings() {
    let root = tempfile::tempdir().unwrap();
    let file = root.path().join("config.toml");
    let before = "# keep\nmodel = 'example'\n";
    fs::write(&file, before).unwrap();
    let mut cmd = Command::new(BIN);
    cmd.env("CODEX_HOME", root.path()).args(["setup", "codex"]);
    assert!(cmd.output().unwrap().status.success());
    assert_eq!(fs::read_to_string(&file).unwrap(), before);
    assert!(cmd.arg("--apply").output().unwrap().status.success());
    let saved = fs::read_to_string(&file).unwrap();
    assert!(saved.contains(before) && saved.contains("mcp_servers.session_mail"));
    assert_eq!(fs::read_dir(root.path()).unwrap().count(), 2);
    assert!(cmd.output().unwrap().status.success());
    assert_eq!(fs::read_dir(root.path()).unwrap().count(), 2);
    cmd.env("AGENT_MAIL_DATA", root.path().join("different"));
    assert!(!cmd.output().unwrap().status.success());
    assert_eq!(fs::read_to_string(file).unwrap(), saved);
}
