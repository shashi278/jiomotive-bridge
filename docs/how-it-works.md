# How it works

```
                         ┌─────────────────────────────┐
 Jio MQTT (live) ───────▶│                             │───▶ Traccar (OsmAnd, HTTP)
                         │       jiomotive-bridge      │
 Jio REST (alerts,  ────▶│                             │───▶ MQTT broker ──▶ Home Assistant,
 status, trip routes)    └─────────────────────────────┘                     anything else
```

## Data sources

- **Live stream.** Jio's cloud publishes location, speed and RPM over MQTT at about 1 Hz, but only after a `start` trigger is sent to the REST API. The bridge sends `start` at launch, on MQTT reconnect, when the dongle becomes `Connected`, when ignition turns on, and when `location` has been silent for about 15 s while the car is on (at most once per 30 s).
- **Polling.** Alerts every 15 s (ignition, plus every other alert type as an event); vehicle status every 60 s (dongle state, battery voltage, engine values such as the check engine light and coolant temperature, and the last position while parked and the stream is silent); the device record every 15 min (check engine light, subscription end, firmware); the newest trip summary every 15 min and 32 min after ignition off, published only once it ended at least 30 min ago (Jio merges engine-off stops shorter than 30 min into one trip); the three weekly insight reports every hour; trip routes every 15 min for backfill. Geofence names are fetched when an alert names an unknown fence, at most every 10 min.
- **Alerts.** Each alert is published once, tracked by `alertId` (`seen_alerts` in `state.json`). Ids are recorded only after their events have been handled, so if a token failure interrupts a poll, the same alerts are sent on the next one. Ignition and other alerts are parsed separately, so a malformed record in one can't block the other. On its first run the bridge stores a start time (`alerts_since`) and never sends alerts Jio received before it. After that, an unseen alert more than 10 minutes old (one that came in while the bridge was stopped or waiting for a login) goes to `<prefix>/alert_missed`, not `<prefix>/alert`, so the Home Assistant event entity doesn't fire for it hours late. Jio normally receives an alert within about 1.5 minutes of the event. Alert events use QoS 1, so paho holds them in memory (up to 500) while the broker is down; a restart during an outage loses them.
- **Check engine light** comes only from the device record, not from the status poll, so the two can't disagree and make the sensor flip.
- **Login.** An OTP login on the JioThings account gives a JWT, which is exchanged for an OAuth access token (about 30 min) and a refresh token. The bridge refreshes before expiry and retries once on a 401.

## Forwarding rules

- While moving (above 2 km/h), every live point goes to Traccar.
- While parked, one point every 30 s. Points flagged "last known location" are dropped.
- Speed is converted to knots (km/h × 0.539957). `rpm` and `obdSpeed` are attached only if fresh (within 5 s of the point).
- Unsent points wait in a queue (persisted in `pending.jsonl`) and are retried every 30 s while Traccar is unreachable.
- Ignition comes from Jio's ignition alerts, because location keeps arriving for about 5 minutes after ignition off.

## Backfill (experimental)

The bridge keeps the time spans it has already sent (`covered` in `state.json`). Every 15 minutes it fetches the last 3 days of trip routes from Jio and sends any route point that is more than 20 s from every covered span, tagged `source=backfill`. It never sends points older than the moment coverage tracking began, and skips trips with zero distance.

Jio's trip API omits very short trips (roughly under 1 km, by observation), so backfill cannot recover those. They are in Jio's emailed Excel trip report, which is not read by the bridge.

## Dongle states seen

`Sleep` (parked), `Connected` (awake), `ConnectionLost` (dongle lost signal; the stream pauses and the watchdog keeps re-sending `start` until it returns).

## Process model

One loop in `bridge.py` does everything. The only extra thread is the Jio MQTT client, which just parses messages and puts them on a queue. Because only the main thread calls the API client, token refresh needs no locking.

The loop touches `data/heartbeat` every 30 s, also while waiting for a login. The Docker health check marks the container unhealthy if the file is more than 3 minutes old. Plain Docker only reports that; restarting on it needs an orchestrator or a tool like autoheal.

## Files

| File | Role |
|---|---|
| `src/bridge.py` | Entry point and main loop |
| `src/jiomotive.py` | Jio cloud client: login, token refresh, API calls |
| `src/ingest.py` | Jio live MQTT stream into the queue |
| `src/poller.py` | Scheduled REST reads (alerts, status, backfill) |
| `src/alerts.py` | Jio alerts into events |
| `src/reports.py` | Trip summaries and weekly reports into JSON |
| `src/core.py` | Car state, forwarding rules, stream watchdog |
| `src/traccar.py` | OsmAnd forwarder with retry queue |
| `src/mqtt_out.py` | MQTT publisher and Home Assistant discovery |
| `src/backfill.py` | Gap filling from trip routes |
| `src/poc.py` | Command line tool |