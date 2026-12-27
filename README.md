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
| `<prefix>/alert` | JSON event, not retained (see below) |

From Jio's vehicle status and device record, published only once your car reports them. Engine values keep their last reading after ignition off.

| Topic | Payload |
|---|---|
| `<prefix>/vehicle_status` | e.g. `MOVING`, `PARKED` |
| `<prefix>/check_engine` | `true` when the check engine light (MIL) is on, checked every 15 min |
| `<prefix>/coolant_temp`, `<prefix>/intake_temp` | °C |
| `<prefix>/engine_load`, `<prefix>/throttle`, `<prefix>/fuel_level` | % |
| `<prefix>/ecu_voltage` | control module volts |
| `<prefix>/odometer` | km, from the car's OBD odometer |
| `<prefix>/gps_distance` | km the dongle has tracked since it was installed |
| `<prefix>/subscription_end` | ISO date the JioMotive subscription ends |
| `<prefix>/firmware` | dongle firmware version |

Trip data, as JSON, from Jio's trip analysis. Like Jio's app, these leave out trips under about 1 km. Every key is always present, `null` when Jio has no value.

| Topic | Payload |
|---|---|
| `<prefix>/last_trip` | newest trip: `distance_km`, `duration_min`, `start`, `end`, `avg_speed_kmh`, `max_speed_kmh`, `from`, `to` (locality and pin code), `rating` (out of 5) and counts of `harsh_braking`, `rapid_acceleration`, `rapid_deceleration`, `overspeeding`, `sharp_turns`. Jio ends a trip after 30 min with the engine off, so stops shorter than that (a fuel fill-up, say) stay inside one trip, and a trip is published only once it is final: about 32 min after the ignition turns off, or at the next 15 min check. |
| `<prefix>/week` | the last 7 days: `distance_km`, `trips`, `avg_speed_kmh`, `driving_min`, `idle_min`, `halt_min`, `rating` and the same counts. Checked hourly. |
| `<prefix>/distance_with_mil`, `<prefix>/distance_since_codes_cleared` | km |

Alerts from Jio (other than ignition) are published to `<prefix>/alert` as they arrive, with QoS 1. Alerts that arrive while the broker is down are held in memory and sent when it is back. Alerts more than 10 minutes old when the bridge sees them, e.g. from while it was stopped or waiting for a login, go to `<prefix>/alert_missed` instead, with the same payload, so they don't fire automations late:

```json
{"event_type": "geofence_enter", "zone": "Home", "zone_id": "…", "alert_type": "GeoFenceBreach",
 "message": "Car entered Home", "time": "2026-12-17T06:23:11+00:00", "latitude": 0.0, "longitude": 0.0}
```

`event_type` is one of `geofence_enter`, `geofence_exit`, `tow`, `accident`, `overspeeding` and `overspeeding_end` (with `speed` in km/h), `harsh_braking`, `rapid_acceleration`, `idle`, `low_battery`, `power_disconnect`, `dongle_removed`, `dongle_connected`, `dongle_loose`, `device_tamper`, `device_tamper_correction`, `device_low_battery`, `sim_changed`, `timefence_breach`, `engine_fault` (with `dtc` when Jio sends one), `maintenance_reminder`, `document_expiry`, `document_expired`, `trip_driving_score` or `other`. Which alerts Jio sends depends on what is enabled in the app; only geofence, overspeeding and dongle alerts have been seen so far.

Live position, speed and RPM go to Traccar, not MQTT.

### Home Assistant

- **Position and speed:** use HA's built-in **Traccar Server** integration. Some of its sensors are disabled by default.
- **Bridge and car state:** set `MQTT_HA_DISCOVERY=true` and a "JioMotive Bridge" device appears with the MQTT entities above. The vehicle status entities appear once the car first reports a value. Trip data shows as "Last trip" and "Last trip end", plus "Distance last 7 days", "Trips last 7 days" and "Driving rating last 7 days"; the full details are attributes of "Last trip" and "Distance last 7 days". Alerts become an **event** entity, so automations can trigger on an event type, e.g. `geofence_enter` or `engine_fault`. This needs HA's MQTT integration on the same broker.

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
