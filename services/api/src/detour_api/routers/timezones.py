"""The time zone near a point (ADR 035 decision 4, step 1): the zone of the nearest GeoNames city
that has one, from the gazetteer already imported. No new data and no provider."""

from typing import Annotated

from fastapi import APIRouter, Query
from sqlalchemy import text

from detour_api.deps import SessionDep
from detour_api.errors import not_found
from detour_api.flights.times import is_zone_name
from detour_api.models.search import TimezoneSuggestion
from detour_api.routers.responses import ERRORS

router = APIRouter(prefix="/v1", tags=["search"])

# Farther than this, the nearest city says nothing about the point's zone (a ship, a border
# region): the user picks the zone instead. Zones are never filled in from a guess.
NEAR_M = 100_000


@router.get(
    "/timezones/suggest",
    summary="The time zone of the nearest city that has one, within 100 km of a point.",
    responses=ERRORS,
)
def suggest_timezone(
    session: SessionDep,
    lat: Annotated[float, Query(ge=-90, le=90)],
    lon: Annotated[float, Query(ge=-180, le=180)],
) -> TimezoneSuggestion:
    with session.tx() as conn:
        rows = conn.execute(
            text(
                "SELECT name, timezone,"
                " ST_Distance(geom::geography,"
                " ST_SetSRID(ST_MakePoint(:lon, :lat), 4326)::geography) AS meters"
                " FROM geo.city WHERE timezone IS NOT NULL"
                " ORDER BY geom <-> ST_SetSRID(ST_MakePoint(:lon, :lat), 4326), id LIMIT 5"
            ),
            {"lat": lat, "lon": lon},
        ).all()
    for r in rows:
        if r.meters <= NEAR_M and is_zone_name(r.timezone):
            return TimezoneSuggestion(
                timezone=r.timezone, city_name=r.name, distance_m=round(r.meters)
            )
    raise not_found("a time zone near this point")
