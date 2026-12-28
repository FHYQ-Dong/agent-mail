//! Local rolling limits. Keep native_wake_budget compatible with older writers.
use super::*;

pub(crate) const DEFAULT: (u8, u32) = (10, 60);
pub(crate) const SCHEMA: &str = "
CREATE TABLE IF NOT EXISTS wake_limits(singleton INTEGER PRIMARY KEY CHECK(singleton=1),
 session INTEGER NOT NULL CHECK(session BETWEEN 0 AND 10),global INTEGER NOT NULL CHECK(global BETWEEN 0 AND 4294967295));
CREATE TABLE IF NOT EXISTS wakeups(
 message_id TEXT PRIMARY KEY REFERENCES messages(id),ticket TEXT,
 eligible_at REAL NOT NULL,accepted_at REAL,attempts INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS manual_reminders(message_id TEXT PRIMARY KEY REFERENCES messages(id));
CREATE INDEX IF NOT EXISTS mail_replies ON messages(reply_to,sender);
CREATE TRIGGER IF NOT EXISTS clear_manual_reminder AFTER UPDATE OF acked_at ON messages
 WHEN NEW.acked_at IS NOT NULL BEGIN DELETE FROM manual_reminders WHERE message_id=NEW.id; END;
CREATE TABLE IF NOT EXISTS wake_policy(singleton INTEGER PRIMARY KEY CHECK(singleton=1),
 mode INTEGER NOT NULL CHECK(mode BETWEEN 1 AND 3), minutes INTEGER NOT NULL CHECK(minutes IN (15,30,60,120)));
CREATE VIEW IF NOT EXISTS wake_candidates AS
 SELECT m.id,m.seq,m.recipient,m.reply_to,w.ticket,
 CASE WHEN r.message_id IS NOT NULL AND w.ticket IS NULL THEN 0
      WHEN m.fetched_at IS NULL AND last_reply IS NULL THEN COALESCE(w.eligible_at,0)
      ELSE max(CASE WHEN w.ticket IS NOT NULL THEN w.eligible_at ELSE 0 END,
        max(COALESCE(unixepoch(m.fetched_at),0),COALESCE(unixepoch(last_reply),0),COALESCE(w.accepted_at,0))+60*p.minutes)
 END eligible_at
 FROM (SELECT x.*,(SELECT a.stored_at FROM messages a WHERE a.reply_to=x.id AND a.sender=x.recipient
                   ORDER BY a.seq DESC LIMIT 1) last_reply FROM messages x) m
 LEFT JOIN wake_policy p ON p.singleton=1
 LEFT JOIN wakeups w ON w.message_id=m.id
 LEFT JOIN manual_reminders r ON r.message_id=m.id
 WHERE m.acked_at IS NULL AND (r.message_id IS NOT NULL OR p.mode=3 OR
 (last_reply IS NULL AND (m.fetched_at IS NULL OR p.mode=2)));
CREATE TABLE IF NOT EXISTS native_wake_budget(reservation TEXT PRIMARY KEY,spent REAL NOT NULL);
CREATE TABLE IF NOT EXISTS wake_scope(reservation TEXT PRIMARY KEY,thread TEXT NOT NULL,root TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS wake_spent ON native_wake_budget(spent);
CREATE INDEX IF NOT EXISTS wake_thread ON wake_scope(thread);
CREATE INDEX IF NOT EXISTS wake_root ON wake_scope(root);";

#[derive(Default, Debug)]
pub(crate) struct Status {
    pub session: u32,
    pub global: u32,
    pub reason: Option<&'static str>,
    pub seconds: u64,
    pub(super) next: Option<(String, String)>,
}
impl Status {
    fn block(&mut self, reason: &'static str, wait: f64) {
        self.reason = Some(reason);
        self.seconds = wait.ceil() as u64;
    }
}

// When a limit was lowered, enough (not just one) old entries must expire.
fn delay(times: &[f64], limit: u32, window: f64, at: f64) -> f64 {
    times
        .get(limit as usize - 1)
        .map_or(0., |t| (t + window - at).max(0.))
}

pub(crate) fn inspect(db: &Connection, tid: &str, limits: (u8, u32)) -> Result<Status> {
    evaluate(db, tid, limits, now()?)
}

pub(super) fn evaluate(
    db: &Connection,
    tid: &str,
    (session, global): (u8, u32),
    at: f64,
) -> Result<Status> {
    let mut status = Status::default();
    let mut all = Vec::new();
    let mut local = Vec::new();
    let mut chains = HashMap::<String, Vec<f64>>::new();
    let mut q = db.prepare_cached(
        "SELECT b.spent,s.thread=?1,s.root FROM native_wake_budget b
        LEFT JOIN wake_scope s USING(reservation) WHERE spent>?2 ORDER BY spent DESC",
    )?;
    let mut rows = q.query(params![tid, at - 3600.])?;
    while let Some(row) = rows.next()? {
        let t = row.get::<_, f64>(0)?;
        all.push(t);
        if row.get::<_, Option<bool>>(1)? == Some(true) {
            local.push(t);
        }
        if t > at - 600.
            && let Some(root) = row.get::<_, Option<String>>(2)?
        {
            chains.entry(root).or_default().push(t);
        }
    }
    status.session = local.len() as u32;
    status.global = all.len() as u32;
    if session == 0 || global == 0 {
        status.block("quota-disabled", 0.);
        return Ok(status);
    }
    let per = delay(&local, session.into(), 3600., at);
    let shared = delay(&all, global, 3600., at);
    let mut wait = per.max(shared);
    let budget_reason = if per >= shared {
        "quota-session"
    } else {
        "quota-global"
    };
    let mut reason = budget_reason;
    let mut earliest = f64::INFINITY;
    let mut pending = db.prepare_cached(
        "SELECT m.id,m.reply_to,m.eligible_at,m.ticket IS NULL
        FROM wake_candidates m JOIN active_sessions s ON m.recipient=s.id
        WHERE s.thread=? ORDER BY m.seq",
    )?;
    let mut rows = pending.query([tid])?;
    while let Some(row) = rows.next()? {
        let id: String = row.get(0)?;
        // Follow only parent links. UNION also terminates on malformed cycles.
        let root = if let Some(parent) = row.get::<_, Option<String>>(1)? {
            db.query_row(
                "WITH RECURSIVE lineage(id,parent) AS (
                SELECT id,reply_to FROM messages WHERE id=? UNION
                SELECT m.id,m.reply_to FROM messages m JOIN lineage l ON m.id=l.parent)
                SELECT id FROM lineage WHERE parent IS NULL",
                [parent],
                |r| r.get::<_, String>(0),
            )?
        } else {
            id.clone()
        };
        let chain = chains
            .get(&root)
            .map_or(0., |times| delay(times, 4, 600., at));
        let lease = row.get::<_, Option<f64>>(2)?.unwrap_or(0.) - at;
        let delay = chain.max(lease);
        if delay <= 0. {
            if wait == 0. {
                status.next = Some((id, root));
            }
            reason = budget_reason;
            earliest = 0.;
            break;
        }
        if delay < earliest {
            earliest = delay;
            if delay > wait {
                reason = if chain >= lease {
                    "quota-chain"
                } else if row.get::<_, bool>(3)? {
                    "quota-reminder"
                } else {
                    "quota-lease"
                };
            } else {
                reason = if per >= shared {
                    "quota-session"
                } else {
                    "quota-global"
                };
            }
        }
    }
    if earliest.is_finite() {
        wait = wait.max(earliest);
    }
    if wait > 0. {
        status.block(reason, wait);
    }
    Ok(status)
}

pub(crate) fn configured(db: &Connection, path: &std::path::Path) -> Result<(u8, u32)> {
    let fallback = super::cli::limits(&wake::home()?, path)?;
    effective(db, fallback, None)
}

pub(super) fn effective(
    db: &Connection,
    base: (u8, u32),
    cap: Option<(u8, u32)>,
) -> Result<(u8, u32)> {
    use rusqlite::OptionalExtension;
    if base.0 == 0 || base.0 > 10 || base.1 == 0 {
        return Ok((0, 0));
    }
    let limits = db
        .query_row(
            "SELECT session,global FROM wake_limits WHERE singleton=1",
            [],
            |r| Ok((r.get(0)?, r.get(1)?)),
        )
        .optional()?
        .unwrap_or(base);
    Ok(if let Some((s, g)) = cap {
        (limits.0.min(s), limits.1.min(g))
    } else {
        limits
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn fixture() -> Result<(tempfile::TempDir, Connection)> {
        let root = tempfile::tempdir()?;
        let db = crate::mail::open(&root.path().join("mail"))?;
        db.execute_batch(
            "INSERT INTO sessions VALUES('a','ta','a','','[]'),('b','tb','b','','[]')",
        )?;
        Ok((root, db))
    }
    fn send(db: &Connection, to: &str, parent: Option<&str>) -> Result<String> {
        let id = Uuid::new_v4().to_string();
        db.execute("INSERT INTO messages(id,request_id,sender,recipient,body,reply_to) VALUES(?1,?1,?2,?3,'test',?4)",params![id,if to=="a"{"b"}else{"a"},to,parent])?;
        Ok(id)
    }
    #[test]
    fn policy_switches_on_existing_connections_and_respects_ack() -> Result<()> {
        let (root, db) = fixture()?;
        let reader = open_database(&root.path().join("mail"))?;
        let id = send(&db, "a", None)?;
        db.execute(
            "UPDATE messages SET fetched_at=datetime(10000,'unixepoch') WHERE id=?",
            [&id],
        )?;
        assert!(evaluate(&reader, "ta", DEFAULT, 20000.)?.next.is_none());
        db.execute("INSERT INTO wake_policy VALUES(1,2,15)", [])?;
        assert_eq!(evaluate(&reader, "ta", DEFAULT, 10899.)?.seconds, 1);
        assert!(evaluate(&reader, "ta", DEFAULT, 10900.)?.next.is_some());
        let reply = send(&db, "b", Some(&id))?;
        db.execute(
            "UPDATE messages SET stored_at=datetime(11000,'unixepoch') WHERE id=?",
            [reply],
        )?;
        assert!(evaluate(&reader, "ta", DEFAULT, 20000.)?.next.is_none());
        db.execute("UPDATE wake_policy SET mode=3,minutes=60", [])?;
        assert_eq!(evaluate(&reader, "ta", DEFAULT, 14599.)?.seconds, 1);
        assert!(evaluate(&reader, "ta", DEFAULT, 14600.)?.next.is_some());
        crate::mail::review(
            &mut open_database(&root.path().join("mail"))?,
            "a",
            &id,
            false,
        )?;
        assert!(evaluate(&reader, "ta", DEFAULT, 20000.)?.next.is_none());
        Ok(())
    }
    #[test]
    fn fetched_and_replied_do_not_wake_after_reload() -> Result<()> {
        let (root, mut db) = fixture()?;
        let read = send(&db, "a", None)?;
        let replied = send(&db, "a", None)?;
        crate::mail::call(&mut db, "ta", "read_message", &json!({"message_id":read}))?;
        send(&db, "b", Some(&replied))?;
        drop(db);
        let mut db = open_database(&root.path().join("mail"))?;
        assert!(claim(&mut db, "ta", DEFAULT, None)?.is_none());
        assert_eq!(
            crate::channel::host_wakeup(&mut db, "ta", &json!({}))?,
            json!({})
        );
        assert!(inspect(&db, "ta", DEFAULT)?.next.is_none());
        let fresh = send(&db, "a", None)?;
        let lease = claim(&mut db, "ta", DEFAULT, None)?.unwrap();
        assert_eq!(lease.message, fresh);
        accepted(&db, lease)?;
        crate::mail::call(&mut db, "ta", "inbox", &json!({}))?;
        db.execute("UPDATE wakeups SET eligible_at=0", [])?;
        assert!(claim(&mut db, "ta", DEFAULT, None)?.is_none());
        assert_eq!(
            db.query_row("SELECT count(acked_at) FROM messages", [], |r| r
                .get::<_, usize>(0))?,
            0
        );
        Ok(())
    }
    #[test]
    fn explicit_reminder_is_once_across_windows_and_can_be_cancelled_by_ack() -> Result<()> {
        let (root, mut db) = fixture()?;
        let id = send(&db, "a", None)?;
        assert!(crate::mail::review(&mut db, "a", &id, false).is_err());
        let lease = claim(&mut db, "ta", DEFAULT, None)?.unwrap();
        crate::mail::call(&mut db, "ta", "read_message", &json!({"message_id":id}))?;
        assert!(crate::mail::review(&mut db, "b", &id, true).is_err());
        crate::mail::review(&mut db, "a", &id, true)?;
        assert!(claim(&mut db, "ta", DEFAULT, None)?.is_none());
        accepted(&db, lease)?;
        crate::mail::review(&mut db, "a", &id, true)?;
        let barrier = Arc::new(std::sync::Barrier::new(2));
        let workers: Vec<_> = (0..2)
            .map(|_| {
                let mut second = open_database(&root.path().join("mail")).unwrap();
                let barrier = barrier.clone();
                thread::spawn(move || {
                    barrier.wait();
                    claim(&mut second, "ta", DEFAULT, None).unwrap()
                })
            })
            .collect();
        let mut won: Vec<_> = workers
            .into_iter()
            .filter_map(|w| w.join().unwrap())
            .collect();
        assert_eq!(won.len(), 1);
        accepted(&db, won.pop().unwrap())?;
        db.execute("UPDATE wakeups SET eligible_at=0", [])?;
        assert!(claim(&mut db, "ta", DEFAULT, None)?.is_none());
        crate::mail::review(&mut db, "a", &id, true)?;
        crate::mail::review(&mut db, "a", &id, false)?;
        assert!(crate::mail::review(&mut db, "a", &id, true).is_err());
        assert_eq!(
            db.query_row("SELECT count(*) FROM manual_reminders", [], |r| r
                .get::<_, usize>(0))?,
            0
        );
        assert_eq!(
            db.query_row(
                "SELECT count(*) FROM mail_events WHERE kind='acked'",
                [],
                |r| r.get::<_, usize>(0)
            )?,
            2
        );
        Ok(())
    }
    #[test]
    fn local_global_recovery_and_legacy_writer() -> Result<()> {
        let (root, mut first) = fixture()?;
        let mut other = open_database(&root.path().join("mail"))?;
        for to in ["a", "a", "b", "b"] {
            send(&first, to, None)?;
        }
        let l = (1, 3);
        first.execute(
            "INSERT INTO native_wake_budget VALUES('legacy',?)",
            [now()?],
        )?;
        assert!(claim(&mut first, "ta", l, None)?.is_some());
        assert!(claim(&mut other, "ta", l, None)?.is_none());
        let q = inspect(&other, "ta", l)?;
        assert_eq!(
            (q.reason, q.session, q.global),
            (Some("quota-session"), 1, 2)
        );
        assert!((3590..=3600).contains(&q.seconds));
        assert!(claim(&mut first, "tb", l, None)?.is_some());
        assert_eq!(inspect(&other, "ta", (10, 3))?.reason, Some("quota-global"));
        assert!(claim(&mut other, "ta", (10, 3), None)?.is_none());
        other.execute("UPDATE native_wake_budget SET spent=spent-3601", [])?;
        assert!(claim(&mut other, "ta", l, None)?.is_some());
        assert_eq!(inspect(&first, "tb", l)?.session, 0);
        Ok(())
    }

    #[test]
    fn chain_cools_without_blocking_unrelated_mail() -> Result<()> {
        let (_root, mut db) = fixture()?;
        let mut parent: Option<String> = None;
        for to in ["a", "b", "a", "b"] {
            let id = send(&db, to, parent.as_deref())?;
            let lease = claim(&mut db, &format!("t{to}"), DEFAULT, None)?.unwrap();
            assert_eq!(id, lease.message);
            accepted(&db, lease)?;
            db.execute(
                "UPDATE messages SET acked_at=CURRENT_TIMESTAMP WHERE id=?",
                [&id],
            )?;
            parent = Some(id);
        }
        let pending = send(&db, "a", parent.as_deref())?;
        let q = inspect(&db, "ta", DEFAULT)?;
        assert_eq!(q.reason, Some("quota-chain"));
        assert!((590..=600).contains(&q.seconds));
        assert!(claim(&mut db, "ta", DEFAULT, None)?.is_none());
        let fresh = send(&db, "a", None)?;
        assert_eq!(claim(&mut db, "ta", DEFAULT, None)?.unwrap().message, fresh);
        db.execute("UPDATE native_wake_budget SET spent=spent-601", [])?;
        assert_eq!(
            claim(&mut db, "ta", DEFAULT, None)?.unwrap().message,
            pending
        );
        Ok(())
    }

    #[test]
    fn hot_changes_disable_caps_and_lowered_limits() -> Result<()> {
        let (_root, mut db) = fixture()?;
        send(&db, "a", None)?;
        db.execute("INSERT INTO wake_limits VALUES(1,0,60)", [])?;
        assert!(claim(&mut db, "ta", DEFAULT, None)?.is_none());
        db.execute("UPDATE wake_limits SET session=10", [])?;
        assert_eq!(effective(&db, (2, 3), None)?, DEFAULT);
        assert_eq!(effective(&db, DEFAULT, Some((1, 5)))?, (1, 5));
        assert_eq!(effective(&db, (0, 3), None)?, (0, 0));
        assert_eq!(delay(&[3400., 3000., 500.], 2, 3600., 4000.), 2600.);
        let lease = claim(&mut db, "ta", DEFAULT, None)?.unwrap();
        assert_eq!(inspect(&db, "ta", DEFAULT)?.reason, Some("quota-lease"));
        accepted(&db, lease)?;
        assert_eq!(inspect(&db, "ta", DEFAULT)?.reason, Some("quota-reminder"));
        Ok(())
    }
}
