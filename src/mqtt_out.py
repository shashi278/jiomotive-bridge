"""Generic MQTT publisher: retained topics under <prefix>/, any subscriber can use them.
Optional Home Assistant discovery. Disabled unless MQTT_HOST is set."""
import json
import logging
import os

import paho.mqtt.client as mqtt

log = logging.getLogger("mqtt")
HA_PREFIX = "homeassistant"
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
}


def discovery(prefix: str, key: str):
    component, extra = ENTITIES[key]
    cfg = {"unique_id": f"{prefix}_{key}", "state_topic": f"{prefix}/{key}",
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
        self.client = None
        host = os.getenv("MQTT_HOST")
        if not (enabled and host):
            log.info("MQTT output disabled (set MQTT_HOST to enable)")
            return
        c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"{self.prefix}-bridge")
        if os.getenv("MQTT_USER"):
            c.username_pw_set(os.getenv("MQTT_USER"), os.getenv("MQTT_PASSWORD"))
        c.will_set(f"{self.prefix}/status", "offline", retain=True)
        c.on_connect = self._on_connect
        self.client = c
        c.connect_async(host, int(os.getenv("MQTT_PORT", "1883")))
        c.loop_start()

    def _on_connect(self, client, _u, _f, rc, _p):
        log.info("connect: %s", rc)
        if rc.is_failure:
            return
        if self.ha_discovery:
            for key in ENTITIES:
                client.publish(*discovery(self.prefix, key), retain=True)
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
            self.client.publish(f"{self.prefix}/{key}", str(value), retain=True)

    def close(self):
        if self.client:
            self.client.publish(f"{self.prefix}/status", "offline", retain=True).wait_for_publish(2)
            self.client.loop_stop()
            self.client.disconnect()