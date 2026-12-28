//! Codex session metadata only. Never load rollouts or start an App Server.
use super::{clean, wake};
use rusqlite::{Connection, OpenFlags};
use std::{
    collections::HashMap,
    fs::{self, File},
    io::{BufRead, BufReader},
    path::{Path, PathBuf},
    time::Duration,
};

#[derive(Debug)]
pub(super) struct Session {
    pub id: String,
    pub title: String,
    pub updated: String,
}

fn display(text: &str) -> String {
    clean(text).replace('\n', " ").trim().to_owned()
}

fn jsonl(home: &Path) -> HashMap<String, Session> {
    let mut rows = HashMap::new();
    let Ok(file) = File::open(home.join("session_index.jsonl")) else {
        return rows;
    };
    // The last entry for an ID wins after a rename.
    for line in BufReader::new(file).lines().map_while(Result::ok) {
        let Ok(row) = serde_json::from_str::<serde_json::Value>(&line) else {
            continue;
        };
        let Some(id) = row["id"].as_str().filter(|s| wake::valid_uuid(s)) else {
            continue;
        };
        rows.insert(
            id.into(),
            Session {
                id: id.into(),
                title: display(row["thread_name"].as_str().unwrap_or_default()),
                updated: display(row["updated_at"].as_str().unwrap_or_default()),
            },
        );
    }
    rows
}

fn state_file(dir: &Path) -> std::io::Result<Option<PathBuf>> {
    Ok(fs::read_dir(dir)?
        .filter_map(Result::ok)
        .filter_map(|entry| {
            let name = entry.file_name();
            let version = name
                .to_str()?
                .strip_prefix("state_")?
                .strip_suffix(".sqlite")?
                .parse::<u32>()
                .ok()?;
            Some((version, entry.path()))
        })
        .max_by_key(|(version, _)| *version)
        .map(|(_, path)| path))
}

fn internal(source: &str) -> bool {
    source == "subagent"
        || serde_json::from_str::<serde_json::Value>(source)
            .is_ok_and(|s| s.get("subagent").is_some())
}

fn merge(path: &Path, rows: &mut HashMap<String, Session>) -> rusqlite::Result<()> {
    let db = Connection::open_with_flags(path, OpenFlags::SQLITE_OPEN_READ_ONLY)?;
    db.busy_timeout(Duration::from_millis(150))?;
    db.pragma_update(None, "trusted_schema", false)?;
    // Newer versions store the user-facing name separately. "title" can be
    // very long, so fetch at most a label when no explicit name exists.
    let has_name: bool = db.query_row(
        "SELECT EXISTS(SELECT 1 FROM pragma_table_info('threads') WHERE name='name')",
        [],
        |r| r.get(0),
    )?;
    let name = if has_name {
        "nullif(trim(name),'')"
    } else {
        "NULL"
    };
    let sql = format!(
        "SELECT id, archived, source, {name},
            CASE WHEN {name} IS NULL THEN substr(title,1,128) END,
            strftime('%Y-%m-%dT%H:%M:%SZ',updated_at,'unixepoch')
         FROM threads"
    );
    let mut stmt = db.prepare(&sql)?;
    let mut data = stmt.query([])?;
    while let Some(row) = data.next()? {
        let Ok(id) = row.get::<_, String>(0) else {
            continue;
        };
        if !wake::valid_uuid(&id) {
            continue;
        }
        let source: String = row.get(2)?;
        if row.get::<_, bool>(1)? || internal(&source) {
            // Keep archived and internal threads out even when JSONL still lists them.
            rows.remove(&id);
            continue;
        }
        let label = |col: usize| {
            row.get::<_, String>(col)
                .ok()
                .map(|s| display(&s))
                .filter(|s| !s.is_empty())
        };
        let old = rows.remove(&id);
        let title = label(3)
            .or_else(|| {
                old.as_ref()
                    .map(|s| s.title.clone())
                    .filter(|s| !s.is_empty())
            })
            .or_else(|| label(4))
            .unwrap_or_default();
        let updated = label(5)
            .or_else(|| old.map(|s| s.updated))
            .unwrap_or_default();
        rows.insert(id.clone(), Session { id, title, updated });
    }
    Ok(())
}

pub(super) fn load(home: &Path, sqlite: &Path) -> (Vec<Session>, bool) {
    let mut rows = jsonl(home);
    let partial = match state_file(sqlite) {
        Ok(Some(path)) => merge(&path, &mut rows).is_err(),
        Ok(None) => false,
        Err(_) => true,
    };
    let mut sessions: Vec<_> = rows.into_values().collect();
    sessions.sort_by(|a, b| b.updated.cmp(&a.updated).then(a.id.cmp(&b.id)));
    (sessions, partial)
}

pub(super) fn discover() -> (Vec<Session>, bool) {
    let Ok(home) = wake::home() else {
        return (vec![], true);
    };
    let configured = fs::read_to_string(home.join("config.toml"))
        .ok()
        .and_then(|text| {
            text.trim_start_matches('\u{feff}')
                .parse::<toml_edit::DocumentMut>()
                .ok()
        })
        .and_then(|doc| doc.get("sqlite_home")?.as_str().map(|s| home.join(s)));
    let sqlite = configured
        .or_else(|| {
            std::env::var_os("CODEX_SQLITE_HOME")
                .filter(|s| !s.is_empty())
                .map(PathBuf::from)
        })
        .unwrap_or_else(|| home.clone());
    load(&home, &sqlite)
}

#[cfg(test)]
mod tests {
    use super::*;
    use rusqlite::params;
    use serde_json::json;

    #[test]
    fn merges_by_uuid_and_filters_by_source_even_when_jsonl_is_stale() -> anyhow::Result<()> {
        let tmp = tempfile::tempdir()?;
        let home = tmp.path();
        let dir = home.join("separate state");
        fs::create_dir(&dir)?;
        let id = |n| format!("01234567-89ab-4000-8000-{n:012}");
        let jsonl = [1, 3, 4, 6, 7]
            .map(|i| {
                json!({"id":id(i),"thread_name":format!("old {i}"),"updated_at":"2025-01-01"})
                    .to_string()
            })
            .join("\n");
        fs::write(home.join("session_index.jsonl"), jsonl)?;
        fs::write(dir.join("state_9.sqlite"), b"obsolete")?;
        fs::write(dir.join("state_11.sqlite.bak"), b"not a state file")?;
        let db = Connection::open(dir.join("state_10.sqlite"))?;
        db.execute_batch(
            "CREATE TABLE threads(id, name, title, archived, source, updated_at, has_user_event)",
        )?;
        for (n, name, source, archived) in [
            (1, "同名", "vscode", false),
            (2, "同名", "cli", false),
            (
                3,
                "Guardian review",
                r#"{"subagent":{"other":"guardian"}}"#,
                false,
            ),
            (4, "archived", "vscode", true),
            (5, "Guardian review", "vscode", false),
            (6, "", "vscode", false),
            (8, "", "cli", false),
        ] {
            db.execute(
                "INSERT INTO threads VALUES(?1,?2,'fallback',?3,?4,1767225600+?5,0)",
                params![id(n), name, archived, source, n],
            )?;
        }
        let (sessions, partial) = load(home, &dir);
        assert!(!partial);
        let labels: Vec<_> = sessions.iter().map(|s| s.title.as_str()).collect();
        assert_eq!(
            labels,
            [
                "fallback",
                "old 6",
                "Guardian review",
                "同名",
                "同名",
                "old 7"
            ]
        );
        assert_eq!(sessions[3].id, id(2));
        assert_eq!(sessions[4].id, id(1));
        assert_eq!(sessions[3].updated, "2026-01-01T00:00:02Z");
        Ok(())
    }

    #[test]
    fn missing_or_broken_state_preserves_jsonl_without_creating_a_database() -> anyhow::Result<()> {
        let tmp = tempfile::tempdir()?;
        let home = tmp.path();
        let id = uuid::Uuid::new_v4().to_string();
        fs::write(
            home.join("session_index.jsonl"),
            json!({"id":id,"thread_name":"kept"}).to_string(),
        )?;
        let (sessions, partial) = load(home, home);
        assert_eq!(sessions[0].title, "kept");
        assert!(!partial);
        assert_eq!(fs::read_dir(home)?.count(), 1);
        let path = home.join("state_5.sqlite");
        fs::write(&path, b"not sqlite")?;
        let (sessions, partial) = load(home, home);
        assert!(partial);
        assert_eq!(sessions[0].id, id);
        assert_eq!(fs::read(path)?, b"not sqlite");
        Ok(())
    }
}
