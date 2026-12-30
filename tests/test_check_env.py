"""El comprobador de .env debe detectar errores habituales sin enseñar ningún valor."""

import importlib.util
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "scripts/check_env.py"
spec = importlib.util.spec_from_file_location("check_env", SCRIPT)
check_env = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check_env)

VALID = {
    "DISCORD_GUILD_ID": "100000000000000001",
    "DISCORD_ADMIN_ROLE_ID": "100000000000000002",
    "TWITCH_CHANNEL": "canal_de_prueba",
    "DATABASE_URL": "postgresql+asyncpg://postgres.x:clave@aws-0-eu.pooler.supabase.com:5432/postgres",
    "SESSION_SECRET": "a" * 48,
    "INTERNAL_API_TOKEN": "b" * 48,
}


def problems(**changes: str) -> dict[str, str]:
    return check_env.check_format(VALID | changes, list(VALID))


def test_valid_env_has_no_problems():
    assert problems() == {}


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("DISCORD_GUILD_ID", ""),
        ("DISCORD_GUILD_ID", "mi-servidor"),
        ("TWITCH_CHANNEL", "https://twitch.tv/canal"),
        ("DATABASE_URL", "esto no es una url"),
        ("DATABASE_URL", VALID["DATABASE_URL"].replace("+asyncpg", "")),
        ("DATABASE_URL", VALID["DATABASE_URL"].replace("clave", "[YOUR-PASSWORD]")),
        ("DATABASE_URL", VALID["DATABASE_URL"].replace("clave", "[clave]")),
        ("DATABASE_URL", VALID["DATABASE_URL"].replace("5432", "6543")),
        ("DATABASE_URL", VALID["DATABASE_URL"].replace("clave", "cla@ve")),
        ("SESSION_SECRET", "abc123"),
    ],
)
def test_common_mistakes_are_reported_without_the_value(name: str, value: str):
    found = problems(**{name: value})
    assert list(found) == [name]
    assert not value or value not in found[name]


def test_the_everyone_role_cannot_be_admin():
    found = problems(DISCORD_ADMIN_ROLE_ID=VALID["DISCORD_GUILD_ID"])
    assert found == {"DISCORD_ADMIN_ROLE_ID": "repite el valor de DISCORD_GUILD_ID"}


def test_internal_secrets_must_be_different():
    assert "INTERNAL_API_TOKEN" in problems(INTERNAL_API_TOKEN=VALID["SESSION_SECRET"])


def test_a_loose_secret_is_never_printed(tmp_path, monkeypatch, capsys):
    env_file, example = tmp_path / ".env", tmp_path / ".env.example"
    example.write_text("DISCORD_BOT_TOKEN=\n")
    env_file.write_text("DISCORD_BOT_TOKEN=\nCLAVE_PEGADA_SUELTA\n")
    monkeypatch.setattr(check_env, "ROOT", tmp_path)
    monkeypatch.setattr("sys.argv", ["check_env.py"])

    assert check_env.main() == 1
    output = capsys.readouterr().out
    assert "CLAVE_PEGADA_SUELTA" not in output
    assert "Hay 1 líneas" in output
