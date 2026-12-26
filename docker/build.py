"""Build a narrowly scoped, offline-installable Linux lab image from uv.lock."""
import argparse
import base64
import hashlib
import io
import shutil
import subprocess
import tarfile
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
BASE = "python:3.11-slim"
IMAGE = "agent-mail-lab:local"
WORKERD = "https://registry.npmjs.org/@cloudflare/workerd-linux-64/-/workerd-linux-64-1.20261217.1.tgz"
INTEGRITY = "6ireDdUoF4mykvpddXSOxGRAnsYAAtEHTNhKgM5fJOinZalq27RsMBib6pkKtEIhhsrECpRr3kO/T/fe/hOEWA=="


def get_workerd(context):
    response = httpx.get(WORKERD, timeout=90, follow_redirects=True).raise_for_status()
    if hashlib.sha512(response.content).digest() != base64.b64decode(INTEGRITY):
        raise ValueError("workerd integrity mismatch")
    with tarfile.open(fileobj=io.BytesIO(response.content)) as archive:
        (context / "workerd").write_bytes(archive.extractfile("package/bin/workerd").read())


def get_wheels(context):
    subprocess.run(["uv", "export", "--locked", "--no-dev", "--no-emit-project", "--prune", "mcp",
                    "--prune", "uvicorn", "--prune", "wsproto", "--prune", "pywin32",
                    "--output-file", str(context / "requirements.txt")], cwd=ROOT,
                   stdout=subprocess.DEVNULL, check=True)
    subprocess.run(["uvx", "--python", "3.11", "--from", "pip", "pip", "download", "--require-hashes",
                    "--platform", "manylinux_2_34_x86_64", "--platform", "manylinux_2_28_x86_64",
                    "--platform", "manylinux2014_x86_64", "--only-binary=:all:", "--disable-pip-version-check",
                    "-r", "requirements.txt", "-d", "wheels"], cwd=context, check=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", help="An already pulled local Python 3.11 slim image")
    args = parser.parse_args()
    base = args.base or BASE
    if not args.base:
        subprocess.run(["docker", "pull", base], check=True)
    with tempfile.TemporaryDirectory() as tmp:
        context = Path(tmp)
        with ThreadPoolExecutor(2) as pool:
            jobs = [pool.submit(fn, context) for fn in (get_workerd, get_wheels)]
            for job in jobs:
                job.result()
        shutil.copyfile(ROOT / "docker/Dockerfile", context / "Dockerfile")
        subprocess.run(["docker", "build", "--network=none", "--build-arg", "BASE=" + base,
                        "-t", IMAGE, "."], cwd=context, check=True)


if __name__ == "__main__":
    main()
