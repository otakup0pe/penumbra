"""Polling and Prometheus collection for Motion Blinds gateways.

Unless `PENUMBRA_USE_RADIO=true` only data previous cached in the
controller will be used. This means if you use the stock remote,
rather than a cloud integration or app, you will not get accurate
information. Enabling the radio usage will have an impact on battery
life. Also note that with many supported blinds the battery level is
all lies.

"""
from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field
from typing import Optional

from motionblinds import MotionGateway
from prometheus_client.core import GaugeMetricFamily
from prometheus_client.registry import Collector

from .config import Config

_LOGGER = logging.getLogger("penumbra")


def _as_motor_map(value) -> dict:
    """Normalise a scalar-or-dict blind reading into {motor: value}."""
    if value is None:
        return {}
    if isinstance(value, dict):
        out: dict = {}
        for motor, val in value.items():
            if val is not None:
                out[str(motor)] = float(val)
        return out
    return {"C": float(value)}


def _nudge_target(position: float, delta: float = 20.0) -> int:
    """Pick a visibly-different position to jog to before restoring.

    Move toward mid-travel (0 = open, 100 = closed) so identify never drives a
    blind into a hard limit regardless of where it starts.
    """
    if position >= 50:
        return round(max(0.0, position - delta))
    return round(min(100.0, position + delta))


# The motionblinds library exposes blind_type as a BlindType IntEnum, which
# stringifies to the member name. Verified values (motion_blinds.py:58-65):
#   BlindType.RollerBlind = 1      -> "RollerBlind"
#   BlindType.HoneycombBlind = 4   -> "HoneycombBlind"
# These two families have distinct battery chemistry (Rollers ~8V, Honeys
# ~12V), so voltage-alert thresholds must be selected per family.
_BLIND_TYPE_ROLLER = "RollerBlind"
_BLIND_TYPE_HONEYCOMB = "HoneycombBlind"


def _blind_family(blind_type: str) -> str:
    """Map a motionblinds blind_type string to a battery-chemistry family.

    Returns 'roller', 'honeycomb', or 'other'. Unknown types fall back to
    'other' so the alert can exclude them from family-specific voltage
    thresholds rather than firing on the wrong curve.
    """
    if blind_type == _BLIND_TYPE_ROLLER:
        return "roller"
    if blind_type == _BLIND_TYPE_HONEYCOMB:
        return "honeycomb"
    return "other"


def identify_blind(config: "Config", mac: str, settle: float = 3.0, sleeper=time.sleep) -> str:
    """Physically jog one blind so a human can spot it, then restore position.

    A blind has no indicator light, so the only way to identify which window a
    MAC belongs to is to make it move. We read the current position, jog toward
    mid-travel, pause, and move back -- the reversal is unmistakable. Returns
    the blind's resolved name. Raises ``LookupError`` (with the known MACs) if
    no blind matches, ``ValueError`` if position feedback is missing.
    """
    gateway = MotionGateway(ip=config.gateway_ip, key=config.gateway_key)
    gateway.GetDeviceList()
    blind = None
    for candidate in gateway.device_list.values():
        if str(candidate.mac) == mac:
            blind = candidate
            break
    if blind is None:
        known = ", ".join(str(b.mac) for b in gateway.device_list.values())
        raise LookupError(known)

    blind.Update_from_cache()
    position = getattr(blind, "position", None)
    name = config.blind_names.get(mac, mac)
    _LOGGER.info("identifying %s (%s) -- current position %s", mac, name, position)

    if isinstance(position, dict):  # Top-Down-Bottom-Up: jog the bottom motor
        original = position.get("B")
        if original is None:
            raise ValueError("blind reports no bottom-motor position; cannot jog")
        original = round(float(original))
        blind.Set_position(_nudge_target(float(original)), motor="B")
        sleeper(settle)
        blind.Set_position(original, motor="B")
    elif position is None:  # no position feedback: pulse open, then stop
        _LOGGER.warning("no position feedback for %s; pulsing open/stop instead", mac)
        blind.Open()
        sleeper(settle)
        blind.Stop()
    else:
        original = round(float(position))
        blind.Set_position(_nudge_target(float(original)))
        sleeper(settle)
        blind.Set_position(original)

    return name


@dataclass
class BlindSnapshot:
    mac: str
    name: str
    blind_type: str
    blind_family: str
    available: bool
    is_charging: Optional[bool]
    rssi: Optional[int]
    battery_level: dict = field(default_factory=dict)
    battery_voltage: dict = field(default_factory=dict)
    position: dict = field(default_factory=dict)


@dataclass
class Snapshot:
    success: bool = False
    poll_timestamp: float = 0.0
    poll_duration: float = 0.0
    gateway_available: bool = False
    gateway_rssi: Optional[int] = None
    gateway_mac: str = ""
    gateway_devices: Optional[int] = None
    blinds: list = field(default_factory=list)


class Poller:
    """Owns the MotionGateway and refreshes a Snapshot on an interval."""

    def __init__(self, config: Config):
        self._config = config
        self._gateway = MotionGateway(ip=config.gateway_ip, key=config.gateway_key)
        self._have_device_list = False
        self._snapshot = Snapshot()
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    @property
    def snapshot(self) -> Snapshot:
        with self._lock:
            return self._snapshot

    def _refresh_device_list(self) -> None:
        # GetDeviceList populates device_type/mac/token and device_list; it
        # must run before Update. Re-run if we have never succeeded or the
        # list is empty (e.g. the gateway rebooted).
        if not self._have_device_list or not self._gateway.device_list:
            self._gateway.GetDeviceList()
            self._have_device_list = True

    def poll_once(self) -> Snapshot:
        start = time.monotonic()
        blinds: list = []
        try:
            self._refresh_device_list()
            self._gateway.Update()
            for blind in self._gateway.device_list.values():
                if self._config.use_radio:
                    # Update_trigger sends a unicast command to the gateway
                    # to poll the blind via 433MHz, then returns the immediate
                    # cached response — no multicast wait. Works across VLANs.
                    blind.Update_trigger()
                else:
                    blind.Update_from_cache()
                mac = str(blind.mac)
                blind_type = str(getattr(blind, "blind_type", "") or "")
                blinds.append(
                    BlindSnapshot(
                        mac=mac,
                        name=self._config.blind_names.get(mac, mac),
                        blind_type=blind_type,
                        blind_family=_blind_family(blind_type),
                        available=bool(getattr(blind, "available", False)),
                        is_charging=getattr(blind, "is_charging", None),
                        rssi=getattr(blind, "RSSI", None),
                        battery_level=_as_motor_map(getattr(blind, "battery_level", None)),
                        battery_voltage=_as_motor_map(getattr(blind, "battery_voltage", None)),
                        position=_as_motor_map(getattr(blind, "position", None)),
                    )
                )
            snapshot = Snapshot(
                success=True,
                poll_timestamp=time.time(),
                poll_duration=time.monotonic() - start,
                gateway_available=bool(getattr(self._gateway, "available", False)),
                gateway_rssi=getattr(self._gateway, "RSSI", None),
                gateway_mac=str(getattr(self._gateway, "mac", "") or ""),
                gateway_devices=getattr(self._gateway, "N_devices", None),
                blinds=blinds,
            )
        except Exception:  # never let a poll error kill the thread
            _LOGGER.exception("gateway poll failed")
            self._have_device_list = False  # force a fresh GetDeviceList next time
            prev = self.snapshot
            snapshot = Snapshot(
                success=False,
                poll_timestamp=prev.poll_timestamp,
                poll_duration=time.monotonic() - start,
                gateway_available=False,
                gateway_rssi=None,
                gateway_mac=prev.gateway_mac,
                gateway_devices=prev.gateway_devices,
                blinds=prev.blinds,  # retain last-known (now stale) readings
            )
        with self._lock:
            self._snapshot = snapshot
        return snapshot

    def _run(self) -> None:
        while not self._stop.is_set():
            self.poll_once()
            self._stop.wait(self._config.poll_interval)

    def start(self) -> None:
        if self._thread is not None:
            return
        # Prime one poll synchronously so /metrics has data immediately.
        self.poll_once()
        self._thread = threading.Thread(
            target=self._run, name="penumbra-poller", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)


class PenumbraCollector(Collector):
    """Yields Prometheus metric families from the poller's latest snapshot."""

    def __init__(self, poller: Poller):
        self._poller = poller

    def collect(self):
        snap = self._poller.snapshot

        yield GaugeMetricFamily(
            "motion_blinds_scrape_success",
            "1 if the last gateway poll succeeded, 0 otherwise",
            value=1 if snap.success else 0,
        )
        yield GaugeMetricFamily(
            "motion_blinds_last_poll_timestamp_seconds",
            "Unix timestamp of the last successful gateway poll",
            value=snap.poll_timestamp,
        )
        yield GaugeMetricFamily(
            "motion_blinds_poll_duration_seconds",
            "Duration of the last gateway poll in seconds",
            value=snap.poll_duration,
        )

        gateway_up = GaugeMetricFamily(
            "motion_blinds_gateway_up",
            "1 if the Motion gateway is available",
            labels=["gateway_mac"],
        )
        gateway_up.add_metric([snap.gateway_mac], 1 if snap.gateway_available else 0)
        yield gateway_up

        if snap.gateway_rssi is not None:
            gateway_rssi = GaugeMetricFamily(
                "motion_blinds_gateway_rssi_dbm",
                "Wi-Fi signal strength of the Motion gateway in dBm",
                labels=["gateway_mac"],
            )
            gateway_rssi.add_metric([snap.gateway_mac], snap.gateway_rssi)
            yield gateway_rssi

        if snap.gateway_devices is not None:
            gateway_devices = GaugeMetricFamily(
                "motion_blinds_gateway_devices",
                "Number of blinds connected to the Motion gateway",
                labels=["gateway_mac"],
            )
            gateway_devices.add_metric([snap.gateway_mac], snap.gateway_devices)
            yield gateway_devices

        up = GaugeMetricFamily(
            "motion_blinds_up",
            "1 if the blind is available/reachable",
            labels=["mac", "name"],
        )
        battery_level = GaugeMetricFamily(
            "motion_blinds_battery_level_percent",
            "Blind battery level in percent",
            labels=["mac", "name", "motor"],
        )
        battery_voltage = GaugeMetricFamily(
            "motion_blinds_battery_voltage_volts",
            "Blind battery voltage in volts",
            labels=["mac", "name", "motor", "blind_family"],
        )
        position = GaugeMetricFamily(
            "motion_blinds_position_percent",
            "Blind position in percent (0 = open, 100 = closed)",
            labels=["mac", "name", "motor"],
        )
        charging = GaugeMetricFamily(
            "motion_blinds_charging",
            "1 if the blind battery is currently charging",
            labels=["mac", "name"],
        )
        rssi = GaugeMetricFamily(
            "motion_blinds_rssi_dbm",
            "Blind-to-gateway radio signal strength in dBm",
            labels=["mac", "name"],
        )

        for blind in snap.blinds:
            up.add_metric([blind.mac, blind.name], 1 if blind.available else 0)
            for motor, val in blind.battery_level.items():
                battery_level.add_metric([blind.mac, blind.name, motor], val)
            for motor, val in blind.battery_voltage.items():
                battery_voltage.add_metric([blind.mac, blind.name, motor, blind.blind_family], val)
            for motor, val in blind.position.items():
                position.add_metric([blind.mac, blind.name, motor], val)
            if blind.is_charging is not None:
                charging.add_metric([blind.mac, blind.name], 1 if blind.is_charging else 0)
            if blind.rssi is not None:
                rssi.add_metric([blind.mac, blind.name], blind.rssi)

        yield up
        yield battery_level
        yield battery_voltage
        yield position
        yield charging
        yield rssi
