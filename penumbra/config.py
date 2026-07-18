"""Configuration for the penumbra exporter, sourced from environment variables."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Optional


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def _read_secret(name: str) -> str:
    """Read a secret from ``{name}_FILE`` (preferred) or ``{name}`` (fallback).

    A slim, mounted credential file keeps the secret out of the process
    environment, where it would leak via ``docker inspect``, ``/proc/<pid>/
    environ``, ``ps e``, and child processes. The plain-env fallback exists
    for local dev and tests only.
    """
    file_path = os.environ.get(f"{name}_FILE")
    if file_path:
        try:
            with open(file_path, "r", encoding="utf-8") as handle:
                return handle.read().strip()
        except OSError as exc:
            raise ValueError(f"{name}_FILE={file_path!r} could not be read: {exc}") from exc
    return os.environ.get(name, "").strip()


def _parse_name_map(raw: Optional[str]) -> dict:
    """Parse 'mac=Living Room,othermac=Kitchen' into {mac: name}."""
    mapping: dict = {}
    if not raw:
        return mapping
    for pair in raw.split(","):
        pair = pair.strip()
        if not pair or "=" not in pair:
            continue
        mac, _, name = pair.partition("=")
        mac = mac.strip()
        name = name.strip()
        if mac and name:
            mapping[mac] = name
    return mapping


@dataclass
class Config:
    gateway_ip: str
    gateway_key: str
    port: int = 9915
    poll_interval: float = 300.0
    use_radio: bool = False
    blind_names: dict = field(default_factory=dict)
    log_level: str = "INFO"

    @classmethod
    def from_env(cls) -> "Config":
        ip = os.environ.get("PENUMBRA_GATEWAY_IP", "").strip()
        key = _read_secret("PENUMBRA_GATEWAY_KEY")
        missing = []
        if not ip:
            missing.append("PENUMBRA_GATEWAY_IP")
        if not key:
            missing.append("PENUMBRA_GATEWAY_KEY (or PENUMBRA_GATEWAY_KEY_FILE)")
        if missing:
            raise ValueError(
                "missing required configuration: " + ", ".join(missing)
            )
        return cls(
            gateway_ip=ip,
            gateway_key=key,
            port=int(os.environ.get("PENUMBRA_PORT", "9915")),
            poll_interval=float(os.environ.get("PENUMBRA_POLL_INTERVAL", "300")),
            use_radio=_env_bool("PENUMBRA_USE_RADIO", False),
            blind_names=_parse_name_map(os.environ.get("PENUMBRA_BLIND_NAMES")),
            log_level=os.environ.get("PENUMBRA_LOG_LEVEL", "INFO").upper(),
        )
