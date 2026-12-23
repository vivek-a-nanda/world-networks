"""Database tables and connection.

SQLAlchemy lets the same code talk to SQLite (a single file, used locally)
and PostgreSQL (a database server, used once we run in containers).
"""
from datetime import datetime, timezone

from sqlalchemy import (
    Column, Float, Integer, MetaData, String, Table, Text, create_engine, select,
)

from .config import DATA_DIR, DATABASE_URL

metadata = MetaData()

# One row per country code ever seen (ISO 3166 alpha-3, e.g. "USA").
countries = Table(
    "countries", metadata,
    Column("iso3", String(8), primary_key=True),
    Column("name", String(120), nullable=False),
)

# Ideal point = position on the "aligned with the West" (+) vs
# "developing-world consensus" (-) scale, per country and year.
positions = Table(
    "positions", metadata,
    Column("iso3", String(8), primary_key=True),
    Column("year", Integer, primary_key=True),
    Column("ideal_point", Float),
    Column("n_votes", Integer),
)

# Share of UN votes on which two countries agreed in a year (0..1).
# Stored once per pair with a < b. source = "history" (Voeten) or "live" (UN).
agreement = Table(
    "agreement", metadata,
    Column("year", Integer, primary_key=True),
    Column("a", String(8), primary_key=True),
    Column("b", String(8), primary_key=True),
    Column("agree", Float, nullable=False),
    Column("n_joint", Integer),
    Column("source", String(10), nullable=False),
)

# Live layer: each recorded General Assembly vote ...
resolutions = Table(
    "resolutions", metadata,
    Column("record_id", String(20), primary_key=True),
    Column("session", Integer, nullable=False),
    Column("vote_date", String(10)),
    Column("title", Text),
    Column("subject", Text),
    Column("yes", Integer),
    Column("no", Integer),
    Column("abstain", Integer),
    Column("non_voting", Integer),
)

# ... and how every country voted on it (Y, N, A, or X = did not vote).
votes = Table(
    "votes", metadata,
    Column("record_id", String(20), primary_key=True),
    Column("iso3", String(8), primary_key=True),
    Column("vote", String(1), nullable=False),
)

# Small key/value store: dataset version, last refresh times, ...
meta = Table(
    "meta", metadata,
    Column("key", String(50), primary_key=True),
    Column("value", Text),
)


def get_engine():
    if DATABASE_URL.startswith("sqlite"):
        DATA_DIR.mkdir(parents=True, exist_ok=True)
    # pool_pre_ping: test a connection before using it, and reconnect if the
    # database server was restarted (or went to sleep) in the meantime.
    return create_engine(DATABASE_URL, pool_pre_ping=True)


def init_db(engine) -> None:
    metadata.create_all(engine)


def get_meta(conn, key: str, default=None):
    row = conn.execute(select(meta.c.value).where(meta.c.key == key)).first()
    return row[0] if row else default


def set_meta(conn, key: str, value: str) -> None:
    conn.execute(meta.delete().where(meta.c.key == key))
    conn.execute(meta.insert().values(key=key, value=value))


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
