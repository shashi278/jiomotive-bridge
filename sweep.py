#!/usr/bin/env python3
"""Read-only sweep of GET endpoints listed in v5c.java. Dry run unless --go.
   python src/sweep.py decompiled/jadx_out/sources/com/jio/push/v5c.java [--go]"""
import pathlib, re, sys, time
import jiomotive

SKIP = re.compile(r"set(?!tings)|update|delete|remove|reset|clear|logout|immobil|config|remote|trigger|"
                  r"command|unlink|revoke|cancel|activate|upload|sos|add|register|create|pair|b2c/devices/\{imei\}", re.I)

def main():
    src, go = sys.argv[1], "--go" in sys.argv
    api = jiomotive.JioMotive.load()
    user = api.identity()["userName"]
    dev = api._get(f"/b2c/share/devices/getuser/{user}")["data"]["devices"]["vehicle"][0]["device"][0]
    fill = {"pdid": dev["pdid"], "userid": user, "imei": dev["imei"]}
    out = jiomotive.ROOT / "data" / "sweep"; out.mkdir(parents=True, exist_ok=True)
    for p in sorted(set(re.findall(r'@ay8\("([^"]+)"', pathlib.Path(src).read_text()))):
        if not p.startswith("/"):
            print("OFFHOST", p); continue
        if SKIP.search(p):
            print("SKIP ", p); continue
        need = [k for k in re.findall(r"\{(\w+)\}", p) if k.lower() not in fill]
        if need:
            print("NEED ", p, need); continue
        if not go:
            print("PLAN ", p); continue
        url = re.sub(r"\{(\w+)\}", lambda m: fill[m.group(1).lower()], p)
        try:
            api._ensure_token()
            r = api.http.get(f"{jiomotive.JAP}{url}", timeout=20, headers={
                "Authorization": f"Bearer {api.s['oauth_access_token']}",
                "Jio-Motive": "true", "Content-Type": "application/json"})
        except Exception as e:  # noqa: BLE001
            print("ERR  ", p, e); continue
        (out / (re.sub(r"\W+", "_", p).strip("_") + ".json")).write_text(r.text)
        print(r.status_code, p, len(r.content), "" if r.ok else r.text[:90].replace("\n", " "))
        time.sleep(0.3)

main()