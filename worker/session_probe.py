"""Check the management session contract against an isolated local Wrangler instance."""

import argparse
import hashlib
import secrets
import tempfile
from http.cookies import SimpleCookie
from pathlib import Path

import httpx

from worker.wrangler_probe import local


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def session_cookie(response, *, cleared=False):
    parsed = SimpleCookie()
    for header in response.headers.get_list("set-cookie"):
        parsed.load(header)
    assert len(parsed) == 1
    item = next(iter(parsed.values()))
    assert item["httponly"] and item["samesite"].lower() == "strict"
    assert item["path"] == "/" and not item["domain"]
    assert item["max-age"] == ("0" if cleared else "604800")
    if not cleared:
        assert item.value and item.value not in response.text
    return item.key, item.value


def run(root, wrangler):
    operator = secrets.token_urlsafe(32)
    with (
        local({}, wrangler, root, portal_operator=operator) as url,
        httpx.Client(base_url=url, trust_env=False, timeout=10) as api,
    ):

        def post(action, expected=200, *, cookie=None, auth=None, origin=url, **body):
            # Each call has its own explicit cookie. Never share the client's jar across browsers.
            api.cookies.clear()
            headers = {}
            if origin:
                headers["Origin"] = origin
            if cookie:
                headers["Cookie"] = "=".join(cookie)
            if auth:
                headers["Authorization"] = "Bearer " + auth
            response = api.post("/manage/" + action, headers=headers, json=body)
            allowed = (expected,) if isinstance(expected, int) else expected
            if response.status_code not in allowed:
                raise RuntimeError(f"{action} expected {expected}, got {response.status_code}")
            assert "no-store" in response.headers["cache-control"]
            return response

        denied = (401, 403)
        user = "Session.User"
        owner = secrets.token_urlsafe(32)
        post("session", 401)
        post("policy", auth=operator, enabled=True)
        registration = post(
            "signup",
            201,
            username=user,
            displayName="临时账号",
            signIn=True,
            salt=secrets.token_hex(16),
            verifier=digest(owner),
        )
        tenant = registration.json()["tenant"]
        assert tenant == user
        first = session_cookie(registration)
        assert first[0] == "agent_mail_local" and first[1] != owner
        other = post("signup", 201, username="Other.User")
        assert "set-cookie" not in other.headers
        other_id = other.json()["tenant"]
        post("policy", auth=operator, enabled=False)
        info = post("session", cookie=first).json()
        assert info["tenant"] == tenant and info["username"] == user and info["displayName"] == "临时账号"
        post("session", 401, cookie=(first[0], secrets.token_urlsafe(32)))
        post("session", 401)
        print("PASS registration, seven-day cookie attributes and authenticated session restore")

        for origin in (None, "https://unrelated.invalid"):
            post("login", denied, auth=owner, origin=origin, tenant=tenant)
            post("session", denied, cookie=first, origin=origin)
            post("members", denied, cookie=first, origin=origin, tenant=tenant)
            post("logout", denied, cookie=first, origin=origin)
        post("members", denied, cookie=first, tenant=other_id)
        assert post("members", cookie=first, tenant=user.lower(), profile=True).json()["tenant"] == user
        post("members", denied, cookie=first)
        post("members", denied, cookie=first, tenant=tenant, auth=secrets.token_urlsafe(32))
        post("members", denied, cookie=first, tenant=tenant, auth="invalid")
        post("policy", denied, cookie=first, enabled=True)
        post("signup", denied, cookie=first)
        profile = {"tenant": tenant, "username": user, "displayName": "新昵称"}
        post("profile", denied, cookie=first, tenant=other_id, username="Wrong.User", displayName="")
        post("profile", 400, cookie=first, tenant=user, username="Renamed", displayName="")
        assert post("profile", cookie=first, **profile).json()["tenant"] == user
        assert post("session", cookie=first).json()["displayName"] == "新昵称"
        print("PASS same-origin checks, tenant scoping, explicit credential precedence and admin separation")

        device = secrets.token_hex(16)
        target = {"tenant": tenant, "device": device}
        issued = post("issue", 201, cookie=first, **target).json()
        assert issued["tenant"] == user
        code = issued["code"]
        device_token = f"amw_{secrets.token_urlsafe(32)}"
        post("redeem", denied, cookie=first, digest=digest(device_token), **target)
        redeemed = post("redeem", 201, auth=code, digest=digest(device_token), **target)
        assert redeemed.json()["tenant"] == user
        assert post("members", cookie=first, tenant=tenant).json()["devices"] == [{"device": device, "name": ""}]
        api.cookies.clear()
        assert api.get("/v1/me", headers={"Cookie": "=".join(first), "Origin": url}).status_code == 401
        post("revoke", cookie=first, **target)
        poll_key = secrets.token_urlsafe(32)
        approved = post("approve", 201, cookie=first, challenge=digest(poll_key), **target)
        assert approved.json()["tenant"] == user
        grant = post("poll", auth=poll_key, device=device).json()
        assert grant["tenant"] == user
        second_token = f"amw_{secrets.token_urlsafe(32)}"
        post("redeem", 201, auth=grant["code"], digest=digest(second_token), **target)
        api.cookies.clear()
        me = api.get("/v1/me", headers={"Authorization": "Bearer " + second_token})
        assert me.status_code == 200 and me.json()["tenant"] == user
        post("revoke", cookie=first, **target)
        print("PASS member operations, device enrollment and separation from device credentials")

        second = session_cookie(post("login", auth=owner, tenant=tenant))
        login = post("login", auth=owner, cookie=first, tenant=user.lower())
        assert login.json()["tenant"] == tenant and login.json()["displayName"] == "新昵称"
        rotated = session_cookie(login)
        assert len({first, second, rotated}) == 3
        post("session", 401, cookie=first)
        post("members", denied, cookie=first, tenant=tenant)
        post("session", cookie=rotated)
        cleared = session_cookie(post("logout", cookie=rotated), cleared=True)
        assert cleared[0] == rotated[0]
        post("session", 401, cookie=rotated)
        post("members", denied, cookie=rotated, tenant=tenant)
        post("session", cookie=second)
        post("logout", cookie=second)
        post("session", 401, cookie=second)
        print("PASS cookie rotation, logout, stale cookie rejection and independent browser sessions")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--wrangler", required=True, type=Path, help="Path to wrangler/bin/wrangler.js")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        run(Path(tmp), args.wrangler)
