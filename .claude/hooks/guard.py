"""PreToolUse: protege .env, evita instalaciones globales y controla los push.

Es una red contra despistes, no una barrera de seguridad: no intenta frenar
comandos ofuscados a propósito.
"""

import json
import os
import re
import shlex
import subprocess
import sys
from dataclasses import dataclass, field
from fnmatch import fnmatch
from pathlib import Path, PurePath

Decision = tuple[str, str]

SECRET: Decision = ("deny", "El archivo .env tiene claves: lo gestiona la persona, no Claude.")
RECURSIVE_SEARCH: Decision = (
    "deny",
    "Esta búsqueda también leería .env. Usa `git grep --untracked` o indica una subcarpeta.",
)
FORCED_ADD: Decision = ("deny", "`git add -f` podría incluir .env: añade los archivos por nombre.")
GLOBAL_INSTALL: Decision = (
    "deny",
    "Nada de instalaciones globales: usa .venv/bin/pip y requirements.txt.",
)
FORCE_PUSH: Decision = ("deny", "Push forzado bloqueado: puede borrar historial en GitHub.")
PUSH_TO_MAIN: Decision = ("ask", "Este push va directo a main. ¿Lo apruebas?")

HEREDOC = re.compile(r"<<-?\s*(['\"]?)(\w+)\1([^\n]*)\n(.*?)^\s*\2\s*$", re.S | re.M)
SUBSTITUTION = re.compile(r"\$\(([^()]*)\)")
BACKTICKS = re.compile(r"`([^`]*)`")
ASSIGNMENT = re.compile(r"^\w+=")
# Un nombre de archivo entre comillas dentro de código, no una mención en un texto.
SECRET_IN_CODE = re.compile(r"['\"/]\.env['\"]", re.I)

KEYWORDS = {"if", "then", "else", "elif", "while", "until", "do", "!", "{"}
# Programas que lanzan otro, con sus opciones que llevan un valor aparte.
WRAPPERS = {
    "sudo": {"-u", "-g"},
    "env": {"-u"},
    "timeout": {"-s", "-k"},
    "xargs": {"-I", "-n", "-P", "-L", "-d"},
    "command": set(),
    "exec": set(),
    "time": set(),
    "nohup": set(),
}
SHELLS = {"bash", "sh", "zsh"}
SYSTEM_MANAGERS = {"brew", "apt", "apt-get", "port", "pipx", "gem", "cargo"}
JS_MANAGERS = {"npm", "pnpm", "yarn", "bun"}
INSTALL_VERBS = {"install", "i", "add", "upgrade", "update", "reinstall"}
GREP_VALUES = {"-A", "-B", "-C", "-m", "--context", "--max-count"}
# Nombran archivos sin enseñar su contenido.
HARMLESS = {"ls", "test", "[", "[[", "echo", "printf", "stat", "chmod"}
HARMLESS_GIT = {"check-ignore", "status", "ls-files", "log", "commit"}


@dataclass
class Command:
    words: list[str] = field(default_factory=list)
    redirects: list[str] = field(default_factory=list)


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


def split_commands(text: str) -> list[Command]:
    """Separa una línea de shell en comandos y aparta los archivos de las redirecciones."""
    text = flatten(text.replace("\\\n", " "))
    lexer = shlex.shlex(text, posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    lexer.commenters = ""
    try:
        tokens = list(lexer)
    except ValueError:  # comillas sin cerrar
        tokens = re.sub(r"([;&|()<>]+)", r" \1 ", text).split()

    commands = [Command()]
    is_target = False
    for token in tokens:
        current = commands[-1]
        if token and set(token) <= set("();&|<>"):
            is_target = bool(set(token) & set("<>")) and not set(token) & set("()")
            if not is_target:
                commands.append(Command())
            elif current.words and current.words[-1].isdigit():
                current.words.pop()  # el 2 de `2>&1`
        elif is_target:
            current.redirects.append(token)
            is_target = False
        else:
            current.words.append(token)
    return [c for c in commands if c.words or c.redirects]


def strip_prefix(words: list[str]) -> list[str]:
    """Quita `if`, `sudo -u root`, `timeout 60`, `VAR=1`… hasta llegar al programa."""
    while words:
        if (with_value := WRAPPERS.get(words[0])) is not None:
            words = words[1:]
            while words and (words[0].startswith("-") or re.fullmatch(r"\d+[smhd]?", words[0])):
                words = words[2:] if words[0] in with_value else words[1:]
        elif words[0] in KEYWORDS or ASSIGNMENT.match(words[0]):
            words = words[1:]
        else:
            break
    return words


def git_subcommand(args: list[str]) -> tuple[str, list[str], str]:
    """Devuelve el subcomando de git, sus argumentos y la carpeta indicada con -C."""
    folder = "."
    while args and args[0].startswith("-"):
        takes_value = args[0] in {"-C", "-c"}
        if args[0] == "-C" and len(args) > 1:
            folder = args[1]
        args = args[2:] if takes_value else args[1:]
    return (args[0], args[1:], folder) if args else ("", [], folder)


def resolve(path: str, cwd: str) -> Path:
    expanded = os.path.expanduser(os.path.expandvars(path))
    return Path(os.path.normpath(os.path.join(cwd, expanded)))


# --- Comprobaciones ---


def is_secret_file(path: str) -> bool:
    name = PurePath(path).name.lower()  # en macOS, .ENV y .env son el mismo archivo
    if name == ".env.example":
        return False
    is_glob = name.startswith(".e") and any(c in name for c in "*?[")
    return name == ".env" or name.startswith(".env.") or (is_glob and fnmatch(".env", name))


def split_search(args: list[str]) -> tuple[list[str], list[str]]:
    """Separa las opciones y las rutas de grep o rg, sin contar el patrón."""
    options, rest = [], []
    has_pattern = False
    values = iter(args)
    for arg in values:
        if arg in GREP_VALUES:
            next(values, None)
        elif arg in {"-e", "-f", "--regexp"}:
            has_pattern = True
            next(values, None)
        elif arg.startswith("-") and arg != "-":
            options.append(arg)
        else:
            rest.append(arg)
    return options, rest if has_pattern else rest[1:]


def check_search(program: str, args: list[str], cwd: str) -> Decision | None:
    options, paths = split_search(args)
    if any(is_secret_file(path) for path in paths):
        return SECRET
    if program == "rg":  # por defecto respeta .gitignore y salta los archivos ocultos
        hidden = "--hidden" in options or "-." in options
        reads_all = ("--no-ignore" in options and hidden) or any(
            re.fullmatch(r"-\w*u\w*u\w*", o) for o in options
        )
    else:
        reads_all = "--recursive" in options or any(re.match(r"-\w*[rR]", o) for o in options)
        if any(o.startswith("--exclude") and ".env" in o for o in options):
            reads_all = False
    project = Path(os.environ.get("CLAUDE_PROJECT_DIR") or cwd).resolve()
    folders = [resolve(path, cwd).resolve() for path in paths or ["."]]
    if reads_all and any(project.is_relative_to(folder) for folder in folders):
        return RECURSIVE_SEARCH
    return None


def check_secrets(program: str, args: list[str], cwd: str) -> Decision | None:
    if program in {"grep", "egrep", "fgrep", "rg"}:
        return check_search(program, args, cwd)
    if program == "dotenv" and {"list", "get"} & set(args):
        return SECRET
    if program == "git":
        subcommand, git_args, _ = git_subcommand(args)
        if subcommand in HARMLESS_GIT:
            return None
        forced = "--force" in git_args or any(re.match(r"-\w*f", a) for a in git_args)
        everything = {".", "./", "*", "-A", "--all"} & set(git_args)
        if subcommand == "add" and forced and everything:
            return FORCED_ADD
    if program in HARMLESS:
        return None
    if program.startswith("python") and any(SECRET_IN_CODE.search(a) for a in args):
        return SECRET
    if any(
        is_secret_file(re.split("[=@]", arg)[-1]) for arg in args if not arg.startswith("--exclude")
    ):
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


def is_on_main(folder: Path) -> bool:
    try:
        result = subprocess.run(
            ["git", "symbolic-ref", "--short", "HEAD"], cwd=folder, capture_output=True, text=True
        )
    except OSError:  # carpeta que no se puede resolver: mejor preguntar
        return True
    return result.stdout.strip() == "main"


def check_push(args: list[str], folder: Path, switched_to_main: bool) -> Decision | None:
    for arg in args:
        if arg.startswith(("--force", "+")) or arg == "--mirror" or re.match(r"-\w*f", arg):
            return FORCE_PUSH
    if "--all" in args or "--branches" in args:
        return PUSH_TO_MAIN

    refs = [a for a in args if not a.startswith("-")][1:]  # el primero es el remoto
    if not refs and "--tags" in args:
        return None
    targets = {ref.split(":")[-1].removeprefix("refs/heads/") for ref in refs} or {"HEAD"}
    if "main" in targets:
        return PUSH_TO_MAIN
    if {"HEAD", "@"} & targets and (switched_to_main or is_on_main(folder)):
        return PUSH_TO_MAIN
    return None


def check_heredoc(program: str, body: str, cwd: str) -> Decision | None:
    """El cuerpo de un heredoc solo importa si lo ejecuta un intérprete."""
    if program in SHELLS:
        return check_bash(body, cwd)
    if program.startswith("python") and SECRET_IN_CODE.search(body):
        return SECRET
    return None


def check_bash(command: str, cwd: str) -> Decision | None:
    results: list[Decision | None] = []
    for match in HEREDOC.finditer(command):
        line = command[: match.start()].rsplit("\n", 1)[-1]
        before = split_commands(line)
        words = strip_prefix(before[-1].words) if before else []
        if words:
            results.append(check_heredoc(PurePath(words[0]).name, match[4], cwd))
    command = HEREDOC.sub(r"\3\n", command)
    results += [check_bash(inner, cwd) for inner in BACKTICKS.findall(command)]

    venv_active = switched_to_main = False
    for item in split_commands(command):
        if any(is_secret_file(target) for target in item.redirects):
            results.append(SECRET)
        # Comandos dentro de otros: "$(…)" y bash -c "…".
        for word in item.words:
            results += [check_bash(inner, cwd) for inner in SUBSTITUTION.findall(word)]
        words = strip_prefix(item.words)
        if not words:
            continue
        program, args = PurePath(words[0]).name, words[1:]
        if program in SHELLS:
            flag = next((i for i, a in enumerate(args) if re.fullmatch(r"-\w*c", a)), None)
            if flag is not None and flag + 1 < len(args):
                results.append(check_bash(args[flag + 1], cwd))

        results.append(check_secrets(program, args, cwd))
        if is_global_install(program, words[0], args, venv_active):
            results.append(GLOBAL_INSTALL)
        if program == "git":
            subcommand, git_args, folder = git_subcommand(args)
            if subcommand == "push":
                results.append(check_push(git_args, resolve(folder, cwd), switched_to_main))
            elif subcommand in {"switch", "checkout"} and "main" in git_args:
                switched_to_main = True
        elif program == "cd" and args:
            cwd = str(resolve(args[0], cwd))
        elif program in {"source", "."} and args and args[0].endswith(".venv/bin/activate"):
            venv_active = True

    found = [result for result in results if result]
    return next((r for r in found if r[0] == "deny"), found[0] if found else None)


def check(data: dict) -> Decision | None:
    tool_input = data.get("tool_input", {})
    if data.get("tool_name") == "Bash":
        return check_bash(tool_input.get("command", ""), data.get("cwd") or os.getcwd())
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
