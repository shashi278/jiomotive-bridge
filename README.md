# jiomotive-bridge

[![Release](https://img.shields.io/github/v/release/shashi278/jiomotive-bridge)](https://github.com/shashi278/jiomotive-bridge/releases)
[![License](https://img.shields.io/github/license/shashi278/jiomotive-bridge)](LICENSE)

Self-hosted bridge for **JioMotive** (JioThings) car dongles. It reads your vehicle's data from the Jio cloud and gives it to the tools you already run:

- **[Traccar](https://www.traccar.org/)**: live track with speed, heading, RPM and ignition, over the OsmAnd protocol.
- **MQTT**: ignition, dongle state, car battery and bridge status as plain retained topics. Home Assistant discovery is optional.

Use either output on its own, or both.

> **Unofficial.** Not affiliated with Jio, Reliance or JioThings. It uses the same cloud API as the JioThings app, found by reverse engineering, so it can break whenever Jio changes something. Meant for personal use with your own device at low request volume. Tested with the JCR1440V dongle.

Requires a JioMotive dongle on a JioThings account you can log into, plus Traccar and/or an MQTT broker.

## Quick start

```yaml
services:
  jiomotive-bridge:
    image: ghcr.io/shashi278/jiomotive-bridge:latest   # or pin a version, e.g. :0.2
    restart: unless-stopped
    environment:
      TZ: Asia/Kolkata
      TRACCAR_URL: http://traccar:5055      # Traccar's OsmAnd port (optional)
      TRACCAR_DEVICE_ID: car
      MQTT_HOST: 192.168.1.10               # your broker (optional)
      MQTT_USER: jiomotive
      MQTT_PASSWORD: change-me
      MQTT_HA_DISCOVERY: "true"
    volumes:
      - ./jiomotive-data:/app/data
```

Log in once (an OTP is sent to your Jio number), then start it:

```bash
docker compose run --rm jiomotive-bridge python src/poc.py login --msisdn <your Jio number>
docker compose up -d jiomotive-bridge
docker compose logs -f jiomotive-bridge
```

A healthy start logs `connect: Success`, `trigger start`, and then `sent N point(s)` about once a minute while the car moves.

> Logging in through the bridge signs you out of the JioThings app once. You can log into the app again afterwards and the bridge keeps working.

## Configuration

Environment variables (or a `.env` file when running from source). At least one of Traccar or MQTT is required.

| Variable | Default | Description |
|---|---|---|
| `TRACCAR_URL` | none | OsmAnd endpoint, e.g. `http://traccar:5055`. Unset disables Traccar. |
| `TRACCAR_DEVICE_ID` | none | Identifier of the device you created in Traccar. |
| `MQTT_HOST` | none | Broker host. Unset disables MQTT. |
| `MQTT_PORT` | `1883` | Broker port. |
| `MQTT_USER`, `MQTT_PASSWORD` | none | Broker credentials, if required. |
| `MQTT_TOPIC_PREFIX` | `jiomotive` | Prefix for all topics. |
| `MQTT_HA_DISCOVERY` | off | `true` publishes Home Assistant discovery messages. |
| `JVTS_MSISDN` | none | Jio number, only for the login command (or pass `--msisdn`). |
| `JVTS_PDID` | none | Device id used by the `poc.py` commands that take a pdId. Not needed by the bridge. |

## Outputs

### Traccar

Create a device in Traccar and use its identifier as `TRACCAR_DEVICE_ID`. Each point carries position, timestamp, speed (in knots) and heading, plus these attributes when known: `ignition`, `rpm`, `obdSpeed` (km/h from the OBD bus).

The OsmAnd port has no authentication. The device identifier is all that identifies a sender, so keep it on a trusted network or behind a VPN.

### MQTT

All topics are retained.

| Topic | Payload |
|---|---|
| `<prefix>/status` | `online` / `offline` (also the last will) |
| `<prefix>/ignition` | `true` / `false` |
| `<prefix>/dongle` | `Sleep`, `Connected`, `ConnectionLost` |
| `<prefix>/battery` | volts, last known value |
| `<prefix>/login_required` | `true` / `false` |

```bash
mosquitto_sub -h <broker> -t 'jiomotive/#' -v
```

Live position, speed and RPM go to Traccar, not MQTT.

### Home Assistant

- **Position, speed, geofences:** use HA's built-in **Traccar Server** integration. Several of its sensors are disabled by default, so enable the ones you want. You can also expose attributes like `ignition` and `rpm`.
- **Bridge and car state:** set `MQTT_HA_DISCOVERY=true` and a "JioMotive Bridge" device appears with five entities (bridge, ignition, dongle state, car battery, login required). This needs HA's MQTT integration on the same broker.

## Good to know

- The first ~12 seconds of a trip are missing from the live stream, because the dongle needs that long to wake.
- After ignition off, location keeps flowing for about 5 minutes before the dongle sleeps. Ignition state comes from Jio's alerts, not the location stream.
- Short trips (under roughly 1 km) don't appear in Jio's app or trip API, but still show up in Traccar from the live stream. Jio does include them in its emailed Excel trip report; importing that is not implemented yet.
- Only the first vehicle and device on the account are used.
- **Re-login:** tokens refresh automatically. If Jio rejects the refresh token, the bridge logs `LOGIN REQUIRED`, sets `login_required` to `true`, and waits. Run the login command again and it carries on without a restart.
- **Backfill (experimental):** every 15 minutes the bridge compares recent Jio trip routes with what it already sent and fills in missing points, marked `source=backfill`. No action needed. It only fills gaps from when the bridge started, can't recover trips missing from Jio's trip API, and is still being tested, so report anything odd.

More detail on how it works is in [docs/how-it-works.md](docs/how-it-works.md).

## Data and security

`/app/data` holds `session.json` (Jio tokens, **treat as a password**), `state.json` and `pending.jsonl` (points waiting for Traccar). Don't share these files or unredacted logs, which can contain coordinates and device identifiers.

Jio's live stream is plain MQTT without TLS and carries your vehicle's position.

## Development

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
python src/poc.py login
python src/bridge.py --dry-run     # prints points; sends nothing, saves no state
```

`src/poc.py` is also a small CLI for exploring the API:

| Command | What it does |
|---|---|
| `login [--msisdn N]` | OTP login, saves tokens |
| `identity` | Account profile (its `userName` is used in API paths) |
| `status [pdId] [--raw]` / `location [pdId]` | Current GPS and OBD values |
| `watch [pdId] [--secs N]` | Poll status in a loop |
| `trips [pdId] [--days N] [--last]` | Recent trips from Jio |
| `trigger start\|stop [pdId]` | Start or stop the live MQTT stream |
| `refresh` | Force a token refresh |
| `api <method> [args...]` | Call any `JioMotive` client method, e.g. `api alerts 1` |

Find your pdId with `python src/poc.py api pdid`. The API itself is documented in [docs/api.md](docs/api.md).

## License

[MIT](LICENSE)