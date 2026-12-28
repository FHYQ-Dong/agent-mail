use serde_json::{Value, json};
use std::{
    fs,
    io::{BufRead, BufReader, Write},
    path::Path,
    process::{Child, Command, Stdio},
};
const BIN: &str = env!("CARGO_BIN_EXE_agent-mail");

#[test]
fn plain_cli_setup_is_opt_in_reversible_and_independent_of_vscode() {
    let root = tempfile::tempdir().unwrap();
    let config = root.path().join("config.toml");
    let other = "[mcp_servers.other]\ncommand = 'other'\n";
    fs::write(&config, other).unwrap();
    let configure = |args: &[&str]| {
        Command::new(BIN)
            .env("CODEX_HOME", root.path())
            .env("APPDATA", root.path())
            .env("HOME", root.path())
            .env("XDG_CONFIG_HOME", root.path())
            .args([
                "--data-dir",
                root.path().to_str().unwrap(),
                "setup",
                "codex",
            ])
            .args(args)
            .output()
            .unwrap()
            .status
            .success()
    };
    assert!(configure(&["--cli-wake", "--unload-now"]));
    assert_eq!(fs::read_to_string(&config).unwrap(), other);
    let enable = ["--cli-wake", "--unload-now", "--apply"];
    assert!(configure(&enable));
    let saved = fs::read_to_string(&config).unwrap();
    assert!(saved.contains("AGENT_MAIL_CODEX_HOME"));
    assert!(saved.contains("thread_unload_delay_secs = 0"));
    assert!(!root.path().join("agent-mail-launcher.json").exists());
    assert!(!root.path().join("Code/User/settings.json").exists());
    assert!(configure(&enable));
    assert_eq!(saved, fs::read_to_string(&config).unwrap());
    assert!(configure(&["--disable-cli-wake", "--apply"]));
    let restored = fs::read_to_string(&config).unwrap();
    assert!(
        !restored.contains("thread_unload_delay_secs")
            && !restored.contains("AGENT_MAIL_CODEX_HOME")
    );
    assert!(restored.contains(other));
    fs::write(&config, format!("thread_unload_delay_secs = 8\n{restored}")).unwrap();
    assert!(!configure(&enable));
    assert!(configure(&["--cli-wake", "--apply"]));
    assert!(configure(&["--disable-cli-wake", "--apply"]));
    assert!(
        fs::read_to_string(&config)
            .unwrap()
            .contains("thread_unload_delay_secs = 8")
    );
}

struct Session {
    child: Child,
    reader: BufReader<std::process::ChildStdout>,
}
impl Session {
    fn new(dir: &Path) -> Self {
        Self::start(dir, false)
    }
    fn start(dir: &Path, cli_wake: bool) -> Self {
        let mut command = Command::new(BIN);
        command.env_remove("AGENT_MAIL_CODEX_HOME");
        if cli_wake {
            command.env("AGENT_MAIL_CODEX_HOME", dir);
        }
        let mut child = command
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
fn cli_receiver_transfers_to_the_remaining_mcp_and_releases_on_last_exit() {
    use std::time::{Duration, Instant};
    let root = tempfile::tempdir().unwrap();
    let dir = root.path();
    let lock = || {
        let mut locks = fs::read_dir(dir)
            .unwrap()
            .map(|entry| entry.unwrap().path())
            .filter(|p| p.to_string_lossy().ends_with(".wake.lock"));
        let path = locks.next()?;
        assert!(locks.next().is_none(), "Expected just one receiver lock");
        let file = fs::OpenOptions::new()
            .read(true)
            .write(true)
            .open(path)
            .unwrap();
        match file.try_lock() {
            Ok(()) => Some(false),
            Err(std::fs::TryLockError::WouldBlock) => Some(true),
            Err(e) => panic!("Could not inspect receiver lock: {e}"),
        }
    };
    let await_owner = || {
        let start = Instant::now();
        while lock() != Some(true) {
            assert!(start.elapsed() < Duration::from_secs(5), "Missing receiver");
            std::thread::sleep(Duration::from_millis(50));
        }
    };
    // A tools-only MCP must neither elect itself nor keep a receiver alive.
    let tools_only = Session::new(dir);
    assert_eq!(lock(), None);
    let first = Session::start(dir, true);
    await_owner();
    let second = Session::start(dir, true);
    drop(first);
    await_owner();
    drop(second);
    assert_eq!(lock(), Some(false));
    drop(tools_only);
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
