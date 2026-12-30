"""History layer: Erik Voeten's UN General Assembly voting data (1946 onwards).

Each run asks Harvard Dataverse for the dataset's latest version number.
Files are downloaded and loaded only when the database does not have that
version yet. If Dataverse cannot be reached, we keep the history already in the
database, or load the files from the last complete download.
"""
from __future__ import annotations

import logging
import re

import pandas as pd
import requests

from ..config import RAW_DIR, USER_AGENT
from ..db import agreement, countries, get_meta, now_iso, positions, set_meta

log = logging.getLogger(__name__)

DATAVERSE = "https://dataverse.harvard.edu/api"
DOI = "doi:10.7910/DVN/LEJUQZ"

# Which files we want, matched by name (file ids change between versions).
WANTED = {
    "agreement": re.compile(r"^AgreementScores\.csv$"),
    "ideal": re.compile(r"^IdealpointestimatesFP.*\.csv$"),
}


def _session() -> requests.Session:
    s = requests.Session()
    s.headers["User-Agent"] = USER_AGENT
    return s


def latest_version(http: requests.Session) -> tuple[str, dict[str, dict]]:
    """Return ('39.0', {'agreement': {id, filename}, 'ideal': {...}})."""
    r = http.get(f"{DATAVERSE}/datasets/:persistentId/",
                 params={"persistentId": DOI}, timeout=60)
    r.raise_for_status()
    v = r.json()["data"]["latestVersion"]
    version = f"{v['versionNumber']}.{v['versionMinorNumber']}"
    found: dict[str, dict] = {}
    for f in v["files"]:
        df = f["dataFile"]
        for key, pattern in WANTED.items():
            if pattern.match(df["filename"]):
                # If several match, keep the newest upload (highest id).
                if key not in found or df["id"] > found[key]["id"]:
                    found[key] = {"id": df["id"], "filename": df["filename"]}
    missing = set(WANTED) - set(found)
    if missing:
        raise RuntimeError(f"Dataverse dataset no longer has files for: {missing}")
    return version, found


def download(http: requests.Session, file_id: int, filename: str) -> None:
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    target = RAW_DIR / filename
    tmp = target.with_suffix(target.suffix + ".part")
    log.info("Downloading %s ...", filename)
    with http.get(f"{DATAVERSE}/access/datafile/{file_id}", stream=True, timeout=600) as r:
        r.raise_for_status()
        with open(tmp, "wb") as fh:
            for chunk in r.iter_content(1 << 20):
                fh.write(chunk)
    tmp.replace(target)


def files_on_disk() -> dict[str, dict] | None:
    """The files of an earlier download, or None if any is missing."""
    found = {}
    for key, pattern in WANTED.items():
        matches = [f for f in RAW_DIR.glob("*.csv") if pattern.match(f.name)]
        if not matches:
            return None
        found[key] = {"filename": max(matches, key=lambda f: f.stat().st_mtime).name}
    return found


def load_into_db(engine, files: dict[str, dict]) -> None:
    ideal = pd.read_csv(RAW_DIR / files["ideal"]["filename"])
    agree = pd.read_csv(RAW_DIR / files["agreement"]["filename"],
                        usecols=["ccode1", "ccode2", "agree", "year"])

    # Correlates-of-War codes -> ISO3. The mapping depends on the year
    # (code 345 is Yugoslavia, then Serbia and Montenegro, then Serbia).
    by_year = {(r.ccode, r.year): r.iso3c for r in ideal.itertuples()}
    latest = ideal.sort_values("year").groupby("ccode")["iso3c"].last().to_dict()

    def to_iso(ccode: int, year: int) -> str:
        return by_year.get((ccode, year)) or latest.get(ccode) or f"COW{ccode}"

    agree["a"] = [to_iso(c, y) for c, y in zip(agree.ccode1, agree.year)]
    agree["b"] = [to_iso(c, y) for c, y in zip(agree.ccode2, agree.year)]
    agree = agree[agree.a < agree.b]  # each pair once
    agree = agree.drop_duplicates(["year", "a", "b"])
    agree = agree.assign(source="history", n_joint=None)[
        ["year", "a", "b", "agree", "n_joint", "source"]]

    names = (ideal.sort_values("year").groupby("iso3c")["Countryname"].last()
             .reset_index().rename(columns={"iso3c": "iso3", "Countryname": "name"}))
    extra = sorted((set(agree.a) | set(agree.b)) - set(names.iso3))
    names = pd.concat([names, pd.DataFrame({"iso3": extra, "name": extra})])

    pos = ideal.rename(columns={"iso3c": "iso3", "IdealPointFP": "ideal_point",
                                "NVotesFP": "n_votes"})[
        ["iso3", "year", "ideal_point", "n_votes"]].drop_duplicates(["iso3", "year"])

    with engine.begin() as conn:  # one transaction: all or nothing
        # Countries: keep names added by the live layer, refresh the rest.
        conn.execute(countries.delete().where(countries.c.iso3.in_(list(names.iso3))))
        conn.execute(countries.insert(), names.to_dict("records"))
        conn.execute(positions.delete())
        conn.execute(positions.insert(), pos.to_dict("records"))
        conn.execute(agreement.delete().where(agreement.c.source == "history"))
        log.info("Writing %d agreement rows ...", len(agree))
        records = agree.to_dict("records")
        for i in range(0, len(records), 50_000):
            conn.execute(agreement.insert(), records[i:i + 50_000])
    log.info("History loaded: %d countries, years %d-%d",
             len(names), agree.year.min(), agree.year.max())


def refresh(engine, force: bool = False) -> bool:
    """Update the history layer if needed. Returns True if data changed."""
    http = _session()
    marker = RAW_DIR / ".dataverse_version"  # version of the files on disk
    on_disk = marker.read_text().strip() if marker.exists() else None
    with engine.connect() as conn:
        loaded = get_meta(conn, "history_version")  # version in the database
    try:
        version, files = latest_version(http)
        online = True
    except requests.RequestException as err:
        log.warning("Dataverse is not available (%s)", err)
        if loaded and not force:
            log.info("Keeping history version %s, already in the database", loaded)
            return False
        files = files_on_disk()
        if on_disk is None or files is None:
            raise  # nothing to fall back on
        version, online = on_disk, False
    log.info("History version %s (on disk: %s, in database: %s)",
             version, on_disk, loaded)

    if version == loaded and not force:
        with engine.begin() as conn:
            set_meta(conn, "history_checked_at", now_iso())
        return False

    if online:
        for f in files.values():
            if force or on_disk != version or not (RAW_DIR / f["filename"]).exists():
                download(http, f["id"], f["filename"])
        marker.write_text(version)  # only reached if every download succeeded

    load_into_db(engine, files)
    with engine.begin() as conn:
        set_meta(conn, "history_version", version)
        if online:
            set_meta(conn, "history_checked_at", now_iso())
    return True
