"""Exercise display names through real, isolated Worker routes and durable storage."""
import argparse
import base64
import hashlib
import secrets
import tempfile
from pathlib import Path

import httpx

from worker.wrangler_probe import local


def run(root, wrangler):
    operator = secrets.token_urlsafe(32)
    with (
        local({}, wrangler, root, portal_operator=operator) as url,
        httpx.Client(base_url=url, trust_env=False) as api,
    ):
        def auth(key):
            return {"Authorization": "Bearer " + key} if key else {}

        def expect(response, status):
            assert response.status_code == status, (response.request.url.path, response.status_code, status)
            return response.json()

        def manage(action, key="", status=200, **body):
            headers = {"Origin": url, **auth(key)}
            return expect(api.post("/manage/" + action, headers=headers, json=body), status)

        def enroll(owner, target):
            grant = manage("issue", owner, 201, **target)
            key = "amw_" + secrets.token_urlsafe(32)
            digest = hashlib.sha256(key.encode()).hexdigest()
            manage("redeem", grant["code"], 201, digest=digest, **target)
            return key

        def me(key, status=200):
            return expect(api.get("/v1/me", headers=auth(key)), status)

        def rename(key, name, status=200, **extra):
            return expect(api.put("/v1/me", headers=auth(key), json={"name": name, **extra}), status)

        def members(tenant):
            result = manage("members", tenant=tenant)
            return {d["device"]: d["name"] for d in result["devices"]}

        def peers(key, target, expected):
            res = api.get("/v1/devices", headers=auth(key))
            assert expect(res, 200) == {**target, "devices": expected}
            assert res.headers["cache-control"] == "no-store"

        def publish(key, target):
            card = {"tenant": target["tenant"], "box": "00000000-0000-0000-0000-000000000000"}
            for field in ("signing", "encryption"):
                card[field] = base64.b64encode(secrets.token_bytes(32)).decode()
            path = "/v1/cards/" + target["device"]
            assert expect(api.put(path, headers=auth(key), json=card), 200) == card

        def invite(key, target, status=200, content=b""):
            path = f"/v1/devices/{target}/request"
            return expect(api.put(path, headers=auth(key), content=content), status)

        alice, bob = "测试者-A", "测试者-B"
        alice_key = manage("signup", operator, 201, username=alice)["owner"]
        bob_key = manage("signup", operator, 201, username=bob)["owner"]
        first, second = secrets.token_hex(16), secrets.token_hex(16)
        laptop = {"tenant": alice, "device": first}
        desktop = {"tenant": alice, "device": second}
        other = {"tenant": bob, "device": first}
        a, b, c = enroll(alice_key, laptop), enroll(alice_key, desktop), enroll(bob_key, other)
        assert me(a) == {**laptop, "name": ""}
        manage("login", alice_key, tenant=alice)
        assert members(alice) == {first: "", second: ""}
        assert rename(a, "  研发笔记本 💻  ") == {**laptop, "name": "研发笔记本 💻"}
        assert manage("rename-device", **desktop, name="研发笔记本 💻") == {**desktop, "name": "研发笔记本 💻"}
        assert members(alice) == {first: "研发笔记本 💻", second: "研发笔记本 💻"}
        assert me(b) == {**desktop, "name": "研发笔记本 💻"}
        assert me(c) == {**other, "name": ""}
        print("PASS enrolled devices, Unicode names, duplicates, owner session and device reads")

        # Same display name in Alice's tenant, same device ID across tenants.
        peer = {"name": "研发笔记本 💻", "published": False, "incoming": False, "outgoing": False}
        peers(a, laptop, [dict(peer, device=second)])
        peers(b, desktop, [dict(peer, device=first)])
        peers(c, other, [])
        for key in ("", alice_key, "amw_" + secrets.token_urlsafe(32)):
            expect(api.get("/v1/devices", headers=auth(key)), 401)
            invite(key, second, 401)
        expect(api.post("/v1/devices", headers=auth(a)), 405)
        expect(api.get(f"/v1/devices/{second}/request", headers=auth(a)), 405)
        invite(a, second, 403)  # The requester must have a public card.
        publish(a, laptop)
        publish(c, other)
        invite(a, first, 403)
        invite(a, secrets.token_hex(16), 403)
        invite(c, second, 403)
        invite(a, second, 400, b"{}")
        peers(a, laptop, [dict(peer, device=second)])
        for _ in range(2):
            assert invite(a, second) == {**laptop, "target": second}
        peers(a, laptop, [dict(peer, device=second, outgoing=True)])
        peers(b, desktop, [dict(peer, device=first, published=True, incoming=True)])
        peers(c, other, [])
        publish(b, desktop)
        assert invite(b, first) == {**desktop, "target": first}
        mutual = dict(peer, published=True, incoming=True, outgoing=True)
        peers(a, laptop, [dict(mutual, device=second)])
        peers(b, desktop, [dict(mutual, device=first)])
        print("PASS private peer list, published cards, scoped, idempotent and bidirectional requests")

        manage("rename-device", status=401, **other, name="wrong")
        manage("rename-device", bob_key, 403, **laptop, name="wrong")
        manage("rename-device", a, 403, **desktop, name="wrong")
        manage("rename-device", status=403, tenant=alice, device=secrets.token_hex(16), name="wrong")
        rename(a, "wrong", 400, device=second)
        rename(a, "wrong", 400, tenant=bob)
        rename(alice_key, "wrong", 401)
        rename("", "wrong", 401)
        expect(api.put("/v1/me", headers=auth(a), json={}), 400)
        assert me(a) == {**laptop, "name": "研发笔记本 💻"}
        assert me(b) == {**desktop, "name": "研发笔记本 💻"}
        assert me(c) == {**other, "name": ""}
        print("PASS cross-tenant and cross-device isolation, owner and device credential separation")

        label = "💻" * 64
        assert rename(a, label)["name"] == label
        for invalid in (None, 0, False, {}, [], "a\x00b", "\nnew", "a\u202eb", "a\u2028b", label + "a"):
            rename(a, invalid, 400)
            manage("rename-device", status=400, **laptop, name=invalid)
        assert me(a)["name"] == label
        assert rename(a, "   ") == {**laptop, "name": ""}
        assert manage("rename-device", **desktop, name="") == {**desktop, "name": ""}
        assert members(alice) == {first: "", second: ""}
        print("PASS 64 code points, invalid names rejected without overwriting, clear from either side")

        manage("rename-device", bob_key, **other, name="Bob")
        assert rename(a, "A")["name"] == "A"
        manage("revoke", **laptop)
        me(a, 401)
        rename(a, "wrong", 401)
        expect(api.get("/v1/devices", headers=auth(a)), 401)
        invite(a, second, 401)
        invite(b, first, 403)
        peers(b, desktop, [])
        assert members(alice) == {second: ""}
        fresh = enroll(alice_key, laptop)
        assert me(fresh) == {**laptop, "name": ""}
        peers(b, desktop, [dict(peer, device=first, name="")])
        peers(fresh, laptop, [dict(peer, device=second, published=True, name="")])
        invite(fresh, second, 403)
        assert me(c) == {**other, "name": "Bob"}
        print("PASS revocation, re-enrollment and independent names for identical IDs in different tenants")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--wrangler", required=True, type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        run(Path(tmp), args.wrangler)
