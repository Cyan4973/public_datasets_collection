#!/usr/bin/env python3
"""Authoring-time tile screen and selection for ga_ls_wo_fq_myear_3 v2.1.0 count_clear COGs.

    python3 -I select_plan.py select PROBE_DIR RECIPE_DIR   # writes screen.tsv + PROBE_DIR/selected.txt
    python3 -I select_plan.py pin    PROBE_DIR RECIPE_DIR   # adds producer SHA-1, writes sources.tsv

PROBE_DIR is filled by scripts/discover.sh: the bucket listing pages
(list_*.xml), a 64 KiB prefix of every 1987--P39Y count_clear COG
(hdrs/<name>.hdr), the 200x200 IFD4 overview tile where it lies beyond the
prefix (ov/<name>.ov4), and the producer's .sha1 sidecar of every selected
tile (sha1/<name>.sha1).

Rule (applied to all 1987--P39Y count_clear keys, sorted by key):
  1. overview nodata: the 200x200 IFD4 overview (GDAL average resampling,
     16x16 IFD0 pixels per overview pixel; nodata-aware, so an overview pixel
     is -999 only when its whole block is -999) holds no -999 pixel;
  2. interior: all 8 neighbouring DEA tiles (x+-1, y+-1) exist in the
     listing and also pass rule 1. Nodata (-999) in count_clear only occurs
     outside the Landsat ARD footprint (open ocean beyond the coast), so a
     tile surrounded by nodata-free tiles has no partial-block nodata that
     the averaged overview could hide. build/verify still reject any -999;
  3. counts: the overview median count_clear is >= MIN_OV_MEDIAN, so every
     sample genuinely uses the range above 255 (cloudy tiles with counts of
     ~180-250 are dropped);
  4. from the remaining keys (sorted) take N_SELECT at even positions
     floor(i * n / N_SELECT).
"""
from __future__ import annotations

import csv
import glob
import os
import re
import statistics
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import wocount_cog  # noqa: E402

PREFIX = "derivative/ga_ls_wo_fq_myear_3/2-1-0/"
PERIOD = "1987--P39Y"
BASE = "https://dea-public-data.s3.ap-southeast-2.amazonaws.com/"
OV_IFD = 4
MIN_OV_MEDIAN = 400
N_SELECT = 40
KEY_RE = re.compile(r"derivative/ga_ls_wo_fq_myear_3/2-1-0/x(\d\d)/y(\d\d)/1987--P39Y/"
                    r"ga_ls_wo_fq_myear_3_x\1y\2_1987--P39Y_final_count_clear\.tif")


def listing(probe: Path) -> list[tuple[str, str, int]]:
    rows = []
    for f in sorted(glob.glob(str(probe / "list_*.xml"))):
        t = open(f, encoding="utf-8").read()
        for block in re.findall(r"<Contents>(.*?)</Contents>", t):
            key = re.search(r"<Key>([^<]*)</Key>", block).group(1)
            etag = re.search(r"<ETag>([^<]*)</ETag>", block).group(1)
            size = re.search(r"<Size>(\d+)</Size>", block).group(1)
            rows.append((key, etag.replace("&quot;", "").strip('"'), int(size)))
    keys = [r for r in rows if r[0].startswith(PREFIX) and r[0].endswith("_count_clear.tif")]
    keys.sort()
    for k, _, _ in keys:
        if not KEY_RE.fullmatch(k):
            raise SystemExit(f"unexpected key layout {k}")
    return keys


def base(key: str) -> str:
    return os.path.basename(key)[:-4]


def overview_stats(probe: Path, key: str) -> dict:
    hdr = (probe / "hdrs" / f"{base(key)}.hdr").read_bytes()
    lay = wocount_cog.layout(hdr, OV_IFD, check_ranges=False)
    if (lay["width"], lay["height"], lay["tile"]) != (200, 200, 256):
        raise SystemExit(f"{key}: unexpected overview layout")
    o, c = lay["offsets"][0], lay["counts"][0]
    comp = hdr[o:o + c] if o + c <= len(hdr) else (probe / "ov" / f"{base(key)}.ov4").read_bytes()
    px = wocount_cog.decode_tile(comp, 256)
    vals = [px[y * 256 + x] for y in range(200) for x in range(200)]
    nod = sum(1 for v in vals if v == wocount_cog.NODATA)
    valid = [v for v in vals if v != wocount_cog.NODATA]
    if not valid:
        return {"ov_nodata": nod / len(vals), "ov_min": "", "ov_median": "", "ov_max": "", "ov_distinct": 0}
    return {"ov_nodata": nod / len(vals), "ov_min": min(valid), "ov_median": statistics.median_low(valid),
            "ov_max": max(valid), "ov_distinct": len(set(valid))}


def select(probe: Path, recipe: Path) -> None:
    keys = listing(probe)
    recs = {}
    for key, etag, size in keys:
        hdr = (probe / "hdrs" / f"{base(key)}.hdr").read_bytes()
        lay = wocount_cog.layout(hdr, 0, check_ranges=False)
        if (lay["width"], lay["height"], lay["tile"]) != (3200, 3200, 800):
            raise SystemExit(f"{key}: unexpected IFD0 layout")
        x, y = map(int, KEY_RE.fullmatch(key).groups())
        rec = {"tile": f"x{x:02d}y{y:02d}", "key": key, "size": size, "etag": etag,
               "ifd0_bytes": sum(lay["counts"]), "min_tile_bytes": min(lay["counts"])}
        rec.update(overview_stats(probe, key))
        recs[(x, y)] = rec
    clean = {xy for xy, r in recs.items() if r["ov_nodata"] == 0}
    passing = []
    for (x, y), rec in sorted(recs.items(), key=lambda kv: kv[1]["key"]):
        nb = [(x + dx, y + dy) for dx in (-1, 0, 1) for dy in (-1, 0, 1) if (dx, dy) != (0, 0)]
        rec["neighbours_clean"] = sum(1 for p in nb if p in clean)
        if rec["ov_nodata"] > 0:
            rec["decision"] = "reject_overview_nodata"
        elif rec["neighbours_clean"] < 8:
            rec["decision"] = "reject_not_interior"
        elif rec["ov_median"] < MIN_OV_MEDIAN:
            rec["decision"] = "reject_low_median"
        else:
            rec["decision"] = "pass"
            passing.append(rec)
    n = len(passing)
    if n < N_SELECT:
        raise SystemExit(f"only {n} tiles pass the screen")
    picks = {int(i * n / N_SELECT) for i in range(N_SELECT)}
    for i, rec in enumerate(passing):
        rec["decision"] = "selected" if i in picks else "pass_not_strided"
    out = sorted(recs.values(), key=lambda r: r["key"])
    for r in out:
        r["ov_nodata"] = f"{r['ov_nodata']:.4f}"
    fields = ["tile", "key", "size", "etag", "ifd0_bytes", "min_tile_bytes", "ov_nodata", "ov_min", "ov_median",
              "ov_max", "ov_distinct", "neighbours_clean", "decision"]
    with open(recipe / "screen.tsv", "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=fields, delimiter="\t", lineterminator="\n")
        w.writeheader()
        w.writerows(out)
    sel = [r["key"] for r in out if r["decision"] == "selected"]
    (probe / "selected.txt").write_text("\n".join(sel) + "\n", encoding="utf-8")
    print(f"keys={len(keys)} decisions={dict(Counter(r['decision'] for r in out))} selected={len(sel)} "
          f"selected_bytes={sum(int(r['size']) for r in out if r['decision'] == 'selected')}")


def pin(probe: Path, recipe: Path) -> None:
    rows = list(csv.DictReader(open(recipe / "screen.tsv", encoding="utf-8", newline=""), delimiter="\t"))
    sel = [r for r in rows if r["decision"] == "selected"]
    fields = ["tile", "url", "size", "sha1", "etag", "ifd0_bytes", "ov_min", "ov_median", "ov_max", "ov_distinct"]
    with open(recipe / "sources.tsv", "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=fields, delimiter="\t", lineterminator="\n", extrasaction="ignore")
        w.writeheader()
        for r in sel:
            name = os.path.basename(r["key"])
            side = (probe / "sha1" / f"{name[:-len('_count_clear.tif')]}.sha1").read_text(encoding="utf-8")
            sha = [ln.split()[0] for ln in side.splitlines() if ln.split()[-1:] == [name]]
            if len(sha) != 1 or not re.fullmatch(r"[0-9a-f]{40}", sha[0]):
                raise SystemExit(f"{name}: no SHA-1 in sidecar")
            w.writerow(dict(r, url=BASE + r["key"], sha1=sha[0]))
    print(f"pinned {len(sel)} tiles, {sum(int(r['size']) for r in sel)} bytes")


if __name__ == "__main__":
    mode, probe, recipe = sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3])
    {"select": select, "pin": pin}[mode](probe, recipe)
