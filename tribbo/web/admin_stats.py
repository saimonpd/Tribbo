"""Panel de admins: las estadísticas."""

from dataclasses import dataclass
from datetime import UTC, date, datetime

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from tribbo.api.auth import Admin
from tribbo.core import stats
from tribbo.core.models import DailyStats
from tribbo.web import dates
from tribbo.web.admin import SECTIONS, STATS_PATH
from tribbo.web.rendering import show

router = APIRouter(prefix=STATS_PATH)

PERIODS = (7, 30, 90)
DEFAULT_PERIOD = 30


@dataclass(frozen=True)
class Chart:
    """La evolución de miembros, en una caja de 100 × 100 que la plantilla estira a lo ancho."""

    line: str  # puntos de la línea
    area: str  # la línea cerrada por abajo, para rellenar
    dots: list[str]  # solo con pocos días: con muchos se pisarían
    ticks: tuple[int, int, int]  # arriba, en medio y abajo
    first: str
    last: str
    axis: tuple[str, str]  # las dos fechas abreviadas, para que quepan bajo la gráfica


MAX_DOTS = 14


def build_chart(history: list[DailyStats]) -> Chart | None:
    """`None` si no hay al menos dos días que unir."""
    if len(history) < 2:
        return None
    values = [day.members for day in history]
    low, high = min(values), max(values)
    if low == high:  # la línea va por el medio
        low = max(0, low - 1)
        high = low + 2
    elif (high - low) % 2:  # así la marca de en medio es un número entero
        high += 1
    start = history[0].day
    span = (history[-1].day - start).days
    points = [
        # Cada punto, en su fecha: un corte del bot no junta los días.
        (100 * (day.day - start).days / span, 100 * (high - day.members) / (high - low))
        for day in history
    ]
    line = " ".join(f"{x:.2f},{y:.2f}" for x, y in points)
    return Chart(
        line=line,
        area=f"0,100 {line} 100,100",
        dots=[f"M{x:.2f} {y:.2f}h0.001" for x, y in points] if len(points) <= MAX_DOTS else [],
        ticks=(high, (high + low) // 2, low),
        first=dates.short_day(start),
        last=dates.short_day(history[-1].day),
        axis=(axis_day(start), axis_day(history[-1].day)),
    )


def axis_day(day: date) -> str:
    """«31 dic»."""
    return f"{day.day} {dates.MONTHS[day.month - 1][:3]}"


def number(value: float) -> str:
    """Con punto para los miles y coma para los decimales, como se escribe en España."""
    text = f"{value:,.1f}".removesuffix(".0")
    text = text.translate(str.maketrans(",.", ".,"))
    # Hasta cuatro cifras no se separa: «1234», pero «12.345».
    return text.replace(".", "") if 1000 <= abs(value) < 10_000 else text


@router.get("")
async def read_stats(request: Request, member: Admin, dias: str = "") -> HTMLResponse:
    days = next((period for period in PERIODS if str(period) == dias), DEFAULT_PERIOD)
    async with request.app.state.sessions() as session:
        summary = await stats.summary(session, datetime.now(UTC), days)
    return show(
        request,
        "admin_stats.html",
        member,
        sections=SECTIONS,
        summary=summary,
        chart=build_chart(summary.history),
        periods=PERIODS,
        retention_days=stats.RETENTION_DAYS,
        number=number,
        short_day=dates.short_day,
    )
