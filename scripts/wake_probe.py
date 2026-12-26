"""Isolated native agent mail tests. No real model, credentials or user threads."""
import argparse
import json
import threading
import time
import uuid

from board_probe import MockResponses, client


def experiment(codex, v2, wake, busy, delay=2, separate=False):
    marker = uuid.uuid4().hex
    requests, events = [], []
    started, release = threading.Event(), threading.Event()

    class Recorder(MockResponses):
        def observe(self, data):
            requests.append(json.loads(data))
            started.set()
            if busy and len(requests) == 1:
                release.wait(6)

    flags = ["--enable" if v2 else "--disable", "multi_agent_v2",
             "--enable" if wake else "--disable", "wake_on_agent_messages"]
    with client(codex, None, flags=flags, handler=Recorder, events=events, separate=separate) as (_, cwd, connection):
        rpc, inject = connection if separate else (connection, connection)
        thread = rpc("thread/start", cwd=cwd, ephemeral=False)["thread"]
        if thread["modelProvider"] != "probe":
            raise RuntimeError("Expected local mock provider")
        tid = thread["id"]

        def flush():
            rpc("thread/loaded/list")
            for e in events:
                if e["method"] == "turn/completed" and e["params"]["turn"]["status"] != "completed":
                    raise RuntimeError(str(e["params"]["turn"].get("error"))[:240])
            return sum(e["method"] == "turn/completed" for e in events)

        rpc("turn/start", threadId=tid, input=[{"type": "text", "text": "initial probe"}])
        if not started.wait(6):
            raise RuntimeError("No mock request")
        if not busy:
            until = time.monotonic() + 5
            while flush() < 1:
                if time.monotonic() > until:
                    raise RuntimeError("Initial turn failed to finish")
                time.sleep(.03)
        try:
            inject("thread/inject_items", threadId=tid, items=[{
                "type": "agent_message", "author": "/root/mailbox", "recipient": "/root",
                "content": [{"type": "input_text", "text": marker}]}])
        finally:
            release.set()
        until = time.monotonic() + delay
        while time.monotonic() < until:
            if flush() >= 2:
                break
            time.sleep(.08)
        completed = flush()
        history = rpc("thread/read", threadId=tid, includeTurns=True)["thread"]
        observed = [(index, item.get("type"), item.get("role"))
                    for index, req in enumerate(requests, 1)
                    for item in req["input"] if marker in json.dumps(item)]
        user_count = sum(e["method"] == "item/started" and e["params"]["item"]["type"] == "userMessage"
                         for e in events)
        print(json.dumps({"v2": v2, "wake": wake, "busy": busy, "separate_client": separate, "requests": len(requests),
                              "turns_completed": completed, "marker_in": observed,
                              "marker_in_history": marker in json.dumps(history),
                              "history_items": [[i["type"] for i in t["items"]] for t in history["turns"]],
                              "items": [e["params"]["item"]["type"] for e in events
                                     if e["method"] == "item/started"],
                              "notifications": sorted({e["method"] for e in events
                                                    if marker in json.dumps(e)})}))
        if v2 and wake:
            if not any(kind == "agent_message" for _, kind, _ in observed):
                raise RuntimeError("Native message missing from model input")
            if user_count != 1 or completed != (1 if busy else 2):
                raise RuntimeError("User item count or turn boundary changed")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("codex", nargs="?", default="codex")
    parser.add_argument("--seconds", type=float, default=2)
    parser.add_argument("--separate-client", action="store_true")
    args = parser.parse_args()
    if not 0 < args.seconds <= 15:
        parser.error("--seconds must be in (0, 15]")
    for v2, wake, busy in [(True, True, False), (True, True, True),
                           (True, False, False), (False, True, False)]:
        experiment(args.codex, v2, wake, busy, args.seconds, args.separate_client)
