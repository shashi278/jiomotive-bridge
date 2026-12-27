"""Slow REST reads, turned into the same events MQTT produces."""
import json
import logging
import time
from datetime import datetime, timezone

import requests

import alerts
import backfill
import jiomotive
import reports

log = logging.getLogger("poller")
ON, OFF = ("on", "true", "1"), ("off", "false", "0")
SENSORS = {  # MQTT key -> vehicle status field, {"sts", "value"[, "unit"]}. Which ones exist depends on the car.
    # check_engine comes only from the device record (device_events), so two sources can't disagree.
    "coolant_temp": "engineCollantTemperature",
    "intake_temp": "intakeAirTemperature",
    "engine_load": "calculatedEngineLoadValue",
    "throttle": "absoluteThrottlePosition",
    "ecu_voltage": "controlModuleVoltage",
    "fuel_level": "fuelLevel",
    "odometer": "odometer",
    "distance_with_mil": "distanceTravelledWhileMILisActivated",
    "distance_since_codes_cleared": "distancesinceDTCscleared",
}
FENCE_REFRESH_S = 600
TRIP_CLOSE_S = 30 * 60  # Jio ends a trip after 30 min with the engine off; shorter stops stay inside it
TRIP_AFTER_IGNITION_OFF_S = TRIP_CLOSE_S + 120
TRIPS_CHECKED = 5  # newest first; enough to step past trips that are still open


def ignition_events(elements: list, state: dict) -> tuple[list, dict]:
    """Newest unseen ignition alert -> (one event, state updates). Malformed records are skipped."""
    newest = None
    for a in elements:
        data, ts = alerts.parse_data(a), alerts.ms(a)
        if "ignitionState" not in data or not ts:
            continue
        if newest is None or ts > newest[0]:
            newest = (ts, str(data["ignitionState"]).strip().lower())
    if not newest or newest[0] <= state.get("last_alert_ts", 0):
        return [], {}
    ts, value = newest
    if value not in ON + OFF:
        log.warning("unknown ignitionState %r", value)
        return [], {"last_alert_ts": ts}
    return [("ignition", value in ON, ts)], {"last_alert_ts": ts}


def sensor_values(flat: dict) -> dict:
    """OBD values keep their last reading after ignition off, so these are last known values."""
    out = {}
    for key, field in SENSORS.items():
        value = (flat.get(field) or {}).get("value") if isinstance(flat.get(field), dict) else None
        if value is None:
            continue
        try:
            out[key] = round(float(value), 1)
        except (ValueError, TypeError):
            pass
    if flat.get("vehicle_status"):
        out["vehicle_status"] = flat["vehicle_status"]
    try:
        out["gps_distance"] = round(float(flat["odometer_km"]), 1)
    except (KeyError, ValueError, TypeError):
        pass
    return out


def device_events(dev: dict) -> list:
    """getuser's device record: check engine light even while the dongle sleeps, subscription, firmware."""
    out = {}
    if isinstance(dev.get("milStatus"), bool):
        out["check_engine"] = dev["milStatus"]
    try:
        out["subscription_end"] = datetime.fromtimestamp(int(dev["subEndDate"]) / 1000, timezone.utc).isoformat()
    except (KeyError, ValueError, TypeError, OverflowError, OSError):
        pass
    if dev.get("firmwareVersion"):
        out["firmware"] = dev["firmwareVersion"]
    return [("sensors", out, 0)] if out else []


def status_events(flat: dict) -> list:
    out = []
    values = sensor_values(flat)
    if values:
        out.append(("sensors", values, 0))
    if flat.get("dongle"):
        out.append(("dongle", flat["dongle"], 0))
    try:
        out.append(("battery", round(float(flat["vbat"]["currentVoltage"]), 2), 0))
    except (KeyError, ValueError, TypeError):
        pass
    try:
        ts = int(flat["loc_ts"])
        point = {"lat": float(flat["lat"]), "lon": float(flat["lon"]),
                 "kmph": float(flat.get("speed_kmph") or 0), "heading": flat.get("course")}
        out.append(("status", point, ts))
    except (KeyError, ValueError, TypeError):
        pass
    return out


def trip_events(resp: dict, now: float | None = None) -> list:
    """Newest trip that can no longer grow. A trip that ended under 30 min ago may still continue
    after a stop (a fuel fill-up, say), so it is passed over for the newest one before it."""
    cutoff = (now or time.time()) - TRIP_CLOSE_S
    for trip in reports.trips(resp):
        end = alerts.ms({"t": (trip.get("summary") or {}).get("tripEndTimestamp")}, "t") / 1000
        payload = reports.last_trip(trip)
        if payload and 0 < end <= cutoff:
            return [("sensors", {"last_trip": json.dumps(payload, sort_keys=True)}, 0)]
    return []


def week_events(api, pdid) -> list:
    payload = reports.week(api.report("tripanalysis", "weekly", pdid),
                           api.report("disttravelled", "weekly", pdid),
                           api.report("drivingbehaviour", "weekly", pdid))
    return [("sensors", {"week": json.dumps(payload, sort_keys=True)}, 0)] if payload else []


class Poller:
    def __init__(self, api, pdid, state, traccar):
        self.api, self.state = api, state
        self.fences, self.fences_at = {}, 0
        self.pending = {}  # state updates waiting for commit()
        self.jobs = [  # [next_run, interval_s, fn]
            [0, 60, lambda: status_events(jiomotive.flatten_status(api.vehicle_status(pdid)))],
            [0, 15, lambda: self._alerts(api.alerts(1, 0, 20, pdid).get("elements") or [])],
            [0, 900, lambda: device_events(api.device())],
            [0, 3600, lambda: week_events(api, pdid)],
        ]
        self.trip_job = [0, 900, lambda: trip_events(api.trips_all(7, 0, TRIPS_CHECKED, routes=False, pd=pdid))]
        self.jobs.append(self.trip_job)
        if traccar.enabled:
            self.jobs.append([time.time() + 60, 900, lambda: backfill.run(api, pdid, traccar, state) or []])

    def _alerts(self, elements: list) -> list:
        """Ignition and other alerts apart, so a bad record in one can't block the other."""
        events = []
        for name, parse in (("ignition", lambda: ignition_events(elements, self.state)),
                            ("alerts", lambda: alerts.alert_events(elements, self.state, self.fence_name))):
            try:
                found, updates = parse()
            except jiomotive.AuthError:
                raise
            except Exception as e:  # noqa: BLE001
                log.warning("%s parsing failed: %s: %s", name, type(e).__name__, e)
                continue
            events += found
            self.pending.update(updates)
        if ("ignition", False) in [e[:2] for e in events]:  # fetch the trip once Jio has closed it
            self.trip_job[0] = time.time() + TRIP_AFTER_IGNITION_OFF_S  # earlier checks would find it open
        return events

    def commit(self):
        """Apply the state updates of the last run_due, once its events have been handled."""
        self.state.update(self.pending)
        self.pending = {}

    def fence_name(self, fence_id: str) -> str:
        """Geofence id -> name, refetching the list (at most every 10 min) for an unknown id."""
        if fence_id not in self.fences and time.time() - self.fences_at > FENCE_REFRESH_S:
            self.fences_at = time.time()
            try:
                groups = self.api.geofence().get("data", {}).get("geofencing") or []
                self.fences = {f["geofenceId"]: f.get("geofenceName") for g in groups
                               for f in g.get("geofencingData") or [] if f.get("geofenceId")}
            except (requests.RequestException, jiomotive.AuthError, KeyError, ValueError, TypeError,
                    AttributeError) as e:  # the id stands in for the name; a token failure shows up elsewhere
                log.warning("geofence list failed: %s: %s", type(e).__name__, e)
        return self.fences.get(fence_id) or fence_id

    def run_due(self) -> list:
        """Due jobs -> events. Call commit() after handling them; an AuthError drops the updates."""
        self.pending = {}
        events = []
        for job in self.jobs:
            if time.time() < job[0]:
                continue
            job[0] = time.time() + job[1]
            try:
                events += job[2]()
            except (requests.RequestException, KeyError, IndexError, ValueError, TypeError, AttributeError,
                    OverflowError, OSError) as e:  # one odd Jio response must not stop the bridge
                log.warning("poll failed: %s: %s", type(e).__name__, e)
        return events
