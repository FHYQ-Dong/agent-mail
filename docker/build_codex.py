"""Offline Docker build for stock Linux Codex and the native Agent Mail launcher."""
import argparse
import base64
import hashlib
import os
import shutil
import subprocess
import tarfile
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
IMAGE = "agent-mail-codex-lab:local"
URL = "https://registry.npmjs.org/@openai/codex/-/codex-0.180.0-linux-x64.tgz"
SHA512 = "J4NDVus5omTCK+onN+a8KFUcXmP2ddc3FB/FPikrGQfIU5eJyMZ/5gu5bvp49+9pbbvx2YwO6VDMqmT+arcyQg=="


def codex(context, archive):
    if archive is None:
        archive = context.parent / "codex.tgz"
        subprocess.run(["curl.exe" if os.name == "nt" else "curl", "-fsS", "--retry", "2",
                        "--connect-timeout", "15", "--max-time", "240", URL, "-o", str(archive)], check=True)
    digest = hashlib.sha512()
    with archive.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
        if digest.digest() != base64.b64decode(SHA512):
            raise ValueError("Unexpected Codex Linux package checksum")
        source.seek(0)
        with tarfile.open(fileobj=source) as tf:
            prefix = "package/vendor/x86_64-unknown-linux-musl/"
            for name in ("bin/codex", "bin/codex-code-mode-host", "codex-resources/bwrap", "codex-path/rg"):
                member = tf.getmember(prefix + name)
                if not member.isfile():
                    raise ValueError("Expected regular file")
                target = context / "vendor" / name
                target.parent.mkdir(parents=True, exist_ok=True)
                with tf.extractfile(member) as stream, target.open("wb") as output:
                    shutil.copyfileobj(stream, output)


def wheels(context):
    subprocess.run(["uv", "export", "--locked", "--no-dev", "--no-emit-project", "--prune", "pywin32",
                    "--output-file", str(context / "requirements.txt")], cwd=ROOT,
                   stdout=subprocess.DEVNULL, check=True)
    subprocess.run(["uvx", "--python", "3.11", "--from", "pip", "pip", "download", "--require-hashes",
                    "--platform", "manylinux_2_34_x86_64", "--platform", "manylinux_2_28_x86_64",
                    "--platform", "manylinux2014_x86_64", "--only-binary=:all:", "--disable-pip-version-check",
                    "--no-deps", "-r", "requirements.txt", "-d", "wheels"], cwd=context, check=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--archive", type=Path, help="Previously downloaded official Linux npm tarball")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        context = Path(tmp) / "build"
        context.mkdir()
        with ThreadPoolExecutor(2) as pool:
            jobs = [pool.submit(codex, context, args.archive), pool.submit(wheels, context)]
            for job in jobs:
                job.result()
        shutil.copyfile(ROOT / "docker/Dockerfile.codex", context / "Dockerfile")
        commands = {"agent-mail-codex": "native_stdio", "agent-mail": "auto_mail", "agent-mail-mcp": "lab_mailbox"}
        (context / "entry").mkdir()
        for command, module in commands.items():
            script = f"#!/usr/local/bin/python -I\nfrom agent_mail.{module} import main\nmain()\n"
            (context / "entry" / command).write_bytes(script.encode())
        subprocess.run(["docker", "build", "--network=none", "-t", IMAGE, "."], cwd=context, check=True)


if __name__ == "__main__":
    main()
