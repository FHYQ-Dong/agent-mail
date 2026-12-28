use serde_json::{Value, json};
use std::{
    io::{BufRead, BufReader, Write},
    process::{Command, Stdio},
    sync::mpsc,
    thread,
    time::Duration,
};
const BIN: &str = env!("CARGO_BIN_EXE_agent-mail");

#[test]
fn channels_separate_delivery_fetch_and_ack() {
    for harness in ["deepseek", "claude-code"] {
        let root = tempfile::tempdir().unwrap();
        let mut child = Command::new(BIN)
            .env_remove("CLAUDE_CODE_SESSION_ID")
            .arg("--data-dir")
            .arg(root.path())
            .args([
                "channel",
                "--harness",
                harness,
                "--session",
                "bound",
                "--max-notifications",
                "1",
            ])
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .spawn()
            .unwrap();
        let mut input = child.stdin.take().unwrap();
        let lines = BufReader::new(child.stdout.take().unwrap()).lines();
        let (tx, rx) = mpsc::channel::<Value>();
        thread::spawn(move || {
            for line in lines {
                tx.send(serde_json::from_str(&line.unwrap()).unwrap())
                    .unwrap()
            }
        });
        let receive = || {
            rx.recv_timeout(Duration::from_secs(5))
                .expect("channel reply")
        };
        let mut send = |frame: Value| writeln!(input, "{frame}").unwrap();
        send(
            json!({"jsonrpc":"2.0","method":"initialize","id":1,"params":{"protocolVersion":"2025-06-18"}}),
        );
        let hello = receive();
        assert_eq!(
            hello["result"]["capabilities"]["experimental"]["claude/channel"].is_object(),
            harness == "claude-code"
        );
        send(json!({"jsonrpc":"2.0","id":2,"method":"tools/list"}));
        let names = receive();
        assert!(
            names["result"]["tools"]
                .as_array()
                .unwrap()
                .iter()
                .all(|t| !t["name"].as_str().unwrap().starts_with("host_"))
        );
        let db = rusqlite::Connection::open(root.path().join("agent-mail.sqlite3")).unwrap();
        let (mailbox, key): (String, String) = db
            .query_row("SELECT id,thread FROM sessions", [], |r| {
                Ok((r.get(0)?, r.get(1)?))
            })
            .unwrap();
        assert_eq!(key, format!("{harness}:bound"));
        let call = |name: &str, args: Value| {
            json!({"jsonrpc":"2.0","method":"tools/call","id":3,
 "params":{"name":name,"arguments":args,"_meta":{"threadId":"forged","agentMailBinding":{"harness":"test","session":"wrong"}}}})
        };
        send(call("host_wakeup", json!({})));
        assert_eq!(receive()["result"]["isError"], true);
        send(call(
            "send_message",
            json!({"body":"private-test-body","target":mailbox,"request_id":"first"}),
        ));
        let mid = receive()["result"]["structuredContent"]["message_id"].clone();
        assert!(mid.is_string());
        assert!(rx.recv_timeout(Duration::from_millis(400)).is_err());
        let update = |action: &str| {
            let result = Command::new(BIN)
                .arg("--data-dir")
                .arg(root.path())
                .args(["wake", action, &mailbox])
                .output()
                .unwrap();
            assert!(result.status.success());
        };
        update("deny");
        send(json!({"jsonrpc":"2.0","method":"notifications/initialized"}));
        assert!(rx.recv_timeout(Duration::from_millis(650)).is_err());
        assert_eq!(
            db.query_row("SELECT count(*) FROM wakeups", [], |r| r.get::<_, i64>(0))
                .unwrap(),
            0
        );
        update("inherit");
        let note = receive();
        assert!(!note.to_string().contains("private-test-body"));
        if harness == "deepseek" {
            assert_eq!(note["method"], "notifications/agent_mail/incoming");
            assert_eq!(note["params"]["message_id"], mid);
            send(
                json!({"jsonrpc":"2.0","method":"notifications/agent_mail/dispatched","params":{"message_id":"wrong"}}),
            );
            send(call("message_history", json!({})));
            receive();
            assert!(
                db.query_row("SELECT accepted_at IS NULL FROM wakeups", [], |r| r
                    .get::<_, bool>(0))
                    .unwrap()
            );
            send(
                json!({"jsonrpc":"2.0","method":"notifications/agent_mail/dispatched","params":{"message_id":mid}}),
            );
        } else {
            assert_eq!(note["method"], "notifications/claude/channel");
            assert_eq!(note["params"]["meta"]["message_id"], mid);
        }
        send(call("message_history", json!({})));
        receive();
        assert!(db.query_row("SELECT accepted_at IS NOT NULL AND fetched_at IS NULL AND acked_at IS NULL FROM wakeups w JOIN messages m ON m.id=w.message_id",[],|r|r.get::<_,bool>(0)).unwrap());
        send(call("read_message", json!({"message_id":mid})));
        assert_eq!(
            receive()["result"]["structuredContent"]["message"]["body"],
            "private-test-body"
        );
        send(call("ack_message", json!({"message_id":mid})));
        assert_eq!(receive()["result"]["structuredContent"]["acked"], true);
        if harness == "claude-code" {
            send(call(
                "send_message",
                json!({"body":"second","target":mailbox,"request_id":"second"}),
            ));
            receive();
            assert!(rx.recv_timeout(Duration::from_millis(600)).is_err());
        }
        drop(input);
        assert!(child.wait().unwrap().success());
    }
}

#[test]
fn claude_refuses_mismatching_native_session() {
    let root = tempfile::tempdir().unwrap();
    let result = Command::new(BIN)
        .env("CLAUDE_CODE_SESSION_ID", "different")
        .arg("--data-dir")
        .arg(root.path())
        .args(["channel", "--session", "bound"])
        .output()
        .unwrap();
    assert!(!result.status.success());
}
