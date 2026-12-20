#!/usr/bin/env python3
"""Independent verifier for contact_engineering_nanoscope_v9_zsensor_height_codes_i32.

Re-derives every sample from the downloaded prefixes without importing
nanoscope_zsensor.py: the header is scanned with byte-level regular
expressions on the first "\\*Ciao image list" block, values are decoded with
struct (not array), and the saturation and degeneracy rules are recomputed
for every pinned file.  Checks: pinned prefix length and 96 KiB SHA-256, the
recorded HTTP 206 Content-Range/ETag, version 9.x/10.x, first image is the
4-byte ZSensor "Height Sensor" channel with Data length == lines*samps*4 at
the header length, regime markers match the pinned series, sample bytes
equal the source image bytes, index fields and statistics, unique content,
non-constant output, the dropped set, and the manifest's per-series
sample_count and total_size_bytes.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import struct
import sys
import tomllib
from pathlib import Path

DATASET_ID = "contact_engineering_nanoscope_v9_zsensor_height_codes_i32"
SERIES = {
    "capture": "zsensor_capture_height_codes_i32",
    "offline_planefit": "zsensor_offline_planefit_height_codes_i32",
}
MAX_RAIL_FRACTION = 0.01
MIN_DISTINCT = 1024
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
    if not re.fullmatch(r"0x(09|10)[0-9a-fA-F]{6}", version):
        fail(f"version {version}")
    hlen = int(field(head, rb"Data length"))  # first occurrence = File list
    start = head.find(b"\\*Ciao image list")
    if start < 0:
        fail("no image section")
    nxt = head.find(b"\\*", start + 3)
    block = head[start : nxt if nxt > 0 else len(head)]
    return {
        "version": version,
        "header_length": hlen,
        "channel": field(block, rb"@2:Image Data").decode("latin-1"),
        "bpp": int(field(block, rb"Bytes/pixel")),
        "offset": int(field(block, rb"Data offset")),
        "length": int(field(block, rb"Data length")),
        "cols": int(field(block, rb"Samps/line")),
        "rows": int(field(block, rb"Number of lines")),
        "zscale": field(block, rb"@2:Z scale").decode("latin-1"),
        "offline": field(block, rb"Offline planefit").decode(),
        "planefit": field(block, rb"Plane fit").decode(),
    }


def regime(info: dict) -> str:
    m = re.fullmatch(r"V \[Sens\. ZsensSens\] \(([-+0-9.eE]+) V/LSB\)\s+([-+0-9.eE]+) V", info["zscale"])
    if not m:
        fail(f"Z scale {info['zscale']!r}")
    hard, soft = float(m.group(1)), float(m.group(2))
    full = abs(soft - hard * 2.0**32) <= 1e-3 * soft
    parts = info["planefit"].split()
    if info["offline"] == "None" and parts == ["0", "0", "0", "5"] and full:
        return "capture"
    if info["offline"] == "Full" and parts[-1:] == ["2"] and not full:
        return "offline_planefit"
    return "unclassified"


def http_ok(path: Path, src: dict) -> None:
    text = path.read_text(encoding="latin-1")
    blocks = [b for b in re.split(r"\r?\n\r?\n", text) if b.strip().startswith("HTTP/")]
    if not blocks:
        fail(f"{path.name}: no HTTP headers")
    last = blocks[-1]
    if not re.match(r"HTTP/\S+ 206\b", last.strip()):
        fail(f"{path.name}: not a 206 response")
    cr = re.search(r"^content-range:\s*(.+?)\s*$", last, re.M | re.I)
    et = re.search(r"^etag:\s*\"?([^\"\r\n]+)\"?\s*$", last, re.M | re.I)
    want = f"bytes 0-{int(src['prefix_bytes']) - 1}/{src['file_size_bytes']}"
    if not cr or cr.group(1) != want:
        fail(f"{path.name}: Content-Range {cr.group(1) if cr else None!r} != {want!r}")
    if not et or et.group(1) != src["s3_etag"]:
        fail(f"{path.name}: ETag mismatch")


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
        if r["dataset_id"] != DATASET_ID or r["numeric_kind"] != "int" or r["bit_width"] != 32 \
                or r["endianness"] != "little" or r["element_size_bytes"] != 4:
            fail(f"bad type fields in {r['sample_path']}")
        if not (data_root / r["sample_path"]).is_file() or r["sample_path"].startswith("/"):
            fail(f"sample_path {r['sample_path']} not a file relative to DATA_DIR")
        if r["topography_id"] in by_topo:
            fail(f"duplicate index topography {r['topography_id']}")
        by_topo[r["topography_id"]] = r
    expected_dropped: dict[int, tuple[int, int]] = {}
    shas = set()
    per_series: dict[str, list[int]] = {}
    for src in sources:
        tid = int(src["topography_id"])
        safe = re.sub(r"[^A-Za-z0-9._-]", "_", src["filename"])
        base = Path(args.downloads) / f"{tid}_{safe}"
        buf = base.with_name(base.name + ".prefix").read_bytes()
        http_ok(base.with_name(base.name + ".http"), src)
        if len(buf) != int(src["prefix_bytes"]) or hashlib.sha256(buf[:98304]).hexdigest() != src["head_sha256"]:
            fail(f"topography {tid}: prefix length/head hash differs from pin")
        info = first_image(buf)
        if info["version"] != src["version"]:
            fail(f"topography {tid}: version {info['version']}")
        if info["channel"] != 'S [ZSensor] "Height Sensor"' or info["bpp"] != 4:
            fail(f"topography {tid}: first image {info['channel']} bpp {info['bpp']}")
        n = info["rows"] * info["cols"]
        if info["length"] != 4 * n or info["offset"] != info["header_length"] or info["offset"] + info["length"] != len(buf):
            fail(f"topography {tid}: geometry {info}")
        if (info["cols"], info["rows"]) != (int(src["samps_per_line"]), int(src["number_of_lines"])):
            fail(f"topography {tid}: dims differ from pin")
        if regime(info) != src["series"]:
            fail(f"topography {tid}: regime {regime(info)} != {src['series']}")
        raw = buf[info["offset"] : info["offset"] + info["length"]]
        vals = struct.unpack(f"<{n}i", raw)
        hist: dict[int, int] = {}
        for v in vals:
            hist[v] = hist.get(v, 0) + 1
        vmin, vmax = min(hist), max(hist)
        mode_count = max(hist.values())
        if vmin == vmax or len(hist) < MIN_DISTINCT or mode_count / n > MAX_MODE_FRACTION:
            fail(f"topography {tid}: degenerate ({len(hist)} distinct, mode fraction {mode_count / n:.3f})")
        if hist[vmin] / n > MAX_RAIL_FRACTION or hist[vmax] / n > MAX_RAIL_FRACTION:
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
            fail(f"topography {tid}: sample bytes differ from source ZSensor image")
        sha = hashlib.sha256(sample).hexdigest()
        if sha in shas:
            fail(f"topography {tid}: duplicate sample content")
        shas.add(sha)
        rails = sum(hist.get(r, 0) for r in (-2147483648, -2147483647, 2147483647))
        checks = {
            "sample_size_bytes": len(sample), "value_count": n, "sha256": sha, "min": vmin, "max": vmax,
            "distinct_codes": len(hist), "rail_low_count": hist[vmin], "rail_high_count": hist[vmax],
            "int32_rail_count": rails, "shape": [info["rows"], info["cols"]],
            "source_s3_etag": src["s3_etag"], "nanoscope_version": info["version"],
            "publication_id": int(src["publication_id"]), "doi": src["doi"],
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
        if not got:
            fail(f"series {s['id']} is empty")
        if s["sample_count"] != len(got) or s["total_size_bytes"] != sum(got):
            fail(f"manifest {s['id']}: {s['sample_count']}/{s['total_size_bytes']} != realized {len(got)}/{sum(got)}")
        print(f"series {s['id']}: {len(got)} samples, {sum(got)} bytes")
    if set(per_series) != {s["id"] for s in manifest["series"]}:
        fail(f"realized series {sorted(per_series)} differ from manifest")
    print(f"verified {len(index_rows)} samples from {len(sources)} pinned files; dropped saturated {sorted(expected_dropped)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
