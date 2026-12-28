//! Inspect the same local files used by setup. Never launch Codex or rewrite a file.
use crate::wake;
use jsonc_parser::{ParseOptions, cst::CstRootNode};
use std::path::Path;
use toml_edit::DocumentMut;

#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub(super) enum Check {
    Ready,
    #[default]
    Missing,
    Disabled,
    Invalid,
    Command,
    Arguments,
    Data,
    Launcher,
    Executable,
    Budget,
}

impl Check {
    pub fn label(self) -> &'static str {
        match self {
            Self::Ready => "setup-ready",
            Self::Missing => "absent",
            Self::Disabled => "setup-disabled",
            Self::Invalid => "setup-invalid",
            Self::Command => "setup-command",
            Self::Arguments => "setup-args",
            Self::Data => "setup-data",
            Self::Launcher => "setup-bin",
            Self::Executable => "setup-executable",
            Self::Budget => "setup-budget",
        }
    }
}

#[derive(Default)]
pub(super) struct Status {
    pub mcp: Check,
    pub cli: Check,
    pub multi_agent: Check,
    pub wake: Check,
    pub launcher: Check,
    pub vscode: Check,
    pub grants: Option<usize>,
}

impl Status {
    pub fn inspect(db: &Path) -> Self {
        let exe = crate::executable();
        let home = wake::home();
        let doc = home.as_ref().ok().and_then(|path| {
            let text = wake::Edit::read(&path.join("config.toml"))
                .ok()?
                .unwrap_or_default();
            text.trim_start_matches('\u{feff}')
                .parse::<DocumentMut>()
                .ok()
        });
        let feature = |key: &str| {
            let Some(doc) = &doc else {
                return Check::Invalid;
            };
            match doc.get("features") {
                None => Check::Missing,
                Some(t) if !t.is_table_like() => Check::Invalid,
                Some(t) => match t.get(key) {
                    None => Check::Missing,
                    Some(value) => match value.as_bool() {
                        Some(true) => Check::Ready,
                        Some(false) => Check::Disabled,
                        None => Check::Invalid,
                    },
                },
            }
        };
        let launcher = match wake::launcher() {
            Ok(cfg) => launch_check(&cfg, db),
            Err(e)
                if e.downcast_ref::<std::io::Error>()
                    .is_some_and(|err| err.kind() == std::io::ErrorKind::NotFound) =>
            {
                Check::Missing
            }
            Err(_) => Check::Invalid,
        };
        let mcp = match (&doc, &exe) {
            (Some(doc), Ok(exe)) => mcp_check(doc, exe, db),
            _ => Check::Invalid,
        };
        let home_env = doc
            .as_ref()
            .and_then(|doc| doc.get("mcp_servers"))
            .and_then(|servers| servers.get("session_mail"))
            .and_then(|mail| mail.get("env"))
            .and_then(|vars| vars.get(crate::wake_bridge::control::SETTING));
        let cli = match home_env {
            None => Check::Disabled,
            Some(_) if !matches!(mcp, Check::Ready) => mcp,
            Some(h)
                if !h
                    .as_str()
                    .is_some_and(|s| Some(Path::new(s)) == home.as_deref().ok()) =>
            {
                Check::Data
            }
            Some(_)
                if matches!(feature("multi_agent_v2"), Check::Ready)
                    && matches!(feature("wake_on_agent_messages"), Check::Ready) =>
            {
                Check::Ready
            }
            _ => Check::Disabled,
        };
        Self {
            mcp,
            cli,
            multi_agent: feature("multi_agent_v2"),
            wake: feature("wake_on_agent_messages"),
            launcher,
            vscode: match (wake::settings_file(), exe) {
                (Ok(settings), Ok(exe)) => {
                    vscode_check(&settings, &exe.with_file_name(wake::alias_name()))
                }
                _ => Check::Invalid,
            },
            grants: wake::grants(&wake::acl(db)).ok().map(|ids| ids.len()),
        }
    }

    pub fn rows(&self) -> [(&'static str, Check); 5] {
        [
            ("MCP · session_mail", self.mcp),
            ("multi_agent_v2", self.multi_agent),
            ("wake_on_agent_messages", self.wake),
            (wake::LAUNCHER, self.launcher),
            ("VS Code · settings.json", self.vscode),
        ]
    }
}

fn mcp_check(doc: &DocumentMut, exe: &Path, db: &Path) -> Check {
    let Some(servers) = doc.get("mcp_servers") else {
        return Check::Missing;
    };
    if !servers.is_table_like() {
        return Check::Invalid;
    }
    let Some(entry) = servers.get("session_mail") else {
        return Check::Missing;
    };
    if let Some(enabled) = entry.get("enabled") {
        match enabled.as_bool() {
            Some(false) => return Check::Disabled,
            None => return Check::Invalid,
            Some(true) => (),
        }
    }
    if entry.get("command").and_then(|v| v.as_str()) != exe.to_str() {
        return Check::Command;
    }
    let Some(args) = entry.get("args").and_then(|v| v.as_array()) else {
        return Check::Arguments;
    };
    let parts: Vec<_> = args.iter().map(|v| v.as_str()).collect();
    let default = exe.with_file_name("data");
    let dir = match parts.as_slice() {
        [Some("mcp")] => &default,
        [Some("mcp"), Some("--data-dir"), Some(dir)] => Path::new(dir),
        _ => return Check::Arguments,
    };
    if db.parent() == Some(dir) {
        Check::Ready
    } else {
        Check::Data
    }
}

fn launch_check(cfg: &wake::Launch, db: &Path) -> Check {
    if cfg.db != db || cfg.acl != wake::acl(db) {
        Check::Data
    } else if !(1..=10).contains(&cfg.budget) || cfg.hourly == 0 {
        Check::Budget
    } else {
        Check::Ready
    }
}

fn vscode_check(path: &Path, alias: &Path) -> Check {
    let text = match wake::Edit::read(path) {
        Ok(Some(s)) => s,
        Ok(None) => return Check::Missing,
        Err(_) => return Check::Invalid,
    };
    let Ok(root) = CstRootNode::parse(
        text.trim_start_matches('\u{feff}'),
        &ParseOptions::default(),
    ) else {
        return Check::Invalid;
    };
    let Some(obj) = root.object_value_or_create() else {
        return Check::Invalid;
    };
    let Some(value) = obj.get(wake::SETTING).and_then(|item| item.value()) else {
        return Check::Missing;
    };
    match serde_json::from_str::<Option<String>>(&value.to_string()) {
        Err(_) => Check::Invalid,
        Ok(None) => Check::Missing,
        Ok(Some(s)) if s.is_empty() => Check::Missing,
        Ok(Some(s)) if Path::new(&s) != alias => Check::Launcher,
        _ if !alias.is_file() => Check::Executable,
        _ => Check::Ready,
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::fs;
    use toml_edit::{Array, value};

    #[test]
    fn mcp_must_be_enabled_for_this_program_and_data_directory() {
        let temp = tempfile::tempdir().unwrap();
        let exe = temp.path().join("agent-mail");
        let data = temp.path().join("data");
        let db = data.join("agent-mail.sqlite3");
        let custom = temp.path().join("my data");
        let custom_db = custom.join("agent-mail.sqlite3");
        let mut doc = DocumentMut::new();
        assert_eq!(mcp_check(&doc, &exe, &db), Check::Missing);
        doc["mcp_servers"]["session_mail"]["command"] = value(exe.to_str().unwrap());
        let mut args = Array::new();
        args.push("mcp");
        doc["mcp_servers"]["session_mail"]["args"] = value(args.clone());
        assert_eq!(mcp_check(&doc, &exe, &db), Check::Ready);
        assert_eq!(mcp_check(&doc, &exe, &custom_db), Check::Data);
        args.push("--data-dir");
        args.push(custom.to_str().unwrap());
        doc["mcp_servers"]["session_mail"]["args"] = value(args);
        assert_eq!(mcp_check(&doc, &exe, &custom_db), Check::Ready);
        assert_eq!(mcp_check(&doc, &exe, &db), Check::Data);
        assert_eq!(mcp_check(&doc, &data, &db), Check::Command);
        doc["mcp_servers"]["session_mail"]["enabled"] = value(false);
        assert_eq!(mcp_check(&doc, &exe, &custom_db), Check::Disabled);
    }

    #[test]
    fn launcher_checks_budget_and_grant_location() {
        let tmp = tempfile::tempdir().unwrap();
        let db = tmp.path().join("agent-mail.sqlite3");
        let mut cfg = wake::Launch {
            cap: None,
            budget: 2,
            hourly: 3,
            binary: tmp.path().join("codex"),
            db: db.clone(),
            acl: wake::acl(&db),
        };
        assert_eq!(launch_check(&cfg, &db), Check::Ready);
        cfg.hourly = 0;
        assert_eq!(launch_check(&cfg, &db), Check::Budget);
        cfg.acl = tmp.path().join("wrong.json");
        assert_eq!(launch_check(&cfg, &db), Check::Data);
    }

    #[test]
    fn settings_are_inspected_without_rewriting_jsonc() {
        let tmp = tempfile::tempdir().unwrap();
        let file = tmp.path().join("settings.json");
        let alias = tmp.path().join(wake::alias_name());
        assert_eq!(vscode_check(&file, &alias), Check::Missing);
        let broken = r#"{"chatgpt.cliExecutable":"C:\Users\test\agent-mail-codex.exe"}"#;
        fs::write(&file, broken).unwrap();
        assert_eq!(vscode_check(&file, &alias), Check::Invalid);
        assert_eq!(fs::read_to_string(&file).unwrap(), broken);
        let contents = format!(
            "{{/*keep*/\"chatgpt.cliExecutable\":{},}}",
            serde_json::json!(alias)
        );
        fs::write(&file, &contents).unwrap();
        assert_eq!(vscode_check(&file, &alias), Check::Executable);
        fs::write(&alias, b"").unwrap();
        assert_eq!(vscode_check(&file, &alias), Check::Ready);
        assert_eq!(
            vscode_check(&file, &tmp.path().join("other")),
            Check::Launcher
        );
        assert_eq!(fs::read_to_string(&file).unwrap(), contents);
    }
}
