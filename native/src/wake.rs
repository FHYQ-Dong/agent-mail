//! Explicit Codex thread grants and launch configuration. No network listener.
use anyhow::{Context, Result, bail, ensure};
use clap::{Args, Subcommand};
use jsonc_parser::{ParseOptions, cst::CstRootNode};
use rusqlite::{Connection, TransactionBehavior};
use serde_json::{Value, json};
use std::{
    collections::BTreeSet,
    env, fs,
    io::Write,
    path::{Path, PathBuf},
};
use uuid::Uuid;

const SETTING: &str = "chatgpt.cliExecutable";
const LAUNCHER: &str = "agent-mail-launcher.json";
#[derive(Args)]
pub struct Setup {
    /// Enable agent messages and wire the VS Code stdio launcher (still requires per-session allow)
    #[arg(long)]
    pub wake: bool,
    /// Absolute path of the downstream Codex executable or proxy
    #[arg(long, requires = "wake")]
    binary: Option<PathBuf>,
    /// VS Code user settings.json (JSONC)
    #[arg(long, requires = "wake")]
    settings: Option<PathBuf>,
    /// Maximum injection attempts per App Server process
    #[arg(long,requires="wake",value_parser=clap::value_parser!(u8).range(0..=10))]
    budget: Option<u8>,
    /// Maximum injection attempts in a rolling hour across this database
    #[arg(long, requires = "wake")]
    hourly: Option<u32>,
}

#[derive(Subcommand)]
pub enum Action {
    /// List eligible local Codex mailboxes and the current wake permission
    List,
    /// Allow a mailbox UUID or exact title:NAME
    Allow { target: String },
    /// Deny a mailbox UUID or exact title:NAME
    Deny { target: String },
}
pub fn home() -> Result<PathBuf> {
    let dir = env::var_os("CODEX_HOME")
        .map(PathBuf::from)
        .or_else(|| {
            env::var_os(if cfg!(windows) { "USERPROFILE" } else { "HOME" })
                .map(|p| PathBuf::from(p).join(".codex"))
        })
        .context("Missing CODEX_HOME")?;
    ensure!(dir.is_absolute(), "CODEX_HOME must be absolute");
    Ok(dir)
}
fn settings_file() -> Result<PathBuf> {
    let root = if cfg!(windows) {
        PathBuf::from(env::var_os("APPDATA").context("Specify --settings")?)
    } else if cfg!(target_os = "macos") {
        PathBuf::from(env::var_os("HOME").context("Specify --settings")?)
            .join("Library/Application Support")
    } else {
        env::var_os("XDG_CONFIG_HOME")
            .map(PathBuf::from)
            .or_else(|| env::var_os("HOME").map(|h| PathBuf::from(h).join(".config")))
            .context("Specify --settings")?
    };
    Ok(root.join("Code/User/settings.json"))
}
fn alias_name() -> &'static str {
    if cfg!(windows) {
        "agent-mail-codex.exe"
    } else {
        "agent-mail-codex"
    }
}
pub fn is_launcher(exe: &Path) -> bool {
    exe.file_name()
        .is_some_and(|n| n.eq_ignore_ascii_case(alias_name()))
}
pub fn validate_binary(binary: &Path) -> Result<()> {
    ensure!(
        binary.is_absolute()
            && binary.is_file()
            && !is_launcher(binary)
            && !is_launcher(&binary.canonicalize()?)
            && binary.canonicalize()? != env::current_exe()?.canonicalize()?,
        "Expected absolute path to original Codex or proxy, never Agent Mail"
    );
    Ok(())
}
fn stock_codex() -> Result<PathBuf> {
    let paths = env::var_os("PATH").context("Specify --binary")?;
    env::split_paths(&paths)
        .filter(|d| d.is_absolute())
        .map(|d| d.join(if cfg!(windows) { "codex.exe" } else { "codex" }))
        .find(|x| x.is_file())
        .context("No Codex in PATH. Specify --binary")
}
fn acl(db: &Path) -> PathBuf {
    let mut file = db.as_os_str().to_owned();
    file.push(".wake.json");
    file.into()
}
pub fn valid_uuid(s: &str) -> bool {
    Uuid::parse_str(s).is_ok_and(|u| u.to_string() == s)
}
pub fn grants(path: &Path) -> Result<BTreeSet<String>> {
    if !path.try_exists()? {
        return Ok(BTreeSet::new());
    }
    let ids: BTreeSet<String> =
        serde_json::from_str(fs::read_to_string(path)?.trim_start_matches('\u{feff}'))?;
    ensure!(ids.iter().all(|s| valid_uuid(s)), "Invalid grant file");
    Ok(ids)
}
pub fn manage(db: &Path, conn: &mut Connection, action: Action) -> Result<()> {
    let tx = conn.transaction_with_behavior(TransactionBehavior::Immediate)?;
    let path = acl(db);
    let mut allowed = grants(&path)?;
    let mut out = Vec::new();
    let mut selected = None;
    {
        let mut stmt =
            tx.prepare("SELECT id,thread,title,project FROM sessions ORDER BY title,id")?;
        let mut rows = stmt.query([])?;
        while let Some(row) = rows.next()? {
            let thread: String = row.get(1)?;
            if !valid_uuid(&thread) {
                continue;
            }
            let mailbox: String = row.get(0)?;
            let title: String = row.get(2)?;
            if let Action::Allow { target } | Action::Deny { target } = &action {
                if target
                    .strip_prefix("title:")
                    .map_or(target != &mailbox, |t| t != title)
                {
                    continue;
                }
                ensure!(
                    selected.is_none(),
                    "Ambiguous title. Use a mailbox UUID from wake list"
                );
                selected = Some(thread.clone());
            }
            out.push(json!({"mailbox":mailbox,"title":title,"project":row.get::<_,String>(3)?,"enabled":allowed.contains(&thread)}));
        }
    }
    if !matches!(action, Action::List) {
        let target = selected.context("Missing local Codex mailbox. Register it first")?;
        let enabled = matches!(action, Action::Allow { .. });
        if enabled {
            allowed.insert(target);
        } else {
            allowed.remove(&target);
        }
        out[0]["enabled"] = Value::Bool(enabled);
        let mut file = tempfile::NamedTempFile::new_in(path.parent().unwrap())?;
        serde_json::to_writer(&mut file, &allowed)?;
        file.as_file().sync_all()?;
        file.persist(&path)?;
    }
    tx.commit()?;
    println!("{}", serde_json::to_string(&out)?);
    Ok(())
}

pub struct Edit {
    path: PathBuf,
    old: Option<String>,
    new: String,
}
impl Edit {
    pub fn read(path: &Path) -> Result<Option<String>> {
        ensure!(
            path.is_absolute() && !path.is_symlink(),
            "Expected an absolute, non-symlink file path"
        );
        if path.try_exists()? {
            Ok(Some(fs::read_to_string(path)?))
        } else {
            Ok(None)
        }
    }
    pub fn new(path: PathBuf, old: Option<String>, new: String) -> Self {
        Self { path, old, new }
    }
    fn save(&self) -> Result<()> {
        let dir = self.path.parent().context("Expected a file")?;
        fs::create_dir_all(dir)?;
        let mut file = tempfile::NamedTempFile::new_in(dir)?;
        file.write_all(self.new.as_bytes())?;
        file.as_file().sync_all()?;
        ensure!(
            Self::read(&self.path)? == self.old,
            "Configuration changed during setup"
        );
        if let Some(old) = &self.old {
            let mut backup = tempfile::Builder::new()
                .prefix("agent-mail-")
                .suffix(".bak")
                .tempfile_in(dir)?;
            backup.write_all(old.as_bytes())?;
            backup.as_file().sync_all()?;
            let (_, name) = backup.keep()?;
            println!("Backup {} -> {}", self.path.display(), name.display());
            file.persist(&self.path)?;
        } else {
            file.persist_noclobber(&self.path)?;
        }
        Ok(())
    }
    fn rollback(&self) -> Result<()> {
        ensure!(
            Self::read(&self.path)?.as_ref() == Some(&self.new),
            "File changed after setup"
        );
        if let Some(old) = &self.old {
            let mut tmp = tempfile::NamedTempFile::new_in(self.path.parent().unwrap())?;
            tmp.write_all(old.as_bytes())?;
            tmp.persist(&self.path)?;
        } else {
            fs::remove_file(&self.path)?;
        }
        Ok(())
    }
}
pub fn apply(edits: Vec<Edit>) -> Result<()> {
    let mut done: Vec<Edit> = Vec::new();
    for edit in edits {
        if edit.old.as_ref() == Some(&edit.new) {
            continue;
        }
        if let Err(e) = edit.save() {
            for previous in done.iter().rev() {
                if previous.rollback().is_err() {
                    eprintln!("Review backup for {}", previous.path.display())
                }
            }
            return Err(e);
        }
        done.push(edit);
    }
    Ok(())
}

pub fn plan(exe: &Path, db: &Path, args: &Setup) -> Result<Vec<Edit>> {
    let launch = home()?.join(LAUNCHER);
    let settings = match &args.settings {
        Some(p) => p.clone(),
        None => settings_file()?,
    };
    ensure!(
        settings != launch && settings != home()?.join("config.toml") && settings != db,
        "Choose a separate VS Code settings.json"
    );
    let old = Edit::read(&settings)?;
    let root = CstRootNode::parse(
        old.as_deref()
            .unwrap_or("{}")
            .trim_start_matches('\u{feff}'),
        &ParseOptions::default(),
    )?;
    let object = root
        .object_value_or_create()
        .context("Expected settings object")?;
    let existing = object.get(SETTING);
    let prior = existing
        .as_ref()
        .and_then(|p| p.value())
        .map(|v| serde_json::from_str::<Option<String>>(&v.to_string()))
        .transpose()?
        .flatten()
        .filter(|s| !s.is_empty())
        .map(PathBuf::from);
    let alias = exe.with_file_name(alias_name());
    let old_launch = Edit::read(&launch)?;
    let existing_cfg: Option<Value> = old_launch
        .as_deref()
        .map(|s| serde_json::from_str(s.trim_start_matches('\u{feff}')))
        .transpose()?;
    let downstream = if let Some(p) = &args.binary {
        p.clone()
    } else if let Some(p) = prior.as_ref().filter(|p| !is_launcher(p)) {
        p.clone()
    } else if let Some(p) = existing_cfg.as_ref().and_then(|v| v["BIN"].as_str()) {
        PathBuf::from(p)
    } else if prior.is_some() {
        bail!("Missing launcher configuration. Specify --binary")
    } else {
        stock_codex()?
    };
    validate_binary(&downstream)?;
    ensure!(
        alias.is_file(),
        "Expected {} next to agent-mail. Install both package files",
        alias.display()
    );
    let cfg = json!({"DB":db,"BIN":downstream,"ALLOW":acl(db),"BUDGET":args.budget.unwrap_or(2).to_string(),"HOURLY_BUDGET":args.hourly.unwrap_or(3).to_string()});
    if let Some(ref current) = existing_cfg {
        ensure!(
            current == &cfg,
            "Existing launcher configuration differs. Back it up and reconcile {} manually",
            launch.display()
        );
    }
    let alias_str = alias.to_str().context("Invalid path")?;
    if let Some(property) = existing {
        property.set_value(jsonc_parser::json!(alias_str));
    } else {
        object.append(SETTING, jsonc_parser::json!(alias_str));
    }
    println!(
        "{}\n{}\n{} -> {}",
        launch.display(),
        serde_json::to_string_pretty(&cfg)?,
        settings.display(),
        alias.display()
    );
    let mut edits = Vec::new();
    if old_launch.is_none() {
        edits.push(Edit::new(launch, None, serde_json::to_string_pretty(&cfg)?));
    }
    edits.push(Edit::new(settings, old, root.to_string()));
    Ok(edits)
}

pub struct Launch {
    pub binary: PathBuf,
    pub db: PathBuf,
    pub acl: PathBuf,
    pub budget: u8,
    pub hourly: u32,
}
pub fn launcher() -> Result<Launch> {
    let names = ["BIN", "DB", "ALLOW", "BUDGET", "HOURLY_BUDGET"];
    let mut cfg = json!({});
    for key in names {
        if let Ok(val) = env::var(format!("AGENT_MAIL_CODEX_{key}")) {
            cfg[key] = json!(val)
        }
    }
    if cfg == json!({}) {
        let file = home()?.join(LAUNCHER);
        cfg = serde_json::from_str(fs::read_to_string(file)?.trim_start_matches('\u{feff}'))?;
    }
    let binary = PathBuf::from(cfg["BIN"].as_str().context("Missing downstream binary")?);
    validate_binary(&binary)?;
    let db = PathBuf::from(cfg["DB"].as_str().unwrap_or(""));
    let acl = PathBuf::from(cfg["ALLOW"].as_str().unwrap_or(""));
    let budget = cfg["BUDGET"].as_str().unwrap_or("1").parse().unwrap_or(0);
    let hourly = cfg["HOURLY_BUDGET"]
        .as_str()
        .unwrap_or("3")
        .parse()
        .unwrap_or(0);
    Ok(Launch {
        binary,
        db,
        acl,
        budget,
        hourly,
    })
}
