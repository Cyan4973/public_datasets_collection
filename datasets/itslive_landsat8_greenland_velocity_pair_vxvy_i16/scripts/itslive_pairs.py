#!/usr/bin/env python3
"""ITS_LIVE v02 Landsat-8 image-pair velocity components (vx, vy) as int16.

Subcommands
  parse-listing   S3 ListObjectsV2 XML (stdin) -> append .nc rows (discovery)
  candidates      listing rows -> STAC keys of name-level candidates (discovery)
  select          candidates + STAC JSON -> pinned inventory TSV (discovery)
  plan            write a curl config for missing / invalid granules (download)
  check-downloads decode every granule and check metadata (download)
  build           emit raw int16 valid-cell samples + samples.jsonl + ingest stats
  verify          independent re-decode + re-compaction, byte compare, policy re-check

Samples are the granule grid's valid cells only: every _FillValue -32767 cell
is dropped and the remaining stored int16 values are written unchanged in
row-major order (y as stored, x eastward).

Network I/O is done by the shell scripts with curl; this file only parses
local files.  Pure standard library.
"""
from __future__ import annotations

import argparse
import array
import collections
import datetime as dt
import hashlib
import html
import json
import re
import shutil
import statistics
import sys
import tomllib
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import itslive_h5 as X  # noqa: E402
from h5lite import H5Error  # noqa: E402

DATASET_ID = "itslive_landsat8_greenland_velocity_pair_vxvy_i16"
SCRIPT_DIR = Path(__file__).resolve().parent
INVENTORY = SCRIPT_DIR / "granules.tsv"
INVENTORY_SHA256 = "2407563195a8bcc97606af8d5b1eef158e17f535ac1d26ac336e8fcbd46002e7"  # pinned after discovery 2026-11-30
INVENTORY_COLUMNS = ["key", "size", "s3_etag", "wrs_path_row", "date_img1", "date_img2", "percent_valid_pixels"]

TILE_PREFIX = "velocity_image_pair/landsatOLI/v02/N60W050/"
DATE_DT_DAYS = 16
MIN_PERCENT_VALID = 90
PER_PATH_ROW = 2
FILL = -32767
MIN_DISTINCT_VALID = 200
MIN_VALID_FRACTION = 0.05
NATURAL_RECORD_KIND = "itslive_v02_landsat8_image_pair_granule_velocity_component_valid_cells"
SERIES = {
    "vx": ("itslive_l8_pair_vx_i16", "land_ice_surface_x_velocity", "velocity component in x direction"),
    "vy": ("itslive_l8_pair_vy_i16", "land_ice_surface_y_velocity", "velocity component in y direction"),
}
NAME_RE = re.compile(
    r"^LC08_L1TP_(\d{6})_(\d{8})_(\d{8})_02_T1_X_LC08_L1TP_(\d{6})_(\d{8})_(\d{8})_02_T1_G0120V02_P(\d{3})\.nc$"
)


def parse_date(s: str) -> dt.date:
    return dt.date(int(s[:4]), int(s[4:6]), int(s[6:8]))


# ---------------------------------------------------------------- discovery
def cmd_parse_listing(args: argparse.Namespace) -> None:
    text = sys.stdin.read()
    if "<ListBucketResult" not in text:
        raise ValueError("not an S3 ListBucketResult page")
    rows = []
    for block in re.findall(r"<Contents>(.*?)</Contents>", text, re.S):
        key = html.unescape(re.search(r"<Key>(.*?)</Key>", block).group(1))
        if not key.endswith(".nc"):
            continue
        size = re.search(r"<Size>(\d+)</Size>", block).group(1)
        etag = html.unescape(re.search(r"<ETag>(.*?)</ETag>", block).group(1)).strip('"')
        rows.append(f"{key}\t{size}\t{etag}\n")
    with args.out.open("a", encoding="utf-8") as handle:
        handle.writelines(rows)
    token = re.search(r"<NextContinuationToken>(.*?)</NextContinuationToken>", text)
    truncated = "<IsTruncated>true</IsTruncated>" in text
    if truncated != bool(token):
        raise ValueError("inconsistent pagination fields")
    print(html.unescape(token.group(1)) if token else "")


def name_candidate(key: str, size: str, etag: str) -> dict | None:
    if not key.startswith(TILE_PREFIX):
        return None
    m = NAME_RE.match(key[len(TILE_PREFIX):])
    if not m or m[1] != m[4]:
        return None
    if (parse_date(m[5]) - parse_date(m[2])).days != DATE_DT_DAYS:
        return None
    if int(m[7]) < MIN_PERCENT_VALID - 1:  # name P-value is truncated; STAC decides
        return None
    if not re.fullmatch(r"[0-9a-f]{32}(-[1-9][0-9]*)?", etag):
        raise ValueError(f"unexpected ETag for {key}: {etag}")
    return {"key": key, "size": int(size), "s3_etag": etag, "wrs_path_row": m[1],
            "date_img1": m[2], "date_img2": m[5]}


def read_listing(path: Path) -> list[dict]:
    out = []
    seen = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        key, size, etag = line.split("\t")
        if key in seen:
            raise ValueError(f"duplicate key in listing: {key}")
        seen.add(key)
        cand = name_candidate(key, size, etag)
        if cand:
            out.append(cand)
    return out


def cmd_candidates(args: argparse.Namespace) -> None:
    rows = read_listing(args.listing)
    with args.out.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(row["key"][:-3] + ".stac.json\n")
    print(f"candidates={len(rows)} listing_rows={sum(1 for _ in args.listing.open())}")


def cmd_select(args: argparse.Namespace) -> None:
    rows = read_listing(args.listing)
    kept = []
    for row in rows:
        stac_path = args.stac_dir / (Path(row["key"]).name[:-3] + ".stac.json")
        item = json.loads(stac_path.read_text(encoding="utf-8"))
        p = item["properties"]
        if item["id"] != Path(row["key"]).name[:-3]:
            raise ValueError(f"STAC id mismatch for {row['key']}")
        if p.get("platform") != "LC08" or p.get("proj:code") != "EPSG:3413" or p.get("version") != "002":
            continue
        if float(p["date_dt"]) != float(DATE_DT_DAYS):
            continue
        if int(p["percent_valid_pixels"]) < MIN_PERCENT_VALID:
            continue
        row["percent_valid_pixels"] = int(p["percent_valid_pixels"])
        kept.append(row)
    by = collections.defaultdict(list)
    for row in kept:
        by[row["wrs_path_row"]].append(row)
    chosen = []
    for pr in sorted(by):
        chosen.extend(sorted(by[pr], key=lambda r: (-r["percent_valid_pixels"], r["key"]))[:PER_PATH_ROW])
    chosen.sort(key=lambda r: r["key"])
    with args.out.open("w", encoding="utf-8") as handle:
        handle.write("\t".join(INVENTORY_COLUMNS) + "\n")
        for row in chosen:
            handle.write("\t".join(str(row[c]) for c in INVENTORY_COLUMNS) + "\n")
    print(f"stac_checked={len(rows)} passing={len(kept)} path_rows={len(by)} selected={len(chosen)} "
          f"bytes={sum(r['size'] for r in chosen)}")


# ---------------------------------------------------------------- inventory
def load_inventory() -> list[dict]:
    raw = INVENTORY.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if INVENTORY_SHA256 and digest != INVENTORY_SHA256:
        raise ValueError(f"inventory SHA-256 mismatch: {digest}")
    lines = raw.decode("utf-8").splitlines()
    if lines[0].split("\t") != INVENTORY_COLUMNS:
        raise ValueError("inventory header mismatch")
    rows = []
    for line in lines[1:]:
        row = dict(zip(INVENTORY_COLUMNS, line.split("\t")))
        row["size"] = int(row["size"])
        row["percent_valid_pixels"] = int(row["percent_valid_pixels"])
        if name_candidate(row["key"], str(row["size"]), row["s3_etag"]) is None:
            raise ValueError(f"inventory row violates the selection rule: {row['key']}")
        row["granule"] = Path(row["key"]).name[:-3]
        rows.append(row)
    if not rows or len({r["key"] for r in rows}) != len(rows):
        raise ValueError("empty or duplicated inventory")
    if [r["key"] for r in rows] != sorted(r["key"] for r in rows):
        raise ValueError("inventory is not sorted by key")
    per_pr = collections.Counter(r["wrs_path_row"] for r in rows)
    if max(per_pr.values()) > PER_PATH_ROW or min(r["percent_valid_pixels"] for r in rows) < MIN_PERCENT_VALID:
        raise ValueError("inventory violates the per-path/row cap or the percent-valid threshold")
    return rows


def source_path(downloads: Path, row: dict) -> Path:
    return downloads / "nc" / Path(row["key"]).name


MIB = 1024 * 1024
# Standard multipart part sizes (AWS CLI / boto3 default 8 MiB first).
PART_SIZES = (8 * MIB, 16 * MIB, 5 * MIB, 32 * MIB, 64 * MIB, 100 * MIB, 128 * MIB, 10 * MIB, 15 * MIB, 50 * MIB)


def etag_matches(data: bytes, etag: str) -> str | None:
    """Return how the S3 ETag was matched, or None.  Single-part ETags are the
    object MD5; multipart ETags are MD5(concat(part MD5s)) + '-<parts>'."""
    if "-" not in etag:
        return "md5" if hashlib.md5(data).hexdigest() == etag else None
    digest, parts = etag.split("-")
    parts = int(parts)
    for size in PART_SIZES:
        if -(-len(data) // size) != parts:
            continue
        joined = b"".join(hashlib.md5(data[i:i + size]).digest() for i in range(0, len(data), size))
        if hashlib.md5(joined).hexdigest() == digest:
            return f"multipart_md5_{size // MIB}MiB"
    return None


def check_source_bytes(data: bytes, row: dict) -> str | None:
    if len(data) != row["size"]:
        return f"size {len(data)} != {row['size']}"
    if etag_matches(data, row["s3_etag"]) is None:
        return f"content does not match the pinned S3 ETag {row['s3_etag']}"
    if data[:8] != b"\x89HDF\r\n\x1a\n":
        return "missing HDF5 signature"
    return None


def cmd_plan(args: argparse.Namespace) -> None:
    rows = load_inventory()
    pending = []
    promoted = rejected = 0
    for row in rows:
        final = source_path(args.downloads, row)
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
        pending.append((args.base_url.rstrip("/") + "/" + row["key"], part))
    with args.config.open("w", encoding="utf-8") as handle:
        for url, part in pending:
            handle.write(f'url = "{url}"\noutput = "{part}"\n')
    print(f"plan inventory={len(rows)} pending={len(pending)} promoted={promoted} rejected={rejected}")


# ---------------------------------------------------------------- decoding
def first(value):
    return value[0] if isinstance(value, list) and len(value) == 1 else value


def decode_granule(path: Path, row: dict, unshuffle) -> dict:
    """Decode and validate one granule; return grids and metadata."""
    data = path.read_bytes()
    problem = check_source_bytes(data, row)
    if problem:
        raise ValueError(f"{path.name}: {problem}")
    f = X.ItsLiveH5(data)
    links = f.links(f.root_addr)
    for need in ("vx", "vy", "img_pair_info", "mapping", "x", "y"):
        if need not in links:
            raise ValueError(f"{path.name}: missing variable {need}")
    flavour = "v2_object_headers" if data[f.root_addr:f.root_addr + 4] == b"OHDR" else "v1_symbol_table"
    ga = f.attributes(f.root_addr)
    if ga.get("satellite") != "Landsat 8" or ga.get("scene_pair_type") != "optical":
        raise ValueError(f"{path.name}: unexpected satellite/scene_pair_type {ga.get('satellite')!r}")
    if ga.get("motion_detection_method") != "feature" or ga.get("title") != "autoRIFT surface velocities":
        raise ValueError(f"{path.name}: unexpected processing attributes")
    ip = f.attributes(links["img_pair_info"])
    if ip.get("id_img1") != row["granule"][:40] or ip.get("id_img2") != row["granule"][43:83]:
        raise ValueError(f"{path.name}: image ids differ from the granule name")
    for k in ("satellite_img1", "satellite_img2"):
        if str(first(ip.get(k))).split(".")[0] != "8":
            raise ValueError(f"{path.name}: {k}={ip.get(k)!r} is not Landsat 8")
    date_dt = float(first(ip["date_dt"]))
    if not 15.5 <= date_dt <= 16.5:
        raise ValueError(f"{path.name}: date_dt {date_dt} outside the 16-day band")
    mp = f.attributes(links["mapping"])
    if first(mp.get("spatial_epsg")) != 3413:
        raise ValueError(f"{path.name}: mapping is not EPSG:3413")
    gt = str(mp.get("GeoTransform", "")).split()
    if len(gt) != 6 or float(gt[1]) != 120.0 or float(gt[5]) != -120.0:
        raise ValueError(f"{path.name}: grid spacing is not 120 m ({gt})")
    out = {"flavour": flavour, "date_dt": date_dt,
           "roi_valid_percentage": float(first(ip.get("roi_valid_percentage", -1))), "grids": {}}
    shapes = set()
    for var, (_sid, std_name, desc) in SERIES.items():
        at = f.attributes(links[var])
        if at.get("units") != "meter/year" or at.get("_FillValue") != [FILL]:
            raise ValueError(f"{path.name}: {var} units/_FillValue {at.get('units')!r} {at.get('_FillValue')!r}")
        if at.get("standard_name") != std_name or at.get("description") != desc:
            raise ValueError(f"{path.name}: {var} standard_name/description changed")
        if any(k in at for k in ("scale_factor", "add_offset")):
            raise ValueError(f"{path.name}: {var} carries scale_factor/add_offset")
        rows_, cols, grid, rep = X.read_int16_grid(f, links[var], unshuffle)
        if rep["hdf5_fill"] not in (None, FILL):
            raise ValueError(f"{path.name}: HDF5 fill value {rep['hdf5_fill']} != {FILL}")
        shapes.add((rows_, cols))
        out["grids"][var] = (rows_, cols, grid, rep)
    if len(shapes) != 1:
        raise ValueError(f"{path.name}: vx and vy shapes differ {shapes}")
    rows_, cols = shapes.pop()
    for axis, n in (("y", rows_), ("x", cols)):
        if f.dataset(links[axis])["shape"] != (n,):
            raise ValueError(f"{path.name}: coordinate {axis} length differs from grid")
    return out


def to_array(raw: bytes) -> array.array:
    a = array.array("h")
    a.frombytes(raw)
    if sys.byteorder == "big":
        a.byteswap()
    return a


def to_le_bytes(a: array.array) -> bytes:
    if sys.byteorder == "big":
        a = array.array("h", a)
        a.byteswap()
    return a.tobytes()


def compact_filter(grid: bytes) -> tuple[bytes, int, int]:
    """Build route: drop _FillValue cells with an array comprehension.
    Returns (compacted LE bytes, native cell count, native fill count)."""
    a = to_array(grid)
    kept = array.array("h", [v for v in a if v != FILL])
    return to_le_bytes(kept), len(a), len(a) - len(kept)


def compact_mask(grid: bytes) -> tuple[bytes, int, int]:
    """Verify route: scan the raw little-endian byte pairs, build a keep mask
    and select whole 2-byte cells with itertools.compress (no int16 array)."""
    import itertools
    lo, hi = FILL & 0xFF, (FILL >> 8) & 0xFF
    n = len(grid) // 2
    mv = memoryview(grid)
    keep = [not (a == lo and b == hi) for a, b in zip(mv[0::2], mv[1::2])]
    cells = (grid[2 * i:2 * i + 2] for i in range(n))
    out = b"".join(itertools.compress(cells, keep))
    return out, n, n - sum(keep)


def sample_stats(sample: bytes, native_n: int, native_fill: int) -> dict:
    a = to_array(sample)
    n = len(a)
    st = {
        "value_count": n,
        "native_value_count": native_n,
        "native_fill_count": native_fill,
        "native_fill_fraction": round(native_fill / native_n, 6) if native_n else None,
        "fill_count_in_sample": a.count(FILL),
        "minus32768_count": a.count(-32768),
    }
    if n:
        st.update({
            "valid_min": min(a),
            "valid_max": max(a),
            "valid_abs_ge_1000": sum(1 for v in a if v >= 1000 or v <= -1000),
            "distinct_valid": len(set(a)),
        })
    return st


def check_policy(stats: dict, label: str) -> None:
    if stats["native_value_count"] != stats["value_count"] + stats["native_fill_count"]:
        raise ValueError(f"{label}: compacted count + fill count != native cell count")
    if stats["fill_count_in_sample"]:
        raise ValueError(f"{label}: {stats['fill_count_in_sample']} fill cells remain after compaction")
    if stats["minus32768_count"]:
        raise ValueError(f"{label}: contains -32768 (not a declared value)")
    if stats["value_count"] < MIN_VALID_FRACTION * stats["native_value_count"]:
        raise ValueError(f"{label}: valid fraction below {MIN_VALID_FRACTION} of the native grid")
    if stats["distinct_valid"] < MIN_DISTINCT_VALID:
        raise ValueError(f"{label}: only {stats['distinct_valid']} distinct valid values (degenerate)")
    if stats["valid_min"] == stats["valid_max"]:
        raise ValueError(f"{label}: constant valid values")


def cmd_check_downloads(args: argparse.Namespace) -> None:
    rows = load_inventory()
    for i, row in enumerate(rows, 1):
        g = decode_granule(source_path(args.downloads, row), row, X.unshuffle2_slices)
        summary = []
        for var in SERIES:
            r, c, grid, _rep = g["grids"][var]
            st = sample_stats(*compact_filter(grid))
            check_policy(st, f"{row['granule']}:{var}")
            summary.append(f"{var}={r}x{c} native_fill={st['native_fill_fraction']:.3f} valid={st['value_count']} "
                           f"range={st['valid_min']}..{st['valid_max']}")
        print(f"[{i}/{len(rows)}] ok {row['granule']} {g['flavour']} dt={g['date_dt']:.3f} " + " ".join(summary), flush=True)
    print(f"check-downloads ok granules={len(rows)}")


# ---------------------------------------------------------------- outputs
def sample_rel(series_id: str, granule: str) -> str:
    return f"samples/{DATASET_ID}/{series_id}/{granule}.bin"


def index_row(row: dict, var: str, g: dict, st: dict, digest: str) -> dict:
    series_id = SERIES[var][0]
    r, c, _grid, _rep = g["grids"][var]
    if st["native_value_count"] != r * c:
        raise ValueError(f"{row['granule']}:{var}: native cell count differs from the grid shape")
    return {
        "dataset_id": DATASET_ID,
        "series_id": series_id,
        "role": "primary",
        "sample_path": sample_rel(series_id, row["granule"]),
        "numeric_kind": "int",
        "bit_width": 16,
        "endianness": "little",
        "element_size_bytes": 2,
        "sample_size_bytes": 2 * st["value_count"],
        "value_count": st["value_count"],
        "shape": [r, c],
        "native_value_count": st["native_value_count"],
        "native_fill_count": st["native_fill_count"],
        "native_fill_fraction": st["native_fill_fraction"],
        "sample_axes": ["valid_cell_row_major"],
        "natural_record_kind": NATURAL_RECORD_KIND,
        "source_key": row["key"],
        "source_variable": var,
        "hdf5_flavour": g["flavour"],
        "wrs_path_row": row["wrs_path_row"],
        "date_img1": row["date_img1"],
        "date_img2": row["date_img2"],
        "date_dt_days": round(g["date_dt"], 6),
        "percent_valid_pixels_stac": row["percent_valid_pixels"],
        "dropped_fill_value": FILL,
        "valid_min": st["valid_min"],
        "valid_max": st["valid_max"],
        "valid_abs_ge_1000": st["valid_abs_ge_1000"],
        "distinct_valid": st["distinct_valid"],
        "sample_sha256": digest,
    }


def manifest_series(manifest: Path) -> dict:
    data = tomllib.loads(manifest.read_text(encoding="utf-8"))
    return {s["id"]: s for s in data.get("series", [])}


def aggregate(rows_out: list[dict]) -> dict:
    per = {}
    for var, (sid, _a, _b) in SERIES.items():
        rs = [r for r in rows_out if r["series_id"] == sid]
        values = sum(r["value_count"] for r in rs)
        native = sum(r["native_value_count"] for r in rs)
        fills = sum(r["native_fill_count"] for r in rs)
        if native != values + fills:
            raise ValueError(f"{sid}: valid + fill != native cell total")
        per[sid] = {
            "sample_count": len(rs),
            "total_values": values,
            "native_total_values": native,
            "native_fill_count": fills,
            "total_size_bytes": sum(r["sample_size_bytes"] for r in rs),
            "median_sample_values": statistics.median(r["value_count"] for r in rs),
            "min_sample_values": min(r["value_count"] for r in rs),
            "max_sample_values": max(r["value_count"] for r in rs),
            "native_fill_fraction": round(fills / native, 6),
            "min_sample_native_fill_fraction": min(r["native_fill_fraction"] for r in rs),
            "max_sample_native_fill_fraction": max(r["native_fill_fraction"] for r in rs),
            "valid_min": min(r["valid_min"] for r in rs),
            "valid_max": max(r["valid_max"] for r in rs),
            "shapes": dict(collections.Counter(f"{r['shape'][0]}x{r['shape'][1]}" for r in rs)),
        }
    return per


def cmd_build(args: argparse.Namespace) -> None:
    rows = load_inventory()
    data_root = args.data_root.resolve()
    samples_root = data_root / "samples" / DATASET_ID
    tmp_root = data_root / "samples" / f".{DATASET_ID}.tmp"
    if tmp_root.exists():
        shutil.rmtree(tmp_root)
    rows_out = []
    flavours = collections.Counter()
    for i, row in enumerate(rows, 1):
        g = decode_granule(source_path(args.downloads, row), row, X.unshuffle2_slices)
        flavours[g["flavour"]] += 1
        for var, (sid, _a, _b) in SERIES.items():
            sample, native_n, native_fill = compact_filter(g["grids"][var][2])
            st = sample_stats(sample, native_n, native_fill)
            check_policy(st, f"{row['granule']}:{var}")
            target = tmp_root / sid / f"{row['granule']}.bin"
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(sample)
            rows_out.append(index_row(row, var, g, st, hashlib.sha256(sample).hexdigest()))
        print(f"[{i}/{len(rows)}] {row['granule']} {g['flavour']} shape={g['grids']['vx'][0]}x{g['grids']['vx'][1]} "
              f"native_fill={rows_out[-1]['native_fill_fraction']:.3f} valid={rows_out[-1]['value_count']}", flush=True)
    if samples_root.exists():
        shutil.rmtree(samples_root)
    tmp_root.replace(samples_root)
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    index_path.parent.mkdir(parents=True, exist_ok=True)
    with index_path.open("w", encoding="utf-8") as handle:
        for r in rows_out:
            handle.write(json.dumps(r, sort_keys=True, separators=(",", ":")) + "\n")
    stats = {"dataset_id": DATASET_ID, "granules": len(rows), "hdf5_flavours": dict(flavours),
             "series": aggregate(rows_out),
             "total_size_bytes": sum(r["sample_size_bytes"] for r in rows_out),
             "total_values": sum(r["value_count"] for r in rows_out),
             "native_total_values": sum(r["native_value_count"] for r in rows_out),
             "native_fill_fraction": round(sum(r["native_fill_count"] for r in rows_out)
                                           / sum(r["native_value_count"] for r in rows_out), 6)}
    stats_path = data_root / "filtered" / DATASET_ID / "ingest_stats.json"
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.write_text(json.dumps(stats, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(stats, indent=2, sort_keys=True))
    man = manifest_series(args.manifest)
    for sid, agg in stats["series"].items():
        m = man.get(sid, {})
        if m.get("sample_count") != agg["sample_count"] or m.get("total_size_bytes") != agg["total_size_bytes"]:
            print(f"NOTE manifest totals for {sid} differ from realized output: manifest="
                  f"({m.get('sample_count')}, {m.get('total_size_bytes')}) realized="
                  f"({agg['sample_count']}, {agg['total_size_bytes']}); verify will fail until updated")


def cmd_verify(args: argparse.Namespace) -> None:
    rows = load_inventory()
    data_root = args.data_root.resolve()
    samples_root = data_root / "samples" / DATASET_ID
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    stats_path = data_root / "filtered" / DATASET_ID / "ingest_stats.json"
    indexed = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line]
    by_path = {r["sample_path"]: r for r in indexed}
    if len(by_path) != len(indexed) or len(indexed) != 2 * len(rows):
        raise ValueError(f"index has {len(indexed)} rows, expected {2 * len(rows)}")
    expected_files = set()
    rebuilt = []
    for i, row in enumerate(rows, 1):
        # Independent route: per-element interleave unshuffle instead of slices.
        g = decode_granule(source_path(args.downloads, row), row, X.unshuffle2_interleave)
        for var, (sid, _a, _b) in SERIES.items():
            # Independent compaction route: byte-pair mask + itertools.compress.
            sample, native_n, native_fill = compact_mask(g["grids"][var][2])
            rel = sample_rel(sid, row["granule"])
            path = data_root / rel
            if not path.is_file() or path.read_bytes() != sample:
                raise ValueError(f"sample differs from fresh decode + compaction: {rel}")
            st = sample_stats(sample, native_n, native_fill)
            check_policy(st, f"{row['granule']}:{var}")
            expect = index_row(row, var, g, st, hashlib.sha256(sample).hexdigest())
            if by_path.get(rel) != expect:
                raise ValueError(f"index row mismatch for {rel}")
            expected_files.add(path)
            rebuilt.append(expect)
        print(f"[{i}/{len(rows)}] verified {row['granule']}", flush=True)
    actual = {p for p in samples_root.rglob("*") if p.is_file()}
    if actual != expected_files:
        raise ValueError(f"sample tree differs from inventory: extra={len(actual - expected_files)} "
                         f"missing={len(expected_files - actual)}")
    stats = json.loads(stats_path.read_text(encoding="utf-8"))
    agg = aggregate(rebuilt)
    if stats.get("series") != agg or stats.get("total_values") != sum(a["total_values"] for a in agg.values()):
        raise ValueError("ingest statistics differ from re-derived aggregates")
    man = manifest_series(args.manifest)
    total = 0
    for sid, a in agg.items():
        m = man.get(sid)
        if m is None or m.get("sample_count") != a["sample_count"] or m.get("total_size_bytes") != a["total_size_bytes"]:
            raise ValueError(f"manifest totals for {sid} do not match realized output {a['sample_count']}, {a['total_size_bytes']}")
        if a["median_sample_values"] < 1000:
            raise ValueError(f"{sid}: median sample below 1,000 values")
        total += a["total_size_bytes"]
    if total > 1_000_000_000:
        raise ValueError(f"primary output {total} exceeds 1,000,000,000 bytes")
    print(json.dumps(agg, indent=2, sort_keys=True))
    print(f"verify ok samples={len(rebuilt)} total_size_bytes={total}")


def main() -> int:
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("parse-listing"); s.add_argument("--out", type=Path, required=True)
    s = sub.add_parser("candidates"); s.add_argument("--listing", type=Path, required=True); s.add_argument("--out", type=Path, required=True)
    s = sub.add_parser("select"); s.add_argument("--listing", type=Path, required=True); s.add_argument("--stac-dir", type=Path, required=True); s.add_argument("--out", type=Path, required=True)
    s = sub.add_parser("plan"); s.add_argument("--downloads", type=Path, required=True); s.add_argument("--base-url", required=True); s.add_argument("--config", type=Path, required=True)
    s = sub.add_parser("check-downloads"); s.add_argument("--downloads", type=Path, required=True)
    for name in ("build", "verify"):
        s = sub.add_parser(name)
        s.add_argument("--downloads", type=Path, required=True)
        s.add_argument("--data-root", type=Path, required=True)
        s.add_argument("--manifest", type=Path, required=True)
    args = p.parse_args()
    {
        "parse-listing": cmd_parse_listing, "candidates": cmd_candidates, "select": cmd_select,
        "plan": cmd_plan, "check-downloads": cmd_check_downloads, "build": cmd_build, "verify": cmd_verify,
    }[args.cmd](args)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, KeyError, H5Error) as exc:
        raise SystemExit(f"{DATASET_ID}: {exc}") from exc
