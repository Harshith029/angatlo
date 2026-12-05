"""India's clock. The day on her label and in her answers ("today") is India's, midnight to midnight IST,
while the bot's clock runs in UTC: between midnight and 5:30 am in India, UTC still shows the day before."""
from datetime import UTC, date, datetime, timedelta, timezone

INDIA = timezone(timedelta(hours=5, minutes=30), "IST")


def india_time(moment: datetime) -> datetime:
    """This moment on India's clock. A moment with no timezone counts as UTC, as the bot's clock gives."""
    aware = moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)
    return aware.astimezone(INDIA)


def india_date(moment: datetime) -> date:
    """The date in India at this moment. A moment with no timezone counts as UTC, as the bot's clock gives."""
    return india_time(moment).date()


def india_clock(moment: datetime, with_year: bool = False) -> str:
    """This moment as India's clock shows it, such as "1 Dec, 01:05", or "1 Dec 2026, 01:05". A moment with
    no timezone counts as UTC."""
    aware = moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)
    local = aware.astimezone(INDIA)
    return f"{local.day} {local:%b %Y, %H:%M}" if with_year else f"{local.day} {local:%b, %H:%M}"
