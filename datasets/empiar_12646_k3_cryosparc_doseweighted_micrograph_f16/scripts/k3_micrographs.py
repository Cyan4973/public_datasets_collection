#!/usr/bin/env python3
"""EMPIAR-12646 Gatan K3 motion-corrected, dose-weighted micrographs (MRC mode 12).

Pure standard library. Each deposited micrograph is a single-section MRC2014
file written by RELION's own MotionCor2 implementation: a 1024-byte
little-endian header with no extended header (NSYMBT = 0), then 5760 x 4092
mode-12 values (IEEE-754 binary16, little-endian) stored x-fastest. Selected
whole files are downloaded; the data block is emitted unchanged as one raw
little-endian float16 sample per micrograph.

Statistics are computed from a histogram of the 16-bit patterns (every
distinct pattern decoded with struct '<e'), so min/max/mean are those of the
stored binary16 values. verify re-derives them with an independent row-wise
struct.unpack pass.
"""
from __future__ import annotations

import argparse
import collections
import csv
import hashlib
import html
import json
import math
import operator
import re
import struct
import sys
import tomllib
from array import array
from pathlib import Path


DATASET_ID = "empiar_12646_k3_cryosparc_doseweighted_micrograph_f16"
SERIES_ID = "k3_doseweighted_micrograph_f16"
ENTRY_KEY = "EMPIAR-12646"
ENTRY_TITLE = "Micrographs of phosphorylated Cyclin D1 bound DDB1-AMBRA1 WD40 complex"
BASE_URL = "https://ftp.ebi.ac.uk/empiar/world_availability/12646/data/micrographs"
LICENSE_SENTENCE = (
    "All data in EMPIAR is freely and publicly available to the global community under the CC0 license"
)

NX = 5760  # MRC columns (fastest axis)
NY = 4092  # MRC rows
HEADER_BYTES = 1024
VALUE_COUNT = NX * NY  # 23,569,920
DATA_BYTES = VALUE_COUNT * 2  # 47,139,840
FILE_SIZE = HEADER_BYTES + DATA_BYTES  # 47,140,864
ROW_BYTES = NX * 2  # 11,520
PROBE_ROW = 2046  # 64 KiB fingerprint taken at the start of the centre row
PROBE_START = HEADER_BYTES + PROBE_ROW * ROW_BYTES  # 23,570,944
PROBE_BYTES = 65536
LISTING_COUNT = 6120
MAX_LISTING_GAP = 20  # tolerated missing names on a lagging EBI backend listing
SELECTED_COUNT = 20
NAME_RE = re.compile(r"^20240314LM_(\d{5})\.mrc$")
CELL_Y = 3478.2001953125  # float32 cell length written by RELION for 4092 x 0.85 A

# Degeneracy / semantic limits shared by download, build and verify.
MIN_VALUE, MAX_VALUE = -10.0, 1000.0  # probes: data 2.0-16.0, header DMIN >= 0.04, DMAX <= 33
MIN_MEAN, MAX_MEAN = 2.0, 10.0  # probes: mean 4.69-4.75
MEAN_TOL = 0.02  # data mean within 2 % of header DMEAN
MIN_STD, MAX_STD = 0.3, 5.0  # probes: sd about 0.67
MIN_DISTINCT = 500  # probes: about 1,800 distinct values per 1M pixels
MAX_MODAL_FRACTION = 0.01
MAX_EQUAL_LEFT_FRACTION = 0.05
MAX_DUPLICATE_ROWS = 16

RECIPE_DIR = Path(__file__).resolve().parent.parent
PIN_FILE = Path(__file__).resolve().parent / "k3_micrographs.tsv"
PIN_FIELDS = ["slot", "listing_index", "file_name", "size_bytes", "header_sha256", "probe_sha256", "file_sha256"]


class CheckError(Exception):
    pass


def fail(msg: str) -> None:
    raise CheckError(msg)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 22), b""):
            h.update(chunk)
    return h.hexdigest()


def selected_indices() -> list[int]:
    """0-based listing indices at the centres of 20 equal bins over 6,120 names."""
    return [((2 * s + 1) * LISTING_COUNT) // (2 * SELECTED_COUNT) for s in range(SELECTED_COUNT)]


def load_pins() -> list[dict]:
    with PIN_FILE.open(newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh, delimiter="\t"))
    if not rows or list(rows[0].keys()) != PIN_FIELDS:
        fail(f"{PIN_FILE.name}: unexpected columns")
    if len(rows) != SELECTED_COUNT:
        fail(f"{PIN_FILE.name}: {len(rows)} pins, expected {SELECTED_COUNT}")
    idx = selected_indices()
    for s, row in enumerate(rows):
        if int(row["slot"]) != s or int(row["listing_index"]) != idx[s]:
            fail(f"pin {s}: slot/listing_index mismatch")
        if row["file_name"] != f"20240314LM_{idx[s] + 1:05d}.mrc":
            fail(f"pin {s}: name {row['file_name']} does not match listing index {idx[s]}")
        if int(row["size_bytes"]) != FILE_SIZE:
            fail(f"pin {s}: size {row['size_bytes']}")
        for key in ("header_sha256", "probe_sha256"):
            if not re.fullmatch(r"[0-9a-f]{64}", row[key]):
                fail(f"pin {s}: bad {key}")
        if row["file_sha256"] and not re.fullmatch(r"[0-9a-f]{64}", row["file_sha256"]):
            fail(f"pin {s}: bad file_sha256")
    return rows


def pin_for(name: str) -> dict:
    for row in load_pins():
        if row["file_name"] == name:
            return row
    fail(f"{name} is not a pinned micrograph")
    return {}


# --------------------------------------------------------------------------- header


def parse_header(h: bytes) -> dict:
    if len(h) < HEADER_BYTES:
        fail(f"header has {len(h)} bytes")
    nx, ny, nz, mode, nxs, nys, nzs, mx, my, mz = struct.unpack_from("<10i", h, 0)
    cell = struct.unpack_from("<6f", h, 40)
    mapc, mapr, maps = struct.unpack_from("<3i", h, 64)
    dmin, dmax, dmean = struct.unpack_from("<3f", h, 76)
    ispg, nsymbt = struct.unpack_from("<2i", h, 88)
    origin = struct.unpack_from("<3f", h, 196)
    rms = struct.unpack_from("<f", h, 216)[0]
    nlabl = struct.unpack_from("<i", h, 220)[0]
    label0 = h[224:304].rstrip(b"\0 ").decode("latin-1")
    if (nx, ny, nz) != (NX, NY, 1):
        fail(f"geometry {nx}x{ny}x{nz}, expected {NX}x{NY}x1")
    if mode != 12:
        fail(f"MRC mode {mode}, expected 12 (IEEE binary16)")
    if (nxs, nys, nzs) != (0, 0, 0) or (mx, my, mz) != (NX, NY, 1):
        fail(f"start/sampling {nxs},{nys},{nzs} / {mx},{my},{mz}")
    if cell != (4896.0, CELL_Y, 1.0, 90.0, 90.0, 90.0):
        fail(f"cell {cell}, expected 0.85 A pixels")
    if (mapc, mapr, maps) != (1, 2, 3):
        fail(f"axis order {mapc},{mapr},{maps}")
    if ispg != 0 or nsymbt != 0:
        fail(f"ISPG {ispg} NSYMBT {nsymbt}: data must start at byte 1024")
    if any(h[88:208]):
        fail("bytes 88-207 (ISPG..ORIGIN) are not all zero")
    if h[208:212] != b"MAP ":
        fail(f"MAP tag {h[208:212]!r}")
    if h[212:214] != b"\x44\x41":
        fail(f"machine stamp {h[212:216].hex()}: not little-endian")
    if not all(math.isfinite(x) for x in (dmin, dmax, dmean, rms)):
        fail("non-finite header statistics")
    if not (MIN_VALUE < dmin < dmean < dmax < MAX_VALUE) or not (MIN_MEAN <= dmean <= MAX_MEAN):
        fail(f"header DMIN/DMEAN/DMAX {dmin}/{dmean}/{dmax} out of range")
    if not (MIN_STD <= rms <= MAX_STD):
        fail(f"header RMS {rms} out of range")
    if nlabl != 1 or not label0.startswith("Relion") or any(h[304:1024]):
        fail(f"labels: NLABL {nlabl} label0 {label0!r}")
    return {
        "header_dmin": dmin,
        "header_dmax": dmax,
        "header_dmean": dmean,
        "header_rms": rms,
        "header_label": label0,
    }


# --------------------------------------------------------------------------- data


def f16_value(pattern: int) -> float:
    return struct.unpack("<e", pattern.to_bytes(2, "little"))[0]


def data_stats(payload: bytes, header: dict) -> dict:
    """Histogram-based statistics of the stored binary16 values; raises on degeneracy."""
    if len(payload) != DATA_BYTES:
        fail(f"payload has {len(payload)} bytes, expected {DATA_BYTES}")
    arr = array("H")
    arr.frombytes(payload)
    if sys.byteorder != "little":
        arr.byteswap()
    hist = collections.Counter(arr)
    nonfinite = sum(c for p, c in hist.items() if (p & 0x7C00) == 0x7C00)
    if nonfinite:
        fail(f"{nonfinite} NaN/Inf values")
    decoded = {p: f16_value(p) for p in hist}
    minimum = min(decoded.values())
    maximum = max(decoded.values())
    n = VALUE_COUNT
    mean = math.fsum(decoded[p] * c for p, c in hist.items()) / n
    var = math.fsum(((decoded[p] - mean) ** 2) * c for p, c in hist.items()) / n
    std = math.sqrt(var)
    modal_pattern, modal_count = max(hist.items(), key=lambda kv: (kv[1], -kv[0]))
    negative = sum(c for p, c in hist.items() if decoded[p] < 0)
    zero = sum(c for p, c in hist.items() if decoded[p] == 0)
    negzero = hist.get(0x8000, 0)
    equal_left = sum(map(operator.eq, arr, arr[1:]))
    duplicate_rows = 0
    constant_rows = 0
    prev = None
    for r in range(NY):
        row = payload[r * ROW_BYTES:(r + 1) * ROW_BYTES]
        if row == row[:2] * NX:
            constant_rows += 1
        if row == prev:
            duplicate_rows += 1
        prev = row
    stats = {
        "minimum": minimum,
        "maximum": maximum,
        "mean": round(mean, 7),
        "std": round(std, 7),
        "distinct_values": len(hist),
        "modal_value": decoded[modal_pattern],
        "modal_count": modal_count,
        "modal_fraction": round(modal_count / n, 8),
        "negative_count": negative,
        "zero_count": zero,
        "negative_zero_count": negzero,
        "equal_left_count": equal_left,
        "equal_left_fraction": round(equal_left / (n - 1), 8),
        "duplicate_rows": duplicate_rows,
        "constant_rows": constant_rows,
        "mean_vs_header_dmean": round(abs(mean - header["header_dmean"]) / header["header_dmean"], 8),
        "min_vs_header_dmin": round(minimum - header["header_dmin"], 6),
        "max_vs_header_dmax": round(maximum - header["header_dmax"], 6),
    }
    if not (MIN_VALUE < minimum and maximum < MAX_VALUE):
        fail(f"value range {minimum}..{maximum} outside ({MIN_VALUE}, {MAX_VALUE})")
    if not (MIN_MEAN <= mean <= MAX_MEAN):
        fail(f"mean {mean} outside {MIN_MEAN}..{MAX_MEAN}")
    if stats["mean_vs_header_dmean"] > MEAN_TOL:
        fail(f"mean {mean} differs from header DMEAN {header['header_dmean']} by more than {MEAN_TOL:.0%}")
    if not (MIN_STD <= std <= MAX_STD):
        fail(f"std {std} outside {MIN_STD}..{MAX_STD}")
    if len(hist) < MIN_DISTINCT:
        fail(f"only {len(hist)} distinct values")
    if stats["modal_fraction"] > MAX_MODAL_FRACTION:
        fail(f"modal value covers {stats['modal_fraction']:.4%} of pixels")
    if stats["equal_left_fraction"] > MAX_EQUAL_LEFT_FRACTION:
        fail(f"{stats['equal_left_fraction']:.4%} of pixels equal their left neighbour")
    if constant_rows:
        fail(f"{constant_rows} constant rows")
    if duplicate_rows > MAX_DUPLICATE_ROWS:
        fail(f"{duplicate_rows} rows identical to the previous row")
    return stats


def rowwise_stats(payload: bytes) -> tuple[float, float, float, int]:
    """Independent struct.unpack pass: min, max, mean, non-finite count."""
    lo, hi = math.inf, -math.inf
    sums = []
    bad = 0
    fmt = struct.Struct(f"<{NX}e")
    for r in range(NY):
        vals = fmt.unpack_from(payload, r * ROW_BYTES)
        rlo, rhi = min(vals), max(vals)
        if not (math.isfinite(rlo) and math.isfinite(rhi)):
            bad += sum(1 for v in vals if not math.isfinite(v))
            continue
        lo = min(lo, rlo)
        hi = max(hi, rhi)
        sums.append(math.fsum(vals))
    return lo, hi, math.fsum(sums) / VALUE_COUNT, bad


# --------------------------------------------------------------------------- checks


def check_header_bytes(h: bytes, name: str) -> dict:
    pin = pin_for(name)
    if sha256_bytes(h[:HEADER_BYTES]) != pin["header_sha256"]:
        fail(f"{name}: header SHA-256 differs from pin")
    return parse_header(h)


def check_file(path: Path, name: str, quick: bool = False) -> tuple[dict, dict | None]:
    pin = pin_for(name)
    size = path.stat().st_size
    if size != FILE_SIZE:
        fail(f"{name}: {size} bytes, expected {FILE_SIZE}")
    with path.open("rb") as fh:
        h = fh.read(HEADER_BYTES)
        fh.seek(PROBE_START)
        probe = fh.read(PROBE_BYTES)
    header = check_header_bytes(h, name)
    if sha256_bytes(probe) != pin["probe_sha256"]:
        fail(f"{name}: centre-row probe SHA-256 differs from pin")
    if pin["file_sha256"] and sha256_file(path) != pin["file_sha256"]:
        fail(f"{name}: whole-file SHA-256 differs from pin")
    if quick:
        return header, None
    data = path.read_bytes()[HEADER_BYTES:]
    return header, data_stats(data, header)


def check_entry(path: Path) -> None:
    doc = json.loads(path.read_text(encoding="utf-8"))
    e = doc.get(ENTRY_KEY)
    if not isinstance(e, dict):
        fail(f"entry JSON lacks {ENTRY_KEY}")
    if e.get("title") != ENTRY_TITLE or e.get("status") != "REL":
        fail(f"entry title/status changed: {e.get('title')!r} {e.get('status')!r}")
    sets = e.get("imagesets") or []
    if len(sets) != 1:
        fail(f"{len(sets)} imagesets, expected 1")
    s = sets[0]
    want = {
        "directory": "data",
        "category": "micrographs - single frame",
        "data_format": "MRC",
        "num_images_or_tilt_series": LISTING_COUNT,
        "frames_per_image": 1,
        "voxel_type": "16 BIT FLOAT",
        "pixel_width": 0.85,
        "image_width": str(NX),
        "image_height": str(NY),
    }
    for k, v in want.items():
        if s.get(k) != v:
            fail(f"imageset {k} = {s.get(k)!r}, expected {v!r}")
    if "MotionCor2" not in (s.get("details") or ""):
        fail("imageset details no longer mention MotionCor2 motion correction")
    print(f"entry ok: {ENTRY_KEY} {e.get('release_date')} imageset {s.get('name')!r}")


def check_license(path: Path) -> None:
    text = html.unescape(path.read_text(encoding="utf-8", errors="replace"))
    text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", text))
    if LICENSE_SENTENCE not in text:
        fail("EMPIAR FAQ no longer contains the CC0 sentence")
    print("license ok: EMPIAR FAQ CC0 sentence present")


def parse_listing(path: Path) -> list[tuple[str, str]]:
    text = path.read_text(encoding="utf-8", errors="replace")
    rows = re.findall(
        r'<a href="([^"?/][^"]*)">[^<]*</a></td><td[^>]*>[^<]*</td><td[^>]*>\s*([^<\s]+)\s*</td>', text
    )
    return rows


def check_listing(path: Path) -> None:
    rows = parse_listing(path)
    names = [n for n, _ in rows]
    other = [n for n in names if not NAME_RE.match(n)]
    if other:
        fail(f"listing has unexpected entries: {other[:5]}")
    # The canonical set is 20240314LM_00001..06120 (entry JSON: 6,120 images).
    # Observed 2026-12-23: one EBI backend serves a listing lacking 4 names
    # (00248, 00462, 00636, 03000); none is pinned, so a listing is accepted
    # when its names are a duplicate-free subset of the canonical range with at
    # most MAX_LISTING_GAP missing and every pinned name present.
    expect = [f"20240314LM_{i:05d}.mrc" for i in range(1, LISTING_COUNT + 1)]
    if len(set(names)) != len(names) or not set(names) <= set(expect):
        fail("listing names are not a duplicate-free subset of 20240314LM_00001..06120.mrc")
    if len(names) < LISTING_COUNT - MAX_LISTING_GAP:
        fail(f"listing has {len(names)} micrographs, expected about {LISTING_COUNT}")
    sizes = collections.Counter(s for _, s in rows)
    if set(sizes) != {"45M"}:
        fail(f"listing sizes {dict(sizes)}; expected all 45M")
    pins = load_pins()
    listed = set(names)
    for s, i in enumerate(selected_indices()):
        if expect[i] != pins[s]["file_name"]:
            fail(f"selection slot {s} gives {expect[i]}, pin says {pins[s]['file_name']}")
        if expect[i] not in listed:
            fail(f"pinned micrograph {expect[i]} is missing from the listing")
    missing = sorted(set(expect) - listed)
    print(
        f"listing ok: {len(names)} of {LISTING_COUNT} micrographs listed (missing: {missing or 'none'}), "
        f"all 45M; every one of the {SELECTED_COUNT} pins is listed"
    )


# --------------------------------------------------------------------------- build / verify


def sample_rel(slot: int, name: str) -> str:
    return f"samples/{DATASET_ID}/{SERIES_ID}/slot{slot:02d}_{name[:-4]}.f16"


def index_row(pin: dict, header: dict, stats: dict, sample_sha: str) -> dict:
    slot = int(pin["slot"])
    name = pin["file_name"]
    row = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_path": sample_rel(slot, name),
        "numeric_kind": "float",
        "bit_width": 16,
        "float_format": "ieee754",
        "endianness": "little",
        "element_size_bytes": 2,
        "sample_size_bytes": DATA_BYTES,
        "value_count": VALUE_COUNT,
        "role": "primary",
        "natural_record_kind": "motion_corrected_dose_weighted_micrograph",
        "sample_format": "raw homogeneous little-endian IEEE-754 binary16 micrograph raster",
        "sample_geometry": "detector_frame_raster_2d",
        "sample_rank": 2,
        "sample_shape": [NY, NX],
        "sample_axes": ["detector_row_y", "detector_column_x"],
        "pixel_size_angstrom": 0.85,
        "slot": slot,
        "listing_index": int(pin["listing_index"]),
        "micrograph_number": int(NAME_RE.match(name).group(1)),
        "source_file": name,
        "source_url": f"{BASE_URL}/{name}",
        "source_byte_range": [HEADER_BYTES, FILE_SIZE - 1],
        "sha256": sample_sha,
    }
    row.update(header)
    row.update(stats)
    return dict(sorted(row.items()))


def build(args) -> None:
    download_dir = Path(args.download_dir)
    data_root = Path(args.data_root)
    pins = load_pins()
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_dir = data_root / "index" / DATASET_ID
    filt_dir = data_root / "filtered" / DATASET_ID
    out_dir.mkdir(parents=True, exist_ok=True)
    index_dir.mkdir(parents=True, exist_ok=True)
    filt_dir.mkdir(parents=True, exist_ok=True)
    expected = {Path(sample_rel(int(p["slot"]), p["file_name"])).name for p in pins}
    for stale in out_dir.iterdir():
        if stale.name not in expected:
            print(f"removing stale sample {stale.name}")
            stale.unlink()
    rows = []
    seen = {}
    for pin in pins:
        name = pin["file_name"]
        src = download_dir / "mrc" / name
        if not src.is_file():
            fail(f"missing local file {src}")
        header, stats = check_file(src, name)
        payload = src.read_bytes()[HEADER_BYTES:]
        digest = sha256_bytes(payload)
        if digest in seen:
            fail(f"{name}: payload duplicates {seen[digest]}")
        seen[digest] = name
        dst = data_root / sample_rel(int(pin["slot"]), name)
        tmp = dst.with_suffix(".tmp")
        tmp.write_bytes(payload)
        tmp.replace(dst)
        rows.append(index_row(pin, header, stats, digest))
        print(
            f"slot {pin['slot']:>2} {name}: min {stats['minimum']} max {stats['maximum']} "
            f"mean {stats['mean']:.4f} sd {stats['std']:.4f} distinct {stats['distinct_values']} "
            f"eqL {stats['equal_left_fraction']:.5f} dupRows {stats['duplicate_rows']}"
        )
    tmp_index = index_dir / "samples.jsonl.tmp"
    with tmp_index.open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    tmp_index.replace(index_dir / "samples.jsonl")
    summary = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_count": len(rows),
        "total_size_bytes": DATA_BYTES * len(rows),
        "value_count": VALUE_COUNT * len(rows),
        "minimum": min(r["minimum"] for r in rows),
        "maximum": max(r["maximum"] for r in rows),
        "files": [r["source_file"] for r in rows],
    }
    (filt_dir / "ingest_stats.json").write_text(json.dumps(summary, indent=1) + "\n", encoding="utf-8")
    print(f"built {len(rows)} samples, {DATA_BYTES * len(rows)} bytes")


def verify(args) -> None:
    download_dir = Path(args.download_dir)
    data_root = Path(args.data_root)
    pins = load_pins()
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(rows) != SELECTED_COUNT:
        fail(f"index has {len(rows)} rows, expected {SELECTED_COUNT}")
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in out_dir.iterdir())
    listed = sorted(Path(r["sample_path"]).name for r in rows)
    if on_disk != listed:
        fail(f"sample directory does not match index: {sorted(set(on_disk) ^ set(listed))}")
    digests = set()
    for pin, row in zip(pins, rows):
        name = pin["file_name"]
        src = download_dir / "mrc" / name
        header, stats = check_file(src, name)
        raw = src.read_bytes()
        payload = raw[HEADER_BYTES:]
        sample = (data_root / row["sample_path"]).read_bytes()
        if sample != payload:
            fail(f"{row['sample_path']}: bytes differ from {name}[1024:]")
        digest = sha256_bytes(sample)
        if digest in digests:
            fail(f"{name}: duplicate payload")
        digests.add(digest)
        want = index_row(pin, header, stats, digest)
        if want != row:
            diff = sorted(k for k in set(want) | set(row) if want.get(k) != row.get(k))
            fail(f"index row for {name} differs from re-derivation in {diff}")
        lo, hi, mean, bad = rowwise_stats(sample)
        if bad:
            fail(f"{name}: {bad} non-finite values (row-wise pass)")
        if lo != row["minimum"] or hi != row["maximum"]:
            fail(f"{name}: row-wise min/max {lo}/{hi} disagree with index {row['minimum']}/{row['maximum']}")
        if abs(mean - row["mean"]) > 1e-6 * max(1.0, abs(mean)):
            fail(f"{name}: row-wise mean {mean} disagrees with index {row['mean']}")
        print(f"verified slot {row['slot']:>2} {name} sha256 {digest[:16]} min {lo} max {hi} mean {mean:.5f}")
    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    series = [s for s in manifest.get("series", []) if s.get("id") == SERIES_ID]
    if len(series) != 1:
        fail("manifest must declare exactly one series " + SERIES_ID)
    s = series[0]
    total = sum(r["sample_size_bytes"] for r in rows)
    if s.get("sample_count") != len(rows) or s.get("total_size_bytes") != total:
        fail(f"manifest sample_count/total_size_bytes {s.get('sample_count')}/{s.get('total_size_bytes')} != {len(rows)}/{total}")
    if s.get("float_format") != "ieee754" or s.get("bit_width") != 16 or s.get("numeric_kind") != "float":
        fail("manifest series type declaration mismatch")
    print(f"verify ok: {len(rows)} samples, {total} bytes")


# --------------------------------------------------------------------------- CLI


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("constants")
    sub.add_parser("pins")
    sub.add_parser("select")
    for c in ("check-entry", "check-license", "check-listing"):
        sub.add_parser(c).add_argument("path")
    p = sub.add_parser("check-header")
    p.add_argument("path")
    p.add_argument("name")
    p = sub.add_parser("check-file")
    p.add_argument("path")
    p.add_argument("name")
    p.add_argument("--quick", action="store_true")
    p = sub.add_parser("pin-row")
    p.add_argument("slot", type=int)
    p.add_argument("name")
    p.add_argument("size", type=int)
    p.add_argument("header_file")
    p.add_argument("probe_file")
    p = sub.add_parser("inventory")
    p.add_argument("--download-dir", required=True)
    for c in ("build", "verify"):
        p = sub.add_parser(c)
        p.add_argument("--download-dir", required=True)
        p.add_argument("--data-root", required=True)
        if c == "verify":
            p.add_argument("--manifest", required=True)
    args = ap.parse_args()
    try:
        if args.cmd == "constants":
            print(FILE_SIZE, HEADER_BYTES, PROBE_START, PROBE_BYTES, SELECTED_COUNT)
        elif args.cmd == "pins":
            for row in load_pins():
                print(f"{row['slot']}\t{row['file_name']}\t{BASE_URL}/{row['file_name']}")
        elif args.cmd == "select":
            for s, i in enumerate(selected_indices()):
                print(f"{s}\t{i}\t20240314LM_{i + 1:05d}.mrc")
        elif args.cmd == "check-entry":
            check_entry(Path(args.path))
        elif args.cmd == "check-license":
            check_license(Path(args.path))
        elif args.cmd == "check-listing":
            check_listing(Path(args.path))
        elif args.cmd == "check-header":
            h = Path(args.path).read_bytes()
            if len(h) != HEADER_BYTES:
                fail(f"header range has {len(h)} bytes")
            info = check_header_bytes(h, args.name)
            print(f"header ok {args.name}: mode 12 {NX}x{NY} DMEAN {info['header_dmean']:.4f}")
        elif args.cmd == "check-file":
            header, stats = check_file(Path(args.path), args.name, args.quick)
            print(f"file ok {args.name}: " + json.dumps(stats if stats else header, sort_keys=True))
        elif args.cmd == "pin-row":
            h = Path(args.header_file).read_bytes()
            probe = Path(args.probe_file).read_bytes()
            if len(h) != HEADER_BYTES or len(probe) != PROBE_BYTES or args.size != FILE_SIZE:
                fail(f"{args.name}: probe sizes {len(h)}/{len(probe)}/{args.size}")
            parse_header(h)
            idx = selected_indices()[args.slot]
            if args.name != f"20240314LM_{idx + 1:05d}.mrc":
                fail(f"{args.name} is not selection slot {args.slot}")
            print("\t".join([str(args.slot), str(idx), args.name, str(args.size), sha256_bytes(h), sha256_bytes(probe), ""]))
        elif args.cmd == "inventory":
            d = Path(args.download_dir) / "mrc"
            for row in load_pins():
                f = d / row["file_name"]
                print(f"{row['slot']}\t{row['file_name']}\t{f.stat().st_size}\t{sha256_file(f)}")
        elif args.cmd == "build":
            build(args)
        elif args.cmd == "verify":
            verify(args)
    except CheckError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
