"""Entry point: start the HTTP server and the polling thread."""
from __future__ import annotations

import argparse
import logging
import signal
import sys
import threading

from prometheus_client import REGISTRY, start_http_server

from .collector import PenumbraCollector, Poller, identify_blind
from .config import Config

_LOGGER = logging.getLogger("penumbra")


def run(config: Config) -> None:
    logging.basicConfig(
        level=getattr(logging, config.log_level, logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    poller = Poller(config)
    poller.start()
    REGISTRY.register(PenumbraCollector(poller))

    start_http_server(config.port)
    _LOGGER.info(
        "penumbra listening on :%d (gateway=%s, poll_interval=%.0fs, use_radio=%s)",
        config.port,
        config.gateway_ip,
        config.poll_interval,
        config.use_radio,
    )

    stop = threading.Event()

    def _handle(signum, _frame):
        _LOGGER.info("received signal %s, shutting down", signum)
        stop.set()

    signal.signal(signal.SIGTERM, _handle)
    signal.signal(signal.SIGINT, _handle)
    stop.wait()
    poller.stop()


def list_blinds(config: Config) -> int:
    """Discover blinds and print a ready-to-edit PENUMBRA_BLIND_NAMES template.

    Polls the gateway once and prints one comma-joined ``mac=name`` string --
    unnamed blinds default to ``mac=mac`` so you just replace the right-hand
    side, then paste the result into ``PENUMBRA_BLIND_NAMES``.
    """
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(message)s")
    poller = Poller(config)
    snap = poller.poll_once()
    if not snap.success or not snap.blinds:
        print(
            "no blinds discovered (gateway unreachable or empty device list)",
            file=sys.stderr,
        )
        return 1
    print("# discovered blinds -- rename, then set PENUMBRA_BLIND_NAMES to:")
    print(",".join(f"{b.mac}={b.name}" for b in snap.blinds))
    return 0


def identify(config: Config, mac: str) -> int:
    """Jog one blind by MAC so a human can see which window it is."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    try:
        name = identify_blind(config, mac)
    except LookupError as exc:
        print(f"no blind with mac {mac!r}; known macs: {exc}", file=sys.stderr)
        return 1
    except (OSError, ValueError) as exc:
        print(f"identify failed: {exc}", file=sys.stderr)
        return 1
    print(f"jogged {mac} ({name}) -- watch which window moved")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(
        prog="penumbra",
        description="Prometheus exporter for Motion Blinds gateways.",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--list-blinds",
        action="store_true",
        help="discover blinds via the gateway, print a PENUMBRA_BLIND_NAMES "
        "template, and exit",
    )
    mode.add_argument(
        "--identify",
        metavar="MAC",
        help="jog the blind with this MAC (move and restore) so you can spot "
        "which window it is, then exit",
    )
    args = parser.parse_args()
    try:
        config = Config.from_env()
    except ValueError as exc:
        print(f"configuration error: {exc}", file=sys.stderr)
        return 2
    if args.list_blinds:
        return list_blinds(config)
    if args.identify:
        return identify(config, args.identify)
    run(config)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
