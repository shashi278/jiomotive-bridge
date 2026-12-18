"""Fill gaps in the live track from Jio's trip routes.

`covered` is a list of [start_ms, end_ms] spans already sent to Traccar. A route
point is sent only if it is more than TOLERANCE from every span.
"""
import logging
import time

log = logging.getLogger("backfill")
TOLERANCE_MS = 20_000
JOIN_MS = 40_000            # parked points are 30 s apart
KEEP_MS = 4 * 86_400_000
DAYS, SIZE = 3, 20


def mark(spans: list, ts: int):
    for s in reversed(spans):
        if s[0] - JOIN_MS <= ts <= s[1] + JOIN_MS:
            s[0], s[1] = min(s[0], ts), max(s[1], ts)
            return
    spans.append([ts, ts])
    spans.sort()


def is_covered(spans: list, ts: int) -> bool:
    return any(a - TOLERANCE_MS <= ts <= b + TOLERANCE_MS for a, b in spans)


def fetch_points(api, pdid) -> list:
    points, page = [], 0
    while True:
        r = api.trips_all(DAYS, page, SIZE, True, pdid)
        elements = r.get("elements") or []
        for e in elements:
            for d in e.get("tripAnalysisDetails") or []:
                for t in d.get("tripAnalysis") or []:
                    if (t.get("summary") or {}).get("totalGPSDistanceMetres"):
                        points += t.get("latLongs") or []
        page += 1
        if not elements or page * SIZE >= (r.get("page") or {}).get("total", 0):
            return points


def run(api, pdid, traccar, state: dict):
    # never re-send history from before coverage tracking started
    since = state.setdefault("covered_since", int(time.time() * 1000))
    spans = state.setdefault("covered", [])
    spans[:] = [s for s in spans if s[1] > time.time() * 1000 - KEEP_MS]
    missing = [p for p in fetch_points(api, pdid)
               if p.get("ts", 0) > since and not is_covered(spans, p["ts"])]
    for p in sorted(missing, key=lambda p: p["ts"]):
        traccar.send(p["latitude"], p["longitude"], p["ts"], p.get("kmphSpeed") or 0.0,
                     p.get("heading"), obdSpeed=p.get("obdSpeed"), source="backfill")
        mark(spans, p["ts"])
    if missing:
        log.info("queued %d missing point(s)", len(missing))
