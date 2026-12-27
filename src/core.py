"""Car state and rules: what gets forwarded, and when to (re)send the start trigger."""
import logging
import time

import backfill

log = logging.getLogger("core")
PARKED_INTERVAL_MS = 30_000
SILENCE_S = 15
TRIGGER_GAP_S = 30


class Core:
    def __init__(self, traccar, trigger, state: dict, out, clock=time.time):
        self.traccar, self.trigger, self.state, self.out, self.clock = traccar, trigger, state, out, clock
        self.ignition = state.get("ignition")
        self.dongle = None
        self.obd = {}                 # kind -> (value, ts_ms)
        self.last_location = clock()  # last MQTT location, local time
        self.last_trigger = 0
        out.set("ignition", self.ignition)

    def handle(self, event):
        kind, data, ts = event
        if kind == "location":
            self._location(data, ts)
        elif kind in ("VehicleSpeed", "EngineRPM"):
            self.obd[kind] = (data, ts)
        elif kind == "connected":
            self.start_stream()
        elif kind == "ignition":
            if data and self.ignition is not True:
                self.start_stream()
            self.ignition = self.state["ignition"] = data
            self.out.set("ignition", data)
            log.info("ignition %s", "on" if data else "off")
        elif kind == "dongle":
            if data == "Connected" and self.dongle != "Connected":
                self.start_stream()
            if data != self.dongle:
                log.info("dongle %s", data)
            self.dongle = data
            self.out.set("dongle", data)
        elif kind == "battery":
            self.out.set("battery", data)
        elif kind == "sensors":
            for key, value in data.items():
                self.out.set(key, value)
        elif kind == "alert":
            log.info("alert %s %s", data["event_type"], data.get("zone") or data.get("message") or "")
            self.out.event("alert", data)
        elif kind == "alert_missed":  # too old to act on: not sent to the HA event entity
            log.info("missed alert %s from %s", data["event_type"], data.get("time"))
            self.out.event("alert_missed", data)
        elif kind == "status":
            self._forward(data["lat"], data["lon"], ts, data.get("kmph") or 0.0, data.get("heading"))

    def tick(self):
        """Watchdog: restart a stream that went quiet while the car is on."""
        awake = self.ignition is True or (self.ignition is None and self.dongle == "Connected")
        now = self.clock()
        if awake and now - self.last_location > SILENCE_S and now - self.last_trigger > TRIGGER_GAP_S:
            self.start_stream()

    def start_stream(self):
        self.last_trigger = self.clock()
        self.trigger("start")

    def _fresh(self, kind, ts):
        value, at = self.obd.get(kind, (None, 0))
        return value if abs(ts - at) <= 5000 else None

    def _location(self, d, ts):
        self.last_location = self.clock()
        if str(d.get("isLastKnownLocation")).lower() == "true":
            return
        try:
            lat, lon, kmph = float(d["latitude"]), float(d["longitude"]), float(d.get("kmphSpeed") or 0)
        except (KeyError, ValueError, TypeError):
            return
        self._forward(lat, lon, ts, kmph, d.get("heading"),
                      rpm=self._fresh("EngineRPM", ts), obdSpeed=self._fresh("VehicleSpeed", ts))

    def _forward(self, lat, lon, ts, kmph, heading=None, **extra):
        last = self.state.get("last_point_ts", 0)
        if ts <= last:
            return
        if kmph <= 2 and ts - last < PARKED_INTERVAL_MS:
            return
        self.state["last_point_ts"] = ts
        self.traccar.send(lat, lon, ts, kmph, heading, ignition=self.ignition, **extra)
        backfill.mark(self.state.setdefault("covered", []), ts)
