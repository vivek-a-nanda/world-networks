"""Refresh all data. Run with:  python -m worldnet.loader.refresh

This is the command that will later run on a schedule (an OpenShift CronJob).
It exits with a non-zero code if anything failed, so the scheduler can tell.
"""
import argparse
import logging
import sys

from ..db import get_engine, init_db, now_iso, set_meta
from . import history, live


def main() -> int:
    p = argparse.ArgumentParser(description="Refresh World Networks data")
    p.add_argument("--skip-history", action="store_true")
    p.add_argument("--skip-live", action="store_true")
    p.add_argument("--force-history", action="store_true",
                   help="re-download and reload the Voeten data")
    args = p.parse_args()
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    log = logging.getLogger("refresh")

    engine = get_engine()
    init_db(engine)
    failed = False

    if not args.skip_history:
        try:
            history.refresh(engine, force=args.force_history)
        except Exception:
            log.exception("History refresh failed")
            failed = True
    if not args.skip_live:
        try:
            live.refresh(engine)
        except Exception:
            log.exception("Live refresh failed")
            failed = True

    with engine.begin() as conn:
        # The web app uses this stamp to know its cached networks are stale.
        set_meta(conn, "data_stamp", now_iso())
    log.info("Done%s", " with errors" if failed else "")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
