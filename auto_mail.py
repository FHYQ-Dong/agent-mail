"""Legacy absolute-path MCP launcher. Prefer uv run --project ROOT --locked."""
import subprocess
import sys
from pathlib import Path

if __name__ == "__main__":
    root = Path(__file__).resolve().parent
    if Path(sys.prefix).resolve() == root / ".venv":
        from agent_mail.auto_mail import main
        main()
    else:
        raise SystemExit(subprocess.call([
            "uv", "run", "--project", str(root), "--locked", "python", "-I", "-m",
            "agent_mail.auto_mail", *sys.argv[1:],
        ]))
