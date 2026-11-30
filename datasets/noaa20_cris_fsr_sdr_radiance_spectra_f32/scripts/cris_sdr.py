#!/usr/bin/env python3
"""NOAA-20 CrIS FSR SDR ES_Real{LW,MW,SW} radiance cubes -> raw float32 samples.

Subcommands:
  check-granule  validate one downloaded granule (size, MD5, optional SHA-256,
                 HDF5 user block identity, full decode of the three bands)
  build          decode all pinned granules into samples + index + stats
  verify         independently re-decode, byte-compare and re-check everything
"""
from __future__ import annotations

import argparse
import array
import hashlib
import itertools
import json
import math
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

DATASET_ID = "noaa20_cris_fsr_sdr_radiance_spectra_f32"
GROUP = "/All_Data/CrIS-FS-SDR_All"
SCANS, FORS, FOVS = 4, 30, 9
BANDS = (
    ("LW", 717, "cris_n20_fsr_es_real_lw_radiance_f32"),
    ("MW", 869, "cris_n20_fsr_es_real_mw_radiance_f32"),
    ("SW", 637, "cris_n20_fsr_es_real_sw_radiance_f32"),
)
NATURAL_RECORD_KIND = "cris_fsr_sdr_32s_granule_band_radiance_cube"
FILL_THRESHOLD = -999.0   # IDPS float32 sentinels are -999.x (and -9999.x); radiances never approach this
VALID_MIN, VALID_MAX = -100.0, 500.0  # mW/(m2 sr cm-1); anything else that is not a sentinel is fatal
MAX_FILL_FRACTION = 0.5
MIN_DISTINCT_VALID = 1000
NAME_RE = re.compile(
    r"^CrIS-FS-SDR/2025/06/01/(SCRIF_j01_d(\d{8})_t(\d{6})(\d)_e(\d{7})_b(\d{5})_c(\d{20})_oeac_ops)\.h5$"
)


class RecipeError(ValueError):
    pass


# ------------------------------------------------------------------- inventory
def read_inventory(path: Path) -> list[dict]:
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line or line.startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) != 4:
            raise RecipeError(f"bad inventory line: {line!r}")
        key, size, md5, sha = parts
        m = NAME_RE.match(key)
        if not m:
            raise RecipeError(f"inventory key does not match the pinned product pattern: {key}")
        rows.append({"key": key, "stem": m.group(1), "date": m.group(2), "start_hhmmss": m.group(3),
                     "orbit": int(m.group(6)), "size": int(size), "md5": md5.lower(), "sha256": "" if sha == "-" else sha.lower()})
    keys = [r["key"] for r in rows]
    if keys != sorted(keys) or len(set(keys)) != len(keys):
        raise RecipeError("inventory keys must be unique and sorted")
    return rows


def file_digests(path: Path) -> tuple[str, str]:
    md5 = hashlib.md5()
    sha = hashlib.sha256()
    with path.open("rb") as handle:
        while block := handle.read(8 << 20):
            md5.update(block)
            sha.update(block)
    return md5.hexdigest(), sha.hexdigest()


def check_identity(path: Path, entry: dict) -> str:
    if not path.is_file() or path.stat().st_size != entry["size"]:
        raise RecipeError(f"missing or wrong-sized granule {path} (expected {entry['size']} bytes)")
    md5, sha = file_digests(path)
    if md5 != entry["md5"]:
        raise RecipeError(f"MD5 mismatch for {path.name}: expected {entry['md5']} actual {md5}")
    if entry["sha256"] and sha != entry["sha256"]:
        raise RecipeError(f"SHA-256 mismatch for {path.name}: expected {entry['sha256']} actual {sha}")
    return sha


def check_user_block(raw, entry: dict) -> None:
    block = bytes(raw[:1024]).rstrip(b"\x00").decode("ascii", "replace")
    want = {
        "Platform_Short_Name": "J01",
        "Instrument_Short_Name": "CrIS",
        "N_Collection_Short_Name": "CrIS-FS-SDR",
        "N_Processing_Domain": "ops",
        "N_Dataset_Type_Tag": "SDR",
        "AggregateBeginningDate": entry["date"],
    }
    for tag, value in want.items():
        m = re.search(rf"<{tag}>(.*?)</{tag}>", block)
        if not m or m.group(1) != value:
            raise RecipeError(f"{entry['stem']}: user block {tag}={m.group(1) if m else None!r}, expected {value!r}")
    m = re.search(r"<AggregateBeginningTime>(\d{6})", block)
    if not m or m.group(1) != entry["start_hhmmss"]:
        raise RecipeError(f"{entry['stem']}: AggregateBeginningTime does not match the file name")


# --------------------------------------------------------------- decode/class
def decode_band(f: h5v1.H5File, band: str, nchan: int) -> bytes:
    return f.read_single_chunk_float32(f"{GROUP}/ES_Real{band}", (SCANS, FORS, FOVS, nchan))


def classify(payload: bytes) -> dict:
    """Build-side classification (array-based)."""
    values = array.array("f")
    values.frombytes(payload)
    if sys.byteorder != "little":
        values.byteswap()
    fill = 0
    sentinels: dict[str, int] = {}
    vmin, vmax = math.inf, -math.inf
    distinct = set()
    for v in values:
        if not math.isfinite(v):
            raise RecipeError("non-finite radiance value")
        if v <= FILL_THRESHOLD:
            fill += 1
            k = repr(v)
            sentinels[k] = sentinels.get(k, 0) + 1
            continue
        if v < VALID_MIN or v > VALID_MAX:
            raise RecipeError(f"radiance {v} outside plausible range and not a fill sentinel")
        if v < vmin:
            vmin = v
        if v > vmax:
            vmax = v
        distinct.add(v)
    return {"values": len(values), "fill": fill, "sentinels": sentinels,
            "min": vmin if distinct else None, "max": vmax if distinct else None,
            "distinct_valid": len(distinct)}


def keep_granule(stats: list[dict]) -> tuple[bool, str]:
    for s in stats:
        if s["fill"] > MAX_FILL_FRACTION * s["values"]:
            return False, f"fill fraction {s['fill'] / s['values']:.3f} > {MAX_FILL_FRACTION}"
        if s["distinct_valid"] < MIN_DISTINCT_VALID:
            return False, f"only {s['distinct_valid']} distinct valid values"
    return True, ""


def index_row(series: str, band: str, nchan: int, path: Path, data_root: Path, entry: dict,
              stats: dict, digest: str) -> dict:
    count = SCANS * FORS * FOVS * nchan
    return {
        "dataset_id": DATASET_ID,
        "series_id": series,
        "role": "primary",
        "sample_path": path.relative_to(data_root).as_posix(),
        "numeric_kind": "float",
        "bit_width": 32,
        "float_format": "ieee754",
        "endianness": "little",
        "element_size_bytes": 4,
        "sample_size_bytes": count * 4,
        "value_count": count,
        "shape": [SCANS, FORS, FOVS, nchan],
        "axes": ["scan", "field_of_regard", "field_of_view", "spectral_channel"],
        "natural_record_kind": NATURAL_RECORD_KIND,
        "source_key": entry["key"],
        "source_field": f"{GROUP}/ES_Real{band}",
        "orbit": entry["orbit"],
        "fill_count": stats["fill"],
        "min_valid": stats["min"],
        "max_valid": stats["max"],
        "sample_sha256": digest,
    }


def open_granule(path: Path):
    handle = path.open("rb")
    raw = mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ)
    return handle, raw


# ------------------------------------------------------------------ commands
def cmd_check_granule(args: argparse.Namespace) -> None:
    entry = {"key": args.key, "size": args.size, "md5": args.md5.lower(), "sha256": "" if args.sha256 in ("", "-") else args.sha256.lower()}
    m = NAME_RE.match(args.key)
    if not m:
        raise RecipeError(f"key does not match the pinned product pattern: {args.key}")
    entry.update(stem=m.group(1), date=m.group(2), start_hhmmss=m.group(3))
    sha = check_identity(args.file, entry)
    handle, raw = open_granule(args.file)
    try:
        check_user_block(raw, entry)
        f = h5v1.H5File(raw)
        summary = []
        for band, nchan, _series in BANDS:
            s = classify(decode_band(f, band, nchan))
            summary.append(f"{band}:fill={s['fill']},min={s['min']},max={s['max']}")
    finally:
        raw.close()
        handle.close()
    print(f"granule_ok {entry['stem']} sha256={sha} {' '.join(summary)}")
    if args.sha_out:
        with args.sha_out.open("a", encoding="utf-8") as out:
            out.write(f"{args.key}\t{sha}\n")


def cmd_build(args: argparse.Namespace) -> None:
    inventory = read_inventory(args.inventory)
    data_root = args.data_root.resolve()
    samples_root = args.samples_dir.resolve()
    tmp_root = samples_root.parent / f".{samples_root.name}.tmp"
    if tmp_root.exists():
        shutil.rmtree(tmp_root)
    rows: list[dict] = []
    dropped: list[dict] = []
    sentinel_totals: dict[str, dict[str, int]] = {series: {} for _b, _n, series in BANDS}
    per_series = {series: {"samples": 0, "bytes": 0, "values": 0, "fill": 0, "min": math.inf, "max": -math.inf}
                  for _b, _n, series in BANDS}
    for i, entry in enumerate(inventory, 1):
        path = args.downloads / Path(entry["key"]).name
        check_identity(path, entry)
        handle, raw = open_granule(path)
        try:
            check_user_block(raw, entry)
            f = h5v1.H5File(raw)
            payloads = [decode_band(f, band, nchan) for band, nchan, _s in BANDS]
        finally:
            raw.close()
            handle.close()
        stats = [classify(p) for p in payloads]
        keep, reason = keep_granule(stats)
        if not keep:
            dropped.append({"key": entry["key"], "reason": reason})
            print(f"[{i}/{len(inventory)}] dropped {entry['stem']}: {reason}", flush=True)
            continue
        for (band, nchan, series), payload, s in zip(BANDS, payloads, stats):
            out_dir = tmp_root / series
            out_dir.mkdir(parents=True, exist_ok=True)
            name = f"{entry['stem']}_ES_Real{band}.f32"
            (out_dir / name).write_bytes(payload)
            final = samples_root / series / name
            rows.append(index_row(series, band, nchan, final, data_root, entry, s, hashlib.sha256(payload).hexdigest()))
            acc = per_series[series]
            acc["samples"] += 1
            acc["bytes"] += len(payload)
            acc["values"] += s["values"]
            acc["fill"] += s["fill"]
            acc["min"] = min(acc["min"], s["min"])
            acc["max"] = max(acc["max"], s["max"])
            for k, c in s["sentinels"].items():
                sentinel_totals[series][k] = sentinel_totals[series].get(k, 0) + c
        print(f"[{i}/{len(inventory)}] kept {entry['stem']} fill={[s['fill'] for s in stats]}", flush=True)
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
    summary = {
        "dataset_id": DATASET_ID,
        "inventory_granules": len(inventory),
        "kept_granules": len(inventory) - len(dropped),
        "dropped": dropped,
        "series": per_series,
        "sentinels": sentinel_totals,
        "total_samples": len(rows),
        "total_size_bytes": sum(r["sample_size_bytes"] for r in rows),
        "total_values": sum(r["value_count"] for r in rows),
        "median_sample_values": statistics.median(r["value_count"] for r in rows),
    }
    args.stats.parent.mkdir(parents=True, exist_ok=True)
    args.stats.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2, sort_keys=True))


# --------------------------------------------------------- verify (independent)
def verify_unshuffle(shuffled: bytes) -> bytes:
    n = len(shuffled) // 4
    lanes = [shuffled[k * n:(k + 1) * n] for k in range(4)]
    return bytes(itertools.chain.from_iterable(zip(*lanes)))


def verify_decode(f: h5v1.H5File, band: str, nchan: int) -> bytes:
    """Second decode path: walks the dataset messages and chunk index itself,
    inflates with zlib.decompress and un-shuffles with a different method."""
    header = f.resolve(f"{GROUP}/ES_Real{band}")
    info = f.dataset(header)
    shape = (SCANS, FORS, FOVS, nchan)
    if tuple(info["shape"]) != shape or info["dtype"] != ("float", 4, "little"):
        raise RecipeError(f"verify: ES_Real{band} shape/dtype changed: {info['shape']} {info['dtype']}")
    if [(fid, cd) for fid, _fl, cd in info["filters"]] != [(2, (4,)), (1, (5,))]:
        raise RecipeError(f"verify: ES_Real{band} filters {info['filters']} != shuffle(4)+deflate(5)")
    chunks = f.chunks(info["chunk_btree"], 5)
    if len(chunks) != 1 or chunks[0][1] != 0 or chunks[0][2] != (0, 0, 0, 0, 0):
        raise RecipeError(f"verify: ES_Real{band} chunk index unexpected")
    size, _mask, _off, absolute = chunks[0]
    shuffled = zlib.decompress(bytes(f.raw[absolute:absolute + size]))
    if len(shuffled) != math.prod(shape) * 4:
        raise RecipeError(f"verify: ES_Real{band} inflated size {len(shuffled)}")
    return verify_unshuffle(shuffled)


def verify_classify(payload: bytes) -> dict:
    fill = 0
    distinct = set()
    vmin, vmax = math.inf, -math.inf
    for (v,) in struct.iter_unpack("<f", payload):
        if v != v or v in (math.inf, -math.inf):
            raise RecipeError("verify: non-finite value")
        if v <= FILL_THRESHOLD:
            fill += 1
        elif VALID_MIN <= v <= VALID_MAX:
            distinct.add(v)
            vmin = v if v < vmin else vmin
            vmax = v if v > vmax else vmax
        else:
            raise RecipeError(f"verify: value {v} outside plausible range")
    return {"values": len(payload) // 4, "fill": fill, "distinct_valid": len(distinct),
            "min": vmin if distinct else None, "max": vmax if distinct else None}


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
    per_series = {series: [0, 0] for _b, _n, series in BANDS}
    for i, entry in enumerate(inventory, 1):
        path = args.downloads / Path(entry["key"]).name
        check_identity(path, entry)
        handle, raw = open_granule(path)
        try:
            check_user_block(raw, entry)
            f = h5v1.H5File(raw)
            payloads = [verify_decode(f, band, nchan) for band, nchan, _s in BANDS]
        finally:
            raw.close()
            handle.close()
        stats = [verify_classify(p) for p in payloads]
        if any(s["fill"] > MAX_FILL_FRACTION * s["values"] or s["distinct_valid"] < MIN_DISTINCT_VALID for s in stats):
            dropped.append(entry["key"])
            continue
        for (band, nchan, series), payload, s in zip(BANDS, payloads, stats):
            sample = samples_root / series / f"{entry['stem']}_ES_Real{band}.f32"
            rel = sample.relative_to(data_root).as_posix()
            if rel not in by_path:
                raise RecipeError(f"verify: index lacks {rel}")
            actual = sample.read_bytes()
            if actual != payload:
                raise RecipeError(f"verify: {rel} differs from the independent decode")
            if s["min"] == s["max"]:
                raise RecipeError(f"verify: constant sample {rel}")
            row = by_path[rel]
            expect = {
                "dataset_id": DATASET_ID, "series_id": series, "role": "primary", "numeric_kind": "float",
                "bit_width": 32, "float_format": "ieee754", "endianness": "little", "element_size_bytes": 4,
                "sample_size_bytes": len(payload), "value_count": s["values"],
                "shape": [SCANS, FORS, FOVS, nchan], "natural_record_kind": NATURAL_RECORD_KIND,
                "source_key": entry["key"], "fill_count": s["fill"], "min_valid": s["min"],
                "max_valid": s["max"], "sample_sha256": hashlib.sha256(actual).hexdigest(),
            }
            for k, v in expect.items():
                if row.get(k) != v:
                    raise RecipeError(f"verify: index field {k} of {rel}: {row.get(k)!r} != {v!r}")
            expected_paths.add(rel)
            per_series[series][0] += 1
            per_series[series][1] += len(actual)
        if i % 10 == 0:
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
    total = 0
    for series_entry in manifest["series"]:
        sid = series_entry["id"]
        if sid not in per_series:
            raise RecipeError(f"verify: manifest series {sid} unknown")
        count, size = per_series[sid]
        if series_entry["sample_count"] != count or series_entry["total_size_bytes"] != size:
            raise RecipeError(f"verify: manifest {sid} declares {series_entry['sample_count']} samples/"
                              f"{series_entry['total_size_bytes']} B, realized {count}/{size}")
        total += size
    if total > 1_000_000_000:
        raise RecipeError("verify: primary output exceeds 1 GB")
    print(f"verify_ok granules={len(inventory)} dropped={len(dropped)} samples={len(expected_paths)} "
          f"bytes={total} per_series={per_series}")


def main() -> int:
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check-granule")
    c.add_argument("--file", type=Path, required=True)
    c.add_argument("--key", required=True)
    c.add_argument("--size", type=int, required=True)
    c.add_argument("--md5", required=True)
    c.add_argument("--sha256", default="")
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
    {"check-granule": cmd_check_granule, "build": cmd_build, "verify": cmd_verify}[args.cmd](args)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, KeyError, zlib.error, struct.error) as exc:
        raise SystemExit(f"{DATASET_ID}: {exc}") from exc
