"""Exercise offline delivery through an actual local workerd on two isolated Docker networks."""
import argparse
import json
import os
import queue
import secrets
import subprocess
import threading
from contextlib import ExitStack
from pathlib import Path

COMPOSE = ["docker", "compose", "-p", "mailtest" + secrets.token_hex(6),
           "-f", str(Path(__file__).with_name("compose.yaml"))]


class Actor:
    def __init__(self, name, stack, *, publish=()):
        self.name = name
        self.events = queue.Queue()
        self.proc = subprocess.Popen([*COMPOSE, "run", "--rm", "--no-deps", "--use-aliases", "-T", *publish, name],
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, encoding="utf8")
        stack.callback(self.stop)
        threading.Thread(target=self.read, daemon=True).start()

    def read(self):
        for line in self.proc.stdout:
            if line.startswith("LAB "):
                self.events.put(json.loads(line[4:]))
        self.events.put(None)

    def receive(self):
        result = self.events.get(timeout=45)
        if result is None:
            raise RuntimeError(f"{self.name} stopped unexpectedly")
        return result

    def send(self, data):
        print(json.dumps(data), file=self.proc.stdin, flush=True)

    def request(self, action, data):
        self.send([action, data])
        return self.receive()

    def stop(self, reason="stop"):
        if self.proc.poll() is None:
            self.send([reason, None])
            if self.proc.wait(timeout=20) != 0:
                raise RuntimeError(f"{self.name} could not shut down cleanly")


def run(dynamic):
    first = {}
    credentials = {"alice": secrets.token_urlsafe(32)}
    if not dynamic:
        credentials["bob"] = secrets.token_urlsafe(32)
    for stage in ("discover", "send", "recover"):
        with ExitStack() as phase:
            active = ["alice"] if stage == "send" else ["alice", "bob"]
            actors = {name: Actor(name, phase) for name in active}
            relay = Actor("relay", phase)
            for name, actor in actors.items():
                current = actor.receive()
                if first.setdefault(name, current) != current:
                    raise RuntimeError("Device identity changed after restart")
            registry = {token: {"tenant": "lab", "device": first[name][2], "admin": dynamic}
                        for name, token in credentials.items()}
            relay.send(registry)
            cert = relay.receive()
            invitation = None
            for name, actor in actors.items():
                peer = "bob" if name == "alice" else "alice"
                actor.send({"token": credentials.get(name), "cert": cert, "peer": first[peer],
                            "dynamic": dynamic, "invitation": invitation, "pair": stage == "discover"})
                if dynamic and stage == "discover" and name == "alice":
                    invitation = actor.receive()
            for actor in actors.values():
                actor.request("event", "ready")
            if stage == "discover":
                target = actors["alice"].request("discover", "bob")
                actors["bob"].request("discover", "alice")
                print("PASS bidirectional discovery over TLS", flush=True)
                if dynamic:
                    print("PASS pending HTTP/WSS 403, encrypted activation, non-admin 403", flush=True)
            elif stage == "send":
                mid = actors["alice"].request("send", target)
                print("PASS idempotent enqueue while Bob container absent", flush=True)
            else:
                reply = actors["bob"].request("reply", mid)
                actors["alice"].request("check", [mid, reply])
                for actor in actors.values():
                    actor.request("event", "mail")
                    actor.request("settled", 2)
                print("PASS WSS mail events both ways, no quarantine or pending messages", flush=True)
                print("PASS relay and both devices recreated, receipt and reply correlated", flush=True)
                relay.stop("outage")
                pending = actors["alice"].request("queue-local", target)
                relay = Actor("relay", phase)
                relay.send(registry)
                if relay.receive() != cert:
                    raise RuntimeError("Lost test TLS identity")
                for actor in actors.values():
                    actor.request("resubscribed", None)
                actors["bob"].request("ack-outage", pending)
                for actor in actors.values():
                    actor.request("settled", 3)
                print("PASS live relay outage, local queue, WSS resubscription and recovery", flush=True)
                if dynamic:
                    actors["alice"].request("revoke", None)
                    actors["bob"].request("denied", None)
                    print("PASS dynamic join, persisted membership, revoked WSS 1008 and HTTP 401", flush=True)
            for actor in actors.values():
                actor.stop()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dynamic", action="store_true", help="Register Bob via Alice's encrypted invitation")
    mode.add_argument("--multi", action="store_true", help="Two concurrent tenants, offline bursts and replay")
    mode.add_argument("--codex", action="store_true", help="Two stock Codex servers, loopback models only")
    mode.add_argument("--dsh", action="store_true", help="Two stock DSH SDK servers, loopback models only")
    parser.add_argument("--native", action="store_true", help="Use the Rust DSH Channel and managed Worker")
    parser.add_argument("--auto-bind", action="store_true", help="Check two DSH mailboxes per native device")
    dsh_state = parser.add_mutually_exclusive_group()
    dsh_state.add_argument("--busy", action="store_true", help="Deliver while DSH Bob is generating a response")
    dsh_state.add_argument("--resume", action="store_true", help="Restart DSH Bob after mail reaches the device")
    mode.add_argument("--claude", type=Path, help="Path to a Linux x64 Claude Code binary for both devices")
    parser.add_argument("--idle", action="store_true", help="Keep Claude Bob open and observe Channel delivery")
    mode.add_argument("--cold", action="store_true", help="Concurrent upgrades, forced outage, SQLite diagnostics")
    mode.add_argument("--soak-seconds", type=int, help="Low-rate observation, 10 to 36000 seconds")
    parser.add_argument("--interval", type=int, default=60, help="Soak interval in seconds, minimum 10")
    parser.add_argument("--rounds", type=int, default=5, help="Cold-start repeats, 1 to 20")
    parser.add_argument("--fanout", type=int, default=4, help="Concurrent subscriptions, 1 to 8")
    parser.add_argument("--variant", choices=("all", "wss", "async", "ordered"), default="all",
                        help="TLS client under test, always paired with a direct WS control")
    args = parser.parse_args()
    if args.auto_bind and not args.native:
        parser.error("--auto-bind requires --dsh --native")
    if args.native and not args.dsh:
        parser.error("--native requires --dsh")
    if (args.busy or args.resume) and not args.dsh:
        parser.error("--busy and --resume require --dsh")
    if args.idle and not args.claude:
        parser.error("--idle requires --claude")
    if args.soak_seconds is not None and not 10 <= args.soak_seconds <= 36000:
        parser.error("--soak-seconds must be 10..36000")
    if args.interval < 10 or not 1 <= args.rounds <= 20 or not 1 <= args.fanout <= 8:
        parser.error("--interval >= 10, --rounds 1..20, --fanout 1..8")
    if args.multi:
        COMPOSE.extend(["-f", str(Path(__file__).with_name("multi.yaml"))])
    if args.codex:
        COMPOSE.extend(["-f", str(Path(__file__).with_name("codex.yaml"))])
    if args.dsh:
        os.environ["LAB_AUTO_BIND"] = str(int(args.auto_bind))
        os.environ["LAB_BUSY"] = str(int(args.busy))
        os.environ["LAB_RESUME"] = str(int(args.resume))
        COMPOSE.extend(["-f", str(Path(__file__).with_name("dsh.yaml"))])
        if args.native:
            COMPOSE.extend(["-f", str(Path(__file__).with_name("dsh-native.yaml"))])
    if args.claude:
        os.environ["LAB_CLAUDE"] = args.claude.resolve(strict=True).as_posix()
        os.environ["LAB_IDLE"] = str(int(args.idle))
        COMPOSE.extend(["-f", str(Path(__file__).with_name("claude.yaml"))])
    if args.cold or args.soak_seconds:
        COMPOSE.extend(["-f", str(Path(__file__).with_name("observe.yaml"))])
    print("Project", COMPOSE[3], flush=True)
    with ExitStack() as cleanup:
        cleanup.callback(subprocess.run, [*COMPOSE, "down", "--volumes", "--remove-orphans"], check=True)
        if args.codex:
            from codex_actor import run_codex

            run_codex(Actor, cleanup)
        elif args.native:
            from dsh_native import run

            run(Actor, cleanup)
        elif args.dsh:
            from codex_actor import run_pair

            run_pair(Actor, cleanup, "DSH")
        elif args.claude:
            from codex_actor import run_pair

            run_pair(Actor, cleanup, "Claude Code")
        elif args.cold or args.soak_seconds:
            from observe import run_observation

            run_observation(Actor, cleanup, args)
        elif args.multi:
            from multi import run_multi

            run_multi(Actor)
        else:
            run(args.dynamic)
