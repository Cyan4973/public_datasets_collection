#!/usr/bin/env python3
"""ACTRIS Cloudnet LAPI WIBS-5/NEO raw HDF5 files -> per-particle float64 series.

Commands (all standard library; network I/O is done by curl in download.sh):

  selftest                                synthetic HDF5 round trip + negative cases
  discover    --listing L --out TSV       authoring-time file selection (discover.sh)
  check-sources --sources TSV             SHA-256 pin of sources.tsv
  check-listing --sources TSV --listing L every pin still present, unchanged
  check-files --sources TSV --dir D       full structural + value validation
  build       --sources TSV --data-root R emit samples + index + ingest stats

HDF5 decoding reuses the repository reader
datasets/dandi_001076_zebrafish_calcium_fluorescence_f32/scripts/nwb_hdf5.py
(imported, not copied).  The two emitted datasets, /NEO/ParticleData/Size_um and
/NEO/ParticleData/Asphericity, must be rank-1 H5T_IEEE_F64LE, chunked with a v1
raw-data chunk B-tree, and carry NO filter pipeline; anything else is fatal.
The emitted bytes are the logical dataset bytes, unchanged.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import argparse  # noqa: E402
import collections  # noqa: E402
import hashlib  # noqa: E402
import json  # noqa: E402
import math  # noqa: E402
import os  # noqa: E402
import random  # noqa: E402
import struct  # noqa: E402
from pathlib import Path  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[3]
READER_DIR = REPO_ROOT / "datasets" / "dandi_001076_zebrafish_calcium_fluorescence_f32" / "scripts"
sys.path.insert(0, str(READER_DIR))
import nwb_hdf5 as H  # noqa: E402

DATASET_ID = "cloudnet_lapi_wibs5_bioaerosol_particle_size_asphericity_f64"
INSTRUMENT_UUID = "43291806-c31c-4a99-8316-9ae7f410ca28"
INSTRUMENT_PID = "https://hdl.handle.net/21.12132/3.43291806c31c4a99"
INSTRUMENT_ID = "wibs-5"
SITES = ("villum", "mt-helmos")
DAY_STRIDE = 6
SOURCES_HEADER = ["site", "date", "uuid", "filename", "size", "md5"]
# SHA-256 of sources.tsv as written by discover.sh on 2026-12-23.
SOURCES_SHA256 = "c6dae324196fbc4fa520778884754682a6263568f57b2f7fabd4d3dca1c8a21c"

MIN_PARTICLES = 1000
MAX_DEGENERATE_FRACTION = 0.05
SIZE_MIN, SIZE_MAX = 0.40, 100.0  # instrument limits: Size Low Limit 0.49, Size High Limit 50
ASPH_MIN, ASPH_MAX = 0.0, 100.0
NAN_BITS = 0xFFF8000000000000  # the instrument's Asphericity "no shape" NaN
# Null particle record: Size_um, Asphericity and NF_Sizer_Relative_Peak all hold
# this NaN pattern in the same row (248 of 7,882,758 rows in the pinned files,
# in 58 files at both sites).  Kept in place; see check_values.
NULL_BITS = 0x7FFFFFFFFFFFFFFF

SERIES = (
    ("wibs5_particle_size_um_f64", "Size_um"),
    ("wibs5_particle_asphericity_f64", "Asphericity"),
)
PARTICLE_GROUP = "/NEO/ParticleData"

# H5T_IEEE_F64LE datatype message: class 1 v1, LE, sign bit 63, size 8,
# offset 0, precision 64, exponent at bit 52 size 11, mantissa 0..52, bias 1023.
H5T_IEEE_F64LE = bytes.fromhex("11203f000800000000004000340b0034ff030000")

# Instrument sizing/shape calibration attributes on /NEO, identical in the
# probed Villum (2024-03-29) and Mt Helmos (2024-11-28) files.  Build requires
# every emitted file to carry exactly this set.
PINNED_CALIBRATION = {
    "SizingCalculationParams.preSize": "1.4E-7",
    "SizingCalculationParams.StitchExp 0": "30",
    "SizingCalculationParams.StitchExp 1": "-30",
    "SizingCalculationParams.StitchExp 2": "30",
    "SizingCalculationParams.SectionGain 0": "0.7613",
    "SizingCalculationParams.SectionGain 1": "2.3588",
    "SizingCalculationParams.SectionGain 2": "5.1182",
    "SizingCalculationParams.SectionGain 3": "3.8495",
    "SizingCalculationParams.SectionExp 0": "0.1735",
    "SizingCalculationParams.SectionExp 1": "0.4725",
    "SizingCalculationParams.SectionExp 2": "0.8518",
    "SizingCalculationParams.SectionExp 3": "0.5409",
    "ShapeDetectorParams.ShapeScaling_0": "1.161832800691",
    "ShapeDetectorParams.ShapeScaling_1": "0.8498359434859",
    "ShapeDetectorParams.ShapeScaling_2": "1.09908950233",
    "ShapeDetectorParams.ShapeScaling_3": "0.9214848754894",
}
CALIBRATION_PREFIXES = ("SizingCalculationParams.", "InverseSizingCalculationParams.", "ShapeDetectorParams.")


# ---------------------------------------------------------------- sources
def read_sources(path: Path) -> list[dict[str, str]]:
    lines = path.read_text().splitlines()
    if not lines or lines[0].split("\t") != SOURCES_HEADER:
        raise SystemExit(f"FATAL: {path}: bad header")
    rows = []
    for line in lines[1:]:
        parts = line.split("\t")
        if len(parts) != len(SOURCES_HEADER):
            raise SystemExit(f"FATAL: {path}: bad row {line!r}")
        rows.append(dict(zip(SOURCES_HEADER, parts)))
    return rows


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def cmd_check_sources(args) -> int:
    got = sha256_file(Path(args.sources))
    if got != SOURCES_SHA256:
        raise SystemExit(f"FATAL: sources.tsv sha256 {got} != pinned {SOURCES_SHA256}")
    rows = read_sources(Path(args.sources))
    names = [r["filename"] for r in rows]
    if len(set(names)) != len(names) or len({r["uuid"] for r in rows}) != len(rows):
        raise SystemExit("FATAL: duplicate filename or uuid in sources.tsv")
    print(f"sources ok rows={len(rows)} bytes={sum(int(r['size']) for r in rows)}")
    return 0


def listing_ok(record: dict) -> bool:
    inst = record.get("instrument") or {}
    return (
        inst.get("uuid") == INSTRUMENT_UUID
        and inst.get("pid") == INSTRUMENT_PID
        and inst.get("instrumentId") == INSTRUMENT_ID
        and (record.get("site") or {}).get("id") in SITES
        and record.get("filename", "").endswith(".h5")
        and record.get("filename", "")[:8] == record.get("measurementDate", "").replace("-", "")
    )


def cmd_discover(args) -> int:
    records = json.loads(Path(args.listing).read_text())
    usable = [r for r in records if listing_ok(r) and r.get("status") == "uploaded" and int(r["size"]) > 0]
    rows = []
    for site in SITES:
        site_rows = [r for r in usable if r["site"]["id"] == site]
        days = sorted({r["measurementDate"] for r in site_rows})
        keep = set(days[::DAY_STRIDE])
        chosen = [r for r in site_rows if r["measurementDate"] in keep]
        print(f"discover site={site} days={len(days)} kept_days={len(keep)} files={len(chosen)} "
              f"bytes={sum(int(r['size']) for r in chosen)}", file=sys.stderr)
        rows += chosen
    rows.sort(key=lambda r: (r["measurementDate"], r["filename"]))
    with open(args.out, "w") as handle:
        handle.write("\t".join(SOURCES_HEADER) + "\n")
        for r in rows:
            handle.write("\t".join([r["site"]["id"], r["measurementDate"], r["uuid"], r["filename"],
                                    str(int(r["size"])), r["checksum"]]) + "\n")
    print(f"discover total files={len(rows)} bytes={sum(int(r['size']) for r in rows)} "
          f"sha256={sha256_file(Path(args.out))}", file=sys.stderr)
    return 0


def cmd_check_listing(args) -> int:
    rows = read_sources(Path(args.sources))
    records = {r["uuid"]: r for r in json.loads(Path(args.listing).read_text())}
    problems = []
    for row in rows:
        rec = records.get(row["uuid"])
        if rec is None:
            problems.append(f"{row['filename']}: uuid {row['uuid']} missing from listing")
            continue
        if not listing_ok(rec):
            problems.append(f"{row['filename']}: instrument/site/name mismatch")
        if rec.get("status") not in ("uploaded", "processed"):
            problems.append(f"{row['filename']}: status {rec.get('status')}")
        for key, want in (("filename", row["filename"]), ("measurementDate", row["date"]),
                          ("checksum", row["md5"]), ("size", row["size"])):
            if str(rec.get(key)) != want:
                problems.append(f"{row['filename']}: {key} {rec.get(key)!r} != pinned {want!r}")
        if rec.get("site", {}).get("id") != row["site"]:
            problems.append(f"{row['filename']}: site changed")
    if problems:
        for p in problems[:50]:
            print("listing mismatch:", p, file=sys.stderr)
        raise SystemExit(f"FATAL: {len(problems)} listing mismatches")
    print(f"listing ok pinned={len(rows)} listing_records={len(records)}")
    return 0


# ------------------------------------------------------------ HDF5 decode
def open_h5(path: Path, expected_size: int | None = None) -> H.H5File:
    return H.H5File(path.read_bytes(), expected_size)


def particle_links(h5: H.H5File) -> dict[str, int]:
    return h5.group_links(h5.resolve(PARTICLE_GROUP))


def neo_calibration(h5: H.H5File) -> dict[str, str]:
    attrs = h5.attributes(h5.messages(h5.resolve("/NEO")))
    return {k: v for k, v in attrs.items() if k.startswith(CALIBRATION_PREFIXES)}


def check_f64_layout(info: dict) -> tuple[int, int]:
    """Return (n, chunk) for a rank-1 unfiltered chunked H5T_IEEE_F64LE dataset."""
    shape = tuple(info["shape"])
    if len(shape) != 1:
        raise ValueError(f"expected rank-1 dataspace, got {shape}")
    dtype = bytes(info["datatype"])
    if dtype[: len(H5T_IEEE_F64LE)] != H5T_IEEE_F64LE or any(dtype[len(H5T_IEEE_F64LE):]):
        raise ValueError(f"dataset is not H5T_IEEE_F64LE: {dtype.hex()}")
    if info["filters"]:
        raise ValueError(f"unexpected filter pipeline {info['filters']}")
    if info.get("layout_class") != 2:
        raise ValueError(f"dataset is not chunked (layout class {info.get('layout_class')})")
    chunk = tuple(info["chunk_shape"])
    if len(chunk) != 1 or chunk[0] <= 0 or int(info["element_size"]) != 8:
        raise ValueError(f"unexpected chunk geometry {chunk} element={info['element_size']}")
    return shape[0], chunk[0]


def read_f64_1d(h5: H.H5File, address: int) -> bytes:
    """Logical little-endian float64 bytes: chunks sorted by offset, truncated to shape[0]."""
    info = h5.dataset(address)
    n, c = check_f64_layout(info)
    if n == 0:
        return b""
    chunks = sorted(h5.chunks(int(info["chunk_btree"]), 1), key=lambda e: e["offsets"])
    want = [(i, 0) for i in range(0, n, c)]
    got = [tuple(e["offsets"]) for e in chunks]
    if got != want:
        raise ValueError(f"chunk offsets {got[:6]}... != expected {want[:6]}... (n={n}, chunk={c})")
    parts = []
    for e in chunks:
        if int(e["filter_mask"]) != 0:
            raise ValueError("nonzero chunk filter mask")
        if int(e["stored_bytes"]) != c * 8:
            raise ValueError(f"chunk stored size {e['stored_bytes']} != {c * 8}")
        parts.append(h5.read(int(e["address"]), c * 8))
    return b"".join(parts)[: n * 8]


def check_values(dec: dict) -> dict:
    """Validate one file's rows; return per-series stats. Raises ValueError on any invalid value.

    Missing-value policy (identical in verify_wibs.py):
      * null row: Size_um, Asphericity and NF_Sizer_Relative_Peak all carry the
        bit pattern NULL_BITS (0x7fffffffffffffff).  Kept in place in both
        series.  NULL_BITS anywhere else, or a partially null row, is fatal.
      * otherwise Size_um is finite in [SIZE_MIN, SIZE_MAX]; Asphericity is
        finite in [ASPH_MIN, ASPH_MAX] or the instrument NaN NAN_BITS.
    """
    size_raw, asph_raw, peak_raw = dec["series"][SERIES[0][0]], dec["series"][SERIES[1][0]], dec["peak"]
    n = len(size_raw) // 8
    if len(asph_raw) // 8 != n or len(peak_raw) // 8 != n:
        raise ValueError("Size_um/Asphericity/peak length mismatch")
    sv, sb = struct.unpack(f"<{n}d", size_raw), struct.unpack(f"<{n}Q", size_raw)
    av, ab = struct.unpack(f"<{n}d", asph_raw), struct.unpack(f"<{n}Q", asph_raw)
    pb = struct.unpack(f"<{n}Q", peak_raw)
    size_finite, asph_finite = [], []
    null_rows = asph_nan = 0
    for i in range(n):
        if sb[i] == NULL_BITS:
            if ab[i] != NULL_BITS or pb[i] != NULL_BITS:
                raise ValueError(f"row {i}: partially null record (Asphericity {ab[i]:#018x}, peak {pb[i]:#018x})")
            null_rows += 1
            continue
        if ab[i] == NULL_BITS or pb[i] == NULL_BITS:
            raise ValueError(f"row {i}: null pattern outside a null record")
        v = sv[i]
        if not (SIZE_MIN <= v <= SIZE_MAX):  # also rejects any other NaN
            raise ValueError(f"Size_um value {v!r} outside [{SIZE_MIN}, {SIZE_MAX}]")
        size_finite.append(v)
        a = av[i]
        if a != a:
            if ab[i] != NAN_BITS:
                raise ValueError(f"Asphericity NaN with unexpected bit pattern {ab[i]:#018x}")
            asph_nan += 1
        elif ASPH_MIN <= a <= ASPH_MAX:
            asph_finite.append(a)
        else:
            raise ValueError(f"Asphericity value {a!r} outside [{ASPH_MIN}, {ASPH_MAX}]")
    out = {}
    for sid, finite, nan, inst_nan in ((SERIES[0][0], size_finite, null_rows, 0),
                                       (SERIES[1][0], asph_finite, null_rows + asph_nan, asph_nan)):
        distinct = len(set(finite))
        out[sid] = {
            "n": n,
            "nan": nan,
            "null_rows": null_rows,
            "instrument_nan": inst_nan,
            "min": min(finite) if finite else None,
            "max": max(finite) if finite else None,
            "distinct": distinct,
            "degenerate": distinct < 2,
            "finite_values": finite,
        }
    return out


def decode_file(path: Path, expected_size: int | None = None) -> dict:
    h5 = open_h5(path, expected_size)
    links = particle_links(h5)
    out = {"calibration": neo_calibration(h5), "series": {}}
    counts = set()
    for sid, field in SERIES:
        if field not in links or links[field] is None:
            raise ValueError(f"missing {PARTICLE_GROUP}/{field}")
        data = read_f64_1d(h5, links[field])
        out["series"][sid] = data
        counts.add(len(data) // 8)
    peak = read_f64_1d(h5, links["NF_Sizer_Relative_Peak"])
    counts.add(len(peak) // 8)
    if len(counts) != 1:
        raise ValueError(f"particle datasets disagree on length: {sorted(counts)}")
    out["peak"] = peak
    out["particles"] = counts.pop()
    return out


# ---------------------------------------------------------------- commands
def cmd_check_files(args) -> int:
    rows = read_sources(Path(args.sources))
    root = Path(args.dir)
    total = 0
    for i, row in enumerate(rows):
        path = root / row["filename"]
        try:
            dec = decode_file(path, int(row["size"]))
            check_values(dec)
        except ValueError as exc:
            raise SystemExit(f"FATAL: {row['filename']} (md5-verified upstream bytes) failed validation: {exc}")
        total += dec["particles"]
        if (i + 1) % 200 == 0:
            print(f"check-files {i + 1}/{len(rows)} particles_so_far={total}", flush=True)
    print(f"check-files ok files={len(rows)} particles={total}")
    return 0


def cmd_build(args) -> int:
    rows = read_sources(Path(args.sources))
    data_root = Path(args.data_root)
    dl = data_root / "downloads" / DATASET_ID / "h5"
    samples_root = data_root / "samples" / DATASET_ID
    index_dir = data_root / "index" / DATASET_ID
    index_dir.mkdir(parents=True, exist_ok=True)
    index_rows = []
    stats = {
        "files_total": len(rows),
        "files_emitted": 0,
        "skipped_below_min_particles": [],
        "skipped_degenerate": [],
        "particles_emitted": 0,
        "particles_skipped": 0,
        "asphericity_nan_emitted": 0,
        "asphericity_instrument_nan_emitted": 0,
        "null_rows_emitted": 0,
        "files_with_null_rows": 0,
        "per_site": {s: {"files_emitted": 0, "particles": 0, "asphericity_nan": 0, "null_rows": 0} for s in SITES},
        "calibration_sets": 0,
        "peak_to_size_entries": 0,
        "peak_to_size_conflicts": 0,
        "peak_to_size_cross_site_common": 0,
        "size_min": None, "size_max": None,
        "size_distinct_global": 0, "asphericity_distinct_global": 0,
    }
    cal_sets = set()
    peak_maps = {s: {} for s in SITES}
    size_distinct, asph_distinct = set(), set()
    for i, row in enumerate(rows):
        path = dl / row["filename"]
        dec = decode_file(path, int(row["size"]))
        n = dec["particles"]
        if n < MIN_PARTICLES:
            stats["skipped_below_min_particles"].append([row["filename"], n])
            stats["particles_skipped"] += n
            continue
        checked = check_values(dec)
        if any(c["degenerate"] for c in checked.values()):
            stats["skipped_degenerate"].append([row["filename"], n])
            stats["particles_skipped"] += n
            continue
        cal = dec["calibration"]
        if any(cal.get(k) != v for k, v in PINNED_CALIBRATION.items()):
            raise SystemExit(f"FATAL: {row['filename']}: calibration attributes differ from the pinned set: "
                             f"{ {k: cal.get(k) for k in PINNED_CALIBRATION if cal.get(k) != PINNED_CALIBRATION[k]} }")
        cal_sets.add(tuple(sorted(cal.items())))
        pm = peak_maps[row["site"]]
        peaks = struct.unpack(f"<{n}d", dec["peak"])
        sizes = struct.unpack(f"<{n}d", dec["series"][SERIES[0][0]])
        for p, s in zip(peaks, sizes):
            if p != p:  # null record (check_values guarantees Size_um is the null pattern too)
                continue
            old = pm.setdefault(p, s)
            if old != s:
                stats["peak_to_size_conflicts"] += 1
        size_distinct.update(checked[SERIES[0][0]]["finite_values"])
        asph_distinct.update(checked[SERIES[1][0]]["finite_values"])
        stem = row["filename"][: -len(".h5")]
        for sid, field in SERIES:
            data = dec["series"][sid]
            rel = Path("samples") / DATASET_ID / sid / row["site"] / f"{stem}.f64"
            out = data_root / rel
            out.parent.mkdir(parents=True, exist_ok=True)
            tmp = out.with_suffix(".part")
            tmp.write_bytes(data)
            os.replace(tmp, out)
            c = checked[sid]
            index_rows.append({
                "dataset_id": DATASET_ID,
                "series_id": sid,
                "sample_path": rel.as_posix(),
                "numeric_kind": "float",
                "bit_width": 64,
                "float_format": "ieee754",
                "endianness": "little",
                "element_size_bytes": 8,
                "sample_size_bytes": len(data),
                "value_count": n,
                "nan_count": c["nan"],
                "min": c["min"],
                "max": c["max"],
                "site": row["site"],
                "measurement_date": row["date"],
                "source_file": row["filename"],
                "source_uuid": row["uuid"],
                "source_md5": row["md5"],
                "source_field": f"{PARTICLE_GROUP}/{field}",
            })
        nan = checked[SERIES[1][0]]["nan"]
        nulls = checked[SERIES[1][0]]["null_rows"]
        stats["files_emitted"] += 1
        stats["particles_emitted"] += n
        stats["asphericity_nan_emitted"] += nan
        stats["asphericity_instrument_nan_emitted"] += checked[SERIES[1][0]]["instrument_nan"]
        stats["null_rows_emitted"] += nulls
        stats["files_with_null_rows"] += 1 if nulls else 0
        ps = stats["per_site"][row["site"]]
        ps["files_emitted"] += 1
        ps["particles"] += n
        ps["asphericity_nan"] += nan
        ps["null_rows"] += nulls
        smin, smax = checked[SERIES[0][0]]["min"], checked[SERIES[0][0]]["max"]
        stats["size_min"] = smin if stats["size_min"] is None else min(stats["size_min"], smin)
        stats["size_max"] = smax if stats["size_max"] is None else max(stats["size_max"], smax)
        if (i + 1) % 200 == 0:
            print(f"build {i + 1}/{len(rows)} emitted={stats['files_emitted']}", flush=True)
    eligible = stats["files_emitted"] + len(stats["skipped_degenerate"])
    if eligible == 0 or len(stats["skipped_degenerate"]) > MAX_DEGENERATE_FRACTION * eligible:
        raise SystemExit(f"FATAL: {len(stats['skipped_degenerate'])} degenerate files of {eligible} eligible")
    common = set(peak_maps[SITES[0]]) & set(peak_maps[SITES[1]])
    stats["peak_to_size_cross_site_common"] = len(common)
    stats["peak_to_size_conflicts"] += sum(1 for p in common if peak_maps[SITES[0]][p] != peak_maps[SITES[1]][p])
    stats["peak_to_size_entries"] = len(set(peak_maps[SITES[0]]) | set(peak_maps[SITES[1]]))
    if stats["peak_to_size_conflicts"]:
        raise SystemExit(f"FATAL: {stats['peak_to_size_conflicts']} sizer-peak -> Size_um conflicts (calibration drift)")
    stats["calibration_sets"] = len(cal_sets)
    stats["size_distinct_global"] = len(size_distinct)
    stats["asphericity_distinct_global"] = len(asph_distinct)
    stats["asphericity_nan_fraction"] = round(stats["asphericity_nan_emitted"] / stats["particles_emitted"], 6)
    stats["asphericity_instrument_nan_fraction"] = round(
        stats["asphericity_instrument_nan_emitted"] / stats["particles_emitted"], 6)
    stats["size_nan_fraction"] = round(stats["null_rows_emitted"] / stats["particles_emitted"], 8)
    stats["series_totals"] = {
        sid: {"sample_count": sum(1 for r in index_rows if r["series_id"] == sid),
              "total_size_bytes": sum(r["sample_size_bytes"] for r in index_rows if r["series_id"] == sid)}
        for sid, _ in SERIES
    }
    with open(index_dir / "samples.jsonl.part", "w") as handle:
        for r in index_rows:
            handle.write(json.dumps(r, sort_keys=True) + "\n")
    os.replace(index_dir / "samples.jsonl.part", index_dir / "samples.jsonl")
    (index_dir / "ingest_stats.json").write_text(json.dumps(stats, indent=1, sort_keys=True) + "\n")
    summary = {k: v for k, v in stats.items() if not k.startswith("skipped")}
    summary["skipped_below_min_particles"] = len(stats["skipped_below_min_particles"])
    summary["skipped_degenerate"] = len(stats["skipped_degenerate"])
    print(json.dumps(summary, indent=1, sort_keys=True))
    return 0


# ---------------------------------------------------------------- selftest
def make_synthetic(columns: dict[str, list[float]], chunk: int, mutate: str = "",
                   calibration: dict[str, str] | None = None) -> bytes:
    """Write a tiny WIBS-shaped HDF5 file: /NEO (string attrs) /ParticleData/<rank-1 f64 datasets>."""
    import selftest_nwb_hdf5 as ST  # writer helpers of the reader's own self-test

    rng = random.Random(7)
    w = ST.Writer()
    entries = []
    for name, values in sorted(columns.items()):
        n = len(values)
        starts = list(range(0, n, chunk))
        if mutate == "missing_chunk" and name == "Size_um":
            starts = starts[:-1]
        keys = []
        for s in starts:
            block = list(values[s : s + chunk]) + [rng.uniform(-9e9, 9e9) for _ in range(chunk - len(values[s : s + chunk]))]
            raw = struct.pack(f"<{chunk}d", *block)
            if mutate == "big_endian" and name == "Size_um":
                raw = struct.pack(f">{chunk}d", *block)
            stored = len(raw) - (8 if mutate == "short_chunk" and name == "Size_um" and s == starts[-1] else 0)
            address = w.add(raw)
            mask = 1 if mutate == "filter_mask" and name == "Size_um" and s == 0 else 0
            keys.append((struct.pack("<IIQQ", stored, mask, s, 0), address))
        if mutate == "duplicate_chunk" and name == "Size_um":
            keys.append(keys[0])
        rng.shuffle(keys)  # B-tree order need not be offset order in this synthetic file
        node = b"TREE" + bytes([1, 0]) + struct.pack("<HQQ", len(keys), H.UNDEFINED_ADDRESS, H.UNDEFINED_ADDRESS)
        for key, address in keys:
            node += key + struct.pack("<Q", address)
        node += struct.pack("<IIQQ", 0, 0, n, 0)
        btree = w.add(node)
        dtype = H5T_IEEE_F64LE
        if mutate == "big_endian" and name == "Size_um":
            dtype = bytes([0x11, 0x21]) + H5T_IEEE_F64LE[2:]
        if mutate == "f32" and name == "Size_um":
            dtype = H.H5T_IEEE_F32LE
        space = struct.pack("<BBBB4xQ", 1, 1, 0, 0, n)
        layout = struct.pack("<BBBQII", 3, 2, 2, btree, chunk, 8)
        msgs = [(H.MSG_DATASPACE, space), (H.MSG_DATATYPE, dtype), (H.MSG_LAYOUT, layout)]
        if mutate == "deflate" and name == "Size_um":
            deflate = struct.pack("<HHHH", 1, 8, 1, 1) + b"deflate\0" + struct.pack("<II", 4, 0)
            msgs.append((H.MSG_FILTER, struct.pack("<BB6x", 1, 1) + deflate))
        entries.append((name, ST.object_header(w, msgs)))
    particle = ST.group_header(w, entries)
    monitoring = ST.group_header(w, [])
    btree, heap = ST.group(w, [("MonitoringData", monitoring), ("ParticleData", particle)])
    attrs = []
    for key, value in sorted((calibration if calibration is not None else PINNED_CALIBRATION).items()):
        size = len(value) + 1
        dtype = bytes([0x13, 0, 0, 0]) + struct.pack("<I", size)
        attrs.append((H.MSG_ATTRIBUTE, ST.attribute(key, dtype, value.encode() + b"\0")))
    neo = ST.object_header(w, [(H.MSG_SYMBOL_TABLE, struct.pack("<QQ", btree, heap))] + attrs)
    root_btree, root_heap = ST.group(w, [("NEO", neo)])
    root = ST.object_header(w, [(H.MSG_SYMBOL_TABLE, struct.pack("<QQ", root_btree, root_heap))])
    w.buf += b"\0" * (-len(w.buf) % 8)
    superblock = (
        H.HDF5_SIGNATURE + bytes([0, 0, 0, 0, 0, 8, 8, 0]) + struct.pack("<HHI", 4, 16, 0)
        + struct.pack("<QQQQ", 0, H.UNDEFINED_ADDRESS, len(w.buf), H.UNDEFINED_ADDRESS)
        + struct.pack("<QQII", 0, root, 1, 0) + struct.pack("<QQ", root_btree, root_heap)
    )
    w.put(0, superblock)
    return bytes(w.buf)


def f64_bits(bits: int) -> float:
    return struct.unpack("<d", struct.pack("<Q", bits))[0]


def synthetic_columns(n: int) -> dict[str, list[float]]:
    rng = random.Random(n)
    peaks = [float(rng.randrange(4000, 400000) * 64) for _ in range(n)]
    sizes = [0.7613 * (p * 1.4e-7) ** 0.1735 + 0.3 for p in peaks]
    nan = struct.unpack("<d", struct.pack("<Q", NAN_BITS))[0]
    asph = [nan if i % 17 == 3 else (100.0 if i % 5 == 0 else math.sqrt(i % 13 + 1) * 10.0) for i in range(n)]
    return {"Size_um": sizes, "Asphericity": asph, "NF_Sizer_Relative_Peak": peaks}


def selftest_decode(payload: bytes) -> dict:
    import tempfile

    with tempfile.TemporaryDirectory(prefix="wibs_selftest_") as tmp:
        path = Path(tmp) / "x.h5"
        path.write_bytes(payload)
        dec = decode_file(path, len(payload))
        dec["checked"] = check_values(dec)
        return dec


def cmd_selftest(_args) -> int:
    for n, chunk in ((10, 4), (12, 4), (1, 3), (2500, 1000)):
        cols = synthetic_columns(n)
        dec = selftest_decode(make_synthetic(cols, chunk))
        for sid, field in SERIES:
            want = struct.pack(f"<{n}d", *cols[field])
            if dec["series"][sid] != want:
                raise SystemExit(f"selftest FAILED: {field} bytes differ n={n} chunk={chunk}")
        if dec["calibration"] != PINNED_CALIBRATION or dec["particles"] != n:
            raise SystemExit("selftest FAILED: calibration/particle count")
        print(f"selftest decode_ok n={n} chunk={chunk}")
    cols = synthetic_columns(10)
    for case in ("missing_chunk", "duplicate_chunk", "filter_mask", "short_chunk", "big_endian", "f32", "deflate"):
        try:
            selftest_decode(make_synthetic(cols, 4, mutate=case))
        except ValueError as exc:
            print(f"selftest reject_ok case={case} reason={str(exc)[:70]!r}")
            continue
        raise SystemExit(f"selftest FAILED: case {case} accepted")
    bad_values = {
        "asph_other_nan": ("Asphericity", struct.unpack("<d", struct.pack("<Q", 0x7FF8000000000001))[0]),
        "asph_inf": ("Asphericity", float("inf")),
        "asph_over_100": ("Asphericity", 100.5),
        "size_nan": ("Size_um", float("nan")),
        "size_negative": ("Size_um", -1.0),
    }
    for case, (field, value) in bad_values.items():
        c = synthetic_columns(10)
        c[field][5] = value
        try:
            selftest_decode(make_synthetic(c, 4))
        except ValueError as exc:
            print(f"selftest reject_ok case={case} reason={str(exc)[:70]!r}")
            continue
        raise SystemExit(f"selftest FAILED: case {case} accepted")
    c = synthetic_columns(10)
    c["Size_um"] = [1.5] * 10
    dec = selftest_decode(make_synthetic(c, 4))
    if not dec["checked"][SERIES[0][0]]["degenerate"]:
        raise SystemExit("selftest FAILED: constant Size_um not flagged degenerate")
    print("selftest reject_ok case=constant_size (flagged degenerate)")
    # Null records (all three columns 0x7fffffffffffffff) are kept in place.
    null = f64_bits(NULL_BITS)
    c = synthetic_columns(12)
    for i in (2, 9):
        c["Size_um"][i] = c["Asphericity"][i] = c["NF_Sizer_Relative_Peak"][i] = null
    dec = selftest_decode(make_synthetic(c, 4))
    want = struct.pack("<12d", *c["Size_um"])
    st = dec["checked"]
    if dec["series"][SERIES[0][0]] != want or st[SERIES[0][0]]["nan"] != 2 or st[SERIES[1][0]]["null_rows"] != 2:
        raise SystemExit("selftest FAILED: null records not kept in place / counted")
    print(f"selftest decode_ok null_rows=2 asph_nan={st[SERIES[1][0]]['nan']}")
    bad_null = {
        "null_size_only": {"Size_um": null},
        "null_size_asph_finite_peak": {"Size_um": null, "Asphericity": null},
        "null_asph_only": {"Asphericity": null},
        "null_peak_only": {"NF_Sizer_Relative_Peak": null},
        "size_instrument_nan": {"Size_um": f64_bits(NAN_BITS), "Asphericity": null, "NF_Sizer_Relative_Peak": null},
    }
    for case, fields in bad_null.items():
        c = synthetic_columns(10)
        for field, value in fields.items():
            c[field][6] = value
        try:
            selftest_decode(make_synthetic(c, 4))
        except ValueError as exc:
            print(f"selftest reject_ok case={case} reason={str(exc)[:70]!r}")
            continue
        raise SystemExit(f"selftest FAILED: case {case} accepted")
    print("selftest ok")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    p = sub.add_parser("discover"); p.add_argument("--listing", required=True); p.add_argument("--out", required=True)
    p = sub.add_parser("check-sources"); p.add_argument("--sources", required=True)
    p = sub.add_parser("check-listing"); p.add_argument("--sources", required=True); p.add_argument("--listing", required=True)
    p = sub.add_parser("check-files"); p.add_argument("--sources", required=True); p.add_argument("--dir", required=True)
    p = sub.add_parser("build"); p.add_argument("--sources", required=True); p.add_argument("--data-root", required=True)
    args = ap.parse_args()
    return {
        "selftest": cmd_selftest, "discover": cmd_discover, "check-sources": cmd_check_sources,
        "check-listing": cmd_check_listing, "check-files": cmd_check_files, "build": cmd_build,
    }[args.cmd](args)


if __name__ == "__main__":
    raise SystemExit(main())
