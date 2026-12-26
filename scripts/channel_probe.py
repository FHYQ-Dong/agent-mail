"""Run from the uv environment. Host callbacks are simulated, adapters and SQLite are real."""
import sqlite3
import subprocess
import tempfile
import time
from pathlib import Path

from agent_mail.auto_mail import occupied


def main():
    with tempfile.TemporaryDirectory() as folder:
        db = Path(folder, "mail.sqlite3")
        try:
            subprocess.run(["bun", str(Path(__file__).with_suffix(".mjs")), str(db)], check=True, timeout=60)
        finally:
            deadline = time.monotonic() + 15
            owner = Path(str(db) + ".runtime", "owner")
            while owner.exists() and occupied(owner) and time.monotonic() < deadline:
                time.sleep(.1)
        conn = sqlite3.connect(db)
        try:
            rows = conn.execute("SELECT attempts,accepted_at IS NOT NULL FROM wakeups").fetchall()
            if rows != [(1, 1), (1, 1)]:
                raise RuntimeError(f"Unexpected wake attempts: {rows}")
        finally:
            conn.close()
        print("PASS: two dispatches, no duplicate leases")


if __name__ == "__main__":
    main()
