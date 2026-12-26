"""Tool exposure at the stdio boundary. The loopback service remains trusted."""
from agent_mail.identity import bind_request

AGENT = frozenset({
    "register_session", "list_sessions", "send_message", "inbox", "message_history",
    "read_message", "reply_message", "ack_message", "mail_events",
})
HOST = frozenset({"mail_events", "host_timeline", "host_wakeup"})
ROLES = {"agent": AGENT, "host": HOST, "compat": AGENT | HOST}


def dispatch(request, line, binding, role, send):
    allowed = ROLES[role]
    method = request.get("method")
    if method == "tools/call":
        params = request.get("params")
        name = params.get("name") if isinstance(params, dict) else None
        if not isinstance(name, str) or name not in allowed:
            if "id" not in request:
                return None
            return {
                "jsonrpc": "2.0", "id": request["id"],
                "error": {"code": -32602, "message": "Tool unavailable on this connection"},
            }
    reply = send(bind_request(request, line, binding))
    if method == "tools/list" and reply and "result" in reply:
        result = reply["result"]
        result["tools"] = [t for t in result["tools"] if t["name"] in allowed]
    return reply
