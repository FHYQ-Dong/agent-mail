"""Run with uv run probe.py to check local Codex daemon visibility."""
import json
import os
import subprocess
import sys
from threading import Timer

from wsproto import ConnectionType, WSConnection, events


class Proxy:
    def __init__(self, process):
        self.process = process
        self.ws = WSConnection(ConnectionType.CLIENT)
        self.write(events.Request(host="localhost", target="/"))
        self.messages = self.receive()
        if next(self.messages, None) != "connected":
            raise RuntimeError("WebSocket handshake failed")

    def write(self, event):
        self.process.stdin.write(self.ws.send(event))
        self.process.stdin.flush()

    def receive(self):
        parts = []
        while data := self.process.stdout.read1(65536):
            self.ws.receive_data(data)
            for event in self.ws.events():
                if isinstance(event, events.AcceptConnection):
                    yield "connected"
                elif isinstance(event, events.Ping):
                    self.write(event.response())
                elif isinstance(event, events.TextMessage):
                    parts.append(event.data)
                    if event.message_finished:
                        yield "".join(parts)
                        parts.clear()
                elif isinstance(event, (events.CloseConnection, events.RejectConnection)):
                    return


def send(proc, **request):
    proc.write(events.TextMessage(data=json.dumps(request)))


def rpc(proc, number, method, **params):
    send(proc, id=number, method=method, params=params)
    for line in proc.messages:
        reply = json.loads(line)
        if reply.get("id") == number and "method" not in reply:
            if "error" in reply:
                raise RuntimeError(f"{method}: RPC error {reply['error'].get('code')}")
            return reply["result"]
    raise RuntimeError(f"{method}: proxy closed or timed out")


def probe(proc):
    rpc(proc, 1, "initialize", clientInfo={"name": "visibility_probe", "version": "0.1"})
    send(proc, method="initialized")
    ids = set()
    cursor = None
    for number in range(2, 102):
        page = rpc(proc, number, "thread/loaded/list", cursor=cursor, limit=100)
        ids.update(page["data"])
        cursor = page.get("nextCursor")
        if not cursor:
            current = os.getenv("CODEX_THREAD_ID")
            return {"loaded": len(ids), "current_loaded": current in ids if current else None}
    raise RuntimeError("Pagination limit exceeded")


if __name__ == "__main__":
    try:
        with subprocess.Popen(["codex", "app-server", "proxy"], stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE) as process:
            timeout = Timer(10, process.kill)
            timeout.start()
            try:
                print(json.dumps(probe(Proxy(process))))
            finally:
                timeout.cancel()
                if process.poll() is None:
                    process.stdin.close()
                    try:
                        process.wait(timeout=1)
                    except subprocess.TimeoutExpired:
                        process.kill()
    except (OSError, RuntimeError, ValueError, KeyError) as error:
        sys.exit(str(error))
