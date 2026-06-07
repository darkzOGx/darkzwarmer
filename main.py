"""Warmup runtime entry point.

  python main.py

Reads config.yaml, opens the SQLite DB, starts the APScheduler, and parks the
main thread until Ctrl+C.
"""
from __future__ import annotations

import logging
import logging.handlers
import signal
import sys
import time
from pathlib import Path

import yaml
from dotenv import load_dotenv

import database
import scheduler as scheduler_module

LOG_PATH = Path(__file__).resolve().parent / "warmup.log"
ENV_PATH = Path(__file__).resolve().parent / ".env"


def _setup_logging() -> None:
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s | %(message)s")
    root = logging.getLogger()
    root.setLevel(logging.INFO)

    file_handler = logging.handlers.RotatingFileHandler(
        LOG_PATH, maxBytes=5_000_000, backupCount=5, encoding="utf-8"
    )
    file_handler.setFormatter(fmt)

    stream_handler = logging.StreamHandler()
    stream_handler.setFormatter(fmt)

    root.handlers.clear()
    root.addHandler(file_handler)
    root.addHandler(stream_handler)


def _load_config() -> dict:
    with open(Path(__file__).resolve().parent / "config.yaml", encoding="utf-8") as f:
        return yaml.safe_load(f)


def _check_required_env() -> None:
    import os
    missing = [v for v in ("SMTP_USERNAME", "SMTP_PASSWORD") if not os.environ.get(v)]
    if missing:
        print(f"Missing required env vars: {', '.join(missing)}", file=sys.stderr)
        print("See .env.example for the full list.", file=sys.stderr)
        sys.exit(2)


def main() -> None:
    load_dotenv(ENV_PATH)
    _setup_logging()
    _check_required_env()
    config = _load_config()
    database.init_db()

    if not database.all_inboxes():
        print("No inboxes in DB. Run `python setup.py` first.", file=sys.stderr)
        sys.exit(3)

    warmup = scheduler_module.Warmup(config)
    warmup.start()

    def _stop(signum, frame):  # noqa: ANN001
        logging.info("Shutting down (signal %s)...", signum)
        warmup.shutdown()
        sys.exit(0)

    signal.signal(signal.SIGINT, _stop)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, _stop)

    logging.info("warmup running. Ctrl+C to stop.")
    while True:
        time.sleep(60)


if __name__ == "__main__":
    main()
