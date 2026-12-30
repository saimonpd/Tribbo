"""PostToolUse: pasa ruff al archivo Python recién editado. Sin .venv no hace nada."""

import json
import os
import subprocess
import sys
from pathlib import Path


def main() -> int:
    root = Path(os.environ.get("CLAUDE_PROJECT_DIR", ".")).resolve()
    ruff = root / ".venv/bin/ruff"
    path = Path(json.load(sys.stdin).get("tool_input", {}).get("file_path", "")).resolve()
    if path.suffix != ".py" or not path.is_relative_to(root) or not path.exists():
        return 0
    if not ruff.exists():
        return 0

    subprocess.run([ruff, "format", "--force-exclude", "--quiet", path], cwd=root)
    # F401 no se corrige solo: borraría imports que se van a usar en la siguiente edición.
    result = subprocess.run(
        [ruff, "check", "--force-exclude", "--fix", "--unfixable", "F401", "--quiet", path],
        cwd=root,
        capture_output=True,
        text=True,
    )
    if result.returncode:
        print(result.stdout + result.stderr, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
