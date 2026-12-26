"""Run dynamic member authorization tests against either loopback implementation."""
import argparse
import hashlib
import secrets
import tempfile
import uuid
from pathlib import Path

from websockets.exceptions import ConnectionClosed
from websockets.sync.client import connect

from agent_mail.sync.client import client
from worker.probe import serve


def require(value, label):
    if not value:
        raise RuntimeError(label)


def run(workerd, folder, *, runtime=serve):
    admin, other, unprivileged = [secrets.token_urlsafe(32) for _ in range(3)]
    tenant = "lab_test-1"
    users = {admin: {"tenant": tenant, "device": "a"*32, "admin": True},
             other: {"tenant": "other", "device": "c"*32, "admin": True},
             unprivileged: {"tenant": tenant, "device": "d"*32}}
    target = "b"*32
    path = "/v1/devices/" + target
    token = f"am1_{tenant}_{secrets.token_urlsafe(32)}"
    request = {"digest": hashlib.sha256(token.encode()).hexdigest()}
    with runtime(users, workerd, folder) as url, client(url, admin) as owner, client(url, unprivileged) as person:
        require(person.put(path, json=request).status_code == 403, "static user elevated")
        require(person.get("/v1/devices").status_code == 403, "unauthorized listing")
        require(owner.put(path, json=request).status_code == 201, "enrollment")
        members = owner.get("/v1/devices").raise_for_status().json()["members"]
        pending, = [m for m in members if m["device"] == target]
        require(pending["state"] == "pending" and set(pending) == {"device", "state", "expires"}, "pending list")
        require(owner.put(path, json=request).status_code == 200, "retry")
        require(owner.put(path, json={"digest": "0"*64}).status_code == 409, "replacement")
        require(owner.delete("/v1/devices/" + "a"*32).status_code == 409, "static deletion")
    with (runtime(users, workerd, folder) as url, client(url, admin) as owner,
          client(url, token) as member, client(url, other) as foreign):
        expected = {"tenant": tenant, "device": target}
        require(member.get("/v1/me").json() == expected, "identity after restart")
        require(member.get("/v1/messages").status_code == 403, "pending member received mail")
        member.post("/v1/activate").raise_for_status()
        member.post("/v1/activate").raise_for_status()
        require(member.get("/v1/devices").status_code == 403, "dynamic listing")
        require({"device":target, "state":"active"} in owner.get("/v1/devices").json()["members"], "active list")
        require(target not in foreign.get("/v1/devices").text, "foreign list")
        require(member.delete(path).status_code == 403, "dynamic user elevated")
        foreign.delete(path).raise_for_status()
        require(member.get("/v1/me").json() == expected, "foreign removal")
        packet = {"id": str(uuid.uuid4()), "to": target, "packet": "YWJj"}
        require(foreign.post("/v1/messages", json=packet).status_code == 404, "foreign delivery")
        with connect(url.replace("http://", "ws://") + "/v1/events", proxy=None,
                     additional_headers={"Authorization": "Bearer " + token}, close_timeout=2) as socket:
            require("ready" in socket.recv(timeout=3), "subscription")
            require(owner.post("/v1/messages", json=packet).status_code == 201, "delivery")
            require("mail" in socket.recv(timeout=3), "mail hint")
            require(len(member.get("/v1/messages").json()["messages"]) == 1, "fetch")
            owner.delete(path).raise_for_status()
            try:
                socket.recv(timeout=3)
            except ConnectionClosed:
                pass
            else:
                raise RuntimeError("subscription survived removal")
        require(member.get("/v1/messages").status_code == 401, "revoked access")
        require(target not in owner.get("/v1/devices").text, "revoked list")
        require(owner.post("/v1/messages", json=packet).status_code == 404, "revoked recipient")
    print("PASS admin scope, restart, tenant isolation, dynamic push, socket closure, revocation")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--workerd", type=Path)
    with tempfile.TemporaryDirectory() as tmp:
        run(parser.parse_args().workerd, Path(tmp))
