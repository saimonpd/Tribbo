"""Copia de seguridad diaria: el plan gratis de Supabase no las hace.

    .venv/bin/python -m scripts.backup

Guarda las tablas de Tribbo en /var/backups/tribbo y borra las copias de más de 14 días.
Necesita `pg_dump` de la misma versión que la base de datos, o más nueva.
"""

import logging
import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy.engine import make_url

from tribbo.core.config import get_settings
from tribbo.core.database import SCHEMA, SUPABASE_CA

logger = logging.getLogger("tribbo.backup")

FOLDER = Path("/var/backups/tribbo")
KEEP = timedelta(days=14)
# Una copia normal ocupa más. Menos que esto es señal de que algo ha fallado.
MIN_BYTES = 500


def connection_env(database_url: str) -> dict[str, str]:
    """Datos de conexión como variables: en la línea de comandos los vería todo el sistema."""
    url = make_url(database_url)
    return {
        "PGHOST": url.host or "",
        "PGPORT": str(url.port or 5432),
        "PGUSER": url.username or "",
        "PGPASSWORD": url.password or "",
        "PGDATABASE": url.database or "postgres",
        "PGSSLMODE": "verify-full",
        "PGSSLROOTCERT": str(SUPABASE_CA),
    }


def make_backup(folder: Path, database_url: str, now: datetime) -> Path:
    target = folder / f"tribbo-{now:%Y-%m-%d-%H%M%S}.dump"
    # Con otro nombre hasta que acaba: una copia a medias no debe parecer buena.
    partial = target.with_suffix(".partial")
    command = ["pg_dump", "--format=custom", f"--schema={SCHEMA}", f"--file={partial}"]
    try:
        subprocess.run(  # noqa: S603  (orden fija, sin datos de fuera)
            command,
            env={"PATH": os.environ["PATH"]} | connection_env(database_url),
            check=True,
            timeout=600,
        )
        if partial.stat().st_size < MIN_BYTES:
            raise RuntimeError("la copia ha salido vacía")
        partial.chmod(0o600)
        partial.rename(target)
    finally:
        partial.unlink(missing_ok=True)
    return target


def delete_old(folder: Path, now: datetime) -> int:
    """Solo se llama tras una copia buena: si fallan varios días, no se pierden las que hay."""
    old = [
        path
        for path in folder.glob("tribbo-*.dump")
        if now - datetime.fromtimestamp(path.stat().st_mtime, UTC) > KEEP
    ]
    for path in old:
        path.unlink()
    return len(old)


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    now = datetime.now(UTC)
    try:
        target = make_backup(FOLDER, get_settings().database_url.get_secret_value(), now)
    except FileNotFoundError:
        logger.error("Falta pg_dump o la carpeta %s", FOLDER)
        return 1
    except (subprocess.SubprocessError, OSError, RuntimeError) as error:
        logger.error("No se ha hecho la copia (%s)", type(error).__name__)
        return 1
    logger.info("Copia hecha: %s. Antiguas borradas: %s", target.name, delete_old(FOLDER, now))
    return 0


if __name__ == "__main__":
    sys.exit(main())
