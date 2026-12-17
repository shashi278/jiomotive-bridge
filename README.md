# jiomotive-telematics

Pulling **GPS + OBD** telemetry from a **JioMotive JCR1440V** to the homeserver by
talking to Jio's cloud the way the official **JioThings** app does — on the way to a
Home Assistant integration.

**Status:** feasibility proven, building a PoC. The device's own web UI only works
when you're on its link (debug USB / in-car hotspot), so it can't serve a homeserver
that isn't in the car; instead we replicate the app's cloud API.

## Layout
- `docs/RESEARCH.md` — reverse-engineering notes (API, auth, crypto). Our notes only;
  no APK or decompiled app code is committed.
- `docs/DESIGN.md` — PoC design and decisions.
- `src/` — the client + PoC (coming).
- `data/` — local session/token cache (gitignored).

## Quickstart (PoC — working)
```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env        # set JVTS_MSISDN and JVTS_PDID

python src/poc.py login              # OTP to your phone -> enter it (logs the app out on your phone)
python src/poc.py identity           # your b2c profile
python src/poc.py status             # live GPS + OBD (OBD fills when the car is running)
python src/poc.py watch --secs 10     # poll every 10s
```
Tokens persist and auto-refresh in `data/session.json` (gitignored). Pulls from
Jio's cloud (`jap.jio.com`) — works from anywhere, no device link needed.


## Caveats
Personal interop with one's own device. Brittle to JioThings app/API changes.
See `docs/DESIGN.md` for risks.
