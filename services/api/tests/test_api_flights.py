"""Flights as transport legs (ADR 035, step 1): saved as typed, their instants and end worked out
by the server, edited, undone, exported and imported."""

from typing import Any

import pytest

from tests.conftest import ApiEnv
from tests.test_api_optimize import _optimize, _trip, _visit, _zigzag
from tests.test_api_trips import add_item, code, make_trip, sql
from tests.test_trip_export import _chosen, _export, _import, _place_trip, _plan_of

pytestmark = pytest.mark.db

FLIGHT: dict[str, Any] = {
    "mode": "flight",
    "from_name": "Lisbon",
    "to_name": "Rome",
    "flight": {
        "carrier": "TP",
        "number": "1234",
        "from_airport": "LIS",
        "to_airport": "FCO",
        "departure_tz": "Europe/Lisbon",
        "arrival_tz": "Europe/Rome",
    },
}
START = "2027-01-15"


def _plan(env: ApiEnv, plan: dict[str, Any]) -> dict[str, Any]:
    got: dict[str, Any] = env.client.get(
        f"/v1/itineraries/{plan['id']}", headers=env.headers
    ).json()
    return got


def _dated(env: ApiEnv, **over: Any) -> dict[str, Any]:
    _, plan = _trip(env, start_date=START, **over)
    return plan


def _fly(env: ApiEnv, plan: dict[str, Any], day: int = 1, **body: Any) -> Any:
    transport = {**FLIGHT, **body.pop("transport", {})}
    return add_item(env, plan, day, type="transport", transport=transport, **body)


def test_a_flight_is_saved_as_typed_with_its_end_in_the_arrival_zone(api_env: ApiEnv) -> None:
    plan = _dated(api_env)
    r = _fly(api_env, plan, start_time="10:05:00", duration_minutes=170)
    assert r.status_code == 201, r.text
    leg = r.json()
    assert leg["display_name"] == "Flight to Rome" and leg["locked"] is True
    assert leg["start_time"] == "10:05:00" and leg["duration_minutes"] == 170
    assert leg["end_time"] == "13:55:00"  # the arrival clock in Rome, not start + length
    flight = leg["transport"]["flight"]
    assert (flight["carrier"], flight["number"]) == ("TP", "1234")
    assert (flight["from_airport"], flight["to_airport"]) == ("LIS", "FCO")
    assert flight["departure_at"] == "2027-01-15T10:05:00Z"
    assert flight["arrival_at"] == "2027-01-15T12:55:00Z"
    assert flight["arrival_time"] == "13:55:00" and flight["arrival_date"] == START
    # Only what the user typed is stored; the instants are worked out on each read.
    stored = sql(api_env, "SELECT transport FROM app.itinerary_item WHERE type = 'transport'")
    assert stored[0][0]["flight"] == {
        **FLIGHT["flight"],
    }
    assert "departure_at" not in stored[0][0]["flight"]
    day = _plan(api_env, plan)["days"][0]["items"]
    assert day[0]["transport"]["flight"]["arrival_at"] == "2027-01-15T12:55:00Z"


def test_an_arrival_time_gives_the_length(api_env: ApiEnv) -> None:
    plan = _dated(api_env)
    r = _fly(
        api_env,
        plan,
        start_time="10:05:00",
        transport={"flight": {**FLIGHT["flight"], "arrival_time": "13:55:00"}},
    )
    assert r.status_code == 201, r.text
    leg = r.json()
    assert leg["duration_minutes"] == 170 and leg["end_time"] == "13:55:00"
    assert leg["duration_source"] == "user"
    # A length that is sent wins over an arrival time.
    both = _fly(
        api_env,
        plan,
        2,
        start_time="10:05:00",
        duration_minutes=200,
        transport={"flight": {**FLIGHT["flight"], "arrival_time": "13:55:00"}},
    )
    assert both.json()["duration_minutes"] == 200


def test_an_arrival_time_needs_the_zones_and_a_start(api_env: ApiEnv) -> None:
    plan = _dated(api_env)
    no_zones = {"carrier": "TP", "number": "1234", "arrival_time": "13:55:00"}
    r = _fly(api_env, plan, start_time="10:05:00", transport={"flight": no_zones})
    assert r.status_code == 422 and code(r) == "arrival_needs_zones"
    no_start = _fly(
        api_env, plan, transport={"flight": {**FLIGHT["flight"], "arrival_time": "13:55:00"}}
    )
    assert no_start.status_code == 422 and code(no_start) == "arrival_needs_zones"
    assert _plan(api_env, plan)["days"][0]["items"] == []


def test_a_flight_that_lands_the_next_day_ends_its_day(api_env: ApiEnv) -> None:
    plan = _dated(api_env)
    r = _fly(api_env, plan, start_time="23:00:00", duration_minutes=180)
    assert r.status_code == 201, r.text
    leg = r.json()
    assert leg["end_time"] is None and leg["transport"]["flight"]["arrival_date"] == "2027-01-16"
    assert leg["transport"]["flight"]["arrival_time"] == "03:00:00"
    from tests.test_api_transport import _own_visit

    late = _own_visit(api_env, plan, 1, "22:30:00")  # runs into the flight, which has no end
    assert late.status_code == 409 and code(late) == "overlap"


def test_a_stop_in_the_air_clashes_and_a_stop_after_landing_does_not(api_env: ApiEnv) -> None:
    plan = _dated(api_env)
    _fly(api_env, plan, start_time="10:05:00", duration_minutes=170)
    from tests.test_api_transport import _own_visit

    clash = _own_visit(api_env, plan, 1, "13:30:00")  # 13:30 Rome time: still in the air
    assert clash.status_code == 409 and code(clash) == "overlap"
    assert _own_visit(api_env, plan, 1, "14:00:00").status_code == 201


def test_a_flight_without_zones_ends_at_start_plus_length(api_env: ApiEnv) -> None:
    plan = _dated(api_env)
    r = _fly(
        api_env,
        plan,
        start_time="10:05:00",
        duration_minutes=170,
        transport={"flight": {"carrier": "TP", "number": "1234"}},
    )
    assert r.status_code == 201, r.text
    leg = r.json()
    assert leg["end_time"] == "12:55:00"
    flight = leg["transport"]["flight"]
    assert flight["departure_at"] is None and flight["arrival_at"] is None
    assert flight["arrival_time"] is None


def test_every_field_is_optional_and_a_flight_may_have_no_details(api_env: ApiEnv) -> None:
    plan = _dated(api_env)
    plain = {"mode": "flight", "from_name": "Lisbon", "to_name": "Rome"}
    r = add_item(api_env, plan, 1, type="transport", transport=plain)
    assert r.status_code == 201 and r.json()["transport"]["flight"] is None
    empty = _fly(api_env, plan, 2, transport={"flight": {}})
    assert empty.status_code == 201 and empty.json()["transport"]["flight"]["carrier"] is None


def test_a_trip_without_dates_gives_no_instants(api_env: ApiEnv) -> None:
    _, plan = _trip(api_env)
    leg = _fly(api_env, plan, start_time="10:05:00", duration_minutes=170).json()
    flight = leg["transport"]["flight"]
    assert flight["departure_at"] is None and leg["end_time"] == "12:55:00"


@pytest.mark.parametrize(
    "flight",
    [
        {"carrier": "TAP"},
        {"carrier": "TP", "number": "12345"},
        {"number": "1234"},
        {"from_airport": "LISB"},
        {"departure_tz": "Europe/Nowhere"},
        {"airline": "TAP Air Portugal"},
    ],
)
def test_a_wrong_format_is_refused_and_writes_nothing(
    api_env: ApiEnv, flight: dict[str, Any]
) -> None:
    plan = _dated(api_env)
    r = _fly(
        api_env, plan, start_time="10:05:00", duration_minutes=60, transport={"flight": flight}
    )
    assert r.status_code == 422
    assert _plan(api_env, plan)["days"][0]["items"] == []


def test_flight_details_are_refused_on_another_mode(api_env: ApiEnv) -> None:
    plan = _dated(api_env)
    r = _fly(api_env, plan, start_time="10:05:00", duration_minutes=60, transport={"mode": "train"})
    assert r.status_code == 422 and "not_flight" in r.text


def test_a_flight_is_edited_and_its_end_follows(api_env: ApiEnv) -> None:
    plan = _dated(api_env)
    leg = _fly(api_env, plan, start_time="10:05:00", duration_minutes=170).json()
    url = f"/v1/items/{leg['id']}"
    # A new departure time moves the arrival clock with it.
    moved = api_env.client.patch(url, json={"start_time": "11:00:00"}, headers=api_env.headers)
    assert moved.status_code == 200, moved.text
    assert moved.json()["end_time"] == "14:50:00"
    assert moved.json()["transport"]["flight"]["departure_at"] == "2027-01-15T11:00:00Z"
    # New zones: Rome to Rome, so the arrival clock is start + length.
    flight = {**FLIGHT["flight"], "departure_tz": "Europe/Rome"}
    zones = api_env.client.patch(
        url, json={"transport": {**FLIGHT, "flight": flight}}, headers=api_env.headers
    )
    assert zones.status_code == 200, zones.text
    assert zones.json()["end_time"] == "13:50:00"
    assert zones.json()["transport"]["flight"]["departure_at"] == "2027-01-15T10:00:00Z"
    # An arrival time in the edit gives the length again.
    arrival = {**flight, "arrival_time": "15:30:00"}
    edit = api_env.client.patch(
        url, json={"transport": {**FLIGHT, "flight": arrival}}, headers=api_env.headers
    )
    assert edit.status_code == 200, edit.text
    assert edit.json()["duration_minutes"] == 270 and edit.json()["end_time"] == "15:30:00"
    # A length in the same edit wins.
    both = api_env.client.patch(
        url,
        json={"transport": {**FLIGHT, "flight": arrival}, "duration_minutes": 100},
        headers=api_env.headers,
    )
    assert both.json()["duration_minutes"] == 100
    cleared = api_env.client.patch(url, json={"duration_minutes": None}, headers=api_env.headers)
    assert cleared.json()["end_time"] is None
    assert cleared.json()["transport"]["flight"]["arrival_at"] is None


def test_a_flight_moved_to_another_day_takes_that_days_date(api_env: ApiEnv) -> None:
    plan = _dated(api_env)
    leg = _fly(api_env, plan, start_time="10:05:00", duration_minutes=170).json()
    r = api_env.client.patch(
        f"/v1/items/{leg['id']}", json={"day_index": 2}, headers=api_env.headers
    )
    assert r.status_code == 200, r.text
    assert r.json()["transport"]["flight"]["departure_at"] == "2027-01-16T10:05:00Z"


def test_every_edit_keeps_a_version_and_optimize_undo_brings_the_flight_back(
    api_env: ApiEnv,
) -> None:
    plan = _dated(api_env, uses_car=True)
    _zigzag(api_env, plan)
    leg = _fly(api_env, plan, start_time="18:00:00", duration_minutes=170).json()
    versions = sql(
        api_env, "SELECT count(*) FROM app.itinerary_version WHERE itinerary_id = %s", plan["id"]
    )
    assert versions[0][0] >= 6
    change = _optimize(api_env, plan, "within_days").json()
    api_env.client.post(f"/v1/change-sets/{change['id']}/apply", headers=api_env.headers)
    undo = api_env.client.post(
        f"/v1/itineraries/{plan['id']}/optimize/undo", headers=api_env.headers
    )
    assert undo.status_code == 201, undo.text
    api_env.client.post(f"/v1/change-sets/{undo.json()['id']}/apply", headers=api_env.headers)
    legs = [i for i in _plan(api_env, plan)["days"][0]["items"] if i["type"] == "transport"]
    assert len(legs) == 1
    again = legs[0]
    assert again["id"] != "" and again["start_time"] == "18:00:00"
    assert again["end_time"] == leg["end_time"] == "21:50:00"
    assert again["transport"]["flight"]["number"] == "1234"
    assert again["transport"]["flight"]["departure_at"] == "2027-01-15T18:00:00Z"


def test_optimize_keeps_a_flight_where_it_is(api_env: ApiEnv) -> None:
    plan = _dated(api_env, uses_car=True)
    for i, x in enumerate([0, 6, 1]):
        _visit(api_env, plan, 1, f"Before {x}", x, f"{9 + i:02d}:00:00")
    leg = _fly(api_env, plan, start_time="13:00:00", duration_minutes=170).json()
    change = _optimize(api_env, plan, "across_days")
    assert change.status_code == 201, change.text
    api_env.client.post(f"/v1/change-sets/{change.json()['id']}/apply", headers=api_env.headers)
    kept = next(i for i in _plan(api_env, plan)["days"][0]["items"] if i["id"] == leg["id"])
    assert kept["start_time"] == "13:00:00" and kept["end_time"] == "16:50:00"
    assert kept["transport"]["flight"]["carrier"] == "TP"


# -- the trip file, version 3 -----------------------------------------------------------------


def test_a_flight_survives_the_round_trip(api_env: ApiEnv) -> None:
    trip = _place_trip(api_env, start_date=START)
    plan = _chosen(api_env, trip)
    assert _fly(api_env, plan, start_time="10:05:00", duration_minutes=170).status_code == 201
    file = _export(api_env, trip)
    assert file["format_version"] == 3
    legs = [i for d in file["trips"][0]["days"] for i in d["items"] if i["kind"] == "transport"]
    assert len(legs) == 1 and legs[0]["transport"]["mode"] == "flight"
    exported = legs[0]["transport"]["flight"]
    assert exported["carrier"] == "TP" and exported["to_airport"] == "FCO"
    assert exported["arrival_tz"] == "Europe/Rome"
    # What the server works out is not part of the file.
    assert not any(exported.get(k) for k in ("departure_at", "arrival_at", "arrival_time"))
    r = _import(api_env, file)
    assert r.status_code == 201, r.text
    made = r.json()["trips"][0]["trip_id"]
    got = [
        i for d in _plan_of(api_env, made)["days"] for i in d["items"] if i["type"] == "transport"
    ]
    assert len(got) == 1
    assert got[0]["display_name"] == "Flight to Rome" and got[0]["end_time"] == "13:55:00"
    assert got[0]["transport"]["flight"]["number"] == "1234"
    assert got[0]["transport"]["flight"]["departure_at"] == "2027-01-15T10:05:00Z"


def test_an_imported_file_ignores_the_values_the_server_works_out(api_env: ApiEnv) -> None:
    trip = _place_trip(api_env, start_date=START)
    plan = _chosen(api_env, trip)
    _fly(api_env, plan, start_time="10:05:00", duration_minutes=170)
    file = _export(api_env, trip)
    leg = next(i for d in file["trips"][0]["days"] for i in d["items"] if i["kind"] == "transport")
    leg["duration_minutes"] = None
    leg["transport"]["flight"].update(arrival_time="09:00:00", departure_at="2000-01-01T00:00:00Z")
    r = _import(api_env, file)
    assert r.status_code == 201, r.text
    got = [
        i
        for d in _plan_of(api_env, r.json()["trips"][0]["trip_id"])["days"]
        for i in d["items"]
        if i["type"] == "transport"
    ]
    assert (
        got[0]["duration_minutes"] is None
    )  # the arrival time in the file did not become a length


def test_a_version_2_file_still_imports(api_env: ApiEnv) -> None:
    trip = _place_trip(api_env)
    plan = _chosen(api_env, trip)
    train = {"mode": "train", "from_name": "Hallstatt", "to_name": "Salzburg"}
    add_item(
        api_env,
        plan,
        1,
        type="transport",
        transport=train,
        start_time="16:00:00",
        duration_minutes=150,
    )
    file = _export(api_env, trip)
    file["format_version"] = 2
    for day in file["trips"][0]["days"]:
        for item in day["items"]:
            if item["transport"] is not None:
                item["transport"].pop("flight", None)
    r = _import(api_env, file)
    assert r.status_code == 201, r.text
    legs = [
        i
        for d in _plan_of(api_env, r.json()["trips"][0]["trip_id"])["days"]
        for i in d["items"]
        if i["type"] == "transport"
    ]
    assert legs[0]["display_name"] == "Train to Salzburg" and legs[0]["transport"]["flight"] is None


# -- the zone near a point (ADR 035 decision 4) -----------------------------------------------------


def test_the_zone_of_the_nearest_city(api_env: ApiEnv) -> None:
    r = api_env.client.get(
        "/v1/timezones/suggest", params={"lat": 48.2082, "lon": 16.3738}, headers=api_env.headers
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["timezone"] == "Europe/Vienna" and body["city_name"] == "Testburg"
    assert body["distance_m"] < 1000


def test_no_zone_is_suggested_far_from_every_city(api_env: ApiEnv) -> None:
    r = api_env.client.get(
        "/v1/timezones/suggest", params={"lat": 0.0, "lon": -30.0}, headers=api_env.headers
    )
    assert r.status_code == 404


def test_the_zone_suggestion_needs_a_point_and_a_session(api_env: ApiEnv) -> None:
    assert (
        api_env.client.get(
            "/v1/timezones/suggest", params={"lat": 91, "lon": 0}, headers=api_env.headers
        ).status_code
        == 422
    )
    assert (
        api_env.client.get("/v1/timezones/suggest", params={"lat": 48, "lon": 16}).status_code
        == 401
    )


def test_a_hand_made_trip_still_has_no_flights(api_env: ApiEnv) -> None:
    trip = make_trip(api_env)
    assert trip["id"]
