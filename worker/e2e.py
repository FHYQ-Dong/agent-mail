"""End-to-end device test against a disposable local relay. No network account required."""
import argparse
import secrets
import tempfile
import uuid
from pathlib import Path

from agent_mail.events import changes
from agent_mail.local_store import Mailboxes
from agent_mail.sync.client import client, exchange
from agent_mail.sync.crypto import Device, raw
from agent_mail.sync.replica import Replica
from worker.probe import serve


def require(ok, label):
    if not ok:
        raise RuntimeError(label)


def run(folder, workerd):
    a, b, c = [Replica(Mailboxes(folder / name), Device.generate(), tenant)
               for name, tenant in (("a.db", "one"), ("b.db", "one"), ("c.db", "two"))]
    alice = a.card(a.store.register("a", "private session Alice")["mailbox_id"])
    bob = b.card(b.store.register("b", "private session Bob")["mailbox_id"])
    a.pair(alice.box, bob, bob.fingerprint, "remote reviewer")
    b.pair(bob.box, alice, alice.fingerprint, "remote author")
    users = {secrets.token_urlsafe(32): {"device": r.device, "tenant": r.tenant} for r in [a, b, c]}
    ta, tb, tc = users
    relay = folder / "relay"
    relay.mkdir()
    target, = a.store.search("reviewer")["sessions"]
    body = "offline private message " + secrets.token_hex(16)
    mid = a.store.send("a", body, "question", target=target["mailbox_id"])["message_id"]
    packet, = a.pending()
    with serve(users, workerd, relay) as origin, client(origin, ta) as sender, client(origin, tc) as other:
        require(other.post("/v1/messages", json=packet).status_code == 404, "cross-tenant write")
        junk = {**packet, "id": str(uuid.uuid4()), "packet": "YWJj"}
        sender.post("/v1/messages", json=junk).raise_for_status()
        # POST succeeded, but local marker was never set. Repeat after restart.
        sender.post("/v1/messages", json=packet).raise_for_status()
    a = Replica(Mailboxes(folder / "a.db"), a.keys, a.tenant)
    require(a.pending() == [packet], "retry changed ciphertext")
    with serve(users, workerd, relay) as origin, client(origin, ta) as sender, client(origin, tb) as receiver:
        rows = receiver.get("/v1/messages").raise_for_status().json()["messages"]
        require(len(rows) == 2, "relay did not persist queue")
        require(exchange(a, sender)["sent"] == 1, "outbox was not retried")
        require(len(receiver.get("/v1/messages").json()["messages"]) == 2, "duplicate enqueue")
        require(all(x.encode() not in raw(rows[1]["packet"]) for x in (body, alice.box, bob.box, mid)),
                "plaintext in packet")
        # Commit to SQLite and crash before sending transport ACK.
        require(b.receive(rows[1]), "first import failed")
        b = Replica(Mailboxes(folder / "b.db"), b.keys, b.tenant)
        result = exchange(b, receiver)
        require(result["duplicates"] == result["rejected"] == 1, "duplicate or quarantine failure")
        require(len(changes(b.store, "b")["events"]) == 1, "extra wake hint")
        require(b.store.read_message("b", mid)["message"]["body"] == body, "wrong body")
        b.store.ack("b", mid)
        reply = b.store.send("b", "test reply", "reply", reply_to=mid)["message_id"]
        require(exchange(b, receiver)["sent"] == 2, "missing receipt or reply")
        require(exchange(a, sender)["received"] == 2, "reply not delivered")
        first, second = a.store.history("a")["messages"]
        require(first["acked_at"] and second["id"] == reply and second["reply_to"] == mid, "bad correlation")
        a.store.read_message("a", reply)
        a.store.ack("a", reply)
        exchange(a, sender)
        exchange(b, receiver)
        require(all(row["acked_at"] for row in b.store.history("b")["messages"]), "missing final ack")
        require(not receiver.get("/v1/messages").json()["messages"], "pending deliveries")
    print("PASS: tenant isolation, encrypted offline delivery, restart, duplicate POST, lost DELETE, "
          "quarantine, one incoming event, correlated reply and encrypted receipts")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--workerd", type=Path)
    with tempfile.TemporaryDirectory() as temp:
        run(Path(temp), parser.parse_args().workerd)
