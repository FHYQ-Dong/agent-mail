mod autostart;
mod channel;
mod daemon;
mod device;
mod mail;
mod manager;
mod onboarding;
mod presence;
mod tui;
mod wake;
mod wake_bridge;

const USER_AGENT: &str = concat!("agent-mail/", env!("CARGO_PKG_VERSION"));
use anyhow::{Context, Result, bail, ensure};
use clap::{Parser, Subcommand};
use std::{
    env, fs,
    path::{Path, PathBuf},
};
use toml_edit::{Array, DocumentMut, Table, value};

#[derive(Parser)]
#[command(version, about = "Agent Mail · portable local messaging")]
struct Cli {
    #[arg(long, global = true)]
    data_dir: Option<PathBuf>,
    #[command(subcommand)]
    action: Action,
}
#[derive(Subcommand)]
enum Action {
    /// Start an interactive Codex CLI with native mail wake (also supports resume --last)
    Codex(wake_bridge::cli::Options),
    /// Run the Claude Code notification channel
    Channel(channel::Args),
    /// Run the stdio MCP server (Codex threadId or a fixed harness/session)
    Mcp {
        #[arg(long,value_parser=["agent","host","compat"])]
        role: Option<String>,
        #[arg(long, requires = "session")]
        harness: Option<String>,
        #[arg(long, requires = "harness")]
        session: Option<String>,
    },
    /// Preview detected clients, or configure them with --auto
    Setup {
        #[arg(value_parser=["codex","claude","dsh"])]
        host: Option<String>,
        /// Apply configuration to detected clients
        #[arg(long,conflicts_with_all=["host","dry_run"])]
        auto: bool,
        #[arg(long, conflicts_with = "apply")]
        dry_run: bool,
        #[arg(long)]
        apply: bool,
        #[command(flatten)]
        options: wake::Setup,
    },
    /// Launch Claude Code with an explicit local development Channel
    Launch {
        #[arg(value_parser=["claude"])]
        host: String,
        #[arg(trailing_var_arg = true, allow_hyphen_values = true)]
        args: Vec<String>,
    },
    /// Keep sync running independently of manually opened sessions
    Manager {
        #[command(subcommand)]
        command: manager::Action,
    },
    /// Show known mailboxes
    Sessions {
        #[arg(default_value = "")]
        query: String,
        /// Only show connected local and recently reported remote mailboxes
        #[arg(long)]
        online: bool,
        /// Only show local mailboxes with unfetched, unacknowledged mail
        #[arg(long)]
        waiting: bool,
    },
    /// Remove, list removed, or restore local mailboxes without erasing history
    Mailbox {
        #[command(subcommand)]
        command: mail::registration::Action,
    },
    /// Read local history without marking messages fetched
    Log {
        #[arg(long)]
        mailbox: String,
        #[arg(long)]
        follow: bool,
        #[arg(long,default_value_t=20,value_parser=clap::value_parser!(i64).range(1..=500))]
        limit: i64,
    },
    /// Show active storage path
    Status,
    /// Exchange encrypted messages. Watch via WebSocket with HTTP fallback
    Sync {
        #[arg(long,conflicts_with_all=["resume","watch"])]
        pause: bool,
        #[arg(long, conflicts_with = "watch")]
        resume: bool,
        #[arg(long)]
        watch: bool,
        /// Recheck quarantined packets against current local trust without contacting the relay
        #[arg(long, conflicts_with_all=["pause","resume","watch"])]
        retry_rejected: bool,
    },
    /// Device identity and tenant enrollment
    Device {
        #[command(subcommand)]
        command: device::Action,
    },
    /// Interactive terminal menu
    Tui {
        #[arg(long)]
        lang: Option<String>,
    },
    /// Manage automatic wake permissions for local sessions
    Wake {
        #[command(subcommand)]
        command: wake::Action,
    },
}

fn executable() -> Result<PathBuf> {
    let exe = env::current_exe()?;
    let current = exe
        .parent()
        .unwrap()
        .with_file_name("current")
        .join("agent-mail.exe");
    if current.canonicalize().ok() == Some(exe.canonicalize()?) {
        Ok(current)
    } else {
        Ok(exe)
    }
}

// Codex filters the environment of stdio servers. Forward names only and
// leave explicit per-server values (which can contain credentials) alone.
fn add_proxy_vars(entry: &mut dyn toml_edit::TableLike) -> Result<Array> {
    let mut added = Array::new();
    let names = ["HTTPS_PROXY", "HTTP_PROXY", "ALL_PROXY", "NO_PROXY"];
    for name in names.iter().map(|s| s.to_string()).chain(
        names
            .iter()
            .filter(|_| cfg!(unix))
            .map(|s| s.to_ascii_lowercase()),
    ) {
        if entry
            .get("env")
            .and_then(|v| v.as_table_like())
            .is_some_and(|env| env.iter().any(|(k, _)| k.eq_ignore_ascii_case(&name)))
        {
            continue;
        }
        if !entry.contains_key("env_vars") {
            entry.insert("env_vars", value(Array::new()));
        }
        let vars = entry
            .get_mut("env_vars")
            .and_then(|i| i.as_array_mut())
            .context("Expected session_mail.env_vars array")?;
        if !vars
            .iter()
            .filter_map(|v| v.as_str())
            .any(|k| k == name || (cfg!(windows) && k.eq_ignore_ascii_case(&name)))
        {
            vars.push(name.as_str());
            added.push(name.as_str());
        }
    }
    Ok(added)
}

const UNLOAD_KEY: &str = "thread_unload_delay_secs";
const MANAGED: &str = " # managed by agent-mail CLI wake";

fn cli_settings(doc: &mut DocumentMut, options: &wake::Setup) -> Result<()> {
    let key = wake_bridge::control::SETTING;
    let entry = doc["mcp_servers"]["session_mail"]
        .as_table_like_mut()
        .context("Invalid MCP entry")?;
    if options.cli_wake {
        ensure!(
            entry
                .get("enabled")
                .is_none_or(|x| x.as_bool() == Some(true)),
            "session_mail is disabled"
        );
        if !entry.contains_key("env") {
            entry.insert("env", toml_edit::Item::Table(Table::new()));
        }
        let vars = entry
            .get_mut("env")
            .and_then(|e| e.as_table_like_mut())
            .context("Invalid session_mail.env")?;
        let dir = wake::home()?;
        let home = dir.to_str().context("Invalid CODEX_HOME")?;
        if let Some(existing) = vars.get(key) {
            ensure!(
                existing.as_str() == Some(home),
                "CLI wake already uses a different CODEX_HOME"
            );
        } else {
            vars.insert(key, value(home));
        }
        println!(
            "Plain codex wake via session_mail MCP and {}",
            dir.join("app-server-control/app-server-control.sock")
                .display()
        );
        if options.unload_now {
            if let Some(old) = doc.get(UNLOAD_KEY) {
                ensure!(
                    old.as_integer() == Some(0),
                    "Existing thread_unload_delay_secs differs. Omit --unload-now to preserve it"
                );
            } else {
                let mut delay = toml_edit::Value::from(0);
                delay.decor_mut().set_suffix(MANAGED);
                doc[UNLOAD_KEY] = toml_edit::Item::Value(delay);
            }
            println!(
                "{UNLOAD_KEY} = 0 (release ALL MCPs of idle threads after the last subscriber leaves)"
            );
        } else {
            println!("Keep current Codex idle thread unload delay");
        }
    } else {
        if let Some(vars) = entry.get_mut("env").and_then(|e| e.as_table_like_mut()) {
            vars.remove(key);
            if vars.is_empty() {
                entry.remove("env");
            }
        }
        if doc
            .get(UNLOAD_KEY)
            .and_then(|i| i.as_value())
            .is_some_and(|v| {
                v.as_integer() == Some(0)
                    && v.decor().suffix().and_then(|s| s.as_str()) == Some(MANAGED)
            })
        {
            doc.remove(UNLOAD_KEY);
            println!("Restore default Codex thread unload delay");
        }
        println!("Disable plain codex wake. Keep MCP, feature flags and VS Code settings.");
    }
    Ok(())
}

fn setup(
    exe: &Path,
    custom: Option<&Path>,
    db: &Path,
    apply: bool,
    options: &wake::Setup,
) -> Result<()> {
    let path = wake::home()?.join("config.toml");
    let original = wake::Edit::read(&path)?;
    let mut doc = original
        .as_deref()
        .unwrap_or("")
        .trim_start_matches('\u{feff}')
        .parse::<DocumentMut>()?;
    if options.disable_cli_wake
        && doc
            .get("mcp_servers")
            .and_then(|s| s.get("session_mail"))
            .is_none()
    {
        println!("No session_mail MCP to disconnect.");
        return Ok(());
    }
    let mut args = Array::new();
    args.push("mcp");
    if let Some(d) = custom {
        args.push("--data-dir");
        args.push(d.to_str().context("Invalid path")?);
    }
    let mut entry = Table::new();
    entry["command"] = value(exe.to_str().context("Invalid executable path")?);
    entry["args"] = value(args);
    entry["startup_timeout_sec"] = value(30);
    if !doc.contains_key("mcp_servers") {
        doc["mcp_servers"] = toml_edit::Item::Table(Table::new());
    }
    let servers = doc["mcp_servers"]
        .as_table_mut()
        .context("Check existing mcp_servers manually")?;
    if servers.contains_key("session_mail") {
        let existing = &servers["session_mail"];
        let matches = existing.get("command").and_then(|s| s.as_str()) == exe.to_str()
            && existing
                .get("args")
                .and_then(|i| i.as_array())
                .is_some_and(|a| {
                    a.iter().map(|v| v.as_str()).eq(entry["args"]
                        .as_array()
                        .unwrap()
                        .iter()
                        .map(|v| v.as_str()))
                });
        ensure!(
            matches,
            "session_mail already configured for another command. No changes made"
        );
        let existing = servers["session_mail"]
            .as_table_like_mut()
            .context("Expected session_mail table")?;
        let added = if options.disable_cli_wake {
            Array::new()
        } else {
            add_proxy_vars(existing)?
        };
        if !options.wake && !options.cli_wake && !options.disable_cli_wake && added.is_empty() {
            println!("session_mail already configured. No changes made");
            return Ok(());
        }
        println!(
            "{}\nKeep existing session_mail settings. Add env_vars: {added}",
            path.display()
        );
    } else {
        add_proxy_vars(&mut entry)?;
        println!("{}\n[mcp_servers.session_mail]\n{entry}", path.display());
        servers["session_mail"] = toml_edit::Item::Table(entry);
    }
    let mut edits = Vec::new();
    if options.cli_wake || options.disable_cli_wake {
        cli_settings(&mut doc, options)?;
    }
    if options.wake || options.cli_wake {
        if !doc.contains_key("features") {
            doc["features"] = toml_edit::Item::Table(Table::new());
        }
        let features = doc["features"]
            .as_table_like_mut()
            .context("Expected features table")?;
        for name in ["multi_agent_v2", "wake_on_agent_messages"] {
            if let Some(old) = features.get_mut(name) {
                let decor = old.as_value().context("Expected boolean")?.decor().clone();
                ensure!(old.is_bool(), "Expected boolean");
                let mut enabled = toml_edit::Value::from(true);
                *enabled.decor_mut() = decor;
                *old = toml_edit::Item::Value(enabled);
            } else {
                features.insert(name, value(true));
            }
        }
        println!("[features]\nmulti_agent_v2 = true\nwake_on_agent_messages = true");
        if options.wake {
            edits = wake::plan(exe, db, options)?;
        }
    }
    if !apply {
        return Ok(());
    }
    edits.insert(0, wake::Edit::new(path, original, doc.to_string()));
    wake::apply(edits)?;
    println!("Reload Codex to activate session_mail.");
    if options.wake || options.cli_wake {
        println!(
            "Online sessions wake by default. Inspect: agent-mail wake default. Disable one: agent-mail wake deny title:NAME"
        );
    }
    Ok(())
}

fn main() -> Result<()> {
    #[cfg(unix)]
    // Before starting threads, restrict new database and credential files to the current user.
    unsafe {
        libc::umask(0o077);
    }
    if wake::is_launcher(&env::current_exe()?) {
        std::process::exit(wake_bridge::run()?);
    }
    let cli = Cli::parse();
    let exe = executable()?;
    let custom = cli
        .data_dir
        .or_else(|| env::var_os("AGENT_MAIL_DATA").map(PathBuf::from));
    let data = custom
        .clone()
        .unwrap_or_else(|| exe.parent().unwrap().join("data"));
    ensure!(data.is_absolute(), "Use an absolute data directory");
    let db = data.join("agent-mail.sqlite3");
    match cli.action {
        Action::Codex(options) => {
            let code = wake_bridge::cli::run(options, &exe, &db)?;
            std::process::exit(code);
        }
        Action::Setup {
            host,
            apply,
            auto,
            options,
            ..
        } => {
            if host.as_deref() == Some("codex") {
                setup(&exe, custom.as_deref(), &db, apply, &options)
            } else {
                ensure!(
                    !options.wake && !options.cli_wake && !options.disable_cli_wake,
                    "Use setup codex for Codex flags"
                );
                onboarding::configure(&exe, custom.as_deref(), &db, host.as_deref(), auto || apply)
            }
        }
        Action::Launch { args, .. } => onboarding::launch(&exe, &data, args),
        Action::Log {
            mailbox,
            follow,
            limit,
        } => mail::log(&db, &mailbox, follow, limit),
        Action::Sync { pause: true, .. } => device::pause(&db, true),
        Action::Sync { resume: true, .. } => device::pause(&db, false),
        Action::Device {
            command:
                command @ (device::Action::Status
                | device::Action::Discover
                | device::Action::Rename { .. }),
        } => device::run(&db, command),
        #[cfg(windows)]
        Action::Manager {
            command:
                manager::Action::PrepareLogin {
                    startup,
                    backup,
                    previous,
                    target,
                },
        } => autostart::prepare_login(startup, backup, previous, target, data),
        Action::Manager {
            command: manager::Action::Snapshot { file },
        } => manager::snapshot(&db, &file),
        Action::Status => {
            println!("Auto sync configured: {}", device::configured(&db));
            println!("Database {}\nExists {}", db.display(), db.is_file());
            Ok(())
        }
        action => {
            fs::create_dir_all(&data)?;
            let mut conn = mail::open(&db)?;
            match action {
                Action::Channel(args) => channel::serve(&db, &mut conn, args),
                Action::Mailbox { command } => mail::registration::manage(&db, &mut conn, command),
                Action::Mcp {
                    harness,
                    session,
                    role,
                } => {
                    let binding = if let (Some(h), Some(s)) = (harness, session) {
                        Some(mail::fixed_thread(&h, &s)?)
                    } else {
                        None
                    };
                    let _sync = daemon::start(&db);
                    let _cli_wake = if binding.is_none() {
                        wake_bridge::control::start(&db)
                    } else {
                        None
                    };
                    let default = if binding.is_some() { "agent" } else { "compat" };
                    mail::serve(&mut conn, binding, role.as_deref().unwrap_or(default))
                }
                Action::Manager { command } => manager::manage(&db, &conn, command),
                Action::Sessions {
                    query,
                    online,
                    waiting,
                } => {
                    let mut result = mail::local_summary(&conn, &query)?;
                    result["sessions"].as_array_mut().unwrap().retain(|m| {
                        (!online || crate::presence::online(m["presence"].as_str().unwrap_or("")))
                            && (!waiting || m["unread"].as_u64().unwrap_or(0) > 0)
                    });
                    println!("{}", serde_json::to_string_pretty(&result)?);
                    Ok(())
                }
                Action::Sync {
                    watch,
                    retry_rejected,
                    ..
                } => device::run(
                    &db,
                    device::Action::Sync {
                        watch,
                        retry_rejected,
                    },
                ),
                Action::Device { command } => device::run(&db, command),
                Action::Tui { lang } => {
                    let _sync = daemon::start(&db);
                    tui::run(&db, lang.as_deref())
                }
                Action::Wake { command } => wake::manage(&db, &mut conn, command),
                _ => bail!("Unknown action"),
            }
        }
    }
}
