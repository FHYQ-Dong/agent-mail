//! Profile reads never initialize keys, register mailboxes or drain the queue.
use super::*;

#[derive(Clone, PartialEq, Eq, Debug)]
pub(crate) struct Enrollment {
    pub id: String,
    pub tenant: String,
    pub url: String,
    pub paused: bool,
}

#[derive(PartialEq, Eq, Debug)]
pub(crate) enum Local {
    New,
    Key(String),
    Paired(Enrollment),
    Invalid,
}

#[derive(PartialEq, Eq, Debug)]
pub(crate) enum Check {
    Verified(Option<String>), // None = relay predates display names
    Rejected,
    Unreachable,
    Mismatch,
    Unsupported,
    InvalidName,
}

pub(crate) fn valid_name(name: &str) -> bool {
    name.trim().chars().count() <= 64 && !name.chars().any(|c| c.is_control()
        || matches!(c, '\u{061c}' | '\u{200e}' | '\u{200f}' | '\u{2028}'..='\u{202e}' | '\u{2066}'..='\u{2069}'))
}

fn load(db: &Path) -> Result<(Local, String)> {
    let live = side(db, ".sync.device");
    let paused = side(db, ".paused.device");
    let key = side(db, ".device");
    let enabled = live.try_exists()?;
    let stopped = paused.try_exists()?;
    ensure!(!(enabled && stopped), "Conflicting sync settings");
    if !enabled && !stopped && !key.try_exists()? {
        return Ok((Local::New, String::new()));
    }
    let id = identity(&protect(&fs::read(&key)?, DOMAIN, false)?)?;
    if !enabled && !stopped {
        return Ok((Local::Key(id), String::new()));
    }
    let config = config_payload(db, &fs::read(if stopped { paused } else { live })?)?;
    let field = |key: &str| config[key].as_str().context("Missing profile field");
    let tenant = field("tenant")?.to_owned();
    let url = browser::origin(Some(field("url")?.to_owned()))?;
    let token = field("token")?.to_owned();
    ensure!(
        valid_tenant_id(&tenant) && !token.is_empty(),
        "Invalid local enrollment"
    );
    let conn =
        rusqlite::Connection::open_with_flags(db, rusqlite::OpenFlags::SQLITE_OPEN_READ_ONLY)?;
    if conn.table_exists(None, "sync_owner")? {
        let matches: bool = conn.query_row(
            "SELECT NOT EXISTS(SELECT 1 FROM sync_owner WHERE tenant<>? OR device<>?)",
            [&tenant, &id],
            |row| row.get(0),
        )?;
        ensure!(matches, "Database owner mismatch");
    }
    Ok((
        Local::Paired(Enrollment {
            id,
            tenant,
            url,
            paused: stopped,
        }),
        token,
    ))
}

pub(crate) fn inspect(db: &Path) -> Local {
    load(db).map(|(local, _)| local).unwrap_or(Local::Invalid)
}

fn response(body: Value, owner: &Enrollment, rename: Option<&str>) -> Check {
    if body["tenant"] != owner.tenant || body["device"] != owner.id {
        return Check::Mismatch;
    }
    let name = match body.get("name") {
        Some(Value::String(s)) if valid_name(s) && s == s.trim() => Some(s.clone()),
        None if rename.is_none() => None,
        _ => return Check::Mismatch,
    };
    if rename.is_some() && rename != name.as_deref() {
        return Check::Mismatch;
    }
    Check::Verified(name)
}

pub(crate) fn request(db: &Path, owner: &Enrollment, rename: Option<&str>) -> Check {
    if owner.paused {
        return Check::Mismatch;
    }
    if rename.is_some_and(|s| !valid_name(s)) {
        return Check::InvalidName;
    }
    let Ok((Local::Paired(current), token)) = load(db) else {
        return Check::Mismatch;
    };
    if *owner != current {
        return Check::Mismatch;
    }
    let name = rename.map(str::trim);
    let endpoint = format!("{}/v1/me", owner.url);
    let auth = format!("Bearer {token}");
    let client = agent();
    let result = if let Some(name) = name {
        client
            .put(endpoint)
            .header("Authorization", auth)
            .send_json(json!({"name":name}))
    } else {
        client.get(endpoint).header("Authorization", auth).call()
    };
    match result {
        Ok(mut reply) if reply.status() == 200 => {
            match reply.body_mut().with_config().limit(4096).read_json() {
                Ok(value) => response(value, owner, name),
                Err(_) => Check::Mismatch,
            }
        }
        Err(ureq::Error::StatusCode(401 | 403)) => Check::Rejected,
        Err(ureq::Error::StatusCode(404 | 405)) if name.is_some() => Check::Unsupported,
        Err(ureq::Error::StatusCode(400)) if name.is_some() => Check::InvalidName,
        _ => Check::Unreachable,
    }
}

pub(super) fn print(db: &Path, rename: Option<&str>) -> Result<()> {
    let local = inspect(db);
    let owner = match local {
        Local::Paired(owner) => owner,
        Local::Invalid => {
            anyhow::bail!("Cannot read device identity or settings. Check the data directory.")
        }
        Local::New | Local::Key(_) => {
            if let Local::Key(id) = local {
                println!("Device {id}");
            }
            ensure!(rename.is_none(), "Pair this device before renaming it");
            println!("Not enrolled. Run agent-mail device pair to connect a relay.");
            return Ok(());
        }
    };
    println!(
        "Device {}\nTenant {}\nRelay {}",
        owner.id, owner.tenant, owner.url
    );
    if owner.paused {
        ensure!(rename.is_none(), "Resume sync before renaming");
        println!("Sync paused. Credentials not checked.");
        return Ok(());
    }
    match request(db, &owner, rename) {
        Check::Verified(name) => {
            println!("Enrollment verified");
            match name.as_deref() {
                None => println!("Relay does not support device names"),
                Some("") => println!("Name (not set)"),
                Some(label) => println!("Name {label}"),
            }
        }
        Check::Rejected => {
            anyhow::bail!("Device credentials rejected. Check registration on the relay.")
        }
        Check::Unreachable => anyhow::bail!("Relay unavailable. Check device status again later."),
        Check::Mismatch => anyhow::bail!("Device identity or relay response mismatch"),
        Check::Unsupported => anyhow::bail!("Relay does not support device names"),
        Check::InvalidName => {
            anyhow::bail!("Use up to 64 characters without control or direction markers")
        }
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn inspection_is_read_only() {
        let tmp = tempfile::tempdir().unwrap();
        let db = tmp.path().join("mail.sqlite3");
        assert_eq!(inspect(&db), Local::New);
        assert_eq!(fs::read_dir(tmp.path()).unwrap().count(), 0);
        fs::write(side(&db, ".sync.device"), b"invalid").unwrap();
        assert_eq!(inspect(&db), Local::Invalid);
        assert!(!side(&db, ".device").exists());
    }

    #[test]
    fn verified_profile_checks_tenant_device_and_confirmed_name() {
        let owner = Enrollment {
            id: "abc".into(),
            tenant: "Tester".into(),
            url: DEFAULT_URL.into(),
            paused: false,
        };
        let mut body = json!({"tenant":"Tester","device":"abc"});
        assert_eq!(response(body.clone(), &owner, None), Check::Verified(None));
        assert_eq!(response(body.clone(), &owner, Some("new")), Check::Mismatch);
        body["name"] = json!("工作站");
        assert_eq!(
            response(body.clone(), &owner, Some("工作站")),
            Check::Verified(Some("工作站".into()))
        );
        assert_eq!(
            response(body.clone(), &owner, Some("other")),
            Check::Mismatch
        );
        body["device"] = json!("other");
        assert_eq!(response(body.clone(), &owner, None), Check::Mismatch);
        body["device"] = json!("abc");
        body["tenant"] = json!("Someone");
        assert_eq!(response(body, &owner, None), Check::Mismatch);
        assert!(valid_name("") && valid_name(&"汉".repeat(64)));
        for bad in ["\u{202e}test", "a\nb", "\x1b[31m", &"a".repeat(65)] {
            assert!(!valid_name(bad));
        }
    }
}
