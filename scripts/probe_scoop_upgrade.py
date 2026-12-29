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


def test_install(root, package, auto):
    # Mock only Scoop extraction. Never invoke a real package manager or client.
    home = root / "user"
    home.mkdir()
    (root / "dsh.cmd").write_text("@exit /b 1\n", encoding="ascii")
    env = dict(os.environ, SCOOP=str(root), USERPROFILE=str(home), HOME=str(home),
               APPDATA=str(home), CODEX_HOME=str(home / "codex"), PATH=str(root),
               AM_INSTALL=str((package / "install-scoop.ps1").resolve()))
    for key in ("DSH_HOME", "AGENT_MAIL_DATA"):
        env.pop(key, None)
    cmd = r"""
function scoop {
    $manifest = Get-Content -LiteralPath $args[-1] -Raw | ConvertFrom-Json
    $zip = ([uri]$manifest.architecture.'64bit'.url).LocalPath
    [System.IO.Compression.ZipFile]::ExtractToDirectory($zip, "$env:SCOOP/apps/agent-mail/current")
    $global:LASTEXITCODE = 0
}
& $env:AM_INSTALL""" + (" -AutoSetup" if auto else "")
    subprocess.run([shutil.which("pwsh"), "-NoProfile", "-Command", cmd], cwd=root,
                   env=env, check=True, timeout=30, stdout=subprocess.DEVNULL)
    assert (root / "apps/agent-mail/current/agent-mail.exe").is_file()
    profiles = home / ".dsh/profiles"
    if auto:
        patches = sorted(profiles.glob("*/cordis.patch.yml"))
        assert [p.parent.name for p in patches] == ["desktop", "tui", "web"]
        assert all("autoBind: true" in p.read_text(encoding="utf8") for p in patches)
    else:
        assert not profiles.exists()
    print("PASS isolated local install, AutoSetup =", auto, flush=True)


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
    for auto in (False, True):
        with tempfile.TemporaryDirectory(prefix="agent-mail-setup-") as tmp:
            test_install(Path(tmp).resolve(), args.package, auto)
    if args.legacy:
        with tempfile.TemporaryDirectory(prefix="agent-mail-legacy-") as tmp:
            test_upgrade(Path(tmp).resolve(), args.legacy, args.package, "off")
    for case in ("off", "on", "rollback"):
        with tempfile.TemporaryDirectory(prefix="agent-mail-upgrade-") as tmp:
            test_upgrade(Path(tmp).resolve(), args.previous, args.package, case)
