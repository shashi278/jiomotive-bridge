#!/usr/bin/env python3
"""Live MQTT telemetry: python src/mqtt_live.py (needs paho-mqtt>=2)."""
import time

import paho.mqtt.client as mqtt
from dotenv import load_dotenv
import json, sys

import jiomotive

HOST, PORT = "jap.vts.jio.com", 1883
TOPICS = ("location", "VehicleSpeed", "EngineRPM")
LOG = open("mqtt_raw.jsonl", "a")



def main():
    load_dotenv()
    api = jiomotive.JioMotive.load()
    user = api.identity()["userName"]
    resp = api._get(f"/b2c/share/devices/getuser/{user}")
    dev = resp["data"]["devices"]["vehicle"][0]["device"][0]
    pdid = dev["pdid"]

    def on_connect(client, _u, _f, rc, _p):
        print("connect:", rc, flush=True)
        base = f"Prd/IN/clientsubscription/{pdid}"
        # client.subscribe(f"{base}/#")                      # wildcard: discover extra topics
        for t in TOPICS:
            client.subscribe(f"{base}/{t}")                # fallback if broker denies '#'

    def on_subscribe(_c, _u, mid, reason_codes, _p):
        print("suback:", mid, [str(r) for r in reason_codes], flush=True)

    def on_message(_c, _u, msg):
        p = msg.payload.decode(errors="replace")
        print(time.strftime("%H:%M:%S"), msg.topic.rsplit("/", 1)[-1], p, flush=True)
        LOG.write(json.dumps({"t": time.time(), "topic": msg.topic, "payload": p}) + "\n"); LOG.flush()

    # Client ID must start with the userName; the app uses <userName>_<suffix>.
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2,
                         client_id=f"{user.lower()}_{pdid}")
    client.username_pw_set(dev["clientmqttuser"], dev["clientmqttpass"])
    client.on_connect = on_connect
    client.on_message = on_message
    client.on_subscribe = on_subscribe
    if "--trigger" in sys.argv:
        api.trigger(pdid, "start")
    try:
        client.connect(HOST, PORT, keepalive=30)
        client.loop_forever()
    except KeyboardInterrupt:
        if "--trigger" in sys.argv:
            api.trigger(pdid, "stop")


if __name__ == "__main__":
    main()