#!/usr/bin/env python3
"""NOAA-20 ATMS SDR BrightnessTemperature granules -> raw little-endian uint16 samples.

Subcommands:
  check-all  validate every downloaded granule (size, MD5, HDF5 user-block
             identity, full decode of BrightnessTemperature and the pinned
             BrightnessTemperatureFactors); list missing/invalid keys
  build      decode all pinned granules into samples + index + stats
  verify     independently re-decode, byte-compare and re-check everything
"""
from __future__ import annotations

import argparse
import array
import collections
import hashlib
import itertools
import json
import mmap
import re
import shutil
import statistics
import struct
import sys
import tomllib
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import h5v1  # noqa: E402

DATASET_ID = "noaa20_atms_sdr_microwave_brightness_temperature_u16"
SERIES_ID = "atms_n20_sdr_brightness_temperature_u16"
GROUP = "/All_Data/ATMS-SDR_All"
BT_FIELD = f"{GROUP}/BrightnessTemperature"
FACTORS_FIELD = f"{GROUP}/BrightnessTemperatureFactors"
SCANS, FOVS, CHANNELS = 12, 96, 22
SHAPE = (SCANS, FOVS, CHANNELS)
VALUE_COUNT = SCANS * FOVS * CHANNELS  # 25,344
SAMPLE_BYTES = VALUE_COUNT * 2         # 50,688
NATURAL_RECORD_KIND = "atms_sdr_32s_granule_brightness_temperature_cube"
# Pinned BrightnessTemperatureFactors (float32 LE scale, offset): every granule
# must carry exactly these bytes so the uint16 code lattice is one regime.
FACTORS_BYTES = bytes.fromhex("cd05a53b00000000")
BT_SCALE, BT_OFFSET = struct.unpack("<2f", FACTORS_BYTES)  # 0.005036091897636652 K/count, 0.0 K
FILL_MIN = 65528           # JPSS uint16 fill codes 65528..65535 (NA, MISS, ONBOARD_PT, ONGROUND_PT, ERR, ELINT, VDNE, SOUB)
LOW_CODE = 9929            # codes below this decode to < 50 K: counted (low_code_count), not altered
MAX_FILL_FRACTION = 0.5
MIN_DISTINCT_VALID = 1000
DAYS = ("20240115", "20240415", "20240715", "20241015")
PER_DAY = 500
NAME_RE = re.compile(
    r"^ATMS-SDR/(\d{4})/(\d{2})/(\d{2})/"
    r"(SATMS_j01_d(\d{8})_t(\d{6})(\d)_e(\d{7})_b(\d{5})_c(\d{20})_(o[a-z]{2}c)_ops)\.h5$"
)


class RecipeError(ValueError):
    pass


# ------------------------------------------------------------------- inventory
def parse_key(key: str) -> dict:
    m = NAME_RE.match(key)
    if not m:
        raise RecipeError(f"key does not match the pinned product pattern: {key}")
    if m.group(1) + m.group(2) + m.group(3) != m.group(5) or m.group(5) not in DAYS:
        raise RecipeError(f"key date outside the pinned days or inconsistent with its prefix: {key}")
    return {"key": key, "stem": m.group(4), "date": m.group(5), "start_hhmmss": m.group(6),
            "orbit": int(m.group(9)), "node": m.group(11)}


def read_inventory(path: Path) -> list[dict]:
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line or line.startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) != 3:
            raise RecipeError(f"bad inventory line: {line!r}")
        key, size, md5 = parts
        entry = parse_key(key)
        entry.update(size=int(size), md5=md5.lower())
        rows.append(entry)
    keys = [r["key"] for r in rows]
    if keys != sorted(keys) or len(set(keys)) != len(keys):
        raise RecipeError("inventory keys must be unique and sorted")
    per_day = collections.Counter(r["date"] for r in rows)
    if dict(per_day) != {d: PER_DAY for d in DAYS}:
        raise RecipeError(f"inventory must hold {PER_DAY} granules for each of {DAYS}: {dict(per_day)}")
    return rows


def file_digests(path: Path) -> tuple[str, str]:
    data = path.read_bytes()
    return hashlib.md5(data).hexdigest(), hashlib.sha256(data).hexdigest()


def check_identity(path: Path, entry: dict) -> str:
    if not path.is_file() or path.stat().st_size != entry["size"]:
        raise RecipeError(f"missing or wrong-sized granule {path} (expected {entry['size']} bytes)")
    md5, sha = file_digests(path)
    if md5 != entry["md5"]:
        raise RecipeError(f"MD5 mismatch for {path.name}: expected {entry['md5']} actual {md5}")
    return sha


def check_user_block(raw, entry: dict) -> None:
    block = bytes(raw[:1024]).rstrip(b"\x00").decode("ascii", "replace")
    want = {
        "Platform_Short_Name": "J01",
        "Instrument_Short_Name": "ATMS",
        "N_Collection_Short_Name": "ATMS-SDR",
        "N_Processing_Domain": "ops",
        "N_Dataset_Type_Tag": "SDR",
        "Number_of_Data_Products": "1",
        "AggregateBeginningDate": entry["date"],
        "AggregateBeginningOrbitNumber": str(entry["orbit"]),
    }
    for tag, value in want.items():
        m = re.search(rf"<{tag}>(.*?)</{tag}>", block)
        if not m or m.group(1) != value:
            raise RecipeError(f"{entry['stem']}: user block {tag}={m.group(1) if m else None!r}, expected {value!r}")
    m = re.search(r"<AggregateBeginningTime>(\d{6})", block)
    if not m or m.group(1) != entry["start_hhmmss"]:
        raise RecipeError(f"{entry['stem']}: AggregateBeginningTime does not match the file name")


def open_granule(path: Path):
    handle = path.open("rb")
    raw = mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ)
    return handle, raw


# --------------------------------------------------------------- decode/class
def decode_granule(f: h5v1.H5File) -> bytes:
    """Build-side decode: BrightnessTemperature bytes; factors must match the pin."""
    factors = f.read_single_chunk(FACTORS_FIELD, (2,), ("float", 4, "little"))
    if factors != FACTORS_BYTES:
        raise RecipeError(f"BrightnessTemperatureFactors {struct.unpack('<2f', factors)} != pinned "
                          f"({BT_SCALE}, {BT_OFFSET}); the code lattice would be mixed")
    return f.read_single_chunk(BT_FIELD, SHAPE, ("uint", 2, "little"))


def classify(payload: bytes) -> dict:
    """Build-side classification (array-based)."""
    values = array.array("H")
    values.frombytes(payload)
    if sys.byteorder != "little":
        values.byteswap()
    fills: collections.Counter = collections.Counter()
    valid = [v for v in values if v < FILL_MIN]
    for v in values:
        if v >= FILL_MIN:
            fills[v] += 1
    distinct = set(valid)
    return {"values": len(values), "fill": len(values) - len(valid),
            "fill_codes": {str(k): c for k, c in sorted(fills.items())},
            "low": sum(1 for v in valid if v < LOW_CODE),
            "min": min(valid) if valid else None, "max": max(valid) if valid else None,
            "distinct_valid": len(distinct)}


def keep_granule(s: dict) -> tuple[bool, str]:
    if s["fill"] > MAX_FILL_FRACTION * s["values"]:
        return False, f"fill fraction {s['fill'] / s['values']:.3f} > {MAX_FILL_FRACTION}"
    if s["distinct_valid"] < MIN_DISTINCT_VALID:
        return False, f"only {s['distinct_valid']} distinct valid codes"
    return True, ""


def kelvin(code):
    return None if code is None else round(code * BT_SCALE + BT_OFFSET, 3)


def index_row(path: Path, data_root: Path, entry: dict, s: dict, digest: str) -> dict:
    return {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "role": "primary",
        "sample_path": path.relative_to(data_root).as_posix(),
        "numeric_kind": "uint",
        "bit_width": 16,
        "endianness": "little",
        "element_size_bytes": 2,
        "sample_size_bytes": SAMPLE_BYTES,
        "value_count": VALUE_COUNT,
        "shape": list(SHAPE),
        "axes": ["scan", "field_of_view", "channel"],
        "natural_record_kind": NATURAL_RECORD_KIND,
        "source_key": entry["key"],
        "source_field": BT_FIELD,
        "date": entry["date"],
        "orbit": entry["orbit"],
        "processing_node": entry["node"],
        "bt_scale": BT_SCALE,
        "bt_offset": BT_OFFSET,
        "fill_count": s["fill"],
        "low_code_count": s["low"],
        "distinct_valid": s["distinct_valid"],
        "min_valid": s["min"],
        "max_valid": s["max"],
        "sample_sha256": digest,
    }


# ------------------------------------------------------------------ commands
def cmd_check_all(args: argparse.Namespace) -> None:
    inventory = read_inventory(args.inventory)
    bad: list[str] = []
    sha_rows = []
    ok = 0
    for entry in inventory:
        path = args.downloads / Path(entry["key"]).name
        if not path.is_file():
            bad.append(entry["key"])
            continue
        try:
            sha = check_identity(path, entry)
            handle, raw = open_granule(path)
            try:
                check_user_block(raw, entry)
                s = classify(decode_granule(h5v1.H5File(raw)))
            finally:
                raw.close()
                handle.close()
        except (RecipeError, h5v1.H5Error, zlib.error, struct.error, OSError) as exc:
            print(f"INVALID {entry['key']}: {exc}", flush=True)
            bad.append(entry["key"])
            continue
        ok += 1
        sha_rows.append(f"{entry['key']}\t{sha}")
        if s["fill"]:
            print(f"note {entry['stem']}: fill={s['fill']} codes={s['fill_codes']}")
    args.bad_out.write_text("".join(k + "\n" for k in bad), encoding="utf-8")
    if args.sha_out and not bad:
        args.sha_out.write_text("".join(r + "\n" for r in sorted(sha_rows)), encoding="utf-8")
    print(f"check_all valid={ok} missing_or_invalid={len(bad)} of {len(inventory)}")


def cmd_build(args: argparse.Namespace) -> None:
    inventory = read_inventory(args.inventory)
    data_root = args.data_root.resolve()
    samples_root = args.samples_dir.resolve()
    tmp_root = samples_root.parent / f".{samples_root.name}.tmp"
    if tmp_root.exists():
        shutil.rmtree(tmp_root)
    out_dir = tmp_root / SERIES_ID
    out_dir.mkdir(parents=True)
    rows: list[dict] = []
    dropped: list[dict] = []
    fill_totals: collections.Counter = collections.Counter()
    vmin, vmax = None, None
    for i, entry in enumerate(inventory, 1):
        path = args.downloads / Path(entry["key"]).name
        check_identity(path, entry)
        handle, raw = open_granule(path)
        try:
            check_user_block(raw, entry)
            payload = decode_granule(h5v1.H5File(raw))
        finally:
            raw.close()
            handle.close()
        s = classify(payload)
        keep, reason = keep_granule(s)
        if not keep:
            dropped.append({"key": entry["key"], "reason": reason})
            print(f"[{i}/{len(inventory)}] dropped {entry['stem']}: {reason}", flush=True)
            continue
        name = f"{entry['stem']}.u16"
        (out_dir / name).write_bytes(payload)
        rows.append(index_row(samples_root / SERIES_ID / name, data_root, entry, s,
                              hashlib.sha256(payload).hexdigest()))
        fill_totals.update({k: c for k, c in s["fill_codes"].items()})
        vmin = s["min"] if vmin is None else min(vmin, s["min"])
        vmax = s["max"] if vmax is None else max(vmax, s["max"])
        if i % 100 == 0:
            print(f"[{i}/{len(inventory)}] decoded", flush=True)
    if not rows:
        raise RecipeError("no granule survived the missing-value policy")
    if samples_root.exists():
        shutil.rmtree(samples_root)
    tmp_root.replace(samples_root)
    args.index.parent.mkdir(parents=True, exist_ok=True)
    tmp_index = args.index.with_suffix(".jsonl.tmp")
    with tmp_index.open("w", encoding="utf-8") as out:
        for row in rows:
            out.write(json.dumps(row, sort_keys=True, separators=(",", ":")) + "\n")
    tmp_index.replace(args.index)
    fills = [r["fill_count"] for r in rows]
    summary = {
        "dataset_id": DATASET_ID,
        "inventory_granules": len(inventory),
        "kept_granules": len(rows),
        "kept_per_day": dict(collections.Counter(r["date"] for r in rows)),
        "kept_per_node": dict(collections.Counter(r["processing_node"] for r in rows)),
        "dropped": dropped,
        "bt_scale": BT_SCALE,
        "bt_offset": BT_OFFSET,
        "valid_code_min": vmin, "valid_code_max": vmax,
        "valid_bt_min_K": kelvin(vmin), "valid_bt_max_K": kelvin(vmax),
        "fill_code_totals": dict(sorted(fill_totals.items())),
        "samples_with_fill": sum(1 for x in fills if x),
        "max_fill_fraction": max(fills) / VALUE_COUNT,
        "low_code_total": sum(r["low_code_count"] for r in rows),
        "total_samples": len(rows),
        "total_size_bytes": sum(r["sample_size_bytes"] for r in rows),
        "total_values": sum(r["value_count"] for r in rows),
        "median_sample_values": statistics.median(r["value_count"] for r in rows),
    }
    args.stats.parent.mkdir(parents=True, exist_ok=True)
    args.stats.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "dropped"}, indent=2, sort_keys=True))
    print(f"dropped={len(dropped)}")


# --------------------------------------------------------- verify (independent)
def verify_unshuffle(shuffled: bytes, element: int) -> bytes:
    n = len(shuffled) // element
    lanes = [shuffled[k * n:(k + 1) * n] for k in range(element)]
    return bytes(itertools.chain.from_iterable(zip(*lanes)))


def verify_read(f: h5v1.H5File, path: str, shape: tuple[int, ...], dtype: tuple[str, int, str]) -> bytes:
    """Second decode path: walks the dataset messages and chunk index itself,
    inflates with zlib.decompress and un-shuffles with a different method."""
    info = f.dataset(f.resolve(path))
    element = dtype[1]
    if tuple(info["shape"]) != shape or info["dtype"] != dtype:
        raise RecipeError(f"verify: {path} shape/dtype changed: {info['shape']} {info['dtype']}")
    if info["layout_class"] != 2 or tuple(info["chunk_dims"]) != shape + (element,):
        raise RecipeError(f"verify: {path} layout changed")
    if [(fid, cd) for fid, _fl, cd in info["filters"]] != [(2, (element,)), (1, (5,))]:
        raise RecipeError(f"verify: {path} filters {info['filters']} != shuffle({element})+deflate(5)")
    chunks = f.chunks(info["chunk_btree"], len(shape) + 1)
    if len(chunks) != 1 or chunks[0][1] != 0 or any(chunks[0][2]):
        raise RecipeError(f"verify: {path} chunk index unexpected")
    size, _mask, _off, absolute = chunks[0]
    shuffled = zlib.decompress(bytes(f.raw[absolute:absolute + size]))
    expected = element
    for d in shape:
        expected *= d
    if len(shuffled) != expected:
        raise RecipeError(f"verify: {path} inflated size {len(shuffled)} != {expected}")
    return verify_unshuffle(shuffled, element)


def verify_classify(payload: bytes) -> dict:
    fill = low = 0
    distinct = set()
    for (v,) in struct.iter_unpack("<H", payload):
        if v >= FILL_MIN:
            fill += 1
        else:
            distinct.add(v)
            if v < LOW_CODE:
                low += 1
    return {"values": len(payload) // 2, "fill": fill, "low": low, "distinct_valid": len(distinct),
            "min": min(distinct) if distinct else None, "max": max(distinct) if distinct else None}


def cmd_verify(args: argparse.Namespace) -> None:
    inventory = read_inventory(args.inventory)
    data_root = args.data_root.resolve()
    samples_root = args.samples_dir.resolve()
    rows = [json.loads(line) for line in args.index.read_text(encoding="utf-8").splitlines() if line]
    by_path = {r["sample_path"]: r for r in rows}
    if len(by_path) != len(rows):
        raise RecipeError("duplicate sample paths in index")
    expected_paths: set[str] = set()
    dropped = []
    total_bytes = 0
    digests = set()
    for i, entry in enumerate(inventory, 1):
        path = args.downloads / Path(entry["key"]).name
        check_identity(path, entry)
        handle, raw = open_granule(path)
        try:
            check_user_block(raw, entry)
            f = h5v1.H5File(raw)
            factors = verify_read(f, FACTORS_FIELD, (2,), ("float", 4, "little"))
            payload = verify_read(f, BT_FIELD, SHAPE, ("uint", 2, "little"))
        finally:
            raw.close()
            handle.close()
        if struct.unpack("<2f", factors) != (BT_SCALE, BT_OFFSET):
            raise RecipeError(f"verify: {entry['stem']} factors {struct.unpack('<2f', factors)} differ from the pin")
        s = verify_classify(payload)
        if s["fill"] > MAX_FILL_FRACTION * s["values"] or s["distinct_valid"] < MIN_DISTINCT_VALID:
            dropped.append(entry["key"])
            continue
        sample = samples_root / SERIES_ID / f"{entry['stem']}.u16"
        rel = sample.relative_to(data_root).as_posix()
        if rel not in by_path:
            raise RecipeError(f"verify: index lacks {rel}")
        actual = sample.read_bytes()
        if actual != payload:
            raise RecipeError(f"verify: {rel} differs from the independent decode")
        if s["min"] == s["max"]:
            raise RecipeError(f"verify: constant sample {rel}")
        digest = hashlib.sha256(actual).hexdigest()
        if digest in digests:
            raise RecipeError(f"verify: duplicate sample content {rel}")
        digests.add(digest)
        row = by_path[rel]
        expect = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "role": "primary", "numeric_kind": "uint",
            "bit_width": 16, "endianness": "little", "element_size_bytes": 2,
            "sample_size_bytes": len(actual), "value_count": s["values"], "shape": list(SHAPE),
            "natural_record_kind": NATURAL_RECORD_KIND, "source_key": entry["key"], "source_field": BT_FIELD,
            "date": entry["date"], "orbit": entry["orbit"], "processing_node": entry["node"],
            "bt_scale": BT_SCALE, "bt_offset": BT_OFFSET, "fill_count": s["fill"], "low_code_count": s["low"],
            "distinct_valid": s["distinct_valid"], "min_valid": s["min"], "max_valid": s["max"],
            "sample_sha256": digest,
        }
        for k, v in expect.items():
            if row.get(k) != v:
                raise RecipeError(f"verify: index field {k} of {rel}: {row.get(k)!r} != {v!r}")
        expected_paths.add(rel)
        total_bytes += len(actual)
        if i % 250 == 0:
            print(f"verified {i}/{len(inventory)} granules", flush=True)
    if set(by_path) != expected_paths:
        raise RecipeError(f"verify: index has unexpected rows: {sorted(set(by_path) - expected_paths)[:3]}")
    on_disk = {p.relative_to(data_root).as_posix() for p in samples_root.rglob("*") if p.is_file()}
    if on_disk != expected_paths:
        raise RecipeError(f"verify: sample files differ from the index ({len(on_disk)} vs {len(expected_paths)})")
    stats = json.loads(args.stats.read_text(encoding="utf-8"))
    if sorted(d["key"] for d in stats["dropped"]) != sorted(dropped):
        raise RecipeError(f"verify: dropped-granule set differs: build={stats['dropped']} verify={dropped}")
    manifest = tomllib.loads(args.manifest.read_text(encoding="utf-8"))
    series = manifest["series"]
    if len(series) != 1 or series[0]["id"] != SERIES_ID:
        raise RecipeError("verify: manifest must declare exactly the one primary series")
    if series[0]["sample_count"] != len(expected_paths) or series[0]["total_size_bytes"] != total_bytes:
        raise RecipeError(f"verify: manifest declares {series[0]['sample_count']} samples/"
                          f"{series[0]['total_size_bytes']} B, realized {len(expected_paths)}/{total_bytes}")
    if total_bytes > 1_000_000_000:
        raise RecipeError("verify: primary output exceeds 1 GB")
    print(f"verify_ok granules={len(inventory)} dropped={len(dropped)} samples={len(expected_paths)} bytes={total_bytes}")


def main() -> int:
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check-all")
    c.add_argument("--inventory", type=Path, required=True)
    c.add_argument("--downloads", type=Path, required=True)
    c.add_argument("--bad-out", type=Path, required=True)
    c.add_argument("--sha-out", type=Path)
    for name in ("build", "verify"):
        s = sub.add_parser(name)
        s.add_argument("--inventory", type=Path, required=True)
        s.add_argument("--downloads", type=Path, required=True)
        s.add_argument("--samples-dir", type=Path, required=True)
        s.add_argument("--index", type=Path, required=True)
        s.add_argument("--stats", type=Path, required=True)
        s.add_argument("--data-root", type=Path, required=True)
        if name == "verify":
            s.add_argument("--manifest", type=Path, required=True)
    args = p.parse_args()
    {"check-all": cmd_check_all, "build": cmd_build, "verify": cmd_verify}[args.cmd](args)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, KeyError, zlib.error, struct.error) as exc:
        raise SystemExit(f"{DATASET_ID}: {exc}") from exc
