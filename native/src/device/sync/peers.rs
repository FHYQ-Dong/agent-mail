//! Device discovery is advisory. Only an explicit local confirmation pins a card.
use super::*;
use rusqlite::{OpenFlags, OptionalExtension};
use std::collections::BTreeSet;

#[cfg(test)]
mod tests;

#[derive(Clone, Debug, PartialEq, Eq)]
pub(crate) struct Peer {
    pub id: String,
    pub name: String,
    pub published: bool,
    pub incoming: bool,
    pub outgoing: bool,
    pub trusted: bool,
}
#[derive(Clone, Debug, PartialEq, Eq)]
pub(crate) struct Mailbox {
    pub id: String,
    pub title: String,
    pub tags: Vec<String>,
}
#[derive(Clone, Debug, PartialEq, Eq)]
pub(crate) enum Scope {
    Selected(Vec<String>),
    All,
}
#[derive(Clone, Debug, PartialEq, Eq)]
pub(crate) struct Offer {
    pub peer: Peer,
    pub local: String,
    pub tenant: String,
    pub code: String,
    pub mailboxes: Vec<Mailbox>,
    pub scope: Scope,
}
#[derive(Clone, Debug, PartialEq, Eq)]
pub(crate) enum Outcome {
    Synced,
    Background,
    Pending,
}

struct Account {
    owner: profile::Enrollment,
    blob: Vec<u8>,
    auth: String,
    http: ureq::Agent,
}

fn valid_id(id: &str) -> bool {
    id.len() == 32
        && id
            .bytes()
            .all(|c| c.is_ascii_digit() || matches!(c, b'a'..=b'f'))
}

fn device_list(reply: &Value, owner: &profile::Enrollment, db: &Connection) -> Result<Vec<Peer>> {
    ensure!(
        reply["tenant"] == owner.tenant && reply["device"] == owner.id,
        "Unexpected enrollment"
    );
    let rows = reply["devices"].as_array().context("Missing device list")?;
    ensure!(rows.len() <= 31, "Too many peers");
    let mut seen = BTreeSet::new();
    let mut peers = Vec::new();
    for item in rows {
        let id = text(item, "device")?;
        let name = text(item, "name")?;
        ensure!(
            valid_id(id)
                && id != owner.id
                && seen.insert(id)
                && name == name.trim()
                && profile::valid_name(name),
            "Invalid device"
        );
        let flag = |k: &str| item[k].as_bool().context("Invalid peer state");
        peers.push(Peer {
            id: id.into(),
            name: name.into(),
            published: flag("published")?,
            incoming: flag("incoming")?,
            outgoing: flag("outgoing")?,
            trusted: current_scope(db, id)?.is_some(),
        });
    }
    peers.sort_by(|a, b| (!a.incoming, &a.name, &a.id).cmp(&(!b.incoming, &b.name, &b.id)));
    Ok(peers)
}

fn current_scope(db: &Connection, id: &str) -> Result<Option<Scope>> {
    if !db.table_exists(None, "sync_devices")? {
        return Ok(None);
    }
    let saved: Option<String> = db
        .query_row(
            "SELECT policy FROM sync_devices WHERE device=? AND enabled=1",
            [id],
            |r| r.get(0),
        )
        .optional()?;
    saved
        .map(|s| {
            let policy: Value = serde_json::from_str(&s)?;
            Ok(if policy == "*" {
                Scope::All
            } else {
                Scope::Selected(serde_json::from_value(policy)?)
            })
        })
        .transpose()
}

fn local_boxes(db: &Connection) -> Result<Vec<Mailbox>> {
    let query = if db.table_exists(None, "sync_peers")? {
        "SELECT id,title,tags FROM active_sessions AS sessions WHERE NOT EXISTS (SELECT 1 FROM sync_peers WHERE box=sessions.id) ORDER BY title,id"
    } else {
        "SELECT id,title,tags FROM active_sessions ORDER BY title,id"
    };
    let mut stmt = db.prepare(query)?;
    let mut rows = stmt.query([])?;
    let mut boxes = vec![];
    while let Some(row) = rows.next()? {
        boxes.push(Mailbox {
            id: row.get(0)?,
            title: row.get(1)?,
            tags: serde_json::from_str(row.get_ref(2)?.as_str()?)?,
        });
    }
    Ok(boxes)
}

impl Account {
    fn load(path: &Path) -> Result<Self> {
        let blob = fs::read(side(path, ".sync.device")).context("Active enrollment required")?;
        let profile::Local::Paired(owner) = profile::inspect(path) else {
            anyhow::bail!("Not enrolled")
        };
        let cfg = config_payload(path, &blob)?;
        ensure!(
            !owner.paused && cfg["tenant"] == owner.tenant && cfg["url"] == owner.url,
            "Enrollment changed"
        );
        let auth = format!("Bearer {}", text(&cfg, "token")?);
        Ok(Self {
            owner,
            blob,
            auth,
            http: agent(),
        })
    }

    fn key(&self, path: &Path) -> Result<Vec<u8>> {
        ensure!(
            fs::read(side(path, ".sync.device"))? == self.blob,
            "Enrollment changed"
        );
        let raw = protect(&fs::read(side(path, ".device"))?, DOMAIN, false)?;
        ensure!(
            super::super::identity(&raw)? == self.owner.id,
            "Identity changed"
        );
        Ok(raw)
    }

    fn peers(&self, path: &Path) -> Result<Vec<Peer>> {
        let reply: Value = self
            .http
            .get(format!("{}/v1/devices", self.owner.url))
            .header("Authorization", &self.auth)
            .call()?
            .body_mut()
            .with_config()
            .limit(32768)
            .read_json()?;
        let db = Connection::open_with_flags(path, OpenFlags::SQLITE_OPEN_READ_ONLY)?;
        device_list(&reply, &self.owner, &db)
    }

    fn lookup(&self, path: &Path, peer: &Peer) -> Result<Peer> {
        self.peers(path)?
            .into_iter()
            .find(|p| p.id == peer.id && p.name == peer.name && p.trusted == peer.trusted)
            .context("Device list changed, refresh")
    }

    fn remote_card(&self, id: &str) -> Result<Value> {
        ensure!(valid_id(id) && id != self.owner.id, "Invalid peer");
        let card: Value = self
            .http
            .get(format!("{}/v1/cards/{id}", self.owner.url))
            .header("Authorization", &self.auth)
            .call()?
            .body_mut()
            .with_config()
            .limit(1024)
            .read_json()?;
        ensure!(
            identity(&card)? == id
                && card["tenant"] == self.owner.tenant
                && card["box"] == Uuid::nil().to_string()
                && card.as_object().is_some_and(|o| o.len() == 4),
            "Device card mismatch"
        );
        Ok(card)
    }
}

// Both screens compare the same pair of full, tenant-bound card fingerprints.
// The relay supplies neither the comparison code nor the trust decision.
fn compare_code(a: &Value, b: &Value) -> String {
    let mut pair = [fingerprint(a), fingerprint(b)];
    pair.sort();
    let digest = Sha256::new()
        .chain_update(b"Agent Mail device comparison v1\0")
        .chain_update(&pair[0])
        .chain_update(&pair[1])
        .finalize();
    digest[..16]
        .chunks_exact(2)
        .map(|n| format!("{:02X}{:02X}", n[0], n[1]))
        .collect::<Vec<_>>()
        .join(" ")
}

pub(crate) fn discover(path: &Path) -> Result<Vec<Peer>> {
    Account::load(path)?.peers(path)
}

pub(crate) fn prepare(path: &Path, peer: &Peer) -> Result<Option<Offer>> {
    let acct = Account::load(path)?;
    let mut peer = acct.lookup(path, peer)?;
    let owner = &acct.owner;
    let raw = acct.key(path)?;
    let own = directory::public_card(&raw, &owner.tenant)?;
    let echoed: Value = acct
        .http
        .put(format!("{}/v1/cards/{}", owner.url, owner.id))
        .header("Authorization", &acct.auth)
        .send_json(&own)?
        .body_mut()
        .with_config()
        .limit(1024)
        .read_json()?;
    ensure!(echoed == own, "Card publication mismatch");
    let ack: Value = acct
        .http
        .put(format!("{}/v1/devices/{}/request", owner.url, peer.id))
        .header("Authorization", &acct.auth)
        .send_empty()?
        .body_mut()
        .with_config()
        .limit(1024)
        .read_json()?;
    ensure!(
        ack["tenant"] == owner.tenant && ack["device"] == owner.id && ack["target"] == peer.id,
        "Unexpected pairing response"
    );
    if !peer.published {
        return Ok(None);
    }
    peer.outgoing = true;
    let card = acct.remote_card(&peer.id)?;
    let db = Connection::open_with_flags(path, OpenFlags::SQLITE_OPEN_READ_ONLY)?;
    let scope = current_scope(&db, &peer.id)?.unwrap_or(Scope::Selected(vec![]));
    Ok(Some(Offer {
        peer,
        scope,
        local: owner.id.clone(),
        tenant: owner.tenant.clone(),
        code: compare_code(&own, &card),
        mailboxes: local_boxes(&db)?,
    }))
}

fn grant(db: &Connection, raw: &[u8], offer: &Offer, scope: Scope, card: Value) -> Result<()> {
    let saved = current_scope(db, &offer.peer.id)?;
    ensure!(
        saved.is_some() == offer.peer.trusted
            && saved.unwrap_or(Scope::Selected(vec![])) == offer.scope,
        "Local authorization changed"
    );
    ensure!(local_boxes(db)? == offer.mailboxes, "Mailbox list changed");
    let (mailbox, all) = match scope {
        Scope::All => (vec![], true),
        Scope::Selected(ids) => {
            ensure!(
                !ids.is_empty()
                    && ids
                        .iter()
                        .all(|id| offer.mailboxes.iter().any(|m| &m.id == id)),
                "Select local mailboxes"
            );
            (ids, false)
        }
    };
    let link = Action::Link {
        device: offer.peer.id.clone(),
        fingerprint: fingerprint(&card),
        mailbox,
        all,
    };
    directory::manage(db, raw, &offer.tenant, &offer.local, link, Some(card))
}

pub(crate) fn confirm(path: &Path, offer: &Offer, scope: Scope) -> Result<Outcome> {
    let acct = Account::load(path)?;
    let owner = &acct.owner;
    ensure!(
        owner.id == offer.local && owner.tenant == offer.tenant,
        "Enrollment changed"
    );
    let peer = acct.lookup(path, &offer.peer)?;
    ensure!(peer.outgoing && peer.published, "Pairing request expired");
    let card = acct.remote_card(&peer.id)?;
    let raw = acct.key(path)?;
    let own = directory::public_card(&raw, &owner.tenant)?;
    ensure!(
        compare_code(&own, &card) == offer.code,
        "Verify both device screens again"
    );
    let mut db = crate::mail::open(path)?;
    let tx = db.transaction_with_behavior(TransactionBehavior::Immediate)?;
    tx.execute_batch(include_str!("../../sync.sql"))?;
    tx.execute(
        "INSERT OR IGNORE INTO sync_owner VALUES(1,?,?)",
        params![owner.tenant, owner.id],
    )?;
    tx.query_row(
        "SELECT 1 FROM sync_owner WHERE tenant=? AND device=?",
        params![owner.tenant, owner.id],
        |_| Ok(()),
    )?;
    ensure!(
        fs::read(side(path, ".sync.device"))? == acct.blob,
        "Enrollment changed"
    );
    grant(&tx, &raw, offer, scope, card)?;
    tx.commit()?;

    // A failed exchange cannot undo a committed authorization.
    let client = Client {
        tenant: &owner.tenant,
        device: &owner.id,
        raw: &raw,
        url: &owner.url,
        auth: acct.auth,
        agent: acct.http,
        stopped: &|| false,
        quiet: true,
        legacy: std::cell::Cell::new(false),
        publisher: Default::default(),
    };
    if client.retry(&mut db, Some(&peer.id)).is_err()
        || !fs::read(side(path, ".sync.device")).is_ok_and(|v| v == acct.blob)
    {
        return Ok(Outcome::Pending);
    }
    match crate::daemon::acquire(path) {
        Ok(_guard) => Ok(if client.exchange(&mut db).is_ok() {
            Outcome::Synced
        } else {
            Outcome::Pending
        }),
        Err(e)
            if matches!(
                e.downcast_ref::<std::fs::TryLockError>(),
                Some(std::fs::TryLockError::WouldBlock)
            ) =>
        {
            Ok(Outcome::Background)
        }
        Err(_) => Ok(Outcome::Pending),
    }
}
