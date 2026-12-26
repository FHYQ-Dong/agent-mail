"""Local-only integration of portal, native CLI, and legacy encrypted sync."""
import argparse
import hashlib
import json
import secrets
import subprocess
import tempfile
from pathlib import Path

import httpx

from agent_mail.local_store import Mailboxes
from agent_mail.sync import daemon, directory
from agent_mail.sync.client import exchange
from agent_mail.sync.crypto import Device
from agent_mail.sync.replica import Replica
from worker.wrangler_probe import local


def run_portal(root, wrangler, exe):
    operator = secrets.token_urlsafe(32)
    cli = [str(exe), "--data-dir", str(root / "data")]
    device = subprocess.check_output([*cli, "device", "init"], text=True).strip().split()[-1]
    db = root / "data/agent-mail.sqlite3"
    key = Device.load(Path(str(db) + ".device"))
    other = Device.generate()
    other_id = other.card("personal", "00000000-0000-0000-0000-000000000000").device
    with local({}, wrangler, root, portal_operator=operator) as url, httpx.Client(base_url=url, trust_env=False) as api:
        def post(action, secret="", expected=200, **args):
            headers = {"Authorization": "Bearer " + secret} if secret else {}
            r = api.post("/manage/" + action, headers=headers, json=args)
            if r.status_code != expected:
                raise RuntimeError(f"{action}: expected {expected}, got {r.status_code}")
            return r.json()

        assert "Agent Mail" in api.get("/").text
        post("signup", expected=403, username="closed-test")
        post("policy", "bad", expected=403, enabled=True)
        post("policy", operator, enabled=True)
        a = post("signup", expected=201, username="研发组.A-1")
        b = post("signup", expected=201, username="peer_test")
        assert a["tenant"] == "研发组.A-1" and b["tenant"] == "peer_test"
        post("policy", operator, enabled=False)
        post("signup", expected=403, username="closed-test")
        tenant, owner = a["tenant"], a["owner"]
        post("issue", b["owner"], 403, tenant=tenant, device=device)
        code = post("issue", owner, 201, tenant=tenant, device=device)["code"]
        post("redeem", code, 403, tenant=tenant, device=other_id, digest="0" * 64)
        post("redeem", code, 403, tenant=b["tenant"], device=device, digest="0" * 64)
        subprocess.run([*cli, "device", "pair", "--url", url, "--tenant", tenant],
                       input=code + "\n", text=True, check=True, timeout=25)
        post("redeem", code, 403, tenant=tenant, device=device, digest="0" * 64)
        settings = daemon._read(db, daemon.config_path(db).read_bytes())
        assert settings["tenant"] == tenant and settings["url"] == url
        assert settings["token"].startswith("amw_") and len(settings["token"]) == 47
        first = Replica(Mailboxes(db), key, tenant)
        assert first.device == device
        peer_dir = root / "bob"
        peer_dir.mkdir()
        peer_db = peer_dir / "agent-mail.sqlite3"
        second = Replica(Mailboxes(peer_db), other, tenant)
        assert second.device == other_id
        token = f"amw_{secrets.token_urlsafe(32)}"
        code = post("issue", owner, 201, tenant=tenant, device=other_id)["code"]
        post("redeem", code, 201, tenant=tenant, device=other_id, digest=hashlib.sha256(token.encode()).hexdigest())
        x = first.store.register("x", "Alice")["mailbox_id"]
        y = second.store.register("y", "Bob")["mailbox_id"]
        bcard = root / "bob.json"
        bcard.write_text(json.dumps(vars(second.card(y)), ensure_ascii=False), encoding="utf8")
        acard = root / "alice.json"
        subprocess.run([*cli, "device", "export", "title:Alice", str(acard)], check=True)
        assert json.loads(acard.read_text(encoding="utf8")) == vars(first.card(x))
        trust = [*cli, "device", "trust", x, str(bcard), "--alias", "Bob", "--fingerprint"]
        assert subprocess.run([*trust, "wrong"], check=False, capture_output=True).returncode != 0
        subprocess.run([*trust, second.card(y).fingerprint], check=True)
        second.pair(y, first.card(x), first.card(x).fingerprint, "Alice")
        mid = first.store.send("x", "portal-test", "test", target=y)["message_id"]
        subprocess.run([*cli, "sync"], check=True)
        auth = {"Authorization": "Bearer " + token}
        with httpx.Client(base_url=url, headers=auth, trust_env=False) as client:
            exchange(second, client)
            assert second.store.inbox("y")["messages"][0]["body"] == "portal-test"
            second.store.ack("y", mid)
            reply = second.store.send("y", "reply", "reply", reply_to=mid)["message_id"]
            exchange(second, client)
        subprocess.run([*cli, "sync"], check=True)
        assert first.store.history("x")["messages"][0]["acked_at"]
        assert first.store.inbox("x")["messages"][0]["reply_to"] == mid
        first.store.ack("x", reply)
        peer = [str(exe), "--data-dir", str(peer_dir)]
        peer_key = Path(str(peer_db) + ".device")
        other.save(peer_key)
        daemon.enable(peer_db, peer_key, tenant, url, token)
        first.store.send("x", "native-to-native", "native", target=y)
        subprocess.run([*cli, "sync"], check=True)
        subprocess.run([*peer, "sync"], check=True)
        subprocess.run([*peer, "sync"], check=True)
        assert [m["body"] for m in Mailboxes(peer_db).inbox("y")["messages"]] == ["native-to-native"]
        assert Mailboxes(peer_db).history("y")["messages"][1]["acked_at"]
        print("PASS scoped enrollment, native DPAPI, Rust/Python encrypted replies and Rust/Rust delivery")
        fresh = Replica(Mailboxes(peer_db), other, tenant)
        subprocess.run([*cli, "sync", "--pause"], check=True)
        assert not daemon.config_path(db).exists()
        subprocess.run([*cli, "sync", "--resume"], check=True)
        assert daemon._read(db, daemon.config_path(db).read_bytes()) == settings
        for command, replica in ((cli, first), (peer, fresh)):
            output = subprocess.check_output([*command, "device", "publish"], encoding="utf8")
            assert replica.device_card.fingerprint in output
        assert api.put("/v1/cards/" + first.device, headers=auth, json=vars(fresh.device_card)).status_code == 403
        a2 = first.store.register("a2", "Public A", tags=["team"])["mailbox_id"]
        b2 = fresh.store.register("b2", "Public B", tags=["team"])["mailbox_id"]
        first.store.register("secret", "Not shared")
        wrong = [*cli, "device", "link", fresh.device, "--fingerprint", "wrong", "--all"]
        assert subprocess.run(wrong, check=False, capture_output=True).returncode != 0
        subprocess.run([*peer, "device", "link", first.device, "--fingerprint",
                        first.device_card.fingerprint, "--all"], check=True)
        subprocess.run([*peer, "sync"], check=True)
        subprocess.run([*cli, "sync"], check=True)
        retry = [*cli, "sync", "--retry-rejected"]
        assert subprocess.check_output(retry, text=True).strip().endswith(": 1")
        assert not first.store.search("Public B")["sessions"]
        subprocess.run([*cli, "device", "link", fresh.device, "--fingerprint",
                        fresh.device_card.fingerprint, "--mailbox", "tag:team"], check=True)
        assert subprocess.check_output(retry, text=True).strip().endswith(": 0")
        assert first.store.search("Public B")["sessions"]
        print("PASS quarantine before pairing and authorized recovery")
        directory.pair(fresh, first.device_card, first.device_card.fingerprint, share_all=True)
        with httpx.Client(base_url=url, headers=auth, trust_env=False) as client:
            subprocess.run([*cli, "sync"], check=True)
            exchange(fresh, client)
            assert fresh.store.search("Public A")["sessions"]
            assert not fresh.store.search("Not shared")["sessions"]
            subprocess.run([*cli, "sync"], check=True)
            assert first.store.search("Public B")["sessions"]
            mid = first.store.send("a2", "directory-test", "directory", target=b2)["message_id"]
            subprocess.run([*cli, "sync"], check=True)
            exchange(fresh, client)
            assert fresh.store.inbox("b2")["messages"][0]["id"] == mid
            fresh.store.ack("b2", mid)
            fresh.store.send("b2", "directory-reply", "reply2", reply_to=mid)
            fresh.store.register("b3", "New mailbox")
            exchange(fresh, client)
            subprocess.run([*cli, "sync"], check=True)
            assert first.store.search("New mailbox")["sessions"]
            assert first.store.inbox("a2")["messages"][0]["reply_to"] == mid
            subprocess.run([*cli, "device", "revoke", a2, b2], check=True)
            fresh.store.register("b2", "Renamed B")
            exchange(fresh, client)
            subprocess.run([*cli, "sync"], check=True)
            assert not first.store.search("Renamed B")["sessions"]
            subprocess.run([*cli, "device", "revoke-device", fresh.device], check=True)
            assert not first.store.search("New mailbox")["sessions"]
        print("PASS encrypted directory, tag scope, new session, reply, persistent denial and device revoke")
    with local({}, wrangler, root, portal_operator=operator) as url, httpx.Client(base_url=url, trust_env=False) as api:
        assert post("status")["enabled"] is False
        assert len(post("members", owner, tenant=tenant)["devices"]) == 2
        assert api.get("/v1/me", headers=auth).status_code == 200
        post("revoke", owner, tenant=tenant, device=other_id)
        assert api.get("/v1/me", headers=auth).status_code == 401
        print("PASS durable restart and revocation")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--wrangler", type=Path, required=True)
    parser.add_argument("--exe", type=Path, required=True)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        run_portal(Path(tmp), args.wrangler, args.exe)
