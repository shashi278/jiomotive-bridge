#!/usr/bin/env python3
"""
Command line tool for login and for exploring the JioMotive API.

    python src/poc.py login [--msisdn N] [--otp X]   # OTP login; saves tokens to data/session.json
    python src/poc.py identity                       # account profile
    python src/poc.py status [pdId] [--raw]          # GPS + OBD, flattened
    python src/poc.py location [pdId]                # GPS only
    python src/poc.py watch [pdId] [--secs N]        # poll status every N seconds
    python src/poc.py trips [pdId] [--days N] [--last]
    python src/poc.py trigger start|stop [pdId] [--types Speed,RPM,LiveTracking]
    python src/poc.py refresh                        # force a token refresh
    python src/poc.py api <method> [args...]         # call any JioMotive client method

pdId defaults to JVTS_PDID from the environment or .env. Logging in signs the
JioThings phone app out once (one session per account).
"""
from __future__ import annotations

import argparse
import getpass
import json
import logging
import os
import sys
import time

from dotenv import load_dotenv

import jiomotive

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
load_dotenv()


def _pdid(arg):
    pd = arg or os.getenv("JVTS_PDID")
    if not pd:
        sys.exit("Pass a pdId or set JVTS_PDID in .env")
    return pd


def cmd_login(args):
    msisdn = args.msisdn or os.getenv("JVTS_MSISDN")
    if not msisdn:
        sys.exit("Set JVTS_MSISDN in .env or pass --msisdn")
    c = jiomotive.JioMotive.load()
    c.get_otp(msisdn)
    print(f"OTP sent to {msisdn}.")
    otp = args.otp or getpass.getpass("Enter OTP: ").strip()
    c.login(msisdn, otp)
    c.idam()
    print(f"Logged in as {c.s.get('account_name')} (acct {c.s.get('account_number')}). Token saved.")


def cmd_identity(args):
    print(json.dumps(jiomotive.JioMotive.load().identity(), indent=2))


def cmd_status(args):
    c = jiomotive.JioMotive.load()
    raw = c.vehicle_status(_pdid(args.pdid))
    print(json.dumps(jiomotive.flatten_status(raw), indent=2))
    if args.raw:
        print("--- raw ---"); print(json.dumps(raw, indent=2))


def cmd_location(args):
    c = jiomotive.JioMotive.load()
    print(json.dumps(c.vehicle_location(_pdid(args.pdid)), indent=2))


def cmd_watch(args):
    c = jiomotive.JioMotive.load()
    pd = _pdid(args.pdid)
    interval = args.secs or 10
    print(f"polling {pd} every {interval}s (Ctrl+C to stop)")
    while True:
        try:
            f = jiomotive.flatten_status(c.vehicle_status(pd))
            print(f"{time.strftime('%H:%M:%S')} lat={f['lat']} lon={f['lon']} "
                  f"speed={f['speed_kmph']}kmph dongle={f['dongle']} status={f['vehicle_status']}")
        except Exception as e:  # noqa: BLE001
            print("err:", e)
        time.sleep(interval)


def cmd_refresh(args):
    c = jiomotive.JioMotive.load()
    c.refresh()
    print("refreshed; expires ~", int(c.s["access_expiry"] - time.time()), "s from now")

def cmd_trips(args):
    c = jiomotive.JioMotive.load()
    for t in c.trips(_pdid(args.pdid), args.days, args.last):
        s = t["summary"]
        start = time.strftime("%d %b %H:%M", time.localtime(s["tripStartTimestamp"] / 1000))
        print(f"{start}  {s['totalGPSDistanceMetres'] / 1000:.2f} km  "
              f"{s['totalRunningTimeMins']:.0f} min  max {s['maxGPSSpeed']:.0f} km/h")

def cmd_trigger(args):
    c = jiomotive.JioMotive.load()
    types = args.types.split(",") if args.types else ("Speed", "RPM", "LiveTracking")
    print(json.dumps(c.trigger(_pdid(args.pdid), args.value, types)))

def cmd_api(args):
    c = jiomotive.JioMotive.load()
    a = [int(x) if x.isdigit() else float(x) if x.replace(".", "", 1).replace("-", "", 1).isdigit() else x
         for x in args.rest]
    out = getattr(c, args.name)(*a)
    print(json.dumps(out, indent=2) if out is not None else "no data (404)")


def main():
    p = argparse.ArgumentParser(description="JioMotive command line tool")
    sub = p.add_subparsers(dest="cmd", required=True)
    pl = sub.add_parser("login"); pl.add_argument("--msisdn"); pl.add_argument("--otp"); pl.set_defaults(func=cmd_login)
    sub.add_parser("identity").set_defaults(func=cmd_identity)
    ps = sub.add_parser("status"); ps.add_argument("pdid", nargs="?"); ps.add_argument("--raw", action="store_true"); ps.set_defaults(func=cmd_status)
    po = sub.add_parser("location"); po.add_argument("pdid", nargs="?"); po.set_defaults(func=cmd_location)
    pw = sub.add_parser("watch"); pw.add_argument("pdid", nargs="?"); pw.add_argument("--secs", type=int, default=10); pw.set_defaults(func=cmd_watch)
    sub.add_parser("refresh").set_defaults(func=cmd_refresh)
    pt = sub.add_parser("trips"); pt.add_argument("pdid", nargs="?")
    pt.add_argument("--days", type=int, default=7); pt.add_argument("--last", action="store_true")
    pt.set_defaults(func=cmd_trips)
    ptr = sub.add_parser("trigger"); ptr.add_argument("value", choices=["start", "stop"])
    ptr.add_argument("pdid", nargs="?"); ptr.add_argument("--types")
    ptr.set_defaults(func=cmd_trigger)
    pa = sub.add_parser("api"); pa.add_argument("name"); pa.add_argument("rest", nargs="*")
    pa.set_defaults(func=cmd_api)
    args = p.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
