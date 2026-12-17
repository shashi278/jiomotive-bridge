#!/usr/bin/env python3
"""Second-pass GETs that need query params. python src/sweep2.py"""
import pathlib, re, time
import jiomotive

def main():
    api = jiomotive.JioMotive.load()
    ident = api.identity()
    user = ident["userName"]
    dev = api._get(f"/b2c/share/devices/getuser/{user}")["data"]["devices"]["vehicle"][0]["device"][0]
    pd, imei = dev["pdid"], dev["imei"]
    loc = (api.vehicle_location(pd).get("data", {}).get("vehicleSystemStatus", {}) or {}).get("location", {})
    lat, lon = loc.get("latitude"), loc.get("longitude")

    now, day = int(time.time() * 1000), 86_400_000
    wk = {"startdate": now - 7 * day, "enddate": now}
    mo = {"startdate": now - 30 * day, "enddate": now}
    mo_t = {"starttime": now - 30 * day, "endtime": now}
    wk_t = {"starttime": now - 7 * day, "endtime": now}

    calls = [
        (f"/b2c/insights/disttravelled/weeklyreport/{pd}", wk),
        (f"/b2c/insights/disttravelled/monthlyreport/{pd}", mo),
        (f"/b2c/insights/drivingbehaviour/weeklyreport/{pd}", wk),
        (f"/b2c/insights/drivingbehaviour/monthlyreport/{pd}", mo),
        (f"/b2c/insights/tripanalysis/weeklyreport/{pd}", wk),
        (f"/b2c/insights/tripanalysis/monthlyreport/{pd}", mo_t),
        (f"/tripanalysissummary/device/{pd}", {**wk_t, "userId": user}),
        (f"/log/fuel/users/{user}/devices/{pd}", mo_t),
        (f"/devices/{pd}/alerts", {"start": str(now - 7 * day), "end": str(now)}),   # 'end' is a guess
        (f"/devices/diagnosis/{imei}", {"lat": lat, "lon": lon}),                    # 'lon' is a guess
        (f"/b2c/share/devices/secondary/{pd}", {"active": "true"}),
        (f"/b2c/share/devices/secondary/{pd}", {"active": "false"}),
        ("/devices/masterdevicelistByRsnIMEI", {"imei": imei}),
        ("/devices/b2c/SIMActivationStatus", {"imei": imei}),
    ]
    out = jiomotive.ROOT / "data" / "sweep2"; out.mkdir(parents=True, exist_ok=True)
    for i, (path, params) in enumerate(calls):
        api._ensure_token()
        r = api.http.get(f"{jiomotive.JAP}{path}", params=params, timeout=20, headers={
            "Authorization": f"Bearer {api.s['oauth_access_token']}",
            "Jio-Motive": "true", "Content-Type": "application/json"})
        name = f"{i:02d}_" + re.sub(r"\W+", "_", path.replace(pd, "PD").replace(imei, "IMEI").replace(user, "U")).strip("_")
        (out / (name + ".json")).write_text(r.text)
        generic = re.sub(pd, "{pdId}", path).replace(imei, "{imei}").replace(user, "{userId}")
        print(r.status_code, generic, list(params), len(r.content),
              "" if r.ok else r.text[:90].replace("\n", " "))
        time.sleep(0.3)

main()