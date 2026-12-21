#!/usr/bin/env python3
"""NOAA Coral Reef Watch v3.1 daily global 5 km Bleaching Alert Area (8 categories) as uint8.

Subcommands
  plan            write a curl config for missing / invalid .nc files (download)
  check-sidecars  check the downloaded .md5 sidecars against the pinned table
  check-downloads decode every file and check metadata + value policy (download)
  build           emit one raw uint8 full-grid sample per file + samples.jsonl + stats
  verify          independent re-decode, byte compare, mask cross-check, policy re-check

Every sample is the full stored bleaching_alert_area grid of one daily BAA5
file: 3600 rows (north to south, as stored) x 7200 columns (west to east), the
stored uint8 alert-level codes unchanged (0 No Stress, 1 Watch, 2 Warning,
3..7 Alert Levels 1..5), _FillValue 251 kept in place for land / sea-ice /
missing cells (never remapped).

Network I/O is done by the shell scripts with curl; this file only parses
local files.  Pure standard library.
"""
from __future__ import annotations

import argparse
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

DATASET_ID = "noaa_crw_5km_baa5_bleaching_alert_level_u8"
SERIES_ID = "crw_baa5_5km_daily_u8"
NATURAL_RECORD_KIND = "crw_v31_daily_global_5km_baa5_file_full_grid"
SCRIPT_DIR = Path(__file__).resolve().parent
INVENTORY = SCRIPT_DIR / "files.tsv"
INVENTORY_SHA256 = "4ab6b55b087456363dde69f24ac66267dde091480e587ff9d33d408f094320c2"  # pinned 2026-12-21
VAR = "bleaching_alert_area"
ROWS, COLS = 3600, 7200
FILL = 251
LEVELS = tuple(range(8))
ALLOWED = frozenset(LEVELS) | {FILL}
TITLE = "NOAA Coral Reef Watch Daily Global 5km Satellite Bleaching Alert Area (Eight Categories)"
GLOBAL_ID = "Satellite_Daily_Global_5km_Bleaching_Alert_Area_Eight_Categories"
SOURCE = "Coral Reef Watch Daily Global 5km Satellite Sea Surface Temperature v3.1 (CoralTemp v3.1)"
COMMENT_PREFIX = ("Bleaching Alert Area (BAA) values are coral bleaching heat stress levels: 0 - No Stress; "
                  "1 - Bleaching Watch; 2 - Bleaching Warning; 3 - Bleaching Alert Level 1; "
                  "4 - Bleaching Alert Level 2; 5 - Bleaching Alert Level 3; 6 - Bleaching Alert Level 4; "
                  "7 - Bleaching Alert Level 5.")
LICENSE_PREFIX = ("The data produced by Coral Reef Watch are available for use without restriction, "
                  "but Coral Reef Watch relies on the ethics and integrity of the user")
# Policy thresholds (fatal).
MIN_FILL_FRACTION, MAX_FILL_FRACTION = 0.40, 0.60
MAX_MOST_COMMON_FRACTION = 0.80
MIN_DISTINCT_LEVELS = 4          # distinct non-fill levels per sample
MIN_STRESSED_WATER = 100_000     # water cells with level >= 1 per sample
MAX_WATER_ZERO_FRACTION = 0.95   # rejects near-empty (all "No Stress") days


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
        if name != f"ct5km_baa5_v3.1_{date}.nc":
            raise ValueError(f"inconsistent row {line!r}")
        rows.append({"date": date, "file": name, "size": int(size), "md5": md5, "year": date[:4]})
    dates = [dt.date(int(r["date"][:4]), int(r["date"][4:6]), int(r["date"][6:])) for r in rows]
    # The fixed calendar grid: every 20th day from 2024-01-01.
    if [(d - dt.date(2024, 1, 1)).days for d in dates] != [20 * k for k in range(len(rows))]:
        raise ValueError("files.tsv dates are not the 20-day grid from 2024-01-01")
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


# ---------------------------------------------------------------- metadata
def first(value):
    return value[0] if isinstance(value, list) and len(value) == 1 else value


def text(value) -> str:
    value = first(value)
    return value.decode("utf-8") if isinstance(value, bytes) else str(value)


def check_metadata(f: X.ItsLiveH5, links: dict, row: dict) -> None:
    for name in (VAR, "lat", "lon", "time", "mask"):
        if name not in links:
            raise ValueError(f"{row['file']}: missing variable {name}")
    ga = f.attributes(f.root_addr)
    checks = {
        "product_version": "3.1",
        "id": GLOBAL_ID,
        "naming_authority": "gov.noaa.coralreefwatch",
        "source": SOURCE,
        "time_coverage_start": f"{row['date']}T000000Z",
    }
    for key, want in checks.items():
        if text(ga.get(key)) != want:
            raise ValueError(f"{row['file']}: global {key}={ga.get(key)!r}, expected {want!r}")
    if text(ga.get("title")).strip() != TITLE:
        raise ValueError(f"{row['file']}: title {ga.get('title')!r} is not the eight-category BAA product")
    if not text(ga.get("license")).startswith(LICENSE_PREFIX):
        raise ValueError(f"{row['file']}: unexpected license attribute")
    at = f.attributes(links[VAR])
    if text(at.get("units")) != "stress_level" or text(at.get("long_name")) != "bleaching alert area":
        raise ValueError(f"{row['file']}: unexpected units/long_name {at.get('units')!r} {at.get('long_name')!r}")
    if not text(at.get("comment")).startswith(COMMENT_PREFIX):
        raise ValueError(f"{row['file']}: unexpected level legend {at.get('comment')!r}")
    if first(at.get("_FillValue")) != FILL:
        raise ValueError(f"{row['file']}: _FillValue {at.get('_FillValue')!r}")
    if first(at.get("valid_min")) != 0 or first(at.get("valid_max")) != 7:
        raise ValueError(f"{row['file']}: valid range {at.get('valid_min')!r}..{at.get('valid_max')!r}")
    if first(at.get("scale_factor", [1])) != 1 or "add_offset" in at:
        raise ValueError(f"{row['file']}: unexpected scale_factor/add_offset")
    mt = f.attributes(links["mask"])
    if list(mt.get("flag_values", [])) != [0, 1, 2, 4] or text(mt.get("flag_meanings")) != "valid-water land missing ice":
        raise ValueError(f"{row['file']}: unexpected mask flags {mt.get('flag_values')!r} {mt.get('flag_meanings')!r}")


# ---------------------------------------------------------------- decoding (build route)
def is_u8(datatype: bytes) -> bool:
    klass = datatype[0] & 0x0F
    size = struct.unpack_from("<I", datatype, 4)[0]
    offset, precision = struct.unpack_from("<HH", datatype, 8)
    return klass == 0 and datatype[1] & 0x09 == 0 and size == 1 and offset == 0 and precision == 8


def unshuffle_slices(data: bytes, elem: int) -> bytes:
    """HDF5 shuffle-filter inverse by strided slice assignment (identity for elem == 1)."""
    n = len(data) // elem
    out = bytearray(len(data))
    for j in range(elem):
        out[j::elem] = data[j * n:(j + 1) * n]
    return bytes(out)


def read_u8_grid(f: X.ItsLiveH5, addr: int) -> tuple[bytes, dict]:
    """Assemble a (1, ROWS, COLS) uint8 shuffle(1)+deflate chunked variable; every chunk must be stored."""
    info = f.dataset(addr)
    if not is_u8(info["datatype"]):
        raise H5Error(f"variable is not uint8: {info['datatype'][:12].hex()}")
    if tuple(info["shape"]) != (1, ROWS, COLS):
        raise H5Error(f"unexpected dataspace {info['shape']}")
    if info["layout_class"] != 2:
        raise H5Error("variable is not chunked")
    filters = info["filters"]
    if [fid for fid, _fl, _v in filters] != [X.FILTER_SHUFFLE, X.FILTER_DEFLATE] or tuple(filters[0][2]) != (1,):
        raise H5Error(f"unexpected filter pipeline {filters}")
    cdims = tuple(info["chunk_dims"])
    if len(cdims) != 4 or cdims[0] != 1 or cdims[3] != 1:
        raise H5Error(f"unexpected chunk dims {cdims}")
    crows, ccols = cdims[1], cdims[2]
    fill = f.fill_value_bytes(addr)
    if fill != bytes([FILL]):
        raise H5Error(f"HDF5 fill value {fill!r} != {FILL}")
    entries, _final = f.chunk_index(info["chunk_btree"], 4)
    expected = {(r, c) for r in range(0, ROWS, crows) for c in range(0, COLS, ccols)}
    seen: set[tuple[int, int]] = set()
    grid = bytearray(fill * (ROWS * COLS))
    raw = f.raw
    for size, mask, offsets, chunk_addr in entries:
        if mask != 0:
            raise H5Error("chunk with skipped filters")
        if offsets[0] or offsets[3]:
            raise H5Error(f"unexpected chunk offsets {offsets}")
        key = (offsets[1], offsets[2])
        if key not in expected or key in seen:
            raise H5Error(f"unexpected or duplicate chunk {offsets}")
        seen.add(key)
        if chunk_addr + size > len(raw):
            raise H5Error("chunk exceeds file")
        # Filter pipeline on write: shuffle(1) then deflate; undo in reverse order.
        data = zlib.decompress(raw[chunk_addr:chunk_addr + size])
        if len(data) != crows * ccols:
            raise H5Error(f"chunk inflated to {len(data)} bytes, expected {crows * ccols}")
        plain = unshuffle_slices(data, 1)
        r0, c0 = key
        width = min(ccols, COLS - c0)
        for r in range(min(crows, ROWS - r0)):
            dst = (r0 + r) * COLS + c0
            grid[dst:dst + width] = plain[r * ccols:r * ccols + width]
    if seen != expected:
        raise H5Error(f"{len(expected - seen)} of {len(expected)} chunks missing")
    return bytes(grid), {"chunk_rows": crows, "chunk_cols": ccols, "chunks_stored": len(seen)}


def decode_build(path: Path, row: dict) -> tuple[bytes, bytes]:
    f = X.ItsLiveH5(path.read_bytes())
    links = f.links(f.root_addr)
    check_metadata(f, links, row)
    grid, _rep = read_u8_grid(f, links[VAR])
    mask, _ = read_u8_grid(f, links["mask"])
    return grid, mask


# ---------------------------------------------------------------- decoding (verify route)
def unshuffle_interleave(data: bytes, elem: int) -> bytes:
    n = len(data) // elem
    if elem == 1:
        return data
    planes = [data[j * n:(j + 1) * n] for j in range(elem)]
    return bytes(b for t in zip(*planes) for b in t)


def read_grid_independent(f: X.ItsLiveH5, addr: int, elem: int, signed: bool,
                          rows: int = ROWS, cols: int = COLS) -> bytes:
    """Own chunk assembly (separate from read_u8_grid): returns LE bytes, all chunks required."""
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


def decode_verify(path: Path, row: dict) -> tuple[bytes, bytes]:
    f = X.ItsLiveH5(path.read_bytes())
    links = f.links(f.root_addr)
    check_metadata(f, links, row)
    grid = read_grid_independent(f, links[VAR], 1, False)
    mask = read_grid_independent(f, links["mask"], 1, False)
    secs = time_seconds(f, links["time"])
    date = dt.date(int(row["date"][:4]), int(row["date"][4:6]), int(row["date"][6:]))
    want = int((dt.datetime(date.year, date.month, date.day, 12) - dt.datetime(1981, 1, 1)).total_seconds())
    if secs != want:
        raise ValueError(f"{row['file']}: time {secs} != {want} (noon of {row['date']})")
    return grid, mask


# ---------------------------------------------------------------- mask cross-check
def fill_matches_mask(grid: bytes, mask: bytes) -> bool:
    """True when grid == FILL exactly where mask != 0 (land / missing / ice)."""
    if len(grid) != len(mask):
        return False
    t_fill = bytes.maketrans(bytes(range(256)), bytes(1 if i == FILL else 0 for i in range(256)))
    t_nonwater = bytes.maketrans(bytes(range(256)), bytes(0 if i == 0 else 1 for i in range(256)))
    return grid.translate(t_fill) == mask.translate(t_nonwater)


def mask_counts(mask: bytes) -> dict:
    c = collections.Counter(mask)
    if set(c) - {0, 1, 2, 4}:
        raise ValueError(f"unexpected mask flag values {sorted(c)}")
    return {"mask_water": c.get(0, 0), "mask_land": c.get(1, 0),
            "mask_missing": c.get(2, 0), "mask_ice": c.get(4, 0)}


# ---------------------------------------------------------------- stats / policy
def sample_stats(sample: bytes) -> dict:
    n = len(sample)
    counts = {v: sample.count(bytes([v])) for v in sorted(ALLOWED)}
    fill = counts[FILL]
    water = n - fill
    zero = counts[0]
    out_of_set = n - sum(counts.values())
    mc_value = max(sorted(ALLOWED), key=lambda v: (counts[v], -v))
    levels = [v for v in LEVELS if counts[v]]
    return {
        "value_count": n,
        "fill_count": fill,
        "fill_fraction": round(fill / n, 6) if n else 1.0,
        "water_count": water,
        "water_zero_count": zero,
        "water_zero_fraction": round(zero / water, 6) if water else 1.0,
        "stressed_water_count": water - zero - out_of_set,
        "level_counts": {str(v): counts[v] for v in LEVELS},
        "distinct_levels": len(levels),
        "level_min": min(levels) if levels else None,
        "level_max": max(levels) if levels else None,
        "most_common_value": mc_value,
        "most_common_fraction": round(counts[mc_value] / n, 6) if n else 1.0,
        "out_of_set_count": out_of_set,
    }


def check_policy(st: dict, label: str) -> None:
    problems = []
    if st["value_count"] != ROWS * COLS:
        problems.append("value_count")
    if st["out_of_set_count"]:
        problems.append(f"{st['out_of_set_count']} values outside {{0..7, 251}}")
    if not MIN_FILL_FRACTION <= st["fill_fraction"] <= MAX_FILL_FRACTION:
        problems.append(f"fill fraction {st['fill_fraction']}")
    if st["most_common_fraction"] >= MAX_MOST_COMMON_FRACTION:
        problems.append(f"most common value fraction {st['most_common_fraction']}")
    if st["water_zero_fraction"] > MAX_WATER_ZERO_FRACTION:
        problems.append(f"near-empty day: water zero fraction {st['water_zero_fraction']}")
    if st["distinct_levels"] < MIN_DISTINCT_LEVELS or st["stressed_water_count"] < MIN_STRESSED_WATER:
        problems.append(f"degenerate level distribution: levels={st['distinct_levels']} "
                        f"stressed={st['stressed_water_count']}")
    if problems:
        raise ValueError(f"{label}: policy violation: {'; '.join(problems)}")


# ---------------------------------------------------------------- outputs
def sample_rel(row: dict) -> str:
    return f"samples/{DATASET_ID}/{SERIES_ID}/ct5km_baa5_v3.1_{row['date']}.bin"


def index_row(row: dict, st: dict, minfo: dict, digest: str) -> dict:
    return {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "role": "primary",
        "sample_path": sample_rel(row),
        "numeric_kind": "uint",
        "bit_width": 8,
        "endianness": "little",
        "element_size_bytes": 1,
        "sample_size_bytes": st["value_count"],
        "value_count": st["value_count"],
        "shape": [ROWS, COLS],
        "sample_axes": ["lat_row_north_to_south", "lon_col_west_to_east"],
        "natural_record_kind": NATURAL_RECORD_KIND,
        "source_file": row["file"],
        "source_md5": row["md5"],
        "source_size_bytes": row["size"],
        "date": row["date"],
        "source_variable": VAR,
        "units": "stress_level",
        "fill_value": FILL,
        "min": min(v for v in (st["level_min"], FILL) if v is not None),
        "max": FILL if st["fill_count"] else st["level_max"],
        **{k: st[k] for k in st if k != "value_count"},
        **minfo,
        "sample_sha256": digest,
    }


def manifest_series(manifest: Path) -> dict:
    data = tomllib.loads(manifest.read_text(encoding="utf-8"))
    return {s["id"]: s for s in data.get("series", [])}


def aggregate(rows_out: list[dict]) -> dict:
    total_values = sum(r["value_count"] for r in rows_out)
    level_totals = {str(v): sum(r["level_counts"][str(v)] for r in rows_out) for v in LEVELS}
    return {
        "sample_count": len(rows_out),
        "total_values": total_values,
        "total_size_bytes": sum(r["sample_size_bytes"] for r in rows_out),
        "median_sample_values": statistics.median(r["value_count"] for r in rows_out),
        "fill_fraction": round(sum(r["fill_count"] for r in rows_out) / total_values, 6),
        "min_fill_fraction": min(r["fill_fraction"] for r in rows_out),
        "max_fill_fraction": max(r["fill_fraction"] for r in rows_out),
        "water_zero_fraction": round(sum(r["water_zero_count"] for r in rows_out)
                                     / sum(r["water_count"] for r in rows_out), 6),
        "min_water_zero_fraction": min(r["water_zero_fraction"] for r in rows_out),
        "max_water_zero_fraction": max(r["water_zero_fraction"] for r in rows_out),
        "max_most_common_fraction": max(r["most_common_fraction"] for r in rows_out),
        "level_totals": level_totals,
        "fill_total": sum(r["fill_count"] for r in rows_out),
        "samples_with_level_7": sum(1 for r in rows_out if r["level_counts"]["7"]),
        "dates": [r["date"] for r in rows_out],
    }


def check_aggregate(agg: dict) -> None:
    missing = [v for v, c in agg["level_totals"].items() if c == 0]
    if missing:
        raise ValueError(f"levels never observed across the collection: {missing}")


def per_sample_line(st: dict) -> str:
    lv = " ".join(f"{k}:{v}" for k, v in st["level_counts"].items())
    return (f"fill={st['fill_fraction']:.4f} water_zero={st['water_zero_fraction']:.4f} "
            f"most_common={st['most_common_value']}@{st['most_common_fraction']:.4f} "
            f"levels=[{lv}]")


def cmd_check_downloads(args: argparse.Namespace) -> None:
    rows = load_inventory()
    for i, row in enumerate(rows, 1):
        path = nc_path(args.downloads, row)
        problem = check_source_bytes(path.read_bytes(), row)
        if problem:
            raise ValueError(f"{row['file']}: {problem}")
        grid, mask = decode_build(path, row)
        st = sample_stats(grid)
        check_policy(st, row["file"])
        if not fill_matches_mask(grid, mask):
            raise ValueError(f"{row['file']}: fill cells differ from mask != 0 cells")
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
        sample, mask = decode_build(path, row)
        st = sample_stats(sample)
        check_policy(st, row["file"])
        if not fill_matches_mask(sample, mask):
            raise ValueError(f"{row['file']}: fill cells differ from mask != 0 cells")
        minfo = mask_counts(mask)
        target = tmp_root / SERIES_ID / Path(sample_rel(row)).name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(sample)
        rows_out.append(index_row(row, st, minfo, hashlib.sha256(sample).hexdigest()))
        print(f"[{i}/{len(rows)}] {row['file']} " + per_sample_line(st), flush=True)
    agg = aggregate(rows_out)
    check_aggregate(agg)
    if samples_root.exists():
        shutil.rmtree(samples_root)
    tmp_root.replace(samples_root)
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    index_path.parent.mkdir(parents=True, exist_ok=True)
    with index_path.open("w", encoding="utf-8") as handle:
        for r in rows_out:
            handle.write(json.dumps(r, sort_keys=True, separators=(",", ":")) + "\n")
    stats = {"dataset_id": DATASET_ID, "series": {SERIES_ID: agg}}
    stats_path = data_root / "filtered" / DATASET_ID / "ingest_stats.json"
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.write_text(json.dumps(stats, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(stats, indent=2, sort_keys=True))
    m = manifest_series(args.manifest).get(SERIES_ID, {})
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
        grid, mask = decode_verify(path, row)
        rel = sample_rel(row)
        out = data_root / rel
        if not out.is_file() or out.read_bytes() != grid:
            raise ValueError(f"sample differs from independent decode: {rel}")
        # Independent value-set check (bytes.translate deletion, separate from sample_stats).
        stray = grid.translate(None, bytes(sorted(ALLOWED)))
        if stray:
            raise ValueError(f"{row['file']}: {len(stray)} values outside {{0..7, 251}}")
        if not fill_matches_mask(grid, mask):
            raise ValueError(f"{row['file']}: fill cells differ from mask != 0 cells")
        st = sample_stats(grid)
        check_policy(st, row["file"])
        minfo = mask_counts(mask)
        if st["water_count"] != minfo["mask_water"]:
            raise ValueError(f"{row['file']}: water count differs from mask")
        expect = index_row(row, st, minfo, hashlib.sha256(grid).hexdigest())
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
    check_aggregate(agg)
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
