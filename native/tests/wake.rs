use rusqlite::{Connection, params};
use serde_json::{Value, json};
use std::{fs, path::Path, process::Command};
use uuid::Uuid;

fn fixture(root: &Path) -> Command {
    let mail = root.join(format!("agent-mail{}", std::env::consts::EXE_SUFFIX));
    let alias = root.join(format!("agent-mail-codex{}", std::env::consts::EXE_SUFFIX));
    fs::copy(env!("CARGO_BIN_EXE_agent-mail"), &mail).unwrap();
    fs::copy(&mail, &alias).unwrap();
    let mut cmd = Command::new(mail);
    cmd.env("CODEX_HOME", root)
        .arg("--data-dir")
        .arg(root.join("data"));
    cmd
}

#[cfg(target_os = "macos")]
#[test]
fn macos_defaults_preserve_launcher_and_private_device_identity() {
    use std::os::unix::fs::PermissionsExt;

    let temp = tempfile::tempdir().unwrap();
    let root = temp.path().canonicalize().unwrap();
    let mut cmd = fixture(&root);
    cmd.env("HOME", &root)
        .env_remove("CODEX_HOME")
        .env_remove("XDG_CONFIG_HOME")
        .args([
            "setup",
            "codex",
            "--wake",
            "--binary",
            "/bin/echo",
            "--apply",
        ]);
    let output = cmd.output().unwrap();
    assert!(
        output.status.success(),
        "{}",
        String::from_utf8_lossy(&output.stderr)
    );
    let settings = root.join("Library/Application Support/Code/User/settings.json");
    let doc: Value = serde_json::from_slice(&fs::read(settings).unwrap()).unwrap();
    let alias = root.join("agent-mail-codex");
    assert_eq!(doc["chatgpt.cliExecutable"], json!(alias));
    assert!(root.join(".codex/agent-mail-launcher.json").is_file());
    let echoed = Command::new(alias)
        .env_clear()
        .env("HOME", &root)
        .arg("probe")
        .output()
        .unwrap();
    assert!(echoed.status.success());
    assert_eq!(String::from_utf8_lossy(&echoed.stdout).trim(), "probe");

    let mut device = Command::new(root.join("agent-mail"));
    device
        .env("HOME", &root)
        .env_remove("XDG_CONFIG_HOME")
        .arg("--data-dir")
        .arg(root.join("data"))
        .args(["device", "init"]);
    let first = device.output().unwrap();
    let second = device.output().unwrap();
    assert!(first.status.success() && second.status.success());
    assert!(!first.stdout.is_empty());
    assert_eq!(first.stdout, second.stdout);
    let dir = root.join(".config/agent-mail");
    let mode = |p: &Path| fs::metadata(p).unwrap().permissions().mode() & 0o777;
    assert_eq!(mode(&dir), 0o700);
    assert_eq!(mode(&dir.join("storage.key")), 0o600);
}

#[test]
fn setup_upgrades_proxy_names_without_copying_values() {
    let root = tempfile::tempdir().unwrap();
    let mut cmd = fixture(root.path());
    cmd.env("HTTPS_PROXY", "http://private-proxy.invalid")
        .args(["setup", "codex", "--apply"]);
    assert!(cmd.output().unwrap().status.success());
    let cfg = root.path().join("config.toml");
    let saved = fs::read_to_string(&cfg).unwrap();
    assert!(saved.contains("HTTPS_PROXY") && !saved.contains("private-proxy"));
    let mut legacy = saved.parse::<toml_edit::DocumentMut>().unwrap();
    legacy["mcp_servers"]["session_mail"]
        .as_table_mut()
        .unwrap()
        .remove("env_vars");
    fs::write(&cfg,format!("{legacy}\nenv_vars = ['CUSTOM', 'NO_PROXY'] # keep\nenv = {{HTTP_PROXY='http://custom.invalid'}}\n")).unwrap();
    let result = cmd.output().unwrap();
    assert!(
        result.status.success(),
        "{}",
        String::from_utf8_lossy(&result.stderr)
    );
    let preview = String::from_utf8_lossy(&result.stdout);
    assert!(!preview.contains("custom.invalid") && !preview.contains("private-proxy"));
    let edited = fs::read_to_string(cfg).unwrap();
    assert!(edited.contains("# keep") && edited.contains("custom.invalid"));
    assert!(!edited.contains("private-proxy"));
    let doc = edited.parse::<toml_edit::DocumentMut>().unwrap();
    let vars = doc["mcp_servers"]["session_mail"]["env_vars"]
        .as_array()
        .unwrap();
    let names: Vec<_> = vars.iter().filter_map(|v| v.as_str()).collect();
    assert_eq!(names.iter().filter(|n| **n == "NO_PROXY").count(), 1);
    assert!(
        names.contains(&"CUSTOM")
            && names.contains(&"HTTPS_PROXY")
            && !names.contains(&"HTTP_PROXY")
    );
}

#[test]
fn upgrade_preserves_proxy_comments_and_requires_explicit_opt_in() {
    let tmp = tempfile::tempdir().unwrap();
    let root = tmp.path();
    let settings = root.join("settings.json");
    let cfg = root.join("config.toml");
    let launcher = root.join("agent-mail-launcher.json");
    let original = "# original\n[features]\nmulti_agent_v2=false # preserve\n";
    fs::write(&cfg, original).unwrap();
    let proxy = root.join("dummy-proxy");
    fs::write(&proxy, []).unwrap();
    let before = format!(
        "{{\n // proxy\n \"chatgpt.cliExecutable\": {},\n \"other\": 42,\n}}\n",
        json!(proxy)
    );
    fs::write(&settings, &before).unwrap();
    let mut cmd = fixture(root);
    cmd.args(["setup", "codex", "--wake", "--settings"])
        .arg(&settings);
    assert!(cmd.output().unwrap().status.success());
    assert!(!launcher.exists());
    assert_eq!(fs::read_to_string(&cfg).unwrap(), original);
    assert_eq!(fs::read_to_string(&settings).unwrap(), before);
    let mut base = Command::new(cmd.get_program());
    assert!(
        base.env("CODEX_HOME", root)
            .arg("--data-dir")
            .arg(root.join("data"))
            .args(["setup", "codex", "--apply"])
            .output()
            .unwrap()
            .status
            .success()
    );
    let apply = cmd.arg("--apply").output().unwrap();
    assert!(
        apply.status.success(),
        "{}",
        String::from_utf8_lossy(&apply.stderr)
    );
    let data: Value = serde_json::from_slice(&fs::read(launcher).unwrap()).unwrap();
    assert_eq!(data["BIN"], json!(proxy));
    assert_eq!(
        data["DB"],
        json!(root.join("data").join("agent-mail.sqlite3"))
    );
    assert!(!root.join("data/agent-mail.sqlite3.wake.json").exists());
    let edited = fs::read_to_string(&settings).unwrap();
    let repeated = cmd.output().unwrap();
    assert!(
        repeated.status.success(),
        "{}",
        String::from_utf8_lossy(&repeated.stderr)
    );
    assert_eq!(fs::read_to_string(&settings).unwrap(), edited);
    assert!(base.output().unwrap().status.success());
    assert!(
        edited.contains("// proxy")
            && edited.contains("agent-mail-codex")
            && edited.contains("\"other\": 42")
    );
    let toml = fs::read_to_string(cfg).unwrap();
    assert!(toml.contains("# preserve"));
    let doc = toml.parse::<toml_edit::DocumentMut>().unwrap();
    for flag in ["multi_agent_v2", "wake_on_agent_messages"] {
        assert_eq!(doc["features"][flag].as_bool(), Some(true));
    }
}

#[test]
fn allowlist_accepts_only_canonical_local_threads_and_is_revocable() {
    let tmp = tempfile::tempdir().unwrap();
    let root = tmp.path();
    let mut cmd = fixture(root);
    cmd.arg("wake");
    let invoke = |args: &[&str]| {
        Command::new(cmd.get_program())
            .args(cmd.get_args())
            .args(args)
            .output()
            .unwrap()
    };
    assert!(invoke(&["list"]).status.success());
    let db = Connection::open(root.join("data").join("agent-mail.sqlite3")).unwrap();
    let tid = Uuid::new_v4().to_string();
    let mailbox = Uuid::new_v4().to_string();
    for (id, t) in [
        (mailbox.clone(), tid.clone()),
        (Uuid::new_v4().to_string(), Uuid::new_v4().to_string()),
        (Uuid::new_v4().to_string(), "dsh:example".into()),
    ] {
        db.execute(
            "INSERT INTO sessions VALUES(?,?,'Same','','[]')",
            params![id, t],
        )
        .unwrap();
    }
    let enabled = || {
        let rows = serde_json::from_slice::<Value>(&invoke(&["list"]).stdout).unwrap();
        rows.as_array()
            .unwrap()
            .iter()
            .find(|r| r["mailbox"] == mailbox)
            .unwrap()["enabled"]
            .as_bool()
            .unwrap()
    };
    assert!(enabled());
    assert!(invoke(&["default", "manual"]).status.success());
    assert!(!enabled());
    assert!(!invoke(&["allow", "title:Same"]).status.success());
    assert!(invoke(&["allow", &mailbox]).status.success());
    let acl = root.join("data/agent-mail.sqlite3.wake.json");
    assert_eq!(
        serde_json::from_slice::<Value>(&fs::read(&acl).unwrap()).unwrap()["overrides"][&tid],
        json!(true)
    );
    let list = serde_json::from_slice::<Value>(&invoke(&["list"]).stdout).unwrap();
    assert_eq!(list.as_array().unwrap().len(), 2);
    assert!(invoke(&["deny", &mailbox]).status.success());
    assert!(invoke(&["default", "online"]).status.success());
    assert!(!enabled());
    assert!(invoke(&["inherit", &mailbox]).status.success());
    assert!(enabled());
    assert!(invoke(&["default", "off"]).status.success());
    assert!(invoke(&["allow", &mailbox]).status.success());
    assert!(!enabled());
    for h in ["deepseek", "claude-code"] {
        let id = Uuid::new_v4().to_string();
        db.execute(
            "INSERT INTO sessions VALUES(?,?,'Channel','','[]')",
            params![id, format!("{h}:test")],
        )
        .unwrap();
        assert!(invoke(&["deny", &id]).status.success());
        assert!(invoke(&["default", "online"]).status.success());
        let rows = serde_json::from_slice::<Value>(&invoke(&["list"]).stdout).unwrap();
        assert!(
            rows.as_array()
                .unwrap()
                .iter()
                .any(|r| r["mailbox"] == id && r["enabled"] == false)
        );
    }
    fs::write(&acl, "invalid").unwrap();
    assert!(!invoke(&["allow", &mailbox]).status.success());
    assert_eq!(fs::read_to_string(&acl).unwrap(), "invalid");
}
