#!/usr/bin/env python3
"""NOAA Coral Reef Watch v3.1 daily global 5 km Degree Heating Week grids as int16.

Subcommands
  plan            write a curl config for missing / invalid .nc files (download)
  check-sidecars  check the downloaded .md5 sidecars against the pinned table
  check-downloads decode every file and check metadata + value policy (download)
  build           emit one raw int16 full-grid sample per file + samples.jsonl + stats
  verify          independent re-decode, byte compare, mask cross-check, policy re-check

Every sample is the full stored degree_heating_week grid of one daily file:
3600 rows (north to south, as stored) x 7200 columns (west to east), the
stored int16 values unchanged (0.01 degC-weeks, scale_factor NOT applied),
_FillValue -32768 kept in place for land / sea-ice / missing cells.

Network I/O is done by the shell scripts with curl; this file only parses
local files.  Pure standard library.
"""
from __future__ import annotations

import argparse
import array
import collections
import datetime as dt
import hashlib
import json
import shutil
import statistics
import struct
import sys
import tomllib
import zlib
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import itslive_h5 as X  # noqa: E402
from h5lite import H5Error  # noqa: E402

DATASET_ID = "noaa_crw_5km_degree_heating_week_i16"
SERIES_ID = "crw_dhw_5km_daily_i16"
NATURAL_RECORD_KIND = "crw_v31_daily_global_5km_dhw_file_full_grid"
SCRIPT_DIR = Path(__file__).resolve().parent
INVENTORY = SCRIPT_DIR / "files.tsv"
INVENTORY_SHA256 = "d27b64eb3b6937560dc9d1daf2cb47ea354fce9822509507938ddb93baf4b008"  # pinned 2026-12-15
VAR = "degree_heating_week"
ROWS, COLS = 3600, 7200
FILL = -32768
LICENSE_PREFIX = ("The data produced by Coral Reef Watch are available for use without restriction, "
                  "but Coral Reef Watch relies on the ethics and integrity of the user")
# Policy thresholds (fatal).
MIN_FILL_FRACTION, MAX_FILL_FRACTION = 0.40, 0.60
MAX_WATER_ZERO_FRACTION = 0.90
MAX_MOST_COMMON_FRACTION = 0.80
MIN_DISTINCT = 500
MIN_NONZERO_WATER = 100_000


# ---------------------------------------------------------------- inventory
def load_inventory() -> list[dict]:
    raw = INVENTORY.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if digest != INVENTORY_SHA256:
        raise ValueError(f"files.tsv sha256 {digest} != pinned {INVENTORY_SHA256}")
    lines = raw.decode("utf-8").splitlines()
    if lines[0].split("\t") != ["date", "file", "size", "md5"]:
        raise ValueError("unexpected files.tsv header")
    rows = []
    for line in lines[1:]:
        date, name, size, md5 = line.split("\t")
        if name != f"ct5km_dhw_v3.1_{date}.nc":
            raise ValueError(f"inconsistent row {line!r}")
        rows.append({"date": date, "file": name, "size": int(size), "md5": md5, "year": date[:4]})
    if len({r["date"] for r in rows}) != len(rows):
        raise ValueError("duplicate dates in files.tsv")
    return rows


def nc_path(downloads: Path, row: dict) -> Path:
    return downloads / "nc" / row["file"]


def check_source_bytes(data: bytes, row: dict) -> str | None:
    if len(data) != row["size"]:
        return f"size {len(data)} != pinned {row['size']}"
    got = hashlib.md5(data).hexdigest()
    if got != row["md5"]:
        return f"md5 {got} != pinned {row['md5']}"
    if not data.startswith(b"\x89HDF\r\n\x1a\n"):
        return "not an HDF5 file"
    return None


def cmd_plan(args: argparse.Namespace) -> None:
    rows = load_inventory()
    pending = []
    promoted = rejected = 0
    for row in rows:
        final = nc_path(args.downloads, row)
        part = final.with_name(final.name + ".part")
        if final.is_file():
            problem = check_source_bytes(final.read_bytes(), row)
            if problem is None:
                continue
            print(f"rejecting cached {final.name}: {problem}")
            final.unlink()
            rejected += 1
        if part.is_file():
            data = part.read_bytes()
            problem = check_source_bytes(data, row)
            if problem is None:
                part.replace(final)
                promoted += 1
                continue
            if len(data) >= row["size"]:
                print(f"rejecting partial {part.name}: {problem}")
                part.unlink()
                rejected += 1
        final.parent.mkdir(parents=True, exist_ok=True)
        url = f"{args.base_url.rstrip('/')}/{row['year']}/{row['file']}"
        pending.append((url, part))
    with args.config.open("w", encoding="utf-8") as handle:
        for url, part in pending:
            handle.write(f'url = "{url}"\noutput = "{part}"\n')
    print(f"plan inventory={len(rows)} pending={len(pending)} promoted={promoted} rejected={rejected}")


def cmd_check_sidecars(args: argparse.Namespace) -> None:
    rows = load_inventory()
    for row in rows:
        side = args.downloads / "md5" / (row["file"] + ".md5")
        parts = side.read_text(encoding="ascii").split()
        if parts != [row["md5"], row["file"]]:
            raise ValueError(f"{side.name}: sidecar {parts} disagrees with pinned md5 {row['md5']}")
    print(f"check-sidecars ok files={len(rows)}")


# ---------------------------------------------------------------- decoding (build route)
def first(value):
    return value[0] if isinstance(value, list) and len(value) == 1 else value


def text(value) -> str:
    value = first(value)
    return value.decode("utf-8") if isinstance(value, bytes) else str(value)


def check_metadata(f: X.ItsLiveH5, links: dict, row: dict) -> dict:
    for name in (VAR, "lat", "lon", "time", "mask"):
        if name not in links:
            raise ValueError(f"{row['file']}: missing variable {name}")
    ga = f.attributes(f.root_addr)
    checks = {
        "product_version": "3.1",
        "id": "Satellite_Daily_Global_5km_Degree_Heating_Week",
        "naming_authority": "gov.noaa.coralreefwatch",
        "time_coverage_start": f"{row['date']}T000000Z",
    }
    for key, want in checks.items():
        if text(ga.get(key)) != want:
            raise ValueError(f"{row['file']}: global {key}={ga.get(key)!r}, expected {want!r}")
    if not text(ga.get("license")).startswith(LICENSE_PREFIX):
        raise ValueError(f"{row['file']}: unexpected license attribute")
    at = f.attributes(links[VAR])
    if text(at.get("units")) != "degree_Celsius_weeks" or text(at.get("long_name")) != "degree heating week":
        raise ValueError(f"{row['file']}: unexpected units/long_name {at.get('units')!r} {at.get('long_name')!r}")
    if first(at.get("_FillValue")) != FILL:
        raise ValueError(f"{row['file']}: _FillValue {at.get('_FillValue')!r}")
    scale = first(at.get("scale_factor"))
    if not isinstance(scale, float) or abs(scale - 0.01) > 1e-6:
        raise ValueError(f"{row['file']}: scale_factor {scale!r}")
    if "add_offset" in at:
        raise ValueError(f"{row['file']}: unexpected add_offset")
    if first(at.get("valid_min")) != 0 or first(at.get("valid_max")) != 10000:
        raise ValueError(f"{row['file']}: valid range {at.get('valid_min')!r}..{at.get('valid_max')!r}")
    return {"scale_factor": round(scale, 6)}


def decode_build(path: Path, row: dict) -> bytes:
    f = X.ItsLiveH5(path.read_bytes())
    links = f.links(f.root_addr)
    check_metadata(f, links, row)
    rows, cols, grid, rep = X.read_int16_grid(f, links[VAR], X.unshuffle2_slices)
    if (rows, cols) != (ROWS, COLS) or rep["rank"] != 3:
        raise ValueError(f"{row['file']}: grid {rows}x{cols} rank {rep['rank']}")
    if rep["chunks_missing"] or rep["hdf5_fill"] != FILL:
        raise ValueError(f"{row['file']}: chunks_missing={rep['chunks_missing']} hdf5_fill={rep['hdf5_fill']}")
    return grid


# ---------------------------------------------------------------- decoding (verify route)
def unshuffle_interleave(data: bytes, elem: int) -> bytes:
    n = len(data) // elem
    if elem == 1:
        return data
    planes = [data[j * n:(j + 1) * n] for j in range(elem)]
    return bytes(b for t in zip(*planes) for b in t)


def read_grid_independent(f: X.ItsLiveH5, addr: int, elem: int, signed: bool,
                          rows: int = ROWS, cols: int = COLS) -> bytes:
    """Own chunk assembly (separate from itslive_h5.read_int16_grid): returns LE bytes, all chunks required."""
    info = f.dataset(addr)
    dt_ = info["datatype"]
    size = struct.unpack_from("<I", dt_, 4)[0]
    if dt_[0] & 0x0F != 0 or dt_[1] & 0x01 or bool(dt_[1] & 0x08) != signed or size != elem:
        raise H5Error(f"unexpected datatype {dt_[:8].hex()}")
    if tuple(info["shape"]) != (1, rows, cols):
        raise H5Error(f"unexpected shape {info['shape']}")
    filters = info["filters"]
    if [fid for fid, _fl, _v in filters] != [2, 1] or tuple(filters[0][2]) != (elem,):
        raise H5Error(f"unexpected filters {filters}")
    cd = tuple(info["chunk_dims"])
    if len(cd) != 4 or cd[0] != 1 or cd[3] != elem:
        raise H5Error(f"unexpected chunk dims {cd}")
    cr, cc = cd[1], cd[2]
    entries, _ = f.chunk_index(info["chunk_btree"], 4)
    want = {(r, c) for r in range(0, rows, cr) for c in range(0, cols, cc)}
    got = set()
    out = bytearray(rows * cols * elem)
    raw = f.raw
    for csize, mask, offs, caddr in entries:
        key = (offs[1], offs[2])
        if mask or offs[0] or offs[3] or key not in want or key in got:
            raise H5Error(f"bad chunk {offs} mask={mask}")
        got.add(key)
        plain = unshuffle_interleave(zlib.decompress(raw[caddr:caddr + csize]), elem)
        if len(plain) != cr * cc * elem:
            raise H5Error("chunk inflated to the wrong size")
        r0, c0 = key
        w = min(cc, cols - c0) * elem
        for r in range(min(cr, rows - r0)):
            s = r * cc * elem
            d = ((r0 + r) * cols + c0) * elem
            out[d:d + w] = plain[s:s + w]
    if got != want:
        raise H5Error(f"{len(want - got)} chunks missing")
    return bytes(out)


def time_seconds(f: X.ItsLiveH5, addr: int) -> int:
    info = f.dataset(addr)
    entries, _ = f.chunk_index(info["chunk_btree"], len(info["chunk_dims"]))
    csize, _m, _o, caddr = entries[0]
    data = unshuffle_interleave(zlib.decompress(f.raw[caddr:caddr + csize]), 4)
    return struct.unpack_from("<i", data, 0)[0]


def decode_verify(path: Path, row: dict) -> tuple[bytes, dict]:
    f = X.ItsLiveH5(path.read_bytes())
    links = f.links(f.root_addr)
    check_metadata(f, links, row)
    grid = read_grid_independent(f, links[VAR], 2, True)
    mask = read_grid_independent(f, links["mask"], 1, False)
    # Cross-check: DHW fill cells must be exactly the mask's non-water cells.
    t0 = bytes.maketrans(bytes(range(256)), bytes(1 if i == 0 else 0 for i in range(256)))
    t80 = bytes.maketrans(bytes(range(256)), bytes(1 if i == 0x80 else 0 for i in range(256)))
    lo, hi = grid[0::2], grid[1::2]
    is_fill = (int.from_bytes(lo.translate(t0), "little") & int.from_bytes(hi.translate(t80), "little"))
    is_water = int.from_bytes(mask.translate(t0), "little")
    if is_fill & is_water or (is_fill | is_water) != int.from_bytes(b"\x01" * (ROWS * COLS), "little"):
        raise ValueError(f"{row['file']}: _FillValue cells differ from mask != 0 cells")
    mcounts = collections.Counter(mask)
    if set(mcounts) - {0, 1, 2, 4}:
        raise ValueError(f"{row['file']}: unexpected mask flag values {sorted(mcounts)}")
    secs = time_seconds(f, links["time"])
    date = dt.date(int(row["date"][:4]), int(row["date"][4:6]), int(row["date"][6:]))
    want = int((dt.datetime(date.year, date.month, date.day, 12) - dt.datetime(1981, 1, 1)).total_seconds())
    if secs != want:
        raise ValueError(f"{row['file']}: time {secs} != {want} (noon of {row['date']})")
    return grid, {"mask_water": mcounts.get(0, 0), "mask_land": mcounts.get(1, 0),
                  "mask_missing": mcounts.get(2, 0), "mask_ice": mcounts.get(4, 0)}


# ---------------------------------------------------------------- stats / policy
def to_array(raw: bytes) -> array.array:
    a = array.array("h")
    a.frombytes(raw)
    if sys.byteorder == "big":
        a.byteswap()
    return a


def sample_stats(sample: bytes) -> dict:
    a = to_array(sample)
    n = len(a)
    counts = collections.Counter(a)
    fill = counts.get(FILL, 0)
    water = n - fill
    zero = counts.get(0, 0)
    valid = [v for v in counts if v != FILL]
    mc_value, mc_count = counts.most_common(1)[0]
    return {
        "value_count": n,
        "fill_count": fill,
        "fill_fraction": round(fill / n, 6),
        "water_count": water,
        "water_zero_count": zero,
        "water_zero_fraction": round(zero / water, 6) if water else 1.0,
        "water_nonzero_count": water - zero,
        "most_common_value": mc_value,
        "most_common_fraction": round(mc_count / n, 6),
        "valid_min": min(valid) if valid else None,
        "valid_max": max(valid) if valid else None,
        "values_above_valid_max_10000": sum(c for v, c in counts.items() if v != FILL and v > 10000),
        "negative_non_fill": sum(c for v, c in counts.items() if v != FILL and v < 0),
        "distinct_values": len(counts),
    }


def check_policy(st: dict, label: str) -> None:
    problems = []
    if st["value_count"] != ROWS * COLS:
        problems.append("value_count")
    if st["negative_non_fill"]:
        problems.append(f"{st['negative_non_fill']} negative non-fill values")
    if not MIN_FILL_FRACTION <= st["fill_fraction"] <= MAX_FILL_FRACTION:
        problems.append(f"fill fraction {st['fill_fraction']}")
    if st["water_zero_fraction"] > MAX_WATER_ZERO_FRACTION:
        problems.append(f"near-empty day: water zero fraction {st['water_zero_fraction']}")
    if st["most_common_fraction"] >= MAX_MOST_COMMON_FRACTION:
        problems.append(f"most common value fraction {st['most_common_fraction']}")
    if st["distinct_values"] < MIN_DISTINCT or st["water_nonzero_count"] < MIN_NONZERO_WATER:
        problems.append("degenerate value distribution")
    if problems:
        raise ValueError(f"{label}: policy violation: {'; '.join(problems)}")


# ---------------------------------------------------------------- outputs
def sample_rel(row: dict) -> str:
    return f"samples/{DATASET_ID}/{SERIES_ID}/ct5km_dhw_v3.1_{row['date']}.bin"


def index_row(row: dict, st: dict, digest: str) -> dict:
    return {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "role": "primary",
        "sample_path": sample_rel(row),
        "numeric_kind": "int",
        "bit_width": 16,
        "endianness": "little",
        "element_size_bytes": 2,
        "sample_size_bytes": 2 * st["value_count"],
        "value_count": st["value_count"],
        "shape": [ROWS, COLS],
        "sample_axes": ["lat_row_north_to_south", "lon_col_west_to_east"],
        "natural_record_kind": NATURAL_RECORD_KIND,
        "source_file": row["file"],
        "source_md5": row["md5"],
        "source_size_bytes": row["size"],
        "date": row["date"],
        "source_variable": VAR,
        "units": "degree_Celsius_weeks",
        "scale_factor_not_applied": 0.01,
        "fill_value": FILL,
        **{k: st[k] for k in st if k != "value_count"},
        "sample_sha256": digest,
    }


def manifest_series(manifest: Path) -> dict:
    data = tomllib.loads(manifest.read_text(encoding="utf-8"))
    return {s["id"]: s for s in data.get("series", [])}


def aggregate(rows_out: list[dict]) -> dict:
    return {
        "sample_count": len(rows_out),
        "total_values": sum(r["value_count"] for r in rows_out),
        "total_size_bytes": sum(r["sample_size_bytes"] for r in rows_out),
        "median_sample_values": statistics.median(r["value_count"] for r in rows_out),
        "fill_fraction": round(sum(r["fill_count"] for r in rows_out) / sum(r["value_count"] for r in rows_out), 6),
        "water_zero_fraction": round(sum(r["water_zero_count"] for r in rows_out)
                                     / sum(r["water_count"] for r in rows_out), 6),
        "min_water_zero_fraction": min(r["water_zero_fraction"] for r in rows_out),
        "max_water_zero_fraction": max(r["water_zero_fraction"] for r in rows_out),
        "max_most_common_fraction": max(r["most_common_fraction"] for r in rows_out),
        "valid_min": min(r["valid_min"] for r in rows_out),
        "valid_max": max(r["valid_max"] for r in rows_out),
        "values_above_valid_max_10000": sum(r["values_above_valid_max_10000"] for r in rows_out),
        "dates": [r["date"] for r in rows_out],
    }


def per_sample_line(st: dict) -> str:
    return (f"fill={st['fill_fraction']:.4f} water_zero={st['water_zero_fraction']:.4f} "
            f"most_common={st['most_common_value']}@{st['most_common_fraction']:.4f} "
            f"range={st['valid_min']}..{st['valid_max']} >10000={st['values_above_valid_max_10000']} "
            f"distinct={st['distinct_values']}")


def cmd_check_downloads(args: argparse.Namespace) -> None:
    rows = load_inventory()
    for i, row in enumerate(rows, 1):
        path = nc_path(args.downloads, row)
        problem = check_source_bytes(path.read_bytes(), row)
        if problem:
            raise ValueError(f"{row['file']}: {problem}")
        st = sample_stats(decode_build(path, row))
        check_policy(st, row["file"])
        print(f"[{i}/{len(rows)}] ok {row['file']} " + per_sample_line(st), flush=True)
    print(f"check-downloads ok files={len(rows)}")


def cmd_build(args: argparse.Namespace) -> None:
    rows = load_inventory()
    data_root = args.data_root.resolve()
    samples_root = data_root / "samples" / DATASET_ID
    tmp_root = data_root / "samples" / f".{DATASET_ID}.tmp"
    if tmp_root.exists():
        shutil.rmtree(tmp_root)
    rows_out = []
    for i, row in enumerate(rows, 1):
        path = nc_path(args.downloads, row)
        problem = check_source_bytes(path.read_bytes(), row)
        if problem:
            raise ValueError(f"{row['file']}: {problem}")
        sample = decode_build(path, row)
        st = sample_stats(sample)
        check_policy(st, row["file"])
        target = tmp_root / SERIES_ID / Path(sample_rel(row)).name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(sample)
        rows_out.append(index_row(row, st, hashlib.sha256(sample).hexdigest()))
        print(f"[{i}/{len(rows)}] {row['file']} " + per_sample_line(st), flush=True)
    if samples_root.exists():
        shutil.rmtree(samples_root)
    tmp_root.replace(samples_root)
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    index_path.parent.mkdir(parents=True, exist_ok=True)
    with index_path.open("w", encoding="utf-8") as handle:
        for r in rows_out:
            handle.write(json.dumps(r, sort_keys=True, separators=(",", ":")) + "\n")
    stats = {"dataset_id": DATASET_ID, "series": {SERIES_ID: aggregate(rows_out)}}
    stats_path = data_root / "filtered" / DATASET_ID / "ingest_stats.json"
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.write_text(json.dumps(stats, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(stats, indent=2, sort_keys=True))
    m = manifest_series(args.manifest).get(SERIES_ID, {})
    agg = stats["series"][SERIES_ID]
    if m.get("sample_count") != agg["sample_count"] or m.get("total_size_bytes") != agg["total_size_bytes"]:
        print(f"NOTE manifest totals differ from realized output: manifest=({m.get('sample_count')}, "
              f"{m.get('total_size_bytes')}) realized=({agg['sample_count']}, {agg['total_size_bytes']})")


def cmd_verify(args: argparse.Namespace) -> None:
    rows = load_inventory()
    data_root = args.data_root.resolve()
    samples_root = data_root / "samples" / DATASET_ID
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    stats_path = data_root / "filtered" / DATASET_ID / "ingest_stats.json"
    indexed = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line]
    by_path = {r["sample_path"]: r for r in indexed}
    if len(by_path) != len(indexed) or len(indexed) != len(rows):
        raise ValueError(f"index has {len(indexed)} rows, expected {len(rows)}")
    expected_files = set()
    rebuilt = []
    for i, row in enumerate(rows, 1):
        path = nc_path(args.downloads, row)
        problem = check_source_bytes(path.read_bytes(), row)
        if problem:
            raise ValueError(f"{row['file']}: {problem}")
        grid, minfo = decode_verify(path, row)
        rel = sample_rel(row)
        out = data_root / rel
        if not out.is_file() or out.read_bytes() != grid:
            raise ValueError(f"sample differs from independent decode: {rel}")
        st = sample_stats(grid)
        check_policy(st, row["file"])
        if st["water_count"] != minfo["mask_water"]:
            raise ValueError(f"{row['file']}: water count differs from mask")
        expect = index_row(row, st, hashlib.sha256(grid).hexdigest())
        if by_path.get(rel) != expect:
            raise ValueError(f"index row mismatch for {rel}")
        expected_files.add(out)
        rebuilt.append(expect)
        print(f"[{i}/{len(rows)}] verified {row['file']} " + per_sample_line(st)
              + " mask=" + ",".join(f"{k[5:]}:{v}" for k, v in minfo.items()), flush=True)
    actual = {p for p in samples_root.rglob("*") if p.is_file()}
    if actual != expected_files:
        raise ValueError(f"sample tree differs: extra={len(actual - expected_files)} missing={len(expected_files - actual)}")
    agg = aggregate(rebuilt)
    stats = json.loads(stats_path.read_text(encoding="utf-8"))
    if stats.get("series", {}).get(SERIES_ID) != agg:
        raise ValueError("ingest statistics differ from re-derived aggregates")
    m = manifest_series(args.manifest).get(SERIES_ID)
    if m is None or m.get("sample_count") != agg["sample_count"] or m.get("total_size_bytes") != agg["total_size_bytes"]:
        raise ValueError(f"manifest totals do not match realized output {agg['sample_count']}, {agg['total_size_bytes']}")
    if agg["median_sample_values"] < 1000:
        raise ValueError("median sample below 1,000 values")
    if agg["total_size_bytes"] > 1_000_000_000:
        raise ValueError(f"primary output {agg['total_size_bytes']} exceeds 1,000,000,000 bytes")
    digests = [r["sample_sha256"] for r in rebuilt]
    if len(set(digests)) != len(digests):
        raise ValueError("duplicate samples")
    print(json.dumps(agg, indent=2, sort_keys=True))
    print(f"verify ok samples={len(rebuilt)} total_size_bytes={agg['total_size_bytes']}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("plan")
    p.add_argument("--downloads", type=Path, required=True)
    p.add_argument("--base-url", required=True)
    p.add_argument("--config", type=Path, required=True)
    for name in ("check-sidecars", "check-downloads"):
        p = sub.add_parser(name)
        p.add_argument("--downloads", type=Path, required=True)
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--downloads", type=Path, required=True)
        p.add_argument("--data-root", type=Path, required=True)
        p.add_argument("--manifest", type=Path, required=True)
    args = ap.parse_args()
    {"plan": cmd_plan, "check-sidecars": cmd_check_sidecars, "check-downloads": cmd_check_downloads,
     "build": cmd_build, "verify": cmd_verify}[args.cmd](args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
