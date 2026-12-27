"""Jio alerts (other than ignition) turned into events for MQTT and Home Assistant."""
import json
from datetime import datetime, timezone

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


def describe(alert: dict, fence_name) -> list:
    """One alert -> event payloads (a geofence alert gives one per fence that changed)."""
    kind, data, ts = alert.get("type") or "", _data(alert), int(alert.get("eventTimestamp") or 0)
    base = {"alert_type": kind, "message": alert.get("name"),
            "time": datetime.fromtimestamp(ts / 1000, timezone.utc).isoformat() if ts else None}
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


def alert_events(alerts: list, state: dict, fence_name) -> list:
    """New alerts since the last call -> ("alert", payload, ts) events. The first call only
    records what is already there, so a restart doesn't replay old alerts."""
    seen = state.get("seen_alerts")
    if seen is None:
        state["seen_alerts"] = [a["alertId"] for a in alerts if a.get("alertId")][-SEEN_MAX:]
        return []
    out = []
    for a in sorted(alerts, key=lambda a: int(a.get("eventTimestamp") or 0)):
        aid = a.get("alertId")
        if not aid or aid in seen:
            continue
        seen.append(aid)
        if a.get("type") in SKIP:
            continue
        ts = int(a.get("eventTimestamp") or 0)
        out += [("alert", e, ts) for e in describe(a, fence_name)]
    state["seen_alerts"] = seen[-SEEN_MAX:]
    return out
