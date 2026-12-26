"""Local-only browser grant and CLI pairing coverage with a disposable Worker."""
import argparse
import hashlib
import re
import secrets
import subprocess
import tempfile
from pathlib import Path

import httpx

from worker.wrangler_probe import local


def run(root, wrangler, exe):
    operator = secrets.token_urlsafe(32)
    with local({}, wrangler, root, portal_operator=operator) as url, \
            httpx.Client(base_url=url, trust_env=False, timeout=10) as api:

        def post(name, auth, status, **body):
            response = api.post("/manage/" + name, headers={"Authorization": "Bearer " + auth}, json=body)
            if response.status_code != status:
                raise RuntimeError(f"{name} expected {status}, got {response.status_code}")
            return response.json()

        info = post("signup", operator, 201, username="浏览器-01")
        assert info["tenant"] == "浏览器-01"
        tenant, owner = info["tenant"], info["owner"]
        token = secrets.token_urlsafe(32)
        challenge = hashlib.sha256(token.encode()).hexdigest()
        device = secrets.token_hex(16)
        other = secrets.token_hex(16)
        target = {"tenant": tenant, "device": device}
        grant = {**target, "challenge": challenge}
        post("poll", token, 202, device=device)
        post("approve", secrets.token_urlsafe(32), 403, **grant)
        assert api.post("/manage/approve", headers={"Origin": "https://elsewhere.invalid",
                        "Authorization": "Bearer " + owner}, json=grant).status_code == 403
        assert "code" not in post("approve", owner, 201, **grant)
        post("approve", owner, 409, **grant)
        post("poll", challenge, 202, device=device)
        post("poll", token, 202, device=other)
        post("redeem", token, 403, digest="0"*64, **target)
        post("revoke", owner, 200, **target)
        post("poll", token, 202, device=device)
        post("approve", owner, 201, **grant)
        code = post("poll", token, 200, device=device)["code"]
        post("poll", token, 202, device=device)
        post("redeem", code, 201, digest="0"*64, **target)
        post("redeem", code, 403, digest="0"*64, **target)
        post("revoke", owner, 200, **target)
        print("PASS owner auth, cross-origin denial, challenge isolation, revocation and single use")

        # A second, password-based account uses the same approval endpoint.
        session = secrets.token_urlsafe(32)
        account = post("signup", operator, 201, username="设备配对.组", salt=secrets.token_hex(16),
                       verifier=hashlib.sha256(session.encode()).hexdigest())
        assert account["tenant"] == "设备配对.组"
        command = [str(exe.resolve()), "--data-dir", str(root / "browser")]
        with subprocess.Popen([*command, "device", "pair", "--url", url, "--no-browser"],
                              stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, text=True,
                              encoding="utf8") as proc:
            try:
                device = proc.stdout.readline().strip().split()[-1]
                link = proc.stdout.readline().strip()
                match = re.fullmatch(r"Open " + re.escape(url) + r"/#pair=([a-f0-9]{32})\.([a-f0-9]{64})", link)
                assert match and match[1] == device
                assert (match[2][:4] + "-" + match[2][4:8]).upper() in proc.stdout.readline()
                post("approve", session, 201, tenant=account["tenant"], device=device, challenge=match[2])
                assert proc.wait(timeout=25) == 0
            finally:
                if proc.poll() is None:
                    proc.kill()
        assert post("members", session, 200, tenant=account["tenant"]) == {
            "devices": [{"device": device}], "pending": []}
        subprocess.run([*command, "device", "publish"], check=True, capture_output=True, timeout=20)
        print("PASS password-derived owner, headless CLI poll, enrollment and authenticated publication")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--wrangler", type=Path, required=True)
    parser.add_argument("--exe", type=Path, required=True)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        run(Path(tmp), args.wrangler, args.exe)
