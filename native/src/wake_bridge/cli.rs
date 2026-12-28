//! A private, short-lived WebSocket endpoint for the stock Codex terminal.
//! The same stdio App Server and wake state machine serve the IDE and CLI.
use super::*;
use anyhow::{Context, bail};
use base64::{Engine, engine::general_purpose::URL_SAFE_NO_PAD};
use std::{
    net::{Ipv4Addr, TcpListener, TcpStream},
    path::{Path, PathBuf},
    process::Child,
};
use tungstenite::{
    Error as WsError, Message, WebSocket, accept_hdr_with_config,
    handshake::server::{Request, Response},
    protocol::WebSocketConfig,
};

const TOKEN_ENV: &str = "AGENT_MAIL_CLI_CONNECTION_TOKEN";
const FRAME_LIMIT: usize = 64 * 1024 * 1024;

#[cfg(test)]
mod tests;

#[derive(clap::Args, Debug)]
#[command(
    after_help = "Examples:\n  agent-mail codex\n  agent-mail codex resume --last\n  agent-mail codex --binary /path/to/codex -- --no-alt-screen\n\nApprove wake separately for each registered mailbox. Unattended turns may incur charges."
)]
pub(crate) struct Options {
    /// Absolute path to the stock Codex executable (defaults to codex on PATH)
    #[arg(long)]
    binary: Option<PathBuf>,
    /// Maximum automatic injection attempts per session per rolling hour, 0 disables wake
    #[arg(long,value_parser=clap::value_parser!(u8).range(0..=10))]
    budget: Option<u8>,
    /// Rolling hourly wake budget shared by this database
    #[arg(long)]
    hourly: Option<u32>,
    /// Arguments passed to the interactive Codex TUI, including resume [--last|ID]
    #[arg(trailing_var_arg=true, allow_hyphen_values=true, num_args=0..)]
    args: Vec<OsString>,
}

fn same_file(a: &Path, b: &Path) -> bool {
    a == b
        || a.canonicalize()
            .is_ok_and(|p| b.canonicalize().is_ok_and(|q| p == q))
}

fn launch(options: &Options, db: &Path) -> Result<Launch> {
    let binary = match &options.binary {
        Some(p) => p.clone(),
        None => wake::stock_codex()?,
    };
    wake::validate_binary(&binary)?;
    let (budget, hourly) = limits(&wake::home()?, db)?;
    let budget = options.budget.unwrap_or(budget);
    ensure!(budget <= 10, "Invalid wake budget");
    Ok(Launch {
        cap: Some((
            options.budget.unwrap_or(u8::MAX),
            options.hourly.unwrap_or(u32::MAX),
        )),
        binary,
        db: db.to_owned(),
        acl: wake::acl(db),
        budget,
        hourly: options.hourly.unwrap_or(hourly),
    })
}

pub(crate) fn limits(home: &Path, db: &Path) -> Result<(u8, u32)> {
    let (mut budget, mut hourly) = quota::DEFAULT;
    // Honour existing limits (including a disabled budget), without using the
    // IDE's binary, database or grants for a different CLI installation.
    if let Some(raw) = wake::Edit::read(&home.join(wake::LAUNCHER))? {
        let cfg: Value = serde_json::from_str(raw.trim_start_matches('\u{feff}'))?;
        if cfg["DB"]
            .as_str()
            .is_some_and(|p| same_file(Path::new(p), db))
        {
            budget = cfg["BUDGET"].as_str().unwrap_or("1").parse().unwrap_or(0);
            hourly = cfg["HOURLY_BUDGET"]
                .as_str()
                .unwrap_or("3")
                .parse()
                .unwrap_or(0);
        }
    }
    Ok((budget, hourly))
}

// Never silently repoint a configured mailbox server or enable a disabled one.
fn mail_config(exe: &Path, db: &Path, config: &str) -> Result<Vec<String>> {
    let doc = config
        .trim_start_matches('\u{feff}')
        .parse::<toml_edit::DocumentMut>()
        .map_err(|_| anyhow::anyhow!("Cannot parse Codex config.toml"))?;
    let folder = db.parent().context("Missing data directory")?;
    if let Some(item) = doc.get("mcp_servers").and_then(|s| s.get("session_mail")) {
        let entry = item
            .as_table_like()
            .context("Invalid session_mail configuration")?;
        ensure!(
            entry
                .get("enabled")
                .is_none_or(|v| v.as_bool() == Some(true)),
            "session_mail is disabled in config.toml"
        );
        let program = entry
            .get("command")
            .and_then(|v| v.as_str())
            .context("Missing session_mail command")?;
        let cmd = Path::new(program);
        let args: Vec<_> = entry
            .get("args")
            .and_then(|v| v.as_array())
            .context("Invalid session_mail arguments")?
            .iter()
            .map(|v| v.as_str())
            .collect();
        let dir = match args.as_slice() {
            [Some("mcp")] => cmd.with_file_name("data"),
            [Some("mcp"), Some("--data-dir"), Some(dir)] => PathBuf::from(dir),
            _ => bail!("Expected a Codex session_mail MCP server. Check agent-mail setup codex"),
        };
        ensure!(
            same_file(&dir, folder),
            "session_mail uses a different data directory. Check --data-dir and CODEX_HOME"
        );
        return Ok(vec![]);
    }
    // A fresh CLI install can run without permanently rewriting config.toml.
    let cmd = toml_edit::Value::from(exe.to_str().context("Invalid executable path")?);
    let mut args = toml_edit::Array::new();
    for arg in [
        "mcp",
        "--data-dir",
        folder.to_str().context("Invalid data path")?,
    ] {
        args.push(arg)
    }
    let proxy_vars = crate::add_proxy_vars(&mut toml_edit::Table::new())?;
    Ok(vec![
        format!("mcp_servers.session_mail.command={cmd}"),
        format!("mcp_servers.session_mail.args={args}"),
        format!("mcp_servers.session_mail.env_vars={proxy_vars}"),
        "mcp_servers.session_mail.startup_timeout_sec=30".into(),
    ])
}

fn server_options(args: &[OsString]) -> Result<Vec<OsString>> {
    let mut out = vec![];
    let mut iter = args.iter();
    while let Some(arg) = iter.next() {
        let Some(s) = arg.to_str() else { continue };
        if s == "--" {
            break;
        }
        let (flag, value) = s.split_once('=').map_or((s, None), |(k, v)| (k, Some(v)));
        match flag {
            "--cloud" | "--remote" | "--remote-auth-token-env" | "--no-daemon" => {
                bail!("agent-mail codex manages its own local endpoint. Remove {flag}")
            }
            "-c" | "--config" | "--enable" | "--disable" => {
                let v = match value {
                    Some(v) => v,
                    None => iter
                        .next()
                        .and_then(|v| v.to_str())
                        .context("Missing Codex option value")?,
                };
                ensure!(
                    !v.starts_with("mcp_servers.session_mail"),
                    "Use --data-dir to select Agent Mail storage"
                );
                out.push(OsString::from(flag));
                out.push(OsString::from(v));
            }
            "--strict-config" => out.push(arg.clone()),
            _ => (),
        }
    }
    Ok(out)
}

// Drop closes pipes and reaps only the processes launched by this invocation.
struct Process(Child);
impl Process {
    fn status(&mut self) -> Result<Option<i32>> {
        Ok(self.0.try_wait()?.map(|s| s.code().unwrap_or(1)))
    }
    fn wait_for_exit(&mut self, timeout: Duration) -> Result<Option<i32>> {
        let end = Instant::now() + timeout;
        while Instant::now() < end {
            if let Some(code) = self.status()? {
                return Ok(Some(code));
            }
            thread::sleep(Duration::from_millis(20));
        }
        self.status()
    }
}
impl Drop for Process {
    fn drop(&mut self) {
        drop(self.0.stdin.take());
        if self
            .wait_for_exit(Duration::from_millis(650))
            .ok()
            .flatten()
            .is_none()
        {
            let _ = self.0.kill();
            let _ = self.0.wait();
        }
    }
}

fn handshake(stream: TcpStream, token: &str) -> Result<WebSocket<TcpStream>> {
    // Do not inherit a nonblocking listener's mode on Windows. The pump relies
    // on read timeouts to avoid a busy loop while waiting for either peer.
    stream.set_nonblocking(false)?;
    stream.set_nodelay(true)?;
    stream.set_read_timeout(Some(Duration::from_secs(2)))?;
    stream.set_write_timeout(Some(Duration::from_secs(5)))?;
    let auth = format!("Bearer {token}");
    let config = WebSocketConfig::default()
        .max_message_size(Some(FRAME_LIMIT))
        .max_frame_size(Some(FRAME_LIMIT));
    let socket = accept_hdr_with_config(
        stream,
        |req: &Request, res: Response| {
            if req
                .uri()
                .path_and_query()
                .is_some_and(|p| p.as_str() == "/")
                && !req.headers().contains_key("Origin")
                && req
                    .headers()
                    .get("Authorization")
                    .is_some_and(|v| v.as_bytes() == auth.as_bytes())
            {
                Ok(res)
            } else {
                Err(tungstenite::http::Response::builder()
                    .status(403)
                    .body(None)
                    .unwrap())
            }
        },
        Some(config),
    )
    .map_err(|_| anyhow::anyhow!("Rejected local CLI connection"))?;
    socket
        .get_ref()
        .set_read_timeout(Some(Duration::from_millis(15)))?;
    Ok(socket)
}

fn connect(
    listener: &TcpListener,
    host: &mut Process,
    token: &str,
) -> Result<Result<WebSocket<TcpStream>, i32>> {
    let deadline = Instant::now() + Duration::from_secs(45);
    while Instant::now() < deadline {
        if let Some(code) = host.status()? {
            return Ok(Err(code));
        }
        match listener.accept() {
            Ok((stream, addr)) if addr.ip().is_loopback() => {
                if let Ok(ws) = handshake(stream, token) {
                    return Ok(Ok(ws));
                }
            }
            Ok(_) => (),
            Err(e) if e.kind() == io::ErrorKind::WouldBlock => {
                thread::sleep(Duration::from_millis(20))
            }
            Err(e) => return Err(e.into()),
        }
    }
    bail!(
        "Timed out waiting for Codex CLI to connect. Check --remote and --remote-auth-token-env support"
    )
}

fn pump(
    socket: &mut WebSocket<TcpStream>,
    server: &mut Process,
    host: &mut Process,
    cfg: &mut Launch,
    db: &mut Connection,
) -> Result<Option<i32>> {
    let input = Arc::new(Mutex::new(server.0.stdin.take()));
    let output = server
        .0
        .stdout
        .take()
        .context("Missing App Server output")?;
    let (tx, rx) = mpsc::sync_channel(16);
    thread::spawn(move || {
        for line in BufReader::new(output).lines() {
            if tx.send(line).is_err() {
                break;
            }
        }
    });
    let state = Shared::default();
    let mut observed = Observations::default();
    let (signal, events) = mpsc::channel();
    let mut check = Instant::now();
    let mut warned = false;
    loop {
        // Drain a bounded batch before reading, so either peer can make progress.
        for _ in 0..64 {
            let line = match rx.try_recv() {
                Ok(line) => line?,
                Err(mpsc::TryRecvError::Empty) => break,
                Err(mpsc::TryRecvError::Disconnected) => return Ok(None),
            };
            let frame: Value = serde_json::from_str(&line).context("Invalid App Server frame")?;
            let hidden = state.lock().unwrap().child(&frame, &signal);
            if !hidden {
                socket.send(Message::Text(line.into()))?;
            }
            if let Ok(Signal::Accepted(lease)) = events.try_recv() {
                record_acceptance(db, lease)
            }
        }
        match socket.read() {
            Ok(Message::Text(line)) => {
                // Enforce one valid JSON-RPC object per stdio line.
                let frame: Value =
                    serde_json::from_str(&line).context("Invalid Codex CLI frame")?;
                ensure!(frame.is_object(), "Expected a Codex RPC object");
                state.lock().unwrap().host(&frame);
                let mut pipe = input.lock().unwrap();
                let stdin = pipe.as_mut().context("App Server input closed")?;
                writeln!(stdin, "{frame}")?;
                stdin.flush()?;
            }
            Ok(Message::Close(_)) | Err(WsError::ConnectionClosed | WsError::AlreadyClosed) => {
                return Ok(None);
            }
            Ok(Message::Ping(_)) => socket.flush()?,
            Ok(Message::Pong(_)) => (),
            Ok(_) => bail!("Expected text frames from Codex CLI"),
            Err(WsError::Io(e))
                if matches!(
                    e.kind(),
                    io::ErrorKind::WouldBlock | io::ErrorKind::TimedOut
                ) => {}
            Err(e) => return Err(e.into()),
        }
        if Instant::now() >= check {
            if let Some(code) = host.status()? {
                return Ok(Some(code));
            }
            check = Instant::now() + Duration::from_millis(400);
            if cfg.hourly != 0 && cfg.budget != 0 {
                let failed = tick(db, cfg, &state, &input, &mut observed).is_err();
                if failed && !warned {
                    eprintln!("Agent Mail CLI wake temporarily unavailable")
                }
                warned = failed;
            }
        }
    }
}

pub(crate) fn run(options: Options, exe: &Path, db: &Path) -> Result<i32> {
    let mut cfg = launch(&options, db)?;
    let overrides = server_options(&options.args)?;
    let config = wake::Edit::read(&wake::home()?.join("config.toml"))?.unwrap_or_default();
    let mcp = mail_config(exe, db, &config)?;
    let mut conn = open(&cfg)?;
    let listener = TcpListener::bind((Ipv4Addr::LOCALHOST, 0))?;
    listener.set_nonblocking(true)?;
    let mut secret = [0; 32];
    getrandom::fill(&mut secret).map_err(|_| anyhow::anyhow!("Cannot generate CLI credential"))?;
    let token = URL_SAFE_NO_PAD.encode(secret);
    let mut terminal = codex_command(&cfg.binary);
    terminal
        .arg("--remote")
        .arg(format!("ws://{}", listener.local_addr()?))
        .arg("--remote-auth-token-env")
        .arg(TOKEN_ENV)
        .env(TOKEN_ENV, &token)
        .args(&options.args);
    let mut host = Process(terminal.spawn().context("Cannot start Codex CLI")?);
    let mut socket = match connect(&listener, &mut host, &token)? {
        Ok(socket) => socket,
        Err(code) => return Ok(code),
    };
    drop(listener);
    let mut cmd = codex_command(&cfg.binary);
    cmd.args(["app-server", "--listen", "stdio://"])
        .args(overrides);
    for item in mcp {
        cmd.arg("-c").arg(item);
    }
    cmd.args([
        "--enable",
        "multi_agent_v2",
        "--enable",
        "wake_on_agent_messages",
    ]);
    let mut server = Process(
        cmd.stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .spawn()
            .context("Cannot start Codex App Server")?,
    );
    let _sync = crate::daemon::start(db);
    let result = pump(&mut socket, &mut server, &mut host, &mut cfg, &mut conn);
    let _ = socket.close(None);
    drop(socket);
    drop(server);
    if let Some(code) = host.wait_for_exit(Duration::from_secs(2))? {
        if code == 0 {
            return Ok(0);
        }
        result?;
        return Ok(code);
    }
    result?;
    bail!("Codex disconnected before exiting")
}
