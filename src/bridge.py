#!/usr/bin/env python3
"""
JioMotive -> Traccar bridge.   python src/bridge.py [--dry-run]
.env: TRACCAR_URL=http://host:5055  TRACCAR_DEVICE_ID=<id added in Traccar>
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
from poller import Poller
from traccar import Traccar

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("bridge")
DATA = jiomotive.ROOT / "data"
STATE_FILE = DATA / "state.json"


def save_state(state):
    DATA.mkdir(exist_ok=True)
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state))
    os.replace(tmp, STATE_FILE)


def wait_for_login(api):
    log.error("LOGIN REQUIRED: run `python src/poc.py login`")
    while not api.reload_if_changed():
        time.sleep(30)
    log.info("new session found")


def main():
    load_dotenv()
    dry = "--dry-run" in sys.argv
    url, device_id = os.getenv("TRACCAR_URL"), os.getenv("TRACCAR_DEVICE_ID")
    if not dry and not (url and device_id):
        sys.exit("Set TRACCAR_URL and TRACCAR_DEVICE_ID in .env (or use --dry-run)")

    def on_term(*_):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, on_term)
    DATA.mkdir(exist_ok=True)

    api = jiomotive.JioMotive.load()
    while True:
        try:
            user, dev = api.username(), api.device()
            break
        except jiomotive.AuthError:
            wait_for_login(api)
        except requests.RequestException as e:
            log.warning("startup failed, retrying: %s", e)
            time.sleep(30)

    state = json.loads(STATE_FILE.read_text()) if STATE_FILE.exists() else {}
    traccar = Traccar(url, device_id or "dry-run", DATA / "pending.jsonl", dry)

    def trigger(value):
        try:
            api.trigger(dev["pdid"], value)
            log.info("trigger %s", value)
        except (requests.RequestException, jiomotive.AuthError) as e:
            log.warning("trigger %s failed: %s", value, e)

    core = Core(traccar, trigger, state)
    events = queue.Queue()
    client = ingest.start(events, user, dev)
    poller = Poller(api, dev["pdid"], state)
    saved, saved_at = dict(state), 0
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
                core.tick()
            except jiomotive.AuthError as e:
                log.error("%s", e)
                wait_for_login(api)
            traccar.flush()
            if not dry and state != saved and time.time() - saved_at > 10:
                save_state(state)
                saved, saved_at = dict(state), time.time()
    except KeyboardInterrupt:
        log.info("stopping")
    finally:
        trigger("stop")
        client.loop_stop()
        client.disconnect()
        if not dry:
            save_state(state)
            traccar.save()


if __name__ == "__main__":
    main()
