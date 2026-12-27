"""Jio alerts (other than ignition) turned into events for MQTT and Home Assistant."""
import json
import logging
import time
from datetime import datetime, timezone

log = logging.getLogger("alerts")

# Jio alert type -> event_type. Names from GET /b2c/getalerts/<userName>.
EVENTS = {
    "TowAlert": "tow",
    "Idle": "idle",
    "HARSH_BRAKING": "harsh_braking",
    "RAPID_ACCELERATION": "rapid_acceleration",
    "ACCIDENT_DETECTION": "accident",
    "LOW_BATTERY": "low_battery",
    "POWER_DISCONNECT": "power_disconnect",
    "DONGLE_LOOSE_ALERT": "dongle_loose",
    "DEVICE_TAMPER": "device_tamper",
    "DEVICE_TAMPER_CORRECTION": "device_tamper_correction",
    "DEVICE_LOW_BATTERY": "device_low_battery",
    "SIM_CHANGED_STATUS": "sim_changed",
    "TIMEFENCE_BREACH_ALERT": "timefence_breach",
    "MAINTENANCE_REMINDER": "maintenance_reminder",
    "DocumentExpiry": "document_expiry",
    "DocumentExpired": "document_expired",
    "TRIP_DRIVING_SCORE": "trip_driving_score",
}
# Fault alerts (the "faults" list of getalerts), all reported as engine_fault.
FAULTS = {"EmissionSystemIssues", "FuelandAirMeteringIssues", "SensorCircuitIssues",
          "VehicleSpeedSensorIssues", "FuelSystemIssues", "IgnitionSystemIssues", "TransmissionIssues",
          "Turbocharger_SuperchargerIssues", "EnginePerformanceIssues", "OtherIssues", "DTC"}
EVENT_TYPES = sorted(set(EVENTS.values()) | {"geofence_enter", "geofence_exit", "dongle_removed",
                                              "dongle_connected", "overspeeding", "overspeeding_end",
                                              "engine_fault", "other"})
SKIP = {"IGNITION_ALERT"}  # has its own sensor
EXTRA = ("dtc", "description", "currentVoltage", "info", "action")
SEEN_MAX = 200


def _data(alert) -> dict:
    data = alert.get("data") or {}
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except ValueError:
            return {}
    return data if isinstance(data, dict) else {}


def _ms(alert, field="eventTimestamp") -> int:
    try:
        return int(alert.get(field) or 0)
    except (ValueError, TypeError):
        return 0


def _iso(ms: int):
    try:
        return datetime.fromtimestamp(ms / 1000, timezone.utc).isoformat() if ms else None
    except (OverflowError, OSError, ValueError):
        return None


def describe(alert: dict, fence_name) -> list:
    """One alert -> event payloads (a geofence alert gives one per fence that changed)."""
    kind, data = alert.get("type") or "", _data(alert)
    base = {"alert_type": kind, "message": alert.get("name"), "time": _iso(_ms(alert))}
    try:
        base.update(latitude=float(data["latitude"]), longitude=float(data["longitude"]))
    except (KeyError, ValueError, TypeError):
        pass
    base.update({k: data[k] for k in EXTRA if data.get(k) not in (None, "", [], {})})
    if kind == "GeoFenceBreach":
        value = data.get("value") if isinstance(data.get("value"), dict) else {}
        inside = set(value.get("in") or [])
        return [{"event_type": "geofence_enter" if f in inside else "geofence_exit",
                 "zone": fence_name(f), "zone_id": f, **base} for f in value.get("changes") or []]
    if kind == "DONGLE_REMOVAL":  # data.value "false" reads "Dongle has been connected"
        removed = str(data.get("value")).strip().lower() == "true"
        return [{"event_type": "dongle_removed" if removed else "dongle_connected", **base}]
    if kind == "OVERSPEEDING":  # pairs: "true" when it starts, "false" when back to normal speed
        over = str(data.get("overspeeding")).strip().lower() != "false"
        try:
            base["speed"] = round(float(data["value"]), 1)
        except (KeyError, ValueError, TypeError):
            pass
        return [{"event_type": "overspeeding" if over else "overspeeding_end", **base}]
    event_type = "engine_fault" if kind in FAULTS else EVENTS.get(kind, "other")
    return [{"event_type": event_type, **base}]


def alert_events(alerts: list, state: dict, fence_name, now_ms: int | None = None) -> list:
    """New alerts since the last call -> ("alert", payload, ts) events.

    The first call records a start time, and alerts Jio received before it are never sent, so a
    restart (or an empty first poll) doesn't replay old ones. An alert is marked as handled only
    once its events are built."""
    since = state.setdefault("alerts_since", now_ms or int(time.time() * 1000))
    seen = state.setdefault("seen_alerts", [])
    out, done = [], []
    for a in sorted(alerts, key=_ms):
        aid = a.get("alertId")
        if not aid or aid in seen or aid in done:
            continue
        if a.get("type") not in SKIP and (_ms(a, "created") or _ms(a)) >= since:
            try:
                events = describe(a, fence_name)
            except Exception:  # noqa: BLE001 - a malformed alert won't parse any better next time
                log.exception("skipping alert %s of type %s", aid, a.get("type"))
                events = []
            out += [("alert", e, _ms(a)) for e in events]
        done.append(aid)
    if done:
        state["seen_alerts"] = (seen + done)[-SEEN_MAX:]
    return out
