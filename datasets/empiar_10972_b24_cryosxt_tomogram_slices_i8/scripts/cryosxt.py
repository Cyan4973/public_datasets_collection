#!/usr/bin/env python3
"""EMPIAR-10972 cryo soft-X-ray tomograms (Diamond B24): validate, select, build, verify.

Pure standard library. Each source tomogram is an IMOD MRC file: a 1024-byte
header (no extended header), then nz sections of nx*ny voxels stored x fastest,
then y, then z. The selected tomograms are mode 0 with the IMOD stamp and
imodFlags bit 0 set, i.e. SIGNED 8-bit voxels. One sample is one complete
946x946 XY section, range-fetched from byte 1024 + z*946*946.

Sub-commands (see download.sh, discover.sh, build.sh, verify.sh):
  parse-header FILE              print the header fields as JSON
  check-header KEY FILE SIZE     validate a fetched header against the pins
  profile-row KEY Z BODY HEAD    parse one multipart strided-row probe -> TSV row
  select                         recompute the slice selection from z_profiles.tsv
  plan                           key, z, url, first byte, last byte, pinned sha256
  check-slice KEY Z FILE         size / pin / non-constant check of a fetched slice
  check-entry FILE               EMPIAR API entry checks
  check-license FILE             EMPIAR FAQ CC0 sentence check
  record-sha DOWNLOAD_DIR        print slices.tsv with sha256 of the local slices
  build / verify                 see --help
"""
from __future__ import annotations

import argparse
import array
import collections
import csv
import hashlib
import json
import math
import re
import shutil
import struct
import sys
import tomllib
import zlib
from fractions import Fraction
from pathlib import Path

DATASET_ID = "empiar_10972_b24_cryosxt_tomogram_slices_i8"
SERIES_ID = "u2os_cryosxt_xy_slice_i8"
ENTRY_KEY = "EMPIAR-10972"
ENTRY_TITLE_FRAGMENT = "cryo-soft-X-ray tomography reveals remodelling of cytoplasmic vesicles and mitochondria during HSV-1 infection"
BASE_URL = "https://ftp.ebi.ac.uk/empiar/world_availability/10972/data"
LICENSE_SENTENCE = (
    "All data in EMPIAR is freely and publicly available to the global community under the CC0 license"
)

NX = NY = 946
SLICE_BYTES = NX * NY  # 894,916
HEADER_BYTES = 1024
IMOD_STAMP = 1146047817  # b"IMOD" little-endian

# z-profile probe geometry (discover.sh): every 12th section starting at 6,
# 32 rows per probed section (rows 15, 45, ..., 945).
PROFILE_Z_START = 6
PROFILE_Z_STEP = 12
PROFILE_ROWS = tuple(range(15, NY, 30))

# Selection rule (applied to scripts/z_profiles.tsv).
SLICES_PER_TOMOGRAM = 30
WINDOW_FRACTION = Fraction(1, 4)  # threshold = sd_min + 1/4 (sd_max - sd_min)
WINDOW_MIN_SD = 4.0
WINDOW_MAX_MODAL_FRACTION = 0.12  # probe margin below the 0.15 full-slice rule

# Degeneracy rule for every emitted full slice (build and verify).
MIN_SD = 4.0
MAX_MODAL_FRACTION = 0.15
MIN_DISTINCT = 64
MAX_BORDER_CONSTANT_LINES = 48  # transform-fill rows/columns at the y/x borders (5%)

SCRIPT_DIR = Path(__file__).resolve().parent
TOMOGRAMS_TSV = SCRIPT_DIR / "tomograms.tsv"
PROFILES_TSV = SCRIPT_DIR / "z_profiles.tsv"
SLICES_TSV = SCRIPT_DIR / "slices.tsv"


class SourceError(RuntimeError):
    pass


# ------------------------------------------------------------------ pins


def read_tsv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle, delimiter="\t"))


def load_tomograms() -> dict[str, dict[str, str]]:
    rows = read_tsv(TOMOGRAMS_TSV)
    out: dict[str, dict[str, str]] = {}
    for row in rows:
        if row["key"] in out:
            raise SourceError(f"duplicate tomogram key {row['key']}")
        out[row["key"]] = row
    return out


def load_profiles() -> dict[str, list[dict[str, object]]]:
    out: dict[str, list[dict[str, object]]] = collections.defaultdict(list)
    for row in read_tsv(PROFILES_TSV):
        out[row["key"]].append({"z": int(row["z"]), "sd": float(row["sd"]), "modal_fraction": float(row["modal_fraction"])})
    for key in out:
        out[key].sort(key=lambda r: r["z"])
    return out


def load_slices() -> list[dict[str, str]]:
    return read_tsv(SLICES_TSV)


def source_url(tomo: dict[str, str]) -> str:
    return f"{BASE_URL}/{tomo['path']}"


def slice_name(key: str, z: int) -> str:
    return f"{key}_z{z:04d}.i8"


def output_name(key: str, z: int) -> str:
    return f"{key}_z{z:04d}_h{NY}_w{NX}_i8.bin"


# ------------------------------------------------------------------ MRC header


def parse_header(raw: bytes) -> dict[str, object]:
    if len(raw) != HEADER_BYTES:
        raise SourceError(f"header has {len(raw)} bytes, expected {HEADER_BYTES}")
    nx, ny, nz, mode = struct.unpack_from("<4i", raw, 0)
    mx, my, mz = struct.unpack_from("<3i", raw, 28)
    dmin, dmax, dmean = struct.unpack_from("<3f", raw, 76)
    nsymbt = struct.unpack_from("<i", raw, 92)[0]
    stamp = struct.unpack_from("<i", raw, 152)[0]
    flags = raw[156]
    nlabl = struct.unpack_from("<i", raw, 220)[0]
    labels = []
    if 0 <= nlabl <= 10:
        labels = [raw[224 + 80 * i : 304 + 80 * i].decode("latin-1").rstrip() for i in range(nlabl)]
    return {
        "nx": nx, "ny": ny, "nz": nz, "mode": mode, "mx": mx, "my": my, "mz": mz,
        "dmin": dmin, "dmax": dmax, "dmean": round(dmean, 4), "nsymbt": nsymbt,
        "imod_stamp": stamp, "imod_flags": flags, "map": raw[208:212].decode("latin-1"),
        "nlabl": nlabl, "labels": labels,
    }


def validate_header(raw: bytes, tomo: dict[str, str], file_size: int | None) -> dict[str, object]:
    h = parse_header(raw)
    problems = []
    if h["mode"] != 0:
        problems.append(f"mode {h['mode']} != 0")
    if h["imod_stamp"] != IMOD_STAMP:
        problems.append(f"imodStamp {h['imod_stamp']} != {IMOD_STAMP}")
    if not (int(h["imod_flags"]) & 1):
        problems.append(f"imodFlags {h['imod_flags']} lacks bit 0 (signed bytes)")
    if (h["nx"], h["ny"]) != (NX, NY):
        problems.append(f"nx,ny {h['nx']},{h['ny']} != {NX},{NY}")
    if h["nz"] != int(tomo["nz"]):
        problems.append(f"nz {h['nz']} != pinned {tomo['nz']}")
    if h["nsymbt"] != 0:
        problems.append(f"nsymbt {h['nsymbt']} != 0")
    if h["map"] != "MAP ":
        problems.append(f"MAP tag {h['map']!r}")
    if (h["dmin"], h["dmax"]) != (-128.0, 127.0):
        problems.append(f"dmin/dmax {h['dmin']}/{h['dmax']} != -128/127")
    if not any(label.startswith("TILT: Tomographic reconstruction") for label in h["labels"]):
        problems.append("no IMOD 'TILT: Tomographic reconstruction' history label")
    expected_size = HEADER_BYTES + NX * NY * int(tomo["nz"])
    if int(tomo["size_bytes"]) != expected_size:
        problems.append(f"pinned size {tomo['size_bytes']} != 1024 + nx*ny*nz = {expected_size}")
    if file_size is not None and file_size != int(tomo["size_bytes"]):
        problems.append(f"server file size {file_size} != pinned {tomo['size_bytes']}")
    digest = hashlib.sha256(raw).hexdigest()
    if digest != tomo["header_sha256"]:
        problems.append(f"header sha256 {digest} != pinned {tomo['header_sha256']}")
    if problems:
        raise SourceError(f"{tomo['key']}: invalid header: " + "; ".join(problems))
    return h


# ------------------------------------------------------------------ z profiles and selection


def parse_multipart(body: bytes, head: bytes) -> list[tuple[int, bytes]]:
    match = re.search(rb"boundary=([^\s;]+)", head, re.I)
    if not match:
        raise SourceError("probe response is not multipart/byteranges")
    boundary = b"--" + match.group(1).strip(b'"')
    parts = []
    for chunk in body.split(boundary)[1:]:
        if chunk.startswith(b"--"):
            break
        part_head, _, data = chunk.partition(b"\r\n\r\n")
        cr = re.search(rb"Content-Range:\s*bytes (\d+)-(\d+)/(\d+)", part_head, re.I)
        if not cr:
            raise SourceError("multipart part without Content-Range")
        start, end = int(cr.group(1)), int(cr.group(2))
        payload = data[: end - start + 1]
        if len(payload) != end - start + 1 or data[end - start + 1 :] not in (b"\r\n", b""):
            raise SourceError("truncated multipart part")
        parts.append((start, payload))
    return parts


def profile_row(key: str, z: int, body: bytes, head: bytes) -> str:
    parts = parse_multipart(body, head)
    base = HEADER_BYTES + z * SLICE_BYTES
    expected = [base + row * NX for row in PROFILE_ROWS]
    if [start for start, _ in parts] != expected or any(len(p) != NX for _, p in parts):
        raise SourceError(f"{key} z={z}: probe parts do not match the strided-row request")
    hist = collections.Counter()
    for _, payload in parts:
        hist.update(payload)
    st = signed_hist_stats(hist)
    return "\t".join(str(v) for v in (key, z, len(parts), st["mean"], st["sd"], st["distinct_values"], st["modal_value"], st["modal_fraction"], st["minimum"], st["maximum"]))


def select_window(profile: list[dict[str, object]]) -> tuple[int, int, float]:
    sds = [float(p["sd"]) for p in profile]
    lo_sd, hi_sd = min(sds), max(sds)
    threshold = max(WINDOW_MIN_SD, float(Fraction(lo_sd) + WINDOW_FRACTION * (Fraction(hi_sd) - Fraction(lo_sd))))
    ok = [sds[i] >= threshold and float(profile[i]["modal_fraction"]) <= WINDOW_MAX_MODAL_FRACTION for i in range(len(profile))]
    candidates = [i for i in range(len(profile)) if ok[i]]
    if not candidates:
        raise SourceError("no probed section qualifies")
    peak = max(candidates, key=lambda i: (sds[i], -i))
    first = last = peak
    while first > 0 and ok[first - 1]:
        first -= 1
    while last + 1 < len(profile) and ok[last + 1]:
        last += 1
    return int(profile[first]["z"]), int(profile[last]["z"]), threshold


def selection() -> list[tuple[str, int]]:
    tomograms = load_tomograms()
    profiles = load_profiles()
    out = []
    for key in tomograms:
        prof = profiles.get(key)
        if not prof:
            raise SourceError(f"no z profile for {key}")
        zs = [int(p["z"]) for p in prof]
        nz = int(tomograms[key]["nz"])
        if zs != list(range(PROFILE_Z_START, nz, PROFILE_Z_STEP)):
            raise SourceError(f"{key}: z profile is incomplete or off-grid")
        lo, hi, _ = select_window(prof)
        n = SLICES_PER_TOMOGRAM
        picks = [lo + ((hi - lo) * k * 2 + (n - 1)) // (2 * (n - 1)) for k in range(n)]
        if len(set(picks)) != n:
            raise SourceError(f"{key}: window {lo}..{hi} too narrow for {n} distinct slices")
        out.extend((key, z) for z in picks)
    return out


def check_slice_table() -> list[dict[str, str]]:
    rows = load_slices()
    chosen = selection()
    if [(r["key"], int(r["z"])) for r in rows] != chosen:
        raise SourceError("scripts/slices.tsv does not match the selection recomputed from z_profiles.tsv")
    return rows


# ------------------------------------------------------------------ statistics


def to_signed(byte: int) -> int:
    return byte - 256 if byte > 127 else byte


def exact_mean_sd(n: int, s: int, ss: int) -> tuple[float, float]:
    mean = s / n
    var = Fraction(n * ss - s * s, n * n)
    return round(mean, 6), round(math.sqrt(var), 6)


def signed_hist_stats(hist: collections.Counter) -> dict[str, object]:
    signed = {to_signed(b): c for b, c in hist.items()}
    n = sum(signed.values())
    s = sum(v * c for v, c in signed.items())
    ss = sum(v * v * c for v, c in signed.items())
    mean, sd = exact_mean_sd(n, s, ss)
    modal_value, modal_count = max(signed.items(), key=lambda item: (item[1], -item[0]))
    return {
        "minimum": min(signed),
        "maximum": max(signed),
        "distinct_values": len(signed),
        "mean": mean,
        "sd": sd,
        "modal_value": modal_value,
        "modal_fraction": round(modal_count / n, 6),
    }


def slice_stats(block: bytes) -> dict[str, object]:
    """Build-side statistics (histogram based)."""
    if len(block) != SLICE_BYTES:
        raise SourceError("slice has the wrong size")
    stats = signed_hist_stats(collections.Counter(block))
    row_flags = [block[r * NX : (r + 1) * NX].count(block[r * NX : r * NX + 1]) == NX for r in range(NY)]
    col_flags = [block[c::NX].count(block[c : c + 1]) == NY for c in range(NX)]
    stats.update({
        **line_summary("rows", row_flags),
        **line_summary("cols", col_flags),
        "zlib6_ratio": round(len(zlib.compress(block, 6)) / SLICE_BYTES, 6),
        "sha256": hashlib.sha256(block).hexdigest(),
    })
    return stats


def slice_stats_independent(block: bytes) -> dict[str, object]:
    """Verify-side statistics (signed array arithmetic, no histogram reuse)."""
    values = array.array("b", block)
    if len(values) != SLICE_BYTES:
        raise SourceError("slice has the wrong size")
    n = len(values)
    s = sum(values)
    ss = sum(v * v for v in values)
    mean, sd = exact_mean_sd(n, s, ss)
    counts: dict[int, int] = {}
    for v in values:
        counts[v] = counts.get(v, 0) + 1
    best = min(counts, key=lambda v: (-counts[v], v))
    row_flags = [min(values[r * NX : (r + 1) * NX]) == max(values[r * NX : (r + 1) * NX]) for r in range(NY)]
    col_flags = [min(values[c::NX]) == max(values[c::NX]) for c in range(NX)]
    return {
        "minimum": min(values),
        "maximum": max(values),
        "distinct_values": len(counts),
        "mean": mean,
        "sd": sd,
        "modal_value": best,
        "modal_fraction": round(counts[best] / n, 6),
        **line_summary("rows", row_flags),
        **line_summary("cols", col_flags),
        "zlib6_ratio": round(len(zlib.compress(values.tobytes(), 6)) / n, 6),
        "sha256": hashlib.sha256(values.tobytes()).hexdigest(),
    }


def line_summary(name: str, flags: list[bool]) -> dict[str, int]:
    """Constant lines split into leading/trailing border runs and interior lines."""
    lead = 0
    while lead < len(flags) and flags[lead]:
        lead += 1
    trail = 0
    while trail < len(flags) - lead and flags[len(flags) - 1 - trail]:
        trail += 1
    total = sum(flags)
    return {f"constant_{name}_leading": lead, f"constant_{name}_trailing": trail,
            f"constant_{name}_interior": total - lead - trail}


def degeneracy_problems(stats: dict[str, object]) -> list[str]:
    problems = []
    if stats["minimum"] == stats["maximum"]:
        problems.append("constant slice")
    if float(stats["sd"]) < MIN_SD:
        problems.append(f"sd {stats['sd']} < {MIN_SD}")
    if float(stats["modal_fraction"]) >= MAX_MODAL_FRACTION:
        problems.append(f"modal value {stats['modal_value']} covers {stats['modal_fraction']} >= {MAX_MODAL_FRACTION}")
    if int(stats["distinct_values"]) < MIN_DISTINCT:
        problems.append(f"only {stats['distinct_values']} distinct values")
    for name in ("rows", "cols"):
        border = int(stats[f"constant_{name}_leading"]) + int(stats[f"constant_{name}_trailing"])
        if border > MAX_BORDER_CONSTANT_LINES:
            problems.append(f"{border} constant border {name} > {MAX_BORDER_CONSTANT_LINES}")
        if int(stats[f"constant_{name}_interior"]):
            problems.append(f"{stats[f'constant_{name}_interior']} constant interior {name}")
    return problems


# ------------------------------------------------------------------ entry / licence


def check_entry(path: Path) -> None:
    data = json.loads(path.read_text(encoding="utf-8"))
    entry = data.get(ENTRY_KEY)
    if not isinstance(entry, dict):
        raise SourceError("EMPIAR entry JSON lacks EMPIAR-10972")
    if ENTRY_TITLE_FRAGMENT not in entry.get("title", ""):
        raise SourceError(f"unexpected entry title {entry.get('title')!r}")
    if entry.get("status") != "REL":
        raise SourceError(f"entry status {entry.get('status')!r} != REL")
    sets = entry.get("imagesets") or []
    if not any(s.get("num_images_or_tilt_series") == 14 and s.get("data_format") == "MRC"
               and str(s.get("image_width")) == "946" and str(s.get("image_height")) == "946" for s in sets):
        raise SourceError("entry no longer lists the 14 reconstructed 946x946 MRC volumes")
    print("entry ok: EMPIAR-10972 REL, 14 reconstructed 946x946 MRC volumes")


def check_license(path: Path) -> None:
    text = re.sub(r"\s+", " ", path.read_text(encoding="utf-8", errors="replace"))
    if LICENSE_SENTENCE not in text:
        raise SourceError("EMPIAR FAQ no longer contains the CC0 licence sentence")
    print("licence ok: EMPIAR FAQ CC0 sentence present")


# ------------------------------------------------------------------ build / verify


def index_row(key: str, z: int, tomo: dict[str, str], stats: dict[str, object], sample_path: str) -> dict[str, object]:
    return {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "role": "primary",
        "sample_path": sample_path,
        "numeric_kind": "int",
        "bit_width": 8,
        "endianness": "little",
        "element_size_bytes": 1,
        "sample_size_bytes": SLICE_BYTES,
        "value_count": SLICE_BYTES,
        "sample_format": "raw homogeneous int8 tomographic XY section",
        "sample_rank": 2,
        "sample_shape": [NY, NX],
        "sample_axes": ["y", "x"],
        "natural_record_kind": "cryo_sxt_tomogram_xy_section",
        "tomogram": key,
        "cell_line": tomo["cell_line"],
        "condition": tomo["condition"],
        "source_url": source_url(tomo),
        "source_byte_offset": HEADER_BYTES + z * SLICE_BYTES,
        "z_index": z,
        "tomogram_nz": int(tomo["nz"]),
        "minimum": stats["minimum"],
        "maximum": stats["maximum"],
        "distinct_values": stats["distinct_values"],
        "mean": stats["mean"],
        "sd": stats["sd"],
        "modal_value": stats["modal_value"],
        "modal_fraction": stats["modal_fraction"],
        "sha256": stats["sha256"],
    }


def scan(download_dir: Path, independent: bool) -> list[dict[str, object]]:
    tomograms = load_tomograms()
    rows = check_slice_table()
    for key, tomo in tomograms.items():
        validate_header((download_dir / "headers" / f"{key}.hdr").read_bytes(), tomo, None)
    reports = []
    seen = set()
    for row in rows:
        key, z = row["key"], int(row["z"])
        if row.get("sha256", "-") in ("", "-"):
            raise SourceError(f"{key} z={z}: slice sha256 not pinned in scripts/slices.tsv (run 'cryosxt.py record-sha')")
        path = download_dir / "slices" / slice_name(key, z)
        block = path.read_bytes()
        stats = slice_stats_independent(block) if independent else slice_stats(block)
        if stats["sha256"] != row["sha256"]:
            raise SourceError(f"{key} z={z}: sha256 {stats['sha256']} != pin {row['sha256']}")
        problems = degeneracy_problems(stats)
        if problems:
            raise SourceError(f"{key} z={z}: degenerate slice: " + "; ".join(problems))
        if stats["sha256"] in seen:
            raise SourceError(f"{key} z={z}: duplicate slice payload")
        seen.add(stats["sha256"])
        reports.append({"key": key, "z": z, **stats})
    return reports


def summarize(reports: list[dict[str, object]]) -> dict[str, object]:
    digest = hashlib.sha256("".join(f"{output_name(r['key'], r['z'])}\t{r['sha256']}\n" for r in reports).encode()).hexdigest()
    per = collections.Counter(r["key"] for r in reports)
    return {
        "sample_count": len(reports),
        "value_count": len(reports) * SLICE_BYTES,
        "total_size_bytes": len(reports) * SLICE_BYTES,
        "slices_per_tomogram": dict(sorted(per.items())),
        "global_minimum": min(r["minimum"] for r in reports),
        "global_maximum": max(r["maximum"] for r in reports),
        "sd_range": [min(r["sd"] for r in reports), max(r["sd"] for r in reports)],
        "modal_fraction_max": max(r["modal_fraction"] for r in reports),
        "zlib6_ratio_range": [min(r["zlib6_ratio"] for r in reports), max(r["zlib6_ratio"] for r in reports)],
        "output_digest": digest,
    }


def build(args: argparse.Namespace) -> None:
    tomograms = load_tomograms()
    reports = scan(args.download_dir, independent=False)
    series_dir = args.data_root / "samples" / DATASET_ID / SERIES_ID
    if series_dir.exists():
        shutil.rmtree(series_dir)
    series_dir.mkdir(parents=True)
    rows = []
    for rep in reports:
        key, z = str(rep["key"]), int(rep["z"])
        block = (args.download_dir / "slices" / slice_name(key, z)).read_bytes()
        if hashlib.sha256(block).hexdigest() != rep["sha256"]:
            raise SourceError(f"source changed during build: {key} z={z}")
        out = series_dir / output_name(key, z)
        out.write_bytes(block)
        rows.append(index_row(key, z, tomograms[key], rep, out.relative_to(args.data_root).as_posix()))
    index_path = args.data_root / "index" / DATASET_ID / "samples.jsonl"
    index_path.parent.mkdir(parents=True, exist_ok=True)
    with index_path.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, sort_keys=True) + "\n")
    summary = summarize(reports)
    stats_path = args.data_root / "filtered" / DATASET_ID / "build_stats.json"
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.write_text(json.dumps({**summary, "slices": reports}, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2, sort_keys=True))


def verify(args: argparse.Namespace) -> None:
    tomograms = load_tomograms()
    reports = scan(args.download_dir, independent=True)
    summary = summarize(reports)
    index_path = args.data_root / "index" / DATASET_ID / "samples.jsonl"
    stats_path = args.data_root / "filtered" / DATASET_ID / "build_stats.json"
    if not index_path.is_file() or not stats_path.is_file():
        raise SourceError("missing index or build stats; run build.sh first")
    rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(rows) != len(reports):
        raise SourceError(f"index has {len(rows)} rows, expected {len(reports)}")
    expected_paths = set()
    for row, rep in zip(rows, reports, strict=True):
        key, z = str(rep["key"]), int(rep["z"])
        expected = json.loads(json.dumps(index_row(key, z, tomograms[key], rep, f"samples/{DATASET_ID}/{SERIES_ID}/{output_name(key, z)}")))
        if row != expected:
            diff = sorted(k for k in set(row) | set(expected) if row.get(k) != expected.get(k))
            raise SourceError(f"index row mismatch for {key} z={z}: {diff}")
        out = args.data_root / row["sample_path"]
        expected_paths.add(out.resolve())
        if not out.is_file() or out.stat().st_size != SLICE_BYTES:
            raise SourceError(f"missing or mis-sized sample {row['sample_path']}")
        if out.read_bytes() != (args.download_dir / "slices" / slice_name(key, z)).read_bytes():
            raise SourceError(f"sample {row['sample_path']} differs from the fetched MRC section")
    actual = {p.resolve() for p in (args.data_root / "samples" / DATASET_ID).rglob("*") if p.is_file()}
    if actual != expected_paths:
        raise SourceError("sample directory contents do not match the index")
    stored = json.loads(stats_path.read_text(encoding="utf-8"))
    for key, value in summary.items():
        if json.loads(json.dumps(stored.get(key))) != json.loads(json.dumps(value)):
            raise SourceError(f"build statistic {key} differs: {stored.get(key)!r} != {value!r}")
    if stored.get("slices") != json.loads(json.dumps(reports)):
        raise SourceError("stored per-slice statistics differ from the independent recomputation")
    manifest = tomllib.loads(args.manifest.read_text(encoding="utf-8"))
    series = [s for s in manifest.get("series", []) if s.get("id") == SERIES_ID]
    if len(series) != 1 or len(manifest["series"]) != 1:
        raise SourceError("manifest must declare exactly the one primary series")
    if int(series[0]["sample_count"]) != summary["sample_count"] or int(series[0]["total_size_bytes"]) != summary["total_size_bytes"]:
        raise SourceError("manifest sample_count/total_size_bytes do not match realized output")
    print(json.dumps({"dataset_id": DATASET_ID, "verified_samples": summary["sample_count"],
                      "verified_bytes": summary["total_size_bytes"], "output_digest": summary["output_digest"]},
                     indent=2, sort_keys=True))


# ------------------------------------------------------------------ CLI


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("parse-header"); p.add_argument("file", type=Path)
    p = sub.add_parser("check-header"); p.add_argument("key"); p.add_argument("file", type=Path); p.add_argument("size", type=int)
    p = sub.add_parser("profile-row"); p.add_argument("key"); p.add_argument("z", type=int); p.add_argument("body", type=Path); p.add_argument("head", type=Path)
    sub.add_parser("select")
    sub.add_parser("plan")
    p = sub.add_parser("check-slice"); p.add_argument("key"); p.add_argument("z", type=int); p.add_argument("file", type=Path)
    p = sub.add_parser("check-entry"); p.add_argument("file", type=Path)
    p = sub.add_parser("check-license"); p.add_argument("file", type=Path)
    p = sub.add_parser("record-sha"); p.add_argument("download_dir", type=Path)
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--download-dir", type=Path, required=True)
        p.add_argument("--data-root", type=Path, required=True)
        if name == "verify":
            p.add_argument("--manifest", type=Path, required=True)
    args = parser.parse_args()
    try:
        if args.cmd == "parse-header":
            print(json.dumps(parse_header(args.file.read_bytes()), sort_keys=True))
        elif args.cmd == "check-header":
            tomo = load_tomograms()[args.key]
            h = validate_header(args.file.read_bytes(), tomo, args.size)
            print(f"header ok {args.key}: {h['nx']}x{h['ny']}x{h['nz']} mode {h['mode']} flags {h['imod_flags']} dmean {h['dmean']}")
        elif args.cmd == "profile-row":
            print(profile_row(args.key, args.z, args.body.read_bytes(), args.head.read_bytes()))
        elif args.cmd == "select":
            profiles = load_profiles()
            for key in load_tomograms():
                lo, hi, thr = select_window(profiles[key])
                print(f"# {key}: window z {lo}..{hi} (probe sd >= {thr:.3f})", file=sys.stderr)
            for key, z in selection():
                print(f"{key}\t{z}")
        elif args.cmd == "plan":
            tomograms = load_tomograms()
            for row in check_slice_table():
                key, z = row["key"], int(row["z"])
                start = HEADER_BYTES + z * SLICE_BYTES
                print("\t".join([key, str(z), source_url(tomograms[key]), str(start), str(start + SLICE_BYTES - 1), row.get("sha256", "")]))
        elif args.cmd == "check-slice":
            rows = {(r["key"], int(r["z"])): r for r in load_slices()}
            pin = rows[(args.key, args.z)].get("sha256", "-").strip("-")
            data = args.file.read_bytes()
            if len(data) != SLICE_BYTES:
                raise SourceError(f"{args.key} z={args.z}: {len(data)} bytes, expected {SLICE_BYTES}")
            digest = hashlib.sha256(data).hexdigest()
            if pin and digest != pin:
                raise SourceError(f"{args.key} z={args.z}: sha256 {digest} != pin {pin}")
            if data.count(data[:1]) == len(data):
                raise SourceError(f"{args.key} z={args.z}: constant slice")
            print(digest)
        elif args.cmd == "check-entry":
            check_entry(args.file)
        elif args.cmd == "check-license":
            check_license(args.file)
        elif args.cmd == "record-sha":
            print("key\tz\tsha256")
            for row in check_slice_table():
                data = (args.download_dir / "slices" / slice_name(row["key"], int(row["z"]))).read_bytes()
                if len(data) != SLICE_BYTES:
                    raise SourceError(f"{row['key']} z={row['z']}: wrong size")
                print(f"{row['key']}\t{row['z']}\t{hashlib.sha256(data).hexdigest()}")
        elif args.cmd == "build":
            build(args)
        elif args.cmd == "verify":
            verify(args)
    except (SourceError, OSError, KeyError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
