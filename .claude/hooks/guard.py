"""PreToolUse: protege .env, evita instalaciones globales y controla los push.

Es una red contra despistes, no una barrera de seguridad: no intenta frenar
comandos ofuscados a propósito.
"""

import json
import re
import shlex
import subprocess
import sys
from fnmatch import fnmatch
from pathlib import PurePath

Decision = tuple[str, str]

SECRET: Decision = ("deny", "El archivo .env tiene claves: lo gestiona la persona, no Claude.")
RECURSIVE_GREP: Decision = (
    "deny",
    "Esta búsqueda también leería .env. Usa `git grep --untracked` o indica una subcarpeta.",
)
GLOBAL_INSTALL: Decision = (
    "deny",
    "Nada de instalaciones globales: usa .venv/bin/pip y requirements.txt.",
)
FORCE_PUSH: Decision = ("deny", "Push forzado bloqueado: puede borrar historial en GitHub.")
PUSH_TO_MAIN: Decision = ("ask", "Este push va directo a main. ¿Lo apruebas?")

HEREDOC = re.compile(r"<<-?\s*(['\"]?)(\w+)\1([^\n]*)\n.*?^\s*\2\s*$", re.S | re.M)
SUBSTITUTION = re.compile(r"\$\(([^()]*)\)")
ASSIGNMENT = re.compile(r"^\w+=")
SECRET_IN_CODE = re.compile(r"(?<![\w.])\.env(?![\w.])", re.I)

KEYWORDS = {"if", "then", "else", "elif", "while", "until", "do", "!", "{"}
WRAPPERS = {"sudo", "command", "exec", "time", "nohup", "env", "timeout", "xargs"}
SHELLS = {"bash", "sh", "zsh"}
SYSTEM_MANAGERS = {"brew", "apt", "apt-get", "port", "pipx", "gem", "cargo"}
JS_MANAGERS = {"npm", "pnpm", "yarn", "bun"}
INSTALL_VERBS = {"install", "i", "add", "upgrade", "update", "reinstall"}
# Nombran archivos sin enseñar su contenido.
HARMLESS = {"ls", "test", "[", "[[", "echo", "printf", "stat"}
HARMLESS_GIT = {"check-ignore", "status", "ls-files", "log", "commit"}


# --- Lectura de la línea de shell ---


def flatten(text: str) -> str:
    """Quita los comentarios y cambia los saltos de línea por `;`, respetando las comillas."""
    out: list[str] = []
    quote = ""
    i = 0
    while i < len(text):
        char = text[i]
        if char == "\\" and quote != "'":
            out.append(text[i : i + 2])
            i += 2
            continue
        if quote:
            quote = "" if char == quote else quote
        elif char in "'\"":
            quote = char
        elif char == "#" and (i == 0 or text[i - 1] in " \t\n;&|("):
            while i < len(text) and text[i] != "\n":
                i += 1
            continue
        elif char == "\n":
            char = " ; "
        out.append(char)
        i += 1
    return "".join(out)


def split_commands(command: str) -> list[list[str]]:
    """Separa una línea de shell en comandos, sin el cuerpo de los heredoc."""
    text = flatten(HEREDOC.sub(r"\3\n", command).replace("\\\n", " "))
    lexer = shlex.shlex(text, posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    lexer.commenters = ""
    try:
        tokens = list(lexer)
    except ValueError:  # comillas sin cerrar
        tokens = re.sub(r"([;&|()]+)", r" \1 ", text).split()

    commands: list[list[str]] = [[]]
    for token in tokens:
        if token and set(token) <= set("();&|"):
            commands.append([])
        else:
            commands[-1].append(token)
    return [c for c in commands if c]


def strip_prefix(words: list[str]) -> list[str]:
    """Quita `if`, `sudo -H`, `timeout 60`, `VAR=1`… hasta llegar al programa."""
    while words:
        if words[0] in WRAPPERS:
            words = words[1:]
            while words and (words[0].startswith("-") or re.fullmatch(r"\d+[smhd]?", words[0])):
                words = words[1:]
        elif words[0] in KEYWORDS or ASSIGNMENT.match(words[0]):
            words = words[1:]
        else:
            break
    return words


def git_subcommand(args: list[str]) -> tuple[str, list[str], str | None]:
    """Devuelve el subcomando de git, sus argumentos y la carpeta indicada con -C."""
    folder = None
    while args and args[0].startswith("-"):
        takes_value = args[0] in {"-C", "-c"}
        if args[0] == "-C" and len(args) > 1:
            folder = args[1]
        args = args[2:] if takes_value else args[1:]
    return (args[0], args[1:], folder) if args else ("", [], folder)


# --- Comprobaciones ---


def is_secret_file(path: str) -> bool:
    name = PurePath(path).name.lower()  # en macOS, .ENV y .env son el mismo archivo
    if name == ".env.example":
        return False
    is_glob = name.startswith(".e") and any(c in name for c in "*?[")
    return name == ".env" or name.startswith(".env.") or (is_glob and fnmatch(".env", name))


def check_secrets(program: str, args: list[str]) -> Decision | None:
    git_command = git_subcommand(args)[0] if program == "git" else ""
    if program in HARMLESS or git_command in HARMLESS_GIT:
        # Solo importa si redirige hacia .env o desde él.
        args = [b for a, b in zip(args, args[1:], strict=False) if set(a) <= set("<>&|")]
    elif program in {"grep", "egrep", "fgrep", "rg"}:
        options = [a for a in args if a.startswith("-")]
        paths = [a for a in args if not a.startswith("-")][1:]  # el primero es el patrón
        recursive = "--recursive" in options or any(re.match(r"-\w*[rR]", o) for o in options)
        excluded = any(o.startswith("--exclude") and ".env" in o for o in options)
        everything = not paths or any(p in {".", "./", "*"} for p in paths)
        if program != "rg" and recursive and everything and not excluded:
            return RECURSIVE_GREP
        args = paths
    elif program.startswith("python") and "-c" in args:
        if any(SECRET_IN_CODE.search(a) for a in args):
            return SECRET

    for arg in args:
        if not arg.startswith("--exclude") and is_secret_file(re.split("[=@]", arg)[-1]):
            return SECRET
    return None


def is_global_install(program: str, path: str, args: list[str], venv_active: bool) -> bool:
    verb = next((a for a in args if not a.startswith("-")), "")
    if program in SYSTEM_MANAGERS:
        # `apt update` y `brew update` solo refrescan el catálogo.
        return verb in INSTALL_VERBS - {"update"}
    if program in JS_MANAGERS:
        if verb == "global":
            return any(a in INSTALL_VERBS for a in args)
        return verb in INSTALL_VERBS and ("-g" in args or "--global" in args)
    uses_pip = (
        program.startswith("pip")
        or program == "uv"
        or (program.startswith("python") and ("pip" in args or "-mpip" in args))
    )
    in_venv = venv_active or ".venv" in PurePath(path).parts
    return uses_pip and "install" in args and not in_venv


def current_branch(folder: str | None) -> str:
    result = subprocess.run(
        ["git", "symbolic-ref", "--short", "HEAD"], cwd=folder, capture_output=True, text=True
    )
    return result.stdout.strip()


def check_push(args: list[str], cwd: str | None) -> Decision | None:
    subcommand, args, folder = git_subcommand(args)
    if subcommand != "push":
        return None
    for arg in args:
        if arg.startswith(("--force", "+")) or arg == "--mirror" or re.match(r"-\w*f", arg):
            return FORCE_PUSH
    if "--all" in args or "--branches" in args:
        return PUSH_TO_MAIN

    refs = [a for a in args if not a.startswith("-")][1:]  # el primero es el remoto
    if not refs and "--tags" in args:
        return None
    targets = [ref.split(":")[-1].removeprefix("refs/heads/") for ref in refs] or ["HEAD"]
    if "main" in targets:
        return PUSH_TO_MAIN
    if {"HEAD", "@"} & set(targets):
        where = str(PurePath(cwd or ".", folder or "."))
        if current_branch(where) == "main":
            return PUSH_TO_MAIN
    return None


def check_bash(command: str, cwd: str | None = None) -> Decision | None:
    venv_active = False
    question = None
    for raw in split_commands(command):
        words = strip_prefix(raw)
        if not words:
            continue
        program, args = PurePath(words[0]).name, words[1:]
        if program in {"source", "."} and args and args[0].endswith(".venv/bin/activate"):
            venv_active = True

        # Comandos dentro de otros: bash -c "…" y "$(…)".
        nested = [inner for word in raw for inner in SUBSTITUTION.findall(word)]
        if program in SHELLS and "-c" in args[:-1]:
            nested.append(args[args.index("-c") + 1])
        results = [check_bash(inner, cwd) for inner in nested]

        results.append(check_secrets(program, args))
        if is_global_install(program, words[0], args, venv_active):
            results.append(GLOBAL_INSTALL)
        if program == "git":
            results.append(check_push(args, cwd))

        for result in filter(None, results):
            if result[0] == "deny":
                return result
            question = result
    return question


def check(data: dict) -> Decision | None:
    tool_input = data.get("tool_input", {})
    if data.get("tool_name") == "Bash":
        return check_bash(tool_input.get("command", ""), data.get("cwd"))
    # Read, Edit y Write usan file_path; Grep, path y glob.
    paths = [tool_input.get(key) or "" for key in ("file_path", "path", "glob")]
    return SECRET if any(is_secret_file(path) for path in paths) else None


def main() -> None:
    result = check(json.load(sys.stdin))
    if result:
        decision, reason = result
        output = {
            "hookEventName": "PreToolUse",
            "permissionDecision": decision,
            "permissionDecisionReason": reason,
        }
        print(json.dumps({"hookSpecificOutput": output}))


if __name__ == "__main__":
    main()
