"""Standalone PostgreSQL-backed job worker."""

import argparse
import asyncio
import logging
import math

from app.tools.clipper import worker


def _positive_interval(value: str) -> float:
    try:
        seconds = float(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("expected a positive number of seconds") from exc
    if not math.isfinite(seconds) or seconds <= 0:
        raise argparse.ArgumentTypeError("expected a positive number of seconds")
    return seconds


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, argument_default=argparse.SUPPRESS)
    parser.add_argument("--once", action="store_true", help="Run recovery and one queue drain pass")
    parser.add_argument("--poll-interval", type=_positive_interval, help="Queue polling interval in seconds")
    parser.add_argument("--reconcile-interval", type=_positive_interval, help="Lease reconciliation interval in seconds")
    parser.add_argument("--cleanup-interval", type=_positive_interval, help="Media cleanup interval in seconds")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    asyncio.run(worker.run_worker(**vars(args)))


if __name__ == "__main__":
    main()
