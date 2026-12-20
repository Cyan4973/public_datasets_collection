#!/usr/bin/env python3
"""Independently re-derive and check every polygon-vertex x sample.

Uses its own compact explicit-VR-LE element walker (not ann_dicom.py) to locate
AnnotationGroupSequence -> item -> PointCoordinatesData, re-reads the
interleaved float32 pairs with struct, and byte-compares the even-index values
with the built sample. Also re-checks the integer pixel lattice, finiteness,
matrix range, non-degeneracy, index fields and manifest totals.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import struct
import sys
import tomllib
from pathlib import Path

DATASET_ID = "idc_pancancer_nuclei_seg_ann_polygon_x_f32"
SERIES_ID = "pancancer_nuclei_polygon_vertex_x_f32"
LONG = {b"OB", b"OD", b"OF", b"OL", b"OV", b"OW", b"SQ", b"SV", b"UC", b"UN", b"UR", b"UT", b"UV"}
UNDEF = 0xFFFFFFFF


def walk(buf, pos, end, want_item_end):
    """Yield (group, elem, vr, value_pos, value_len, items) for one dataset level."""
    while pos < end:
        g, e = struct.unpack_from("<HH", buf, pos)
        if g == 0xFFFE:
            if e == 0xE00D and want_item_end:
                return pos + 8
            raise ValueError(f"unexpected delimiter at {pos}")
        vr = buf[pos + 4 : pos + 6]
        if vr in LONG:
            ln = struct.unpack_from("<I", buf, pos + 8)[0]
            vp = pos + 12
        else:
            ln = struct.unpack_from("<H", buf, pos + 6)[0]
            vp = pos + 8
        if vr == b"SQ":
            items = []
            p = vp
            send = end if ln == UNDEF else vp + ln
            while True:
                if ln != UNDEF and p == send:
                    break
                ig, ie, il = struct.unpack_from("<HHI", buf, p)
                if (ig, ie) == (0xFFFE, 0xE0DD):
                    p += 8
                    break
                if (ig, ie) != (0xFFFE, 0xE000):
                    raise ValueError("bad item")
                if il == UNDEF:
                    start = p + 8
                    p = yield_level_end(buf, start, send, True)
                    items.append((start, p - 8))
                else:
                    items.append((p + 8, p + 8 + il))
                    p = p + 8 + il
            yield (g, e, vr, vp, p - vp, items)
            pos = p
            continue
        if ln == UNDEF:
            raise ValueError("undefined length non-SQ")
        yield (g, e, vr, vp, ln, None)
        pos = vp + ln
    if want_item_end:
        raise ValueError("missing item delimiter")
    return pos


def yield_level_end(buf, pos, end, want_item_end):
    gen = walk(buf, pos, end, want_item_end)
    while True:
        try:
            next(gen)
        except StopIteration as stop:
            return stop.value


def level(buf, start, end, want_item_end=False):
    return {(g, e): (vr, vp, ln, items) for g, e, vr, vp, ln, items in walk(buf, start, end, want_item_end)}


def locate_point_coordinates(buf):
    if buf[128:132] != b"DICM":
        raise ValueError("not DICOM Part-10")
    pos = 132
    while struct.unpack_from("<H", buf, pos)[0] == 0x0002:
        vr = buf[pos + 4 : pos + 6]
        if vr in LONG:
            pos += 12 + struct.unpack_from("<I", buf, pos + 8)[0]
        else:
            pos += 8 + struct.unpack_from("<H", buf, pos + 6)[0]
    top = level(buf, pos, len(buf))
    vr, vp, ln, _ = top[(0x0008, 0x0060)]
    if bytes(buf[vp : vp + ln]).strip() != b"ANN":
        raise ValueError("not ANN")
    _, _, _, items = top[(0x006A, 0x0002)]
    if len(items) != 1:
        raise ValueError("expected one annotation group")
    grp = level(buf, items[0][0], items[0][1])
    if (0x0066, 0x0022) in grp:
        raise ValueError("double coordinates present")
    vr, vp, ln, _ = grp[(0x0066, 0x0016)]
    if vr != b"OF" or ln % 8:
        raise ValueError("bad PointCoordinatesData")
    gvr, gvp, gln, _ = grp[(0x0070, 0x0023)]
    if bytes(buf[gvp : gvp + gln]).strip() != b"POLYGON":
        raise ValueError("not POLYGON")
    return vp, ln


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--slides", required=True, type=Path)
    ap.add_argument("--manifest", required=True, type=Path)
    ap.add_argument("--data-root", required=True, type=Path)
    a = ap.parse_args()
    root = a.data_root
    manifest = tomllib.loads(a.manifest.read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or len(manifest["series"]) != 1:
        raise SystemExit("manifest must declare exactly the one primary series")
    series = series[0]
    with a.slides.open(newline="") as fh:
        slides = {s["slide_id"]: s for s in csv.DictReader(fh, delimiter="\t")}
    index_path = root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(rows) != len(slides) or {r["slide_id"] for r in rows} != set(slides):
        raise SystemExit("index rows do not match slides.tsv")
    series_dir = root / series["output_path"]
    on_disk = sorted(p.name for p in series_dir.iterdir())
    if on_disk != sorted(f"{sid}.bin" for sid in slides):
        raise SystemExit("sample directory content does not match slides.tsv")

    total_bytes = 0
    total_values = 0
    for r in rows:
        s = slides[r["slide_id"]]
        for key, want in (
            ("dataset_id", DATASET_ID),
            ("series_id", SERIES_ID),
            ("numeric_kind", "float"),
            ("float_format", "ieee754"),
            ("bit_width", 32),
            ("endianness", "little"),
            ("element_size_bytes", 4),
            ("sample_path", f"{series['output_path'].rstrip('/')}/{s['slide_id']}.bin"),
        ):
            if r.get(key) != want:
                raise SystemExit(f"{r['slide_id']}: index field {key}={r.get(key)!r}, expected {want!r}")
        src = root / "downloads" / DATASET_ID / f"{s['slide_id']}.dcm"
        buf = memoryview(src.read_bytes())
        if hashlib.sha256(buf).hexdigest() != s["sha256"]:
            raise SystemExit(f"{src}: source SHA-256 changed")
        vp, ln = locate_point_coordinates(buf)
        npair = ln // 8
        pairs = struct.unpack_from(f"<{2 * npair}f", buf, vp)
        xs = pairs[0::2]
        expect = struct.pack(f"<{npair}f", *xs)
        sample = (root / r["sample_path"]).read_bytes()
        if sample != expect:
            raise SystemExit(f"{r['slide_id']}: sample bytes differ from re-derived x half")
        if r["value_count"] != npair or r["sample_size_bytes"] != len(sample) or r["sha256"] != hashlib.sha256(sample).hexdigest():
            raise SystemExit(f"{r['slide_id']}: index count/size/sha mismatch")
        cols = int(s["matrix_columns"])
        lo = math.inf
        hi = -math.inf
        for v in xs:
            if not math.isfinite(v) or v != math.floor(v) or v < 0 or v > cols:
                raise SystemExit(f"{r['slide_id']}: x value {v!r} breaks the finite integer [0, {cols}] policy")
        lo, hi = min(xs), max(xs)
        if r["min"] != lo or r["max"] != hi:
            raise SystemExit(f"{r['slide_id']}: index min/max mismatch")
        if hi - lo < 1000 or len(set(xs[:200000])) < 500:
            raise SystemExit(f"{r['slide_id']}: degenerate x series")
        steps = sorted(abs(xs[i + 1] - xs[i]) for i in range(0, min(npair - 1, 100000)))
        if steps[len(steps) // 2] > 4:
            raise SystemExit(f"{r['slide_id']}: median vertex step {steps[len(steps) // 2]} is not contour-like")
        total_bytes += len(sample)
        total_values += npair
        print(f"ok {s['collection']} {s['slide_id']} values={npair} x={lo:.0f}..{hi:.0f}", flush=True)

    if series["sample_count"] != len(rows) or series["total_size_bytes"] != total_bytes:
        raise SystemExit(
            f"manifest totals {series['sample_count']}/{series['total_size_bytes']} != realized {len(rows)}/{total_bytes}"
        )
    if total_bytes > 1_000_000_000:
        raise SystemExit("primary output above 1 GB cap")
    print(json.dumps({"verify": "ok", "samples": len(rows), "values": total_values, "bytes": total_bytes}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
