"""Live layer: recorded General Assembly votes from the UN Digital Library.

The Voeten dataset is updated about once a year. For the calendar years it
does not cover yet, we fetch every recorded plenary vote directly from the UN
(usually published within days) and compute country-pair agreement ourselves:

    same vote (Y/Y, N/N, A/A)           -> 1
    one abstains, the other votes Y/N   -> 0.5
    opposite votes (Y/N)                -> 0
    averaged over the votes where both countries took part,
    grouping votes by the calendar year in which they were cast.

Checked against Voeten's published 2024 values: correlation 0.989, average
absolute gap 0.018 (on a 0-1 scale). So the live numbers are a close
approximation, not an exact copy.
"""
from __future__ import annotations

import logging
import time
import xml.etree.ElementTree as ET
from datetime import date

import numpy as np
import pandas as pd
import requests
from sqlalchemy import func, select

from ..config import USER_AGENT
from ..db import agreement, countries, now_iso, resolutions, set_meta, votes

log = logging.getLogger(__name__)

SEARCH_URL = "https://digitallibrary.un.org/search"
MARC = {"m": "http://www.loc.gov/MARC21/slim"}
PAGE_SIZE = 100
MIN_JOINT_VOTES = 5  # ignore pairs that voted together fewer times than this


def current_session(today: date) -> int:
    """UNGA session N opens in September of year 1945 + N."""
    return today.year - 1945 if today.month >= 9 else today.year - 1946



def _sub(rec, tag: str, code: str) -> list[str]:
    path = f"m:datafield[@tag='{tag}']/m:subfield[@code='{code}']"
    return [(s.text or "").strip() for s in rec.findall(path, MARC)]


def _int(values: list[str]) -> int | None:
    return int(values[0]) if values and values[0].isdigit() else None


def parse_record(rec, session: int) -> tuple[dict, list[dict], dict] | None:
    """One MARC record -> (resolution row, vote rows, {iso3: name})."""
    if _sub(rec, "791", "b")[:1] != ["A/"]:
        return None  # not a General Assembly document
    record_id = rec.findtext("m:controlfield[@tag='001']", namespaces=MARC)
    title = " ".join(_sub(rec, "245", "a") + _sub(rec, "245", "b")).rstrip(" :/")
    res = {
        "record_id": record_id,
        "session": session,
        "vote_date": (_sub(rec, "992", "a") or [None])[0],
        "title": title,
        "subject": (_sub(rec, "991", "d") or [None])[0],
        "yes": _int(_sub(rec, "996", "b")),
        "no": _int(_sub(rec, "996", "c")),
        "abstain": _int(_sub(rec, "996", "d")),
        "non_voting": _int(_sub(rec, "996", "e")),
    }
    vote_rows, names = [], {}
    for field in rec.findall("m:datafield[@tag='967']", MARC):
        sub = {s.get("code"): (s.text or "").strip() for s in field}
        iso3 = sub.get("c")
        if not iso3:
            continue
        v = sub.get("d", "")
        vote_rows.append({"record_id": record_id, "iso3": iso3,
                          "vote": v if v in ("Y", "N", "A") else "X"})
        names[iso3] = sub.get("e", iso3).title()
    if not vote_rows:
        return None
    return res, vote_rows, names


def _get(http: requests.Session, params: dict, attempts: int = 5) -> requests.Response:
    """GET with retries. On 429 (too many requests) or a server error, wait
    (as long as the server asks via Retry-After, else 15s, 30s, 60s ...)."""
    for n in range(attempts):
        r = http.get(SEARCH_URL, params=params, timeout=180)
        if r.status_code != 429 and r.status_code < 500:
            r.raise_for_status()
            return r
        retry_after = r.headers.get("Retry-After", "")
        wait = int(retry_after) if retry_after.isdigit() else 15 * 2 ** n
        log.warning("UN server answered %s; waiting %ss", r.status_code, wait)
        time.sleep(min(wait, 300))
    r.raise_for_status()
    return r


def fetch_session(http: requests.Session, session: int):
    """All recorded plenary votes of one session, page by page."""
    query = f"791__c:{session} AND 591__a:RECORDED"
    out, start = [], 1
    for _ in range(50):  # safety cap: 5,000 votes
        r = _get(http, {
            "cc": "Voting Data", "ln": "en", "of": "xm", "p": query,
            "rg": PAGE_SIZE, "jrec": start, "sf": "latest first",
        })
        page = ET.fromstring(r.content).findall("m:record", MARC)
        out += [p for p in (parse_record(rec, session) for rec in page) if p]
        if len(page) < PAGE_SIZE:
            break
        start += PAGE_SIZE
        time.sleep(3)  # be polite to the UN's server
    return out


def agreement_from_votes(vote_df: pd.DataFrame, year: int) -> pd.DataFrame:
    """Country-pair agreement for one year, from individual votes."""
    vote_df = vote_df.drop_duplicates(["record_id", "iso3"])
    piv = vote_df.pivot(index="record_id", columns="iso3", values="vote")
    iso = list(piv.columns)  # sorted, so i < j below means a < b
    Y, A, N = ((piv == v).to_numpy(float) for v in ("Y", "A", "N"))
    joint = (Y + A + N).T @ (Y + A + N)              # votes both took part in
    same = Y.T @ Y + A.T @ A + N.T @ N
    half = Y.T @ A + A.T @ Y + N.T @ A + A.T @ N
    with np.errstate(divide="ignore", invalid="ignore"):
        score = (same + 0.5 * half) / joint
    i, j = np.triu_indices(len(iso), k=1)
    keep = joint[i, j] >= MIN_JOINT_VOTES
    i, j = i[keep], j[keep]
    names = np.array(iso)
    return pd.DataFrame({"year": year, "a": names[i], "b": names[j], "agree": score[i, j],
                         "n_joint": joint[i, j].astype(int), "source": "live"})


def refresh(engine, today: date | None = None) -> dict:
    today = today or date.today()
    with engine.connect() as conn:
        hist_max = conn.execute(
            select(func.max(agreement.c.year)).where(agreement.c.source == "history")
        ).scalar()
        known = set(conn.execute(select(countries.c.iso3)).scalars())
    first_year = hist_max + 1 if hist_max else today.year
    # The session running on 1 January of first_year opened the September before.
    sessions = list(range(first_year - 1946, current_session(today) + 1))
    log.info("History ends %s; fetching live sessions %s", hist_max, sessions)

    http = requests.Session()
    http.headers["User-Agent"] = USER_AGENT
    res_rows, vote_rows, names = [], [], {}
    for n, s in enumerate(sessions):
        if n:
            time.sleep(3)
        parsed = fetch_session(http, s)
        log.info("Session %s: %d recorded votes", s, len(parsed))
        res_rows += [p[0] for p in parsed]
        vote_rows += [v for p in parsed for v in p[1]]
        for p in parsed:
            names.update(p[2])

    res_df, vote_df = pd.DataFrame(res_rows), pd.DataFrame(vote_rows)
    summary = {}
    with engine.begin() as conn:  # one transaction: all or nothing
        new = [{"iso3": k, "name": v} for k, v in names.items() if k not in known]
        if new:
            conn.execute(countries.insert(), new)
        ids = [r["record_id"] for r in res_rows]
        for chunk in range(0, len(ids), 500):
            part = ids[chunk:chunk + 500]
            conn.execute(votes.delete().where(votes.c.record_id.in_(part)))
            conn.execute(resolutions.delete().where(resolutions.c.record_id.in_(part)))
        if res_rows:
            conn.execute(resolutions.insert(), res_rows)
            conn.execute(votes.insert(), vote_rows)

        for year in range(first_year, today.year + 1):
            in_year = set(res_df.record_id[res_df.vote_date.fillna("").str.startswith(str(year))]) \
                if len(res_df) else set()
            conn.execute(agreement.delete().where(
                (agreement.c.source == "live") & (agreement.c.year == year)))
            if not in_year:
                log.info("%s: no recorded votes yet", year)
                continue
            agree_df = agreement_from_votes(vote_df[vote_df.record_id.isin(in_year)], year)
            conn.execute(agreement.insert(), agree_df.to_dict("records"))
            summary[year] = len(in_year)
            log.info("%s: %d recorded votes -> %d country pairs",
                     year, len(in_year), len(agree_df))

        # Years now covered by the history layer no longer need live estimates.
        if hist_max:
            conn.execute(agreement.delete().where(
                (agreement.c.source == "live") & (agreement.c.year <= hist_max)))
        set_meta(conn, "live_refreshed_at", now_iso())
    return summary
