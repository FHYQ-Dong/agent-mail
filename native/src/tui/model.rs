use anyhow::Result;
use rusqlite::{Connection, OpenFlags};
use std::{path::Path, time::Duration};

pub(super) fn clean(s: &str) -> String {
    s.chars()
        .filter(|&c| {
            c == '\n'
                || (!c.is_control() && !matches!(c,'\u{202a}'..='\u{202e}'|'\u{2066}'..='\u{2069}'))
        })
        .collect()
}
fn single(s: &str) -> String {
    clean(s).replace('\n', " ")
}
pub(super) struct Mailbox {
    pub id: String,
    pub title: String,
    pub project: String,
    pub tags: String,
    pub unread: u64,
    pub remote: bool,
    pub thread: String,
    pub host: &'static str,
    pub presence: &'static str,
    pub codex: bool,
    pub quota: Option<crate::wake_bridge::quota::Status>,
    pub wake: &'static str,
}
pub(super) struct Letter {
    pub id: String,
    pub replied: bool,
    pub queued: bool,
    pub seq: i64,
    pub time: String,
    pub peer: String,
    pub body: String,
    pub incoming: bool,
    pub state: &'static str,
}
pub(super) struct Model {
    pub limits: Option<(u8, u32)>,
    pub boxes: Vec<Mailbox>,
    pub letters: Vec<Letter>,
    pub focus: usize,
    pub letter: usize,
    pub scroll: u16,
    pub query: String,
    pub removed: bool,
    pub policy: (u8, u16),
    pub pending_only: bool,
    pub online_only: bool,
    pub peer_count: i64,
    acl: std::path::PathBuf,
    db: Connection,
}
impl Model {
    pub fn new(path: &Path) -> Result<Self> {
        let db = Connection::open_with_flags(path, OpenFlags::SQLITE_OPEN_READ_ONLY)?;
        db.busy_timeout(Duration::from_millis(500))?;
        let mut model = Self {
            limits: None,
            boxes: vec![],
            letters: vec![],
            query: String::new(),
            removed: false,
            policy: (1, 30),
            pending_only: false,
            online_only: false,
            focus: 0,
            letter: 0,
            scroll: 0,
            peer_count: 0,
            acl: path.with_extension("sqlite3.wake.json"),
            db,
        };
        model.refresh()?;
        Ok(model)
    }
    pub fn refresh(&mut self) -> Result<()> {
        let old = self.boxes.get(self.focus).map(|m| m.id.clone());
        let linked = self.db.table_exists(None, "sync_links")?;
        self.limits = self
            .db
            .path()
            .and_then(|p| crate::wake_bridge::quota::configured(&self.db, Path::new(p)).ok());
        self.policy=self.db.query_row("SELECT COALESCE(mode,1),COALESCE(minutes,30) FROM (SELECT 1) LEFT JOIN wake_policy ON singleton=1",[],|r|Ok((r.get(0)?,r.get(1)?)))?;
        let grants = crate::wake::grants(&self.acl);
        let mut sql="SELECT id,thread,title,project,tags,(SELECT count(*) FROM messages WHERE recipient=sessions.id AND fetched_at IS NULL AND acked_at IS NULL) FROM sessions".to_string();
        if self.removed {
            sql.push_str(" WHERE id IN (SELECT box FROM unregistered_mailboxes)");
        } else {
            sql.push_str(" WHERE id NOT IN (SELECT box FROM unregistered_mailboxes)");
            if linked {
                sql.push_str(" AND (NOT EXISTS(SELECT 1 FROM sync_peers WHERE box=sessions.id) OR EXISTS(SELECT 1 FROM sync_links WHERE remote=sessions.id AND enabled=1))");
            }
        }
        if linked {
            self.peer_count =
                self.db
                    .query_row("SELECT count(*) FROM sync_links WHERE enabled=1", [], |r| {
                        r.get(0)
                    })?;
        }
        let query = self.query.to_lowercase();
        let hosts = crate::presence::Snapshot::wake_hosts(&self.db);
        let snapshot = crate::presence::Snapshot::read(&self.db);
        let mut boxes = vec![];
        let mut stmt = self.db.prepare(&(sql + " ORDER BY title,id"))?;
        let mut rows = stmt.query([])?;
        while let Some(r) = rows.next()? {
            let id: String = r.get(0)?;
            let thread: String = r.get(1)?;
            let presence = snapshot.state(&thread);
            if self.online_only && !crate::presence::online(presence) {
                continue;
            }
            let title = single(&r.get::<_, String>(2)?);
            let project = single(&r.get::<_, String>(3)?);
            let tags =
                single(&serde_json::from_str::<Vec<String>>(&r.get::<_, String>(4)?)?.join(", "));
            if [&id, &title, &project, &tags, &thread]
                .iter()
                .any(|v| v.to_lowercase().contains(&query))
            {
                boxes.push(Mailbox {
                    id,
                    title,
                    project,
                    tags,
                    unread: if thread.starts_with("remote/") {
                        0
                    } else {
                        r.get(5)?
                    },
                    thread: single(&thread),
                    host: hosts.state(&thread),
                    presence,
                    remote: thread.starts_with("remote/"),
                    codex: crate::wake::valid_uuid(&thread),
                    quota: if !self.removed && crate::wake::valid_uuid(&thread) {
                        self.limits.and_then(|l| {
                            crate::wake_bridge::quota::inspect(&self.db, &thread, l).ok()
                        })
                    } else {
                        None
                    },
                    wake: match &grants {
                        Err(_) => "wake-unknown",
                        Ok(g) if g.contains(&thread) => "wake-yes",
                        Ok(_) => "wake-no",
                    },
                })
            }
        }
        drop(rows);
        drop(stmt);
        self.focus = boxes
            .iter()
            .position(|b| Some(&b.id) == old.as_ref())
            .unwrap_or(0);
        if boxes.get(self.focus).map(|m| &m.id) != old.as_ref() {
            self.letter = 0;
            self.scroll = 0;
            self.letters.clear()
        }
        self.boxes = boxes;
        self.load_letters()
    }
    pub fn select(&mut self, idx: usize) -> Result<()> {
        self.focus = idx;
        self.letter = 0;
        self.scroll = 0;
        self.letters.clear();
        self.load_letters()
    }
    pub(super) fn load_letters(&mut self) -> Result<()> {
        let Some(m) = self.boxes.get(self.focus) else {
            self.letters.clear();
            return Ok(());
        };
        let mut q=self.db.prepare("SELECT m.seq,m.stored_at,p.title,m.body,m.recipient=?1,m.acked_at IS NOT NULL,m.fetched_at IS NOT NULL,m.id,
            EXISTS(SELECT 1 FROM messages a WHERE a.reply_to=m.id AND a.sender=m.recipient),
            EXISTS(SELECT 1 FROM manual_reminders r WHERE r.message_id=m.id)
            FROM messages m JOIN sessions p ON p.id=CASE WHEN m.sender=?1 THEN m.recipient ELSE m.sender END
            WHERE (m.sender=?1 OR m.recipient=?1) AND
            (NOT ?2 OR (m.recipient=?1 AND m.fetched_at IS NOT NULL AND m.acked_at IS NULL))
            ORDER BY m.seq DESC LIMIT CASE WHEN ?2 THEN -1 ELSE 100 END")?;
        let previous = self.letters.get(self.letter).map(|msg| msg.seq);
        self.letters = q
            .query_map(rusqlite::params![m.id, self.pending_only], |r| {
                Ok(Letter {
                    id: r.get(7)?,
                    replied: r.get(8)?,
                    queued: r.get(9)?,
                    seq: r.get(0)?,
                    time: r.get(1)?,
                    peer: single(&r.get::<_, String>(2)?),
                    body: clean(&r.get::<_, String>(3)?),
                    incoming: r.get(4)?,
                    state: if r.get(5)? {
                        "acked"
                    } else if r.get(6)? {
                        "read"
                    } else {
                        "new"
                    },
                })
            })?
            .collect::<rusqlite::Result<Vec<_>>>()?;
        self.letter = self
            .letters
            .iter()
            .position(|msg| Some(msg.seq) == previous)
            .unwrap_or(0);
        Ok(())
    }
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn inspection_does_not_fetch_and_filter_keeps_local_identity() {
        let dir = tempfile::tempdir().unwrap();
        let db = dir.path().join("test.sqlite");
        let writer = crate::mail::open(&db).unwrap();
        writer.execute_batch("INSERT INTO sessions VALUES('a','remote/a','alice','remote','[]'),('b','00000000-0000-4000-8000-000000000001','bob','lab','[]');
        INSERT INTO messages(id,sender,recipient,body,request_id) VALUES('msg','a','b','hello','req');").unwrap();
        let mut m = Model::new(&db).unwrap();
        m.select(1).unwrap();
        assert!(m.boxes[1].codex && m.letters[0].incoming);
        m.query = "LAB".into();
        m.refresh().unwrap();
        assert_eq!(m.boxes.len(), 1);
        assert_eq!(m.boxes[0].unread, 1);
        assert_eq!(m.boxes[0].wake, "wake-yes");
        std::fs::write(&m.acl, "invalid").unwrap();
        m.refresh().unwrap();
        assert_eq!(m.boxes[0].wake, "wake-unknown");
        std::fs::write(&m.acl, r#"["00000000-0000-4000-8000-000000000001"]"#).unwrap();
        m.refresh().unwrap();
        assert_eq!(m.boxes[0].wake, "wake-yes");
        assert_eq!(m.letters[0].state, "new");
        assert!(m.db.execute("DELETE FROM messages", []).is_err());
        assert!(
            writer
                .query_row(
                    "SELECT fetched_at IS NULL AND acked_at IS NULL FROM messages",
                    [],
                    |r| r.get::<_, bool>(0)
                )
                .unwrap()
        );
        assert_eq!(clean("\x1b[31mhello\x07\u{202e}"), "[31mhello");
    }
}
