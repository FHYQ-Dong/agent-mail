//! Short-lived signed snapshots, independent of durable mail and its receipts.
use super::*;
use std::{
    collections::HashMap,
    time::{Duration, Instant},
};

#[derive(Default)]
pub(super) struct Publisher {
    supported: bool,
    sent: HashMap<String, (i64, String, Instant)>,
    sampled: Option<(Instant, crate::presence::Snapshot)>,
}
impl Publisher {
    pub fn due(&mut self, db: &Connection) -> bool {
        if !self.supported {
            return false;
        }
        if self
            .sampled
            .as_ref()
            .is_some_and(|(t, _)| t.elapsed() < Duration::from_secs(2))
        {
            return false;
        }
        let local = crate::presence::Snapshot::local(db);
        let changed = self.sampled.as_ref().is_none_or(|(_, old)| *old != local);
        self.sampled = Some((Instant::now(), local));
        // Expired peers will be repopulated from the current policy. A revoked
        // peer must not keep scheduling an exchange on every subsequent tick.
        let before = self.sent.len();
        self.sent
            .retain(|_, (_, _, t)| t.elapsed() < Duration::from_secs(30));
        changed || self.sent.len() != before
    }
}

type Update = (Value, i64, String);

impl Client<'_> {
    pub(super) fn updates(&self, db: &Connection) -> Result<Vec<Update>> {
        let publisher = self.publisher.borrow();
        if !publisher.supported {
            return Ok(vec![]);
        }
        let snapshot = crate::presence::Snapshot::local(db);
        let mut updates = Vec::new();
        let mut q=db.prepare("SELECT device,card,policy,revision,digest FROM sync_devices WHERE enabled=1 AND digest IS NOT NULL ORDER BY device")?;
        let mut rows = q.query([])?;
        while let Some(row) = rows.next()? {
            let peer: String = row.get(0)?;
            let rev: i64 = row.get(3)?;
            let policy = serde_json::from_str(row.get_ref(2)?.as_str()?)?;
            let items = directory::entries(db, &policy)?;
            // Never attach a new state vector to an old directory revision.
            if format!("{:x}", Sha256::digest(serde_json::to_vec(&items)?))
                != row.get_ref(4)?.as_str()?
            {
                continue;
            }
            let mut states = String::new();
            let mut select = db.prepare_cached("SELECT thread FROM active_sessions WHERE id=?")?;
            for item in items {
                let thread: String = select.query_row([text(&item, "box")?], |r| r.get(0))?;
                states.push(match snapshot.state(&thread) {
                    "connected" => 'c',
                    "listening" => 'l',
                    "recent" => 'r',
                    _ => 'd',
                });
            }
            if publisher.sent.get(&peer).is_some_and(|(r, s, t)| {
                *r == rev && *s == states && t.elapsed() < Duration::from_secs(30)
            }) {
                continue;
            }
            let card: Value = serde_json::from_str(row.get_ref(1)?.as_str()?)?;
            ensure!(
                identity(&card)? == peer && card["tenant"] == self.tenant,
                "Wrong presence peer"
            );
            let id = Uuid::new_v4().to_string();
            let issued = SystemTime::now().duration_since(UNIX_EPOCH)?.as_millis() as u64;
            let packet = seal(
                self.raw,
                &card,
                &context(self.tenant, self.device, &peer, &id),
                &json!({"kind":"presence-v1","revision":rev,"issued":issued,"states":states}),
            )?;
            updates.push((json!({"id":id,"to":peer,"packet":packet}), rev, states));
            if updates.len() == 32 {
                break;
            }
        }
        Ok(updates)
    }

    pub(super) fn recorded(&self, updates: Vec<Update>, page: &Value) {
        let mut p = self.publisher.borrow_mut();
        p.supported = page["presence"].is_array();
        for (m, r, s) in updates {
            p.sent
                .insert(m["to"].as_str().unwrap().to_owned(), (r, s, Instant::now()));
        }
    }

    pub(super) fn observe(&self, db: &Connection, env: &Value) -> Result<()> {
        let peer = text(env, "from")?;
        let id = uuid(text(env, "id")?)?;
        let (card,revision,boxes):(String,i64,String)=db.query_row(
            "SELECT card,received,advertised FROM sync_devices WHERE device=? AND enabled=1 AND received>0",
            [peer],|r|Ok((r.get(0)?,r.get(1)?,r.get(2)?)))?;
        let card: Value = serde_json::from_str(&card)?;
        ensure!(
            identity(&card)? == peer && card["tenant"] == self.tenant,
            "Wrong presence sender"
        );
        let packet = text(env, "packet")?;
        ensure!(packet.len() <= 1800, "Oversized presence");
        let msg = open(
            self.raw,
            &card,
            &context(self.tenant, peer, self.device, id),
            packet,
        )?;
        let issued = msg["issued"].as_i64().context("Missing time")?;
        let states = text(&msg, "states")?;
        let count = serde_json::from_str::<Vec<String>>(&boxes)?.len();
        let now = SystemTime::now().duration_since(UNIX_EPOCH)?.as_millis() as i64;
        ensure!(
            msg["kind"] == "presence-v1"
                && msg["revision"] == revision
                && states.len() == count
                && states.bytes().all(|b| b"clrd".contains(&b))
                && issued > now - 90000
                && issued <= now + 5000,
            "Stale or invalid presence"
        );
        db.execute("INSERT INTO sync_presence(device,revision,issued,states)
            SELECT ?1,?2,?3,?4 WHERE EXISTS(SELECT 1 FROM sync_devices WHERE device=?1 AND enabled=1 AND received=?2)
            ON CONFLICT(device) DO UPDATE SET revision=excluded.revision,issued=excluded.issued,states=excluded.states
            WHERE excluded.revision>sync_presence.revision OR (excluded.revision=sync_presence.revision AND excluded.issued>sync_presence.issued)",
            params![peer,revision,issued,states])?;
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn client<'a>(raw: &'a [u8], device: &'a str) -> Client<'a> {
        Client {
            tenant: "test",
            device,
            raw,
            url: "",
            auth: String::new(),
            agent: agent(),
            stopped: &|| false,
            quiet: true,
            legacy: Default::default(),
            publisher: Default::default(),
        }
    }

    #[test]
    fn scoped_presence_rejects_stale_updates_and_revocation() -> Result<()> {
        let temp = tempfile::tempdir()?;
        let mut a = crate::mail::open(&temp.path().join("a.sqlite3"))?;
        let mut b = crate::mail::open(&temp.path().join("b.sqlite3"))?;
        let alice = directory::public_card(&[1; 64], "test")?;
        let bob = directory::public_card(&[2; 64], "test")?;
        let aid = identity(&alice)?;
        let bid = identity(&bob)?;
        let source = client(&[1; 64], &aid);
        let dest = client(&[2; 64], &bid);
        for db in [&a, &b] {
            db.execute_batch(include_str!("../../sync.sql"))?;
        }
        let shared = crate::mail::ensure_mailbox(&a, "test:shared", "Shared")?;
        crate::mail::ensure_mailbox(&a, "test:hidden", "Not shared")?;
        crate::mail::ensure_mailbox(&b, "test:b", "B")?;
        let _active = crate::presence::bind(&a, "test:shared", "connected").unwrap();
        let _private = crate::presence::bind(&a, "test:hidden", "connected").unwrap();
        for (db, peer, card, scope) in [
            (&a, &bid, &bob, json!([shared])),
            (&b, &aid, &alice, json!("*")),
        ] {
            db.execute(
                "INSERT INTO sync_devices(device,card,enabled,policy) VALUES(?,?,1,?)",
                params![peer, card.to_string(), scope.to_string()],
            )?;
        }
        let mut directory = source.pending(&mut a)?.remove(0);
        directory["from"] = json!(aid);
        dest.receive(&mut b, &directory)?;
        assert!(source.updates(&a)?.is_empty()); // Legacy response, no extension.
        source.recorded(vec![], &json!({"presence":[]}));
        let (mut update, revision, states) = source.updates(&a)?.remove(0);
        assert_eq!(states, "c");
        update["from"] = json!(aid);
        dest.observe(&b, &update)?;
        let state = || crate::presence::Snapshot::read(&b).state(&format!("remote/{shared}"));
        assert_eq!(state(), "remote-connected");
        let now = SystemTime::now().duration_since(UNIX_EPOCH)?.as_millis() as i64;
        for (issued, rev, accepted) in [
            (now - 2000, revision, true),
            (now - 91000, revision, false),
            (now + 8000, revision, false),
            (now, revision + 1, false),
        ] {
            let id = Uuid::new_v4().to_string();
            let packet = seal(
                &[1; 64],
                &bob,
                &context("test", &aid, &bid, &id),
                &json!({"kind":"presence-v1","issued":issued,"revision":rev,"states":"d"}),
            )?;
            let old = json!({"id":id,"from":aid,"packet":packet});
            assert_eq!(dest.observe(&b, &old).is_ok(), accepted);
            assert_eq!(state(), "remote-connected");
        }
        b.execute("UPDATE sync_presence SET issued=issued-91000", [])?;
        assert_eq!(state(), "remote-unknown");
        dest.observe(&b, &update)?;
        b.execute("UPDATE sync_devices SET enabled=0", [])?;
        assert!(dest.observe(&b, &update).is_err());
        assert_eq!(state(), "remote-unknown");
        assert_eq!(
            b.query_row("SELECT count(*) FROM sync_presence", [], |r| r
                .get::<_, u32>(0))?,
            0
        );
        Ok(())
    }
}
