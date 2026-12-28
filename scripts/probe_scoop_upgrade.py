"""Exercise the local Windows ZIP upgrader in disposable Scoop roots."""

import argparse
import json
import os
import shutil
import sqlite3
import subprocess
import tempfile
from contextlib import closing
from pathlib import Path


def junction(link, target):
    subprocess.run(
        [
            "pwsh",
            "-NoProfile",
            "-Command",
            "New-Item -ItemType Junction -Path $env:AM_LINK -Target $env:AM_DEST | Out-Null",
        ],
        env=dict(os.environ, AM_LINK=str(link), AM_DEST=str(target)),
        check=True,
    )


def test_upgrade(root, previous, package, mode):
    def run(binary, *args):
        return subprocess.check_output([binary, *args], timeout=15, text=True).strip()

    old_version = run(previous, "--version").split()[-1]
    manifest = json.loads((package / "agent-mail.json").read_text())
    app = root / "apps/agent-mail"
    old = app / old_version
    data = root / "persist/agent-mail/data"
    exe = app / "current/agent-mail.exe"
    for folder in (root / "shims", old, data):
        folder.mkdir(parents=True)
    shutil.copyfile(previous, old / "agent-mail.exe")
    (old / "scoop-install.json").write_text('{"architecture":"64bit","bucket":"agent-mail"}')
    (root / "shims/agent-mail.shim").write_text(f'path = "{exe}"', encoding="utf8")
    junction(old / "data", data)
    junction(app / "current", old)
    if mode == "rollback":
        package = Path(shutil.copytree(package, root / "fixture"))
        script = package / "upgrade-scoop.ps1"
        marker = "    if ($running -and !(Invoke-MailManager"
        code = script.read_text(encoding="utf8")
        assert marker in code
        script.write_text(code.replace(marker, "    throw 'Simulated failure'\n" + marker), encoding="utf8")
    with subprocess.Popen(
        [exe, "mcp", "--harness", "test", "--session", "old"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    ) as mcp:

        def rpc(method, **params):
            print(
                json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}),
                file=mcp.stdin,
                flush=True,
            )
            return json.loads(mcp.stdout.readline())["result"]

        try:
            rpc("initialize")
            assert not rpc("tools/call", name="register_session", arguments={"title": "Fixture"}).get(
                "isError"
            )
            if mode != "off":
                run(exe, "manager", "start")
            result = subprocess.run(
                ["pwsh", "-NoProfile", "-File", package / "upgrade-scoop.ps1", "-ScoopRoot", root],
                capture_output=True,
                timeout=45,
                check=False,
            )
            if mode == "rollback":
                assert result.returncode and b"Simulated failure" in result.stderr, result.stderr
            else:
                if result.returncode:
                    raise RuntimeError(result.stderr.decode("utf8", "replace"))
            expected = old_version if mode == "rollback" else manifest["version"]
            assert run(exe, "--version") == "agent-mail " + expected
            assert json.loads(run(exe, "manager", "status"))["running"] == (mode != "off")
            assert len(json.loads(run(exe, "sessions", "Fixture"))["sessions"]) == 1
            (backup,) = (root / "persist/agent-mail-backups").glob("*/agent-mail.sqlite3")
            with closing(sqlite3.connect(backup)) as db:
                assert db.execute("SELECT count(*) FROM sessions WHERE title='Fixture'").fetchone() == (1,)
            assert rpc("ping") == {}
            print("PASS", mode, "manager, mailbox, snapshot, live MCP", flush=True)
        finally:
            mcp.stdin.close()
            if mode != "off":
                run(old / "agent-mail.exe", "--data-dir", data, "manager", "stop")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("previous", type=Path)
    parser.add_argument("--package", type=Path, default=Path("dist/scoop"))
    parser.add_argument("--legacy", type=Path)
    args = parser.parse_args()
    if args.legacy:
        with tempfile.TemporaryDirectory(prefix="agent-mail-legacy-") as tmp:
            test_upgrade(Path(tmp).resolve(), args.legacy, args.package, "off")
    for case in ("off", "on", "rollback"):
        with tempfile.TemporaryDirectory(prefix="agent-mail-upgrade-") as tmp:
            test_upgrade(Path(tmp).resolve(), args.previous, args.package, case)
