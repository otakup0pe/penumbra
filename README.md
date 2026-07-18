# penumbra

_the soft partial shadow a blind casts_

A set of integrations including a Prometheus exporter and local HTTP
API for **Motion Blinds** motorized window blinds and the many brands
that share their gateway API (Dooya, Brel-Home, iSmartWindow, Uprise,
3 Day Blinds, Bloc Blinds, and
[others](https://github.com/starkillerOG/motion-blinds#other-brands-of-blinds)).

Today it exports telemetry -- the headline metric is **battery
level**, so you find out a blind is dying *before* it dies. Local
open/close/position control is a planned follow-on.

## How it works

penumbra talks to a Motion Blinds **gateway** (the Wi-Fi bridge, e.g. a
Dooya DD7002B) over its UDP LAN API using the
[`motionblinds`](https://github.com/starkillerOG/motion-blinds) library
-- the same library Home Assistant's `motion_blinds` integration uses.

A background thread polls the gateway on an interval and caches a
snapshot; the `/metrics` endpoint serves that snapshot. This decouples
Prometheus' scrape cadence from how often the gateway is polled.

### Battery-gentle by default

The gateway reaches each blind over **433 MHz radio**. A live blind read
(`Update()`) triggers that radio round-trip -- which itself uses blind
battery. penumbra therefore reads the gateway's **cache**
(`Update_from_cache()`) by default: no radio, no added drain. Set
`PENUMBRA_USE_RADIO=true` only if you accept the battery cost of live
reads.

## Configuration

All configuration is via environment variables.

| Variable | Required | Default | Description |
| --- | --- | --- | --- |
| `PENUMBRA_GATEWAY_IP` | yes | -- | IP address of the Motion gateway |
| `PENUMBRA_GATEWAY_KEY` | yes* | -- | 16-char gateway key (see below), e.g. `12ab345c-d67e-8f` |
| `PENUMBRA_GATEWAY_KEY_FILE` | yes* | -- | Path to a file containing the gateway key. **Preferred** over `PENUMBRA_GATEWAY_KEY` -- keeps the secret out of the process environment. Takes precedence when both are set. |
| `PENUMBRA_PORT` | no | `9915` | Port for the `/metrics` HTTP server |
| `PENUMBRA_POLL_INTERVAL` | no | `300` | Seconds between gateway polls |
| `PENUMBRA_USE_RADIO` | no | `false` | Poll blinds over radio (`Update`) instead of the gateway cache |
| `PENUMBRA_BLIND_NAMES` | no | -- | `mac=Name` pairs, comma-separated, to label blinds (e.g. `abc0001=Living Room,abc0002=Kitchen`) |
| `PENUMBRA_LOG_LEVEL` | no | `INFO` | Python log level |

\* Provide the gateway key via **either** `PENUMBRA_GATEWAY_KEY_FILE` (a slim
credential file, preferred) **or** `PENUMBRA_GATEWAY_KEY` (env var, convenient
for local dev). Prefer the file: env vars leak through `docker inspect`,
`/proc/<pid>/environ`, and child processes.

### Getting the gateway key

From the official "Motion Blinds" app: tap the three dots -> Settings ->
"Motion APP About", then tap that page **5 times**; a popup shows the
16-character key. Include the `-` characters.

### Discovering blind names

`PENUMBRA_BLIND_NAMES` maps blind MAC addresses to friendly labels -- but you
need the MACs first. Let penumbra enumerate them:

```
penumbra --list-blinds
```

It polls the gateway once and prints a ready-to-edit line where each name
defaults to its MAC:

```
abc0001=abc0001,abc0002=abc0002
```

Replace each right-hand side with a name and set the result as
`PENUMBRA_BLIND_NAMES`. With Docker, `make list-blinds` does the same against
your local-dev config (see [Development](#development)).

Not sure which physical window a MAC belongs to? A blind has no indicator
light, so penumbra identifies one the only way it can -- by moving it:

```
penumbra --identify abc0001
```

This jogs that blind (a short move toward mid-travel, then back to where it
started) so you can see which window reacts. It uses the 433 MHz radio and a
little battery, by design -- run it only when mapping names. Top-Down-Bottom-Up
blinds jog their bottom motor.

## Metrics

| Metric | Labels | Description |
| --- | --- | --- |
| `motion_blinds_battery_level_percent` | `mac`, `name`, `motor` | Battery level (%) |
| `motion_blinds_battery_voltage_volts` | `mac`, `name`, `motor` | Battery voltage (V) |
| `motion_blinds_position_percent` | `mac`, `name`, `motor` | Position (0 = open, 100 = closed) |
| `motion_blinds_charging` | `mac`, `name` | 1 if charging |
| `motion_blinds_rssi_dbm` | `mac`, `name` | Blind-to-gateway signal (dBm) |
| `motion_blinds_up` | `mac`, `name` | 1 if the blind is reachable |
| `motion_blinds_gateway_up` | `gateway_mac` | 1 if the gateway is available |
| `motion_blinds_gateway_rssi_dbm` | `gateway_mac` | Gateway Wi-Fi signal (dBm) |
| `motion_blinds_gateway_devices` | `gateway_mac` | Number of connected blinds |
| `motion_blinds_scrape_success` | -- | 1 if the last poll succeeded |
| `motion_blinds_last_poll_timestamp_seconds` | -- | Unix time of the last successful poll |
| `motion_blinds_poll_duration_seconds` | -- | Duration of the last poll |

The `motor` label is `C` for ordinary single-motor blinds, and `T`/`B`
(plus `C` for combined position) for Top-Down-Bottom-Up (TDBU) blinds.

Alert on `motion_blinds_battery_level_percent` for a low battery, and on
`motion_blinds_scrape_success == 0` or a stale
`motion_blinds_last_poll_timestamp_seconds` so a dead exporter does not
masquerade as healthy blinds.

## Running

### pip

```
pip install .
PENUMBRA_GATEWAY_IP=192.168.1.100 PENUMBRA_GATEWAY_KEY=12ab345c-d67e-69 penumbra
```

### Docker

```
docker build -t penumbra .

# Keep the gateway key in a slim cred file, not an env var.
install -m 0600 /dev/null gateway_key
printf '%s' '12ab345c-d67e-8f' > gateway_key

docker run --rm --network host \
  -e PENUMBRA_GATEWAY_IP=192.168.1.100 \
  -v "$PWD/gateway_key:/run/secrets/penumbra_gateway_key:ro" \
  -e PENUMBRA_GATEWAY_KEY_FILE=/run/secrets/penumbra_gateway_key \
  penumbra
```

Host networking is recommended: the gateway API is UDP, and gateway
auto-discovery / multicast pushes need the container on the same L2
network as the gateway. With a fixed `PENUMBRA_GATEWAY_IP`, unicast
polling works as long as the host can route UDP to the gateway.

## Development

Run the test suite in a container (builds the Dockerfile `test` stage and
runs pytest inside it -- reproducible on any host with docker):

```
make test
```

Or directly with a local interpreter:

```
pip install -e .[dev]
pytest
```

### Local run against a real gateway

Build and run the runtime image against a gateway on your LAN, entirely
through the Makefile:

```
cp penumbra.env.example penumbra.env        # edit IP/port/etc -- no secrets
mkdir -p secrets
printf '%s' '12ab345c-d67e-8f' > secrets/gateway_key

make list-blinds                            # discover mac=name pairs
make identify MAC=abc0001                    # jog one blind to spot its window
make run                                     # exporter on :9915, /metrics
```

`make run` uses host networking, loads non-secret config from `penumbra.env`,
and mounts `secrets/gateway_key` read-only as `PENUMBRA_GATEWAY_KEY_FILE`.
Both `penumbra.env` and `secrets/` are gitignored.

## Note on AI Usage

This project has been developed with AI assistance. Contributions making
use of AI generated content are welcome, however they _must_ be human
reviewed prior to submission as pull requests, or issues. All contributors
must be able to fully explain and defend any AI generated code,
documentation, issues, or tests they submit. Contributions making use of
AI must have this explicitly declared in the pull request or issue. This
also applies to utilization of AI for reviewing of pull requests.

## Feedback

Open an issue at https://github.com/otakup0pe/penumbra/issues

## License

MIT. See [LICENSE](LICENSE).
