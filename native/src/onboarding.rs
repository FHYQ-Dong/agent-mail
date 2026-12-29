//! Client discovery and opt-in setup. Never start a model during detection.
use crate::wake::{self, Edit};
use anyhow::{Context, Result, bail, ensure};
use serde_json::{Value, json};
use std::{
    env,
    path::{Path, PathBuf},
    process::Command,
};

fn home() -> Result<PathBuf> {
    let dir = PathBuf::from(
        env::var_os(if cfg!(windows) { "USERPROFILE" } else { "HOME" })
            .context("Missing user home")?,
    );
    ensure!(dir.is_absolute(), "Expected absolute user home");
    Ok(dir)
}
fn program(name: &str) -> Option<PathBuf> {
    let path = env::var_os("PATH")?;
    env::split_paths(&path)
        .filter(|d| d.is_absolute())
        .flat_map(|d| {
            let extensions: &[&str] = if cfg!(windows) {
                &[".exe", ".cmd"]
            } else {
                &[""]
            };
            extensions
                .iter()
                .map(move |ext| d.join(format!("{name}{ext}")))
        })
        .find(|p| p.is_file())
}

fn claude(exe: &Path, data: &Path, apply: bool) -> Result<()> {
    let bin = program("claude").context("Claude Code not found in PATH")?;
    let root = env::var_os("CLAUDE_CONFIG_DIR")
        .map(PathBuf::from)
        .unwrap_or(home()?);
    ensure!(root.is_absolute(), "Expected absolute CLAUDE_CONFIG_DIR");
    let file = root.join(".claude.json");
    let args = [
        "--data-dir",
        data.to_str().context("Invalid path")?,
        "channel",
        "--max-notifications",
        "0",
    ];
    if let Some(old) = Edit::read(&file)? {
        let cfg: Value = serde_json::from_str(old.trim_start_matches('\u{feff}'))?;
        if let Some(mail) = cfg["mcpServers"].get("mail") {
            ensure!(
                mail["command"] == json!(exe) && mail["args"] == json!(args),
                "Existing Claude mail configuration differs. Kept unchanged"
            );
            println!("Claude Code: mail already registered");
            return Ok(());
        }
    }
    println!(
        "Claude Code: register user MCP mail, tools only. For active Channel: agent-mail launch claude"
    );
    if apply {
        let result = Command::new(bin)
            .args(["mcp", "add", "--scope", "user", "mail", "--"])
            .arg(exe)
            .args(args)
            .output()?;
        ensure!(
            result.status.success(),
            "Claude Code refused registration. Check claude mcp get mail"
        );
    }
    Ok(())
}

pub fn launch(exe: &Path, data: &Path, args: Vec<String>) -> Result<()> {
    let bin = program("claude").context("Claude Code not found")?;
    let cfg = json!({"mcpServers":{"mail":{"command":exe,"args":["--data-dir",data,"channel"]}}});
    eprintln!(
        "Starting Claude Code with only Agent Mail MCP. Review the development Channel prompt."
    );
    let status = Command::new(bin)
        .args(["--strict-mcp-config", "--mcp-config"])
        .arg(cfg.to_string())
        .args(["--dangerously-load-development-channels", "server:mail"])
        .args(args)
        .status()?;
    std::process::exit(status.code().unwrap_or(1))
}

fn merge_patch(old: &str, plugin: &Path, exe: &Path, db: &Path) -> Result<String> {
    let text = old.trim_start_matches('\u{feff}');
    let val: serde_yaml_ng::Value = serde_yaml_ng::from_str(text)?;
    let empty = text
        .lines()
        .all(|l| l.trim().is_empty() || l.trim_start().starts_with('#'));
    ensure!(empty || val.is_sequence(), "Expected a DSH patch sequence");
    let entry = json!({"id":"agent-mail","name":plugin,"config":{"binary":exe,"database":db,"autoBind":true,"maxWakes":8}});
    let block = json!({"insert":[entry]});
    let yaml = serde_yaml_ng::to_value(&block)?;
    if let Some(seq) = val.as_sequence() {
        if seq.contains(&yaml) {
            return Ok(old.to_owned());
        }
        ensure!(
            !serde_yaml_ng::to_string(&val)?.contains("agent-mail"),
            "Existing Agent Mail configuration differs. Kept unchanged"
        );
    }
    let mut out = old.to_string();
    if val.as_sequence().is_some_and(|seq| seq.is_empty()) {
        // Replace only the empty sequence token. Keep comments and line endings.
        let mut offset = old.len() - text.len();
        for line in text.split_inclusive('\n') {
            if line.trim().is_empty() || line.trim_start().starts_with('#') {
                offset += line.len();
                continue;
            }
            ensure!(
                line.trim_start().starts_with("[]"),
                "Unsupported empty YAML sequence"
            );
            offset += line.len() - line.trim_start().len();
            break;
        }
        out.replace_range(offset..offset + 2, "");
    }
    if !out.is_empty() && !out.ends_with('\n') {
        out.push('\n')
    }
    out.push_str("- insert:\n    - id: agent-mail\n      name: ");
    out.push_str(&format!("{}\n      config:\n        binary: {}\n        database: {}\n        autoBind: true\n        maxWakes: 8\n",json!(plugin),json!(exe),json!(db)));
    let mut expected = val.as_sequence().cloned().unwrap_or_default();
    expected.push(yaml);
    ensure!(
        serde_yaml_ng::from_str::<Vec<serde_yaml_ng::Value>>(&out)? == expected,
        "Cannot safely append to this Profile"
    );
    Ok(out)
}
fn dsh(root: &Path, exe: &Path, db: &Path, apply: bool) -> Result<()> {
    ensure!(root.is_absolute(), "Use absolute DSH_HOME");
    let plugin = exe.parent().unwrap().join("deepseek/index.mjs");
    ensure!(plugin.is_file(), "Missing packaged deepseek/index.mjs");
    let mut edits = vec![];
    for profile in ["desktop", "web", "tui"] {
        let dir = root.join("profiles").join(profile);
        // DSH owns package.json and its application bundles. Only seed the user
        // patch so its first launch can still initialize the shipped template.
        let path = dir.join("cordis.patch.yml");
        let old = Edit::read(&path)?;
        let new = merge_patch(old.as_deref().unwrap_or_default(), &plugin, exe, db)
            .with_context(|| format!("Check {}", path.display()))?;
        println!(
            "DSH {profile}: {} {}",
            if !dir.join("package.json").is_file() {
                if profile == "tui" {
                    "patch only (requires a TUI profile)"
                } else {
                    "first-launch patch"
                }
            } else if old.as_ref() == Some(&new) {
                "configured"
            } else {
                "autoBind"
            },
            path.display()
        );
        edits.push(Edit::new(path, old, new));
    }
    if apply {
        wake::apply(edits)?;
    }
    Ok(())
}

pub fn configure(
    exe: &Path,
    custom: Option<&Path>,
    db: &Path,
    host: Option<&str>,
    apply: bool,
) -> Result<()> {
    let home = home()?;
    let dsh_root = env::var_os("DSH_HOME")
        .map(PathBuf::from)
        .unwrap_or_else(|| home.join(".dsh"));
    let mut failures = vec![];
    let mut found = 0;
    let mut run = |name: &str, result: Result<()>| {
        found += 1;
        if let Err(e) = result {
            failures.push(format!("{name}: {e:#}"))
        }
    };
    if host.is_none() {
        let cli = wake::stock_codex().is_ok();
        let ide = home.join(".vscode/extensions").read_dir().is_ok_and(|d| {
            d.flatten().any(|e| {
                e.file_name()
                    .to_string_lossy()
                    .starts_with("openai.chatgpt-")
            })
        });
        if cli || ide || wake::home()?.join("config.toml").is_file() {
            let mut options = wake::Setup::default();
            options.cli_wake = cli;
            options.wake = ide && (cli || wake::home()?.join(wake::LAUNCHER).is_file());
            if ide && !options.wake {
                println!(
                    "VS Code: MCP only. Configure setup codex --wake --binary with a Codex executable."
                )
            }
            run("Codex", crate::setup(exe, custom, db, apply, &options));
        }
    }
    if host == Some("claude") || (host.is_none() && program("claude").is_some()) {
        run("Claude Code", claude(exe, db.parent().unwrap(), apply));
    }
    if host == Some("dsh")
        || (host.is_none()
            && (program("dsh").is_some()
                || env::var_os("DSH_HOME").is_some()
                || dsh_root.join("profiles").is_dir()
                || (cfg!(windows)
                    && ["deepseek-harness", "deepseek-harness-pre"]
                        .iter()
                        .any(|app| {
                            let scoop = env::var_os("SCOOP")
                                .map(PathBuf::from)
                                .unwrap_or_else(|| home.join("scoop"));
                            scoop
                                .join("apps")
                                .join(app)
                                .join("current/DeepSeek Harness.exe")
                                .is_file()
                        }))))
    {
        run("DSH", dsh(&dsh_root, exe, db, apply));
    }
    if !failures.is_empty() {
        bail!("{}", failures.join("\n"))
    }
    ensure!(
        found > 0,
        "No supported clients found. Check PATH and open your client once"
    );
    println!(
        "{}",
        if apply {
            "Reload configured hosts. Online wake may use model quota."
        } else {
            "Preview only. Apply with --apply. Online wake may use model quota."
        }
    );
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn first_launch_prepares_only_user_patches() -> Result<()> {
        let temp = tempfile::tempdir()?;
        let base = temp.path();
        std::fs::create_dir(base.join("deepseek"))?;
        std::fs::write(base.join("deepseek/index.mjs"), "")?;
        let root = base.join("new home");
        let setup = |apply| {
            dsh(
                &root,
                &base.join("agent-mail"),
                &base.join("agent-mail.sqlite3"),
                apply,
            )
        };
        setup(false)?;
        assert!(!root.exists());
        setup(true)?;
        setup(true)?;
        let profiles = root.join("profiles");
        assert_eq!(profiles.read_dir()?.count(), 3);
        for name in ["desktop", "web", "tui"] {
            let dir = profiles.join(name);
            assert_eq!(dir.read_dir()?.count(), 1);
            let patch = std::fs::read_to_string(dir.join("cordis.patch.yml"))?;
            assert_eq!(patch.matches("id: agent-mail").count(), 1);
            assert!(patch.contains("autoBind: true") && !patch.contains("wakeSessions"));
        }
        Ok(())
    }
    #[test]
    fn preserves_profiles_and_rejects_conflicts() -> Result<()> {
        let merge = |s: &str| {
            merge_patch(
                s,
                Path::new("a b/plugin"),
                Path::new("C:\\bin\\mail"),
                Path::new("db"),
            )
        };
        let user = "# preserve\n- insert:\n    - id: other\n";
        let merged = merge(user)?;
        assert!(merged.starts_with(user));
        assert_eq!(merge(&merged)?, merged);
        assert!(merge("- insert:\n    - id: agent-mail\n").is_err());
        assert!(merge("invalid: [").is_err());
        assert!(merge("")?.contains("autoBind: true"));
        let empty = merge("# keep []\n[] # original\n")?;
        assert!(empty.starts_with("# keep []\n # original\n"));
        assert_eq!(merge(&empty)?, empty);
        Ok(())
    }
}
