"""Jio MQTT -> queue. Callbacks only parse and enqueue; no HTTP here."""
import json
import logging

import paho.mqtt.client as mqtt

log = logging.getLogger("ingest")
HOST, PORT = "jap.vts.jio.com", 1883
TOPICS = ("location", "VehicleSpeed", "EngineRPM")


def parse(topic: str, payload: bytes):
    """-> (kind, data, timestamp_ms) or None."""
    try:
        msg = json.loads(payload)
        kind = topic.rsplit("/", 1)[-1]
        data, ts = msg["Data"], int(msg["Timestamp"])
        if kind == "location":
            return "location", data, ts
        if kind in ("VehicleSpeed", "EngineRPM"):
            return kind, float(data["value"]), ts
    except (ValueError, KeyError, TypeError):
        log.warning("bad message on %s: %r", topic, payload[:200])
    return None


def start(queue, username: str, dev: dict) -> mqtt.Client:
    base = f"Prd/IN/clientsubscription/{dev['pdid']}"

    def on_connect(client, _u, _f, rc, _p):
        log.info("connect: %s", rc)
        if rc.is_failure:
            return
        for t in TOPICS:
            client.subscribe(f"{base}/{t}")
        queue.put(("connected", None, 0))

    def on_message(_c, _u, m):
        event = parse(m.topic, m.payload)
        if event:
            queue.put(event)

    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2,
                         client_id=f"{username.lower()}_{dev['pdid']}")
    client.username_pw_set(dev["clientmqttuser"], dev["clientmqttpass"])
    client.on_connect = on_connect
    client.on_message = on_message
    client.connect_async(HOST, PORT, keepalive=30)
    client.loop_start()
    return client
