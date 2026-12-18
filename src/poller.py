"""Slow REST reads, turned into the same events MQTT produces."""
import json
import logging
import time

import requests

import backfill
import jiomotive

log = logging.getLogger("poller")
ON, OFF = ("on", "true", "1"), ("off", "false", "0")


def ignition_events(alerts: list, state: dict) -> list:
    """Newest unseen ignition alert -> one event. Field format is assumed; unknowns are logged."""
    newest = None
    for a in alerts:
        data = a.get("data") or {}
        if isinstance(data, str):
            try:
                data = json.loads(data)
            except ValueError:
                continue
        ts = a.get("eventTimestamp")
        if "ignitionState" not in data or not ts:
            continue
        if newest is None or int(ts) > newest[0]:
            newest = (int(ts), str(data["ignitionState"]).strip().lower())
    if not newest or newest[0] <= state.get("last_alert_ts", 0):
        return []
    ts, value = newest
    if value not in ON + OFF:
        log.warning("unknown ignitionState %r", value)
        return []
    state["last_alert_ts"] = ts
    return [("ignition", value in ON, ts)]


def status_events(flat: dict) -> list:
    out = []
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


class Poller:
    def __init__(self, api, pdid, state, traccar):
        self.state = state
        self.jobs = [  # [next_run, interval_s, fn]
            [0, 60, lambda: status_events(jiomotive.flatten_status(api.vehicle_status(pdid)))],
            [0, 15, lambda: ignition_events(api.alerts(1, 0, 20, pdid).get("elements") or [], state)],
        ]
        if traccar.enabled:
            self.jobs.append([time.time() + 60, 900, lambda: backfill.run(api, pdid, traccar, state) or []])

    def run_due(self) -> list:
        events = []
        for job in self.jobs:
            if time.time() < job[0]:
                continue
            job[0] = time.time() + job[1]
            try:
                events += job[2]()
            except (requests.RequestException, KeyError, ValueError, TypeError) as e:
                log.warning("poll failed: %s", e)
        return events
