"""Docker DSH -> disposable Windows Electron via managed workerd, synthetic mail only."""
import argparse
import json
import re
import secrets
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import ExitStack, closing
from http.server import ThreadingHTTPServer
from pathlib import Path

from dsh_cold import run
from dsh_live import Mock, verify
from playwright.sync_api import sync_playwright

DOCKER = Path(__file__).resolve().parents[1] / "docker"
sys.path.insert(0, str(DOCKER))
from lab import COMPOSE, Actor


class Remote(Mock):
    def notification_id(self, messages):
        return re.search(r"message_id=([a-f0-9-]{36})", str(messages))[1]

    def reply_body(self, messages):
        return "ACK-" + re.search(r"PRIVATE-[a-f0-9]{32}", str(messages))[0]


def wait_for(check, timeout=25, interval=.15):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        result = check()
        if result:
            return result
        time.sleep(interval)
    raise TimeoutError(str(check))


def stop(proc):
    if proc.poll() is None:
        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True, check=False)
        proc.wait(10)


def experiment(root, binary, api, ids, command, env, trace):
    db = root / "agent-mail.sqlite3"
    base = [str(binary), "--data-dir", str(root)]

    def cli(*args, code=None):
        return subprocess.check_output([*base, "device", *args], cwd=root, env=env, timeout=18,
                                       input=code, text=True, encoding="utf8").strip()

    def rows(sql, params=()):
        with closing(sqlite3.connect(db)) as conn:
            return conn.execute(sql, params).fetchall()

    with ExitStack() as stack:
        overlay = root / "loopback.yaml"
        overlay.write_text("services:\n  relay:\n    networks: [hostlink]\n"
                           "    environment:\n      LAB_LOOPBACK_BRIDGE: '1'\nnetworks:\n  hostlink: {}\n")
        for path in (DOCKER / "dsh.yaml", DOCKER / "dsh-native.yaml", overlay):
            COMPOSE.extend(["-f", str(path)])
        stack.callback(subprocess.run, [*COMPOSE, "down", "--volumes", "--remove-orphans"], check=True)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        relay = Actor("relay", stack, publish=["-p", f"127.0.0.1:{port}:8081"])
        relay.send(secrets.token_urlsafe(32))
        cert = relay.receive()
        alice = Actor("alice", stack)
        codes = relay.request("enroll", [alice.receive(), cli("init").split()[-1]])
        alice.send([cert, codes[0]])
        cli("pair", "--url", f"http://127.0.0.1:{port}", "--tenant", "Probe", code=codes[1] + "\n")
        pin = cli("export-device", "card.json").split()[-1]
        card, peer_pin = alice.receive()
        alice.send([(root / "card.json").read_text(), pin])
        (root / "peer.json").write_text(card)
        cli("pair-device", "peer.json", "--fingerprint", peer_pin, "--all")
        verify(alice.receive() == "paired" and alice.request("start", None), "pair failed")
        print("Paired", flush=True)
        log = stack.enter_context((root / "desktop.log").open("w"))
        def status(*params):
            return json.loads(subprocess.check_output([*base, *params], cwd=root, env=env, timeout=12))

        def presence():
            return status("sessions", "bob-tag")["sessions"][0]["presence"]

        def expect_remote(state):
            wait_for(lambda: alice.request("presence", None) == ["remote-" + state], 14)
            print("PASS Docker sees remote-" + state, flush=True)

        if args.relaunch or args.manual:
            initial = subprocess.Popen(command, cwd=root, env=env, stdout=log, stderr=log)
            stack.callback(stop, initial)
            wait_for(lambda: rows("SELECT 1 FROM sessions WHERE thread LIKE 'deepseek:%'"))
            verify(alice.request("discover", None), "No mailbox")
            wait_for(lambda: presence() == "listening")
            if args.manual:
                expect_remote("listening")
            stop(initial)
            verify(not trace.exists(), "Unexpected Agent")
            wait_for(lambda: presence() == "disconnected")
            if args.manual:
                profile = root / "home/profiles/desktop/cordis.patch.yml"
                config = profile.read_text(encoding="utf8")
                profile.write_text(config.replace('"wakeSessions": ' + json.dumps(ids[:1]), '"autoBind": true'),
                                   encoding="utf8")
                stack.callback(status, "manager", "stop")
                verify(status("manager", "start")["running"], "Manager failed")
                expect_remote("disconnected")
            else:
                watcher = subprocess.Popen([*base, "sync", "--watch"], cwd=root, env=env,
                                           stdout=log, stderr=log)
                stack.callback(stop, watcher)
            verify(alice.request("ask", None), "No sender")

            def pending():
                if not args.manual:
                    verify(watcher.poll() is None, "watcher failed")
                return rows("SELECT m.fetched_at, m.acked_at, w.attempts, w.accepted_at FROM messages m "
                            "JOIN sessions s ON m.recipient=s.id LEFT JOIN wakeups w ON w.message_id=m.id "
                            "WHERE s.thread=? AND m.acked_at IS NULL AND m.fetched_at IS NULL "
                            "AND w.accepted_at IS NULL", ("deepseek:" + ids[0],))
            verify(wait_for(pending) == [(None, None, None, None)], "Premature dispatch")
            if args.manual:
                waiting = status("sessions", "--waiting")
                verify(waiting["counts"]["waiting"] == 1 and waiting["sessions"][0]["unread"] == 1
                       and waiting["sessions"][0]["presence"] == "disconnected", "Wrong pending count")
                online = wait_for(lambda: status("sessions", "--online")["sessions"])
                verify(len(online) == 1 and online[0]["presence"] == "remote-connected"
                       and "thread" not in online[0] and "unread" not in online[0], "Wrong remote status")
                print("PASS Windows sees Docker connection", flush=True)
            print("PASS offline receipt before launch, no claim or read", flush=True)
            verify(not trace.exists(), "Unexpected activation")
        proc = subprocess.Popen([*command, "--remote-debugging-port=0"], cwd=root, env=env, stdout=log, stderr=log)
        stack.callback(stop, proc)
        portfile = root / "electron/DevToolsActivePort"
        wait_for(portfile.exists)
        pw = stack.enter_context(sync_playwright())
        browser = pw.chromium.connect_over_cdp("http://127.0.0.1:" + portfile.read_text().splitlines()[0])
        page = wait_for(lambda: next(iter(browser.contexts[0].pages), None))
        page.set_default_timeout(6000)
        page.get_by_text("未分组", exact=True).first.click()
        target, other = [page.locator(f'[data-row-key="session:{sid}"]') for sid in ids]
        def order():
            return page.locator('[data-row-key^="session:"]').evaluate_all("els=>els.map(e=>e.dataset.rowKey)")

        target.wait_for()
        if args.manual:
            other.click()
            wait_for(lambda: trace.exists() and ids[1] in trace.read_text())
            verify(presence() == "disconnected" and not api.steps and ids[0] not in trace.read_text(),
                   "Unexpected Agent before manual open")
            target.click()
            wait_for(lambda: presence() == "connected", 8)
            print("PASS listening -> disconnected -> manual open -> connected", flush=True)
        elif not args.relaunch:
            other.click()
            editor = page.locator('[contenteditable="true"]:visible').last
            editor.fill("KEEP-DRAFT")
            editor.focus()
            before = order()
            verify("未读" not in target.inner_text(), "Already unread")
            verify(not trace.exists() or ids[0] not in trace.read_text(), "Target already active")
            verify(alice.request("discover", None) and alice.request("ask", None), "No sender")
        print(alice.request("verify", None), flush=True)
        wait_for(lambda: len(api.steps) >= 4)
        verify(api.steps == [(0, False), (1, True), (2, True), (3, True)], "Unexpected model input")
        verify(trace.read_text().splitlines().count(ids[0]) == 1, "Multiple restorations")
        verify(rows("SELECT attempts,accepted_at IS NOT NULL,fetched_at IS NOT NULL,acked_at IS NOT NULL "
                    "FROM messages JOIN wakeups ON message_id=id") == [(1, 1, 1, 1)], "Missing dispatch")
        metrics = relay.request("metrics", None)
        print("Relay", metrics)
        verify(metrics["per_device"] == ([1, 2] if args.relaunch or args.manual else [1, 1]), "Unexpected WSS/WS count")
        if not args.relaunch and not args.manual:
            wait_for(lambda: "未读" in target.inner_text(), 6)
            verify(other.get_attribute("aria-selected") == "true" and editor.inner_text() == "KEEP-DRAFT",
                   "Lost foreground session or draft")
            verify(order() == before and editor.evaluate("e=>e===document.activeElement"), "Lost order or focus")
            print("PASS unread, selection, draft, order and editor focus")
        target.click()
        page.get_by_text("收到任务消息", exact=True).first.click()
        mid = rows("SELECT message_id FROM wakeups")[0][0]
        page.get_by_text("message_id=" + mid, exact=False).first.wait_for()
        body = page.locator("body").inner_text()
        verify("PRIVATE-" not in body and "未读" not in target.inner_text(), "Unexpected message display")
        verify("2 轮 5 步" in body and "这条通知触发了本轮回复" in body, "Unexpected card")
        if args.manual:
            verify(not status("sessions", "--waiting")["sessions"], "Stale unread count")
            expect_remote("connected")
        print("PASS restored, correlated reply, ACKs, notification card", flush=True)
        if args.expiry:
            def remote():
                return [m["presence"] for m in status("sessions")["sessions"] if m["presence"].startswith("remote-")]

            def stamp():
                return rows("SELECT issued FROM sync_presence")[0][0]

            previous = stamp()
            wait_for(lambda: stamp() > previous, 42)
            verify(remote() == ["remote-connected"], "Heartbeat lost")
            print("PASS received fresh lease; stopping Docker sender", flush=True)
            alice.stop()
            start = time.monotonic()
            wait_for(lambda: remote() == ["remote-unknown"], 105, interval=2)
            elapsed = time.monotonic() - start
            verify(75 < elapsed < 105, "Unexpected lease duration")
            print(f"PASS remote-unknown after {elapsed:.1f}s", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("binary", type=Path)
    parser.add_argument("desktop", type=Path)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--relaunch", action="store_true")
    modes.add_argument("--manual", action="store_true")
    parser.add_argument("--expiry", action="store_true", help="Verify live renewal and 90s expiry")
    args = parser.parse_args()
    if args.expiry and not args.manual:
        parser.error("--expiry requires --manual")
    with tempfile.TemporaryDirectory(prefix="dsh-remote-") as temp, ThreadingHTTPServer(("127.0.0.1", 0), Remote) as api:
        api.requests, api.steps, api.mid = [], [], "unset"
        threading.Thread(target=api.serve_forever, daemon=True).start()
        try:
            run(Path(temp), args.binary.resolve(strict=True), args.desktop.resolve(strict=True), api, experiment)
        finally:
            api.shutdown()
