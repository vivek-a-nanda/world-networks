"""The web app. Run locally with:

    uvicorn worldnet.web.main:app --reload

It only reads from the database; filling the database is the loader's job.
"""
from __future__ import annotations

from contextlib import asynccontextmanager
from functools import lru_cache
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import func, or_, select

from ..db import (agreement, countries, get_engine, get_meta, init_db, positions,
                  resolutions, votes)
from .graph import build_network

STATIC = Path(__file__).parent / "static"
engine = get_engine()


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db(engine)  # create empty tables if the loader has not run yet
    yield


app = FastAPI(title="World Networks", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.get("/", include_in_schema=False)
def index():
    return FileResponse(STATIC / "index.html")


@app.get("/healthz")
def healthz():
    """Used later by OpenShift to check the app is alive."""
    with engine.connect() as conn:
        conn.execute(select(1))
    return {"status": "ok"}


def _stamp(conn) -> str:
    return get_meta(conn, "data_stamp", "")


@app.get("/api/meta")
def api_meta():
    with engine.connect() as conn:
        years = conn.execute(
            select(agreement.c.year, func.min(agreement.c.source))
            .group_by(agreement.c.year).order_by(agreement.c.year)).all()
        return {
            "years": [{"year": y, "source": s} for y, s in years],
            "history_version": get_meta(conn, "history_version"),
            "history_checked_at": get_meta(conn, "history_checked_at"),
            "live_refreshed_at": get_meta(conn, "live_refreshed_at"),
            "live_votes": conn.execute(select(func.count()).select_from(resolutions)).scalar(),
        }


@lru_cache(maxsize=256)
def _network_cached(year: int, k: int, stamp: str):
    # 'stamp' changes after every data refresh, which makes old entries unused.
    with engine.connect() as conn:
        return build_network(conn, year, k)


@app.get("/api/network")
def api_network(year: int, k: int = Query(4, ge=1, le=10)):
    with engine.connect() as conn:
        stamp = _stamp(conn)
    net = _network_cached(year, k, stamp)
    if net is None:
        raise HTTPException(404, f"No data for {year}")
    return net


@app.get("/api/country/{iso3}")
def api_country(iso3: str, partners: str = "USA,CHN,RUS,IND,GBR"):
    iso3 = iso3.upper()
    wanted = [p for p in partners.upper().split(",") if p and p != iso3][:6]
    with engine.connect() as conn:
        name = conn.execute(select(countries.c.name).where(countries.c.iso3 == iso3)).scalar()
        if name is None:
            raise HTTPException(404, "Unknown country")
        rows = conn.execute(
            select(agreement.c.year, agreement.c.a, agreement.c.b, agreement.c.agree)
            .where(or_((agreement.c.a == iso3) & agreement.c.b.in_(wanted),
                       (agreement.c.b == iso3) & agreement.c.a.in_(wanted)))
            .order_by(agreement.c.year)).all()
        pos = conn.execute(
            select(positions.c.year, positions.c.ideal_point)
            .where(positions.c.iso3 == iso3).order_by(positions.c.year)).all()
        pnames = dict(conn.execute(
            select(countries.c.iso3, countries.c.name).where(countries.c.iso3.in_(wanted))).all())
    series = {p: [] for p in wanted}
    for year, a, b, agree in rows:
        series[b if a == iso3 else a].append([year, round(agree, 3)])
    return {
        "iso3": iso3, "name": name,
        "partners": [{"id": p, "name": pnames.get(p, p), "series": series[p]}
                     for p in wanted if series[p]],
        "positions": [[y, round(v, 3)] for y, v in pos if v is not None],
    }


@app.get("/api/votes/latest")
def api_latest_votes(limit: int = Query(8, ge=1, le=50), country: str | None = None):
    with engine.connect() as conn:
        q = (select(resolutions).order_by(resolutions.c.vote_date.desc(),
                                          resolutions.c.record_id.desc()).limit(limit))
        res = [dict(r._mapping) for r in conn.execute(q)]
        if country and res:
            mine = dict(conn.execute(
                select(votes.c.record_id, votes.c.vote).where(
                    (votes.c.iso3 == country.upper())
                    & votes.c.record_id.in_([r["record_id"] for r in res]))).all())
            for r in res:
                r["country_vote"] = mine.get(r["record_id"])
    return res
