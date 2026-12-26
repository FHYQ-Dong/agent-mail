"""Exercise fixed username IDs and device enrollment in a disposable loopback Worker."""

import argparse
import hashlib
import secrets
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

import httpx

from worker.wrangler_probe import local


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def run(root, wrangler, exe=None):
    operator = secrets.token_urlsafe(32)
    with (
        local({}, wrangler, root, portal_operator=operator) as url,
        httpx.Client(base_url=url, trust_env=False, timeout=10) as api,
    ):

        def request(action, key="", **body):
            headers = {"Authorization": "Bearer " + key} if key else {}
            return api.post("/manage/" + action, headers=headers, json=body)

        def post(action, key="", expected=200, **body):
            response = request(action, key, **body)
            if response.status_code != expected:
                raise RuntimeError(f"{action} expected {expected}, got {response.status_code}")
            return response.json()

        # Random credentials stand in for the keys derived in the browser.
        owner = secrets.token_urlsafe(32)
        salt = secrets.token_hex(16)
        tenant = "Admin.User"
        post("signup", expected=403, username=tenant)
        post("signup", operator, 400)
        configured = post("signup", operator, 201, username=tenant, salt=salt, verifier=digest(owner))
        assert configured["tenant"] == tenant
        by_key = post("signup", operator, 201, username="Key_01")
        assert by_key["tenant"] == "Key_01"
        device = secrets.token_hex(16)
        grant = post("issue", owner, 201, tenant=tenant.lower(), device=device)
        assert grant["tenant"] == tenant
        token = f"amw_{secrets.token_urlsafe(32)}"
        post("redeem", grant["code"], 403, tenant=by_key["tenant"], device=device, digest=digest(token))
        post("redeem", grant["code"], 403, tenant=tenant.lower(), device=device, digest=digest(token))
        redeemed = post("redeem", grant["code"], 201, tenant=tenant, device=device, digest=digest(token))
        assert redeemed["tenant"] == tenant
        post("redeem", grant["code"], 403, tenant=tenant, device=device, digest=digest(token))

        profile = {"tenant": tenant, "username": tenant, "displayName": "共享昵称"}
        post("profile", expected=403, **profile)
        post("profile", by_key["owner"], 403, **profile)
        post("profile", operator, 403, **profile)
        assert post("profile", owner, **profile)["tenant"] == tenant
        post("profile", owner, 400, tenant=tenant, username="Renamed", displayName="更改")
        post("profile", owner, 400, tenant=tenant, username=tenant, displayName="a" * 65)
        assert post("password-info", tenant=tenant.upper())["salt"] == salt
        post("password-info", expected=403, tenant="Renamed")
        for name in (tenant.lower(), tenant):
            result = post("members", owner, tenant=name, profile=True)
            assert result["tenant"] == result["username"] == tenant
            assert result["displayName"] == profile["displayName"]
            assert result["devices"] == [{"device": device, "name": ""}]
        post("profile", by_key["owner"], tenant="key_01", username="Key_01", displayName="共享昵称")
        key_profile = post("members", by_key["owner"], tenant="key_01", profile=True)
        assert key_profile["tenant"] == "Key_01"
        post("password-info", expected=403, tenant="key_01")
        me = api.get("/v1/me", headers={"Authorization": "Bearer " + token})
        assert me.status_code == 200 and me.json()["tenant"] == tenant
        print("PASS fixed username IDs, display name changes, tenant isolation and opaque device tokens")

        post("policy", operator, enabled=True)
        post("signup", expected=400)
        for invalid in ("", "ab", "_abc", "x" * 33, "a/b", "a b", "web-" + "0" * 32, ["abc"]):
            post("signup", expected=400, username=invalid)
        post("signup", expected=409, username=tenant.swapcase())
        new_key = secrets.token_urlsafe(32)
        new_salt = secrets.token_hex(16)
        named = post(
            "signup",
            expected=201,
            salt=new_salt,
            verifier=digest(new_key),
            username="测试者-A",
            displayName="共享昵称",
        )
        assert "owner" not in named and named["tenant"] == "测试者-A"
        assert post("password-info", tenant="测试者-a")["salt"] == new_salt
        assert post("members", new_key, tenant="测试者-a", profile=True)["tenant"] == named["tenant"]
        post("members", owner, 403, tenant="测试者-a")
        post("signup", operator, 409, username="测试者-a")
        print("PASS username validation, case folding and non-unique display names")

        if exe:
            cli = [str(exe.resolve()), "--data-dir", str(root / "test-client")]
            native_id = subprocess.check_output([*cli, "device", "init"], timeout=20).split()[-1].decode()
            pair = post("issue", new_key, 201, tenant="测试者-a", device=native_id)
            assert pair["tenant"] == named["tenant"]
            subprocess.run(
                [*cli, "device", "pair", "--url", url, "--tenant", pair["tenant"]],
                input=(pair["code"] + "\n").encode(),
                capture_output=True,
                check=True,
                timeout=25,
            )
            assert post("members", new_key, tenant="测试者-A")["devices"] == [{"device": native_id, "name": ""}]
            subprocess.run([*cli, "device", "publish"], capture_output=True, check=True, timeout=25)
            print("PASS native manual pairing by Chinese username and device card publication")

            def native(*args, ok=True):
                result = subprocess.run([*cli, *args], capture_output=True, timeout=25, check=False)
                assert (result.returncode == 0) == ok, args
                return (result.stdout + result.stderr).decode()

            target = {"device": native_id, "tenant": pair["tenant"]}
            assert "Enrollment verified" in native("device", "status")
            native("device", "rename", "  工作站 A  ")
            assert post("members", new_key, tenant=pair["tenant"])["devices"] == [
                {"device": native_id, "name": "工作站 A"}
            ]
            post("rename-device", new_key, **target, name="新名称")
            assert "新名称" in native("device", "status")
            native("sync", "--pause")
            assert "Sync paused" in native("device", "status")
            native("device", "rename", "ignored", ok=False)
            native("sync", "--resume")
            assert "新名称" in native("device", "status")
            native("device", "rename", "")
            assert "(not set)" in native("device", "status")
            post("revoke", new_key, **target)
            assert "credentials rejected" in native("device", "status", ok=False)
            print("PASS native profile, two-way naming, pause and resume, clear and revoke")

        barrier = Barrier(2)

        def claim(name):
            barrier.wait(timeout=5)
            return request("signup", username=name)

        entries = ["Paired", "paired"]
        with ThreadPoolExecutor(max_workers=2) as pool:
            replies = list(pool.map(claim, entries))
        statuses = [response.status_code for response in replies]
        assert sorted(statuses) == [201, 409]
        winner = entries[statuses.index(201)]
        winning_key = replies[statuses.index(201)].json()["owner"]
        assert post("members", winning_key, tenant="PAIRED", profile=True)["tenant"] == winner
        post("policy", operator, enabled=False)
        print("PASS concurrent case-insensitive username claim")

        # Reset any prior failed logins before testing the shared attempt counter.
        post("members", new_key, tenant=named["tenant"])
        for name in (named["tenant"], "测试者-a") * 4:
            post("members", owner, 403, tenant=name)
        post("members", new_key, 429, tenant=named["tenant"])
        post("members", new_key, 429, tenant="测试者-a")
        post("profile", new_key, 429, tenant=named["tenant"], username=named["tenant"], displayName="")
        post("members", winning_key, tenant="paired")
        print("PASS shared per-tenant login limit across case variants and profile changes")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--wrangler", required=True, type=Path, help="Path to wrangler/bin/wrangler.js")
    parser.add_argument("--exe", type=Path, help="Also test manual pairing with a native agent-mail client")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        run(Path(tmp), args.wrangler, args.exe)
