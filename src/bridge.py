#!/usr/bin/env python3
"""
JioMotive -> Traccar bridge.   python src/bridge.py [--dry-run]
.env: TRACCAR_URL=http://host:5055  TRACCAR_DEVICE_ID=<id added in Traccar>
      MQTT_HOST, MQTT_PORT, MQTT_USER, MQTT_PASSWORD, MQTT_TOPIC_PREFIX, MQTT_HA_DISCOVERY (optional)
      Either Traccar or MQTT (or both) must be configured.
"""
import json
import logging
import os
import queue
import signal
import sys
import time

import requests
from dotenv import load_dotenv

import ingest
import jiomotive
from core import Core
from mqtt_out import Publisher
from poller import Poller
from traccar import Traccar

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("bridge")
DATA = jiomotive.ROOT / "data"
STATE_FILE = DATA / "state.json"
HEARTBEAT = DATA / "heartbeat"   # touched while the loop runs; checked by the Docker HEALTHCHECK


def save_state(state):
    DATA.mkdir(exist_ok=True)
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state))
    os.replace(tmp, STATE_FILE)


def beat():
    HEARTBEAT.touch()


def wait_for_login(api, out):
    out.set("login_required", True)
    log.error("LOGIN REQUIRED: run `python src/poc.py login`")
    while not api.reload_if_changed():
        beat()
        time.sleep(30)
    out.set("login_required", False)
    log.info("new session found")


def main():
    load_dotenv()
    dry = "--dry-run" in sys.argv
    url, device_id = os.getenv("TRACCAR_URL"), os.getenv("TRACCAR_DEVICE_ID")
    if url and not device_id:
        sys.exit("TRACCAR_URL is set but TRACCAR_DEVICE_ID is not")
    if not dry and not url and not os.getenv("MQTT_HOST"):
        sys.exit("Nothing to send to: set TRACCAR_URL and/or MQTT_HOST (or use --dry-run)")

    def on_term(*_):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, on_term)
    try:
        DATA.mkdir(exist_ok=True)
        beat()
    except OSError:
        sys.exit(f"{DATA} is not writable by uid {os.getuid()}. "
                 f"On the host, run: sudo chown -R {os.getuid()}:{os.getgid()} <your data folder>")

    api = jiomotive.JioMotive.load()
    out = Publisher(enabled=not dry)
    while True:
        try:
            user, dev = api.username(), api.device()
            break
        except jiomotive.AuthError:
            wait_for_login(api, out)
        except requests.RequestException as e:
            log.warning("startup failed, retrying: %s", e)
            beat()
            time.sleep(30)

    state = json.loads(STATE_FILE.read_text()) if STATE_FILE.exists() else {}
    traccar = Traccar(url, device_id or "dry-run", DATA / "pending.jsonl", dry)

    def trigger(value):
        try:
            api.trigger(dev["pdid"], value)
            log.info("trigger %s", value)
        except (requests.RequestException, jiomotive.AuthError) as e:
            log.warning("trigger %s failed: %s", value, e)

    core = Core(traccar, trigger, state, out)
    events = queue.Queue()
    client = ingest.start(events, user, dev)
    poller = Poller(api, dev["pdid"], state, traccar)
    saved, saved_at = json.dumps(state), 0
    beat_at = 0
    try:
        while True:
            try:
                event = events.get(timeout=1)
                while True:                     # drain what MQTT queued
                    core.handle(event)
                    event = events.get_nowait()
            except queue.Empty:
                pass
            try:
                for event in poller.run_due():
                    core.handle(event)
                poller.commit()
                core.tick()
            except jiomotive.AuthError as e:
                log.error("%s", e)
                wait_for_login(api, out)
            traccar.flush()
            if time.time() - beat_at > 30:
                beat()
                beat_at = time.time()
            if not dry and json.dumps(state) != saved and time.time() - saved_at > 10:
                save_state(state)
                saved, saved_at = json.dumps(state), time.time()
    except KeyboardInterrupt:
        log.info("stopping")
    finally:
        trigger("stop")
        out.close()
        client.loop_stop()
        client.disconnect()
        if not dry:
            save_state(state)
            traccar.save()


if __name__ == "__main__":
    main()
