#!/usr/bin/env python3
"""Independent verification of the MIM RTSTRUCT contour-x samples.

Re-derivation does not use the build's sequence walker: it locates every
ContourData (3006,0050) and NumberOfContourPoints (3006,0046) element by a raw
tag scan of the DICOM bytes (implicit or explicit VR LE), parses the DS text
with its own token regex, takes every third value starting at 0 (x), and
byte-compares the float64 LE result with each emitted sample. It then
re-checks structure (count divisible by 3, per-contour point counts, and either
constant z or a least-squares plane fit with residual <= 0.006 mm and tilt
<= 10 deg per contour), the 0.001 mm lattice, non-degeneracy, duplicates, the index
(min/max from the stored float64), ingest stats, floors and manifest totals.

Contour-copy accounting is recomputed from the same raw scan: each contour is
keyed by sha1 of its packed float64 (x, y, z) values; the dataset-level
redundant x-value count (contours whose key already occurred in an
earlier-ordinal sample), every per-sample exact_copy_value_share and every
within-study pair share must equal the build's numbers, and the redundant count
must not exceed MAX_REDUNDANT_SHARE of all values.
"""
from __future__ import annotations

import argparse
import collections
import csv
import hashlib
import json
import math
import re
import struct
import tomllib
import zipfile
from pathlib import Path

DATASET_ID = "tcia_pancreatic_ct_cbct_seg_mim_rtstruct_contour_x_f64"
SERIES_ID = "mim_rtstruct_contour_x_f64"
EXPECTED_SAMPLES = 130
DS_CHARS = re.compile(rb"^[0-9+\-.eE\\ \x00]*$")
IS_CHARS = re.compile(rb"^[0-9+\- \x00]*$")
TOKEN = re.compile(r"^-?\d+(?:\.\d{1,3})?$")
REQUIRED_KEYS = {"dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
                 "element_size_bytes", "sample_size_bytes", "value_count", "float_format"}
MIN_DISTINCT = 50
MAX_REDUNDANT_SHARE = 0.10


def fail(msg: str) -> None:
    raise SystemExit(f"FATAL: {msg}")


def transfer_syntax(data: bytes) -> str:
    if data[128:132] != b"DICM":
        fail("missing DICM preamble")
    i = data.find(b"\x02\x00\x10\x00UI", 132)
    if i < 0 or i > 2048:
        fail("TransferSyntaxUID not found in meta header")
    (ln,) = struct.unpack_from("<H", data, i + 6)
    return data[i + 8:i + 8 + ln].decode("ascii").rstrip("\x00 ")


def scan(data: bytes, tag: bytes, explicit: bool, vr: bytes, charset) -> list[bytes]:
    out = []
    start = 132
    while True:
        i = data.find(tag, start)
        if i < 0:
            return out
        if explicit:
            if data[i + 4:i + 6] != vr:
                start = i + 1
                continue
            (ln,) = struct.unpack_from("<H", data, i + 6)
        else:
            (ln,) = struct.unpack_from("<I", data, i + 4)
        v0 = i + 8
        if ln == 0xFFFFFFFF or v0 + ln > len(data):
            start = i + 1
            continue
        val = data[v0:v0 + ln]
        if not charset.match(val):
            start = i + 1
            continue
        out.append(val)
        start = v0 + ln


def rederive(data: bytes) -> tuple[list[float], int, int, list[tuple[bytes, int]]]:
    ts = transfer_syntax(data)
    if ts == "1.2.840.10008.1.2":
        explicit = False
    elif ts == "1.2.840.10008.1.2.1":
        explicit = True
    else:
        fail(f"unsupported transfer syntax {ts}")
    if b"MIM Software Inc." not in data[:8192]:
        fail("Manufacturer 'MIM Software Inc.' not found in the dataset header")
    cdata = scan(data, b"\x06\x30\x50\x00", explicit, b"DS", DS_CHARS)
    npts = scan(data, b"\x06\x30\x46\x00", explicit, b"IS", IS_CHARS)
    if not cdata or len(cdata) != len(npts):
        fail(f"ContourData count {len(cdata)} != NumberOfContourPoints count {len(npts)}")
    xs: list[float] = []
    oblique = 0
    ckeys: list[tuple[bytes, int]] = []
    for raw, nraw in zip(cdata, npts):
        parts = [p.strip(" \x00") for p in raw.decode("ascii").split("\\")]
        for p in parts:
            if not TOKEN.match(p):
                fail(f"DS token {p!r} outside the <=3-decimal convention")
        cv = [float(p) for p in parts]
        n = int(nraw.decode("ascii").strip(" \x00"))
        if len(cv) % 3 or len(cv) != 3 * n:
            fail(f"contour has {len(cv)} values for NumberOfContourPoints={n}")
        if any(not math.isfinite(v) for v in cv):
            fail("non-finite coordinate")
        if len(set(cv[2::3])) != 1:
            oblique += 1
            resid, tilt = lsq_plane(cv)
            if resid > 0.006 or tilt > 10.0:
                fail(f"contour not near-axial planar (z residual {resid:.4f} mm, tilt {tilt:.2f} deg)")
        xs.extend(cv[0::3])
        ckeys.append((hashlib.sha1(struct.pack(f"<{len(cv)}d", *cv)).digest(), n))
    return xs, len(cdata), oblique, ckeys


def lsq_plane(cv: list[float]) -> tuple[float, float]:
    """Least-squares fit z = a + b*x + c*y (centred); return (max |z residual|
    in mm, tilt of the fitted plane from axial in degrees). A contour whose
    x/y are collinear cannot define a tilted plane and is rejected."""
    xs, ys, zs = cv[0::3], cv[1::3], cv[2::3]
    n = len(xs)
    mx, my, mz = sum(xs) / n, sum(ys) / n, sum(zs) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    syy = sum((y - my) ** 2 for y in ys)
    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    sxz = sum((x - mx) * (z - mz) for x, z in zip(xs, zs))
    syz = sum((y - my) * (z - mz) for y, z in zip(ys, zs))
    det = sxx * syy - sxy * sxy
    if abs(det) < 1e-9:
        fail("z varies along a contour whose x/y are collinear")
    b = (sxz * syy - syz * sxy) / det
    c = (syz * sxx - sxz * sxy) / det
    resid = max(abs((z - mz) - b * (x - mx) - c * (y - my)) for x, y, z in zip(xs, ys, zs))
    tilt = math.degrees(math.atan(math.hypot(b, c)))
    return resid, tilt


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pins", required=True)
    ap.add_argument("--zip-dir", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--manifest", required=True)
    args = ap.parse_args()
    root = Path(args.data_root)
    with open(args.pins, encoding="utf-8", newline="") as fh:
        pins = list(csv.DictReader(fh, delimiter="\t"))
    if len(pins) != EXPECTED_SAMPLES:
        fail(f"pins={len(pins)}")
    index_path = root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(rows) != len(pins):
        fail(f"index rows {len(rows)} != pins {len(pins)}")
    samples_dir = root / "samples" / DATASET_ID / SERIES_ID
    expected_files = set()
    total_bytes = total_values = 0
    counts = []
    min_distinct = None
    all_ckeys: dict[str, list[tuple[bytes, int]]] = {}
    for pin, row in zip(pins, rows):
        missing = REQUIRED_KEYS - set(row)
        if missing:
            fail(f"index row missing {sorted(missing)}")
        if (row["dataset_id"], row["series_id"], row["numeric_kind"], row["bit_width"], row["endianness"],
                row["element_size_bytes"], row["float_format"]) != (DATASET_ID, SERIES_ID, "float", 64, "little", 8, "ieee754"):
            fail(f"bad type fields in {row['sample_path']}")
        if row["source_series_instance_uid"] != pin["series_instance_uid"]:
            fail(f"index order/uid mismatch at ordinal {pin['ordinal']}")
        if row["sample_path"] != f"samples/{DATASET_ID}/{SERIES_ID}/rtstruct_{pin['ordinal']}.bin":
            fail(f"unexpected sample_path {row['sample_path']}")
        zpath = Path(args.zip_dir) / f"{pin['ordinal']}_{pin['series_instance_uid']}.zip"
        with zipfile.ZipFile(zpath) as zf:
            dcm = [m for m in zf.infolist() if m.filename.lower().endswith(".dcm")]
            if len(dcm) != 1:
                fail(f"{zpath.name}: {len(dcm)} DICOM members")
            data = zf.read(dcm[0])
        if len(data) != int(pin["file_size"]):
            fail(f"{zpath.name}: DICOM size changed")
        dsha = hashlib.sha256(data).hexdigest()
        if not pin["dicom_sha256"]:
            fail(f"{zpath.name}: pin has no DICOM sha256 (all 130 are pinned)")
        if dsha != pin["dicom_sha256"]:
            fail(f"{zpath.name}: DICOM sha256 differs from pin")
        if row.get("source_dicom_sha256") != dsha:
            fail(f"{zpath.name}: index source_dicom_sha256 mismatch")
        xs, ncontours, oblique, ckeys = rederive(data)
        all_ckeys[pin["ordinal"]] = ckeys
        expect = struct.pack(f"<{len(xs)}d", *xs)
        spath = root / row["sample_path"]
        actual = spath.read_bytes()
        if actual != expect:
            fail(f"{row['sample_path']}: bytes differ from independent re-derivation")
        stored = struct.unpack(f"<{len(actual) // 8}d", actual)
        distinct = len(set(stored))
        if (row["value_count"] != len(stored) or row["sample_size_bytes"] != len(actual)
                or row["contour_count"] != ncontours or row["sha256"] != hashlib.sha256(actual).hexdigest()
                or row["min_value"] != min(stored) or row["max_value"] != max(stored)
                or row["distinct_value_count"] != distinct or row["oblique_contour_count"] != oblique):
            fail(f"{row['sample_path']}: index metadata mismatch")
        rc = row.get("roi_x_value_counts")
        if not isinstance(rc, dict) or sum(rc.values()) != len(stored):
            fail(f"{row['sample_path']}: roi_x_value_counts missing or not summing to value_count")
        for k in ("plane_normal_median_x", "plane_normal_median_y", "plane_normal_max_abs_x", "plane_normal_max_abs_y"):
            if not isinstance(row.get(k), (int, float)) or abs(row[k]) > math.sin(math.radians(10.0)) + 1e-9:
                fail(f"{row['sample_path']}: bad {k}")
        if distinct < MIN_DISTINCT:
            fail(f"{row['sample_path']}: degenerate sample ({distinct} distinct x values)")
        for v in stored:
            if abs(v) > 1000.0:
                fail(f"{row['sample_path']}: x {v} outside +-1000 mm")
            if abs(v * 1000.0 - round(v * 1000.0)) > 1e-6:
                fail(f"{row['sample_path']}: x {v!r} off the 0.001 mm lattice")
        min_distinct = distinct if min_distinct is None else min(min_distinct, distinct)
        expected_files.add(spath.name)
        counts.append(len(stored))
        total_values += len(stored)
        total_bytes += len(actual)
    present = {p.name for p in samples_dir.iterdir()}
    if present != expected_files:
        fail(f"sample directory mismatch: extra={sorted(present - expected_files)[:5]} missing={sorted(expected_files - present)[:5]}")
    hashes = [r["sha256"] for r in rows]
    if len(set(hashes)) != len(hashes):
        fail("duplicate samples")
    counts.sort()
    median = counts[len(counts) // 2] if len(counts) % 2 else (counts[len(counts) // 2 - 1] + counts[len(counts) // 2]) / 2
    if median < 1000 or total_values < 10000:
        fail(f"below floor: median={median} total={total_values}")
    stats = json.loads((root / "filtered" / DATASET_ID / "ingest_stats.json").read_text(encoding="utf-8"))
    if stats["sample_count"] != len(rows) or stats["total_values"] != total_values or stats["total_size_bytes"] != total_bytes:
        fail("ingest_stats mismatch")
    # contour-copy accounting, independent of the build's walker
    owners: dict[bytes, set] = collections.defaultdict(set)
    for o, ck in all_ckeys.items():
        for h, _n in ck:
            owners[h].add(o)
    seen: set = set()
    redundant = 0
    over_half = 0
    for pin, row in zip(pins, rows):
        ck = all_ckeys[pin["ordinal"]]
        redundant += sum(n for h, n in ck if h in seen)
        seen.update(h for h, _n in ck)
        copied = sum(n for h, n in ck if len(owners[h]) > 1)
        if row.get("exact_copy_x_values") != copied or row.get("exact_copy_value_share") != round(copied / row["value_count"], 6):
            fail(f"{row['sample_path']}: exact_copy_value_share mismatch (independent {copied})")
        over_half += copied / row["value_count"] > 0.5
    if stats.get("exact_contour_redundant_x_values") != redundant:
        fail(f"exact_contour_redundant_x_values {stats.get('exact_contour_redundant_x_values')} != independent {redundant}")
    if sum(stats["exact_contour_redundant_x_values_by_roi"].values()) != redundant:
        fail("redundant-by-ROI breakdown does not sum to the redundant count")
    if redundant > MAX_REDUNDANT_SHARE * total_values:
        fail(f"exact-contour redundancy {redundant}/{total_values} exceeds {MAX_REDUNDANT_SHARE:.0%}")
    if len(stats.get("samples_exact_copy_share_over_50pct", {})) != over_half:
        fail("samples_exact_copy_share_over_50pct mismatch")
    if sum(stats["x_values_by_roi_name"].values()) != total_values:
        fail("x_values_by_roi_name does not sum to total values")
    vcount = {p["ordinal"]: r["value_count"] for p, r in zip(pins, rows)}
    by_study: dict[str, list[str]] = collections.defaultdict(list)
    for pin in pins:
        by_study[pin["study_instance_uid"]].append(pin["ordinal"])
    expect_pairs = {}
    for ords in by_study.values():
        ords.sort()
        for i, a in enumerate(ords):
            for b in ords[i + 1:]:
                small, other = (a, b) if vcount[a] <= vcount[b] else (b, a)
                oh = {h for h, _n in all_ckeys[other]}
                expect_pairs[(a, b)] = sum(n for h, n in all_ckeys[small] if h in oh)
    got_pairs = {(p["a"], p["b"]): p["smaller_exact_copy_x_values"] for p in stats["within_study_pair_overlaps"]}
    if got_pairs != expect_pairs:
        fail("within-study pair exact-copy counts differ from independent recomputation")
    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or len(manifest["series"]) != 1:
        fail("manifest must declare exactly the one primary series")
    if series[0]["sample_count"] != len(rows) or series[0]["total_size_bytes"] != total_bytes:
        fail(f"manifest totals {series[0]['sample_count']}/{series[0]['total_size_bytes']} != realized {len(rows)}/{total_bytes}")
    print(json.dumps({"verify": "ok", "samples": len(rows), "values": total_values, "bytes": total_bytes,
                      "median_values": median, "min_values": counts[0], "max_values": counts[-1],
                      "min_distinct_x": min_distinct, "exact_contour_redundant_x_values": redundant,
                      "exact_contour_redundant_share": round(redundant / total_values, 6),
                      "samples_exact_copy_share_over_50pct": over_half,
                      "within_study_pairs": len(expect_pairs)}, sort_keys=True))


if __name__ == "__main__":
    main()
