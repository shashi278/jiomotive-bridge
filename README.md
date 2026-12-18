# jiomotive-bridge

A small self-hosted service that takes the data your **JioMotive** (JioThings) car dongle sends to the Jio cloud and makes it available to the tools you actually want to use:

- **[Traccar](https://www.traccar.org/)**: live GPS track with speed, heading, RPM and ignition, forwarded over the OsmAnd protocol.
- **MQTT**: ignition, dongle state, car battery voltage and bridge status as plain retained topics that any subscriber can use. Home Assistant is supported through optional MQTT discovery.

Either output can be used on its own.

> **Unofficial.** This project is not affiliated with or endorsed by Jio, Reliance or JioThings. It uses the same cloud API as the JioThings mobile app, which was worked out by reverse engineering, so Jio can change or break it at any time. It is meant for personal use with your own device, at low request volume.

Tested with the JioMotive JCR1440V OBD dongle.

## Features

- Live position, speed, heading, engine RPM and ignition state, about once a second while driving.
- Starts and keeps alive the cloud's live stream by itself, including after the dongle sleeps, wakes or drops its connection.
- Fills gaps in the track from Jio's recorded trip routes (for example if the bridge was down or the dongle lost signal).
- Retry queue for Traccar: points are held and sent later if Traccar is unreachable.
- Generic MQTT topics with a configurable prefix, plus optional Home Assistant discovery.
- Handles token refresh on its own and tells you (log and MQTT) when a new login is needed.
- Tiny: one Python process, no database, state kept in a few small files.

## How it works

```
                         ┌─────────────────────────────┐
 Jio MQTT (live) ───────▶│                             │───▶ Traccar (OsmAnd, HTTP)
                         │       jiomotive-bridge      │
 Jio REST (alerts,  ────▶│                             │───▶ MQTT broker ──▶ Home Assistant,
 status, trip routes)    └─────────────────────────────┘                     anything else
```

1. **Live stream.** The Jio cloud publishes location, speed and RPM over MQTT, but only after a `start` trigger is sent. The bridge sends it at startup, when the dongle wakes, when the ignition turns on, and whenever the stream goes quiet for about 15 seconds while the car is on.
2. **Polling.** Ignition alerts are polled every 15 s and vehicle status every 60 s. They detect ignition on/off, dongle state and battery voltage, and position while the car is parked.
3. **Forwarding.** Live points go to Traccar. While moving, every point is sent. While parked (speed up to 2 km/h), one point every 30 s.
4. **Backfill.** Every 15 minutes the bridge compares the last 3 days of Jio trip routes with what it has already sent, and sends only the missing points, tagged `source=backfill`.

## Requirements

- A JioMotive dongle on a JioThings account that you can log into (the login uses an OTP sent to your Jio number).
- Docker, or Python 3.11+.
- Traccar and/or an MQTT broker.

## Quick start (Docker Compose)

```yaml
services:
  jiomotive-bridge:
    image: ghcr.io/shashi278/jiomotive-bridge:latest
    restart: unless-stopped
    environment:
      TZ: Asia/Kolkata
      # Traccar (optional): the OsmAnd port, not the web UI port
      TRACCAR_URL: http://traccar:5055
      TRACCAR_DEVICE_ID: car
      # MQTT (optional)
      MQTT_HOST: mosquitto
      MQTT_USER: ""
      MQTT_PASSWORD: ""
      MQTT_HA_DISCOVERY: "true"
    volumes:
      - ./jiomotive-data:/app/data
```

**1. Log in once** (stores tokens in the data volume):

```bash
docker compose run --rm jiomotive-bridge python src/poc.py login --msisdn <your Jio number>
```

Enter the OTP when asked.

**2. Start it:**

```bash
docker compose up -d jiomotive-bridge
docker compose logs -f jiomotive-bridge
```

A healthy start logs `connect: Success` for the Jio broker, `trigger start`, and then `sent N point(s)` about once a minute while points flow.

### Logging in signs the phone app out

The cloud allows one session per account. Logging in through the bridge signs you out of the JioThings app once. You can then log into the app again; in testing the bridge keeps working, because it runs on its own refresh token. You only need to log in through the bridge again if the refresh token is rejected (see [Re-login](#re-login)).

## Configuration

All configuration is through environment variables (or a `.env` file when running from source).

| Variable | Default | Description |
|---|---|---|
| `TRACCAR_URL` | none | OsmAnd endpoint of your Traccar server, e.g. `http://traccar:5055`. Leave unset to disable Traccar output. |
| `TRACCAR_DEVICE_ID` | none | Identifier of the device you created in Traccar. Required if `TRACCAR_URL` is set. |
| `MQTT_HOST` | none | MQTT broker host. Leave unset to disable MQTT output. |
| `MQTT_PORT` | `1883` | Broker port. |
| `MQTT_USER`, `MQTT_PASSWORD` | none | Broker credentials, if needed. |
| `MQTT_TOPIC_PREFIX` | `jiomotive` | Prefix for all published topics. |
| `MQTT_HA_DISCOVERY` | off | Set to `true` to publish Home Assistant MQTT discovery messages. |
| `JVTS_MSISDN` | none | Your Jio number. Only used by the login command, which also accepts `--msisdn`. |

At least one of Traccar or MQTT must be configured, otherwise the bridge exits.

## Traccar

1. In Traccar, add a device and set its **identifier** (for example `car`). Use the same value for `TRACCAR_DEVICE_ID`.
2. Point `TRACCAR_URL` at Traccar's OsmAnd port (5055 inside Docker, unless you mapped it elsewhere).

Each point carries latitude, longitude, timestamp, speed (converted to knots, as Traccar expects) and heading, plus these attributes when available:

| Attribute | Meaning |
|---|---|
| `ignition` | `true` / `false`, from Jio's ignition alerts |
| `rpm` | engine RPM |
| `obdSpeed` | speed from the car's OBD bus (km/h) |
| `source` | `backfill` for points added from trip routes |

The OsmAnd port has no authentication: the device identifier is the only thing that identifies a sender. Keep it on a trusted network or behind a VPN.

## MQTT

All topics are retained. `<prefix>` is `MQTT_TOPIC_PREFIX`.

| Topic | Payload | Notes |
|---|---|---|
| `<prefix>/status` | `online` / `offline` | `offline` is the last will, so it also covers crashes. |
| `<prefix>/ignition` | `true` / `false` | From Jio's ignition alerts, usually within seconds to a minute. |
| `<prefix>/dongle` | `Sleep`, `Connected`, `ConnectionLost` | Parked cars show `Sleep`. |
| `<prefix>/battery` | volts, e.g. `14.1` | Last known value; it only updates while the dongle is awake. |
| `<prefix>/login_required` | `true` / `false` | `true` when the Jio refresh token was rejected. |

```bash
mosquitto_sub -h <broker> -t 'jiomotive/#' -v
```

Live position, speed and RPM are not published to MQTT. They go to Traccar.

### Home Assistant

Two complementary pieces:

- **Position, speed, geofences, trips:** add Home Assistant's built-in **Traccar Server** integration (Settings → Devices & services → Add integration). Speed, geofence, motion and address sensors are disabled by default. Enable the ones you want. In the integration options you can expose attributes such as `ignition` and `rpm`.
- **Bridge and car state:** set `MQTT_HA_DISCOVERY=true` and the bridge creates a "JioMotive Bridge" device through MQTT discovery, with bridge status, login required, ignition, dongle state and car battery. This needs the MQTT integration in Home Assistant pointing at the same broker.

## Behaviour to expect

- **The first ~12 seconds of a trip** are not on the live stream (the dongle needs about that long to wake up). Backfill covers part of this from Jio's trip routes.
- **After ignition off,** location keeps flowing for about 5 minutes, then the dongle sleeps. Speed and RPM stop at ignition off. Ignition state comes from Jio's alerts, not from the location stream.
- **Short trips** (roughly under 1 km, based on observation) are missing from Jio's trip API and app. They still appear in Traccar from the live stream, but backfill cannot recover them.
- **Dongle drops** (`ConnectionLost`) leave a gap while the dongle has no signal. The bridge keeps re-sending `start` and resumes when it reconnects.
- **Backfill** only fills gaps from the time the bridge first started tracking coverage; it never re-sends older history.
- **Only the first vehicle and device** on the account are used.

## Re-login

Access tokens last about 30 minutes and are refreshed automatically. If Jio ever rejects the refresh token, the bridge logs `LOGIN REQUIRED`, sets `<prefix>/login_required` to `true`, pauses polling, and checks every 30 seconds for a new session. Run the login command again. The bridge picks up the new session without a restart.

## Data and security

The data volume (`/app/data`) holds:

| File | Contents |
|---|---|
| `session.json` | Jio tokens. **Treat as a password.** |
| `state.json` | Last seen alert, last sent point, covered time spans |
| `pending.jsonl` | Points waiting to be sent to Traccar |

Other things to know:

- The Jio live stream (`jap.vts.jio.com:1883`) is plain MQTT without TLS and carries your vehicle's position. The bridge also receives credentials for it from the Jio API.
- Don't share logs or data files unredacted; they can contain coordinates, tokens and device identifiers.

## Command line tool

`src/poc.py` is a small CLI for exploring the API, using the same client and session as the service:

```bash
python src/poc.py login
python src/poc.py identity
python src/poc.py status [--raw]
python src/poc.py trips --days 7
python src/poc.py api alerts 1 0 5     # call any client method
```

## Running from source

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env        # create it with the variables above
python src/poc.py login
python src/bridge.py --dry-run   # prints points, sends nothing, saves no state
python src/bridge.py
```

## Project layout

| File | Role |
|---|---|
| `src/bridge.py` | Entry point and main loop |
| `src/jiomotive.py` | Jio cloud client: login, token refresh, API calls |
| `src/ingest.py` | Jio live MQTT stream into an internal queue |
| `src/poller.py` | Scheduled REST reads (alerts, status, backfill) |
| `src/core.py` | Car state, forwarding rules, stream watchdog |
| `src/traccar.py` | OsmAnd forwarder with retry queue |
| `src/mqtt_out.py` | MQTT publisher and Home Assistant discovery |
| `src/backfill.py` | Gap filling from trip routes |
| `src/poc.py` | Command line tool |

The main loop is single threaded; only the MQTT client runs in a background thread, and it just queues messages.

## License

MIT. See `LICENSE`.
