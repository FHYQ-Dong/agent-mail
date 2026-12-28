mod directory;
mod live;
pub(crate) mod peers;
use super::*;
use base64::engine::general_purpose::STANDARD as B64;
use ed25519_dalek::{Signature, Signer, SigningKey, VerifyingKey};
use hpke::{
    Deserializable, Kem as KemTrait, Serializable, aead::AesGcm256, kdf::HkdfSha256,
    kem::X25519HkdfSha256 as Kem,
};
use rusqlite::{Connection, TransactionBehavior, params};
use std::sync::atomic::{AtomicBool, Ordering};
use std::time::{SystemTime, UNIX_EPOCH};
use uuid::Uuid;

fn text<'a>(v: &'a Value, k: &str) -> Result<&'a str> {
    v[k].as_str().context("Missing string field")
}
fn uuid(s: &str) -> Result<&str> {
    ensure!(
        Uuid::parse_str(s)?.to_string() == s,
        "Expected canonical UUID"
    );
    Ok(s)
}
fn now() -> Result<u64> {
    Ok(SystemTime::now().duration_since(UNIX_EPOCH)?.as_secs())
}
fn public(c: &Value, k: &str) -> Result<[u8; 32]> {
    Ok(B64
        .decode(text(c, k)?)?
        .try_into()
        .map_err(|_| anyhow::anyhow!("Bad public key"))?)
}
fn identity(c: &Value) -> Result<String> {
    Ok(format!(
        "{:x}",
        Sha256::new()
            .chain_update(DOMAIN)
            .chain_update(public(c, "encryption")?)
            .chain_update(public(c, "signing")?)
            .finalize()
    )[..32]
        .to_string())
}
fn fingerprint(c: &Value) -> String {
    format!(
        "{:x}",
        Sha256::digest([DOMAIN, c.to_string().as_bytes()].concat())
    )
}
fn context(tenant: &str, from: &str, to: &str, id: &str) -> Vec<u8> {
    [DOMAIN, json!([tenant, from, to, id]).to_string().as_bytes()].concat()
}
fn seal(raw: &[u8], dest: &Value, info: &[u8], msg: &Value) -> Result<String> {
    let public = <Kem as KemTrait>::PublicKey::from_bytes(&public(dest, "encryption")?)?;
    let (enc, cipher) = hpke::single_shot_seal::<AesGcm256, HkdfSha256, Kem, _>(
        &hpke::OpModeS::Base,
        &public,
        info,
        msg.to_string().as_bytes(),
        b"",
        &mut rand::rng(),
    )?;
    let payload = [enc.to_bytes().as_slice(), cipher.as_slice()].concat();
    let sig = SigningKey::from_bytes(raw[32..].try_into()?).sign(&[info, &payload].concat());
    Ok(B64.encode([sig.to_bytes().as_slice(), &payload].concat()))
}
fn open(raw: &[u8], source: &Value, info: &[u8], packet: &str) -> Result<Value> {
    ensure!(packet.len() <= 131072, "Packet too large");
    let data = B64.decode(packet)?;
    ensure!(data.len() >= 112, "Short packet");
    let key = VerifyingKey::from_bytes(&public(source, "signing")?)?;
    key.verify_strict(
        &[info, &data[64..]].concat(),
        &Signature::from_slice(&data[..64])?,
    )?;
    let sk = <Kem as KemTrait>::PrivateKey::from_bytes(&raw[..32])?;
    let enc = <Kem as KemTrait>::EncappedKey::from_bytes(&data[64..96])?;
    let plain = hpke::single_shot_open::<AesGcm256, HkdfSha256, Kem>(
        &hpke::OpModeR::Base,
        &sk,
        &enc,
        info,
        &data[96..],
        b"",
    )?;
    Ok(serde_json::from_slice(&plain)?)
}
fn select(db: &Connection, selector: &str) -> Result<String> {
    let mut q=db.prepare("SELECT id FROM active_sessions AS sessions WHERE (id=?1 OR 'title:'||title=?1) AND NOT EXISTS(SELECT 1 FROM sync_peers WHERE box=sessions.id)")?;
    let ids = q
        .query_map([selector], |r| r.get::<_, String>(0))?
        .collect::<rusqlite::Result<Vec<_>>>()?;
    ensure!(ids.len() == 1, "Expected exactly one local mailbox");
    Ok(ids[0].clone())
}
struct Client<'a> {
    tenant: &'a str,
    device: &'a str,
    raw: &'a [u8],
    url: &'a str,
    auth: String,
    agent: ureq::Agent,
    stopped: &'a dyn Fn() -> bool,
    quiet: bool,
    legacy: std::cell::Cell<bool>,
    publisher: std::cell::RefCell<live::Publisher>,
}
impl Client<'_> {
    fn pending(&self, db: &mut Connection) -> Result<Vec<Value>> {
        let batch = {
            let tx = db.transaction_with_behavior(TransactionBehavior::Immediate)?;
            let mut batch = directory::pending(&tx, self.raw, self.tenant, self.device)?;
            {
                let mut q=tx.prepare("SELECT o.message,o.kind,o.delivery,o.packet,m.body,m.reply_to,l.local,p.card,p.device,(SELECT d.revision FROM sync_devices d JOIN sync_auto a ON a.remote=l.remote AND a.local=l.local WHERE d.device=p.device AND d.enabled=1) FROM sync_out o JOIN messages m ON m.id=o.message JOIN sync_links l ON l.local=CASE WHEN o.kind='message' THEN m.sender ELSE m.recipient END AND l.remote=CASE WHEN o.kind='message' THEN m.recipient ELSE m.sender END JOIN sync_peers p ON p.box=l.remote WHERE l.enabled=1 AND o.sent=0 ORDER BY o.rowid LIMIT 32")?;
                let mut rows = q.query([])?;
                while let Some(r) = rows.next()? {
                    let dest: Value = serde_json::from_str(r.get_ref(7)?.as_str()?)?;
                    let to = r.get_ref(8)?.as_str()?;
                    ensure!(
                        identity(&dest)? == to && dest["tenant"] == self.tenant,
                        "Invalid peer"
                    );
                    let (delivery, packet) = if let Some(packet) = r.get::<_, Option<String>>(3)? {
                        (r.get::<_, String>(2)?, packet)
                    } else {
                        let kind = r.get_ref(1)?.as_str()?;
                        let mid = r.get_ref(0)?.as_str()?;
                        let delivery = Uuid::new_v4().to_string();
                        let mut msg = json!({"kind":kind,"src":r.get_ref(6)?.as_str()?,"dst":dest["box"],"mid":mid,"expires":now()?+604800});
                        if let Some(rev) = r.get::<_, Option<i64>>(9)? {
                            msg["directory_revision"] = json!(rev);
                        }
                        if kind == "message" {
                            msg["body"] = json!(r.get_ref(4)?.as_str()?);
                            msg["reply"] = json!(r.get::<_, Option<String>>(5)?)
                        }
                        let packet = seal(
                            self.raw,
                            &dest,
                            &context(self.tenant, self.device, to, &delivery),
                            &msg,
                        )?;
                        tx.execute(
                            "UPDATE sync_out SET delivery=?,packet=? WHERE message=? AND kind=?",
                            params![delivery, packet, mid, kind],
                        )?;
                        (delivery, packet)
                    };
                    batch.push(json!({"to":to,"id":delivery,"packet":packet}));
                }
            }
            batch.truncate(32);
            tx.commit()?;
            batch
        };
        Ok(batch)
    }

    fn submitted(db: &Connection, id: &str) -> Result<()> {
        db.execute(
            "UPDATE sync_devices SET delivery=NULL,packet=NULL WHERE delivery=?",
            [id],
        )?;
        db.execute(
            "UPDATE sync_out SET sent=1,packet=NULL WHERE delivery=? AND sent=0",
            [id],
        )?;
        Ok(())
    }

    fn legacy_submit(&self, db: &Connection, batch: &[Value]) -> Result<()> {
        for item in batch {
            ensure!(!(self.stopped)(), "Sync stopped");
            let status = self
                .agent
                .post(format!("{}/v1/messages", self.url))
                .header("Authorization", &self.auth)
                .send_json(item)?
                .status();
            ensure!(status.is_success(), "Submission failed");
            Self::submitted(db, text(item, "id")?)?;
        }
        Ok(())
    }

    fn batch(
        &self,
        send: &[Value],
        ack: &[&str],
        pull: bool,
        updates: &[Value],
    ) -> Result<Option<Value>> {
        if self.legacy.get() {
            return Ok(None);
        }
        ensure!(!(self.stopped)(), "Sync stopped");
        let mut body =
            json!({"tenant":self.tenant,"device":self.device,"send":send,"ack":ack,"pull":pull});
        if !updates.is_empty() {
            body["presence"] = json!(updates);
        }
        let result = self
            .agent
            .post(format!("{}/v1/sync", self.url))
            .header("Authorization", &self.auth)
            .header("X-Agent-Mail-Presence", "1")
            .send_json(body);
        // A relay downgraded since our last exchange may reject the extension.
        if matches!(result, Err(ureq::Error::StatusCode(400))) && !updates.is_empty() {
            self.publisher.replace(Default::default());
            return self.batch(send, ack, pull, &[]);
        }
        let mut response = match result {
            Err(ureq::Error::StatusCode(404 | 405)) if pull => {
                // A legacy relay lacks this endpoint. Never downgrade for an auth
                // failure, ambiguous write or malformed response.
                self.legacy.set(true);
                return Ok(None);
            }
            other => other?,
        };
        ensure!(response.status() == 200, "Sync failed");
        let page: Value = response.body_mut().read_json()?;
        ensure!(
            page["tenant"] == self.tenant && page["device"] == self.device,
            "Identity mismatch"
        );
        let sent = page["sent"].as_array().context("Missing upload receipts")?;
        let acked = page["acked"]
            .as_array()
            .context("Missing delivery receipts")?;
        ensure!(
            sent.len() == send.len() && acked.len() == ack.len(),
            "Invalid batch length"
        );
        for (item, receipt) in send.iter().zip(sent) {
            ensure!(receipt["id"] == item["id"], "Wrong upload receipt");
        }
        for (id, receipt) in ack.iter().zip(acked) {
            ensure!(
                receipt["id"] == *id && receipt["status"] == 200,
                "Failed to confirm"
            );
        }
        Ok(Some(page))
    }

    fn submit_and_pull(&self, db: &mut Connection, batch: &[Value]) -> Result<(Value, Result<()>)> {
        let updates = self.updates(db).unwrap_or_default();
        let packets: Vec<_> = updates
            .iter()
            .map(|(packet, _, _)| packet.clone())
            .collect();
        if let Some(page) = self.batch(batch, &[], true, &packets)? {
            self.recorded(updates, &page);
            let tx = db.transaction_with_behavior(TransactionBehavior::Immediate)?;
            let mut failed = 0;
            for receipt in page["sent"].as_array().context("Missing upload receipts")? {
                match receipt["status"].as_u64() {
                    Some(200 | 201) => Self::submitted(&tx, text(receipt, "id")?)?,
                    _ => failed += 1,
                }
            }
            tx.commit()?;
            // Consume the inbox even when another device is full or revoked.
            let status = if failed == 0 {
                Ok(())
            } else {
                Err(anyhow::anyhow!("{failed} submissions failed"))
            };
            return Ok((page, status));
        }
        let get = |path: &str| -> Result<Value> {
            ensure!(!(self.stopped)(), "Sync stopped");
            Ok(self
                .agent
                .get(format!("{}{}", self.url, path))
                .header("Authorization", &self.auth)
                .call()?
                .body_mut()
                .read_json()?)
        };
        let me = get("/v1/me")?;
        ensure!(
            me["tenant"] == self.tenant && me["device"] == self.device,
            "Identity mismatch"
        );
        let status = self.legacy_submit(db, batch);
        Ok((get("/v1/messages")?, status))
    }
    fn receive(&self, db: &mut Connection, env: &Value) -> Result<()> {
        let sender = text(env, "from")?;
        let id = uuid(text(env, "id")?)?;
        ensure!(
            env["to"] == self.device && sender != self.device,
            "Routing mismatch"
        );
        let tx = db.transaction_with_behavior(TransactionBehavior::Immediate)?;
        let card: String = tx.query_row(
            "SELECT card FROM sync_devices WHERE device=?1 AND enabled=1 UNION ALL SELECT card FROM sync_peers WHERE device=?1 LIMIT 1",
            [sender],
            |r| r.get(0),
        )?;
        let peer: Value = serde_json::from_str(&card)?;
        ensure!(
            identity(&peer)? == sender && peer["tenant"] == self.tenant,
            "Invalid sender"
        );
        let msg = open(
            self.raw,
            &peer,
            &context(self.tenant, sender, self.device, id),
            text(env, "packet")?,
        )?;
        ensure!(
            msg["expires"].as_u64().unwrap_or(0) > now()?,
            "Expired packet"
        );
        if msg["kind"] == "directory" {
            directory::accept(&tx, sender, &msg)?;
            tx.commit()?;
            return Ok(());
        }
        let src = uuid(text(&msg, "src")?)?;
        let dst = uuid(text(&msg, "dst")?)?;
        let mid = uuid(text(&msg, "mid")?)?;
        if let Some(v) = msg.get("directory_revision") {
            let rev = v
                .as_i64()
                .filter(|n| *n > 0)
                .context("Invalid directory revision")?;
            if tx.query_row("SELECT EXISTS(SELECT 1 FROM sync_devices WHERE device=? AND enabled=1 AND received<? AND NOT EXISTS(SELECT 1 FROM sync_links WHERE local=? AND remote=? AND enabled=0))",params![sender,rev,dst,src],|r|r.get::<_,bool>(0))?{
                let expires=msg["expires"].as_u64().context("Bad expiry")?;
                ensure!(expires<=now()?+691200 && tx.query_row("SELECT count(*) FROM sync_deferred WHERE sender=?",[sender],|r|r.get::<_,u32>(0))?<256,"Deferred capacity");
                tx.execute("INSERT OR IGNORE INTO sync_deferred VALUES(?,?,?,?,?)",params![sender,id,text(env,"packet")?,rev,expires])?;
                tx.commit()?;return Ok(())
            }
        }
        tx.query_row("SELECT 1 FROM sync_links l JOIN sync_peers p ON p.box=l.remote WHERE local=? AND remote=? AND enabled=1 AND p.device=?",params![dst,src,sender],|_|Ok(()))?;
        if tx.execute(
            "INSERT OR IGNORE INTO sync_seen VALUES(?,?)",
            params![sender, id],
        )? != 0
        {
            match text(&msg,"kind")?{
 "ack"=>ensure!(tx.execute("UPDATE messages SET fetched_at=COALESCE(fetched_at,CURRENT_TIMESTAMP),acked_at=COALESCE(acked_at,CURRENT_TIMESTAMP) WHERE id=? AND sender=? AND recipient=?",params![mid,dst,src])?==1,"Receipt mismatch"),
 "message"=>{
 let body=text(&msg,"body")?;
 ensure!(!body.trim().is_empty()&&body.len()<=16384,"Invalid body");
 if !msg["reply"].is_null(){tx.query_row("SELECT 1 FROM messages WHERE id=? AND sender=? AND recipient=?",params![uuid(text(&msg,"reply")?)?,dst,src],|_|Ok(()))?;}
 tx.execute("INSERT INTO messages(id,sender,recipient,body,reply_to,request_id) VALUES(?,?,?,?,?,?)",params![mid,src,dst,body,msg["reply"].as_str(),id])?;
 },
 _=>anyhow::bail!("Unsupported packet")
 }
        }
        tx.commit()?;
        Ok(())
    }
    fn quarantine(db: &Connection, env: &Value, err: anyhow::Error) -> Result<()> {
        if let Some(e) = err.downcast_ref::<rusqlite::Error>() {
            if !matches!(e, rusqlite::Error::QueryReturnedNoRows)
                && e.sqlite_error_code() != Some(rusqlite::ErrorCode::ConstraintViolation)
            {
                return Err(err);
            }
        }
        let sender = text(env, "from")?;
        let id = uuid(text(env, "id")?)?;
        let packet = text(env, "packet")?;
        db.execute(
            "INSERT OR IGNORE INTO sync_rejected VALUES(?,?,?)",
            params![sender, id, packet],
        )?;
        ensure!(
            db.query_row(
                "SELECT packet=? FROM sync_rejected WHERE sender=? AND delivery=?",
                params![packet, sender, id],
                |r| r.get::<_, bool>(0)
            )?,
            "Conflicting quarantined packet"
        );
        Ok(())
    }
    fn retry(&self, db: &mut Connection, peer: Option<&str>) -> Result<()> {
        let mut cursor = 0i64;
        let end: i64 = db.query_row(
            "SELECT coalesce(max(rowid),0) FROM sync_rejected",
            [],
            |r| r.get(0),
        )?;
        loop {
            let batch = {
                let mut q=db.prepare("SELECT rowid,sender,delivery,packet FROM sync_rejected WHERE rowid>? AND rowid<=? AND (?3 IS NULL OR sender=?3) ORDER BY rowid LIMIT 32")?;
                q.query_map(params![cursor,end,peer],|r|Ok((r.get::<_,i64>(0)?,json!({"from":r.get::<_,String>(1)?,"id":r.get::<_,String>(2)?,"packet":r.get::<_,String>(3)?,"to":self.device}))))?.collect::<rusqlite::Result<Vec<_>>>()?
            };
            if batch.is_empty() {
                break;
            }
            for (row, env) in batch {
                cursor = row;
                match self.receive(db, &env) {
                    Ok(()) => {
                        db.execute(
                            "DELETE FROM sync_rejected WHERE sender=? AND delivery=? AND packet=?",
                            params![
                                text(&env, "from")?,
                                text(&env, "id")?,
                                text(&env, "packet")?
                            ],
                        )?;
                    }
                    Err(e) => Self::quarantine(db, &env, e)?,
                }
            }
        }
        if !self.quiet {
            let left: i64 = db.query_row("SELECT count(*) FROM sync_rejected", [], |r| r.get(0))?;
            println!("Remaining in quarantine: {left}");
        }
        Ok(())
    }
    fn exchange(&self, db: &mut Connection) -> Result<bool> {
        let (batch, prepared) = match self.pending(db) {
            Ok(batch) => (batch, Ok(())),
            Err(e) => (vec![], Err(e)),
        };
        let (page, submitted) = self.submit_and_pull(db, &batch)?;
        let incoming = page["messages"].as_array().context("Missing messages")?;
        ensure!(incoming.len() <= 32, "Oversized page");
        let mut receipts = Vec::with_capacity(incoming.len());
        let mut pending = 0;
        for env in incoming {
            ensure!(!(self.stopped)(), "Sync stopped");
            if let Err(err) = self.receive(db, env) {
                ensure!(env["to"] == self.device, "Wrong destination");
                Self::quarantine(db, env, err)?;
                pending += 1;
            }
            let id = uuid(text(env, "id")?)?;
            if !self.legacy.get() {
                receipts.push(id);
                continue;
            }
            ensure!(
                self.agent
                    .delete(format!("{}/v1/messages/{id}", self.url))
                    .header("Authorization", &self.auth)
                    .call()?
                    .status()
                    .is_success(),
                "Failed to confirm"
            );
        }
        if !receipts.is_empty() {
            // Only release packets after local transactions (including
            // quarantine/deferred storage) have committed successfully.
            self.batch(&[], &receipts, false, &[])?;
        }
        let deferred = {
            let mut q=db.prepare("SELECT q.sender,q.delivery,q.packet FROM sync_deferred q JOIN sync_devices d ON q.sender=d.device WHERE q.expires<=? OR (d.enabled=1 AND d.received>=q.revision) ORDER BY q.rowid LIMIT 32")?;
            q.query_map([now()?],|r|Ok(json!({"from":r.get::<_,String>(0)?,"id":r.get::<_,String>(1)?,"packet":r.get::<_,String>(2)?,"to":self.device})))?.collect::<rusqlite::Result<Vec<_>>>()?
        };
        for env in &deferred {
            if let Err(e) = self.receive(db, env) {
                Self::quarantine(db, env, e)?;
            }
            db.execute(
                "DELETE FROM sync_deferred WHERE sender=? AND delivery=?",
                params![text(env, "from")?, text(env, "id")?],
            )?;
        }
        // Directory envelopes must commit before interpreting their state vectors.
        if let Some(list) = page["presence"].as_array() {
            for item in list.iter().take(32) {
                let _ = self.observe(db, item);
            }
        }
        prepared?;
        submitted?;
        let sent = batch.len();
        if !self.quiet && (sent != 0 || !incoming.is_empty()) {
            println!(
                "Sent {sent} · received {} · quarantined {pending}",
                incoming.len() - pending
            );
        }

        Ok(sent >= 32 || incoming.len() >= 32 || deferred.len() >= 32)
    }
}

pub(crate) fn watch(path: &Path, stop: &AtomicBool) -> Result<()> {
    // Background workers must never create a new identity or print to MCP stdout.
    let key = fs::read(side(path, ".device"))?;
    let raw = protect(&key, DOMAIN, false)?;
    ensure!(raw.len() == 64, "Invalid key");
    let public = json!({
        "signing":B64.encode(SigningKey::from_bytes(raw[32..].try_into()?).verifying_key().as_bytes()),
        "encryption":B64.encode(x25519_dalek::x25519(raw[..32].try_into()?,x25519_dalek::X25519_BASEPOINT_BYTES))
    });
    drive(
        path,
        &raw,
        &identity(&public)?,
        Action::Sync {
            watch: true,
            retry_rejected: false,
        },
        Some(stop),
    )
}

pub(super) fn run(path: &Path, raw: &[u8], device: &str, action: Action) -> Result<()> {
    let _lock = if matches!(
        action,
        Action::Sync {
            retry_rejected: false,
            ..
        }
    ) {
        Some(crate::daemon::acquire(path)?)
    } else {
        None
    };
    drive(path, raw, device, action, None)
}

fn drive(
    path: &Path,
    raw: &[u8],
    device: &str,
    action: Action,
    stop: Option<&AtomicBool>,
) -> Result<()> {
    let config_path = side(path, ".sync.device");
    let blob = fs::read(&config_path).context("Run device pair first")?;
    let cfg = config_payload(path, &blob)?;
    let tenant = text(&cfg, "tenant")?;
    let mut downloaded = None;
    match &action {
        Action::Publish => {
            let card = directory::public_card(raw, tenant)?;
            let result = agent()
                .put(format!("{}/v1/cards/{device}", text(&cfg, "url")?))
                .header("Authorization", format!("Bearer {}", text(&cfg, "token")?))
                .send_json(&card)?;
            ensure!(result.status() == 200, "Publication rejected");
            println!("Fingerprint {}", fingerprint(&card));
            return Ok(());
        }
        Action::Link {
            device: peer,
            fingerprint: pin,
            ..
        } => {
            ensure!(
                peer != device,
                "This is your own device. Run link on the other device."
            );
            ensure!(
                peer.len() == 32 && peer.bytes().all(|c| c.is_ascii_hexdigit()),
                "Invalid device ID"
            );
            let card: Value = agent()
                .get(format!("{}/v1/cards/{peer}", text(&cfg, "url")?))
                .header("Authorization", format!("Bearer {}", text(&cfg, "token")?))
                .call()?
                .body_mut()
                .with_config()
                .limit(1024)
                .read_json()?;
            ensure!(
                identity(&card)? == *peer && fingerprint(&card) == *pin,
                "Wrong device or fingerprint"
            );
            downloaded = Some(card);
        }
        _ => (),
    }
    let mut db = crate::mail::open(path)?;
    let tx = db.transaction_with_behavior(TransactionBehavior::Immediate)?;
    tx.execute_batch(include_str!("../sync.sql"))?;
    tx.execute(
        "INSERT OR IGNORE INTO sync_owner VALUES(1,?,?)",
        params![tenant, device],
    )?;
    tx.query_row(
        "SELECT 1 FROM sync_owner WHERE tenant=? AND device=?",
        params![tenant, device],
        |_| Ok(()),
    )?;
    match action {
        Action::Export { mailbox, file } => {
            let local = select(&tx, &mailbox)?;
            let card = json!({"tenant":tenant,"box":local,"signing":B64.encode(SigningKey::from_bytes(raw[32..].try_into()?).verifying_key().as_bytes()),"encryption":B64.encode(x25519_dalek::x25519(raw[..32].try_into()?,x25519_dalek::X25519_BASEPOINT_BYTES))});
            fs::OpenOptions::new()
                .create_new(true)
                .write(true)
                .open(file)?
                .write_all(card.to_string().as_bytes())?;
            println!("Fingerprint {}", fingerprint(&card));
        }
        Action::Trust {
            mailbox,
            file,
            fingerprint: pin,
            alias,
        } => {
            let local = select(&tx, &mailbox)?;
            ensure!(
                file.metadata()?.len() < 8192 && !alias.trim().is_empty(),
                "Invalid file or alias"
            );
            let card: Value = serde_json::from_slice(&fs::read(file)?)?;
            let remote = uuid(text(&card, "box")?)?;
            let peer = identity(&card)?;
            ensure!(
                remote != Uuid::nil().to_string()
                    && card["tenant"] == tenant
                    && peer != device
                    && fingerprint(&card) == pin,
                "Check fingerprint, peer and tenant"
            );
            tx.execute(
                "INSERT OR IGNORE INTO sessions VALUES(?,?,?,'remote','[]')",
                params![remote, format!("remote/{remote}"), alias],
            )?;
            tx.execute("INSERT OR IGNORE INTO sync_peers SELECT ?,?,? WHERE EXISTS(SELECT 1 FROM sessions WHERE id=? AND thread=?)",params![remote,peer,card.to_string(),remote,format!("remote/{remote}")])?;
            let saved: String = tx.query_row(
                "SELECT card FROM sync_peers WHERE box=? AND device=?",
                params![remote, peer],
                |r| r.get(0),
            )?;
            ensure!(
                serde_json::from_str::<Value>(&saved)? == card,
                "Peer conflict"
            );
            tx.execute(
                "DELETE FROM sync_auto WHERE local=? AND remote=?",
                params![local, remote],
            )?;
            if tx.execute("DELETE FROM sync_names WHERE box=?", [remote])? > 0 {
                tx.execute(
                    "UPDATE sessions SET title=?,tags='[]' WHERE id=?",
                    params![alias, remote],
                )?;
            }
            tx.execute(
                "INSERT OR REPLACE INTO sync_links VALUES(?,?,1)",
                params![local, remote],
            )?;
        }
        Action::Revoke { mailbox, remote } => {
            let local = select(&tx, &mailbox)?;
            tx.execute(
                "DELETE FROM sync_auto WHERE local=? AND remote=?",
                params![local, remote],
            )?;
            ensure!(
                tx.execute(
                    "UPDATE sync_links SET enabled=0 WHERE local=? AND remote=?",
                    params![local, remote]
                )? == 1,
                "Unknown pair"
            );
            tx.execute("UPDATE sync_out SET sent=-1 WHERE sent=0 AND message IN (SELECT id FROM messages WHERE (sender=?1 AND recipient=?2) OR (sender=?2 AND recipient=?1))",params![local,remote])?;
        }
        Action::Sync {
            watch,
            retry_rejected,
        } => {
            tx.commit()?;
            let stopped = || {
                stop.is_some_and(|s| s.load(Ordering::Acquire))
                    || (watch && !fs::read(&config_path).is_ok_and(|current| current == blob))
            };
            let client = Client {
                tenant,
                device,
                raw,
                url: text(&cfg, "url")?,
                auth: format!("Bearer {}", text(&cfg, "token")?),
                agent: agent(),
                stopped: &stopped,
                quiet: stop.is_some(),
                legacy: std::cell::Cell::new(false),
                publisher: Default::default(),
            };
            if retry_rejected {
                return client.retry(&mut db, None);
            }
            if !watch {
                return client.exchange(&mut db).map(|_| ());
            }
            return crate::daemon::reconcile(
                &mut db,
                client.url,
                &client.auth,
                &stopped,
                client.quiet,
                |db| client.publisher.borrow_mut().due(db),
                |db| client.exchange(db),
            );
        }
        other => directory::manage(&tx, raw, tenant, device, other, downloaded)?,
    }
    tx.commit()?;
    Ok(())
}
