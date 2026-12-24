# Development

## Run from source

Needs Python 3.10 or later.

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env        # fill in what you use
python src/poc.py login
python src/bridge.py --dry-run
```

`--dry-run` prints the points it would send to Traccar. It sends nothing to Traccar, publishes nothing to your MQTT broker and saves no state.

It still connects to Jio's live stream and sends the `start` and `stop` triggers. Don't run it while another bridge uses the same account: both use the same MQTT client id and kick each other off, and stopping the dry run stops the other bridge's stream until its watchdog restarts it.

Sessions and state live in `data/` at the repository root (`/app/data` in the container). The folder is gitignored.

## Command line tool

`src/poc.py` handles login and is handy for exploring the API.

| Command | What it does |
|---|---|
| `login [--msisdn N] [--otp X]` | OTP login, saves tokens to `data/session.json` |
| `identity` | Account profile. Its `userName` is the user id in API paths. |
| `status [pdId] [--raw]` | Current GPS and OBD values, flattened (`--raw` adds the full response) |
| `location [pdId]` | Current GPS only |
| `watch [pdId] [--secs N]` | Poll status every N seconds |
| `trips [pdId] [--days N] [--last]` | Recent trips |
| `trigger start\|stop [pdId] [--types ...]` | Start or stop Jio's live MQTT stream |
| `refresh` | Force a token refresh |
| `api <method> [args...]` | Call any method of the `JioMotive` client in `src/jiomotive.py` and print the result |

Commands that take a pdId fall back to `JVTS_PDID` from the environment or `.env`. To find yours:

```bash
python src/poc.py api pdid
```

Examples with `api`:

```bash
python src/poc.py api alerts 1                    # alerts from the last day
python src/poc.py api trips_all 7                 # trips from the last week, with addresses
python src/poc.py api report drivingbehaviour weekly
python src/poc.py api firmware
```

Numbers in `api` arguments are passed as numbers, everything else as strings.

Most methods only read. `trigger` and the `geofence_*` methods change things on your account.

Output can include your location, device ids and the live stream's MQTT credentials, so redact it before sharing.

## Layout

See the file table in [how it works](how-it-works.md#files). The API is described in [api.md](api.md).

## Releases

Publishing a GitHub release tagged `vX.Y.Z` builds the image and pushes it to `ghcr.io/shashi278/jiomotive-bridge` with the tags `X.Y.Z`, `X.Y` and `latest`.
