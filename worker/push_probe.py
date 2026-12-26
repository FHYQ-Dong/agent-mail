"""Loopback-only WebSocket checks shared by Bun and workerd."""

import argparse
import json
import secrets
import unittest
import uuid
from pathlib import Path

import httpx
from websockets.exceptions import ConnectionClosed, InvalidStatus
from websockets.sync.client import connect

from worker.probe import serve


def probe(workerd=None):
    check = unittest.TestCase()
    sender, recipient, outsider = (secrets.token_urlsafe() for _ in range(3))
    target = uuid.uuid4().hex
    users = {
        sender: {"tenant": "one", "device": uuid.uuid4().hex},
        recipient: {"tenant": "one", "device": target},
        outsider: {"tenant": "two", "device": target},
    }

    def headers(token):
        return {"Authorization": "Bearer " + token}

    def subscribe(token, suffix=""):
        return connect(
            origin.replace("http://", "ws://") + "/v1/events" + suffix,
            additional_headers=headers(token), proxy=None, open_timeout=3, close_timeout=2,
        )

    def event(socket, expected):
        check.assertEqual(json.loads(socket.recv(timeout=3)), {"type": expected})

    def send(status=201, delivery=None):
        body = delivery or {"id": str(uuid.uuid4()), "to": target, "packet": "YWJj"}
        response = http.post("/v1/messages", headers=headers(sender), json=body)
        check.assertEqual(response.status_code, status)
        return body

    def inbox(token=recipient):
        return http.get("/v1/messages", headers=headers(token)).raise_for_status().json()["messages"]

    with serve(users, workerd) as origin, httpx.Client(base_url=origin, trust_env=False) as http:
        check.assertEqual(http.get("/v1/events", headers=headers(recipient)).status_code, 426)
        for token, suffix, status in ((secrets.token_urlsafe(), "", 401), (sender, "?device=" + target, 400)):
            with check.assertRaises(InvalidStatus) as caught:
                subscribe(token, suffix)
            check.assertEqual(caught.exception.response.status_code, status)

        with subscribe(sender) as a, subscribe(recipient) as b, subscribe(outsider) as c:
            for socket in (a, b, c):
                event(socket, "ready")
            first = send()
            event(b, "mail")
            check.assertEqual(inbox(), [{"from": users[sender]["device"], **first}])
            check.assertEqual(inbox(outsider), [])
            send(200, first)
            send(409, {**first, "packet": "ZGVm"})
            for socket in (a, b, c):
                with check.assertRaises(TimeoutError):
                    socket.recv(timeout=0.2)
            http.delete("/v1/messages/" + first["id"], headers=headers(recipient)).raise_for_status()

        offline = send()
        with subscribe(recipient) as b:
            event(b, "ready")
            check.assertEqual(inbox(), [{"from": users[sender]["device"], **offline}])
            send()
            event(b, "mail")
            b.send("unexpected")
            with check.assertRaises(ConnectionClosed) as closed:
                b.recv(timeout=3)
            check.assertEqual(closed.exception.rcvd.code, 1008)
    print("PASS: authenticated WebSocket, tenant/device isolation, dedup, offline catch-up, reconnect")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--workerd", type=Path)
    probe(parser.parse_args().workerd)
