#!/usr/bin/env python3
"""Download-side validation for seattle_sdot_paid_parking_blockface_minute_occupancy_u8.

Subcommands:
  meta <view.json>          licence, pinned rowsUpdatedAt, required columns
  dates                     print every 2024 calendar date (YYYY-MM-DD), one per line
  keys                      print the pinned sourceelementkey list, comma separated
  day <file> <YYYY-MM-DD>   validate one day CSV(.gz) payload; prints row count
  totals <days_dir> <summary.json>
                            per-key row counts and paidoccupancy sums over all day
                            files must equal the pinned group-query values
"""
import csv
import datetime
import gzip
import hashlib
import io
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SELECTED = os.path.join(HERE, "selected_blockfaces.tsv")
PINNED_ROWS_UPDATED_AT = 1772312435  # 2026-02-28T16:30:35Z
ROW_LIMIT = 1_000_000  # $limit used per day request; reaching it means truncation
HEADER = ["sourceelementkey", "occupancydatetime", "paidoccupancy"]
TS_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})T(\d{2}):(\d{2}):00\.000$")
INT_RE = re.compile(r"^\d{1,3}$")


def load_selected() -> dict:
    out = {}
    with open(SELECTED, encoding="utf-8") as handle:
        header = handle.readline().rstrip("\n").split("\t")
        if header[:4] != ["sourceelementkey", "year_rows", "max_paidoccupancy", "sum_paidoccupancy"]:
            raise SystemExit(f"bad selected_blockfaces.tsv header {header}")
        for line in handle:
            parts = line.rstrip("\n").split("\t")
            out[int(parts[0])] = (int(parts[1]), int(parts[2]), int(parts[3]))
    return out


def open_text(path: str):
    with open(path, "rb") as handle:
        magic = handle.read(2)
    if magic == b"\x1f\x8b":
        return io.TextIOWrapper(gzip.open(path, "rb"), encoding="utf-8", newline="")
    return open(path, encoding="utf-8", newline="")


def cmd_meta(path: str) -> int:
    with open(path, encoding="utf-8") as handle:
        view = json.load(handle)
    if view.get("id") != "snbb-v8b9":
        raise SystemExit(f"unexpected view id {view.get('id')}")
    if view.get("licenseId") != "PUBLIC_DOMAIN" or (view.get("license") or {}).get("name") != "Public Domain":
        raise SystemExit(f"licence changed: {view.get('licenseId')} {view.get('license')}")
    if view.get("rowsUpdatedAt") != PINNED_ROWS_UPDATED_AT:
        raise SystemExit(
            f"rowsUpdatedAt {view.get('rowsUpdatedAt')} != pinned {PINNED_ROWS_UPDATED_AT}: upstream table was "
            "republished; re-run discover.sh, re-pin scripts/selected_blockfaces.tsv and PINNED_ROWS_UPDATED_AT"
        )
    fields = {c.get("fieldName"): c.get("dataTypeName") for c in view.get("columns", [])}
    for name, kind in (("occupancydatetime", "calendar_date"), ("paidoccupancy", "number"),
                       ("sourceelementkey", "number"), ("parkingcategory", "text")):
        if fields.get(name) != kind:
            raise SystemExit(f"column {name} missing or retyped: {fields.get(name)}")
    print(f"meta ok: licence=PUBLIC_DOMAIN rowsUpdatedAt={view['rowsUpdatedAt']} name={view.get('name')!r}")
    return 0


def cmd_dates() -> int:
    sys.stdout.write(_dates_text())
    return 0


def cmd_keys() -> int:
    print(",".join(str(k) for k in sorted(load_selected())))
    return 0


def check_day(path: str, date: str, selected: dict, tally: dict | None = None) -> int:
    rows = 0
    last = (-1, -1)
    with open_text(path) as handle:
        reader = csv.reader(handle)
        header = next(reader, None)
        if header != HEADER:
            raise SystemExit(f"{path}: unexpected header {header}")
        for rec in reader:
            if len(rec) != 3:
                raise SystemExit(f"{path}: bad record {rec}")
            key_s, ts, val = rec
            if not key_s.isdigit():
                raise SystemExit(f"{path}: bad key {key_s!r}")
            key = int(key_s)
            if key not in selected:
                raise SystemExit(f"{path}: unexpected sourceelementkey {key}")
            m = TS_RE.match(ts)
            if not m or m.group(1) != date:
                raise SystemExit(f"{path}: timestamp {ts!r} not a whole minute of {date}")
            minute = int(m.group(2)) * 60 + int(m.group(3))
            if minute >= 1440:
                raise SystemExit(f"{path}: bad clock {ts!r}")
            if not INT_RE.match(val) or int(val) > 255:
                raise SystemExit(f"{path}: paidoccupancy {val!r} not an integer in 0..255")
            if (key, minute) <= last:
                raise SystemExit(f"{path}: rows not strictly ordered by (sourceelementkey, occupancydatetime) at {rec}")
            last = (key, minute)
            rows += 1
            if tally is not None:
                t = tally.setdefault(key, [0, 0, 0])
                t[0] += 1
                t[1] += int(val)
                t[2] = max(t[2], int(val))
    if rows >= ROW_LIMIT:
        raise SystemExit(f"{path}: {rows} rows reached $limit {ROW_LIMIT}; response may be truncated")
    return rows


def cmd_day(path: str, date: str) -> int:
    rows = check_day(path, date, load_selected())
    print(rows)
    return 0


def cmd_totals(days_dir: str, summary_path: str) -> int:
    selected = load_selected()
    tally: dict = {}
    files = []
    for line in io.StringIO(_dates_text()):
        date = line.strip()
        path = os.path.join(days_dir, f"{date}.csv.gz")
        if not os.path.isfile(path):
            raise SystemExit(f"missing day file {path}")
        rows = check_day(path, date, selected, tally)
        with open(path, "rb") as handle:
            digest = hashlib.sha256(handle.read()).hexdigest()
        files.append({"date": date, "rows": rows, "bytes": os.path.getsize(path), "sha256": digest})
    bad = []
    for key, (n, mx, s) in sorted(selected.items()):
        got = tally.get(key, [0, 0, 0])
        if got[0] != n or got[1] != s or got[2] != mx:
            bad.append((key, (n, s, mx), tuple(got[:2]) + (got[2],)))
    if bad:
        for item in bad[:20]:
            print("mismatch key=%d pinned(rows,sum,max)=%s got=%s" % item, file=sys.stderr)
        raise SystemExit(f"{len(bad)} blockfaces differ from the pinned group-query totals")
    total_rows = sum(f["rows"] for f in files)
    summary = {
        "view": "snbb-v8b9",
        "rows_updated_at": PINNED_ROWS_UPDATED_AT,
        "selected_blockfaces": len(selected),
        "total_rows": total_rows,
        "nonempty_days": sum(1 for f in files if f["rows"]),
        "total_bytes": sum(f["bytes"] for f in files),
        "files": files,
    }
    tmp = summary_path + ".part"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(summary, handle, indent=1)
    os.replace(tmp, summary_path)
    print(f"totals ok: {len(selected)} blockfaces, {total_rows} rows, {summary['nonempty_days']} non-empty days, "
          f"{summary['total_bytes']} bytes")
    return 0


def _dates_text() -> str:
    out = []
    day = datetime.date(2024, 1, 1)
    while day.year == 2024:
        out.append(day.isoformat())
        day += datetime.timedelta(days=1)
    return "\n".join(out) + "\n"


def main() -> int:
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "meta":
        return cmd_meta(sys.argv[2])
    if cmd == "dates":
        return cmd_dates()
    if cmd == "keys":
        return cmd_keys()
    if cmd == "day":
        return cmd_day(sys.argv[2], sys.argv[3])
    if cmd == "totals":
        return cmd_totals(sys.argv[2], sys.argv[3])
    raise SystemExit(__doc__)


if __name__ == "__main__":
    sys.exit(main())
