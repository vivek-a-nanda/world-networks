"""Settings, read from environment variables with sensible local defaults.

Reading settings from the environment (instead of hard-coding them) is what
lets the same code run on your PC, in a container and on OpenShift: each place
just sets different variables.
"""
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent

# Where downloaded raw files (and the local SQLite database) live.
DATA_DIR = Path(os.environ.get("DATA_DIR", BASE_DIR / "data"))
RAW_DIR = DATA_DIR / "raw"

# SQLite file locally; later e.g. postgresql+psycopg://user:pw@db:5432/worldnet
DATABASE_URL = os.environ.get(
    "DATABASE_URL", f"sqlite:///{(DATA_DIR / 'worldnet.db').as_posix()}"
)

# Sent with every outgoing request so data providers can see what we are.
USER_AGENT = os.environ.get(
    "USER_AGENT", "world-networks/0.1 (personal research app; python-requests)"
)
