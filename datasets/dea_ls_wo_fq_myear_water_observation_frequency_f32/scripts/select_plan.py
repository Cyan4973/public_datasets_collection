#!/usr/bin/env python3
"""Authoring-time tile screen and selection for ga_ls_wo_fq_myear_3 frequency COGs.

    python3 -I select_plan.py select PROBE_DIR RECIPE_DIR   # writes screen.tsv + PROBE_DIR/selected.txt
    python3 -I select_plan.py pin    PROBE_DIR RECIPE_DIR   # adds producer SHA-1, writes sources.tsv

PROBE_DIR is filled by scripts/discover.sh: the bucket listing pages
(list_*.xml), a 4 KiB header prefix of every P35Y frequency COG
(hdrs/<name>.hdr), the 100x100 overview tile (IFD5) of every tile that
passes the header screen (ov/<name>.ov5), and the producer's per-dataset
.sha1 sidecar of every selected tile (sha1/<name>.sha1).

Rule (applied to all 1986--P35Y keys, sorted by key):
  1. header screen: every one of the 16 IFD0 800x800 tiles must hold at
     least MIN_TILE_BYTES compressed bytes. A tile whose pixels are >= 80%
     one value (dry land = exact 0.0, permanent water = exact 1.0) deflates
     far below this (calibration in README: 750 KB tiles had 0.74-0.78 exact
     zeros, 900 KB+ tiles <= 0.65), so the floor removes fill-dominated tiles;
  2. NaN screen: the 100x100 overview (average resampling, an overview pixel
     is NaN only when its whole 32x32 block is NaN) must be <= OV_NAN_MAX NaN;
  3. land-presence screen: at least OV_DRY_MIN of the valid overview pixels
     must be < OV_DRY_LEVEL (a 32x32 block that is essentially never wet).
     Tiles failing this are open sea, where the frequency is a cloud/glint-
     limited ~0.5-0.98 ratio over water only, not a land-water mosaic;
  4. from the remaining keys (sorted) take N_SELECT at even positions
     floor(i * n / N_SELECT).
"""
from __future__ import annotations

import csv
import glob
import os
import re
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import wofs_cog  # noqa: E402

PREFIX = "derivative/ga_ls_wo_fq_myear_3/1-6-0/"
PERIOD = "1986--P35Y"
BASE = "https://dea-public-data.s3.ap-southeast-2.amazonaws.com/"
MIN_TILE_BYTES = 900_000
OV_NAN_MAX = 0.02
OV_WET_LEVEL = 0.8
OV_DRY_LEVEL = 0.05
OV_DRY_MIN = 0.05
N_SELECT = 24
OV_IFD = 5
KEY_RE = re.compile(r"derivative/ga_ls_wo_fq_myear_3/1-6-0/x(\d\d)/y(\d\d)/1986--P35Y/"
                    r"ga_ls_wo_fq_myear_3_x\1y\2_1986--P35Y_final_frequency\.tif")


def listing(probe: Path) -> list[tuple[str, str, int]]:
    rows = []
    for f in sorted(glob.glob(str(probe / "list_*.xml"))):
        t = open(f, encoding="utf-8").read()
        for m in re.finditer(r"<Contents><Key>(.*?)</Key>.*?<ETag>(.*?)</ETag><Size>(\d+)</Size>", t):
            rows.append((m.group(1), m.group(2).replace("&quot;", "").strip('"'), int(m.group(3))))
    keys = [r for r in rows if r[0].startswith(PREFIX) and f"/{PERIOD}/" in r[0] and r[0].endswith("_frequency.tif")]
    keys.sort()
    for k, _, _ in keys:
        if not KEY_RE.fullmatch(k):
            raise SystemExit(f"unexpected key layout {k}")
    return keys


def base(key: str) -> str:
    return os.path.basename(key)[:-4]


def overview_stats(probe: Path, key: str) -> dict:
    lay = wofs_cog.layout((probe / "hdrs" / f"{base(key)}.hdr").read_bytes(), OV_IFD, check_ranges=False)
    if (lay["width"], lay["height"], lay["tile"]) != (100, 100, 256):
        raise SystemExit(f"{key}: unexpected overview layout")
    px = wofs_cog.decode_tile((probe / "ov" / f"{base(key)}.ov5").read_bytes(), 256)
    vals = [v for i, (v,) in enumerate(struct.iter_unpack("<f", px)) if i % 256 < 100 and i // 256 < 100]
    nan = sum(1 for v in vals if v != v)
    valid = [v for v in vals if v == v]
    m = len(valid) or 1
    return {"ov_nan": nan / len(vals), "ov_wet": sum(1 for v in valid if v >= OV_WET_LEVEL) / m,
            "ov_dry": sum(1 for v in valid if v < OV_DRY_LEVEL) / m, "ov_mean": sum(valid) / m}


def select(probe: Path, recipe: Path) -> None:
    keys = listing(probe)
    out, passing = [], []
    for key, etag, size in keys:
        lay = wofs_cog.layout((probe / "hdrs" / f"{base(key)}.hdr").read_bytes(), 0, check_ranges=False)
        if (lay["width"], lay["height"], lay["tile"]) != (3200, 3200, 800):
            raise SystemExit(f"{key}: unexpected IFD0 layout")
        counts = lay["counts"]
        rec = {"tile": re.search(r"_(x\d\dy\d\d)_", key).group(1), "key": key, "size": size, "etag": etag,
               "ifd0_bytes": sum(counts), "min_tile_bytes": min(counts),
               "ov_nan": "", "ov_wet": "", "ov_dry": "", "ov_mean": "", "decision": ""}
        if min(counts) < MIN_TILE_BYTES:
            rec["decision"] = "reject_min_tile_bytes"
        else:
            st = overview_stats(probe, key)
            rec.update({k: f"{v:.4f}" for k, v in st.items()})
            if st["ov_nan"] > OV_NAN_MAX:
                rec["decision"] = "reject_overview_nan"
            elif st["ov_dry"] < OV_DRY_MIN:
                rec["decision"] = "reject_no_land"
            else:
                rec["decision"] = "pass"
                passing.append(rec)
        out.append(rec)
    n = len(passing)
    if n < N_SELECT:
        raise SystemExit(f"only {n} tiles pass the screen")
    picks = {int(i * n / N_SELECT) for i in range(N_SELECT)}
    for i, rec in enumerate(passing):
        rec["decision"] = "selected" if i in picks else "pass_not_strided"
    with open(recipe / "screen.tsv", "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(out[0]), delimiter="\t", lineterminator="\n")
        w.writeheader()
        w.writerows(out)
    sel = [r["key"] for r in out if r["decision"] == "selected"]
    (probe / "selected.txt").write_text("\n".join(sel) + "\n", encoding="utf-8")
    from collections import Counter
    print(f"keys={len(keys)} decisions={dict(Counter(r['decision'] for r in out))} selected={len(sel)}")


def pin(probe: Path, recipe: Path) -> None:
    rows = list(csv.DictReader(open(recipe / "screen.tsv", encoding="utf-8", newline=""), delimiter="\t"))
    sel = [r for r in rows if r["decision"] == "selected"]
    fields = ["tile", "url", "size", "sha1", "etag", "ifd0_bytes", "min_tile_bytes", "ov_nan", "ov_wet", "ov_dry", "ov_mean"]
    with open(recipe / "sources.tsv", "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=fields, delimiter="\t", lineterminator="\n", extrasaction="ignore")
        w.writeheader()
        for r in sel:
            name = os.path.basename(r["key"])
            side = (probe / "sha1" / f"{name[:-len('_frequency.tif')]}.sha1").read_text(encoding="utf-8")
            sha = [ln.split()[0] for ln in side.splitlines() if ln.split()[-1:] == [name]]
            if len(sha) != 1 or not re.fullmatch(r"[0-9a-f]{40}", sha[0]):
                raise SystemExit(f"{name}: no SHA-1 in sidecar")
            w.writerow(dict(r, url=BASE + r["key"], sha1=sha[0]))
    print(f"pinned {len(sel)} tiles, {sum(int(r['size']) for r in sel)} bytes")


if __name__ == "__main__":
    mode, probe, recipe = sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3])
    {"select": select, "pin": pin}[mode](probe, recipe)
