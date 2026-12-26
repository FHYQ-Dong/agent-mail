"""Two isolated device identities on loopback. Exercise watch without live accounts."""
import argparse
import secrets
import tempfile
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from agent_mail.local_store import Mailboxes
from agent_mail.sync import directory
from agent_mail.sync.crypto import Device
from agent_mail.sync.daemon import watch
from agent_mail.sync.replica import Replica
from worker.probe import serve


@contextmanager
def online(replica, url, token):
    stop = threading.Event()
    thread = threading.Thread(target=watch, args=(replica, url, token, stop), daemon=True)
    thread.start()
    try:
        yield
    finally:
        stop.set()
        thread.join(10)
        if thread.is_alive():
            raise TimeoutError("watch did not stop")


def wait_for(condition, stage):
    start = time.monotonic()
    while not condition():
        time.sleep(0.1)
        if time.monotonic() - start > 15:
            raise TimeoutError(stage)
    print("PASS", stage)


def run(folder, workerd):
    a, b = [Replica(Mailboxes(folder / f), Device.generate(), "owner") for f in "ab"]
    for local, remote in ((a, b), (b, a)):
        card = remote.device_card
        directory.pair(local, card, card.fingerprint, share_all=True)
    users = {secrets.token_urlsafe(32): {"device": r.device, "tenant": r.tenant} for r in (a, b)}
    ta, tb = users
    with serve(users, workerd) as url, online(a, url, ta):
        with online(b, url, tb):
            a.store.register("a", "Alice")
            b.store.register("b", "Bob", tags=["radio"])
            wait_for(lambda: a.store.search("radio")["sessions"] and b.store.search("Alice")["sessions"],
                     "bidirectional discovery")
        target, = a.store.search("radio")["sessions"]
        mid = a.store.send("a", "offline", "q", target=target["mailbox_id"])["message_id"]

        def submitted():
            with a.store.reader() as db:
                return db.execute("SELECT 1 FROM sync_out WHERE message=? AND sent=1", (mid,)).fetchone()

        wait_for(submitted, "offline enqueue")
        with online(b, url, tb):
            wait_for(lambda: b.store.history("b")["messages"], "catch up")
            b.store.read_message("b", mid)
            b.store.ack("b", mid)
            b.store.send("b", "answer", "r", reply_to=mid)

            def replied():
                rows = a.store.history("a")["messages"]
                return len(rows) == 2 and rows[0]["acked_at"] and rows[1]["reply_to"] == mid

            wait_for(replied, "correlated reply and receipt")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--workerd", type=Path)
    with tempfile.TemporaryDirectory() as temp:
        run(Path(temp), parser.parse_args().workerd)
