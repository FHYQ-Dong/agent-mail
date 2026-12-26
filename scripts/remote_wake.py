"""Use a live sender MCP and a disposable Windows receiver with a loopback model."""
from pathlib import Path

if __package__:
    from .rust_wake_probe import run as run_target
else:
    from rust_wake_probe import run as run_target


def run(root: Path, source: Path, codex: Path, sender, target_dir: Path):
    root, source, codex, target_dir = (
        path.resolve(strict=True) for path in (root, source, codex, target_dir)
    )
    if any(root.iterdir()):
        raise ValueError("Expected an empty disposable Codex home")
    receiver_db = target_dir / "agent-mail.sqlite3"
    if not receiver_db.is_file() or (not sender.container and sender.db.samefile(receiver_db)):
        raise ValueError("Expected independent test databases")
    if sender.proc is None or sender.proc.poll() is not None:
        raise ValueError("Expected a live sender MCP")
    return run_target(root, source, codex, target_dir=target_dir, sender=sender)
