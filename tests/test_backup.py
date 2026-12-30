import os
import subprocess
from datetime import UTC, datetime, timedelta

import pytest

from scripts import backup

NOW = datetime(2027, 1, 20, 5, tzinfo=UTC)
URL = "postgresql+asyncpg://postgres.x:cl%40ve@db.example:5432/postgres"


@pytest.fixture
def pg_dump(monkeypatch):
    """pg_dump simulado: escribe un archivo del tamaño indicado."""
    calls = []

    def install(size: int = 1000, fails: bool = False):
        def run(command, *, env, **_):
            calls.append((command, env))
            path = command[-1].removeprefix("--file=")
            with open(path, "wb") as file:
                file.write(b"x" * size)
            if fails:
                raise subprocess.CalledProcessError(1, command)

        monkeypatch.setattr(backup.subprocess, "run", run)
        return calls

    return install


def test_backup_is_private_and_the_password_is_not_in_the_command(tmp_path, pg_dump):
    calls = pg_dump()
    target = backup.make_backup(tmp_path, URL, NOW)
    command, env = calls[0]
    assert target.name == "tribbo-2027-01-20-050000.dump"
    assert target.stat().st_mode & 0o777 == 0o600
    assert "ve@" not in " ".join(command)
    assert (env["PGPASSWORD"], env["PGSSLMODE"]) == ("cl@ve", "verify-full")


@pytest.mark.parametrize("problem", [{"size": 0}, {"fails": True}])
def test_a_failed_backup_leaves_nothing_behind(tmp_path, pg_dump, problem):
    pg_dump(**problem)
    with pytest.raises((RuntimeError, subprocess.CalledProcessError)):
        backup.make_backup(tmp_path, URL, NOW)
    assert list(tmp_path.iterdir()) == []


def test_only_our_old_backups_are_deleted(tmp_path):
    for name, days in (("tribbo-a.dump", 15), ("tribbo-b.dump", 13), ("otra.dump", 99)):
        path = tmp_path / name
        path.touch()
        when = (NOW - timedelta(days=days)).timestamp()
        os.utime(path, (when, when))
    assert backup.delete_old(tmp_path, NOW) == 1
    assert sorted(p.name for p in tmp_path.iterdir()) == ["otra.dump", "tribbo-b.dump"]
