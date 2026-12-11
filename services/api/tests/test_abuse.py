"""Request limits on the public API (Phase 9, docs/security.md). No database needed."""

from fastapi.testclient import TestClient

from detour_api.abuse import ANONYMOUS, RequestLimiter
from detour_api.main import create_app
from detour_api.settings import Settings
from detour_api.tokens import issue_token

SECRET = "test-secret-for-the-request-limits-000000"


class Clock:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


def _settings(**kw: object) -> Settings:
    return Settings(environment="test", token_secret=SECRET, **kw)  # type: ignore[arg-type]


def test_each_installation_has_its_own_bucket() -> None:
    clock = Clock()
    limiter = RequestLimiter(_settings(rate_limit_per_minute=60, rate_limit_burst=3), now=clock)
    _, a = issue_token(SECRET.encode())
    _, b = issue_token(SECRET.encode())
    for _ in range(3):
        assert limiter.check("GET", "/v1/trips", f"Bearer {a}") == 0.0
    wait = limiter.check("GET", "/v1/trips", f"Bearer {a}")
    assert 0 < wait <= 1.0  # one token a second
    assert limiter.check("GET", "/v1/trips", f"Bearer {b}") == 0.0  # another phone is not held up
    clock.t += 1.0
    assert limiter.check("GET", "/v1/trips", f"Bearer {a}") == 0.0


def test_a_forged_token_shares_the_anonymous_bucket() -> None:
    limiter = RequestLimiter(_settings())
    _, forged = issue_token(b"another-secret-entirely-0000000000000")
    assert limiter.caller_key(f"Bearer {forged}") == ANONYMOUS
    assert limiter.caller_key("Bearer nonsense") == ANONYMOUS
    assert limiter.caller_key(None) == ANONYMOUS
    installation, genuine = issue_token(SECRET.encode())
    assert limiter.caller_key(f"bearer {genuine}") == installation.hex


def test_health_and_config_are_never_limited() -> None:
    limiter = RequestLimiter(_settings(rate_limit_burst=1, registrations_burst=1))
    for _ in range(20):
        assert limiter.check("GET", "/v1/health", None) == 0.0
        assert limiter.check("GET", "/v1/health/ready", None) == 0.0
        assert limiter.check("GET", "/v1/config", None) == 0.0


def test_registrations_are_limited_for_the_whole_service() -> None:
    with TestClient(create_app(_settings(registrations_burst=2))) as client:
        assert client.post("/v1/installations").status_code == 201
        assert client.post("/v1/installations").status_code == 201
        refused = client.post("/v1/installations")
    assert refused.status_code == 429
    assert refused.json()["code"] == "rate_limited"
    assert int(refused.headers["Retry-After"]) >= 1


def test_an_installation_over_its_limit_gets_429_and_others_do_not() -> None:
    with TestClient(create_app(_settings(rate_limit_burst=2, rate_limit_per_minute=1))) as client:
        token = client.post("/v1/installations").json()["token"]
        other = client.post("/v1/installations").json()["token"]
        auth = {"Authorization": f"Bearer {token}"}
        assert client.get("/v1/installations/me", headers=auth).status_code == 200
        assert client.get("/v1/installations/me", headers=auth).status_code == 200
        refused = client.get("/v1/installations/me", headers=auth)
        assert refused.status_code == 429
        assert int(refused.headers["Retry-After"]) >= 1
        ok = client.get("/v1/installations/me", headers={"Authorization": f"Bearer {other}"})
        assert ok.status_code == 200


def test_photos_have_their_own_bucket() -> None:
    limiter = RequestLimiter(_settings(rate_limit_burst=1, image_requests_burst=5))
    assert limiter.check("GET", "/v1/trips", None) == 0.0
    assert limiter.check("GET", "/v1/trips", None) > 0  # the anonymous bucket is empty
    assert all(limiter.check("GET", f"/v1/images/{n}", None) == 0.0 for n in range(5))
    assert limiter.check("GET", "/v1/images/x", None) > 0
    assert limiter.check("GET", "/v1/cover-previews/x", None) > 0  # the same bucket


def test_limits_can_be_switched_off() -> None:
    with TestClient(create_app(_settings(rate_limit_enabled=False, registrations_burst=1))) as c:
        assert all(c.post("/v1/installations").status_code == 201 for _ in range(5))


def test_typing_codes_is_limited_per_phone_and_for_the_service() -> None:
    """ADR 034: five tries per phone, then one every two minutes; the service as a whole allows a
    burst of ten, so a new registration does not buy more guesses."""
    clock = Clock()
    limiter = RequestLimiter(
        _settings(join_attempts_service_burst=7, rate_limit_burst=100), now=clock
    )
    path = "/v1/installations/join"
    _, a = issue_token(SECRET.encode())
    for _ in range(5):
        assert limiter.check("POST", path, f"Bearer {a}") == 0.0
    assert 100 < limiter.check("POST", path, f"Bearer {a}") <= 120
    assert limiter.check("GET", "/v1/trips", f"Bearer {a}") == 0.0  # other requests go on

    _, b = issue_token(SECRET.encode())
    assert limiter.check("POST", path, f"Bearer {b}") == 0.0
    assert limiter.check("POST", path, f"Bearer {b}") == 0.0
    assert limiter.check("POST", path, f"Bearer {b}") > 0  # the service's seven are used up


def test_refresh_now_has_a_small_bucket_per_phone() -> None:
    """Step 7 review: each refresh may spend one of the flight provider's 100 calls a month."""
    clock = Clock()
    limiter = RequestLimiter(
        _settings(flight_refreshes_per_hour=6, flight_refresh_burst=2), now=clock
    )
    _, a = issue_token(SECRET.encode())
    _, b = issue_token(SECRET.encode())
    refresh = "/v1/trips/t1/flights/f1/status/refresh"
    assert limiter.check("POST", refresh, f"Bearer {a}") == 0.0
    # Any flight of any trip draws on the same bucket of the phone.
    assert limiter.check("POST", "/v1/trips/t2/flights/f9/status/refresh", f"Bearer {a}") == 0.0
    wait = limiter.check("POST", refresh, f"Bearer {a}")
    assert 0 < wait <= 600  # one refresh every 10 minutes
    # Reading the status, or anything else, is not held up; another phone has its own bucket.
    assert limiter.check("GET", "/v1/trips/t1/flights/f1/status", f"Bearer {a}") == 0.0
    assert limiter.check("POST", "/v1/trips/t1/items", f"Bearer {a}") == 0.0
    assert limiter.check("POST", refresh, f"Bearer {b}") == 0.0
    clock.t += 600
    assert limiter.check("POST", refresh, f"Bearer {a}") == 0.0


def test_an_over_eager_refresh_gets_429() -> None:
    settings = _settings(flight_refresh_burst=1)
    with TestClient(create_app(settings)) as client:
        auth = {"Authorization": f"Bearer {client.post('/v1/installations').json()['token']}"}
        url = "/v1/trips/00000000-0000-0000-0000-000000000001/flights/00000000-0000-0000-0000-000000000002/status/refresh"
        assert client.post(url, headers=auth).status_code != 429  # no database: not a limit
        refused = client.post(url, headers=auth)
    assert refused.status_code == 429
    assert refused.json()["code"] == "rate_limited"
    assert int(refused.headers["Retry-After"]) >= 1


def test_the_flight_status_people_are_read_from_a_comma_separated_list() -> None:
    one, two = "6f1c1b7e-8a43-4c1e-9d8e-0a1b2c3d4e5f", "0c3a9f5e-2d71-4b8a-a6f0-9e8d7c6b5a4f"
    settings = _settings(flight_status_person_ids=f" {one}, not-an-id ,{two},")
    assert {str(p) for p in settings.flight_status_people} == {one, two}
    assert _settings().flight_status_people == frozenset()
