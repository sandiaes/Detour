"""Flights (ADR 035): the format checks on what the user types, and the time-zone arithmetic.
No database. Winter dates keep Lisbon on UTC+0 and Rome on UTC+1; July dates are one hour on from
each."""

from datetime import UTC, date, datetime, time
from typing import Any

import pytest
from pydantic import ValidationError

from detour_api.flights import times
from detour_api.models.trips import FlightInfo, TransportInfo

WINTER = date(2027, 1, 15)
SUMMER = date(2027, 7, 10)


def _leg(**flight: Any) -> dict[str, Any]:
    return {"mode": "flight", "from_name": "Lisbon", "to_name": "Rome", "flight": flight}


# -- what the user types is checked for its format only ---------------------------------------


def test_a_flight_is_kept_as_typed_in_capitals() -> None:
    f = FlightInfo(carrier=" tp ", number="86a", from_airport="lis", to_airport="Fco")
    assert (f.carrier, f.number, f.from_airport, f.to_airport) == ("TP", "86A", "LIS", "FCO")
    assert f.label() == "TP 86A"
    assert FlightInfo(carrier="U2", number="1234").label() == "U2 1234"
    assert FlightInfo(carrier="TP").label() is None


def test_blank_values_are_unset() -> None:
    f = FlightInfo(carrier="", number="", from_airport="", departure_tz="")
    assert f.carrier is None and f.number is None and f.from_airport is None
    assert f.departure_tz is None


@pytest.mark.parametrize(
    "bad",
    [
        {"carrier": "T"},
        {"carrier": "TAP"},
        {"carrier": "T-"},
        {"carrier": "TP", "number": "12345"},
        {"carrier": "TP", "number": "A12"},
        {"carrier": "TP", "number": "12AB"},
        {"number": "1234"},  # a number needs its airline
        {"from_airport": "LISB"},
        {"to_airport": "F1O"},
        {"departure_tz": "Europe/Nowhere"},
        {"arrival_tz": "../../etc/passwd"},
        {"departure_tz": "UTC+1"},
        {"airline": "TAP Air Portugal"},  # no airline name is stored
        {"booking_reference": "ABC123"},
    ],
)
def test_a_value_in_the_wrong_format_is_refused(bad: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        FlightInfo(**bad)


def test_flight_details_belong_to_a_flight() -> None:
    with pytest.raises(ValidationError, match="not_flight"):
        TransportInfo(**{**_leg(carrier="TP"), "mode": "train"})
    assert TransportInfo(**_leg(carrier="TP", number="1234")).display_name() == "Flight to Rome"


def test_what_is_stored_leaves_out_what_the_server_works_out() -> None:
    info = TransportInfo(
        **_leg(
            carrier="TP",
            departure_tz="Europe/Lisbon",
            arrival_time="13:55:00",
            departure_at="2027-01-15T10:05:00Z",
            arrival_at="2027-01-15T12:55:00Z",
            arrival_date="2027-01-15",
        )
    )
    flight = info.stored()["flight"]
    assert flight == {
        "carrier": "TP",
        "number": None,
        "from_airport": None,
        "to_airport": None,
        "departure_tz": "Europe/Lisbon",
        "arrival_tz": None,
    }
    assert info.as_entered().flight is not None
    assert info.as_entered().flight.arrival_time is None  # type: ignore[union-attr]
    train = TransportInfo(mode="train", from_name="A", to_name="B")
    assert "flight" not in train.stored()  # a leg stored before flights looks the same


# -- instants -------------------------------------------------------------------------------------


def test_the_departure_is_a_utc_instant() -> None:
    at = times.departure_instant(WINTER, time(10, 5), "Europe/Lisbon")
    assert at == datetime(2027, 1, 15, 10, 5, tzinfo=UTC)
    summer = times.departure_instant(SUMMER, time(10, 5), "Europe/Lisbon")
    assert summer == datetime(2027, 7, 10, 9, 5, tzinfo=UTC)  # Lisbon is on summer time
    assert times.departure_instant(WINTER, time(10, 5), "Asia/Tokyo") == datetime(
        2027, 1, 15, 1, 5, tzinfo=UTC
    )


@pytest.mark.parametrize(
    ("day", "start", "tz"),
    [(None, time(10), "Europe/Lisbon"), (WINTER, None, "Europe/Lisbon"), (WINTER, time(10), None)],
)
def test_a_missing_value_gives_no_instant(
    day: date | None, start: time | None, tz: str | None
) -> None:
    assert times.departure_instant(day, start, tz) is None


def test_an_unknown_zone_is_not_guessed() -> None:
    assert times.departure_instant(WINTER, time(10), "Mars/Olympus") is None
    assert times.zone("") is None and times.zone(None) is None


# -- the end on the plan (decision 5) -------------------------------------------------------------


def test_a_flight_ends_at_the_arrival_clock_in_the_arrival_zone() -> None:
    # Lisbon 10:05, 2 h 50 elapsed: 12:55 in Lisbon, 13:55 in Rome.
    assert times.plan_end(WINTER, time(10, 5), 170, "Europe/Lisbon", "Europe/Rome") == (
        True,
        time(13, 55),
    )
    # The same flight in summer: both zones move by an hour, so the arrival clock is the same.
    assert times.plan_end(SUMMER, time(10, 5), 170, "Europe/Lisbon", "Europe/Rome") == (
        True,
        time(13, 55),
    )


def test_a_flight_into_the_next_local_day_has_no_end() -> None:
    # Lisbon 23:00 + 3 h lands at 03:00 Rome time the next day.
    assert times.plan_end(WINTER, time(23), 180, "Europe/Lisbon", "Europe/Rome") == (True, None)


def test_a_flight_that_lands_at_an_earlier_clock_has_no_end() -> None:
    # Tokyo 17:00 to Los Angeles, 9 h 45: 10:45 on the same date, earlier on the clock.
    assert times.plan_end(SUMMER, time(17), 585, "Asia/Tokyo", "America/Los_Angeles") == (
        True,
        None,
    )
    # Lisbon 10:00 to New York, 8 h: 13:00 on the same date, later on the clock: it has an end.
    assert times.plan_end(WINTER, time(10), 480, "Europe/Lisbon", "America/New_York") == (
        True,
        time(13, 0),
    )


def test_the_clock_change_is_counted_in_the_elapsed_time() -> None:
    # Rome 00:30 on 28 March 2027, when the clocks go 02:00 -> 03:00: 2 h elapsed is 03:30.
    assert times.plan_end(date(2027, 3, 28), time(0, 30), 120, "Europe/Rome", "Europe/Rome") == (
        True,
        time(3, 30),
    )


@pytest.mark.parametrize(
    ("day", "start", "minutes", "dep", "arr"),
    [
        (None, time(10), 60, "Europe/Lisbon", "Europe/Rome"),
        (WINTER, None, 60, "Europe/Lisbon", "Europe/Rome"),
        (WINTER, time(10), None, "Europe/Lisbon", "Europe/Rome"),
        (WINTER, time(10), 60, None, "Europe/Rome"),
        (WINTER, time(10), 60, "Europe/Lisbon", None),
    ],
)
def test_without_everything_it_needs_the_plan_end_does_not_apply(
    day: date | None, start: time | None, minutes: int | None, dep: str | None, arr: str | None
) -> None:
    assert times.plan_end(day, start, minutes, dep, arr) == (False, None)


# -- the length from an arrival time --------------------------------------------------------------


def test_an_arrival_time_gives_the_real_length() -> None:
    lis, fco = "Europe/Lisbon", "Europe/Rome"
    assert times.minutes_to_arrival_clock(WINTER, time(10, 5), lis, fco, time(13, 55)) == 170
    # Past midnight: Lisbon 23:00, lands 03:00 Rome time = 02:00 Lisbon time, 3 h later.
    assert times.minutes_to_arrival_clock(WINTER, time(23), lis, fco, time(3)) == 180
    # Tokyo 17:00 to Los Angeles 10:45 the same date.
    assert (
        times.minutes_to_arrival_clock(
            SUMMER, time(17), "Asia/Tokyo", "America/Los_Angeles", time(10, 45)
        )
        == 585
    )


def test_an_arrival_time_needs_both_zones_the_day_and_the_start() -> None:
    assert times.minutes_to_arrival_clock(WINTER, time(10), None, "Europe/Rome", time(12)) is None
    assert times.minutes_to_arrival_clock(WINTER, time(10), "Europe/Rome", None, time(12)) is None
    assert (
        times.minutes_to_arrival_clock(None, time(10), "Europe/Rome", "Europe/Rome", time(12))
        is None
    )
    assert (
        times.minutes_to_arrival_clock(WINTER, None, "Europe/Rome", "Europe/Rome", time(12)) is None
    )


# -- what a read adds -----------------------------------------------------------------------------


def test_a_read_fills_in_the_instants_and_the_local_arrival() -> None:
    info = TransportInfo(
        **_leg(carrier="TP", number="1234", departure_tz="Europe/Lisbon", arrival_tz="Europe/Rome")
    )
    flight = times.annotate(info, WINTER, time(10, 5), 170).flight
    assert flight is not None
    assert flight.departure_at == datetime(2027, 1, 15, 10, 5, tzinfo=UTC)
    assert flight.arrival_at == datetime(2027, 1, 15, 12, 55, tzinfo=UTC)
    assert (flight.arrival_date, flight.arrival_time) == (WINTER, time(13, 55))


def test_a_read_leaves_unknown_values_null() -> None:
    info = TransportInfo(**_leg(carrier="TP", departure_tz="Europe/Lisbon"))
    flight = times.annotate(info, WINTER, time(10, 5), None).flight
    assert flight is not None and flight.departure_at is not None
    assert flight.arrival_at is None and flight.arrival_time is None and flight.arrival_date is None
    none = times.annotate(TransportInfo(**_leg()), None, None, None).flight
    assert none is not None and none.departure_at is None
    train = TransportInfo(mode="train", from_name="A", to_name="B")
    assert times.annotate(train, WINTER, time(10), 60) is train
