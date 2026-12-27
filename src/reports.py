"""Jio trip summaries and 7-day insight reports turned into JSON payloads for MQTT."""
from datetime import datetime, timezone

BEHAVIOUR = {  # Jio driverBehaviorSummary / drivingBehaviour field -> payload key
    "noOfRapidAcceleration": "rapid_acceleration",
    "noOfRapidDeceleration": "rapid_deceleration",
    "noOfHarshBreak": "harsh_braking",
    "noOfOverSpeed": "overspeeding",
    "noOfSharpTurn": "sharp_turns",
}


def _iso(ms):
    try:
        return datetime.fromtimestamp(int(ms) / 1000, timezone.utc).isoformat() if ms else None
    except (OverflowError, OSError, ValueError, TypeError):
        return None


def _num(value, digits=1):
    try:
        return round(float(value), digits)
    except (ValueError, TypeError):
        return None


def _behaviour(d: dict) -> dict:
    out = {key: d.get(field) if isinstance(d.get(field), (int, float)) else None for field, key in BEHAVIOUR.items()}
    out["rating"] = _num(d.get("rating"))
    return out



def trips(resp: dict) -> list:
    """Trips of a trips_all response, newest first as Jio returns them."""
    return [trip for element in resp.get("elements") or []
            for details in element.get("tripAnalysisDetails") or []
            for trip in details.get("tripAnalysis") or [] if isinstance(trip, dict)]


def last_trip(trip: dict) -> dict | None:
    """Trip summary -> last_trip payload. Addresses are the short form Jio gives (locality, pin code)."""
    s = trip.get("summary") or {}
    start, end = s.get("tripStartTimestamp"), s.get("tripEndTimestamp")
    metres = _num(s.get("totalGPSDistanceMetres"))
    distance = round(metres / 1000, 1) if metres is not None else None
    if not (trip.get("id") and end and distance is not None):
        return None
    try:
        duration = round((int(end) - int(start)) / 60000)
    except (ValueError, TypeError):
        duration = _num(s.get("totalRunningTimeMins"), 0)
    behaviour = (s.get("driverBehaviorSummary") or [{}])[0]
    out = {
        "id": trip["id"],
        "distance_km": distance,
        "duration_min": duration,
        "start": _iso(start),
        "end": _iso(end),
        "avg_speed_kmh": _num(s.get("avgGPSSpeed")),
        "max_speed_kmh": _num(s.get("maxGPSSpeed")),
        "from": s.get("shortStartAddress"),
        "to": s.get("shortEndAddress"),
        **_behaviour(behaviour if isinstance(behaviour, dict) else {}),
    }
    return out  # every key present, null when unknown, so Home Assistant templates never miss one


def week(trips: dict, distance: dict, behaviour: dict) -> dict | None:
    """The three weekly insight reports (a rolling 7 days) -> week payload."""
    d = distance.get("distanceTravelled") or {}
    out = {
        "distance_km": _num(trips.get("distanceTravelled_Km", d.get("distanceTravelled_Km"))),
        "trips": trips.get("totalTrips") if isinstance(trips.get("totalTrips"), int) else None,
        "avg_speed_kmh": _num(trips.get("averageTripSpeed_Kmph", d.get("averageTripSpeed_Kmph"))),
        "driving_min": _num(d.get("drivingTime_Min"), 0),
        "idle_min": _num(d.get("idleTime_Min"), 0),
        "halt_min": _num(d.get("haltTime_Min"), 0),
        **_behaviour(behaviour.get("drivingBehaviour") or {}),
    }
    return out if out["distance_km"] is not None else None
