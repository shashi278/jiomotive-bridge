# jiomotive-bridge

[![Release](https://img.shields.io/github/v/release/shashi278/jiomotive-bridge)](https://github.com/shashi278/jiomotive-bridge/releases)
[![License](https://img.shields.io/github/license/shashi278/jiomotive-bridge)](LICENSE)

Self-hosted bridge for **JioMotive** (JioThings) car OBD dongles. It reads your vehicle's data from the Jio cloud and sends it to:

- **[Traccar](https://www.traccar.org/)**: live track with speed, heading, RPM and ignition.
- **MQTT**: ignition, dongle state, car battery and bridge status, with optional Home Assistant discovery.

Use either output, or both. You need a JioMotive dongle on a JioThings account you can log into.

> **Unofficial.** Not affiliated with Jio, Reliance or JioThings. It uses the JioThings app's cloud API, found by reverse engineering, so it can break whenever Jio changes something. Meant for personal use with your own device. Tested with the JCR1440V dongle.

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

The container runs as uid 1000, so create the data folder with that owner first. Then log in once (Jio sends an OTP to your number) and start it:

```bash
mkdir -p jiomotive-data && sudo chown 1000:1000 jiomotive-data
docker compose run --rm jiomotive-bridge python src/poc.py login --msisdn <your Jio number>
docker compose up -d jiomotive-bridge
```

A healthy start logs `connect: Success` and `trigger start`, then `sent N point(s)` about once a minute while the car moves. `docker ps` shows the container as `healthy` while the bridge's main loop runs.

Logging in signs you out of the JioThings app once. You can log back into the app and the bridge keeps working.

## Configuration

Set these as environment variables, or in a `.env` file when running from source. Configure Traccar, MQTT, or both.

| Variable | Default | Description |
|---|---|---|
| `TRACCAR_URL` | none | OsmAnd endpoint, e.g. `http://traccar:5055`. Unset disables Traccar. |
| `TRACCAR_DEVICE_ID` | none | Identifier of the device you created in Traccar. |
| `MQTT_HOST` | none | Broker host. Unset disables MQTT. |
| `MQTT_PORT` | `1883` | Broker port. |
| `MQTT_USER`, `MQTT_PASSWORD` | none | Broker credentials, if required. |
| `MQTT_TOPIC_PREFIX` | `jiomotive` | Prefix for all topics. |
| `MQTT_HA_DISCOVERY` | `false` | `true` publishes Home Assistant discovery messages. |
| `JVTS_MSISDN` | none | Jio number for the login command, instead of `--msisdn`. |

## Outputs

### Traccar

Create a device in Traccar and set its identifier as `TRACCAR_DEVICE_ID`. Each point carries position, time, speed and heading, plus `ignition`, `rpm` and `obdSpeed` (km/h) when known.

Traccar's OsmAnd port has no authentication, so keep it on a trusted network or behind a VPN.

### MQTT

All topics are retained.

| Topic | Payload |
|---|---|
| `<prefix>/status` | `online` / `offline` (also the last will) |
| `<prefix>/ignition` | `true` / `false` |
| `<prefix>/dongle` | `Sleep`, `Connected`, `ConnectionLost` |
| `<prefix>/battery` | car battery volts, last known value |
| `<prefix>/login_required` | `true` when you need to log in again |

Live position, speed and RPM go to Traccar, not MQTT.

### Home Assistant

- **Position and speed:** use HA's built-in **Traccar Server** integration. Some of its sensors are disabled by default.
- **Bridge and car state:** set `MQTT_HA_DISCOVERY=true` and a "JioMotive Bridge" device appears with the five MQTT entities above. This needs HA's MQTT integration on the same broker.

## Good to know

- **Re-login:** tokens refresh on their own. If Jio rejects the session, the bridge logs `LOGIN REQUIRED`, sets `login_required` to `true` and waits. Run the login command again and it carries on without a restart.
- **Trip start:** the first ~12 seconds of each trip are missing, because the dongle takes that long to wake.
- **Short trips:** trips under about 1 km never appear in Jio's app or trip API. The live stream still sends them to Traccar.
- **Backfill (experimental):** every 15 minutes the bridge fills gaps in the Traccar track from Jio's trip routes, marked `source=backfill`.
- **One car:** only the first vehicle and device on the account are used.

Details are in [how it works](docs/how-it-works.md).

## Data and privacy

`/app/data` holds `session.json`, which contains your Jio tokens: **treat it like a password**. It also holds bridge state and points waiting to be sent to Traccar. Logs and these files can contain locations and device ids, so redact them before sharing.

Jio's live stream is plain MQTT without TLS. It carries your car's position over the internet, and the bridge can't change that.

## More

- [How it works](docs/how-it-works.md): data sources, forwarding rules, backfill.
- [Development](docs/development.md): running from source and the command line tool.
- [API notes](docs/api.md): the Jio cloud API as worked out for this project.
- [Security](SECURITY.md): reporting a vulnerability.

## License

[MIT](LICENSE)
