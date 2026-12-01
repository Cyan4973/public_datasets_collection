#!/usr/bin/env python3
"""Download-side validation of NGSIM SODA CSV pages (stdlib only).

Subcommands:
  check-page LOCATION FILE [CURSOR_ID CURSOR_VEHICLE CURSOR_TIME]
      Validate one keyset page and print "ROWS LAST_ID LAST_VEHICLE LAST_TIME"
      (or "0 - - -" for an empty page).
  check-meta FILE
      Validate the Socrata view metadata JSON (license, row update stamp).
  check-downloads
      Re-validate every stored page per location in order, check continuity
      and pinned row totals, and write downloads/<id>/download_manifest.tsv.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import sys
from pathlib import Path

DATASET_ID = "dot_ngsim_freeway_vehicle_trajectory_xy_f64"
HEADER = [":id", "vehicle_id", "frame_id", "global_time", "global_x", "global_y"]
PAGE_LIMIT = 50000
# Server-side counts and value ranges probed 2026-11-30 (SoQL count/min/max).
LOCATIONS = {
    "us-101": {
        "rows": 4802933,
        "x": (6451063.948, 6452740.916),
        "y": (1871874.94, 1873411.659),
    },
    "i-80": {
        "rows": 4566387,
        "x": (6042586.985, 6042910.873),
        "y": (2133039.613, 2134845.191),
    },
}
ROWS_UPDATED_AT = 1535394233
LICENSE_ID = "CC_30_BY_SA"
ID_RE = re.compile(r"^row-[0-9a-z~._-]+$")
INT_RE = re.compile(r"^[0-9]+$")
DEC_RE = re.compile(r"^[0-9]+(\.[0-9]{1,3})?$")


def fail(msg: str) -> None:
    print(f"ERROR: {msg}", file=sys.stderr)
    raise SystemExit(1)


def check_page(location: str, path: Path, cursor: tuple[str, int, int] | None) -> tuple[int, tuple[str, int, int] | None]:
    spec = LOCATIONS[location]
    xlo, xhi = spec["x"]
    ylo, yhi = spec["y"]
    rows = 0
    last = cursor
    with path.open(newline="", encoding="utf-8") as fh:
        reader = csv.reader(fh)
        header = next(reader, None)
        if header != HEADER:
            fail(f"{path}: unexpected header {header!r}")
        for line_no, row in enumerate(reader, 2):
            if not row:
                fail(f"{path}:{line_no}: blank line")
            if len(row) != 6:
                fail(f"{path}:{line_no}: expected 6 fields, got {len(row)}")
            rid, vs, fs, ts, xs, ys = row
            if not ID_RE.match(rid):
                fail(f"{path}:{line_no}: bad row id {rid!r}")
            for name, text in (("vehicle_id", vs), ("frame_id", fs), ("global_time", ts)):
                if not INT_RE.match(text):
                    fail(f"{path}:{line_no}: non-integer {name} {text!r}")
            for name, text in (("global_x", xs), ("global_y", ys)):
                if not DEC_RE.match(text):
                    fail(f"{path}:{line_no}: {name} {text!r} is not a plain decimal with <= 3 fractional digits")
            v, t = int(vs), int(ts)
            if t % 100:
                fail(f"{path}:{line_no}: global_time {t} not on the 100 ms grid")
            x, y = float(xs), float(ys)
            if not (xlo <= x <= xhi and ylo <= y <= yhi):
                fail(f"{path}:{line_no}: ({xs},{ys}) outside the pinned {location} range")
            if last is not None:
                lid, lv, lt = last
                if (v, t) < (lv, lt):
                    fail(f"{path}:{line_no}: keyset order violated ({v},{t}) < ({lv},{lt})")
                if (v, t) == (lv, lt) and rid == lid:
                    fail(f"{path}:{line_no}: repeated row id {rid}")
            last = (rid, v, t)
            rows += 1
    if rows > PAGE_LIMIT:
        fail(f"{path}: {rows} rows exceeds page limit {PAGE_LIMIT}")
    return rows, (last if rows else cursor)


def cmd_check_page(args: argparse.Namespace) -> None:
    if args.location not in LOCATIONS:
        fail(f"unknown location {args.location}")
    cursor = None
    if args.cursor:
        if len(args.cursor) != 3:
            fail("cursor needs ID VEHICLE TIME")
        cursor = (args.cursor[0], int(args.cursor[1]), int(args.cursor[2]))
    rows, last = check_page(args.location, Path(args.file), cursor)
    if rows == 0:
        print("0 - - -")
    else:
        print(f"{rows} {last[0]} {last[1]} {last[2]}")


def cmd_check_meta(args: argparse.Namespace) -> None:
    meta = json.loads(Path(args.file).read_text(encoding="utf-8"))
    if meta.get("id") != "8ect-6jqj":
        fail(f"metadata id {meta.get('id')!r}")
    if meta.get("licenseId") != LICENSE_ID:
        fail(f"licenseId {meta.get('licenseId')!r} != {LICENSE_ID}")
    if meta.get("rowsUpdatedAt") != ROWS_UPDATED_AT:
        fail(f"rowsUpdatedAt {meta.get('rowsUpdatedAt')!r} != pinned {ROWS_UPDATED_AT}; the table changed")
    fields = {c.get("fieldName") for c in meta.get("columns", [])}
    missing = set(HEADER[1:]) - fields
    if missing:
        fail(f"metadata lacks columns {sorted(missing)}")
    print(f"metadata ok license={meta['license'].get('name')!r} rowsUpdatedAt={meta['rowsUpdatedAt']}")


def page_files(location_dir: Path) -> list[Path]:
    return sorted(location_dir.glob("page_*.csv"))


def cmd_check_downloads(args: argparse.Namespace) -> None:
    data_root = Path(args.data_root)
    dl = data_root / "downloads" / DATASET_ID
    lines = ["location\tpage\trows\tbytes\tsha256"]
    for location, spec in LOCATIONS.items():
        pages = page_files(dl / "pages" / location)
        if not pages:
            fail(f"no pages for {location}")
        for i, page in enumerate(pages):
            if page.name != f"page_{i:05d}.csv":
                fail(f"{location}: unexpected page sequence at {page.name}")
        cursor = None
        total = 0
        for i, page in enumerate(pages):
            rows, cursor = check_page(location, page, cursor)
            if i < len(pages) - 1 and rows != PAGE_LIMIT:
                fail(f"{page}: short page ({rows}) before the last page")
            if i == len(pages) - 1 and rows == PAGE_LIMIT:
                fail(f"{page}: last page is full; pagination did not terminate")
            total += rows
            digest = hashlib.sha256(page.read_bytes()).hexdigest()
            lines.append(f"{location}\t{page.name}\t{rows}\t{page.stat().st_size}\t{digest}")
        if total != spec["rows"]:
            fail(f"{location}: downloaded {total} rows != server count {spec['rows']}")
        print(f"downloads ok location={location} pages={len(pages)} rows={total}")
    (dl / "download_manifest.tsv").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("check-page")
    p.add_argument("location")
    p.add_argument("file")
    p.add_argument("cursor", nargs="*")
    p.set_defaults(func=cmd_check_page)
    p = sub.add_parser("check-meta")
    p.add_argument("file")
    p.set_defaults(func=cmd_check_meta)
    p = sub.add_parser("check-downloads")
    p.add_argument("--data-root", required=True)
    p.set_defaults(func=cmd_check_downloads)
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
