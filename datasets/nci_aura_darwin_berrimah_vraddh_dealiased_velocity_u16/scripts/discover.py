#!/usr/bin/env python3
"""Deterministic selection and pinning used by discover.sh (author-time only;
download/build/verify read the pinned volumes.tsv).

  discover.py days <catalog_dir>
      Days of the pinned era (ERA_START .. ERA_END) for which the AU63
      THREDDS vol catalogs (catalog_<year>.xml) list a daily zip.
  discover.py select <tarlist_dir>
      Walk the days chronologically. For each day, read the AURA daily
      statistics list (63_YYYYMMDD_tarlist.txt) and consider the volumes whose
      n_tilts/ppi_elv_list equal the pinned 13-tilt task, whose time is
      >= ERA_START, whose file_sz_kb >= MIN_FILE_KB and which start at least
      MIN_GAP after the previously picked volume. Pick the largest by
      file_sz_kb (ties: earliest time); at most one per day. Prints date,
      member, file_kb, low_refl_area_km2.

The pinned era starts at the ODIM writer change of 2023-12-07 02:45 UTC
(probed: 63_20231207_024000 is the last file without root
how/monitoring_calibration and with floor-rounded VRADDH codes,
63_20231207_024500 the first with the attribute and round-to-nearest codes)
and ends with the 2023-24 wet season (2024-03-31); the next season already
uses another sweep signature (rapic 20.32).
  discover.py pin <candidates.tsv> <probe_dir>
      For each candidate read <date>.head (HTTP HEAD headers of the zip),
      <date>.tail (explicit-range tail of the zip) and <date>.lh (first bytes
      of the member's local header) and print one volumes.tsv row.
"""
from __future__ import annotations

import datetime as dt
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from zipentry import parse_central_directory, parse_local_header  # noqa: E402

ERA_START = dt.datetime(2023, 12, 7, 2, 45)   # first round-era writer file
ERA_END = dt.date(2024, 3, 31)                 # end of the 2023-24 wet season
MIN_GAP = dt.timedelta(hours=3)
TASK_ELV = "0.5;0.8;1.4;2.4;3.5;4.7;6.000000000000001;7.8;10.0;13.0;17.0;23.0;32.0"
MIN_FILE_KB = 6000
HEADER = ("date", "member", "zip_path", "zip_size", "zip_last_modified", "entry_offset",
          "data_rel", "compressed_size", "uncompressed_size", "crc32", "tarlist_file_kb",
          "tarlist_low_refl_area_km2")


def season_days():
    d = ERA_START.date()
    while d <= ERA_END:
        yield d
        d += dt.timedelta(days=1)


def cmd_days(cat_dir: Path) -> None:
    avail = set()
    for p in cat_dir.glob("catalog_*.xml"):
        avail |= set(re.findall(r'name="63_(\d{8})\.pvol\.zip"', p.read_text()))
    for d in season_days():
        k = d.strftime("%Y%m%d")
        if k in avail:
            print(k)


def cmd_select(tl_dir: Path) -> None:
    prev = None
    for d in season_days():
        k = d.strftime("%Y%m%d")
        p = tl_dir / f"{k}.txt"
        if not p.is_file():
            continue
        text = p.read_text(errors="replace")
        if not text.startswith("#fname,"):
            print(f"# {k}: no tarlist", file=sys.stderr)
            continue
        best = None
        for line in text.splitlines():
            if not line.startswith(f"63_{k}_"):
                continue
            f = line.split(",")
            if len(f) < 12 or f[4] != "13" or f[8] != TASK_ELV:
                continue
            t = dt.datetime.strptime(f[0][3:18], "%Y%m%d_%H%M%S")
            if t < ERA_START or int(f[3]) < MIN_FILE_KB or (prev is not None and t - prev < MIN_GAP):
                continue
            cand = (-int(f[3]), f[0], float(f[10]), t)
            if best is None or cand < best:
                best = cand
        if best is None:
            continue
        prev = best[3]
        print(f"{k}\t{best[1]}\t{-best[0]}\t{best[2]:.0f}")


def cmd_pin(cand: Path, probe: Path) -> None:
    print("#" + "\t".join(HEADER))
    for line in cand.read_text().splitlines():
        if not line or line.startswith("#"):
            continue
        date, member, file_kb, area = line.split("\t")
        heads = (probe / f"{date}.head").read_text().replace("\r", "").splitlines()
        hdr = {}
        for h in heads:
            if ":" in h:
                k, v = h.split(":", 1)
                hdr[k.strip().lower()] = v.strip()
        size = int(hdr["content-length"])
        lastmod = hdr["last-modified"]
        tail = (probe / f"{date}.tail").read_bytes()
        entries = {e["name"]: e for e in parse_central_directory(tail, size)}
        e = entries[member]
        if e["method"] != 8 or e["flags"] & 0x0009:
            raise SystemExit(f"{member}: unexpected method/flags")
        lh = parse_local_header((probe / f"{date}.lh").read_bytes())
        if lh["name"] != member or (lh["crc32"], lh["compressed_size"], lh["uncompressed_size"]) != (
                e["crc32"], e["compressed_size"], e["uncompressed_size"]):
            raise SystemExit(f"{member}: local header disagrees with the central directory")
        zip_path = f"rq0/63/{date[:4]}/vol/63_{date}.pvol.zip"
        print("\t".join(str(x) for x in (
            date, member, zip_path, size, lastmod, e["header_offset"], lh["data_offset"],
            e["compressed_size"], e["uncompressed_size"], f"{e['crc32']:08x}", file_kb, area)))


def main() -> None:
    cmd = sys.argv[1]
    if cmd == "days":
        cmd_days(Path(sys.argv[2]))
    elif cmd == "select":
        cmd_select(Path(sys.argv[2]))
    elif cmd == "pin":
        cmd_pin(Path(sys.argv[2]), Path(sys.argv[3]))
    else:
        raise SystemExit(f"unknown command {cmd}")


if __name__ == "__main__":
    main()
