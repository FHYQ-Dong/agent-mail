use super::*;
use rusqlite::OptionalExtension;
use std::collections::BTreeSet;

fn validate(items: &[Value]) -> Result<()> {
    ensure!(
        items.len() <= 256 && serde_json::to_vec(items)?.len() <= 90000,
        "Directory exceeds capacity"
    );
    let mut seen = BTreeSet::new();
    for entry in items {
        let id = uuid(text(entry, "box")?)?;
        ensure!(
            entry.as_object().is_some_and(|o| o.len() == 3)
                && id != Uuid::nil().to_string()
                && seen.insert(id)
                && !text(entry, "title")?.trim().is_empty()
                && entry["tags"]
                    .as_array()
                    .is_some_and(|tags| tags.iter().all(Value::is_string)),
            "Invalid directory entry"
        );
    }
    Ok(())
}

pub(super) fn entries(db: &Connection, policy: &Value) -> Result<Vec<Value>> {
    let mut q=db.prepare("SELECT id,title,tags FROM active_sessions AS sessions WHERE NOT EXISTS(SELECT 1 FROM sync_peers WHERE box=sessions.id) ORDER BY id")?;
    let mut rows = q.query([])?;
    let mut items = vec![];
    while let Some(row) = rows.next()? {
        let id = row.get_ref(0)?.as_str()?;
        if policy == "*"
            || policy
                .as_array()
                .is_some_and(|ids| ids.iter().any(|item| item == id))
        {
            let tags: Value = serde_json::from_str(row.get_ref(2)?.as_str()?)?;
            items.push(json!({"box":id,"title":row.get_ref(1)?.as_str()?,"tags":tags}));
        }
    }
    ensure!(
        policy == "*"
            || policy
                .as_array()
                .is_some_and(|ids| ids.len() == items.len()),
        "Expected only local mailboxes"
    );
    validate(&items)?;
    Ok(items)
}

fn routes(db: &Connection, device: &str, items: &[Value], remote: &[Value]) -> Result<()> {
    db.execute("DELETE FROM sync_links WHERE (local,remote) IN (SELECT local,remote FROM sync_auto JOIN sync_peers ON remote=box WHERE device=?)",[device])?;
    db.execute(
        "DELETE FROM sync_auto WHERE remote IN (SELECT box FROM sync_peers WHERE device=?)",
        [device],
    )?;
    for item in items {
        for peer in remote {
            let pair = params![
                text(item, "box")?,
                peer.as_str().context("Invalid remote ID")?
            ];
            if db.execute("INSERT OR IGNORE INTO sync_links VALUES(?,?,1)", pair)? == 1 {
                db.execute("INSERT INTO sync_auto VALUES(?,?)", pair)?;
            }
        }
    }
    db.execute("UPDATE sync_out SET sent=-1 WHERE sent=0 AND NOT EXISTS(SELECT 1 FROM messages m JOIN sync_links l ON l.enabled=1 AND l.local=CASE WHEN sync_out.kind='message' THEN m.sender ELSE m.recipient END AND l.remote=CASE WHEN sync_out.kind='message' THEN m.recipient ELSE m.sender END WHERE m.id=sync_out.message)",[])?;
    Ok(())
}

pub(super) fn pending(
    db: &Connection,
    raw: &[u8],
    tenant: &str,
    device: &str,
) -> Result<Vec<Value>> {
    let mut q=db.prepare("SELECT device,card,policy,revision,digest,refresh,delivery,packet,advertised FROM sync_devices WHERE enabled=1 ORDER BY device")?;
    let mut rows = q.query([])?;
    let mut batch = vec![];
    while let Some(row) = rows.next()? {
        let peer = row.get_ref(0)?.as_str()?;
        let card: Value = serde_json::from_str(row.get_ref(1)?.as_str()?)?;
        ensure!(
            identity(&card)? == peer && card["tenant"] == tenant,
            "Device identity mismatch"
        );
        let scope = serde_json::from_str(row.get_ref(2)?.as_str()?)?;
        let items = match entries(db, &scope) {
            Ok(v) => v,
            Err(e) => {
                if e.downcast_ref::<rusqlite::Error>().is_some() {
                    return Err(e);
                }
                db.execute(
                    "UPDATE sync_devices SET enabled=-1,delivery=NULL,packet=NULL WHERE device=?",
                    [peer],
                )?;
                routes(db, peer, &[], &[])?;
                continue;
            }
        };
        let digest = format!("{:x}", Sha256::digest(serde_json::to_vec(&items)?));
        let now = now()?;
        let (id, packet) = if row.get::<_, Option<String>>(4)?.as_ref() != Some(&digest)
            || row.get::<_, Option<u64>>(5)?.unwrap_or(0) <= now
        {
            let id = Uuid::new_v4().to_string();
            let revision = row
                .get::<_, i64>(3)?
                .checked_add(1)
                .context("Revision limit")?;
            let packet = seal(
                raw,
                &card,
                &context(tenant, device, peer, &id),
                &json!({"kind":"directory","revision":revision,"entries":items,"expires":now+604800}),
            )?;
            db.execute("UPDATE sync_devices SET delivery=?,packet=?,digest=?,refresh=?,revision=? WHERE device=?",params![id,packet,digest,now+259200,revision,peer])?;
            let remote: Vec<Value> = serde_json::from_str(row.get_ref(8)?.as_str()?)?;
            routes(db, peer, &items, &remote)?;
            (Some(id), Some(packet))
        } else {
            (
                row.get::<_, Option<String>>(6)?,
                row.get::<_, Option<String>>(7)?,
            )
        };
        if let (Some(id), Some(packet)) = (id, packet) {
            batch.push(json!({"id":id,"packet":packet,"to":peer}))
        }
    }
    Ok(batch)
}

fn project(db: &Connection, device: &str) -> Result<String> {
    let label: Option<String> = db
        .query_row(
            "SELECT label FROM sync_labels WHERE device=?",
            [device],
            |r| r.get(0),
        )
        .optional()?;
    Ok(label
        .map(|s| format!("remote:{s} [{device}]"))
        .unwrap_or_else(|| format!("remote:{device}")))
}

pub(super) fn accept(db: &Connection, sender: &str, msg: &Value) -> Result<()> {
    let revision = msg["revision"]
        .as_i64()
        .filter(|n| *n > 0)
        .context("Bad revision")?;
    let items = msg["entries"].as_array().context("Missing entries")?;
    validate(items)?;
    let (received, card, policy): (i64, String, String) = db.query_row(
        "SELECT received,card,policy FROM sync_devices WHERE device=? AND enabled=1",
        [sender],
        |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)),
    )?;
    if revision <= received {
        return Ok(());
    }
    let mut card: Value = serde_json::from_str(&card)?;
    let mut boxes = vec![];
    for item in items {
        let id = text(item, "box")?;
        let title = text(item, "title")?;
        let tags = item["tags"].to_string();
        let old: Option<String> = db
            .query_row("SELECT device FROM sync_peers WHERE box=?", [id], |r| {
                r.get(0)
            })
            .optional()?;
        if let Some(old) = old {
            ensure!(old == sender, "Mailbox pinned to another device");
            db.execute("UPDATE sessions SET title=?,tags=? WHERE id=? AND id IN (SELECT box FROM sync_names)",params![title,tags,id])?;
        } else {
            db.execute(
                "INSERT INTO sessions VALUES(?,?,?,?,?)",
                params![
                    id,
                    format!("remote/{id}"),
                    title,
                    project(db, sender)?,
                    tags
                ],
            )?;
            card["box"] = json!(id);
            db.execute(
                "INSERT INTO sync_peers VALUES(?,?,?)",
                params![id, sender, card.to_string()],
            )?;
            db.execute("INSERT INTO sync_names VALUES(?)", [id])?;
        }
        boxes.push(json!(id));
    }
    db.execute(
        "UPDATE sync_devices SET received=?,advertised=? WHERE device=?",
        params![revision, serde_json::to_string(&boxes)?, sender],
    )?;
    routes(
        db,
        sender,
        &entries(db, &serde_json::from_str(&policy)?)?,
        &boxes,
    )
}

pub(super) fn public_card(raw: &[u8], tenant: &str) -> Result<Value> {
    Ok(
        json!({"tenant":tenant,"box":Uuid::nil().to_string(),"signing":B64.encode(SigningKey::from_bytes(raw[32..].try_into()?).verifying_key().as_bytes()),"encryption":B64.encode(x25519_dalek::x25519(raw[..32].try_into()?,x25519_dalek::X25519_BASEPOINT_BYTES))}),
    )
}

pub(super) fn manage(
    db: &Connection,
    raw: &[u8],
    tenant: &str,
    me: &str,
    action: Action,
    downloaded: Option<Value>,
) -> Result<()> {
    match action {
        Action::ExportDevice { file } => {
            let card = public_card(raw, tenant)?;
            fs::OpenOptions::new()
                .create_new(true)
                .write(true)
                .open(file)?
                .write_all(card.to_string().as_bytes())?;
            println!("Fingerprint {}", fingerprint(&card));
        }
        request @ (Action::PairDevice { .. } | Action::Link { .. }) => {
            let (card, mailbox, all, pin) = match request {
                Action::PairDevice {
                    file,
                    mailbox,
                    all,
                    fingerprint,
                } => {
                    ensure!(file.metadata()?.len() <= 8192, "Oversized device card");
                    (
                        serde_json::from_slice(&fs::read(file)?)?,
                        mailbox,
                        all,
                        fingerprint,
                    )
                }
                Action::Link {
                    mailbox,
                    all,
                    fingerprint,
                    ..
                } => (
                    downloaded.context("Missing card")?,
                    mailbox,
                    all,
                    fingerprint,
                ),
                _ => unreachable!(),
            };
            let peer = identity(&card)?;
            ensure!(
                peer != me
                    && card["tenant"] == tenant
                    && card["box"] == Uuid::nil().to_string()
                    && fingerprint(&card) == pin
                    && card.as_object().is_some_and(|v| v.len() == 4),
                "Check fingerprint, tenant and device"
            );
            let mut chosen = BTreeSet::new();
            for selector in mailbox {
                if let Some(tag) = selector.strip_prefix("tag:") {
                    let matches: Vec<_> = entries(db, &json!("*"))?
                        .into_iter()
                        .filter(|x| {
                            x["tags"]
                                .as_array()
                                .is_some_and(|v| v.iter().any(|s| s == tag))
                        })
                        .collect();
                    ensure!(!matches.is_empty(), "No matching tag");
                    for entry in matches {
                        chosen.insert(text(&entry, "box")?.to_owned());
                    }
                } else {
                    chosen.insert(select(db, &selector)?);
                }
            }
            ensure!(all == chosen.is_empty(), "Choose a sharing scope");
            let scope = if all { json!("*") } else { json!(chosen) };
            entries(db, &scope)?;
            let pinned: Option<String> = db
                .query_row(
                    "SELECT card FROM sync_devices WHERE device=?",
                    [&peer],
                    |r| r.get(0),
                )
                .optional()?;
            if let Some(saved) = pinned {
                ensure!(
                    serde_json::from_str::<Value>(&saved)? == card,
                    "Device card has changed"
                );
            }
            db.execute("INSERT INTO sync_devices(device,card,policy,enabled) VALUES(?,?,?,1) ON CONFLICT(device) DO UPDATE SET policy=excluded.policy,enabled=1,digest=NULL",params![peer,card.to_string(),scope.to_string()])?;
            pending(db, raw, tenant, me)?;
        }
        Action::RevokeDevice { device } => {
            ensure!(db.execute("UPDATE sync_devices SET enabled=0,delivery=NULL,packet=NULL,advertised='[]' WHERE device=?",[&device])?==1,"Unknown device");
            db.execute("DELETE FROM sync_deferred WHERE sender=?", [&device])?;
            db.execute("UPDATE sync_links SET enabled=0 WHERE remote IN (SELECT box FROM sync_peers WHERE device=?)",[&device])?;
            routes(db, &device, &[], &[])?;
        }
        Action::Name { device, label } => {
            ensure!(
                !label.trim().is_empty()
                    && label.len() <= 128
                    && !label.chars().any(char::is_control),
                "Invalid alias"
            );
            db.execute("INSERT INTO sync_labels VALUES(?,?,?) ON CONFLICT(device) DO UPDATE SET label=excluded.label,normalized=excluded.normalized",params![device,label,label.to_lowercase()])?;
            db.execute("UPDATE sessions SET project=? WHERE id IN (SELECT box FROM sync_peers WHERE device=?)",params![project(db,&device)?,device])?;
        }
        Action::List => {
            let mut q = db.prepare("SELECT device,policy,enabled,received FROM sync_devices")?;
            let mut rows = q.query([])?;
            while let Some(row) = rows.next()? {
                let id = row.get_ref(0)?.as_str()?;
                println!(
                    "{}",
                    json!({"device":id,"project":project(db,id)?,"policy":serde_json::from_str::<Value>(row.get_ref(1)?.as_str()?)?,"enabled":row.get::<_,i64>(2)?,"received":row.get::<_,i64>(3)?})
                );
            }
        }
        _ => anyhow::bail!("Unsupported directory action"),
    }
    Ok(())
}
