"""Stop: lanza los tests si hay cambios en Python sin commit. Sin .venv no hace nada."""

import json
import os
import subprocess
import sys
from pathlib import Path

NO_TESTS_COLLECTED = 5


def main() -> int:
    # stop_hook_active indica que ya se avisó una vez: así no se entra en bucle.
    if json.load(sys.stdin).get("stop_hook_active"):
        return 0
    root = Path(os.environ.get("CLAUDE_PROJECT_DIR", ".")).resolve()
    python = root / ".venv/bin/python"
    if not (root / ".venv/bin/pytest").exists():
        return 0

    changes = subprocess.run(
        ["git", "status", "--porcelain", "--untracked-files=all", "--", "*.py"],
        cwd=root,
        capture_output=True,
        text=True,
    )
    if not changes.stdout.strip():
        return 0

    try:
        result = subprocess.run(
            [python, "-m", "pytest", "-q", "-x"],
            cwd=root,
            capture_output=True,
            text=True,
            timeout=120,
        )
    except subprocess.TimeoutExpired:
        print("Los tests han tardado más de 2 minutos y se han parado.", file=sys.stderr)
        return 2
    if result.returncode not in (0, NO_TESTS_COLLECTED):
        output = result.stdout[-3000:] + result.stderr[-1000:]
        print("Hay tests que fallan:\n" + output, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
