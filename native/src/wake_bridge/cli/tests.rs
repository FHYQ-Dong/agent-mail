use super::*;
use clap::Parser;
use tungstenite::client::IntoClientRequest;

fn parse(words: &[&str]) -> Options {
    let cli = crate::Cli::try_parse_from(
        ["agent-mail", "codex"]
            .into_iter()
            .chain(words.iter().copied()),
    )
    .unwrap();
    let crate::Action::Codex(options) = cli.action else {
        panic!("Expected interactive CLI")
    };
    options
}

#[test]
fn preserves_resume_flags_prompt_and_approval_options() {
    let opts = parse(&[
        "--budget",
        "1",
        "resume",
        "--last",
        "--no-alt-screen",
        "-s",
        "read-only",
        "-a",
        "on-request",
        "two words",
    ]);
    assert_eq!(opts.budget, Some(1));
    assert_eq!(
        opts.args,
        [
            "resume",
            "--last",
            "--no-alt-screen",
            "-s",
            "read-only",
            "-a",
            "on-request",
            "two words"
        ]
    );
    let opts = parse(&[
        "--binary",
        "path with spaces",
        "--",
        "--no-alt-screen",
        "resume",
        "111",
    ]);
    assert_eq!(opts.binary, Some(PathBuf::from("path with spaces")));
    assert_eq!(opts.args, ["--no-alt-screen", "resume", "111"]);
    assert!(parse(&[]).args.is_empty());
}

#[test]
fn rejects_other_endpoints_and_does_not_forward_prompts_to_server() {
    for flag in [
        "--remote",
        "--remote=ws://localhost",
        "--cloud",
        "--no-daemon",
        "--remote-auth-token-env=TEST",
    ] {
        assert!(server_options(&parse(&["resume", flag]).args).is_err());
    }
    let opts = parse(&[
        "--no-alt-screen",
        "-c",
        "model='example'",
        "--strict-config",
        "resume",
        "--last",
        "prompt",
    ]);
    assert_eq!(
        server_options(&opts.args).unwrap(),
        ["-c", "model='example'", "--strict-config"]
    );
}

#[test]
fn empty_config_is_ephemeral_and_existing_mcp_is_respected() -> Result<()> {
    let dir = tempfile::tempdir()?;
    let exe = dir.path().join("mail box").join("agent-mail");
    let db = exe.with_file_name("data").join("agent-mail.sqlite3");
    let args = mail_config(&exe, &db, "")?;
    let s = args.join("\n");
    let doc = s.parse::<toml_edit::DocumentMut>()?;
    assert_eq!(
        doc["mcp_servers"]["session_mail"]["command"].as_str(),
        exe.to_str()
    );
    assert!(mail_config(&exe, &db, &s)?.is_empty());
    assert!(mail_config(&exe, &dir.path().join("wrong.db"), &s).is_err());
    assert!(
        mail_config(
            &exe,
            &db,
            &format!("{s}\nmcp_servers.session_mail.enabled=false")
        )
        .is_err()
    );
    assert!(mail_config(&exe, &db, "!bad config").is_err());
    assert_eq!(std::fs::read_dir(dir.path())?.count(), 0);
    Ok(())
}

#[test]
fn accepts_only_authenticated_non_browser_loopback_handshake() -> Result<()> {
    let listener = TcpListener::bind((Ipv4Addr::LOCALHOST, 0))?;
    for (auth, origin, path, allowed) in [
        (None, false, "/", false),
        (Some("Bearer other"), false, "/", false),
        (Some("Bearer local-test"), true, "/", false),
        (Some("Bearer local-test"), false, "/other", false),
        (Some("Bearer local-test"), false, "/", true),
    ] {
        let mut req = format!("ws://{}{path}", listener.local_addr()?).into_client_request()?;
        if let Some(auth) = auth {
            req.headers_mut().insert("Authorization", auth.parse()?);
        }
        if origin {
            req.headers_mut()
                .insert("Origin", "https://example.invalid".parse()?);
        }
        let peer = thread::spawn(move || tungstenite::connect(req).is_ok());
        let (stream, _) = listener.accept()?;
        let result = handshake(stream, "local-test");
        assert_eq!(peer.join().unwrap(), allowed);
        assert_eq!(result.is_ok(), allowed);
    }
    Ok(())
}
