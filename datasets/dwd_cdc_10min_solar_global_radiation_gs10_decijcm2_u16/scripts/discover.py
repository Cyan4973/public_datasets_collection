#!/usr/bin/env python3
"""Resolve the DWD CDC 10-minute solar station files that carry GS_10.

Usage:
  discover.py meta-plan <meta_listing.html> <out_meta_plan.tsv>
  discover.py select <historical_listing.html> <meta_dir> <out_files.tsv>

meta-plan: lists every Meta_Daten_zehn_min_sd_<id>.zip in
  10_minutes/solar/meta_data/ (name, size). These are small (about 1.7 MB in total)
  per-station metadata zips. Their Metadaten_Parameter_<id>.txt member states
  for which date intervals the station delivered each parameter (DS_10, GS_10,
  SD_10, LS_10).

select: reads every 10minutenwerte_SOLAR_<id>_<begin>_<end>_hist.zip of
  historical/ (names and sizes; begin/end dates come from the listing, never
  hard-coded, because DWD refreshes the 2020-2025 files every year and their
  end dates drift). The rules:
  * decade windows: keep files with begin >= 20100101. A file with begin <
    20200101 must end <= 20191231 (2010-2019 window); a file with begin >=
    20200101 must end <= 20251231 (2020-2025 window). Anything straddling a
    window boundary is fatal (layout change). Pre-2010 files are excluded;
    recent/ and now/ are never touched, so there are no overlapping samples.
  * per station and window, several files must not overlap in time (fatal).
  * GS presence: keep a file only when the station's Metadaten_Parameter
    lists a GS_10 interval overlapping the file's [begin, end]. Files of
    sunshine-only (SD) stations, whose GS_10 is -999 throughout, are skipped
    without download. The build re-checks the actual valid share.

On 2026-12-23: 1,052 hist zips listed (454 pre-2010, 311 in 2010-2019, 287 in
2020-2025), 329 meta zips, 147 stations with a GS_10 parameter interval, one
stale superseded copy dropped (04642 2020-2023, dated 14-May-2025), 246
files selected (494,788,685 bytes; 123 per window). Every non-selected 2010+ file is in the
sunshine-only size cluster (<= 1.47 MB per decade, <= 0.89 MB per 2020-2025).
"""
from __future__ import annotations

import re
import sys
import zipfile
from pathlib import Path

HIST_ROW = re.compile(
    r'href="(10minutenwerte_SOLAR_(\d{5})_(\d{8})_(\d{8})_hist\.zip)">[^<]*</a>\s+'
    r'(\d{2}-[A-Za-z]{3}-\d{4} \d{2}:\d{2}(?::\d{2})?)\s+(\d+)\s*$',
    re.M,
)
META_ROW = re.compile(
    r'href="(Meta_Daten_zehn_min_sd_(\d{5})\.zip)">[^<]*</a>\s+'
    r'(\d{2}-[A-Za-z]{3}-\d{4} \d{2}:\d{2}(?::\d{2})?)\s+(\d+)\s*$',
    re.M,
)


def meta_plan(listing: Path, out: Path) -> int:
    rows = META_ROW.findall(listing.read_text(encoding="utf-8", errors="replace"))
    if len(rows) < 250:
        print(f"meta_data listing parse found only {len(rows)} zips; refusing", file=sys.stderr)
        return 1
    lines = ["file_name\tsize_bytes\tlisting_mtime\tstation_id"]
    for name, sid, mtime, size in sorted(rows):
        lines.append(f"{name}\t{size}\t{mtime}\t{sid}")
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"meta_zips={len(rows)} meta_bytes={sum(int(r[3]) for r in rows)}")
    return 0


def gs_intervals(meta_zip: Path, sid: str) -> list[tuple[str, str, str]]:
    """GS_10 (von, bis, datenquelle) intervals from Metadaten_Parameter_<sid>.txt."""
    with zipfile.ZipFile(meta_zip) as z:
        members = [m for m in z.namelist() if m == f"Metadaten_Parameter_{sid}.txt"]
        if len(members) != 1:
            return []
        text = z.read(members[0]).decode("latin-1")
    lines = text.splitlines()
    if not lines or not lines[0].startswith("Stations_ID;Von_Datum;Bis_Datum;Stationsname;Parameter;"):
        raise SystemExit(f"{meta_zip.name}: unexpected parameter metadata header")
    out = []
    for line in lines[1:]:
        f = [x.strip() for x in line.split(";")]
        if len(f) < 9 or not f[0].isdigit():
            continue
        if f[4] == "GS_10":
            if not (re.fullmatch(r"\d{8}", f[1]) and re.fullmatch(r"\d{8}", f[2])):
                raise SystemExit(f"{meta_zip.name}: malformed GS_10 interval {line!r}")
            out.append((f[1], f[2], f[7]))
    return out


def select(listing: Path, meta_dir: Path, out: Path) -> int:
    rows = HIST_ROW.findall(listing.read_text(encoding="utf-8", errors="replace"))
    if len(rows) < 800:
        print(f"historical listing parse found only {len(rows)} hist zips; refusing", file=sys.stderr)
        return 1
    n_pre = n_10 = n_20 = 0
    candidates = []
    for name, sid, begin, end, mtime, size in sorted(rows):
        if begin > end:
            print(f"{name}: begin after end", file=sys.stderr)
            return 1
        if end < "20100101":
            n_pre += 1
            continue
        if begin < "20100101":
            print(f"{name}: straddles 2010-01-01 (layout change?)", file=sys.stderr)
            return 1
        if begin < "20200101":
            window = "2010-2019"
            if end > "20191231":
                print(f"{name}: straddles 2020-01-01 (layout change?)", file=sys.stderr)
                return 1
            n_10 += 1
        else:
            window = "2020-2025"
            if end > "20251231":
                print(f"{name}: ends after 2025-12-31 (new window?)", file=sys.stderr)
                return 1
            n_20 += 1
        candidates.append((name, sid, begin, end, mtime, size, window))
    # Stale superseded copies: DWD sometimes leaves an older refresh of the
    # same file (same station, window and begin date, earlier end date) next
    # to the current one. Keep the later end date; any other overlap is fatal.
    best: dict[tuple[str, str, str], tuple] = {}
    superseded = []
    for c in candidates:
        key = (c[1], c[6], c[2])
        if key in best:
            old = best[key]
            keep, drop = (c, old) if c[3] > old[3] else (old, c)
            if keep[3] == drop[3]:
                print(f"{c[0]} and {old[0]} have identical periods", file=sys.stderr)
                return 1
            best[key] = keep
            superseded.append(drop[0])
        else:
            best[key] = c
    per_window: dict[tuple[str, str], list[tuple[str, str, str]]] = {}
    selected = []
    no_meta = 0
    for name, sid, begin, end, mtime, size, window in sorted(best.values()):
        for ob, oe, on in per_window.get((sid, window), []):
            if not (end < ob or begin > oe):
                print(f"{name} overlaps {on} in window {window}", file=sys.stderr)
                return 1
        per_window.setdefault((sid, window), []).append((begin, end, name))
        mz = meta_dir / f"Meta_Daten_zehn_min_sd_{sid}.zip"
        if not mz.exists():
            no_meta += 1
            continue
        ivs = [iv for iv in gs_intervals(mz, sid) if iv[0] <= end and iv[1] >= begin]
        if not ivs:
            continue
        src = "|".join(sorted({iv[2] for iv in ivs}))
        gsiv = ",".join(f"{a}-{b}" for a, b, _ in ivs)
        selected.append(f"{name}\t{size}\t{mtime}\t{sid}\t{window}\t{begin}\t{end}\t{gsiv}\t{src}")
    lines = ["file_name\tsize_bytes\tlisting_mtime\tstation_id\twindow\tname_begin\tname_end\tgs10_param_intervals\tgs10_datenquelle"]
    lines += selected
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    total = sum(int(s.split("\t")[1]) for s in selected)
    print(f"listing_hist_zips={len(rows)} pre2010={n_pre} w2010_2019={n_10} w2020_2025={n_20} "
          f"superseded_dropped={len(superseded)} no_meta_zip={no_meta} selected={len(selected)} selected_bytes={total}")
    for n in superseded:
        print(f"superseded (stale older refresh, not downloaded): {n}")
    if len(selected) < 100:
        print("fewer than 100 files selected; refusing", file=sys.stderr)
        return 1
    return 0


def main() -> int:
    a = sys.argv[1:]
    if len(a) == 3 and a[0] == "meta-plan":
        return meta_plan(Path(a[1]), Path(a[2]))
    if len(a) == 4 and a[0] == "select":
        return select(Path(a[1]), Path(a[2]), Path(a[3]))
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
