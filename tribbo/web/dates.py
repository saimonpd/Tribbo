"""Fechas de la web: siempre en hora de Madrid y en español, sin depender del sistema."""

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

MADRID = ZoneInfo("Europe/Madrid")
DAYS = ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo")
MONTHS = (
    "enero",
    "febrero",
    "marzo",
    "abril",
    "mayo",
    "junio",
    "julio",
    "agosto",
    "septiembre",
    "octubre",
    "noviembre",
    "diciembre",
)
# Lo que escribe un campo `datetime-local`.
FIELD_FORMAT = "%Y-%m-%dT%H:%M"


def readable(moment: datetime) -> str:
    """«jueves 31 de diciembre de 2026 a las 18:00»."""
    local = moment.astimezone(MADRID)
    day = f"{DAYS[local.weekday()]} {local.day} de {MONTHS[local.month - 1]} de {local.year}"
    return f"{day} a las {local:%H:%M}"


def machine(moment: datetime) -> str:
    """Para el atributo `datetime` de `<time>`."""
    return moment.astimezone(MADRID).isoformat(timespec="minutes")


def to_field(moment: datetime) -> str:
    return moment.astimezone(MADRID).strftime(FIELD_FORMAT)


def from_field(value: str) -> datetime:
    """Lo escrito, en UTC. `ValueError` con un mensaje para enseñar si no sirve.

    En octubre hay una hora que se repite: se toma la primera de las dos.
    """
    try:
        written = datetime.strptime(value, FIELD_FORMAT)
        moment = written.replace(tzinfo=MADRID).astimezone(UTC)
        back = moment.astimezone(MADRID).replace(tzinfo=None)
    except (ValueError, OverflowError):
        raise ValueError("Elige el día y la hora en que acaba.") from None
    if back != written:  # en marzo hay una hora que se salta
        raise ValueError("Esa hora no existe ese día por el cambio de hora. Elige otra.")
    return moment
