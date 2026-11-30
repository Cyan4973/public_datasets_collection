#!/usr/bin/env python3
"""EMPIAR-10017 FEI Falcon II integrated micrographs: validate, build, verify.

Pure standard library. Each deposited micrograph is a single-section MRC file:
a 1024-byte little-endian header with no extended header (NSYMBT = 0), then
4096 x 4096 mode-2 (IEEE-754 float32, little-endian) values stored x-fastest.
The values are the frame average (no realignment) of 24 integrating-mode
Falcon II movie frames. Selected whole files are downloaded; the data block is
emitted unchanged as one raw little-endian float32 sample per micrograph.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import html
import json
import math
import re
import shutil
import statistics
import struct
import sys
import tomllib
import zlib
from array import array
from pathlib import Path


DATASET_ID = "empiar_10017_falcon_integrated_micrograph_f32"
SERIES_ID = "falcon_micrograph_f32"
ENTRY_KEY = "EMPIAR-10017"
ENTRY_TITLE_PREFIX = "Beta-galactosidase Falcon-II micrographs"
ENTRY_DOI = "10.6019/EMPIAR-10017"
BASE_URL = "https://ftp.ebi.ac.uk/empiar/world_availability/10017/data"
LICENSE_SENTENCE = (
    "All data in EMPIAR is freely and publicly available to the global community under the CC0 license"
)

NX = 4096  # MRC columns (fastest axis)
NY = 4096  # MRC rows
NZ = 1
HEADER_BYTES = 1024
VALUE_COUNT = NX * NY  # 16,777,216
DATA_BYTES = VALUE_COUNT * 4  # 67,108,864
FILE_SIZE = HEADER_BYTES + DATA_BYTES  # 67,109,888
ROW_BYTES = NX * 4
PROBE_ROW = 2048  # 64 KiB fingerprint taken at the start of the centre row
PROBE_START = HEADER_BYTES + PROBE_ROW * ROW_BYTES  # 33,555,456
PROBE_BYTES = 65536
LISTING_COUNT = 84
SELECTED_COUNT = 14
NAME_RE = re.compile(r"^Falcon_(\d{4})_(\d{2})_(\d{2})-(\d{2})_(\d{2})_(\d{2})_0\.mrc$")

# Degeneracy / semantic limits shared by download, build and verify.
MIN_MEAN, MAX_MEAN = 40000.0, 120000.0  # header DMEAN over all 84 files: 66,291-78,529
MIN_STD = 500.0  # shot noise sd is about 2,700
MAX_ABS = 1.0e6
MIN_DISTINCT = 200000  # float32 ULP near 7e4 is 2^-7, so a sd-2,800 field spans about 2-3 million patterns
MAX_MODAL_FRACTION = 0.01  # padding gives modal counts near 16 x 108 = 1,728 (0.01 %)
MAX_EQUAL_LEFT_FRACTION = 0.15  # padded columns are about 4.3 % of each row
MAX_DUPLICATE_ROWS = 256  # observed: 15 duplicated rows at the top and at the bottom
MAX_MEAN_VS_HEADER = 0.02  # relative deviation of the data mean from header DMEAN
HEAVY_BUCKET = 32  # exact counting threshold for the modal-count computation

RECIPE_DIR = Path(__file__).resolve().parent.parent
PINS_PATH = RECIPE_DIR / "scripts" / "falcon_micrographs.tsv"
EXPECTED_OUTPUT_DIGEST = ""  # filled from the first verified build


class SourceError(RuntimeError):
    pass


# ------------------------------------------------------------------ pins and names


def selected_indices() -> list[int]:
    """Bin centres of SELECTED_COUNT equal bins over the 84 name-sorted micrographs."""
    return [((2 * s + 1) * LISTING_COUNT) // (2 * SELECTED_COUNT) for s in range(SELECTED_COUNT)]


def file_url(name: str) -> str:
    return f"{BASE_URL}/{name}"


def output_name(slot: int, name: str) -> str:
    return f"slot{slot:02d}_{name[:-4]}.f32"


def load_pins() -> list[dict[str, str]]:
    with PINS_PATH.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle, delimiter="\t"))
    if len(rows) != SELECTED_COUNT:
        raise SourceError(f"pin table has {len(rows)} rows, expected {SELECTED_COUNT}")
    indices = selected_indices()
    for slot, row in enumerate(rows):
        if int(row["slot"]) != slot or int(row["listing_index"]) != indices[slot]:
            raise SourceError(f"pin row {slot} out of order")
        if not NAME_RE.match(row["file_name"]) or int(row["size_bytes"]) != FILE_SIZE:
            raise SourceError(f"bad pin row {row}")
        for key in ("header_sha256", "probe_sha256"):
            if not re.fullmatch(r"[0-9a-f]{64}", row[key]):
                raise SourceError(f"bad {key} in pin row {slot}")
        if row["file_sha256"] == "-":
            row["file_sha256"] = ""  # not yet recorded (filled from the first verified download)
        elif not re.fullmatch(r"[0-9a-f]{64}", row["file_sha256"]):
            raise SourceError(f"bad file_sha256 in pin row {slot}")
    names = [r["file_name"] for r in rows]
    if names != sorted(names) or len(set(names)) != len(names):
        raise SourceError("pinned names must be unique and sorted")
    return rows


def pin_for(name: str) -> dict[str, str]:
    for pin in load_pins():
        if pin["file_name"] == name:
            return pin
    raise SourceError(f"{name} is not pinned")


def acquisition_datetime(name: str) -> str:
    m = NAME_RE.match(name)
    if not m:
        raise SourceError(f"unexpected file name {name}")
    y, mo, d, h, mi, s = m.groups()
    return f"{y}-{mo}-{d}T{h}:{mi}:{s}"


# ------------------------------------------------------------------ metadata checks


def check_entry(path: Path) -> dict[str, object]:
    doc = json.loads(path.read_text(encoding="utf-8"))
    entry = doc.get(ENTRY_KEY)
    if not isinstance(entry, dict):
        raise SourceError("entry JSON lacks EMPIAR-10017")
    if not str(entry.get("title", "")).startswith(ENTRY_TITLE_PREFIX):
        raise SourceError(f"unexpected title {entry.get('title')!r}")
    if entry.get("entry_doi") != ENTRY_DOI or entry.get("status") != "REL":
        raise SourceError("unexpected DOI or status")
    sets = entry.get("imagesets") or []
    if len(sets) != 1:
        raise SourceError(f"expected one imageset, got {len(sets)}")
    s = sets[0]
    expected = {
        "directory": "data",
        "data_format": "MRC",
        "num_images_or_tilt_series": LISTING_COUNT,
        "frames_per_image": 1,
        "voxel_type": "32 BIT FLOAT",
        "image_width": "4096",
        "image_height": "4096",
    }
    for key, value in expected.items():
        if s.get(key) != value:
            raise SourceError(f"imageset {key} = {s.get(key)!r}, expected {value!r}")
    if abs(float(s.get("pixel_width", 0)) - 1.77) > 1e-6:
        raise SourceError("unexpected pixel width")
    if "24 raw movie frames" not in str(s.get("details", "")):
        raise SourceError("imageset details no longer describe the 24-frame average")
    return {"title": entry["title"], "doi": entry["entry_doi"], "images": s["num_images_or_tilt_series"]}


def check_license(path: Path) -> None:
    text = path.read_text(encoding="utf-8", errors="replace")
    text = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", text)))
    if LICENSE_SENTENCE not in text:
        raise SourceError("EMPIAR FAQ no longer states the CC0 licence sentence")


def check_listing(path: Path) -> list[str]:
    """data/ must hold exactly 84 Falcon .mrc files listed as 64M (plus their .coord files)."""
    text = path.read_text(encoding="utf-8", errors="replace")
    rows = re.findall(r'<a href="([^"?/]+)">[^<]*</a></td><td[^>]*>[^<]*</td><td[^>]*>\s*([^<]*?)\s*</td>', text)
    mrcs = {n: size for n, size in rows if n.endswith(".mrc")}
    others = [n for n, _ in rows if not n.endswith(".mrc") and not n.endswith(".coord")]
    if len(mrcs) != LISTING_COUNT or others:
        raise SourceError(f"listing has {len(mrcs)} .mrc files and unexpected entries {others[:5]}")
    for name, size in mrcs.items():
        if not NAME_RE.match(name) or size != "64M":
            raise SourceError(f"unexpected listing row {name} {size}")
    return sorted(mrcs)


# ------------------------------------------------------------------ MRC header


def parse_header(raw: bytes) -> dict[str, object]:
    if len(raw) != HEADER_BYTES:
        raise SourceError(f"header has {len(raw)} bytes")
    ints = struct.unpack("<10i", raw[:40])
    cell = struct.unpack("<6f", raw[40:64])
    mapcrs = struct.unpack("<3i", raw[64:76])
    dmin, dmax, dmean = struct.unpack("<3f", raw[76:88])
    ispg, nsymbt = struct.unpack("<2i", raw[88:96])
    origin = struct.unpack("<3f", raw[196:208])
    rms = struct.unpack("<f", raw[216:220])[0]
    nlabl = struct.unpack("<i", raw[220:224])[0]
    problems = []
    if ints != (NX, NY, NZ, 2, 0, 0, 0, NX, NY, NZ):
        problems.append(f"nx/ny/nz/mode/start/m = {ints}")
    if cell != (0.0, 0.0, 0.0, 90.0, 90.0, 90.0):
        problems.append(f"cell = {cell}")
    if mapcrs != (1, 2, 3):
        problems.append(f"mapc/mapr/maps = {mapcrs}")
    if ispg != 0 or nsymbt != 0:
        problems.append(f"ispg/nsymbt = {ispg}/{nsymbt}")
    if raw[96:196] != bytes(100):
        problems.append("extra bytes 96-195 not zero")
    if origin != (0.0, 0.0, 0.0):
        problems.append(f"origin = {origin}")
    if raw[208:212] != b"MAP " or raw[212:214] != b"\x44\x41":
        problems.append(f"map/stamp = {raw[208:216]!r}")
    if nlabl != 10 or raw[224:1024].strip(b"\0 ") != b"":
        problems.append(f"labels: nlabl={nlabl} non-blank text present")
    if not (0.0 < dmin < dmean < dmax < MAX_ABS) or not (MIN_MEAN <= dmean <= MAX_MEAN):
        problems.append(f"dmin/dmax/dmean = {dmin}/{dmax}/{dmean}")
    if not (MIN_STD <= rms <= 20000.0):
        problems.append(f"rms = {rms}")
    if problems:
        raise SourceError("MRC header check failed: " + "; ".join(problems))
    return {"header_dmin": dmin, "header_dmax": dmax, "header_dmean": dmean, "header_rms": rms}


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# ------------------------------------------------------------------ data statistics


def data_stats(block: bytes, header: dict[str, object]) -> dict[str, object]:
    """Statistics and degeneracy checks of one 4096x4096 little-endian float32 block."""
    if len(block) != DATA_BYTES:
        raise SourceError(f"data block has {len(block)} bytes, expected {DATA_BYTES}")
    values = array("f")
    values.frombytes(block)
    bits = array("I")
    bits.frombytes(block)
    if sys.byteorder != "little":
        values.byteswap()
        bits.byteswap()
    total = math.fsum(values)
    if not math.isfinite(total):
        raise SourceError("data block contains NaN or Inf")
    mean = total / VALUE_COUNT
    sq = math.fsum((x - mean) * (x - mean) for x in values)
    std = math.sqrt(sq / VALUE_COUNT)
    minimum, maximum = min(values), max(values)
    negative_zero = sum(1 for b in bits if b == 0x80000000)

    # Modal count: bucket the bit patterns by their low 24 bits (an upper bound on
    # the count of every value in the bucket), then count exactly the values whose
    # bucket holds at least HEAVY_BUCKET entries.
    buckets = array("I", bytes(4 * (1 << 24)))
    for b in bits:
        buckets[b & 0xFFFFFF] += 1
    heavy = {i for i, c in enumerate(buckets) if c >= HEAVY_BUCKET}
    max_bucket = max(buckets)
    distinct_buckets = (1 << 24) - buckets.count(0)
    del buckets
    exact: dict[int, int] = {}
    if heavy:
        for b in bits:
            if (b & 0xFFFFFF) in heavy:
                exact[b] = exact.get(b, 0) + 1
    if exact:
        modal_bits, modal_count = max(exact.items(), key=lambda kv: (kv[1], -kv[0]))
        modal_value = struct.unpack("<f", struct.pack("<I", modal_bits))[0]
    else:
        modal_count, modal_value = None, None

    # Run structure per row: pixels equal to their left neighbour, leading and
    # trailing constant runs (edge padding), duplicated rows.
    equal_left = 0
    left_pad_max = 0
    right_pad_max = 0
    duplicate_rows = 0
    constant_rows = 0
    previous_row = None
    for r in range(NY):
        row = values[r * NX:(r + 1) * NX]
        raw_row = block[r * ROW_BYTES:(r + 1) * ROW_BYTES]
        if raw_row == previous_row:
            duplicate_rows += 1
        previous_row = raw_row
        eq = sum(1 for a, b in zip(row, row[1:]) if a == b)
        equal_left += eq
        if eq == NX - 1:
            constant_rows += 1
        first, last = row[0], row[-1]
        lead = 0
        while lead < NX and row[lead] == first:
            lead += 1
        trail = 0
        while trail < NX and row[NX - 1 - trail] == last:
            trail += 1
        left_pad_max = max(left_pad_max, lead)
        right_pad_max = max(right_pad_max, trail)

    stats = {
        "minimum": minimum,
        "maximum": maximum,
        "mean": round(mean, 6),
        "std": round(std, 6),
        "negative_zero_count": negative_zero,
        "modal_value": modal_value,
        "modal_count": modal_count,
        "modal_fraction": None if modal_count is None else round(modal_count / VALUE_COUNT, 8),
        "max_bucket_count": max_bucket,
        "distinct_low24_patterns": distinct_buckets,
        "equal_left_count": equal_left,
        "equal_left_fraction": round(equal_left / VALUE_COUNT, 8),
        "left_pad_max": left_pad_max,
        "right_pad_max": right_pad_max,
        "duplicate_rows": duplicate_rows,
        "constant_rows": constant_rows,
        "mean_vs_header_dmean": round(mean / float(header["header_dmean"]) - 1.0, 8),
        "min_equals_header_dmin": minimum == header["header_dmin"],
        "max_equals_header_dmax": maximum == header["header_dmax"],
        "zlib1_ratio": round(len(zlib.compress(block, 1)) / DATA_BYTES, 6),
    }
    problems = []
    if not (MIN_MEAN <= mean <= MAX_MEAN):
        problems.append(f"mean {mean}")
    if std < MIN_STD:
        problems.append(f"std {std}")
    if minimum <= 0.0 or maximum >= MAX_ABS:
        problems.append(f"range {minimum}..{maximum}")
    if distinct_buckets < min(MIN_DISTINCT, VALUE_COUNT // 4):
        problems.append(f"only {distinct_buckets} distinct low-24-bit patterns")
    if max_bucket > MAX_MODAL_FRACTION * VALUE_COUNT:
        problems.append(f"bucket count {max_bucket} exceeds modal limit")
    if stats["equal_left_fraction"] > MAX_EQUAL_LEFT_FRACTION:
        problems.append(f"equal-left fraction {stats['equal_left_fraction']}")
    if duplicate_rows > MAX_DUPLICATE_ROWS or constant_rows > 0:
        problems.append(f"duplicate rows {duplicate_rows}, constant rows {constant_rows}")
    if abs(stats["mean_vs_header_dmean"]) > MAX_MEAN_VS_HEADER:
        problems.append(f"mean deviates from header DMEAN by {stats['mean_vs_header_dmean']}")
    if problems:
        raise SourceError("data check failed: " + "; ".join(problems))
    return stats


STATS_KEYS = [
    "minimum", "maximum", "mean", "std", "negative_zero_count", "modal_value", "modal_count",
    "modal_fraction", "max_bucket_count", "distinct_low24_patterns", "equal_left_count",
    "equal_left_fraction", "left_pad_max", "right_pad_max", "duplicate_rows", "constant_rows",
    "mean_vs_header_dmean", "min_equals_header_dmin", "max_equals_header_dmax", "zlib1_ratio",
]


# ------------------------------------------------------------------ file checks


def check_file(path: Path, name: str, full: bool = True) -> dict[str, object]:
    pin = pin_for(name)
    if not path.is_file() or path.stat().st_size != FILE_SIZE:
        raise SourceError(f"{path.name}: size {path.stat().st_size if path.exists() else 'missing'} != {FILE_SIZE}")
    raw = path.read_bytes()
    if sha256_bytes(raw[:HEADER_BYTES]) != pin["header_sha256"]:
        raise SourceError(f"{name}: header SHA-256 differs from pin")
    header = parse_header(raw[:HEADER_BYTES])
    if sha256_bytes(raw[PROBE_START:PROBE_START + PROBE_BYTES]) != pin["probe_sha256"]:
        raise SourceError(f"{name}: centre-row probe SHA-256 differs from pin")
    file_sha = sha256_bytes(raw)
    if pin["file_sha256"] and file_sha != pin["file_sha256"]:
        raise SourceError(f"{name}: file SHA-256 differs from pin")
    report: dict[str, object] = {
        "slot": int(pin["slot"]),
        "listing_index": int(pin["listing_index"]),
        "file_name": name,
        "acquisition_datetime": acquisition_datetime(name),
        "file_sha256": file_sha,
        "file_sha256_pinned": bool(pin["file_sha256"]),
        **header,
    }
    if full:
        block = raw[HEADER_BYTES:]
        report.update(data_stats(block, header))
        report["sha256"] = sha256_bytes(block)
    return report


def scan_all(download_dir: Path, require_hash: bool) -> list[dict[str, object]]:
    reports = []
    for pin in load_pins():
        name = pin["file_name"]
        if require_hash and not pin["file_sha256"]:
            raise SourceError(f"{name}: whole-file SHA-256 not pinned (use --allow-unpinned)")
        report = check_file(download_dir / "mrc" / name, name)
        print(f"ok slot={report['slot']:02d} {name} mean={report['mean']:.1f} std={report['std']:.1f} "
              f"modal={report['modal_count']} eqleft={report['equal_left_fraction']} "
              f"duprows={report['duplicate_rows']} pads={report['left_pad_max']}/{report['right_pad_max']}",
              flush=True)
        reports.append(report)
    return reports


def summarize(reports: list[dict[str, object]]) -> dict[str, object]:
    means = [float(r["mean"]) for r in reports]
    summary = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_count": len(reports),
        "value_count": len(reports) * VALUE_COUNT,
        "total_size_bytes": len(reports) * DATA_BYTES,
        "selected_listing_indices": selected_indices(),
        "unique_payloads": len({r["sha256"] for r in reports}),
        "global_minimum": min(float(r["minimum"]) for r in reports),
        "global_maximum": max(float(r["maximum"]) for r in reports),
        "minimum_mean": min(means),
        "median_mean": statistics.median(means),
        "maximum_mean": max(means),
        "median_std": statistics.median(float(r["std"]) for r in reports),
        "maximum_modal_fraction": max(float(r["modal_fraction"] or 0.0) for r in reports),
        "maximum_equal_left_fraction": max(float(r["equal_left_fraction"]) for r in reports),
        "maximum_duplicate_rows": max(int(r["duplicate_rows"]) for r in reports),
        "median_zlib1_ratio": statistics.median(float(r["zlib1_ratio"]) for r in reports),
        "first_acquisition": min(str(r["acquisition_datetime"]) for r in reports),
        "last_acquisition": max(str(r["acquisition_datetime"]) for r in reports),
        "output_digest": hashlib.sha256(
            "".join(f"{output_name(int(r['slot']), str(r['file_name']))}\t{r['sha256']}\n" for r in reports).encode()
        ).hexdigest(),
    }
    if summary["unique_payloads"] != len(reports):
        raise SourceError("duplicate micrograph payloads")
    if EXPECTED_OUTPUT_DIGEST and summary["output_digest"] != EXPECTED_OUTPUT_DIGEST:
        raise SourceError(f"output digest {summary['output_digest']} != pinned {EXPECTED_OUTPUT_DIGEST}")
    return summary


def index_row(report: dict[str, object], sample_path: str) -> dict[str, object]:
    name = str(report["file_name"])
    row = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "role": "primary",
        "sample_path": sample_path,
        "numeric_kind": "float",
        "bit_width": 32,
        "endianness": "little",
        "element_size_bytes": 4,
        "sample_size_bytes": DATA_BYTES,
        "value_count": VALUE_COUNT,
        "sample_format": "raw homogeneous little-endian IEEE-754 float32 micrograph raster",
        "sample_geometry": "detector_frame_raster_2d",
        "sample_rank": 2,
        "sample_shape": [NY, NX],
        "sample_axes": ["detector_row_y", "detector_column_x"],
        "natural_record_kind": "integrated_micrograph",
        "source_url": file_url(name),
        "source_file": name,
        "source_size_bytes": FILE_SIZE,
        "source_byte_range": [HEADER_BYTES, FILE_SIZE - 1],
        "source_file_sha256": report["file_sha256"],
        "slot": report["slot"],
        "listing_index": report["listing_index"],
        "acquisition_datetime": report["acquisition_datetime"],
        "pixel_size_angstrom": 1.77,
        "header_dmin": report["header_dmin"],
        "header_dmax": report["header_dmax"],
        "header_dmean": report["header_dmean"],
        "header_rms": report["header_rms"],
        "sha256": report["sha256"],
    }
    for key in STATS_KEYS:
        row[key] = report[key]
    return row


# ------------------------------------------------------------------ build / verify


def build(args: argparse.Namespace) -> None:
    reports = scan_all(args.download_dir, require_hash=not args.allow_unpinned)
    summary = summarize(reports)
    series_dir = args.data_root / "samples" / DATASET_ID / SERIES_ID
    if series_dir.exists():
        shutil.rmtree(series_dir)
    series_dir.mkdir(parents=True)
    rows = []
    for report in reports:
        name = str(report["file_name"])
        raw = (args.download_dir / "mrc" / name).read_bytes()
        block = raw[HEADER_BYTES:]
        if len(raw) != FILE_SIZE or sha256_bytes(block) != report["sha256"]:
            raise SourceError(f"source changed during build: {name}")
        output = series_dir / output_name(int(report["slot"]), name)
        output.write_bytes(block)  # MRC mode 2 with stamp 0x4441 is already little-endian float32
        rows.append(index_row(report, output.relative_to(args.data_root).as_posix()))
    index_path = args.data_root / "index" / DATASET_ID / "samples.jsonl"
    index_path.parent.mkdir(parents=True, exist_ok=True)
    with index_path.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, sort_keys=True) + "\n")
    stats_path = args.data_root / "filtered" / DATASET_ID / "ingest_stats.json"
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.write_text(json.dumps({**summary, "micrographs": reports}, indent=2, sort_keys=True) + "\n",
                          encoding="utf-8")
    print(json.dumps(summary, indent=2, sort_keys=True))


def independent_row_check(data: bytes, report: dict[str, object]) -> None:
    """A second, struct-based pass over the sample: finiteness, min, max, mean."""
    lo, hi, acc = math.inf, -math.inf, []
    for r in range(NY):
        row = struct.unpack_from(f"<{NX}f", data, r * ROW_BYTES)
        rlo, rhi = min(row), max(row)
        s = math.fsum(row)
        if not math.isfinite(s):
            raise SourceError("non-finite value in sample")
        lo, hi = min(lo, rlo), max(hi, rhi)
        acc.append(s)
    mean = math.fsum(acc) / VALUE_COUNT
    if lo != report["minimum"] or hi != report["maximum"] or abs(mean - float(report["mean"])) > 1e-3:
        raise SourceError(f"independent min/max/mean mismatch: {lo} {hi} {mean}")


def verify(args: argparse.Namespace) -> None:
    reports = scan_all(args.download_dir, require_hash=not args.allow_unpinned)
    summary = summarize(reports)
    index_path = args.data_root / "index" / DATASET_ID / "samples.jsonl"
    stats_path = args.data_root / "filtered" / DATASET_ID / "ingest_stats.json"
    if not index_path.is_file() or not stats_path.is_file():
        raise SourceError("missing index or ingest stats; run build.sh first")
    rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(rows) != SELECTED_COUNT:
        raise SourceError(f"index has {len(rows)} rows, expected {SELECTED_COUNT}")
    expected_paths = set()
    for row, report in zip(rows, reports, strict=True):
        name = str(report["file_name"])
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{output_name(int(report['slot']), name)}"
        expected_row = json.loads(json.dumps(index_row(report, rel)))
        if row != expected_row:
            diff = sorted(k for k in set(row) | set(expected_row) if row.get(k) != expected_row.get(k))
            raise SourceError(f"index row mismatch for {name}: {diff}")
        output = args.data_root / rel
        expected_paths.add(output.resolve())
        if not output.is_file() or output.stat().st_size != DATA_BYTES:
            raise SourceError(f"missing or mis-sized sample for {name}")
        data = output.read_bytes()
        source = (args.download_dir / "mrc" / name).read_bytes()
        if data != source[HEADER_BYTES:]:
            raise SourceError(f"sample for {name} is not the source data block")
        if sha256_bytes(data) != row["sha256"]:
            raise SourceError(f"sample hash mismatch for {name}")
        independent_row_check(data, report)
        print(f"verified {rel}", flush=True)
    actual = {p.resolve() for p in (args.data_root / "samples" / DATASET_ID).rglob("*") if p.is_file()}
    if actual != expected_paths:
        raise SourceError("sample directory contents do not match the index")
    stored = json.loads(stats_path.read_text(encoding="utf-8"))
    for key, value in summary.items():
        if stored.get(key) != json.loads(json.dumps(value)):
            raise SourceError(f"ingest statistic {key} differs: {stored.get(key)!r} != {value!r}")
    if stored.get("micrographs") != json.loads(json.dumps(reports)):
        raise SourceError("stored per-micrograph reports differ")
    manifest = tomllib.loads(args.manifest.read_text(encoding="utf-8"))
    series = manifest.get("series", [])
    if len(series) != 1 or series[0].get("id") != SERIES_ID:
        raise SourceError("manifest must declare exactly the one primary series")
    if (int(series[0]["sample_count"]) != summary["sample_count"]
            or int(series[0]["total_size_bytes"]) != summary["total_size_bytes"]):
        raise SourceError("manifest sample_count/total_size_bytes do not match realized output")
    print(json.dumps({
        "dataset_id": DATASET_ID,
        "verified_samples": summary["sample_count"],
        "verified_values": summary["value_count"],
        "verified_bytes": summary["total_size_bytes"],
        "global_range": [summary["global_minimum"], summary["global_maximum"]],
        "median_mean": summary["median_mean"],
        "maximum_modal_fraction": summary["maximum_modal_fraction"],
        "maximum_equal_left_fraction": summary["maximum_equal_left_fraction"],
        "output_digest": summary["output_digest"],
    }, indent=2, sort_keys=True))


# ------------------------------------------------------------------ CLI helpers


def cmd_pins(_args: argparse.Namespace) -> None:
    for pin in load_pins():
        name = pin["file_name"]
        print(f"{pin['slot']}\t{name}\t{file_url(name)}")


def cmd_check_file(args: argparse.Namespace) -> None:
    report = check_file(args.path, args.name, full=not args.quick)
    print(json.dumps({k: report[k] for k in report if k in ("file_name", "mean", "std", "modal_count",
                                                            "equal_left_fraction", "duplicate_rows",
                                                            "file_sha256")}, sort_keys=True))


def cmd_inventory(args: argparse.Namespace) -> None:
    files = []
    for pin in load_pins():
        p = args.download_dir / "mrc" / pin["file_name"]
        files.append({"slot": int(pin["slot"]), "file_name": pin["file_name"], "size_bytes": p.stat().st_size,
                      "file_sha256": sha256_bytes(p.read_bytes()), "url": file_url(pin["file_name"])})
    inventory = {"dataset_id": DATASET_ID, "license": "CC0-1.0", "files": files,
                 "download_bytes": sum(f["size_bytes"] for f in files),
                 "unpinned_file_sha256": [p["slot"] for p in load_pins() if not p["file_sha256"]]}
    (args.download_dir / "source_inventory.json").write_text(json.dumps(inventory, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: inventory[k] for k in ("download_bytes", "unpinned_file_sha256")}))


def cmd_selected(args: argparse.Namespace) -> None:
    names = check_listing(args.listing)
    for slot, index in enumerate(selected_indices()):
        print(f"{slot}\t{index}\t{names[index]}")


def cmd_probe_row(args: argparse.Namespace) -> None:
    header = args.header.read_bytes()
    parse_header(header)
    probe = args.probe.read_bytes()
    if len(probe) != PROBE_BYTES:
        raise SourceError("probe has wrong length")
    vals = struct.unpack(f"<{PROBE_BYTES // 4}f", probe)
    if not all(math.isfinite(v) and 0 < v < MAX_ABS for v in vals):
        raise SourceError("probe values out of range")
    if args.size != FILE_SIZE:
        raise SourceError(f"{args.name}: Content-Length {args.size} != {FILE_SIZE}")
    print(f"{args.slot}\t{args.index}\t{args.name}\t{args.size}\t{sha256_bytes(header)}\t{sha256_bytes(probe)}\t-")


def cmd_check_entry(args: argparse.Namespace) -> None:
    print(json.dumps(check_entry(args.path)))


def cmd_check_license(args: argparse.Namespace) -> None:
    check_license(args.path)
    print("licence sentence present")


def cmd_check_listing(args: argparse.Namespace) -> None:
    names = check_listing(args.path)
    pinned = [p["file_name"] for p in load_pins()]
    for slot, index in enumerate(selected_indices()):
        if names[index] != pinned[slot]:
            raise SourceError(f"listing index {index} is {names[index]}, pinned {pinned[slot]}")
    print(f"listing ok: {len(names)} micrographs; pinned selection matches")


def cmd_selftest(_args: argparse.Namespace) -> None:
    """Synthetic check of parse_header and data_stats on a small fake layout."""
    global NX, NY, VALUE_COUNT, DATA_BYTES, ROW_BYTES
    saved = (NX, NY, VALUE_COUNT, DATA_BYTES, ROW_BYTES)
    try:
        NX = NY = 64
        VALUE_COUNT = NX * NY
        DATA_BYTES = VALUE_COUNT * 4
        ROW_BYTES = NX * 4
        import random
        rng = random.Random(7)
        rows = []
        for r in range(NY):
            row = [70000.0 + rng.gauss(0, 2800) for _ in range(NX)]
            row[-5:] = [row[-6] + 1.5] * 5  # trailing pad of 5
            rows.append(row)
        rows[1] = list(rows[0])  # one duplicated row
        flat = [x for row in rows for x in row]
        block = struct.pack(f"<{VALUE_COUNT}f", *flat)
        stored = struct.unpack(f"<{VALUE_COUNT}f", block)
        mean = math.fsum(stored) / VALUE_COUNT
        header = {"header_dmean": mean, "header_dmin": min(stored), "header_dmax": max(stored)}
        s = data_stats(block, header)
        assert s["minimum"] == min(stored) and s["maximum"] == max(stored), s
        assert s["right_pad_max"] == 5 and s["left_pad_max"] == 1, s
        assert s["duplicate_rows"] == 1, s
        assert s["equal_left_count"] == NY * 4, s
        assert s["modal_count"] is None and s["max_bucket_count"] <= 10, s
        assert s["min_equals_header_dmin"] and s["max_equals_header_dmax"]
        # NaN must be rejected
        bad = bytearray(block)
        bad[100:104] = struct.pack("<f", float("nan"))
        try:
            data_stats(bytes(bad), header)
        except SourceError:
            pass
        else:
            raise AssertionError("NaN accepted")
        # constant block must be rejected
        try:
            data_stats(struct.pack(f"<{VALUE_COUNT}f", *([70000.0] * VALUE_COUNT)), header)
        except SourceError:
            pass
        else:
            raise AssertionError("constant block accepted")
    finally:
        NX, NY, VALUE_COUNT, DATA_BYTES, ROW_BYTES = saved
    # header parser on a synthetic header
    h = bytearray(HEADER_BYTES)
    struct.pack_into("<10i", h, 0, NX, NY, NZ, 2, 0, 0, 0, NX, NY, NZ)
    struct.pack_into("<6f", h, 40, 0, 0, 0, 90, 90, 90)
    struct.pack_into("<3i", h, 64, 1, 2, 3)
    struct.pack_into("<3f", h, 76, 2300.0, 89000.0, 70000.0)
    h[208:212] = b"MAP "
    h[212:214] = b"\x44\x41"
    struct.pack_into("<f", h, 216, 2700.0)
    struct.pack_into("<i", h, 220, 10)
    parse_header(bytes(h))
    struct.pack_into("<i", h, 92, 128)  # nsymbt != 0
    try:
        parse_header(bytes(h))
    except SourceError:
        pass
    else:
        raise AssertionError("nsymbt accepted")
    print("selftest ok")


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("constants").set_defaults(func=lambda a: print(FILE_SIZE, HEADER_BYTES, PROBE_START, PROBE_BYTES,
                                                                  SELECTED_COUNT))
    sub.add_parser("pins").set_defaults(func=cmd_pins)
    sub.add_parser("selftest").set_defaults(func=cmd_selftest)
    s = sub.add_parser("check-entry"); s.add_argument("path", type=Path); s.set_defaults(func=cmd_check_entry)
    s = sub.add_parser("check-license"); s.add_argument("path", type=Path); s.set_defaults(func=cmd_check_license)
    s = sub.add_parser("check-listing"); s.add_argument("path", type=Path); s.set_defaults(func=cmd_check_listing)
    s = sub.add_parser("check-file")
    s.add_argument("path", type=Path); s.add_argument("name"); s.add_argument("--quick", action="store_true")
    s.set_defaults(func=cmd_check_file)
    s = sub.add_parser("inventory"); s.add_argument("--download-dir", type=Path, required=True)
    s.set_defaults(func=cmd_inventory)
    s = sub.add_parser("selected"); s.add_argument("listing", type=Path); s.set_defaults(func=cmd_selected)
    s = sub.add_parser("probe-row")
    for a in ("--slot", "--index", "--size"):
        s.add_argument(a, type=int, required=True)
    s.add_argument("--name", required=True)
    s.add_argument("--header", type=Path, required=True)
    s.add_argument("--probe", type=Path, required=True)
    s.set_defaults(func=cmd_probe_row)
    for name, func in (("build", build), ("verify", verify)):
        s = sub.add_parser(name)
        s.add_argument("--download-dir", type=Path, required=True)
        s.add_argument("--data-root", type=Path, required=True)
        s.add_argument("--allow-unpinned", action="store_true")
        if name == "verify":
            s.add_argument("--manifest", type=Path, required=True)
        s.set_defaults(func=func)
    args = p.parse_args()
    try:
        args.func(args)
    except SourceError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
