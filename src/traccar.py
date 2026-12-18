"""OsmAnd forwarder with a retry queue persisted to data/pending.jsonl."""
import collections
import json
import logging
import os
import time

import requests

log = logging.getLogger("traccar")
KNOTS = 0.539957


class Traccar:
    def __init__(self, url, device_id, pending_file, dry_run=False):
        self.url, self.device_id, self.file, self.dry_run = url, device_id, pending_file, dry_run
        self.enabled = bool(url) or dry_run
        self.http = requests.Session()
        self.queue = collections.deque(maxlen=100_000)
        self.retry_at = 0
        self.dirty = False
        self.saved_at = 0
        self.sent, self.reported_at = 0, 0
        if self.enabled and pending_file.exists() and not dry_run:
            for line in pending_file.read_text().splitlines():
                try:
                    self.queue.append(json.loads(line))
                except ValueError:
                    pass

    def send(self, lat, lon, ts_ms, kmph=0.0, heading=None, **extra):
        if not self.enabled:
            return
        p = {"id": self.device_id, "lat": lat, "lon": lon, "timestamp": ts_ms // 1000,
             "speed": round(kmph * KNOTS, 2)}
        if heading not in (None, ""):
            p["bearing"] = heading
        for k, v in extra.items():
            if v is not None:
                p[k] = str(v).lower() if isinstance(v, bool) else v
        self.queue.append(p)

    def flush(self, limit=20):
        if self.queue and time.time() >= self.retry_at:
            for _ in range(min(limit, len(self.queue))):
                if not self._post(self.queue[0]):
                    self.retry_at = time.time() + 30
                    self.dirty = True
                    break
                self.queue.popleft()
                self.sent += 1
        if self.sent and time.time() - self.reported_at > 60:
            log.info("sent %d point(s), %d queued", self.sent, len(self.queue))
            self.sent, self.reported_at = 0, time.time()
        if self.dirty and time.time() - self.saved_at > 10:
            self.save()

    def _post(self, p) -> bool:
        if self.dry_run:
            log.info("dry-run %s", p)
            return True
        try:
            r = self.http.post(self.url, params=p, timeout=3)
            if r.ok:
                return True
            log.warning("HTTP %s (is device id %r added in Traccar?)", r.status_code, self.device_id)
        except requests.RequestException as e:
            log.warning("unreachable: %s", type(e).__name__)
        return False

    def save(self):
        if not self.enabled:
            return
        self.file.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.file.with_suffix(".tmp")
        tmp.write_text("".join(json.dumps(p) + "\n" for p in self.queue))
        os.replace(tmp, self.file)
        self.saved_at = time.time()
        self.dirty = bool(self.queue)
