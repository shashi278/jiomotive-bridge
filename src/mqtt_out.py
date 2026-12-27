"""Generic MQTT publisher: retained topics under <prefix>/, any subscriber can use them.
Optional Home Assistant discovery. Disabled unless MQTT_HOST is set."""
import json
import logging
import os

import paho.mqtt.client as mqtt

import alerts

log = logging.getLogger("mqtt")
HA_PREFIX = "homeassistant"
EVENT_QUEUE = 500
TEMP = {"device_class": "temperature", "unit_of_measurement": "°C", "state_class": "measurement"}
PERCENT = {"unit_of_measurement": "%", "state_class": "measurement", "entity_category": "diagnostic"}
DISTANCE = {"device_class": "distance", "unit_of_measurement": "km", "entity_category": "diagnostic"}
ENTITIES = {  # key: (component, discovery config)
    "status": ("binary_sensor", {"name": "Bridge", "device_class": "connectivity",
                                 "payload_on": "online", "payload_off": "offline"}),
    "login_required": ("binary_sensor", {"name": "Login required", "device_class": "problem",
                                         "payload_on": "true", "payload_off": "false"}),
    "ignition": ("binary_sensor", {"name": "Ignition", "device_class": "running",
                                   "payload_on": "true", "payload_off": "false"}),
    "dongle": ("sensor", {"name": "Dongle state"}),
    "battery": ("sensor", {"name": "Car battery", "device_class": "voltage",
                           "unit_of_measurement": "V", "state_class": "measurement"}),
    "alert": ("event", {"name": "Alert", "event_types": alerts.EVENT_TYPES}),
    # From the status poll, announced only once the car reports them:
    "vehicle_status": ("sensor", {"name": "Vehicle status"}),
    "check_engine": ("binary_sensor", {"name": "Check engine light", "device_class": "problem",
                                       "payload_on": "true", "payload_off": "false"}),
    "coolant_temp": ("sensor", {"name": "Coolant temperature", **TEMP}),
    "intake_temp": ("sensor", {"name": "Intake air temperature", **TEMP, "entity_category": "diagnostic"}),
    "engine_load": ("sensor", {"name": "Engine load", **PERCENT}),
    "throttle": ("sensor", {"name": "Throttle position", **PERCENT}),
    "fuel_level": ("sensor", {"name": "Fuel level", "unit_of_measurement": "%", "state_class": "measurement"}),
    "ecu_voltage": ("sensor", {"name": "Control module voltage", "device_class": "voltage",
                               "unit_of_measurement": "V", "state_class": "measurement",
                               "entity_category": "diagnostic"}),
    "odometer": ("sensor", {"name": "Odometer", "device_class": "distance", "unit_of_measurement": "km",
                            "state_class": "total_increasing"}),
    "distance_with_mil": ("sensor", {"name": "Distance with check engine light on", **DISTANCE}),
    "distance_since_codes_cleared": ("sensor", {"name": "Distance since fault codes cleared", **DISTANCE}),
    "gps_distance": ("sensor", {"name": "Distance tracked", "device_class": "distance", "unit_of_measurement": "km",
                                "state_class": "total_increasing"}),
    # From the device record (getuser), every 15 min:
    "subscription_end": ("sensor", {"name": "Subscription end", "device_class": "timestamp",
                                    "entity_category": "diagnostic"}),
    "firmware": ("sensor", {"name": "Dongle firmware", "entity_category": "diagnostic"}),
    # JSON topics: the newest trip Jio knows about, and the 7-day reports
    "last_trip": ("sensor", {"name": "Last trip", "device_class": "distance", "unit_of_measurement": "km",
                             "value_template": "{{ value_json.distance_km | default(None) }}", "attributes": True}),
    "last_trip_end": ("sensor", {"name": "Last trip end", "device_class": "timestamp", "topic": "last_trip",
                                 "value_template": "{{ value_json.end | default(None) }}"}),
    "week_distance": ("sensor", {"name": "Distance last 7 days", "device_class": "distance",
                                 "unit_of_measurement": "km", "state_class": "measurement", "topic": "week",
                                 "value_template": "{{ value_json.distance_km | default(None) }}", "attributes": True}),
    "week_trips": ("sensor", {"name": "Trips last 7 days", "state_class": "measurement", "topic": "week",
                              "value_template": "{{ value_json.trips | default(None) }}"}),
    "week_rating": ("sensor", {"name": "Driving rating last 7 days", "state_class": "measurement",
                               "topic": "week", "value_template": "{{ value_json.rating | default(None) }}"}),
}
ALWAYS = ("status", "login_required", "ignition", "dongle", "battery", "alert")


def topic_of(key: str) -> str:
    """Several entities can read one JSON topic ("topic" in their config, with a value_template)."""
    return ENTITIES[key][1].get("topic", key)


def discovery(prefix: str, key: str):
    component, extra = ENTITIES[key]
    extra = dict(extra)
    state_topic = f"{prefix}/{extra.pop('topic', key)}"
    if extra.pop("attributes", False):
        extra["json_attributes_topic"] = state_topic
    cfg = {"unique_id": f"{prefix}_{key}", "state_topic": state_topic,
           "device": {"identifiers": [prefix], "name": "JioMotive Bridge"}, **extra}
    if key != "status":  # the bridge's own status must read "off", not "unavailable"
        cfg.update(availability_topic=f"{prefix}/status",
                   payload_available="online", payload_not_available="offline")
    return f"{HA_PREFIX}/{component}/{prefix}/{key}/config", json.dumps(cfg)


class Publisher:
    def __init__(self, enabled=True):
        self.prefix = os.getenv("MQTT_TOPIC_PREFIX", "jiomotive").strip("/")
        self.ha_discovery = os.getenv("MQTT_HA_DISCOVERY", "").lower() in ("1", "true", "yes")
        self.values = {"login_required": "false"}
        self.announced = set()
        self.client = None
        host = os.getenv("MQTT_HOST")
        if not (enabled and host):
            log.info("MQTT output disabled (set MQTT_HOST to enable)")
            return
        c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"{self.prefix}-bridge")
        if os.getenv("MQTT_USER"):
            c.username_pw_set(os.getenv("MQTT_USER"), os.getenv("MQTT_PASSWORD"))
        c.max_queued_messages_set(EVENT_QUEUE)  # events published while the broker is down wait here
        c.will_set(f"{self.prefix}/status", "offline", retain=True)
        c.on_connect = self._on_connect
        self.client = c
        c.connect_async(host, int(os.getenv("MQTT_PORT", "1883")))
        c.loop_start()

    def _on_connect(self, client, _u, _f, rc, _p):
        log.info("connect: %s", rc)
        if rc.is_failure:
            return
        self.announced = set()
        for topic in ALWAYS + tuple(self.values):
            self._announce(topic, connected=True)
        client.publish(f"{self.prefix}/status", "online", retain=True)
        for key, value in list(self.values.items()):
            client.publish(f"{self.prefix}/{key}", value, retain=True)

    def set(self, key, value):
        if isinstance(value, bool):
            value = "true" if value else "false"
        if value is None or self.values.get(key) == str(value):
            return
        self.values[key] = str(value)
        if self.client:
            self._announce(key)
            self.client.publish(f"{self.prefix}/{key}", str(value), retain=True)

    def event(self, key, payload: dict):
        """Not retained: an event happens once. QoS 1, so paho keeps it until the broker confirms,
        including while disconnected (state topics need no queue: they are republished on connect)."""
        if self.client:
            info = self.client.publish(f"{self.prefix}/{key}", json.dumps(payload), qos=1)
            if info.rc == mqtt.MQTT_ERR_QUEUE_SIZE:
                log.warning("event queue full, dropped %s", payload.get("event_type"))

    def _announce(self, topic, connected=False):
        """Discovery for every entity that reads this topic, once per connection."""
        if not self.ha_discovery or not (connected or self.client.is_connected()):
            return
        for key in ENTITIES:
            if topic_of(key) == topic and key not in self.announced:
                self.announced.add(key)
                self.client.publish(*discovery(self.prefix, key), retain=True)

    def close(self):
        if self.client:
            self.client.publish(f"{self.prefix}/status", "offline", retain=True).wait_for_publish(2)
            self.client.loop_stop()
            self.client.disconnect()