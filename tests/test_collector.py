from unittest.mock import patch

import pytest
from prometheus_client import CollectorRegistry

from penumbra.collector import (
    PenumbraCollector,
    Poller,
    _as_motor_map,
    _blind_family,
    _nudge_target,
    identify_blind,
)
from penumbra.config import Config


class FakeBlind:
    def __init__(
        self,
        mac,
        battery_level,
        battery_voltage,
        position,
        is_charging=False,
        rssi=-70,
        available=True,
        blind_type="RollerBlind",
    ):
        self.mac = mac
        self.battery_level = battery_level
        self.battery_voltage = battery_voltage
        self.position = position
        self.is_charging = is_charging
        self.RSSI = rssi
        self.available = available
        self.blind_type = blind_type
        self.updated_from_cache = 0
        self.updated_radio = 0
        self.updated_trigger = 0
        self.set_position_calls = []
        self.open_calls = 0
        self.stop_calls = 0

    def Update_from_cache(self):
        self.updated_from_cache += 1

    def Update(self):
        self.updated_radio += 1

    def Update_trigger(self):
        self.updated_trigger += 1

    def Set_position(self, position, motor=None, width=None, angle=None, restore_angle=False):
        self.set_position_calls.append((position, motor))

    def Open(self, motor=None):
        self.open_calls += 1

    def Stop(self, motor=None):
        self.stop_calls += 1


class FakeGateway:
    def __init__(self, blinds, fail=False):
        self.device_list = {b.mac: b for b in blinds}
        self.available = True
        self.RSSI = -60
        self.mac = "gatewaymac"
        self.N_devices = len(blinds)
        self._fail = fail
        self.get_device_list_calls = 0

    def GetDeviceList(self):
        self.get_device_list_calls += 1
        if self._fail:
            raise OSError("boom")

    def Update(self):
        if self._fail:
            raise OSError("boom")


def _config(**kwargs):
    base = dict(gateway_ip="1.2.3.4", gateway_key="k")
    base.update(kwargs)
    return Config(**base)


def test_as_motor_map():
    assert _as_motor_map(None) == {}
    assert _as_motor_map(55) == {"C": 55.0}
    assert _as_motor_map({"T": 10, "B": 20}) == {"T": 10.0, "B": 20.0}
    assert _as_motor_map({"T": 10, "B": None}) == {"T": 10.0}


def test_nudge_target_moves_toward_mid_travel():
    assert _nudge_target(0) == 20  # near open -> move down
    assert _nudge_target(100) == 80  # near closed -> move up
    assert _nudge_target(30) == 50
    assert _nudge_target(90) == 70
    assert _nudge_target(50) == 30  # tie goes toward open


def test_blind_family_maps_type_to_chemistry():
    assert _blind_family("RollerBlind") == "roller"
    assert _blind_family("HoneycombBlind") == "honeycomb"
    assert _blind_family("SomeOtherType") == "other"
    assert _blind_family("") == "other"


def test_identify_blind_scalar_jogs_and_restores():
    blind = FakeBlind("aa", 80, 6.2, position=30)
    gateway = FakeGateway([blind])
    with patch("penumbra.collector.MotionGateway", return_value=gateway):
        name = identify_blind(
            _config(blind_names={"aa": "Kitchen"}),
            "aa",
            settle=0,
            sleeper=lambda _s: None,
        )
    assert name == "Kitchen"
    # 30 -> jog to 50, then restore to 30 (single-motor: motor=None)
    assert blind.set_position_calls == [(50, None), (30, None)]


def test_identify_blind_tdbu_jogs_bottom_motor():
    blind = FakeBlind(
        "bb",
        {"T": 90, "B": 45},
        {"T": 6.1, "B": 5.9},
        position={"T": 0, "B": 100, "C": 50},
    )
    gateway = FakeGateway([blind])
    with patch("penumbra.collector.MotionGateway", return_value=gateway):
        identify_blind(_config(), "bb", settle=0, sleeper=lambda _s: None)
    # bottom motor at 100 -> jog to 80, restore to 100
    assert blind.set_position_calls == [(80, "B"), (100, "B")]


def test_identify_blind_without_position_pulses():
    blind = FakeBlind("cc", 80, 6.2, position=None)
    gateway = FakeGateway([blind])
    with patch("penumbra.collector.MotionGateway", return_value=gateway):
        identify_blind(_config(), "cc", settle=0, sleeper=lambda _s: None)
    assert blind.open_calls == 1
    assert blind.stop_calls == 1
    assert blind.set_position_calls == []


def test_identify_blind_unknown_mac_raises():
    gateway = FakeGateway([FakeBlind("aa", 80, 6.2, 30)])
    with patch("penumbra.collector.MotionGateway", return_value=gateway):
        with pytest.raises(LookupError):
            identify_blind(_config(), "zz")


def test_poll_once_scalar_blind():
    blind = FakeBlind("aa", battery_level=80, battery_voltage=6.2, position=30)
    gateway = FakeGateway([blind])
    with patch("penumbra.collector.MotionGateway", return_value=gateway):
        poller = Poller(_config(blind_names={"aa": "Living Room"}))
        snap = poller.poll_once()
    assert snap.success is True
    assert blind.updated_from_cache == 1
    assert blind.updated_radio == 0
    assert len(snap.blinds) == 1
    blind_snap = snap.blinds[0]
    assert blind_snap.name == "Living Room"
    assert blind_snap.battery_level == {"C": 80.0}
    assert blind_snap.position == {"C": 30.0}


def test_poll_once_tdbu_blind():
    blind = FakeBlind(
        "bb",
        battery_level={"T": 90, "B": 45},
        battery_voltage={"T": 6.1, "B": 5.9},
        position={"T": 0, "B": 100, "C": 50},
    )
    gateway = FakeGateway([blind])
    with patch("penumbra.collector.MotionGateway", return_value=gateway):
        poller = Poller(_config())
        snap = poller.poll_once()
    blind_snap = snap.blinds[0]
    assert blind_snap.battery_level == {"T": 90.0, "B": 45.0}
    assert blind_snap.position == {"T": 0.0, "B": 100.0, "C": 50.0}


def test_poll_once_uses_radio_when_configured():
    blind = FakeBlind("aa", 80, 6.2, 30)
    gateway = FakeGateway([blind])
    with patch("penumbra.collector.MotionGateway", return_value=gateway):
        poller = Poller(_config(use_radio=True))
        poller.poll_once()
    assert blind.updated_trigger == 1
    assert blind.updated_radio == 0


def test_poll_failure_retains_previous_blinds():
    blind = FakeBlind("aa", 80, 6.2, 30)
    gateway = FakeGateway([blind])
    with patch("penumbra.collector.MotionGateway", return_value=gateway):
        poller = Poller(_config())
        poller.poll_once()  # success: snapshot holds the blind
        gateway._fail = True
        snap = poller.poll_once()
    assert snap.success is False
    assert snap.gateway_available is False
    assert len(snap.blinds) == 1  # retained stale reading


def test_collector_emits_expected_metrics():
    blind = FakeBlind("aa", 80, 6.2, 30, is_charging=True)
    gateway = FakeGateway([blind])
    with patch("penumbra.collector.MotionGateway", return_value=gateway):
        poller = Poller(_config(blind_names={"aa": "Living Room"}))
        poller.poll_once()
    registry = CollectorRegistry()
    registry.register(PenumbraCollector(poller))
    assert registry.get_sample_value("motion_blinds_scrape_success") == 1.0
    assert (
        registry.get_sample_value(
            "motion_blinds_battery_level_percent",
            {"mac": "aa", "name": "Living Room", "motor": "C"},
        )
        == 80.0
    )
    assert (
        registry.get_sample_value(
            "motion_blinds_charging", {"mac": "aa", "name": "Living Room"}
        )
        == 1.0
    )
    assert (
        registry.get_sample_value(
            "motion_blinds_up", {"mac": "aa", "name": "Living Room"}
        )
        == 1.0
    )
    # voltage carries the blind_family label so per-family alert thresholds
    # can select honeycomb vs roller chemistry
    assert (
        registry.get_sample_value(
            "motion_blinds_battery_voltage_volts",
            {"mac": "aa", "name": "Living Room", "motor": "C", "blind_family": "roller"},
        )
        == 6.2
    )


def test_collector_voltage_carries_honeycomb_family():
    blind = FakeBlind(
        "bb", 19, 10.67, 0, blind_type="HoneycombBlind"
    )
    gateway = FakeGateway([blind])
    with patch("penumbra.collector.MotionGateway", return_value=gateway):
        poller = Poller(_config(blind_names={"bb": "Honey 4"}))
        poller.poll_once()
    registry = CollectorRegistry()
    registry.register(PenumbraCollector(poller))
    assert (
        registry.get_sample_value(
            "motion_blinds_battery_voltage_volts",
            {"mac": "bb", "name": "Honey 4", "motor": "C", "blind_family": "honeycomb"},
        )
        == 10.67
    )
