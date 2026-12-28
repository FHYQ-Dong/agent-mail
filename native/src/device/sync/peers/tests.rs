use super::*;

#[test]
fn comparison_is_symmetric_and_bound_to_both_tenant_cards() -> Result<()> {
    let a = directory::public_card(&[1; 64], "Example")?;
    let b = directory::public_card(&[2; 64], "Example")?;
    let c = directory::public_card(&[3; 64], "Example")?;
    let code = compare_code(&a, &b);
    assert_eq!(code.len(), 39);
    assert_eq!(code, compare_code(&b, &a));
    assert_ne!(code, compare_code(&c, &b));
    assert_ne!(
        code,
        compare_code(&a, &directory::public_card(&[2; 64], "Other")?)
    );
    Ok(())
}

#[test]
fn discovery_checks_owner_and_ids_not_display_names() -> Result<()> {
    let db = Connection::open_in_memory()?;
    let owner = profile::Enrollment {
        id: "0".repeat(32),
        tenant: "Test".into(),
        url: DEFAULT_URL.into(),
        paused: false,
    };
    let first = json!({"device":"a".repeat(32),"name":"Work","incoming":false,"outgoing":false,"published":true});
    let mut data = json!({"tenant":"Test","device":owner.id,"devices":[first,first]});
    assert!(device_list(&data, &owner, &db).is_err());
    data["devices"][1]["device"] = json!("b".repeat(32));
    data["devices"][1]["incoming"] = json!(true);
    let peers = device_list(&data, &owner, &db)?;
    assert_eq!(peers.len(), 2);
    assert!(peers[0].incoming && !peers[0].trusted);
    assert!(!db.table_exists(None, "sync_devices")?);
    for bad in [json!(owner.id), json!("bad"), json!("C".repeat(32))] {
        let mut copy = data.clone();
        copy["devices"][0]["device"] = bad;
        assert!(device_list(&copy, &owner, &db).is_err());
    }
    data["tenant"] = json!("Different");
    assert!(device_list(&data, &owner, &db).is_err());
    data["tenant"] = json!(owner.tenant);
    data["devices"][0]["name"] = json!("Spoof\u{202e}");
    assert!(device_list(&data, &owner, &db).is_err());
    Ok(())
}

#[test]
fn no_network_or_new_identity_before_enrollment() -> Result<()> {
    let tmp = tempfile::tempdir()?;
    let path = tmp.path().join("mail.sqlite3");
    assert!(discover(&path).is_err());
    assert_eq!(fs::read_dir(tmp.path())?.count(), 0);
    Ok(())
}

fn add_box(db: &Connection, title: &str) -> Result<String> {
    let id = Uuid::new_v4().to_string();
    db.execute(
        "INSERT INTO sessions VALUES(?1,?1,?2,'','[]')",
        params![id, title],
    )?;
    Ok(id)
}

#[test]
fn grant_rechecks_mailboxes_and_never_defaults_to_all() -> Result<()> {
    let dir = tempfile::tempdir()?;
    let db = crate::mail::open(&dir.path().join("test.db"))?;
    db.execute_batch(include_str!("../../../sync.sql"))?;
    let one = add_box(&db, "Same")?;
    let two = add_box(&db, "Same")?;
    let hidden = add_box(&db, "Remote")?;
    db.execute("INSERT INTO sync_peers VALUES(?,'other','{}')", [&hidden])?;
    let raw = [1; 64];
    let local = directory::public_card(&raw, "Example")?;
    let remote = directory::public_card(&[2; 64], "Example")?;
    let peer = Peer {
        id: identity(&remote)?,
        name: "Example".into(),
        published: true,
        incoming: true,
        outgoing: true,
        trusted: false,
    };
    let mut offer = Offer {
        peer,
        local: identity(&local)?,
        tenant: "Example".into(),
        code: compare_code(&local, &remote),
        mailboxes: local_boxes(&db)?,
        scope: Scope::Selected(vec![]),
    };
    assert_eq!(offer.mailboxes.len(), 2);
    for ids in [vec![], vec![hidden], vec!["title:Same".into()]] {
        assert!(grant(&db, &raw, &offer, Scope::Selected(ids), remote.clone()).is_err());
    }
    assert_eq!(current_scope(&db, &offer.peer.id)?, None);
    let selected = Scope::Selected(vec![one]);
    grant(&db, &raw, &offer, selected.clone(), remote.clone())?;
    assert_eq!(current_scope(&db, &offer.peer.id)?, Some(selected.clone()));
    assert!(grant(&db, &raw, &offer, Scope::All, remote.clone()).is_err());
    offer.peer.trusted = true;
    offer.scope = selected.clone();
    db.execute("UPDATE sessions SET title='Renamed' WHERE id=?", [two])?;
    assert!(grant(&db, &raw, &offer, Scope::All, remote).is_err());
    assert_eq!(current_scope(&db, &offer.peer.id)?, Some(selected));
    Ok(())
}

#[test]
#[ignore = "Run via worker.pairing_probe with two disposable enrolled devices"]
fn isolated_peer_roundtrip() -> Result<()> {
    let root = PathBuf::from(std::env::var("AGENT_MAIL_PROBE_ROOT")?);
    let a = root.join("a/agent-mail.sqlite3");
    let b = root.join("b/agent-mail.sqlite3");
    for path in [&a, &b] {
        let acct = Account::load(path)?;
        ensure!(
            acct.owner.url.starts_with("http://127.0.0.1:") && acct.owner.tenant == "Probe",
            "Requires isolated local Worker"
        );
    }
    let mut left = crate::mail::open(&a)?;
    let right = crate::mail::open(&b)?;
    let one = add_box(&left, "A")?;
    add_box(&left, "Private")?;
    let two = add_box(&right, "B")?;
    let peer = discover(&a)?.remove(0);
    assert!(!peer.published && !peer.trusted);
    assert!(prepare(&a, &peer)?.is_none());
    let other = discover(&b)?.remove(0);
    assert!(other.incoming && other.published);
    let ob = prepare(&b, &other)?.unwrap();
    let oa = prepare(&a, &peer)?.unwrap();
    assert_eq!(oa.code, ob.code);
    let mut changed = oa.clone();
    changed.code.clear();
    assert!(confirm(&a, &changed, Scope::All).is_err());
    assert!(!discover(&a)?[0].trusted);
    assert_eq!(
        confirm(&a, &oa, Scope::Selected(vec![one.clone()]))?,
        Outcome::Synced
    );
    let sync = |path: &Path| {
        crate::device::run(
            path,
            Action::Sync {
                watch: false,
                retry_rejected: false,
            },
        )
    };
    sync(&b)?;
    let count = |db: &Connection, sql: &str| db.query_row(sql, [], |r| r.get::<_, i64>(0));
    assert_eq!(count(&right, "SELECT count(*) FROM sync_rejected")?, 1);
    let guard = crate::daemon::acquire(&b)?;
    assert_eq!(confirm(&b, &ob, Scope::All)?, Outcome::Background);
    drop(guard);
    assert_eq!(count(&right, "SELECT count(*) FROM sync_rejected")?, 0);
    sync(&b)?;
    sync(&a)?;
    assert_eq!(
        count(
            &right,
            "SELECT count(*) FROM sessions WHERE title='Private'"
        )?,
        0
    );
    assert_eq!(
        count(&left, "SELECT count(*) FROM sync_links WHERE enabled=1")?,
        1
    );
    assert!(discover(&a)?[0].trusted);
    let msg = Uuid::new_v4().to_string();
    left.execute(
        "INSERT INTO messages(id,sender,recipient,body,request_id) VALUES(?,?,?,'test','probe')",
        params![msg, one, two],
    )?;
    sync(&a)?;
    sync(&b)?;
    assert_eq!(
        count(&right, "SELECT count(*) FROM messages WHERE body='test'")?,
        1
    );
    right.execute("INSERT INTO messages(id,sender,recipient,body,request_id,reply_to) VALUES(?,?,?,'ok','reply',?)",params![Uuid::new_v4().to_string(),two,one,msg])?;
    sync(&b)?;
    sync(&a)?;
    assert_eq!(
        count(
            &left,
            "SELECT count(*) FROM messages WHERE body='ok' AND reply_to IS NOT NULL"
        )?,
        1
    );
    use crate::mail::registration::{Action as Registration, manage};
    let visible = |db: &Connection, id: &str| -> Result<bool> {
        Ok(crate::mail::sessions(db, "")?["sessions"]
            .as_array()
            .unwrap()
            .iter()
            .any(|s| s["mailbox_id"] == id))
    };
    assert!(visible(&right, &one)?);
    manage(
        &a,
        &mut left,
        Registration::Remove {
            mailbox: one.clone(),
            yes: true,
        },
    )?;
    sync(&a)?;
    sync(&b)?;
    assert!(!visible(&left, &one)? && !visible(&right, &one)?);
    assert!(discover(&a)?[0].trusted);
    assert!(right.execute(
        "INSERT INTO messages(id,sender,recipient,body,request_id) VALUES(?,?,?,'blocked','late')",
        params![Uuid::new_v4().to_string(),two,one],
    ).is_err());
    for db in [&left, &right] {
        assert_eq!(count(db, "SELECT count(*) FROM messages")?, 2);
    }
    manage(
        &a,
        &mut left,
        Registration::Restore {
            mailbox: one.clone(),
            yes: true,
        },
    )?;
    sync(&a)?;
    sync(&b)?;
    assert!(visible(&left, &one)? && !visible(&right, &one)?);
    Ok(())
}
