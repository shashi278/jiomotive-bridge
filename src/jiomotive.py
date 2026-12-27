"""
JioMotive cloud client.

Auth (two hosts):
  1. jiotags.jvts.net  — JioThings account login (OTP):
       POST /api/v1/accounts/get-otp/   {"username": msisdn}
       POST /api/v1/accounts/login/     {"username": msisdn, "password": otp, "platform":"mobile"}
         -> response.payload.token (login JWT) + refresh_token + user_id + account_*
  2. jap.jio.com — JioMotive b2c API (OAuth/IDAM):
       POST /oauth/idam  (form) token=<login JWT>, phone, type=jioThing, packageName=com.jio.consumer.jiothings
         -> {access_token, refresh_token, expires_in}
       POST /oauth/token (form) grant_type=refresh_token, refresh_token, client_id=apiOne, client_secret=apiOne
         -> refreshed {access_token, ...}

Data (jap.jio.com, headers: Authorization: Bearer <access_token>, Jio-Motive: true):
  GET /users/identity
  GET /vehiclesystemstatus/devices/{pdId}           -> full GPS + OBD (OBD fills when driving)
  GET /vehiclesystemstatus/location/devices/{pdId}  -> GPS only

No request signing, no body encryption — plain JSON. See docs/api.md.
"""
from __future__ import annotations

import json
import logging
import os
import pathlib
import time

import requests

log = logging.getLogger("jiomotive")

JVTS = "https://jiotags.jvts.net"
JAP = "https://jap.jio.com"
PKG = "com.jio.consumer.jiothings"

ROOT = pathlib.Path(__file__).resolve().parent.parent
SESSION_FILE = ROOT / "data" / "session.json"


class AuthError(Exception):
    pass


class JioMotive:
    def __init__(self, session: dict | None = None):
        self.s = session or {}
        self.http = requests.Session()
        self.http.headers["Accept"] = "application/json"

    # ---- persistence ----
    @classmethod
    def load(cls) -> "JioMotive":
        sess = json.loads(SESSION_FILE.read_text()) if SESSION_FILE.exists() else {}
        return cls(sess)

    def save(self) -> None:
        SESSION_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = SESSION_FILE.with_suffix(".tmp")
        tmp.touch(mode=0o600)
        tmp.write_text(json.dumps(self.s, indent=2))
        os.replace(tmp, SESSION_FILE)   # atomic: never leaves a half-written file

    def reload_if_changed(self) -> bool:
        """Pick up tokens written by another process (e.g. poc.py login)."""
        if not SESSION_FILE.exists():
            return False
        disk = json.loads(SESSION_FILE.read_text())
        if disk.get("oauth_refresh_token") == self.s.get("oauth_refresh_token"):
            return False
        self.s = disk
        return True

    # ---- step 1: JioThings account login (jvts) ----
    def get_otp(self, msisdn: str) -> dict:
        r = self.http.post(f"{JVTS}/api/v1/accounts/get-otp/",
                           json={"username": msisdn}, timeout=20)
        log.info("get-otp -> %s", r.status_code)
        r.raise_for_status()
        return r.json()

    def login(self, msisdn: str, otp: str) -> dict:
        r = self.http.post(f"{JVTS}/api/v1/accounts/login/",
                           json={"username": msisdn, "password": otp, "platform": "mobile"},
                           timeout=20)
        log.info("login -> %s", r.status_code)
        r.raise_for_status()
        payload = r.json().get("response", {}).get("payload", {})
        if not payload.get("token"):
            raise AuthError(f"login returned no token: {r.text[:200]}")
        self.s["msisdn"] = msisdn
        self.s["login_jwt"] = payload["token"]
        self.s["jvts_user_id"] = payload.get("user_id")
        self.s["account_number"] = payload.get("account_number")
        self.s["account_name"] = payload.get("account_name")
        return payload

    # ---- step 2: exchange login JWT for a JioMotive oauth token (idam) ----
    def idam(self) -> dict:
        r = self.http.post(f"{JAP}/oauth/idam",
                           headers={"Jio-Motive": "true",
                                    "Content-Type": "application/x-www-form-urlencoded"},
                           data={"token": self.s["login_jwt"], "phone": self.s["msisdn"],
                                 "type": "jioThing", "packageName": PKG}, timeout=20)
        log.info("oauth/idam -> %s", r.status_code)
        r.raise_for_status()
        self._store_oauth(r.json())
        return r.json()

    def refresh(self) -> dict:
        if not self.s.get("oauth_refresh_token"):
            raise AuthError("no refresh token; run login")
        r = self.http.post(f"{JAP}/oauth/token",
                           headers={"Jio-Motive": "true",
                                    "Content-Type": "application/x-www-form-urlencoded"},
                           data={"grant_type": "refresh_token",
                                 "refresh_token": self.s["oauth_refresh_token"],
                                 "client_id": "apiOne", "client_secret": "apiOne"}, timeout=20)
        log.info("oauth/token(refresh) -> %s", r.status_code)
        if r.status_code in (400, 401, 403):
            if self.reload_if_changed():      # someone else already rotated it
                return self.s
            raise AuthError(f"refresh rejected ({r.status_code}); run login")
        r.raise_for_status()
        self._store_oauth(r.json())
        return r.json()

    def _store_oauth(self, tok: dict) -> None:
        self.s["oauth_access_token"] = tok["access_token"]
        self.s["oauth_refresh_token"] = tok.get("refresh_token", self.s.get("oauth_refresh_token"))
        self.s["access_expiry"] = time.time() + int(tok.get("expires_in", 1700))
        self.save()

    # ---- authed data calls (auto-refresh) ----
    def _ensure_token(self) -> None:
        if not self.s.get("oauth_access_token"):
            raise AuthError("no token — run login first")
        if time.time() >= self.s.get("access_expiry", 0) - 5:
            log.info("access token near expiry; refreshing")
            self.refresh()

    def _get(self, path: str, params: dict | None = None) -> dict:
        self._ensure_token()
        def go():
            return self.http.get(f"{JAP}{path}", params=params, timeout=20, headers={
                "Authorization": f"Bearer {self.s['oauth_access_token']}",
                "Jio-Motive": "true", "Content-Type": "application/json"})
        r = go()
        if r.status_code == 401:
            log.info("401 on %s; refreshing once", path)
            self.refresh()
            r = go()
        r.raise_for_status()
        return r.json()

    def _get_or_none(self, path, params=None):
        """For endpoints where 404 means 'no data' (fuel log, maintenance reminder)."""
        try:
            return self._get(path, params)
        except requests.HTTPError as e:
            if e.response is not None and e.response.status_code == 404:
                return None
            raise

    @staticmethod
    def _range(days: int) -> tuple[int, int]:
        end = int(time.time() * 1000)
        return end - days * 86_400_000, end

    # ---- identity helpers (cached) ----
    def username(self) -> str:
        if "username" not in self.s:
            self.s["username"] = self.identity()["userName"]
            self.save()
        return self.s["username"]

    def device(self) -> dict:
        """First vehicle's first device from getuser (has pdid, imei, mqtt creds)."""
        return self._get(f"/b2c/share/devices/getuser/{self.username()}")["data"]["devices"]["vehicle"][0]["device"][0]

    def pdid(self) -> str:
        return self.device()["pdid"]

    # ---- user-level reads ----
    def user_name(self):        return self._get(f"/users/name/{self.username()}")
    def vehicles_b2c(self):     return self._get(f"/b2c/vehiclesystemstatus/devices/{self.username()}")
    def getalerts(self):        return self._get(f"/b2c/getalerts/{self.username()}")
    def geofence(self):         return self._get(f"/geofence/users/{self.username()}")
    def timefence(self):        return self._get(f"/timefence/users/{self.username()}")
    def maintenance_category(self): return self._get("/b2c/maintenance/category")

    # ---- device-level reads ----
    def ssid(self, pd=None):          return self._get(f"/device/ssid/{pd or self.pdid()}")
    def count(self, pd=None):         return self._get(f"/devices/count/{pd or self.pdid()}/{self.username()}")
    def firmware(self, pd=None):      return self._get(f"/devices/firmware/{pd or self.pdid()}")
    def documents(self, pd=None):     return self._get(f"/documents/users/{self.username()}/devices/{pd or self.pdid()}")
    def eventrecord(self, pd=None):   return self._get(f"/eventrecord/users/{self.username()}/devices/{pd or self.pdid()}")
    def route_details(self, pd=None): return self._get(f"/route/details/users/{self.username()}/devices/{pd or self.pdid()}")
    def primary_user(self, pd=None):  return self._get(f"/b2c/share/device/primaryuser/{pd or self.pdid()}")
    def secondary_users(self, active=True, pd=None):
        return self._get(f"/b2c/share/devices/secondary/{pd or self.pdid()}", {"active": str(active).lower()})

    def alerts(self, days: int = 7, page: int = 0, size: int = 20, pd=None):
        s, e = self._range(int(days))
        return self._get(f"/devices/{pd or self.pdid()}/alerts",
                         {"start": s, "end": e, "page": int(page), "size": int(size)})

    def alerts_all(self, days: int = 7, size: int = 50, pd=None) -> list:
        out, page = [], 0
        while True:
            r = self.alerts(days, page, size, pd)
            out += r.get("elements") or []
            if len(out) >= r["page"]["total"] or not r.get("elements"):
                return out
            page += 1

    def trips_all(self, days: int = 30, page: int = 0, size: int = 20, routes: bool = False, pd=None):
        """POST used as a read. Includes start/end addresses; routes only when routes=True."""
        s, e = self._range(int(days))
        return self._post(f"/tripanalysis/userDevices/{self.username()}",
                          {"pdids": [pd or self.pdid()], "starttime": s, "endtime": e,
                           "page": int(page), "size": int(size), "skiproutedata": not routes})

    def fuel_log(self, days: int = 30, pd=None):
        s, e = self._range(int(days))
        return self._get_or_none(f"/log/fuel/users/{self.username()}/devices/{pd or self.pdid()}",
                                 {"starttime": s, "endtime": e})

    def maintenance_reminder(self, pd=None):
        return self._get_or_none(f"/b2c/maintenancereminder/{pd or self.pdid()}")

    def report(self, kind: str, period: str = "weekly", pd=None):
        """kind: disttravelled | drivingbehaviour | tripanalysis; period: weekly | monthly."""
        s, e = self._range(7 if period == "weekly" else 30)
        return self._get(f"/b2c/insights/{kind}/{period}report/{pd or self.pdid()}",
                         {"startdate": s, "enddate": e})

    # ---- imei-level reads ----
    def diagnosis(self, lat: float, lon: float, imei=None):
        """Ignition/dongle/GPS-in-range check. Note the longitude key is 'longs'."""
        return self._get(f"/devices/diagnosis/{imei or self.device()['imei']}", {"lat": lat, "longs": lon})

    def sim_status(self, imei=None):
        return self._get("/devices/b2c/SIMActivationStatus", {"imei": imei or self.device()["imei"]})

    def master_device(self, imei=None):
        return self._get("/devices/masterdevicelistByRsnIMEI", {"imei": imei or self.device()["imei"]})

    # ---- untested: needs emailId / settingIds values ----
    def trip_summary(self, days: int = 7, email: str = "", pd=None):
        s, e = self._range(int(days))
        return self._get(f"/tripanalysissummary/device/{pd or self.pdid()}",
                         {"starttime": s, "endtime": e, "userId": self.username(), "emailId": email})

    def _post(self, path: str, body) -> dict:
        self._ensure_token()
        def go():
            return self.http.post(f"{JAP}{path}", json=body, timeout=20, headers={
                "Authorization": f"Bearer {self.s['oauth_access_token']}",
                "Jio-Motive": "true", "Content-Type": "application/json"})
        r = go()
        if r.status_code == 401:
            self.refresh()
            r = go()
        r.raise_for_status()
        return r.json()

    def _delete(self, path: str, params: dict | None = None):
        self._ensure_token()
        def go():
            return self.http.delete(f"{JAP}{path}", params=params, timeout=20, headers={
                "Authorization": f"Bearer {self.s['oauth_access_token']}",
                "Jio-Motive": "true", "Content-Type": "application/json"})
        r = go()
        if r.status_code == 401:
            self.refresh()
            r = go()
        r.raise_for_status()
        return r.json() if r.content else {}

    def trigger(self, pdid: str, value: str, types=("Speed", "RPM", "LiveTracking")) -> dict:
        """value: 'start' | 'stop'. The app always sends all three types together."""
        body = [{"type": t, "value": value, "source": "mobile"} for t in types]
        return self._post(f"/triggers/devices/{pdid}", body)

    def identity(self) -> dict:
        return self._get("/users/identity")

    def vehicle_status(self, pdid: str) -> dict:
        """Full GPS + OBD (OBD fields populate when the dongle is in a running car)."""
        return self._get(f"/vehiclesystemstatus/devices/{pdid}")

    def vehicle_location(self, pdid: str) -> dict:
        return self._get(f"/vehiclesystemstatus/location/devices/{pdid}")

    def trips(self, pdid: str, days: int = 7, last: bool = False) -> list:
        """Get trip data for a vehicle."""
        if last:
            query = "getLastTripOnly=true"
        else:
            end = int(time.time() * 1000)
            query = f"starttime={end - days * 86_400_000}&endtime={end}"
        resp = self._get(f"/tripanalysis/device/{pdid}?{query}")
        return [t for el in resp.get("elements") or []
                  for d in el.get("tripAnalysisDetails") or []
                  for t in d.get("tripAnalysis") or []]

    def _fence_body(self, name, ftype, points, radius=0.0, fence_id=None, pd=None):
        b = {"geofenceName": name, "geofenceType": ftype,
             "fenceCoOrdinates": {"radius": float(radius),
                                  "coOrdinates": [{"index": i, "x": x, "y": y} for i, (x, y) in enumerate(points)]},
             "deviceMapping": {"assigned": [{"pdid": pd or self.pdid()}]}}
        if fence_id:
            b["geofenceId"] = fence_id
        return b

    def geofence_create_polygon(self, name, points):
        """points: [(lat, lon), ...] in order, first point not repeated. Returns the created fence."""
        r = self._post(f"/geofence/users/{self.username()}", [self._fence_body(name, "POLYGON", points)])
        return r["data"]["geofencing"][0]["geofencingData"][0]

    def geofence_create_circle(self, name, lat, lon, radius_m):
        """Matches the app's encoding: centre, then N, S, W, E edge points."""
        import math
        dlat = radius_m / 111_200
        dlon = radius_m / (111_200 * math.cos(math.radians(lat)))
        pts = [(lat, lon), (lat + dlat, lon), (lat - dlat, lon), (lat, lon - dlon), (lat, lon + dlon)]
        r = self._post(f"/geofence/users/{self.username()}",
                       [self._fence_body(name, "CIRCLE", pts, radius_m)])
        return r["data"]["geofencing"][0]["geofencingData"][0]

    def geofence_update(self, fence: dict):
        """UNTESTED. Re-POST a full fence dict (as returned by geofence()) with geofenceId set."""
        return self._post(f"/geofence/users/{self.username()}", [fence])

    def geofence_delete(self, fence_id: str):
        return self._delete(f"/geofence/users/{self.username()}/regions/{fence_id}")


def flatten_status(resp: dict) -> dict:
    """Pull the useful bits out of a vehicle_status response into a flat dict."""
    vss = resp.get("data", {}).get("vehicleSystemStatus", {})
    loc = vss.get("location", {}) or {}
    out = {
        "pdid": vss.get("pdid"),
        "lat": loc.get("latitude"), "lon": loc.get("longitude"),
        "speed_kmph": loc.get("kmphSpeed"), "course": loc.get("vehicleCourse"),
        "loc_ts": loc.get("sts"),
        "dongle": (vss.get("dongleConnectionStatus") or {}).get("dongleState"),
        "vehicle_status": resp.get("data", {}).get("vehicleStatus"),
        "odometer_km": vss.get("gpsOdometerKm"),
    }
    # OBD fields present only when driving
    for k in ("engineRPM", "engineCollantTemperature", "engineOilTemperature",
              "fuelLevel", "intakeAirTemperature", "milStatus", "vin", "ignitionStatus", "speed",
              "absoluteThrottlePosition", "engineFuelRate", "vbat", "controlModuleVoltage",
              "calculatedEngineLoadValue", "distanceTravelledWhileMILisActivated",
              "distancesinceDTCscleared", "odometer"):
        if k in vss and vss[k] is not None:
            out[k] = vss[k]
    return out
