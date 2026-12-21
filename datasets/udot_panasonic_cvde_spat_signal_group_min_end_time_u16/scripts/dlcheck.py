"""Download-time payload checks for the UDOT/Panasonic SPaT recipe (stdlib only).

  dlcheck.py meta <view.json>              licence, rowsUpdatedAt and columns
  dlcheck.py daycounts <counts.json>       live count(*) per (date_utc, intersection_id) == pins
  dlcheck.py shards                        TSV list of pinned shards (iid day hour n fname where)
  dlcheck.py select                        the pinned $select projection
  dlcheck.py shard <file> <iid> <day> <hour> <n>
                                           full semantic check of one gzip CSV shard;
                                           prints "<sha256> <rows>" on success
  dlcheck.py cached <file>                 exit 0 if <file>.ok matches the file's sha256
"""
import csv
import datetime
import gzip
import hashlib
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pins  # noqa: E402

csv.field_size_limit(1 << 30)
MSG_ID_RE = re.compile(r"^[0-9a-f]{32}$")
TS_RE = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d{1,3})?$")


def fail(msg):
    print(f"dlcheck FAIL: {msg}", file=sys.stderr)
    sys.exit(1)


def cmd_meta(path):
    with open(path, encoding="utf-8") as f:
        view = json.load(f)
    if view.get("id") != pins.VIEW:
        fail(f"view id {view.get('id')!r}")
    if view.get("licenseId") != pins.LICENSE_ID:
        fail(f"licenseId {view.get('licenseId')!r} != {pins.LICENSE_ID}")
    lic = view.get("license") or {}
    if "publicdomain/zero/1.0" not in str(lic.get("termsLink", "")):
        fail(f"license termsLink {lic.get('termsLink')!r}")
    if view.get("rowsUpdatedAt") != pins.ROWS_UPDATED_AT:
        fail(f"rowsUpdatedAt {view.get('rowsUpdatedAt')} != pinned {pins.ROWS_UPDATED_AT} (table changed)")
    cols = {c.get("fieldName") for c in view.get("columns", [])}
    missing = [c for c in pins.CSV_FIELDS + ["intersection_id", "date_utc"] if c not in cols]
    if missing:
        fail(f"columns missing: {missing}")
    print(f"meta ok: licenseId={view['licenseId']} rowsUpdatedAt={view['rowsUpdatedAt']}")


def cmd_daycounts(path):
    with open(path, encoding="utf-8") as f:
        rows = json.load(f)
    live = {}
    for r in rows:
        live[(int(r["intersection_id"]), r["date_utc"][:10])] = int(r["n"])
    want = pins.day_counts()
    if live != want:
        diff = sorted(set(live.items()) ^ set(want.items()))
        fail(f"live per-intersection-day counts differ from pins: {diff[:10]}")
    print(f"daycounts ok: {len(live)} intersection-days, {sum(live.values())} rows")


def cmd_shard(path, iid, day, hour, n):
    iid, hour, n = int(iid), int(hour), int(n)
    with open(path, "rb") as f:
        if f.read(2) != b"\x1f\x8b":
            fail(f"{path}: not a gzip stream (server ignored Accept-Encoding or returned an error page)")
    lo = datetime.datetime.strptime(day, "%Y-%m-%d") + datetime.timedelta(hours=hour)
    hi = lo + datetime.timedelta(hours=1)
    lo_s, hi_s = f"{lo:%Y-%m-%dT%H:%M:%S}", f"{hi:%Y-%m-%dT%H:%M:%S}"
    rows = 0
    prev = ""
    ids = set()
    try:
        with gzip.open(path, "rt", encoding="utf-8", newline="") as f:
            reader = csv.reader(f)
            header = next(reader, None)
            if header != pins.CSV_FIELDS:
                fail(f"{path}: header {header!r}")
            for row in reader:
                rows += 1
                if len(row) != 3:
                    fail(f"{path}: row {rows} has {len(row)} fields")
                ts, mid, states = row
                if not TS_RE.match(ts) or not (lo_s <= ts < hi_s):
                    fail(f"{path}: row {rows} tmstp_utc {ts!r} outside [{lo_s}, {hi_s})")
                # Non-decreasing: the source holds a few distinct messages
                # (distinct msg_id) that share one tmstp_utc; $order breaks
                # the tie by msg_id. All of them are kept.
                if ts < prev:
                    fail(f"{path}: row {rows} tmstp_utc decreasing ({prev} -> {ts})")
                prev = ts
                if not MSG_ID_RE.match(mid) or mid in ids:
                    fail(f"{path}: row {rows} bad or duplicate msg_id {mid!r}")
                ids.add(mid)
                arr = json.loads(states)
                if not isinstance(arr, list) or not arr:
                    fail(f"{path}: row {rows} intersection_states is not a non-empty JSON list")
                for e in arr:
                    if not isinstance(e, dict) or not isinstance(e.get("signalGroup"), int) \
                            or not isinstance(e.get("state-time-speed"), list):
                        fail(f"{path}: row {rows} malformed MovementState element")
    except (OSError, EOFError, ValueError, csv.Error) as exc:
        fail(f"{path}: decode error {exc!r}")
    if rows != n:
        fail(f"{path}: {rows} rows != pinned {n} (truncated or changed response)")
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    print(f"{h.hexdigest()} {rows}")


def cmd_cached(path):
    ok = path + ".ok"
    if not (os.path.isfile(path) and os.path.isfile(ok)):
        sys.exit(1)
    with open(ok, encoding="utf-8") as f:
        parts = f.read().split()
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    sys.exit(0 if parts and parts[0] == h.hexdigest() else 1)


def main():
    cmd = sys.argv[1]
    if cmd == "meta":
        cmd_meta(sys.argv[2])
    elif cmd == "daycounts":
        cmd_daycounts(sys.argv[2])
    elif cmd == "shards":
        for iid, day, hour, n, where, fname in pins.shards():
            print(f"{iid}\t{day}\t{hour}\t{n}\t{fname}\t{where}")
    elif cmd == "select":
        print(pins.SELECT)
    elif cmd == "shard":
        cmd_shard(*sys.argv[2:7])
    elif cmd == "cached":
        cmd_cached(sys.argv[2])
    else:
        fail(f"unknown command {cmd}")


if __name__ == "__main__":
    main()
