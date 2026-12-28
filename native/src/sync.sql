CREATE TABLE IF NOT EXISTS sync_owner(
        singleton INTEGER PRIMARY KEY CHECK(singleton=1), tenant TEXT, device TEXT);
CREATE TABLE IF NOT EXISTS sync_peers(
        box TEXT PRIMARY KEY REFERENCES sessions(id), device TEXT, card TEXT);
CREATE TABLE IF NOT EXISTS sync_links(
        local TEXT REFERENCES sessions(id), remote TEXT REFERENCES sync_peers(box),
        enabled INTEGER NOT NULL, PRIMARY KEY(local,remote));
CREATE TABLE IF NOT EXISTS sync_out(
        message TEXT REFERENCES messages(id), kind TEXT, delivery TEXT UNIQUE, packet TEXT,
        sent INTEGER DEFAULT 0, PRIMARY KEY(message,kind));
CREATE TABLE IF NOT EXISTS sync_seen(
        sender TEXT, delivery TEXT, PRIMARY KEY(sender,delivery));
CREATE TABLE IF NOT EXISTS sync_rejected(
        sender TEXT, delivery TEXT, packet TEXT, PRIMARY KEY(sender,delivery));
CREATE TRIGGER IF NOT EXISTS sync_message AFTER INSERT ON messages
        WHEN EXISTS(SELECT 1 FROM sync_peers WHERE box=NEW.recipient)
        BEGIN
            SELECT CASE WHEN NOT EXISTS(SELECT 1 FROM sync_links
                WHERE local=NEW.sender AND remote=NEW.recipient AND enabled=1)
                THEN RAISE(ABORT, 'Mailbox pair not authorized') END;
            SELECT CASE WHEN length(CAST(NEW.body AS BLOB))>16384
                THEN RAISE(ABORT, 'Remote body exceeds 16 KiB') END;
            INSERT INTO sync_out(message,kind) VALUES(NEW.id,'message');
        END;
CREATE TRIGGER IF NOT EXISTS sync_ack AFTER UPDATE OF acked_at ON messages
        WHEN OLD.acked_at IS NULL AND NEW.acked_at IS NOT NULL AND
            EXISTS(SELECT 1 FROM sync_peers WHERE box=NEW.sender)
        BEGIN
            INSERT INTO sync_out(message,kind) VALUES(NEW.id,'ack');
        END;
CREATE TABLE IF NOT EXISTS sync_labels(
        device TEXT PRIMARY KEY REFERENCES sync_devices(device), label TEXT, normalized TEXT UNIQUE);
CREATE TABLE IF NOT EXISTS sync_deferred(
        sender TEXT, delivery TEXT, packet TEXT, revision INTEGER, expires INTEGER,
        PRIMARY KEY(sender,delivery));
CREATE TABLE IF NOT EXISTS sync_devices(
        device TEXT PRIMARY KEY, card TEXT, policy TEXT, enabled INTEGER,
        revision INTEGER DEFAULT 0, received INTEGER DEFAULT 0,
        digest TEXT, refresh INTEGER, delivery TEXT UNIQUE, packet TEXT,
        advertised TEXT DEFAULT '[]');
CREATE TABLE IF NOT EXISTS sync_presence(
        device TEXT PRIMARY KEY, revision INTEGER NOT NULL, issued INTEGER NOT NULL, states TEXT NOT NULL);
CREATE TRIGGER IF NOT EXISTS clear_presence AFTER UPDATE OF enabled ON sync_devices
    WHEN NEW.enabled<>1 BEGIN DELETE FROM sync_presence WHERE device=NEW.device; END;
CREATE TABLE IF NOT EXISTS sync_auto(
        local TEXT, remote TEXT, PRIMARY KEY(local,remote));
CREATE TABLE IF NOT EXISTS sync_names(box TEXT PRIMARY KEY);
