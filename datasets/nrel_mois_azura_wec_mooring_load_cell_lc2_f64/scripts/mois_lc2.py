#!/usr/bin/env python3
"""NREL MOIS / NWEI Azura mooring load cell LC2 (float64) recipe helpers.

Subcommands:
  check-download FILE SIZE MD5    validate one downloaded hourly LoadCell TDMS
                                  file (exact size, S3 single-part ETag = MD5,
                                  exact two-segment TDMS layout, 180,000 rows);
                                  print its SHA-256
  build                           emit the LC2 column of every pinned file as
                                  one raw little-endian float64 sample

Pure standard library. The TDMS reader below is general enough for NI TDMS
2.0 metadata (lead-in, object list, raw-data index, properties) and then
enforces the exact layout every MOIS LoadCell hourly file has:

  segment 0: ToC 0x06 (metadata + new object list), no raw data. Objects '/'
             (property name = file stem), /'LoadCell', and the five channels
             without raw data.
  segment 1: ToC 0x2E (metadata + new object list + raw data + interleaved).
             Objects /'LoadCell'/'Timestamp','LC1','LC2','LC3','LC4', each
             tdsTypeDoubleFloat (0x0A), dim 1, 1 value per chunk, property
             NI_ArrayColumn = 0..4. Raw data = rows of 5 little-endian f64
             [Timestamp, LC1, LC2, LC3, LC4]; it runs to end of file.
"""

from __future__ import annotations

import argparse
import array
import collections
import hashlib
import json
import math
import struct
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

DATASET_ID = "nrel_mois_azura_wec_mooring_load_cell_lc2_f64"
SERIES_ID = "lc2_mooring_tension_lbf_f64"
BASE_URL = "https://marine-energy-data.s3.amazonaws.com/"

ROWS = 180_000                      # 3,600 s at 50 Hz
COLS = 5                            # Timestamp, LC1, LC2, LC3, LC4
RAW_BYTES = ROWS * COLS * 8         # 7,200,000
LC2_COL = 2
SAMPLE_BYTES = ROWS * 8             # 1,440,000
SEG1_META = 365                     # second-segment metadata length
# File size = 28 + (207 + len(stem)) + 28 + 365 + 7,200,000
SIZE_BASE = 7_200_628

DT = 0.02                           # 50 Hz
DT_TOL = 1e-4
LABVIEW_EPOCH_OFFSET = 2_082_844_800  # seconds 1904-01-01 -> 1970-01-01 (UTC)

# Exact affine ADC lattice of the LC2 channel: value = OFFSET + k * STEP.
LC2_STEP = 0.088928741694
LC2_OFFSET = -0.028289670
LATTICE_TOL = 1e-8
# Constants the DAQ writes when a channel has failed (seen in 2015-08..10).
FAILURE_VALUES = {-746377.000894958, 745599.6}

# Quality screen (the same numbers are re-implemented in verify_lc2.py).
MIN_VALUE = -1500.0
MAX_VALUE = 6000.0
MEAN_MIN = -250.0
MEAN_MAX = 1500.0
MIN_DISTINCT = 2000
MAX_TOP_FRACTION = 0.05
MIN_LAG1 = 0.90
BLOCKS = 12                         # 5-minute blocks
BLOCK_LAG1 = 0.85
MIN_GOOD_BLOCKS = 10

CHANNELS = ["Timestamp", "LC1", "LC2", "LC3", "LC4"]
CHANNEL_PATHS = [f"/'LoadCell'/'{c}'" for c in CHANNELS]

TOC_META = 1 << 1
TOC_NEW_OBJ_LIST = 1 << 2
TOC_RAW = 1 << 3
TOC_INTERLEAVED = 1 << 5
TOC_BIG_ENDIAN = 1 << 6
TOC_DAQMX = 1 << 7
LEAD_IN = 28

FIXED_TYPES = {
    0x01: ("b", 1), 0x02: ("h", 2), 0x03: ("i", 4), 0x04: ("q", 8),
    0x05: ("B", 1), 0x06: ("H", 2), 0x07: ("I", 4), 0x08: ("Q", 8),
    0x09: ("f", 4), 0x0A: ("d", 8), 0x19: ("f", 4), 0x1A: ("d", 8),
    0x21: ("?", 1),
}
TYPE_STRING = 0x20
TYPE_TIMESTAMP = 0x44


class LayoutError(ValueError):
    pass


def fail(msg: str) -> None:
    raise SystemExit(f"ERROR: {msg}")


# --------------------------------------------------------------------------
# TDMS metadata
# --------------------------------------------------------------------------

class _Cursor:
    def __init__(self, buf: bytes):
        self.buf = buf
        self.pos = 0

    def take(self, n: int) -> bytes:
        if n < 0 or self.pos + n > len(self.buf):
            raise LayoutError("metadata truncated")
        out = self.buf[self.pos:self.pos + n]
        self.pos += n
        return out

    def u32(self) -> int:
        return struct.unpack("<I", self.take(4))[0]

    def u64(self) -> int:
        return struct.unpack("<Q", self.take(8))[0]

    def string(self) -> str:
        n = self.u32()
        if n > 4096:
            raise LayoutError(f"implausible string length {n}")
        try:
            return self.take(n).decode("utf-8")
        except UnicodeDecodeError as exc:
            raise LayoutError(f"invalid UTF-8 in metadata: {exc}") from None

    def value(self, dtype: int):
        if dtype in FIXED_TYPES:
            fmt, size = FIXED_TYPES[dtype]
            return struct.unpack("<" + fmt, self.take(size))[0]
        if dtype == TYPE_STRING:
            return self.string()
        if dtype == TYPE_TIMESTAMP:
            frac, secs = struct.unpack("<Qq", self.take(16))
            return ("timestamp", secs, frac)
        raise LayoutError(f"unsupported property type 0x{dtype:x}")


def parse_metadata(meta: bytes) -> list[dict]:
    cur = _Cursor(meta)
    count = cur.u32()
    if count > 64:
        raise LayoutError(f"implausible object count {count}")
    objs = []
    for _ in range(count):
        path = cur.string()
        idx = cur.u32()
        if idx == 0xFFFFFFFF:
            raw = None
        elif idx == 20:
            dtype, dim, nvalues = cur.u32(), cur.u32(), cur.u64()
            raw = (dtype, dim, nvalues)
        else:
            raise LayoutError(f"{path!r}: unsupported raw-data index 0x{idx:x}")
        props = {}
        for _ in range(cur.u32()):
            name = cur.string()
            props[name] = cur.value(cur.u32())
        objs.append({"path": path, "raw": raw, "props": props})
    if cur.pos != len(meta):
        raise LayoutError(f"{len(meta) - cur.pos} trailing metadata bytes")
    return objs


def read_lead_in(buf: bytes, where: int) -> tuple[int, int, int, int]:
    if len(buf) < LEAD_IN or buf[:4] != b"TDSm":
        raise LayoutError(f"no TDSm lead-in at byte {where}")
    toc = struct.unpack("<I", buf[4:8])[0]
    if toc & (TOC_BIG_ENDIAN | TOC_DAQMX):
        raise LayoutError(f"segment at {where}: big-endian or DAQmx ToC 0x{toc:x}")
    version, next_off, raw_off = struct.unpack("<IQQ", buf[8:28])
    if version != 4713:
        raise LayoutError(f"segment at {where}: TDMS version {version}")
    return toc, version, next_off, raw_off


def parse_layout(head: bytes, file_size: int, stem: str) -> int:
    """Validate the two-segment layout from the first bytes of a file.

    `head` must cover both lead-ins and both metadata blocks (1 KB is ample).
    Returns the absolute byte offset of the raw-data region.
    """
    toc0, _, next0, raw0 = read_lead_in(head[:LEAD_IN], 0)
    if toc0 != (TOC_META | TOC_NEW_OBJ_LIST) or raw0 != next0:
        raise LayoutError(f"segment 0: ToC 0x{toc0:x}, next {next0}, raw {raw0}")
    objs0 = parse_metadata(head[LEAD_IN:LEAD_IN + raw0])
    want0 = ["/", "/'LoadCell'"] + CHANNEL_PATHS
    if [o["path"] for o in objs0] != want0 or any(o["raw"] is not None for o in objs0):
        raise LayoutError("segment 0: unexpected object list")
    if objs0[0]["props"] != {"name": stem}:
        raise LayoutError(f"segment 0: root properties {objs0[0]['props']!r}, want name={stem!r}")
    if any(o["props"] for o in objs0[1:]):
        raise LayoutError("segment 0: unexpected group/channel properties")
    s1 = LEAD_IN + next0
    toc1, _, next1, raw1 = read_lead_in(head[s1:s1 + LEAD_IN], s1)
    want_toc1 = TOC_META | TOC_NEW_OBJ_LIST | TOC_RAW | TOC_INTERLEAVED
    if toc1 != want_toc1:
        raise LayoutError(f"segment 1: ToC 0x{toc1:x}, want 0x{want_toc1:x}")
    if raw1 != SEG1_META:
        raise LayoutError(f"segment 1: metadata length {raw1}, want {SEG1_META}")
    objs1 = parse_metadata(head[s1 + LEAD_IN:s1 + LEAD_IN + raw1])
    if [o["path"] for o in objs1] != CHANNEL_PATHS:
        raise LayoutError("segment 1: unexpected channel list")
    for col, o in enumerate(objs1):
        if o["raw"] != (0x0A, 1, 1):
            raise LayoutError(f"segment 1: {o['path']} raw index {o['raw']}, want DBL dim 1 x1")
        if o["props"] != {"NI_ArrayColumn": col}:
            raise LayoutError(f"segment 1: {o['path']} properties {o['props']!r}")
    raw_start = s1 + LEAD_IN + raw1
    if next1 - raw1 != RAW_BYTES:
        raise LayoutError(f"segment 1: raw size {next1 - raw1}, want {RAW_BYTES} ({ROWS} rows)")
    if s1 + LEAD_IN + next1 != file_size:
        raise LayoutError(f"segments end at {s1 + LEAD_IN + next1}, file size {file_size}")
    return raw_start


def stem_of(key: str) -> str:
    name = key.rsplit("/", 1)[-1]
    if not name.endswith("_LoadCell.tdms"):
        raise LayoutError(f"unexpected file name {name!r}")
    return name[: -len(".tdms")]


def expected_size(stem: str) -> int:
    return SIZE_BASE + len(stem.encode("utf-8"))


def hour_start_utc(stem: str) -> datetime:
    doy, hour, zero, year, tag = stem.split("_")
    if zero != "0" or tag != "LoadCell":
        raise LayoutError(f"unexpected file stem {stem!r}")
    return datetime(int(year), 1, 1, tzinfo=timezone.utc) + timedelta(days=int(doy) - 1, hours=int(hour))


# --------------------------------------------------------------------------
# Raw data and screen
# --------------------------------------------------------------------------

def read_rows(path: Path, key: str) -> tuple[array.array, int]:
    """Return (all values as f64 array, raw_start) after full layout checks."""
    stem = stem_of(key)
    size = path.stat().st_size
    if size != expected_size(stem):
        raise LayoutError(f"{path.name}: size {size}, want {expected_size(stem)}")
    with path.open("rb") as fh:
        head = fh.read(4096)
        raw_start = parse_layout(head, size, stem)
        fh.seek(raw_start)
        raw = fh.read(RAW_BYTES)
    if len(raw) != RAW_BYTES:
        raise LayoutError(f"{path.name}: short raw read")
    vals = array.array("d")
    vals.frombytes(raw)
    if sys.byteorder != "little":
        vals.byteswap()
    return vals, raw_start


def lag1(x) -> float:
    n = len(x)
    m = math.fsum(x) / n
    d = [v - m for v in x]
    den = math.fsum(v * v for v in d)
    if den <= 0:
        return 0.0
    return math.fsum(d[i] * d[i + 1] for i in range(n - 1)) / den


def screen(vals: array.array, stem: str) -> dict:
    """Apply the timing, lattice and quality screen. Raise LayoutError on failure."""
    ts = vals[0::COLS]
    lc2 = vals[LC2_COL::COLS]
    if len(ts) != ROWS or len(lc2) != ROWS:
        raise LayoutError("row count mismatch")
    start = hour_start_utc(stem).timestamp() + LABVIEW_EPOCH_OFFSET
    if abs(ts[0] - start) > 1.0:
        raise LayoutError(f"first timestamp {ts[0]!r} is not at the file hour {start}")
    for i in range(ROWS - 1):
        dt = ts[i + 1] - ts[i]
        if abs(dt - DT) > DT_TOL:
            raise LayoutError(f"timestamp step {dt!r} at row {i} (not 50 Hz)")
    for i, v in enumerate(lc2):
        if not math.isfinite(v) or v in FAILURE_VALUES:
            raise LayoutError(f"LC2 non-finite or failure value {v!r} at row {i}")
        k = round((v - LC2_OFFSET) / LC2_STEP)
        if abs(v - (LC2_OFFSET + k * LC2_STEP)) > LATTICE_TOL:
            raise LayoutError(f"LC2 value {v!r} at row {i} is off the ADC lattice")
    counts = collections.Counter(lc2)
    top_value, top_count = counts.most_common(1)[0]
    vmin, vmax = min(lc2), max(lc2)
    mean = math.fsum(lc2) / ROWS
    std = math.sqrt(max(math.fsum((v - mean) ** 2 for v in lc2) / ROWS, 0.0))
    r1 = lag1(lc2)
    bl = ROWS // BLOCKS
    block_r1 = [lag1(lc2[b * bl:(b + 1) * bl]) for b in range(BLOCKS)]
    stats = {
        "min_value": vmin,
        "max_value": vmax,
        "mean_value": round(mean, 6),
        "std_value": round(std, 6),
        "distinct_values": len(counts),
        "top_value": top_value,
        "top_value_fraction": round(top_count / ROWS, 6),
        "lag1_autocorr": round(r1, 6),
        "block_lag1_min": round(min(block_r1), 6),
        "good_blocks": sum(1 for r in block_r1 if r >= BLOCK_LAG1),
    }
    problems = []
    if vmin < MIN_VALUE or vmax > MAX_VALUE:
        problems.append(f"range [{vmin}, {vmax}] outside [{MIN_VALUE}, {MAX_VALUE}]")
    if not MEAN_MIN <= mean <= MEAN_MAX:
        problems.append(f"mean {mean:.1f} outside [{MEAN_MIN}, {MEAN_MAX}] (baseline drift)")
    if stats["distinct_values"] < MIN_DISTINCT:
        problems.append(f"only {stats['distinct_values']} distinct values")
    if stats["top_value_fraction"] > MAX_TOP_FRACTION:
        problems.append(f"top value fills {stats['top_value_fraction']:.1%}")
    if r1 < MIN_LAG1:
        problems.append(f"lag-1 autocorrelation {r1:.3f} < {MIN_LAG1} (noise-floor dominated)")
    if stats["good_blocks"] < MIN_GOOD_BLOCKS:
        problems.append(f"only {stats['good_blocks']}/{BLOCKS} 5-min blocks with lag-1 >= {BLOCK_LAG1}")
    if problems:
        raise LayoutError("; ".join(problems))
    return stats


# --------------------------------------------------------------------------
# Commands
# --------------------------------------------------------------------------

def md5_file(path: Path) -> str:
    h = hashlib.md5()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def load_sources(recipe_dir: Path) -> list[dict]:
    lines = (recipe_dir / "sources.tsv").read_text(encoding="utf-8").splitlines()
    header = lines[0].split("\t")
    rows = [dict(zip(header, ln.split("\t"))) for ln in lines[1:] if ln.strip()]
    if len({r["key"] for r in rows}) != len(rows) or not rows:
        fail("sources.tsv must list distinct keys")
    for r in rows:
        if int(r["size_bytes"]) != expected_size(stem_of(r["key"])):
            fail(f"{r['key']}: pinned size is not a full 180,000-row file")
    return rows


def cmd_check_download(args) -> None:
    path = Path(args.file)
    key = args.key
    if path.stat().st_size != int(args.size):
        fail(f"{key}: size {path.stat().st_size} != {args.size}")
    md5 = md5_file(path)
    if md5 != args.md5:
        fail(f"{key}: MD5 {md5} != pinned S3 ETag {args.md5}")
    try:
        vals, _ = read_rows(path, key)
    except LayoutError as exc:
        fail(f"{key}: {exc}")
    ts0 = vals[0]
    start = hour_start_utc(stem_of(key)).timestamp() + LABVIEW_EPOCH_OFFSET
    if abs(ts0 - start) > 1.0:
        fail(f"{key}: first timestamp does not match the file hour")
    print(sha256_file(path))


def paths(args) -> dict:
    root = Path(args.repo_root) / args.data_dir if not Path(args.data_dir).is_absolute() else Path(args.data_dir)
    return {
        "root": root,
        "downloads": root / "downloads" / DATASET_ID / "tdms",
        "manifest": root / "downloads" / DATASET_ID / "download_manifest.tsv",
        "samples": root / "samples" / DATASET_ID / SERIES_ID,
        "index": root / "index" / DATASET_ID / "samples.jsonl",
        "filtered": root / "filtered" / DATASET_ID,
    }


def load_download_manifest(path: Path) -> dict:
    if not path.is_file():
        fail(f"missing {path}; run download.sh")
    lines = path.read_text(encoding="utf-8").splitlines()
    header = lines[0].split("\t")
    return {r["key"]: r for r in (dict(zip(header, ln.split("\t"))) for ln in lines[1:] if ln.strip())}


def cmd_build(args) -> None:
    recipe_dir = Path(args.recipe_dir)
    p = paths(args)
    sources = load_sources(recipe_dir)
    dl = load_download_manifest(p["manifest"])
    p["samples"].mkdir(parents=True, exist_ok=True)
    p["index"].parent.mkdir(parents=True, exist_ok=True)
    p["filtered"].mkdir(parents=True, exist_ok=True)
    for stale in p["samples"].glob("*.bin"):
        stale.unlink()
    rows = []
    rejected = []
    for src in sorted(sources, key=lambda r: r["day"]):
        key = src["key"]
        stem = stem_of(key)
        tdms_path = p["downloads"] / (stem + ".tdms")
        if not tdms_path.is_file():
            fail(f"missing download {tdms_path}")
        rec = dl.get(key)
        if rec is None:
            fail(f"{key}: not in download_manifest.tsv")
        src_sha = sha256_file(tdms_path)
        if src_sha != rec["sha256"]:
            fail(f"{key}: SHA-256 differs from download_manifest.tsv")
        try:
            vals, raw_start = read_rows(tdms_path, key)
            stats = screen(vals, stem)
        except LayoutError as exc:
            rejected.append({"key": key, "reason": str(exc)})
            print(f"REJECT {key}: {exc}", flush=True)
            continue
        lc2 = vals[LC2_COL::COLS]
        out_arr = array.array("d", lc2)
        if sys.byteorder != "little":
            out_arr.byteswap()
        data = out_arr.tobytes()
        if len(data) != SAMPLE_BYTES:
            fail(f"{key}: sample bytes {len(data)}")
        out = p["samples"] / (stem + ".bin")
        out.write_bytes(data)
        start = hour_start_utc(stem)
        rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": str(out.relative_to(p["root"])),
            "numeric_kind": "float",
            "float_format": "ieee754",
            "bit_width": 64,
            "endianness": "little",
            "element_size_bytes": 8,
            "sample_size_bytes": len(data),
            "value_count": ROWS,
            "units": "lbf (calibrated load-cell units per LCM Loadcell Calibrations.xlsx)",
            "sampling_rate_hz": 50.0,
            "hour_start_utc": start.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "first_timestamp_labview_s": vals[0],
            "source_key": key,
            "source_url": BASE_URL + key,
            "source_etag": src["etag"],
            "source_sha256": src_sha,
            "raw_data_offset": raw_start,
            "lattice_step": LC2_STEP,
            "lattice_offset": LC2_OFFSET,
            "sample_sha256": hashlib.sha256(data).hexdigest(),
            **stats,
        })
        print(f"built {stem} mean={stats['mean_value']:.1f} std={stats['std_value']:.1f} "
              f"range=[{stats['min_value']:.1f},{stats['max_value']:.1f}] distinct={stats['distinct_values']} "
              f"lag1={stats['lag1_autocorr']:.3f}", flush=True)
    if rejected:
        (p["filtered"] / "rejected.json").write_text(json.dumps(rejected, indent=2) + "\n", encoding="utf-8")
        fail(f"{len(rejected)} pinned file(s) failed the screen; see filtered/{DATASET_ID}/rejected.json "
             f"and re-pin sources.tsv (discover.sh)")
    with p["index"].open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    summary = {
        "dataset_id": DATASET_ID,
        "samples": len(rows),
        "total_values": sum(r["value_count"] for r in rows),
        "total_bytes": sum(r["sample_size_bytes"] for r in rows),
        "min_value": min(r["min_value"] for r in rows),
        "max_value": max(r["max_value"] for r in rows),
        "first_hour": rows[0]["hour_start_utc"],
        "last_hour": rows[-1]["hour_start_utc"],
    }
    (p["filtered"] / "build_stats.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary))


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check-download")
    c.add_argument("file")
    c.add_argument("key")
    c.add_argument("size")
    c.add_argument("md5")
    b = sub.add_parser("build")
    b.add_argument("--repo-root", required=True)
    b.add_argument("--data-dir", required=True)
    b.add_argument("--recipe-dir", required=True)
    args = ap.parse_args()
    {"check-download": cmd_check_download, "build": cmd_build}[args.cmd](args)


if __name__ == "__main__":
    main()
