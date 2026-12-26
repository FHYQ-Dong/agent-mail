"""Bind one trusted stdio process to one local session. This is not network authentication."""
import json
import re
import uuid


def session_key(harness: str, session: str) -> str:
    if not isinstance(harness, str) or not re.fullmatch(r"[a-z][a-z0-9_-]{0,47}", harness):
        raise ValueError("Expected a lowercase harness name")
    if not isinstance(session, str) or not 1 <= len(session) <= 512 or not session.isprintable() or not session.strip():
        raise ValueError("Expected a nonempty printable session identifier (max 512 characters)")
    if harness == "codex":
        return str(uuid.UUID(session))  # Preserve existing SQLite keys.
    return f"{harness}:{session}"


def caller_key(meta) -> str:
    binding = getattr(meta, "agentMailBinding", None)
    if isinstance(binding, dict):
        return session_key(binding.get("harness"), binding.get("session"))
    return session_key("codex", getattr(meta, "threadId", None))


def bind_request(request, line, binding):
    """Never take the local binding from a model tool argument or stdio metadata."""
    if request.get("method") != "tools/call":
        return line
    params = request.get("params")
    if not isinstance(params, dict):
        return line
    meta = params.get("_meta")
    if not isinstance(meta, dict):
        if not binding:
            return line
        meta = params["_meta"] = {}
    meta.pop("agentMailBinding", None)
    if binding:
        meta["agentMailBinding"] = binding
        meta.pop("threadId", None)
    return (json.dumps(request) + "\n").encode()
