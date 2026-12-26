"""Manage an explicit local Codex wake list without copying native thread IDs."""
import argparse
import json
import os
import shutil
import tempfile
from pathlib import Path

from agent_mail.local_store import Mailboxes
from agent_mail.sync.crypto import identifier


def config_file():
    home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    if not home.is_absolute():
        raise ValueError("CODEX_HOME must be absolute")
    return home / "agent-mail-launcher.json"


def configure(database, allowlist, binary, budget, hourly):
    if not binary.is_absolute() or not binary.is_file() or binary.name.lower().startswith("agent-mail-codex"):
        raise ValueError("Choose an absolute path to the original Codex executable")
    if not 0 <= budget <= 10 or hourly < 0:
        raise ValueError("Use a per-process budget of 0..10 and a nonnegative hourly budget")
    target = config_file()
    data = {"BIN": str(binary), "DB": str(database), "ALLOW": str(allowlist),
            "BUDGET": str(budget), "HOURLY_BUDGET": str(hourly)}
    with target.open("x", encoding="utf8") as f:
        json.dump(data, f, indent=2)
    return target


def launcher_settings():
    fields = {"BIN", "DB", "ALLOW", "BUDGET", "HOURLY_BUDGET"}
    overrides = {k: os.environ["AGENT_MAIL_CODEX_" + k] for k in fields if "AGENT_MAIL_CODEX_" + k in os.environ}
    # A test or isolated launch must never inherit permissions from a different profile.
    if overrides:
        return overrides
    target = config_file()
    if not target.exists():
        return {}
    data = json.loads(target.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict) or set(data) != fields or not all(isinstance(v, str) for v in data.values()):
        raise ValueError("Invalid launcher configuration")
    return data


def read_list(path):
    if not path.exists():
        return set()
    entries = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(entries, list):
        raise TypeError("Expected a list of thread IDs")
    return {identifier(entry) for entry in entries}


def manage(store, path, action, target=None):
    # BEGIN IMMEDIATE serializes writers for the same database.
    with store.transaction() as db:
        entries = read_list(path)
        candidates = []
        for row in db.execute("SELECT id,thread,title,project FROM sessions ORDER BY title,id"):
            try:
                thread = identifier(row["thread"])
            except ValueError:
                continue  # remote proxies and other harnesses use namespaced keys
            candidates.append({"mailbox": row["id"], "title": row["title"], "project": row["project"],
                               "enabled": thread in entries, "thread": thread})
        if action == "list":
            return [{k: v for k, v in item.items() if k != "thread"} for item in candidates]
        if action not in ("allow", "deny") or not target:
            raise ValueError("Choose allow or deny and an exact mailbox title or UUID")
        if target.startswith("title:"):
            matches = [c for c in candidates if c["title"] == target[6:]]
        else:
            matches = [c for c in candidates if c["mailbox"] == identifier(target)]
        if len(matches) != 1:
            raise ValueError("Missing or duplicate local Codex session. Use list and choose a mailbox UUID")
        item, = matches
        if action == "allow":
            entries.add(item["thread"])
        else:
            entries.discard(item["thread"])
        tmp = None
        try:
            with tempfile.NamedTemporaryFile("w", encoding="utf8", dir=path.parent, delete=False) as f:
                tmp = Path(f.name)
                json.dump(sorted(entries), f)
            tmp.replace(path)
        finally:
            if tmp:
                tmp.unlink(missing_ok=True)
        return [{"mailbox": item["mailbox"], "title": item["title"], "enabled": action == "allow"}]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path)
    parser.add_argument("--allowlist", type=Path)
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("list")
    config = sub.add_parser("configure")
    config.add_argument("--binary", type=Path, required=True)
    config.add_argument("--budget", type=int, default=1)
    config.add_argument("--hourly", type=int, default=3)
    for command in ("allow", "deny"):
        sub.add_parser(command).add_argument("target", help="title:NAME or mailbox UUID")
    args = parser.parse_args()
    path = args.allowlist or Path(str(args.database) + ".wake.json")
    if not args.database.is_file() or not args.database.is_absolute() or not path.is_absolute():
        parser.error("Use an existing database and absolute paths")
    try:
        if args.action == "configure":
            target = configure(args.database, path, args.binary, args.budget, args.hourly)
            print("Created", target)
            print(json.dumps({"chatgpt.cliExecutable": shutil.which("agent-mail-codex")}))
            return
        rows = manage(Mailboxes(args.database), path, args.action, getattr(args, "target", None))
    except (ValueError, TypeError, OSError) as exc:
        parser.error(str(exc))
    for row in rows:
        print(json.dumps(row, ensure_ascii=False))


if __name__ == "__main__":
    main()
