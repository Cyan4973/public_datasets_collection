#!/usr/bin/env python3
"""Independent verifier for contact_engineering_nanoscope_afm_height_codes_i16.

Re-derives every sample from the downloaded Nanoscope files without importing
nanoscope.py: the header is scanned with byte-level regular expressions on the
first "\\*Ciao image list" block, values are decoded with the array module,
and the saturation (rail) and degeneracy rules are recomputed for every pinned
file.  Checks: pinned size and MD5, version 5.x-7.x, first image is a 2-byte
Height channel with Data length == lines*samps*2 at the header length, regime
markers match the pinned series, sample bytes equal the source image bytes,
index fields and statistics, unique content, the dropped set, and the
manifest's per-series sample_count and total_size_bytes.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import tomllib
from array import array
from pathlib import Path

DATASET_ID = "contact_engineering_nanoscope_afm_height_codes_i16"
SERIES = {
    "capture": "nanoscope_capture_height_codes_i16",
    "offline_planefit": "nanoscope_offline_planefit_height_codes_i16",
}
MAX_RAIL_FRACTION = 0.01  # per rail, rails = the map's own minimum and maximum codes
MIN_DISTINCT = 64  # smooth 100 nm scans legitimately span only ~200 codes
MAX_MODE_FRACTION = 0.5
REQUIRED_INDEX = ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
                  "element_size_bytes", "sample_size_bytes", "value_count")


def fail(msg: str) -> None:
    print(f"VERIFY FAIL: {msg}", file=sys.stderr)
    sys.exit(1)


def field(block: bytes, pattern: bytes) -> bytes:
    m = re.search(rb"^\\" + pattern + rb": ?([^\r\n]*)\r?$", block, re.M | re.I)
    if not m:
        fail(f"header field {pattern!r} missing")
    return m.group(1).strip()


def first_image(buf: bytes) -> dict:
    end = buf.find(b"\\*File list end")
    if not buf.startswith(b"\\*File list") or end < 0:
        fail("not a Nanoscope file")
    head = buf[:end]
    version = field(head, rb"Version").decode()
    if not re.fullmatch(r"0x0[567][0-9a-fA-F]{6}", version):
        fail(f"version {version}")
    hlen = int(field(head, rb"Data length"))  # first occurrence = File list
    start = head.find(b"\\*Ciao image list")
    if start < 0:
        fail("no image section")
    nxt = head.find(b"\\*", start + 3)
    block = head[start : nxt if nxt > 0 else len(head)]
    chan = field(block, rb"@2:Image Data")
    info = {
        "version": version,
        "header_length": hlen,
        "channel": chan.decode("latin-1"),
        "bpp": int(field(block, rb"Bytes/pixel")),
        "offset": int(field(block, rb"Data offset")),
        "length": int(field(block, rb"Data length")),
        "cols": int(field(block, rb"Samps/line")),
        "rows": int(field(block, rb"Number of lines")),
        "zscale": field(block, rb"@2:Z scale").decode("latin-1"),
        "offline": field(block, rb"Offline planefit").decode(),
        "planefit": field(block, rb"Plane fit").decode(),
    }
    return info


def regime(info: dict) -> str:
    m = re.fullmatch(r"V \[Sens\. [^\]]+\] \(([-+0-9.eE]+) V/LSB\)\s+([-+0-9.eE]+) V", info["zscale"])
    if not m:
        fail(f"Z scale {info['zscale']!r}")
    hard, soft = float(m.group(1)), float(m.group(2))
    parts = info["planefit"].split()
    last = parts[-1] if parts else ""
    coeffs_zero = len(parts) == 4 and all(re.fullmatch(r"0+", p) for p in parts[:3])
    if info["offline"] == "None" and last == "5" and coeffs_zero and abs(soft - 65536 * hard) <= 1e-3 * soft:
        return "capture"
    if info["offline"] == "Full" and last == "2":
        return "offline_planefit"
    return "unclassified"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe-dir", required=True)
    ap.add_argument("--downloads", required=True)
    ap.add_argument("--index", required=True)
    ap.add_argument("--stats", required=True)
    ap.add_argument("--data-root", required=True)
    args = ap.parse_args()
    recipe = Path(args.recipe_dir)
    data_root = Path(args.data_root)
    lines = (recipe / "sources.tsv").read_text(encoding="utf-8").splitlines()
    hdr = lines[0].split("\t")
    sources = [dict(zip(hdr, l.split("\t"))) for l in lines[1:] if l.strip()]
    index_rows = [json.loads(l) for l in Path(args.index).read_text(encoding="utf-8").splitlines() if l.strip()]
    by_topo = {}
    for r in index_rows:
        for k in REQUIRED_INDEX:
            if k not in r:
                fail(f"index row missing {k}: {r.get('sample_path')}")
        if r["dataset_id"] != DATASET_ID or r["numeric_kind"] != "int" or r["bit_width"] != 16 \
                or r["endianness"] != "little" or r["element_size_bytes"] != 2:
            fail(f"bad type fields in {r['sample_path']}")
        if r["topography_id"] in by_topo:
            fail(f"duplicate index topography {r['topography_id']}")
        by_topo[r["topography_id"]] = r
    expected_dropped: dict[int, tuple[int, int]] = {}
    shas = set()
    per_series: dict[str, list[int]] = {}
    for src in sources:
        tid = int(src["topography_id"])
        safe = re.sub(r"[^A-Za-z0-9._-]", "_", src["filename"])
        buf = (Path(args.downloads) / f"{tid}_{safe}").read_bytes()
        if len(buf) != int(src["size_bytes"]) or hashlib.md5(buf).hexdigest() != src["md5"]:
            fail(f"topography {tid}: size/md5 differs from pin")
        info = first_image(buf)
        if info["version"] != src["version"]:
            fail(f"topography {tid}: version {info['version']}")
        if info["channel"] != 'S [Height] "Height"' or info["bpp"] != 2:
            fail(f"topography {tid}: first image {info['channel']} bpp {info['bpp']}")
        n = info["rows"] * info["cols"]
        if info["length"] != 2 * n or info["offset"] != info["header_length"] \
                or info["offset"] + info["length"] > len(buf):
            fail(f"topography {tid}: geometry {info}")
        if (info["cols"], info["rows"]) != (int(src["samps_per_line"]), int(src["number_of_lines"])):
            fail(f"topography {tid}: dims differ from pin")
        if regime(info) != src["series"]:
            fail(f"topography {tid}: regime {regime(info)} != {src['series']}")
        raw = buf[info["offset"] : info["offset"] + info["length"]]
        vals = array("h")
        vals.frombytes(raw)
        if sys.byteorder == "big":
            vals.byteswap()
        hist: dict[int, int] = {}
        for v in vals:
            hist[v] = hist.get(v, 0) + 1
        vmin, vmax = min(hist), max(hist)
        lo_frac = hist[vmin] / n
        hi_frac = hist[vmax] / n
        cols = info["cols"]
        zeroed = 0
        for r0 in range(0, n, cols):
            row_sum = sum(vals[r0 : r0 + cols])
            if abs(row_sum) < cols:  # |row mean| < 1 code
                zeroed += 1
        row_means_zero = zeroed * 10 > info["rows"] * 9
        mode_count = max(hist.values())
        if len(hist) < MIN_DISTINCT or mode_count / n > MAX_MODE_FRACTION:
            fail(f"topography {tid}: degenerate ({len(hist)} distinct, mode fraction {mode_count / n:.3f})")
        if lo_frac > MAX_RAIL_FRACTION or hi_frac > MAX_RAIL_FRACTION:
            expected_dropped[tid] = (hist[vmin], hist[vmax])
            if tid in by_topo:
                fail(f"topography {tid}: saturated map present in output")
            continue
        row = by_topo.get(tid)
        if row is None:
            fail(f"topography {tid}: missing from index")
        if row["series_id"] != SERIES[src["series"]]:
            fail(f"topography {tid}: series {row['series_id']}")
        sample = (data_root / row["sample_path"]).read_bytes()
        if sample != raw:
            fail(f"topography {tid}: sample bytes differ from source Height image")
        sha = hashlib.sha256(sample).hexdigest()
        if sha in shas:
            fail(f"topography {tid}: duplicate sample content")
        shas.add(sha)
        checks = {
            "sample_size_bytes": len(sample), "value_count": n, "sha256": sha, "min": min(hist), "max": max(hist),
            "distinct_codes": len(hist), "rail_low_count": hist[vmin], "rail_high_count": hist[vmax],
            "zeroed_rows": zeroed, "row_means_zero": row_means_zero,
            "shape": [info["rows"], info["cols"]], "source_md5": src["md5"], "nanoscope_version": info["version"],
        }
        for k, v in checks.items():
            if row.get(k) != v:
                fail(f"topography {tid}: index {k}={row.get(k)!r} != recomputed {v!r}")
        per_series.setdefault(row["series_id"], []).append(len(sample))
    extra = set(by_topo) - {int(s["topography_id"]) for s in sources}
    if extra:
        fail(f"index has unpinned topographies {sorted(extra)}")
    stats = json.loads(Path(args.stats).read_text(encoding="utf-8"))
    recorded = {d["topography_id"]: (d["rail_low_count"], d["rail_high_count"]) for d in stats["dropped_saturated"]}
    if recorded != expected_dropped:
        fail(f"dropped set in ingest_stats {recorded} differs from recomputed saturation rule {expected_dropped}")
    manifest = tomllib.loads((recipe / "manifest.toml").read_text(encoding="utf-8"))
    for s in manifest["series"]:
        got = per_series.get(s["id"], [])
        if s["sample_count"] != len(got) or s["total_size_bytes"] != sum(got):
            fail(f"manifest {s['id']}: {s['sample_count']}/{s['total_size_bytes']} != realized {len(got)}/{sum(got)}")
        print(f"series {s['id']}: {len(got)} samples, {sum(got)} bytes")
    print(f"verified {len(index_rows)} samples from {len(sources)} pinned files; dropped saturated {sorted(expected_dropped)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
