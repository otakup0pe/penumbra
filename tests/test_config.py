import pytest

from penumbra.config import Config, _parse_name_map, _read_secret


def test_from_env_requires_ip_and_key(monkeypatch):
    monkeypatch.delenv("PENUMBRA_GATEWAY_IP", raising=False)
    monkeypatch.delenv("PENUMBRA_GATEWAY_KEY", raising=False)
    monkeypatch.delenv("PENUMBRA_GATEWAY_KEY_FILE", raising=False)
    with pytest.raises(ValueError):
        Config.from_env()


def test_gateway_key_from_file(monkeypatch, tmp_path):
    key_file = tmp_path / "gateway_key"
    key_file.write_text("  file-key-value\n")
    monkeypatch.setenv("PENUMBRA_GATEWAY_IP", "192.168.1.100")
    monkeypatch.setenv("PENUMBRA_GATEWAY_KEY_FILE", str(key_file))
    monkeypatch.delenv("PENUMBRA_GATEWAY_KEY", raising=False)
    cfg = Config.from_env()
    assert cfg.gateway_key == "file-key-value"


def test_gateway_key_file_takes_precedence_over_env(monkeypatch, tmp_path):
    key_file = tmp_path / "gateway_key"
    key_file.write_text("from-file")
    monkeypatch.setenv("PENUMBRA_GATEWAY_IP", "192.168.1.100")
    monkeypatch.setenv("PENUMBRA_GATEWAY_KEY", "from-env")
    monkeypatch.setenv("PENUMBRA_GATEWAY_KEY_FILE", str(key_file))
    cfg = Config.from_env()
    assert cfg.gateway_key == "from-file"


def test_read_secret_missing_file_raises(monkeypatch, tmp_path):
    monkeypatch.setenv("PENUMBRA_GATEWAY_KEY_FILE", str(tmp_path / "nope"))
    with pytest.raises(ValueError):
        _read_secret("PENUMBRA_GATEWAY_KEY")


def test_from_env_defaults(monkeypatch):
    monkeypatch.setenv("PENUMBRA_GATEWAY_IP", "192.168.1.100")
    monkeypatch.setenv("PENUMBRA_GATEWAY_KEY", "12ab345c-d67e-8f")
    for var in (
        "PENUMBRA_PORT",
        "PENUMBRA_POLL_INTERVAL",
        "PENUMBRA_USE_RADIO",
        "PENUMBRA_BLIND_NAMES",
        "PENUMBRA_LOG_LEVEL",
    ):
        monkeypatch.delenv(var, raising=False)
    cfg = Config.from_env()
    assert cfg.gateway_ip == "192.168.1.100"
    assert cfg.gateway_key == "12ab345c-d67e-8f"
    assert cfg.port == 9915
    assert cfg.poll_interval == 300.0
    assert cfg.use_radio is False
    assert cfg.blind_names == {}


def test_from_env_overrides(monkeypatch):
    monkeypatch.setenv("PENUMBRA_GATEWAY_IP", "10.0.0.5")
    monkeypatch.setenv("PENUMBRA_GATEWAY_KEY", "key")
    monkeypatch.setenv("PENUMBRA_PORT", "9000")
    monkeypatch.setenv("PENUMBRA_POLL_INTERVAL", "60")
    monkeypatch.setenv("PENUMBRA_USE_RADIO", "true")
    monkeypatch.setenv("PENUMBRA_BLIND_NAMES", "aa=Living Room, bb=Kitchen")
    cfg = Config.from_env()
    assert cfg.port == 9000
    assert cfg.poll_interval == 60.0
    assert cfg.use_radio is True
    assert cfg.blind_names == {"aa": "Living Room", "bb": "Kitchen"}


def test_parse_name_map_handles_junk():
    assert _parse_name_map(None) == {}
    assert _parse_name_map("") == {}
    assert _parse_name_map("noequals") == {}
    assert _parse_name_map("a=1,,b=2") == {"a": "1", "b": "2"}
