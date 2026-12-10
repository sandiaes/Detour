"""Daily call budget shared by external providers (architecture, section 6, rule 3).

The counter is ``app.provider_usage``; a call is reserved atomically *before* it is made, so a
crash or a timeout still counts. The UTC date is the day boundary.

``reserve_call_window`` is the same for a provider whose quota is per month with no stated start:
it holds the calls of any rolling 31 days under a cap (ADR 036).
"""

from datetime import date, timedelta

from sqlalchemy import Engine, text


def reserve_call(engine: Engine, provider: str, daily_budget: int) -> bool:
    """Count one call for today unless the budget is used up. Raises ``SQLAlchemyError`` if the
    database cannot be reached: the caller must then not make the call."""
    with engine.begin() as conn:
        row = conn.execute(
            text(
                "INSERT INTO app.provider_usage (provider, usage_date, calls)"
                " VALUES (:p, (now() AT TIME ZONE 'UTC')::date, 1)"
                " ON CONFLICT (provider, usage_date) DO UPDATE SET calls = provider_usage.calls + 1"
                " WHERE provider_usage.calls < :budget RETURNING calls"
            ),
            {"p": provider, "budget": daily_budget},
        ).first()
    return row is not None


WINDOW_DAYS = 31


def reserve_call_window(
    engine: Engine,
    provider: str,
    *,
    window_cap: int,
    daily_budget: int,
    window_days: int = WINDOW_DAYS,
) -> bool:
    """Count one call unless the last ``window_days`` UTC days (today included) already hold
    ``window_cap`` calls, or today already holds ``daily_budget`` (ADR 036, decision 8).

    A provider that bills by the month but does not say when its month starts (aviationstack)
    is held to a rolling window instead: a window of 31 days never holds more calls than the
    plan's quota, whichever day its month begins. The check and the count happen under one
    advisory lock per provider, so two callers never both take the last call. As ``reserve_call``,
    it is made *before* the call, so a crash or a timeout still counts. The poller passes its own
    share (95) as ``window_cap`` and "Refresh now" the whole quota (100): the last five calls are
    only ever spent on a refresh.
    """
    if window_cap <= 0 or daily_budget <= 0:
        return False
    with engine.begin() as conn:
        conn.execute(
            text("SELECT pg_advisory_xact_lock(hashtext(:key))"),
            {"key": f"usage-window:{provider}"},
        )
        in_window, today = conn.execute(
            text(
                "SELECT COALESCE(sum(calls), 0),"
                " COALESCE(sum(calls) FILTER (WHERE usage_date = (now() AT TIME ZONE 'UTC')::date), 0)"
                " FROM app.provider_usage WHERE provider = :p"
                " AND usage_date > (now() AT TIME ZONE 'UTC')::date - :days"
            ),
            {"p": provider, "days": window_days},
        ).one()
        if in_window >= window_cap or today >= daily_budget:
            return False
        conn.execute(
            text(
                "INSERT INTO app.provider_usage (provider, usage_date, calls)"
                " VALUES (:p, (now() AT TIME ZONE 'UTC')::date, 1)"
                " ON CONFLICT (provider, usage_date) DO UPDATE SET calls = provider_usage.calls + 1"
            ),
            {"p": provider},
        )
    return True


def window_resume_date(
    engine: Engine,
    provider: str,
    *,
    window_cap: int,
    daily_budget: int | None = None,
    window_days: int = WINDOW_DAYS,
) -> date | None:
    """The first UTC day on which a call is allowed again, or ``None`` if one is allowed today.

    The window alone: the day it slides past enough old calls, assuming none is made meanwhile
    ("Flight updates paused until <date>", ADR 036, decision 8). With ``daily_budget`` the day's
    own ceiling counts too: a day already holding that many calls waits for tomorrow. A read only:
    nothing is reserved, so it may be called as often as a screen needs.
    """
    with engine.begin() as conn:
        today = conn.execute(text("SELECT (now() AT TIME ZONE 'UTC')::date")).scalar_one()
        rows = conn.execute(
            text(
                "SELECT usage_date, calls FROM app.provider_usage"
                " WHERE provider = :p AND usage_date > :today - :days"
            ),
            {"p": provider, "days": window_days, "today": today},
        ).all()
    return _allowed_from(today, [(r[0], r[1]) for r in rows], window_cap, daily_budget, window_days)


def _allowed_from(
    today: date,
    rows: list[tuple[date, int]],
    window_cap: int,
    daily_budget: int | None,
    window_days: int,
) -> date | None:
    """``_resume_date`` plus the daily ceiling; the later of the two waits."""
    if window_cap <= 0 or (daily_budget is not None and daily_budget <= 0):
        return today + timedelta(days=window_days)  # nothing may ever be spent: never soon
    by_window = _resume_date(today, rows, window_cap, window_days)
    spent_today = sum(calls for used, calls in rows if used == today)
    by_day = (
        today + timedelta(days=1)
        if daily_budget is not None and spent_today >= daily_budget
        else None
    )
    found = [d for d in (by_window, by_day) if d is not None]
    return max(found) if found else None


def _resume_date(
    today: date, rows: list[tuple[date, int]], window_cap: int, window_days: int
) -> date | None:
    if sum(calls for _, calls in rows) < window_cap:
        return None
    for offset in range(1, window_days + 1):
        day = today + timedelta(days=offset)
        # On ``day`` the window is the ``window_days`` days ending on it.
        remaining = sum(calls for used, calls in rows if used > day - timedelta(days=window_days))
        if remaining < window_cap:
            return day
    return today + timedelta(days=window_days)
