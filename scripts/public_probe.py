"""Explicit Windows production acceptance test. Uses one dedicated, reusable tenant.

The site operator stays in the PowerShell bootstrap. Never open self-registration.
Only synthetic payloads, ephemeral device credentials and redacted diagnostics.
"""
import argparse
import base64
import contextlib
import hashlib
import ipaddress
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path

import httpx

from agent_mail.sync import daemon


def require(ok, reason):
    if not ok:
        raise RuntimeError(reason)


def wait(label, check, timeout=60, interval=.2):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if result := check():
            return result
        time.sleep(interval)
    raise RuntimeError(f"timeout: {label}")


def elapsed(start):
    return round((time.monotonic() - start) * 1000)


class ProbeClient(httpx.Client):
    """Retry read-only operations and idempotent revocations, never code redemption."""
    def request(self, method, url, **kwargs):
        retryable = method == "GET" or url in {"/manage/members", "/manage/revoke"}
        for attempt in range(4):
            try:
                result = super().request(method, url, **kwargs)
                if not retryable or result.status_code not in (502, 503, 504) or attempt == 3:
                    return result
                reason = f"HTTP {result.status_code}"
            except httpx.TransportError as e:
                if not retryable or attempt == 3:
                    raise
                reason = type(e).__name__
            print(f"Retry {method} {url}: {reason}", flush=True)
            time.sleep(2 ** attempt)


@contextlib.contextmanager
def linux_sender(archive, domain, address):
    """Run the packaged client as an unprivileged user. No host key or data mounts."""
    if not archive:
        yield None
        return
    archive = archive.resolve(strict=True)
    digest = archive.with_name(archive.name + ".sha256").read_text().split()[0]
    require(hashlib.sha256(archive.read_bytes()).hexdigest() == digest, "Linux package hash")
    cmd = ["docker", "run", "--rm", "-d", "--read-only", "--user", "65534:65534",
           "--cap-drop", "ALL", "--security-opt=no-new-privileges", "--tmpfs", "/tmp:exec,mode=1777",
           "-w", "/tmp", "-e", "HOME=/tmp", "-e", "AGENT_MAIL_SYNC_TRACE=1",
           "-v", f"{archive}:/archive.tar.gz:ro"]
    if address:
        cmd.extend(["--add-host", f"{domain}:{ipaddress.IPv4Address(address)}"])
    cid = subprocess.check_output([*cmd, "--pull=never", "python:3.11-slim", "sleep", "900"],
                                  text=True, timeout=40).strip()
    require(re.fullmatch("[0-9a-f]{64}", cid), "unexpected container ID")
    try:
        subprocess.run(["docker", "exec", cid, "tar", "xzf", "/archive.tar.gz", "agent-mail"],
                       timeout=15, check=True)
        print("Linux package SHA256", digest, flush=True)
        yield ["docker", "exec", "-i", cid, "/tmp/agent-mail", "--data-dir", "/tmp/a"]
    finally:
        subprocess.run(["docker", "stop", "-t", "1", cid], stdout=subprocess.DEVNULL,
                       timeout=20, check=True)


class Device:
    def __init__(self, exe, folder, container_cmd=None):
        self.folder = folder
        self.db = folder / "agent-mail.sqlite3"
        self.cmd = container_cmd or [str(exe), "--data-dir", str(folder)]
        self.container = bool(container_cmd)
        self.thread = str(uuid.uuid4())
        self.id = self.cli("device", "init").split()[-1]
        require(re.fullmatch("[0-9a-f]{32}", self.id), "bad device id")
        self.proc = None
        self.frames = []
        self.seq = 0

    def cli(self, *args, code=""):
        p = subprocess.run([*self.cmd, *args], check=False, input=code + "\n", encoding="utf8",
                           capture_output=True, timeout=35)
        if p.returncode:
            status = re.search(r"status: (\d+)", p.stderr)
            raise RuntimeError(f"{args[:2]} failed, HTTP {status[1] if status else 'unknown'}")
        return p.stdout.strip()

    def enroll(self, api, tenant, manage):
        code = manage("issue", 201, self.id)["code"]
        self.cli("device", "pair", "--url", str(api.base_url).rstrip("/"), "--tenant", tenant, code=code)
        if not self.container:
            config = daemon._read(self.db, daemon.config_path(self.db).read_bytes())
            require(config["tenant"] == tenant and config["url"] == str(api.base_url).rstrip("/"), "config")
            require(re.fullmatch(r"amw_[a-zA-Z0-9_-]{43}", config["token"]), "device token format")
            self.auth = {"Authorization": "Bearer " + config["token"]}
            require(api.get("/v1/me", headers=self.auth).json()["device"] == self.id, "wrong device")
        replay = api.post("/manage/redeem", headers={"Authorization": "Bearer " + code},
                          json={"tenant": tenant, "device": self.id, "digest": "0" * 64})
        require(replay.status_code == 403, "code reuse accepted")
        self.pin = self.cli("device", "publish").split()[-1]
        require(re.fullmatch("[0-9a-f]{64}", self.pin), "bad fingerprint")

    def link(self, peer):
        self.cli("device", "link", peer.id, "--fingerprint", peer.pin, "--all")

    def start(self):
        require(self.proc is None, "already started")
        self.frames = []
        p = self.proc = subprocess.Popen(
            [*self.cmd, "mcp", "--harness", "codex", "--session", self.thread],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            encoding="utf-8", errors="replace", env={**os.environ, "AGENT_MAIL_SYNC_TRACE": "1"})

        def trace():
            for line in p.stderr:
                if line.strip() in {"agent-mail: ws ready", "agent-mail: ws mail", "agent-mail: ws disconnected"}:
                    self.frames.append(line.strip().split()[-1])

        self.reader = threading.Thread(target=trace, daemon=True)
        self.reader.start()
        self.rpc("initialize", {"protocolVersion": "2025-03-26", "capabilities": {},
                                "clientInfo": {"name": "public-test", "version": "1"}})
        p.stdin.write('{"jsonrpc":"2.0","method":"notifications/initialized"}\n')
        p.stdin.flush()

    def stop(self):
        if self.proc is None:
            return
        p, self.proc = self.proc, None
        try:
            p.stdin.close()
            p.wait(timeout=8)
        finally:
            if p.poll() is None:
                p.kill()
                p.wait()
            self.reader.join(2)
            p.stdout.close()
            p.stderr.close()

    def rpc(self, method, params):
        self.seq += 1
        p = self.proc
        q = {"jsonrpc": "2.0", "id": self.seq, "method": method, "params": params}
        p.stdin.write(json.dumps(q) + "\n")
        p.stdin.flush()
        watchdog = threading.Timer(20, p.kill)
        watchdog.start()
        try:
            row = json.loads(p.stdout.readline())
        finally:
            watchdog.cancel()
        result = row.get("result", {})
        require(row.get("id") == self.seq and result and not result.get("isError"),
                f"MCP failed: {params.get('name', method)}")
        return result

    def tool(self, name, **kwargs):
        return self.rpc("tools/call", {"name": name, "arguments": kwargs})["structuredContent"]

    def register(self, title):
        self.start()
        try:
            self.box = self.tool("register_session", title=title)["mailbox_id"]
        finally:
            self.stop()

    def discover(self, peer):
        return any(s["mailbox_id"] == peer.box for s in self.tool("list_sessions")["sessions"])

    def history(self, mid):
        found = [m for m in self.tool("message_history")["messages"] if m["id"] == mid]
        require(len(found) <= 1, "duplicate")
        return found[0] if found else None

    def queue(self, api):
        page = api.get("/v1/messages", headers=self.auth)
        require(page.status_code == 200, "queue query")
        return page.json()["messages"]


def exercise(api, a, b, stats):
    a.start()
    b.start()
    wait("mutual discovery", lambda: a.discover(b) and b.discover(a))
    wait("both WSS ready", lambda: "ready" in a.frames and "ready" in b.frames, 35)
    print("PASS automatic MCP sync, mutual discovery, WSS ready on both devices", flush=True)
    # Only B's queue is inspected directly. Linux sender keys never leave its container.
    wait("initial receiver queue", lambda: not b.queue(api), interval=1)
    body = "online-" + secrets.token_hex(20)
    old = b.frames.count("mail")
    start = time.monotonic()
    args = {"target": b.box, "body": body, "request_id": "online"}
    mid = a.tool("send_message", **args)["message_id"]
    duplicate = a.tool("send_message", **args)
    require(duplicate["message_id"] == mid and duplicate["duplicate"], "deduplication")
    wait("B mail event", lambda: b.frames.count("mail") > old)
    stats["push_ms"] = elapsed(start)
    incoming = wait("B receipt", lambda: b.history(mid))
    stats["delivery_ms"] = elapsed(start)
    require(incoming["body"] == body and not incoming["acked_at"], "unexpected message")
    require(b.tool("read_message", message_id=mid)["message"]["body"] == body, "read")
    before = a.frames.count("mail")
    reply = "answer-" + secrets.token_hex(20)
    rid = b.tool("reply_message", message_id=mid, request_id="answer", body=reply)["message_id"]
    b.tool("ack_message", message_id=mid)
    wait("A mail event", lambda: a.frames.count("mail") > before)
    received = wait("A reply", lambda: a.history(rid))
    require(received["body"] == reply and received["reply_to"] == mid, "reply correlation")
    wait("B ack synchronized", lambda: a.history(mid)["acked_at"])
    stats["roundtrip_ack_ms"] = elapsed(start)
    print("PASS WSS mail in both directions, deduplication, linked reply and ack", stats, flush=True)

    wait("drain B", lambda: not b.queue(api), interval=1)
    b.stop()
    payload = "offline-" + secrets.token_hex(20)
    offline = a.tool("send_message", target=b.box, body=payload, request_id="offline")["message_id"]
    packets = wait("offline queue", lambda: b.queue(api), interval=1)
    require(len(packets) == 1 and packets[0]["from"] == a.id, "unexpected offline queue")
    packet = base64.b64decode(packets[0]["packet"], validate=True)
    require(payload.encode() not in packet and payload not in json.dumps(packets), "plaintext at relay")
    start = time.monotonic()
    b.start()
    message = wait("offline delivery", lambda: b.history(offline))
    stats["restore_ms"] = elapsed(start)
    require(message["body"] == payload, "offline content")
    wait("relay receipt", lambda: not b.queue(api), interval=1)
    require(not a.history(offline)["acked_at"], "receipt became business ack")
    require(not message["fetched_at"], "history marked message fetched")
    read = b.tool("read_message", message_id=offline)["message"]
    require(read["body"] == payload and read["fetched_at"], "offline read")
    b.tool("ack_message", message_id=offline)
    wait("offline business ack", lambda: a.history(offline)["acked_at"])
    b.stop()
    b.start()
    wait("reconnected", lambda: "ready" in b.frames)
    require(b.history(offline)["body"] == payload, "restart history")
    print("PASS offline ciphertext, restart, relay drain, separate ack, no duplicates", flush=True)


def run(url, tenant, owner, exe, codex, root, container_cmd=None):
    stats = {"binary_sha256": hashlib.sha256(exe.read_bytes()).hexdigest()}
    with ProbeClient(base_url=url, follow_redirects=False, timeout=15,
                     headers={"User-Agent": "agent-mail-public-probe/1"}) as api:
        def manage(action, expected=200, device=None):
            data = {"tenant": tenant}
            if device:
                data["device"] = device
            r = api.post("/manage/" + action, headers={"Authorization": "Bearer " + owner}, json=data)
            require(r.status_code == expected, f"{action} HTTP {r.status_code}")
            return r.json()

        empty = {"devices": [], "pending": []}
        require(manage("members") == empty, "test tenant not empty, aborting")
        a = Device(exe, root / "a", container_cmd)
        b = Device(exe, root / "b")
        require(a.id != b.id, "same device")
        a.register("probe A")
        b.register("probe B")
        try:
            print("PASS empty test tenant, independent MCP registrations", flush=True)
            for device in (a, b):
                device.enroll(api, tenant, manage)
                print("PASS enrolled and published", device.folder.name, flush=True)
            a.link(b)
            b.link(a)
            print("PASS two enrollments, one-time code reuse denied, pinned cards", flush=True)
            exercise(api, a, b, stats)
            if codex:
                from scripts.remote_wake import run as wake
                b.stop()
                wake_root = root / "codex"
                wake_root.mkdir()
                stats["wake"] = wake(wake_root, exe, codex, a, b.folder)
                print("PASS remote Codex wake from", "Linux" if a.container else "Windows",
                      stats["wake"], flush=True)
                b.start()
                wait("ready after wake", lambda: "ready" in b.frames)
            closed = b.frames.count("disconnected")
            manage("revoke", device=b.id)
            wait("socket closed on revocation", lambda: b.frames.count("disconnected") > closed, 20)
            require(api.get("/v1/me", headers=b.auth).status_code == 401, "revocation not applied")
            if a.container:
                require(a.cli("device", "publish").endswith(a.pin), "Linux device affected")
            else:
                require(api.get("/v1/me", headers=a.auth).status_code == 200, "other device affected")
            print("PASS device revocation, active socket closed and sibling unaffected", flush=True)
        except Exception as e:
            print("FAIL test phase:", type(e).__name__, flush=True)
            raise
        finally:
            for device in (a, b):
                try:
                    device.stop()
                except (OSError, subprocess.TimeoutExpired) as e:
                    print("Shutdown:", type(e).__name__, flush=True)
            remaining = {a.id, b.id}
            for attempt in range(3):
                try:
                    members = manage("members")
                    remaining &= {item["device"] for item in members["devices"] + members["pending"]}
                except (httpx.TransportError, RuntimeError):
                    pass
                if not remaining:
                    break
                for device_id in remaining:
                    try:
                        manage("revoke", device=device_id)
                    except (httpx.TransportError, RuntimeError) as e:
                        print("Revoke:", type(e).__name__, flush=True)
                time.sleep(1)
            require(manage("members") == empty, "check test tenant cleanup")
            print("PASS cleanup: no devices or pending codes", flush=True)
    return stats


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--domain", required=True)
    parser.add_argument("--exe", type=Path, required=True)
    parser.add_argument("--codex", type=Path)
    parser.add_argument("--linux-archive", type=Path)
    parser.add_argument("--linux-address")
    args = parser.parse_args()
    require(re.fullmatch(r"[a-z0-9.-]+", args.domain), "invalid domain")
    tenant, owner = sys.stdin.readline().strip().split()
    require(re.fullmatch(r"probe-[0-9a-f]{24}", tenant) and re.fullmatch(r"[a-zA-Z0-9_-]{43}", owner),
            "expected dedicated test tenant credential")
    with tempfile.TemporaryDirectory(prefix="mail-accept-") as temp:
        root = Path(temp).resolve()
        exe = root / args.exe.name
        shutil.copyfile(args.exe, exe)
        with linux_sender(args.linux_archive, args.domain, args.linux_address) as cmd:
            stats = run("https://" + args.domain, tenant, owner, exe,
                        args.codex.resolve(strict=True) if args.codex else None, root, cmd)
        print("RESULT", json.dumps(stats))


if __name__ == "__main__":
    main()
