CREATE TABLE mail_events(
        owner TEXT NOT NULL REFERENCES sessions(id),
        position INTEGER NOT NULL,
        kind TEXT NOT NULL,
        message_id TEXT REFERENCES messages(id),
        PRIMARY KEY(owner,position)) WITHOUT ROWID;
INSERT INTO mail_events
        SELECT sender,seq,'snapshot',id FROM messages
        UNION ALL SELECT recipient,seq,'snapshot',id FROM messages WHERE sender<>recipient;
CREATE TRIGGER mail_created AFTER INSERT ON messages
            BEGIN
                INSERT INTO mail_events
                SELECT owner, COALESCE((SELECT MAX(position) FROM mail_events e
                                        WHERE e.owner=peers.owner),0)+1, 'created', NEW.id
                FROM (SELECT NEW.sender AS owner UNION SELECT NEW.recipient) peers;
            END;
CREATE TRIGGER mail_fetched AFTER UPDATE OF fetched_at ON messages WHEN OLD.fetched_at IS NULL AND NEW.fetched_at IS NOT NULL
            BEGIN
                INSERT INTO mail_events
                SELECT owner, COALESCE((SELECT MAX(position) FROM mail_events e
                                        WHERE e.owner=peers.owner),0)+1, 'fetched', NEW.id
                FROM (SELECT NEW.sender AS owner UNION SELECT NEW.recipient) peers;
            END;
CREATE TRIGGER mail_acked AFTER UPDATE OF acked_at ON messages WHEN OLD.acked_at IS NULL AND NEW.acked_at IS NOT NULL
            BEGIN
                INSERT INTO mail_events
                SELECT owner, COALESCE((SELECT MAX(position) FROM mail_events e
                                        WHERE e.owner=peers.owner),0)+1, 'acked', NEW.id
                FROM (SELECT NEW.sender AS owner UNION SELECT NEW.recipient) peers;
            END;
CREATE TRIGGER mail_renamed AFTER UPDATE OF title ON sessions
        WHEN NEW.title <> OLD.title
        BEGIN
            INSERT INTO mail_events
            SELECT owner, COALESCE((SELECT MAX(position) FROM mail_events e
                                    WHERE e.owner=peers.owner),0)+1, 'renamed', NULL
            FROM (SELECT sender AS owner FROM messages WHERE recipient=NEW.id
                  UNION SELECT recipient FROM messages WHERE sender=NEW.id) peers;
        END;
