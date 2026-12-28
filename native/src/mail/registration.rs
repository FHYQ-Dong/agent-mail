//! User-only, reversible removal. Session IDs remain valid history references.
use super::*;
use crate::wake;

#[derive(clap::Subcommand)]
pub(crate) enum Action {
    /// Unregister one local mailbox and revoke its wake grant. History is retained.
    Remove {
        /// Exact mailbox UUID from agent-mail sessions
        mailbox: String,
        /// Apply after reviewing the preview
        #[arg(long)]
        yes: bool,
    },
    /// List unregistered local mailbox IDs and titles
    Removed,
    /// Restore a local mailbox without restoring individual grants
    Restore {
        mailbox: String,
        #[arg(long)]
        yes: bool,
    },
}

pub(crate) fn manage(path: &Path, db: &mut Connection, action: Action) -> Result<()> {
    let (id, remove, yes) = match action {
        Action::Removed => {
            let removed = rows(
                db,
                "SELECT s.id AS mailbox_id,s.title,s.project,r.removed_at
                FROM sessions s JOIN unregistered_mailboxes r ON r.box=s.id ORDER BY s.title,s.id",
                [],
            )?;
            println!("{}", json!({"removed": removed}));
            return Ok(());
        }
        Action::Remove { mailbox, yes } => (mailbox, true, yes),
        Action::Restore { mailbox, yes } => (mailbox, false, yes),
    };
    ensure!(wake::valid_uuid(&id), "Use an exact local mailbox UUID");
    let tx = db.transaction_with_behavior(TransactionBehavior::Immediate)?;
    let (thread, title, removed): (String, String, bool) = tx.query_row(
        "SELECT thread,title,EXISTS(SELECT 1 FROM unregistered_mailboxes WHERE box=?1)
         FROM sessions WHERE id=?1",
        [&id],
        |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)),
    )?;
    ensure!(
        !thread.starts_with("remote/")
            && (!tx.table_exists(None, "sync_peers")?
                || !tx.query_row(
                    "SELECT EXISTS(SELECT 1 FROM sync_peers WHERE box=?)",
                    [&id],
                    |r| r.get::<_, bool>(0)
                )?),
        "Only the owning device can unregister a mailbox"
    );
    ensure!(remove != removed, "Mailbox already in requested state");
    let operation = if remove { "remove" } else { "restore" };
    if !yes {
        println!(
            "{}",
            json!({"preview":operation,"mailbox_id":id,"title":title})
        );
        println!(
            "History is retained. Removal stops delivery and clears wake and individual sharing grants. Restored mailboxes are included in share-all policies. Add --yes to apply."
        );
        return Ok(());
    }
    if remove {
        tx.execute("INSERT INTO unregistered_mailboxes(box) VALUES(?)", [&id])?;
        unshare(&tx, &id)?;
    } else {
        tx.execute("DELETE FROM unregistered_mailboxes WHERE box=?", [&id])?;
    }
    // Serialize with wake allow/deny, and fail closed if the database commit fails.
    if wake::supported(&thread) {
        let file = wake::acl(path);
        let mut grants = wake::grants(&file)?;
        grants.overrides.insert(thread.clone(), false);
        grants.save(&file)?;
    }
    tx.commit()?;
    println!(
        "{}",
        json!({"action":operation,"mailbox_id":id,"title":title})
    );
    Ok(())
}

fn unshare(db: &Connection, id: &str) -> Result<()> {
    if !db.table_exists(None, "sync_links")? {
        return Ok(());
    }
    if db.table_exists(None, "sync_devices")? {
        // Invalidate prepared directories as well. Explicit lists must lose the
        // ID or the next sync would reject the entire device policy.
        db.execute(
            "UPDATE sync_devices SET
          policy=CASE WHEN policy='\"*\"' THEN policy
            ELSE (SELECT json_group_array(value) FROM json_each(policy) WHERE value<>?1) END,
          digest=NULL, delivery=NULL, packet=NULL, refresh=0
          WHERE policy='\"*\"' OR EXISTS(SELECT 1 FROM json_each(policy) WHERE value=?1)",
            [id],
        )?;
    }
    if db.table_exists(None, "sync_auto")? {
        db.execute(
            "DELETE FROM sync_links WHERE local=?1 AND remote IN
            (SELECT remote FROM sync_auto WHERE local=?1)",
            [id],
        )?;
        db.execute("DELETE FROM sync_auto WHERE local=?", [id])?;
    }
    db.execute("UPDATE sync_links SET enabled=0 WHERE local=?", [id])?;
    if db.table_exists(None, "sync_out")? {
        db.execute(
            "UPDATE sync_out SET sent=-1 WHERE sent=0 AND message IN
            (SELECT id FROM messages WHERE sender=?1 OR recipient=?1)",
            [id],
        )?;
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn removal_preserves_history_and_rejects_tools_until_user_restore() -> Result<()> {
        let tmp = tempfile::tempdir()?;
        let path = tmp.path().join("mail.sqlite3");
        let mut db = open(&path)?;
        let a = Uuid::new_v4().to_string();
        let b = Uuid::new_v4().to_string();
        let sender = ensure_mailbox(&db, &a, "same")?;
        let id = ensure_mailbox(&db, &b, "same")?;
        let acl = wake::acl(&path);
        wake::save_grants(&acl, &[a.clone(), b.clone()].into_iter().collect())?;
        let request = json!({"target":id,"body":"fixture","request_id":"original"});
        let mid = call(&mut db, &a, "send_message", &request)?;
        let remove = |yes| Action::Remove {
            mailbox: id.clone(),
            yes,
        };
        manage(&path, &mut db, remove(false))?;
        assert_eq!(sessions(&db, "")?["sessions"].as_array().unwrap().len(), 2);
        manage(&path, &mut db, remove(true))?;
        assert_eq!(sessions(&db, "")?["sessions"][0]["mailbox_id"], sender);
        assert_eq!(sessions(&db, "")?["sessions"].as_array().unwrap().len(), 1);
        assert!(wake::grants(&acl)?.contains(&a));
        assert!(!wake::grants(&acl)?.contains(&b));
        assert!(call(&mut db, &b, "register_session", &json!({"title":"revive"})).is_err());
        assert!(
            call(
                &mut db,
                &b,
                "host_timeline",
                &json!({"title":"x","turn":"y"})
            )
            .is_err()
        );
        assert!(call(&mut db, &b, "read_message", &mid).is_err());
        assert!(
            call(
                &mut db,
                &b,
                "send_message",
                &json!({"target":sender,"body":"blocked","request_id":"b"})
            )
            .is_err()
        );
        assert!(
            call(
                &mut db,
                &a,
                "send_message",
                &json!({"target":id,"body":"blocked","request_id":"a"})
            )
            .is_err()
        );
        assert_eq!(call(&mut db, &b, "host_wakeup", &json!({}))?, json!({}));
        let history = call(&mut db, &a, "message_history", &json!({}))?;
        assert_eq!(history["messages"][0]["peer_title"], "same");
        assert!(history["messages"][0]["fetched_at"].is_null());
        manage(
            &path,
            &mut db,
            Action::Restore {
                mailbox: id.clone(),
                yes: true,
            },
        )?;
        assert_eq!(ensure_mailbox(&db, &b, "new")?, id);
        assert!(!wake::grants(&acl)?.contains(&b));
        assert_eq!(
            call(&mut db, &b, "read_message", &mid)?["message"]["body"],
            "fixture"
        );
        Ok(())
    }

    #[test]
    fn only_local_removal_retires_routes_and_invalidates_pending_directory() -> Result<()> {
        let tmp = tempfile::tempdir()?;
        let path = tmp.path().join("mail.sqlite3");
        let mut db = open(&path)?;
        db.execute_batch(include_str!("../sync.sql"))?;
        let a = ensure_mailbox(&db, "deepseek:a", "a")?;
        let b = ensure_mailbox(&db, "claude-code:b", "b")?;
        let r = ensure_mailbox(&db, "remote/c", "c")?;
        db.execute("INSERT INTO sync_peers VALUES(?,'peer','{}')", [&r])?;
        for (k, v) in [
            ("both", json!([a, b])),
            ("only", json!([a])),
            ("all", json!("*")),
        ] {
            db.execute(
                "INSERT INTO sync_devices(device,policy,enabled,packet) VALUES(?,?,1,'old')",
                params![k, v.to_string()],
            )?;
        }
        for local in [&a, &b] {
            db.execute("INSERT INTO sync_links VALUES(?,?,1)", [local, &r])?;
            db.execute("INSERT INTO sync_auto VALUES(?,?)", [local, &r])?;
        }
        call(
            &mut db,
            "deepseek:a",
            "send_message",
            &json!({"target":r,"body":"test","request_id":"1"}),
        )?;
        assert!(
            manage(
                &path,
                &mut db,
                Action::Remove {
                    mailbox: r,
                    yes: true
                }
            )
            .is_err()
        );
        manage(
            &path,
            &mut db,
            Action::Remove {
                mailbox: a,
                yes: true,
            },
        )?;
        let policy = |name| {
            db.query_row(
                "SELECT policy FROM sync_devices WHERE enabled=1 AND packet IS NULL AND device=?",
                [name],
                |r| r.get::<_, String>(0),
            )
        };
        assert_eq!(policy("both")?, json!([b]).to_string());
        assert_eq!(policy("only")?, "[]");
        assert_eq!(policy("all")?, json!("*").to_string());
        assert_eq!(
            db.query_row("SELECT local FROM sync_links WHERE enabled=1", [], |r| {
                r.get::<_, String>(0)
            })?,
            b
        );
        assert_eq!(
            db.query_row("SELECT sent FROM sync_out", [], |r| r.get::<_, i64>(0))?,
            -1
        );
        Ok(())
    }
}
