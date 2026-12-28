//! Local session wake policy and launch configuration. No network listener.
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

pub(crate) const SETTING: &str = "chatgpt.cliExecutable";
pub(crate) const LAUNCHER: &str = "agent-mail-launcher.json";
#[derive(Args, Default)]
#[group(id = "WakeSetup")]
pub struct Setup {
    /// Enable native wake for plain codex via its local App Server, without changing VS Code
    #[arg(long, conflicts_with = "disable_cli_wake")]
    pub cli_wake: bool,
    /// Release all MCP connections once an idle thread loses its last subscriber
    #[arg(long, requires = "cli_wake")]
    pub unload_now: bool,
    /// Disable plain codex wake and revert an Agent Mail managed unload delay
    #[arg(long, conflicts_with = "wake")]
    pub disable_cli_wake: bool,
    /// Enable agent messages and wire the VS Code stdio launcher
    #[arg(long)]
    pub wake: bool,
    /// Absolute path of the downstream Codex executable or proxy
    #[arg(long, requires = "wake")]
    binary: Option<PathBuf>,
    /// VS Code user settings.json (JSONC)
    #[arg(long, requires = "wake")]
    settings: Option<PathBuf>,
    /// Maximum injection attempts per session per rolling hour
    #[arg(long,requires="wake",value_parser=clap::value_parser!(u8).range(0..=10))]
    budget: Option<u8>,
    /// Maximum injection attempts in a rolling hour across this database
    #[arg(long, requires = "wake")]
    hourly: Option<u32>,
}

#[derive(Subcommand)]
pub enum Action {
    /// Inspect or set both rolling hourly limits for this mailbox database
    Limits {
        #[arg(long,requires="global",value_parser=clap::value_parser!(u8).range(0..=10))]
        session: Option<u8>,
        #[arg(long, requires = "session")]
        global: Option<u32>,
    },
    /// Show or change the policy. Online by default, manual for explicit allows, off pauses all.
    Default {
        #[arg(value_parser=["online","manual","off"])]
        mode: Option<String>,
    },
    /// Clear a local override
    Inherit { target: String },
    /// List eligible local mailboxes and the current wake permission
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
pub(crate) fn settings_file() -> Result<PathBuf> {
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
pub(crate) fn alias_name() -> &'static str {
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
pub(crate) fn stock_codex() -> Result<PathBuf> {
    let paths = env::var_os("PATH").context("Specify --binary")?;
    env::split_paths(&paths)
        .filter(|d| d.is_absolute())
        .map(|d| d.join(if cfg!(windows) { "codex.exe" } else { "codex" }))
        .find(|x| x.is_file())
        .context("No Codex in PATH. Specify --binary")
}
pub(crate) fn acl(db: &Path) -> PathBuf {
    let mut file = db.as_os_str().to_owned();
    file.push(".wake.json");
    file.into()
}
pub fn valid_uuid(s: &str) -> bool {
    Uuid::parse_str(s).is_ok_and(|u| u.to_string() == s)
}
pub fn supported(id: &str) -> bool {
    valid_uuid(id)
        || ["claude-code:", "deepseek:"].iter().any(|p| {
            id.strip_prefix(p).is_some_and(|v| {
                !v.trim().is_empty() && v.chars().count() <= 512 && !v.chars().any(char::is_control)
            })
        })
}
pub struct Policy {
    pub mode: String,
    pub overrides: std::collections::BTreeMap<String, bool>,
}
impl Policy {
    pub fn contains(&self, id: &str) -> bool {
        supported(id)
            && self.mode != "off"
            && self
                .overrides
                .get(id)
                .copied()
                .unwrap_or(self.mode == "online")
    }
    pub fn save(&self, path: &Path) -> Result<()> {
        let mut file =
            tempfile::NamedTempFile::new_in(path.parent().context("Missing grant directory")?)?;
        serde_json::to_writer(
            &mut file,
            &json!({"mode": self.mode, "overrides":self.overrides}),
        )?;
        file.as_file().sync_all()?;
        file.persist(path)?;
        Ok(())
    }
}
pub fn grants(path: &Path) -> Result<Policy> {
    let mut policy = Policy {
        mode: "online".into(),
        overrides: Default::default(),
    };
    if !path.try_exists()? {
        return Ok(policy);
    }
    let v: Value = serde_json::from_str(fs::read_to_string(path)?.trim_start_matches('\u{feff}'))?;
    if v.is_array() {
        let ids: BTreeSet<String> = serde_json::from_value(v)?;
        ensure!(ids.iter().all(|id| valid_uuid(id)), "Invalid grant file");
        policy.overrides = ids.into_iter().map(|id| (id, true)).collect();
    } else {
        policy.mode = serde_json::from_value(v["mode"].clone())?;
        policy.overrides = serde_json::from_value(v["overrides"].clone())?;
        ensure!(
            matches!(policy.mode.as_str(), "online" | "manual" | "off")
                && policy.overrides.keys().all(|id| supported(id)),
            "Invalid wake policy"
        );
    }
    Ok(policy)
}
pub fn manage(db: &Path, conn: &mut Connection, action: Action) -> Result<()> {
    let tx = conn.transaction_with_behavior(TransactionBehavior::Immediate)?;
    use crate::wake_bridge::quota;
    if let Action::Limits { session, global } = action {
        if let (Some(s), Some(g)) = (session, global) {
            tx.execute(
                "INSERT OR REPLACE INTO wake_limits VALUES(1,?,?)",
                rusqlite::params![s, g],
            )?;
        }
        let (s, g) = quota::configured(&tx, db)?;
        tx.commit()?;
        println!("{}", json!({"session":s,"global":g,"window_seconds":3600}));
        return Ok(());
    }
    let limits = quota::configured(&tx, db).ok();
    let hosts = crate::presence::Snapshot::wake_hosts(&tx);
    let path = acl(db);
    let mut allowed = grants(&path)?;
    if let Action::Default { mode } = action {
        if let Some(mode) = mode {
            allowed.mode = mode;
            allowed.save(&path)?;
        }
        tx.commit()?;
        println!(
            "{}",
            json!({"mode":allowed.mode,"overrides":allowed.overrides.len()})
        );
        return Ok(());
    }
    let mut out = Vec::new();
    let mut selected = None;
    {
        let mut stmt =
            tx.prepare("SELECT id,thread,title,project FROM active_sessions ORDER BY title,id")?;
        let mut rows = stmt.query([])?;
        while let Some(row) = rows.next()? {
            let thread: String = row.get(1)?;
            if !supported(&thread) {
                continue;
            }
            let mailbox: String = row.get(0)?;
            let title: String = row.get(2)?;
            if let Action::Allow { target } | Action::Deny { target } | Action::Inherit { target } =
                &action
            {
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
            let mut item = json!({"mailbox":mailbox,"title":title,"project":row.get::<_,String>(3)?,"enabled":allowed.contains(&thread),"override":allowed.overrides.get(&thread),"mode":allowed.mode});
            if matches!(action, Action::List) && valid_uuid(&thread) {
                item["wake_host"] = json!(match hosts.state(&thread) {
                    "wake-idle" => "idle",
                    "wake-busy" => "busy",
                    _ => "unobserved",
                });
                item["quota"]=limits.and_then(|l| {
                    let q=quota::inspect(&tx,&thread,l).ok()?;
                    Some(json!({"session_used":q.session,"session_limit":l.0,"global_used":q.global,"global_limit":l.1,"reason":q.reason,"retry_after_seconds":q.seconds}))
                }).unwrap_or(Value::Null);
            }
            out.push(item);
        }
    }
    if !matches!(action, Action::List) {
        let target = selected.context("Missing local mailbox. Register it first")?;
        if matches!(action, Action::Inherit { .. }) {
            allowed.overrides.remove(&target);
        } else {
            allowed
                .overrides
                .insert(target.clone(), matches!(action, Action::Allow { .. }));
        }
        out[0]["enabled"] = json!(allowed.contains(&target));
        out[0]["override"] = json!(allowed.overrides.get(&target));
        allowed.save(&path)?;
    }
    tx.commit()?;
    println!("{}", serde_json::to_string(&out)?);
    Ok(())
}

#[cfg(test)]
pub(crate) fn save_grants(path: &Path, allowed: &BTreeSet<String>) -> Result<()> {
    let mut file =
        tempfile::NamedTempFile::new_in(path.parent().context("Missing grant directory")?)?;
    serde_json::to_writer(&mut file, allowed)?;
    file.as_file().sync_all()?;
    file.persist(path)?;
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

// 0.3.0 sometimes emitted the Windows launcher path with bare backslashes.
// Only repair the known, unambiguous literal for this exact launcher. Parsing
// the result below must still succeed before setup can write anything.
fn repair_legacy_path(text: &str, path: &str) -> Option<String> {
    if !path.contains('\\') || path.contains(['"', '\r', '\n']) {
        return None;
    }
    let token = format!("\"{path}\"");
    let mut occurrences = text.match_indices(&token);
    let (offset, _) = occurrences.next()?;
    if occurrences.next().is_some() {
        return None;
    }
    let before = text[..offset].rsplit(['\n', '{', ',']).next()?.trim();
    if before.strip_suffix(':')?.trim() != format!("\"{SETTING}\"") {
        return None;
    }
    Some(text.replacen(&token, &serde_json::to_string(path).ok()?, 1))
}

fn set_launcher_path(root: &CstRootNode, path: &str) -> Result<String> {
    let object = root
        .object_value_or_create()
        .context("Expected settings object")?;
    // jsonc-parser 0.26's string constructor only escapes quotes. Use the
    // JSON encoder for the complete literal, including Windows separators.
    if let Some(property) = object.get(SETTING) {
        property.set_value(jsonc_parser::json!(""));
    } else {
        object.append(SETTING, jsonc_parser::json!(""));
    }
    object
        .get(SETTING)
        .and_then(|p| p.value())
        .and_then(|v| v.as_string_lit())
        .context("Missing launcher setting")?
        .set_raw_value(serde_json::to_string(path)?);
    let text = root.to_string();
    let parsed = CstRootNode::parse(&text, &ParseOptions::default())?;
    let literal = parsed
        .object_value_or_create()
        .and_then(|o| o.get(SETTING))
        .and_then(|p| p.value())
        .context("Missing launcher setting after encoding")?;
    ensure!(
        serde_json::from_str::<String>(&literal.to_string())? == path,
        "Launcher path changed while encoding settings"
    );
    Ok(text)
}

#[cfg(test)]
#[test]
fn windows_launcher_path_round_trips_in_jsonc() {
    let path = r"C:\Users\测试 user\scoop\apps\agent-mail\current\agent-mail-codex.exe";
    let broken = format!("{{ \"chatgpt.cliExecutable\": \"{path}\" }}");
    let repaired = repair_legacy_path(&broken, path).unwrap();
    assert_eq!(
        serde_json::from_str::<Value>(&repaired).unwrap()[SETTING],
        path
    );
    assert!(repair_legacy_path(&repaired, path).is_none());
    assert!(repair_legacy_path(&broken.replace(SETTING, "unrelated"), path).is_none());
    assert!(repair_legacy_path(&broken.repeat(2), path).is_none());
    for doc in [
        "{ /* keep */ }",
        "{ /* keep */ \"chatgpt.cliExecutable\": null, }",
    ] {
        let parsed = CstRootNode::parse(doc, &ParseOptions::default()).unwrap();
        let changed = set_launcher_path(&parsed, path).unwrap();
        assert!(changed.contains("/* keep */"));
        assert!(changed.contains(&serde_json::to_string(path).unwrap()));
        let again = CstRootNode::parse(&changed, &ParseOptions::default()).unwrap();
        assert_eq!(set_launcher_path(&again, path).unwrap(), changed);
    }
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
    let alias = exe.with_file_name(alias_name());
    let alias_str = alias.to_str().context("Invalid path")?;
    let repaired = old
        .as_deref()
        .and_then(|text| repair_legacy_path(text, alias_str));
    if repaired.is_some() {
        println!(
            "Repair unescaped Windows launcher path in {}",
            settings.display()
        );
    }
    let root = CstRootNode::parse(
        repaired
            .as_deref()
            .or(old.as_deref())
            .unwrap_or("{}")
            .trim_start_matches('\u{feff}'),
        &ParseOptions::default(),
    )
    .with_context(|| format!("Cannot parse VS Code settings {}", settings.display()))?;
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
    let defaults = crate::wake_bridge::quota::DEFAULT;
    let limit = |name: &str, explicit: Option<String>, default: String| {
        explicit
            .or_else(|| existing_cfg.as_ref()?.get(name)?.as_str().map(String::from))
            .unwrap_or(default)
    };
    let cfg = json!({"DB":db,"BIN":downstream,"ALLOW":acl(db),"BUDGET":limit("BUDGET",args.budget.map(|n|n.to_string()),defaults.0.to_string()),"HOURLY_BUDGET":limit("HOURLY_BUDGET",args.hourly.map(|n|n.to_string()),defaults.1.to_string())});
    if let Some(ref current) = existing_cfg {
        ensure!(
            current == &cfg,
            "Existing launcher configuration differs. Back it up and reconcile {} manually",
            launch.display()
        );
    }
    let updated = if prior.as_deref() == Some(alias.as_path()) {
        repaired
            .or_else(|| old.clone())
            .context("Missing VS Code settings")?
    } else {
        let text = set_launcher_path(&root, alias_str)?;
        if old.as_deref().is_some_and(|s| s.starts_with('\u{feff}')) {
            format!("\u{feff}{text}")
        } else {
            text
        }
    };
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
    edits.push(Edit::new(settings, old, updated));
    Ok(edits)
}

pub struct Launch {
    pub binary: PathBuf,
    pub db: PathBuf,
    pub acl: PathBuf,
    pub cap: Option<(u8, u32)>,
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
    let from_env = cfg != json!({});
    if !from_env {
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
        cap: from_env.then_some((budget, hourly)),
        binary,
        db,
        acl,
        budget,
        hourly,
    })
}
