"""The monthly budget window and the flight-status cache, on a real database (ADR 036, step 3).

No network call: the budget and the cache only count and store. The 31-day window is rolling
(decision 8): the Free plan's month has no stated start, so the cap is held over any 31 days.
"""

import json
import threading
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import psycopg
import pytest
from sqlalchemy import Engine, create_engine

from detour_api.adapters.aviationstack import FlightStatus, parse_flight_status
from detour_api.adapters.budget import _resume_date, reserve_call_window, window_resume_date
from detour_api.flights import status_cache
from tests.import_helpers import migrate

FIXTURES = Path(__file__).parent / "fixtures" / "aviationstack"
P = "aviationstack"
TODAY = date(2026, 12, 10)

# -- the window, as pure arithmetic --------------------------------------------------------------


def test_the_resume_date_is_when_the_window_slides_below_the_cap() -> None:
    d = timedelta(days=1)
    # 95 calls: 40 thirty days ago, 55 today. The old ones leave the window tomorrow.
    rows = [(TODAY - 30 * d, 40), (TODAY, 55)]
    assert _resume_date(TODAY, rows, 95, 31) == TODAY + d
    # Spread over 19 days, 5 a day: once the oldest day leaves, 90 < 95 is enough.
    spread = [(TODAY - i * d, 5) for i in range(19)]
    assert (
        _resume_date(TODAY, spread, 95, 31) == TODAY + 13 * d
    )  # the day 18 days ago slides out on day 13
    assert _resume_date(TODAY, [(TODAY, 94)], 95, 31) is None
    assert _resume_date(TODAY, [], 95, 31) is None
    # Nothing slides out for a month when all the calls were today.
    assert _resume_date(TODAY, [(TODAY, 95)], 95, 31) == TODAY + 31 * d


# -- on a database ---------------------------------------------------------------------------------


@pytest.fixture
def engine(scratch_database_url: str, monkeypatch: pytest.MonkeyPatch) -> Iterator[Engine]:
    migrate(scratch_database_url, monkeypatch)
    eng = create_engine(scratch_database_url.replace("postgresql://", "postgresql+psycopg://", 1))
    yield eng
    eng.dispose()


@pytest.fixture
def url(scratch_database_url: str) -> str:
    return scratch_database_url


def seed(url: str, rows: list[tuple[str, int, int]]) -> None:
    """(provider, days ago, calls)."""
    with psycopg.connect(url, autocommit=True) as conn:
        for provider, ago, calls in rows:
            conn.execute(
                "INSERT INTO app.provider_usage (provider, usage_date, calls)"
                " VALUES (%s, (now() AT TIME ZONE 'UTC')::date - %s, %s)",
                (provider, ago, calls),
            )


def total(url: str, provider: str = P) -> int:
    with psycopg.connect(url) as conn:
        row = conn.execute(
            "SELECT COALESCE(sum(calls), 0) FROM app.provider_usage WHERE provider = %s",
            (provider,),
        ).fetchone()
    assert row is not None
    return int(row[0])


def reserve(engine: Engine, cap: int = 95, daily: int = 1000) -> bool:
    return reserve_call_window(engine, P, window_cap=cap, daily_budget=daily)


def test_the_budget_refuses_the_96th_call_of_a_month(engine: Engine, url: str) -> None:
    # 94 calls spread over the last 10 days (never more than 10 a day), under a daily budget of 20.
    seed(url, [(P, ago, 10) for ago in range(1, 10)] + [(P, 10, 4)])
    assert total(url) == 94
    assert reserve(engine, 95, 20) is True  # the 95th
    assert reserve(engine, 95, 20) is False  # the 96th
    assert total(url) == 95  # a refused call is not counted


def test_refresh_may_use_the_last_five_and_not_a_101st(engine: Engine, url: str) -> None:
    seed(url, [(P, ago, 19) for ago in range(1, 6)])  # 95 calls
    assert reserve(engine, 95, 20) is False  # the poller's share is spent
    for _ in range(5):
        assert reserve(engine, 100, 20) is True  # "Refresh now" has five left
    assert reserve(engine, 100, 20) is False  # the 101st
    assert total(url) == 100


def test_a_fresh_database_allows_exactly_the_daily_ceiling_today(engine: Engine, url: str) -> None:
    assert [reserve(engine, 95, 20) for _ in range(22)] == [True] * 20 + [False] * 2
    assert total(url) == 20


def test_calls_older_than_31_days_leave_the_window(engine: Engine, url: str) -> None:
    seed(url, [(P, 31, 90), (P, 30, 5)])  # 31 days ago is out, 30 days ago is the oldest day in
    assert reserve(engine, 95, 20) is True  # 5 in the window, so the 6th is allowed
    seed(url, [(P, 29, 89)])  # now 5 + 89 + 1 = 95 in the window
    assert reserve(engine, 95, 20) is False


def test_other_providers_do_not_share_the_window(engine: Engine, url: str) -> None:
    seed(url, [("photon", ago, 300) for ago in range(0, 20)])
    assert reserve(engine, 95, 20) is True
    assert total(url, "photon") == 6000


def test_a_zero_budget_means_no_calls_and_counts_nothing(engine: Engine, url: str) -> None:
    assert reserve(engine, 0, 20) is False
    assert reserve(engine, 95, 0) is False
    assert total(url) == 0


def test_two_callers_never_take_the_last_call(engine: Engine, url: str) -> None:
    seed(url, [(P, ago, 19) for ago in range(1, 6)])  # 95 calls... one fewer is left to take
    seed(url, [(P, 0, 0)])
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute(
            "UPDATE app.provider_usage SET calls = 15 WHERE provider = %s AND usage_date = (now() AT TIME ZONE 'UTC')::date - 1",
            (P,),
        )  # 91 in the window: four calls are left under 95
    results: list[bool] = []
    barrier = threading.Barrier(12)

    def go() -> None:
        barrier.wait()
        results.append(reserve(engine, 95, 20))

    threads = [threading.Thread(target=go) for _ in range(12)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(results) == [False] * 8 + [True] * 4
    assert total(url) == 95


def test_the_resume_date_reads_the_database(engine: Engine, url: str) -> None:
    assert window_resume_date(engine, P, window_cap=95) is None
    seed(url, [(P, 25, 40), (P, 3, 55)])
    resume = window_resume_date(engine, P, window_cap=95)
    with psycopg.connect(url) as conn:
        row = conn.execute("SELECT (now() AT TIME ZONE 'UTC')::date").fetchone()
    assert row is not None
    today: date = row[0]
    # The 40 calls of 25 days ago slide out of the 31-day window 6 days from now.
    assert resume == today + timedelta(days=6)


# -- the cache -------------------------------------------------------------------------------------


def snapshot(name: str = "flights-documented.json") -> FlightStatus:
    payload = json.loads((FIXTURES / name).read_text())
    status = parse_flight_status(
        payload, "AA", "1004", date(2019, 12, 12), fetched_at=datetime(2026, 12, 10, 9, tzinfo=UTC)
    )
    assert status is not None
    return status


FETCHED = datetime(2026, 12, 10, 9, 0, tzinfo=UTC)
NEXT = FETCHED + timedelta(minutes=90)


def test_a_snapshot_is_stored_once_per_flight_and_replaced_on_the_next_answer(
    engine: Engine,
) -> None:
    day = date(2019, 12, 12)
    assert status_cache.get(engine, "AA", "1004", day) is None
    active = snapshot()
    status_cache.put(engine, "AA", "1004", day, active, fetched_at=FETCHED, next_check_at=NEXT)
    cached = status_cache.get(engine, "AA", "1004", day)
    assert cached is not None
    assert cached.status == active
    assert (cached.fetched_at, cached.next_check_at) == (FETCHED, NEXT)
    assert cached.retain_until == datetime(2019, 12, 12, 4, 20, tzinfo=UTC) + timedelta(days=7)
    # The next answer replaces it: still one row.
    landed = snapshot("flights-landed-variant.json")
    status_cache.put(engine, "AA", "1004", day, landed, fetched_at=NEXT, next_check_at=None)
    again = status_cache.get(engine, "AA", "1004", day)
    assert again is not None and again.status == landed and again.next_check_at is None
    with engine.connect() as conn:
        from sqlalchemy import text

        assert conn.execute(text("SELECT count(*) FROM app.flight_status")).scalar_one() == 1


def test_another_date_or_number_is_another_row(engine: Engine) -> None:
    for number, day in (
        ("1004", date(2026, 12, 12)),
        ("1004", date(2026, 12, 13)),
        ("1005", date(2026, 12, 12)),
    ):
        status_cache.put(
            engine, "AA", number, day, snapshot(), fetched_at=FETCHED, next_check_at=NEXT
        )
    assert status_cache.get(engine, "AA", "1004", date(2026, 12, 14)) is None
    assert status_cache.get(engine, "AA", "1005", date(2026, 12, 12)) is not None


def test_a_flight_the_provider_did_not_have_is_cached_as_such(engine: Engine) -> None:
    day = date(2026, 12, 12)
    status_cache.put(engine, "TP", "1234", day, None, fetched_at=FETCHED, next_check_at=NEXT)
    cached = status_cache.get(engine, "TP", "1234", day)
    assert cached is not None and cached.status is None and cached.next_check_at == NEXT
    # With nothing from the provider the row is kept to the end of the day after the departure,
    # plus the 7 days.
    assert cached.retain_until == datetime(2026, 12, 14, tzinfo=UTC) + timedelta(days=7)


def test_next_check_can_be_moved_or_dropped(engine: Engine) -> None:
    day = date(2026, 12, 12)
    assert status_cache.set_next_check(engine, "TP", "1234", day, NEXT) is False  # not cached
    status_cache.put(engine, "TP", "1234", day, snapshot(), fetched_at=FETCHED, next_check_at=NEXT)
    later = NEXT + timedelta(hours=1)
    assert status_cache.set_next_check(engine, "TP", "1234", day, later) is True
    moved = status_cache.get(engine, "TP", "1234", day)
    assert moved is not None and moved.next_check_at == later
    status_cache.set_next_check(engine, "TP", "1234", day, None)
    dropped = status_cache.get(engine, "TP", "1234", day)
    assert dropped is not None and dropped.next_check_at is None


def test_rows_are_deleted_after_their_retention(engine: Engine) -> None:
    day = date(2026, 12, 12)
    now = datetime.now(UTC)
    status_cache.put(
        engine,
        "TP",
        "1",
        day,
        snapshot(),
        fetched_at=FETCHED,
        next_check_at=None,
        retain=now - timedelta(minutes=1),
    )
    status_cache.put(
        engine,
        "TP",
        "2",
        day,
        snapshot(),
        fetched_at=FETCHED,
        next_check_at=None,
        retain=now + timedelta(days=1),
    )
    assert status_cache.purge_expired(engine) == 1
    assert status_cache.get(engine, "TP", "1", day) is None
    assert status_cache.get(engine, "TP", "2", day) is not None
    assert status_cache.purge_expired(engine) == 0


def test_the_retention_is_seven_days_after_the_scheduled_arrival() -> None:
    day = date(2026, 12, 12)
    arrival = datetime(2026, 12, 12, 21, 30, tzinfo=UTC)
    assert status_cache.retain_until(day, None, arrival) == arrival + timedelta(days=7)
    from_provider = snapshot()  # arrival.scheduled 2019-12-12T04:20:00+00:00
    assert status_cache.retain_until(day, from_provider) == datetime(
        2019, 12, 19, 4, 20, tzinfo=UTC
    )
    assert status_cache.retain_until(day, None) == datetime(2026, 12, 21, tzinfo=UTC)


@pytest.mark.parametrize(
    "sql",
    [
        "INSERT INTO app.flight_status (carrier, number, departure_date, result, fetched_at, retain_until)"
        " VALUES ('tp', '1', '2026-12-12', 'not_yet_available', now(), now())",  # lower-case code
        "INSERT INTO app.flight_status (carrier, number, departure_date, result, fetched_at, retain_until)"
        " VALUES ('TP', '12345', '2026-12-12', 'not_yet_available', now(), now())",  # five digits
        "INSERT INTO app.flight_status (carrier, number, departure_date, result, fetched_at, retain_until)"
        " VALUES ('TP', '1', '2026-12-12', 'found', now(), now())",  # found without a snapshot
        "INSERT INTO app.flight_status (carrier, number, departure_date, result, snapshot, fetched_at, retain_until)"
        " VALUES ('TP', '1', '2026-12-12', 'not_yet_available', '{}', now(), now())",  # a snapshot of nothing
        "INSERT INTO app.flight_status (carrier, number, departure_date, result, snapshot, fetched_at, retain_until)"
        " VALUES ('TP', '1', '2026-12-12', 'found', '[]', now(), now())",  # not an object
        "INSERT INTO app.flight_status (carrier, number, departure_date, result, fetched_at, retain_until, source)"
        " VALUES ('TP', '1', '2026-12-12', 'not_yet_available', now(), now(), 'other')",  # another source
    ],
)
def test_table_constraints(engine: Engine, url: str, sql: str) -> None:
    with psycopg.connect(url, autocommit=True) as conn, pytest.raises(psycopg.Error):
        conn.execute(sql)  # type: ignore[call-overload,unused-ignore]


def test_every_row_names_its_source_and_the_terms_it_is_held_under(
    engine: Engine, url: str
) -> None:
    status_cache.put(
        engine, "TP", "1", date(2026, 12, 12), snapshot(), fetched_at=FETCHED, next_check_at=None
    )
    with psycopg.connect(url) as conn:
        row: Any = conn.execute("SELECT source, source_note FROM app.flight_status").fetchone()
    assert row[0] == "aviationstack"
    assert "Free plan" in row[1] and "ADR 036" in row[1] and "2026-12-09" in row[1]


def test_the_client_makes_95_calls_in_a_window_and_refuses_the_96th(
    engine: Engine, url: str
) -> None:
    """The client and the real budget together: 95 requests reach the (mock) provider, the 96th is
    refused before any request, and "Refresh now" may still use the five that are kept."""
    import httpx

    from detour_api.adapters.aviationstack import AviationstackClient, FlightBudgetExhausted
    from detour_api.settings import Settings

    # Spread the first 80 calls over earlier days so the daily ceiling (20) is not what stops us.
    seed(url, [(P, ago, 20) for ago in range(1, 5)])
    sent: list[httpx.Request] = []

    def provider(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return httpx.Response(200, json={"data": []})

    settings = Settings(
        environment="test",
        aviationstack_key="k3y-SECRET-0123456789abcdef",
        aviationstack_min_interval_seconds=0,
        aviationstack_daily_budget=20,
    )
    client = AviationstackClient(settings, engine, httpx.MockTransport(provider))
    day = date(2026, 12, 12)
    for _ in range(15):  # 80 + 15 = 95: the day's ceiling of 20 is not reached
        assert client.flight_status("TP", "1234", day) is None
    assert len(sent) == 15
    with pytest.raises(FlightBudgetExhausted):
        client.flight_status("TP", "1234", day)  # the 96th
    assert len(sent) == 15 and total(url) == 95
    for _ in range(5):
        assert client.flight_status("TP", "1234", day, refresh=True) is None
    assert total(url) == 100
    with pytest.raises(FlightBudgetExhausted):
        client.flight_status("TP", "1234", day, refresh=True)  # the 101st
    assert len(sent) == 20
