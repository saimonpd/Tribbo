"""Tests de los hooks. Solo usan la librería estándar: funcionan también sin .venv con
`python3.13 -m unittest tests/test_hooks.py`."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
HOOKS = PROJECT / ".claude/hooks"


def run_hook(name: str, data: dict, project: str | None = None) -> subprocess.CompletedProcess:
    env = {**os.environ, "CLAUDE_PROJECT_DIR": project or str(PROJECT)}
    return subprocess.run(
        [sys.executable, HOOKS / name],
        input=json.dumps(data),
        capture_output=True,
        text=True,
        env=env,
    )


def decision(tool: str, cwd: str | None = None, **tool_input: str) -> str | None:
    data = {"tool_name": tool, "tool_input": tool_input, "cwd": cwd or str(PROJECT)}
    result = run_hook("guard.py", data)
    assert result.returncode == 0, result.stderr
    if not result.stdout:
        return None
    return json.loads(result.stdout)["hookSpecificOutput"]["permissionDecision"]


class GuardTests(unittest.TestCase):
    def assert_commands(
        self, expected: str | None, commands: list[str], cwd: str | None = None
    ) -> None:
        for command in commands:
            with self.subTest(command=command):
                self.assertEqual(decision("Bash", command=command, cwd=cwd), expected)

    def test_secret_files(self):
        for tool in ("Read", "Edit", "Write"):
            for name in (".env", ".ENV", ".env.production"):
                self.assertEqual(decision(tool, file_path=f"/x/Tribbo/{name}"), "deny")
            self.assertIsNone(decision(tool, file_path="/x/Tribbo/.env.example"))
            self.assertIsNone(decision(tool, file_path="/x/Tribbo/app/env.py"))
        self.assertEqual(decision("Grep", pattern="TOKEN", path=".env"), "deny")
        self.assertEqual(decision("Grep", pattern="TOKEN", glob=".env*"), "deny")
        self.assertIsNone(decision("Grep", pattern=".env", path="docs"))

    def test_commands_that_show_secrets(self):
        self.assert_commands(
            "deny",
            [
                "cat .env",
                "cat .ENV",
                "cat .env*",
                "cat '.env';ls",
                "ls && source ./.env",
                "git add -f .env",
                "cp .env.example .env",
                "grep X <.env",
                "grep TOKEN .env",
                "grep -rn TOKEN .",
                f"grep -rn TOKEN {PROJECT}",
                "grep -rn TOKEN 2>/dev/null",
                "grep -r -A 3 TOKEN",
                "cd docs && grep -rn TOKEN ..",
                "rg -uuu TOKEN .",
                "dotenv list",
                "git add -f .",
                "echo `cat .env`",
                "python3 - <<'EOF'\nprint(open('.env').read())\nEOF",
                "bash <<'EOF'\ncat .env\nEOF",
                "git -C ~/no-existe push; cat .env",
                "grep -r TOKEN",
                'echo "$(cat .env)"',
                "echo X >> .env",
                "bash -c 'cat .env'",
                "python3 -c \"print(open('.env').read())\"",
                "echo $(date); cat .env",
            ],
        )

    def test_commands_that_only_mention_secrets(self):
        self.assert_commands(
            None,
            [
                "cat .env.example",
                "ls -la .env",
                "chmod 600 .env",
                "cd /tmp && grep -rn TOKEN .",
                "rg TOKEN .",
                "git add -f docs/guia.md",
                "python3 - <<'EOF'\ntexto = 'El archivo `.env` no se sube'\nEOF",
                "test -f .env && echo hay",
                "git check-ignore .env",
                "grep -n .env .gitignore",
                "grep -rn TOKEN docs",
                "grep -rn --exclude='.env*' TOKEN .",
                "echo '.env' >> .gitignore",
                "ls # cat .env",
                "git commit -m 'Protege el .env'",
                "git commit -F - <<'EOF'\nProtege el archivo .env y no l'olvides\nEOF",
                "ls .venv",
            ],
        )

    def test_global_installs(self):
        self.assert_commands(
            "deny",
            [
                "pip install httpx",
                "python3.13 -m pip install -r requirements.txt",
                "python3 -I -m pip install httpx",
                "python3 -mpip install httpx",
                "cd app && pip3 install httpx",
                "x=$(pwd); pip install httpx",
                "(ls)&& pip install httpx",
                "ls\n# don't\npip install httpx",
                "if true; then pip install httpx; fi",
                "timeout 60 pip install httpx",
                "sudo -H pip install httpx",
                "sudo -u root pip install httpx",
                "timeout -s KILL 60 pip install httpx",
                "bash -lc 'pip install httpx'",
                'bash -c "pip install httpx"',
                "uv pip install --system httpx",
                "brew install postgresql",
                "brew upgrade",
                "sudo apt-get install -y nginx",
                "npm install -g pnpm",
                "yarn global add pnpm",
            ],
        )
        self.assert_commands(
            None,
            [
                ".venv/bin/pip install -r requirements.txt",
                ".venv/bin/python -m pip install -r requirements.txt",
                "source .venv/bin/activate && pip install -r requirements.txt",
                "source .venv/bin/activate 2>/dev/null && pip install httpx",
                "python3.13 -m venv .venv",
                "pip list",
                "npm ls -g",
                "echo 'pip install httpx'",
            ],
        )

    def test_force_push(self):
        self.assert_commands(
            "deny",
            [
                "git push --force",
                "git push -f origin fase-1",
                "git push --force-with-lease",
                "git -C /x push origin +fase-1",
                "git push origin main && git push -uf origin fase-1",
                "echo $(date); git push -f",
                "(cd a && ls); git push --force",
            ],
        )

    def test_push_to_main(self):
        named = ["git push origin main", "git push origin HEAD:main", "git push --all"]
        implicit = [
            "git push",
            "git push origin",
            "git push -u origin HEAD",
            "git push 2>&1 | tail -5",
            "git push -u origin 2>/dev/null",
        ]
        with tempfile.TemporaryDirectory() as repo:
            subprocess.run(["git", "init", "-q", "-b", "main", repo], check=True)
            self.assert_commands("ask", named + implicit, cwd=repo)
            self.assert_commands("ask", [f"git -C {repo} push"], cwd="/")
            self.assert_commands(
                None,
                ["git push -u origin fase-1-base", "git status", "git commit -m push"],
                cwd=repo,
            )
            branch = ["git", "-C", repo, "symbolic-ref", "HEAD", "refs/heads/fase-1-base"]
            subprocess.run(branch, check=True)
            self.assert_commands("ask", named, cwd=repo)
            self.assert_commands(None, implicit, cwd=repo)
            self.assert_commands("ask", ["git switch main && git push"], cwd=repo)
            self.assert_commands("ask", ["git -C ~/no-existe push"], cwd=repo)


class QuietWithoutVenvTests(unittest.TestCase):
    def test_hooks_do_nothing(self):
        with tempfile.TemporaryDirectory() as project:
            file = Path(project, "a.py")
            file.write_text("x=1\n")
            data = {"tool_input": {"file_path": str(file)}}
            for hook in ("format_python.py", "run_tests.py"):
                with self.subTest(hook=hook):
                    result = run_hook(hook, data, project)
                    self.assertEqual((result.returncode, result.stderr), (0, ""))
            self.assertEqual(file.read_text(), "x=1\n")


if __name__ == "__main__":
    unittest.main()
