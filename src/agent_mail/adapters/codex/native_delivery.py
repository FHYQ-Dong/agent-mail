"""Deliver leased notifications through a Codex App Server connection."""
from agent_mail.delivery import WakeLeases


class NativeDelivery(WakeLeases):
    def dispatch_one(self, thread, rpc):
        """Caller supplies an RPC connection for this thread. Retry uncertain RPCs after expiry."""
        claim = self.claim(thread)
        if claim is None:
            return None
        mid, ticket = claim
        result = rpc("thread/inject_items", threadId=thread, items=[{
            "type": "agent_message", "author": "/root/mailbox", "recipient": "/root",
            "content": [{"type": "input_text", "text": f"session_mail read_message message_id={mid}"}],
        }])
        if not isinstance(result, dict) or result.get("error") is not None:
            raise RuntimeError("App Server did not confirm injection")
        self.accepted(mid, ticket)
        return mid

    def watch(self, thread, rpc, stop, *, interval=1.0, on_delivery=None):
        """Poll a registered thread. Caller owns RPC serialization and reconnect policy."""
        if interval <= 0:
            raise ValueError("Expected positive poll interval")
        with self.store.reader() as db:
            owner = self.store.identity(db, thread)
            while not stop.is_set():
                if self._pending(db, owner):
                    current = rpc("thread/read", threadId=thread, includeTurns=False)["thread"]
                    if (current["id"] == thread and current["status"]["type"] == "idle"
                            and not stop.is_set()):
                        mid = self.dispatch_one(thread, rpc)
                        if mid and on_delivery:
                            on_delivery(mid)
                stop.wait(interval)
