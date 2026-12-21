#!/usr/bin/env python3
"""OSI SAF sea ice concentration CDR v3.1 (OSI-450-a1), NH daily ice_conc grids.

Subcommands:
  select           choose the 1st/15th-of-month files from local THREDDS catalogs
  pin              join the selection with HEAD responses into file_list.tsv
  plan             write a curl config for files that are missing or incomplete
  check-downloads  decode every downloaded file, record sha256s
  build            emit one little-endian int16 432x432 sample per file
  verify           independently re-decode and re-check every sample
  selftest         run the synthetic HDF5 decode/rejection tests

Pure standard library.  HDF5 parsing uses the vendored ``h5lite.py`` (copied
unchanged from datasets/noaa_cdr_seaice_conc_nh_daily_u8/scripts/).
"""
from __future__ import annotations

import argparse
import calendar
import collections
import hashlib
import json
import os
import re
import struct
import sys
import tomllib
import zlib
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import h5lite  # noqa: E402

DATASET_ID = "osisaf_cdr_v3p1_nh_sea_ice_conc_centipercent_i16"
SERIES_ID = "ice_conc_nh_i16"
VARIABLE = "ice_conc"
FILE_BASE = "https://thredds.met.no/thredds/fileServer/osisaf/met.no/reprocessed/ice/conc_450a1_files"
FIRST_YEAR, LAST_YEAR = 1988, 2020
NY = NX = 432
SHAPE = (1, NY, NX)
VALUE_COUNT = NY * NX
FILL = -32767
VALID_MIN, VALID_MAX = 0, 10000
MAX_SINGLE_VALUE_FRACTION = 0.80
INT32_LE = bytes.fromhex("100800000400000000002000")
NAME_RE = re.compile(r"ice_conc_nh_ease2-250_cdr-v3p1_(\d{8})1200\.nc")
FILE_LIST_HEADER = ["date", "slot", "rel_path", "size_bytes", "last_modified"]

EXPECTED_GLOBAL = {
    "product_id": "osi-450-a1",
    "product_version": "3.1",
    "license": "http://creativecommons.org/licenses/by/4.0/",
    "doi": "10.15770/EUM_SAF_OSI_0023",
    "time_coverage_duration": "P1D",
    "spatial_resolution": "25.0 km grid spacing",
    "geospatial_bounds_crs": "EPSG:6931",
}
EXPECTED_VARIABLE = {
    "units": "%",
    "standard_name": "sea_ice_area_fraction",
    "_FillValue": [FILL],
    "valid_min": [VALID_MIN],
    "valid_max": [VALID_MAX],
}


def fail(message: str) -> None:
    raise SystemExit(f"FATAL: {message}")


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def iso_date(date: str) -> str:
    return f"{date[:4]}-{date[4:6]}-{date[6:8]}"


# ----------------------------------------------------------------- file list
def load_file_list(path: Path) -> list[dict]:
    lines = path.read_text().splitlines()
    if not lines or lines[0].split("\t") != FILE_LIST_HEADER:
        fail(f"{path}: unexpected header")
    rows = []
    for line in lines[1:]:
        date, slot, rel_path, size, modified = line.split("\t")
        match = NAME_RE.fullmatch(Path(rel_path).name)
        if not match or match.group(1) != date or rel_path != f"{date[:4]}/{date[4:6]}/{Path(rel_path).name}":
            fail(f"{path}: inconsistent row {line!r}")
        rows.append({"date": date, "slot": slot, "rel_path": rel_path, "name": Path(rel_path).name,
                     "size": int(size), "last_modified": modified})
    expected = (LAST_YEAR - FIRST_YEAR + 1) * 12 * 2
    if len(rows) != expected:
        fail(f"{path}: {len(rows)} rows, expected {expected}")
    if len({r["date"] for r in rows}) != len(rows):
        fail(f"{path}: duplicate dates")
    if [r["date"] for r in rows] != sorted(r["date"] for r in rows):
        fail(f"{path}: rows not sorted by date")
    return rows


def source_path(downloads: Path, row: dict) -> Path:
    return downloads / "nc" / row["name"]


def sample_rel(row: dict) -> str:
    return f"samples/{DATASET_ID}/{SERIES_ID}/ice_conc_nh_{row['date']}.bin"


# ------------------------------------------------------------------- select
def cmd_select(args: argparse.Namespace) -> None:
    out = []
    for year in range(FIRST_YEAR, LAST_YEAR + 1):
        for month in range(1, 13):
            text = (Path(args.catalogs) / f"{year}{month:02d}.xml").read_text()
            days = set()
            for date in NAME_RE.findall(text):
                if int(date[:4]) == year and int(date[4:6]) == month:
                    days.add(int(date[6:8]))
            last = calendar.monthrange(year, month)[1]
            for slot, lo, hi in (("a", 1, 14), ("b", 15, last)):
                chosen = [d for d in range(lo, hi + 1) if d in days]
                if not chosen:
                    fail(f"no NH file in {year}-{month:02d} days {lo}..{hi}")
                date = f"{year}{month:02d}{chosen[0]:02d}"
                out.append(f"{date}\t{slot}\t{year}/{month:02d}/ice_conc_nh_ease2-250_cdr-v3p1_{date}1200.nc")
    Path(args.out).write_text("\n".join(out) + "\n")
    print(f"selected={len(out)}")


def parse_header_dump(text: str) -> tuple[int, str]:
    blocks = [b for b in re.split(r"\r?\n\r?\n", text) if b.strip()]
    final = blocks[-1].splitlines()
    if not re.match(r"HTTP/\S+ 200", final[0]):
        fail(f"unexpected final status {final[0]!r}")
    fields = {}
    for line in final[1:]:
        key, _, value = line.partition(":")
        fields[key.strip().lower()] = value.strip()
    return int(fields["content-length"]), fields.get("last-modified", "")


def cmd_pin(args: argparse.Namespace) -> None:
    rows = [line.split("\t") for line in Path(args.selection).read_text().splitlines() if line]
    out = ["\t".join(FILE_LIST_HEADER)]
    total = 0
    for date, slot, rel_path in rows:
        size, modified = parse_header_dump((Path(args.headers) / f"{Path(rel_path).name}.txt").read_text())
        if not 900_000 <= size <= 1_400_000:
            fail(f"{rel_path}: implausible size {size}")
        total += size
        out.append(f"{date}\t{slot}\t{rel_path}\t{size}\t{modified}")
    Path(args.out).write_text("\n".join(out) + "\n")
    print(f"pinned={len(rows)} total_bytes={total}")


# --------------------------------------------------------------- download
def cmd_plan(args: argparse.Namespace) -> None:
    rows = load_file_list(Path(args.file_list))
    downloads = Path(args.downloads)
    lines = []
    for row in rows:
        path = source_path(downloads, row)
        if path.exists():
            size = path.stat().st_size
            if size == row["size"]:
                with path.open("rb") as handle:
                    if handle.read(8) == h5lite.HDF5_SIGNATURE:
                        continue
                path.unlink()
                print(f"discard bad-signature {row['name']}")
            elif size > row["size"]:
                path.unlink()
                print(f"discard oversized {row['name']} ({size} > {row['size']})")
        lines.append(f'url = "{FILE_BASE}/{row["rel_path"]}"\noutput = "{path}"\n')
    Path(args.config).write_text("".join(lines))
    print(f"pending={len(lines)} of {len(rows)}")


# ------------------------------------------------------------------ decode
def unshuffle_slices(data: bytes, element_size: int) -> bytes:
    """HDF5 shuffle inverse: byte lane k of element i is at data[k*n + i]."""
    n = len(data) // element_size
    out = bytearray(len(data))
    for lane in range(element_size):
        out[lane::element_size] = data[lane * n:(lane + 1) * n]
    return bytes(out)


def values_from_slices(data: bytes) -> list[int]:
    plain = unshuffle_slices(data, 4)
    return list(struct.unpack(f"<{len(plain) // 4}i", plain))


def values_from_lanes(data: bytes) -> list[int]:
    """Independent inverse shuffle by arithmetic recombination of the 4 byte lanes."""
    n = len(data) // 4
    l0, l1, l2, l3 = data[:n], data[n:2 * n], data[2 * n:3 * n], data[3 * n:]
    out = []
    for b0, b1, b2, b3 in zip(l0, l1, l2, l3):
        u = b0 | (b1 << 8) | (b2 << 16) | (b3 << 24)
        out.append(u - (1 << 32) if u & 0x80000000 else u)
    return out


def decode_grid(raw: bytes, date: str, link_index: str = "name", lanes: str = "slices") -> tuple[list[int], dict]:
    """Return the int32 ice_conc values (row-major y,x) of one daily file."""
    h5 = h5lite.H5File(raw)
    globals_ = h5.attributes(h5.root_addr)
    for key, expected in EXPECTED_GLOBAL.items():
        if globals_.get(key) != expected:
            raise h5lite.H5Error(f"global attribute {key}={globals_.get(key)!r} != {expected!r}")
    if globals_.get("time_coverage_start") != f"{iso_date(date)}T00:00:00Z":
        raise h5lite.H5Error(f"time_coverage_start {globals_.get('time_coverage_start')!r} does not match {date}")
    links = h5.links(h5.root_addr, link_index)
    if VARIABLE not in links:
        raise h5lite.H5Error(f"no root link named {VARIABLE!r}")
    addr = links[VARIABLE]
    attrs = h5.attributes(addr)
    for key, expected in EXPECTED_VARIABLE.items():
        if attrs.get(key) != expected:
            raise h5lite.H5Error(f"{VARIABLE}.{key}={attrs.get(key)!r} != {expected!r}")
    scale = attrs.get("scale_factor")
    if not (isinstance(scale, list) and len(scale) == 1 and abs(scale[0] - 0.01) < 1e-6):
        raise h5lite.H5Error(f"{VARIABLE}.scale_factor={scale!r} is not 0.01")
    info = h5.dataset(addr)
    if info["shape"] != SHAPE:
        raise h5lite.H5Error(f"dataspace {info['shape']} != {SHAPE}")
    if info["datatype"][:12] != INT32_LE:
        raise h5lite.H5Error(f"datatype {info['datatype'].hex()} is not little-endian signed int32")
    if info.get("layout_class") != 2 or tuple(info.get("chunk_dims", ())) != SHAPE + (4,):
        raise h5lite.H5Error(f"layout is not one {SHAPE} int32 chunk: {info['layout_raw'].hex()}")
    filters = info["filters"]
    if len(filters) != 2 or filters[0][0] != 2 or filters[0][2] != (4,) or filters[1][0] != 1 \
            or len(filters[1][2]) != 1 or not 1 <= filters[1][2][0] <= 9:
        raise h5lite.H5Error(f"filter pipeline {filters} is not shuffle(4) + deflate")
    chunks, final_key = h5.chunk_index(info["chunk_btree"], len(SHAPE) + 1)
    if len(chunks) != 1:
        raise h5lite.H5Error(f"expected exactly one chunk, found {len(chunks)}")
    size, mask, offsets, chunk_addr = chunks[0]
    if mask != 0 or offsets != (0, 0, 0, 0) or tuple(final_key[:3]) != SHAPE:
        raise h5lite.H5Error(f"unexpected chunk key mask={mask} offsets={offsets} final={final_key}")
    if chunk_addr + size > len(raw):
        raise h5lite.H5Error("chunk extent exceeds file")
    inflater = zlib.decompressobj()
    data = inflater.decompress(raw[chunk_addr:chunk_addr + size])
    if not inflater.eof or inflater.unused_data or len(data) != 4 * VALUE_COUNT:
        raise h5lite.H5Error("chunk does not inflate to exactly one int32 grid")
    if lanes == "slices":
        values = values_from_slices(data)
    elif lanes == "arith":
        values = values_from_lanes(data)
    else:
        raise ValueError(lanes)
    return values, {"deflate_level": filters[1][2][0], "chunk_stored_bytes": size}


def grid_profile(values: list[int]) -> dict:
    """Shared missing-value / degeneracy policy (build and verify)."""
    if len(values) != VALUE_COUNT:
        raise h5lite.H5Error(f"grid has {len(values)} values, expected {VALUE_COUNT}")
    counts = collections.Counter(values)
    bad = [v for v in counts if v != FILL and not VALID_MIN <= v <= VALID_MAX]
    if bad:
        raise h5lite.H5Error(f"values outside {{{FILL}}} U [{VALID_MIN},{VALID_MAX}]: {sorted(bad)[:10]}")
    top_value, top_count = counts.most_common(1)[0]
    if top_count >= MAX_SINGLE_VALUE_FRACTION * VALUE_COUNT:
        raise h5lite.H5Error(f"degenerate grid: value {top_value} fills {top_count}/{VALUE_COUNT} cells")
    valid = [v for v in counts if v != FILL]
    intermediate = sum(c for v, c in counts.items() if VALID_MIN < v < VALID_MAX)
    if counts[FILL] == 0:
        raise h5lite.H5Error("grid has no land/outside-grid fill cells (static mask missing)")
    if len(valid) < 100 or intermediate < 1000:
        raise h5lite.H5Error(f"degenerate grid: {len(valid)} distinct valid values, {intermediate} intermediate cells")
    stored = [v for v in counts]
    return {
        "fill_count": counts[FILL],
        "valid_count": VALUE_COUNT - counts[FILL],
        "zero_count": counts[0],
        "full_count": counts[VALID_MAX],
        "intermediate_count": intermediate,
        "distinct_valid": len(valid),
        "min": min(stored),
        "max": max(stored),
        "valid_min": min(valid),
        "valid_max": max(valid),
    }


def pack_i16(values: list[int]) -> bytes:
    return struct.pack(f"<{len(values)}h", *values)


def stored_profile(payload: bytes) -> dict:
    """Profile recomputed from the stored int16 bytes (index min/max come from here)."""
    return grid_profile(list(struct.unpack(f"<{len(payload) // 2}h", payload)))


def index_row(row: dict, payload: bytes, profile: dict, source_sha: str) -> dict:
    return {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_path": sample_rel(row),
        "numeric_kind": "int",
        "bit_width": 16,
        "endianness": "little",
        "element_size_bytes": 2,
        "sample_size_bytes": len(payload),
        "value_count": len(payload) // 2,
        "shape": [NY, NX],
        "axes": ["y", "x"],
        "date": iso_date(row["date"]),
        "slot": row["slot"],
        "source_file": row["rel_path"],
        "source_size_bytes": row["size"],
        "source_sha256": source_sha,
        "sample_sha256": sha256_hex(payload),
        "fill_value": FILL,
        **profile,
    }


def load_sha_table(downloads: Path) -> dict[str, tuple[int, str]]:
    path = downloads / "sha256.tsv"
    if not path.exists():
        fail(f"{path} missing; run download.sh first")
    out = {}
    for line in path.read_text().splitlines():
        name, size, digest = line.split("\t")
        out[name] = (int(size), digest)
    return out


def read_source(downloads: Path, row: dict) -> bytes:
    path = source_path(downloads, row)
    if not path.exists():
        fail(f"missing source file {path}")
    raw = path.read_bytes()
    if len(raw) != row["size"]:
        fail(f"{row['name']}: size {len(raw)} != pinned {row['size']}")
    if raw[:8] != h5lite.HDF5_SIGNATURE:
        fail(f"{row['name']}: missing HDF5 signature")
    return raw


def cmd_check_downloads(args: argparse.Namespace) -> None:
    rows = load_file_list(Path(args.file_list))
    downloads = Path(args.downloads)
    lines = []
    for i, row in enumerate(rows):
        raw = read_source(downloads, row)
        try:
            values, _meta = decode_grid(raw, row["date"])
            grid_profile(values)
        except (h5lite.H5Error, struct.error, KeyError, IndexError, zlib.error) as error:
            fail(f"{row['name']}: semantic check failed: {error}")
        lines.append(f"{row['name']}\t{len(raw)}\t{sha256_hex(raw)}")
        if (i + 1) % 100 == 0:
            print(f"checked {i + 1}/{len(rows)}")
    (downloads / "sha256.tsv").write_text("\n".join(lines) + "\n")
    print(f"check-downloads ok files={len(rows)} bytes={sum(r['size'] for r in rows)}")


def manifest_series(manifest: Path) -> dict:
    data = tomllib.loads(manifest.read_text())
    series = [s for s in data["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        fail(f"manifest must declare exactly one series {SERIES_ID}")
    return series[0]


def cmd_build(args: argparse.Namespace) -> None:
    import selftest
    selftest.main(quiet=True)
    print("selftest=ok")
    rows = load_file_list(Path(args.file_list))
    downloads = Path(args.downloads)
    data_root = Path(args.data_root)
    shas = load_sha_table(downloads)
    sample_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    sample_dir.mkdir(parents=True, exist_ok=True)
    for stale in sample_dir.glob("*"):
        stale.unlink()
    index_dir = data_root / "index" / DATASET_ID
    index_dir.mkdir(parents=True, exist_ok=True)
    out_rows = []
    total = 0
    for i, row in enumerate(rows):
        raw = read_source(downloads, row)
        source_sha = sha256_hex(raw)
        if shas.get(row["name"]) != (len(raw), source_sha):
            fail(f"{row['name']}: sha256/size differs from download-time record")
        values, _meta = decode_grid(raw, row["date"], "name", "slices")
        grid_profile(values)
        payload = pack_i16(values)
        profile = stored_profile(payload)
        tmp = data_root / (sample_rel(row) + ".tmp")
        tmp.write_bytes(payload)
        os.replace(tmp, data_root / sample_rel(row))
        out_rows.append(index_row(row, payload, profile, source_sha))
        total += len(payload)
        if (i + 1) % 100 == 0:
            print(f"built {i + 1}/{len(rows)}")
    tmp = index_dir / "samples.jsonl.tmp"
    tmp.write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in out_rows))
    os.replace(tmp, index_dir / "samples.jsonl")
    series = manifest_series(Path(args.manifest))
    print(f"realized sample_count={len(out_rows)} total_size_bytes={total}")
    if series["sample_count"] != len(out_rows) or series["total_size_bytes"] != total:
        fail(f"manifest declares sample_count={series['sample_count']} total_size_bytes={series['total_size_bytes']}")
    print("build ok")


def cmd_verify(args: argparse.Namespace) -> None:
    rows = load_file_list(Path(args.file_list))
    downloads = Path(args.downloads)
    data_root = Path(args.data_root)
    shas = load_sha_table(downloads)
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    index_rows = [json.loads(line) for line in index_path.read_text().splitlines() if line.strip()]
    if len(index_rows) != len(rows):
        fail(f"index has {len(index_rows)} rows, expected {len(rows)}")
    sample_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in sample_dir.iterdir())
    expected_names = sorted(Path(sample_rel(r)).name for r in rows)
    if on_disk != expected_names:
        fail("sample directory does not hold exactly the expected sample files")
    seen_samples = set()
    fill_counts = collections.Counter()
    global_values = set()
    total = 0
    for i, (row, entry) in enumerate(zip(rows, index_rows)):
        raw = read_source(downloads, row)
        source_sha = sha256_hex(raw)
        if shas.get(row["name"]) != (len(raw), source_sha):
            fail(f"{row['name']}: sha256/size differs from download-time record")
        # Independent path: creation-order link index + arithmetic lane recombination.
        values, _meta = decode_grid(raw, row["date"], "creation_order", "arith")
        expected_payload = struct.pack(f"<{VALUE_COUNT}h", *values)
        payload = (data_root / sample_rel(row)).read_bytes()
        if payload != expected_payload:
            fail(f"{sample_rel(row)}: bytes differ from independent re-decode")
        profile = stored_profile(payload)
        expected_entry = index_row(row, payload, profile, source_sha)
        if entry != expected_entry:
            diff = {k: (entry.get(k), expected_entry.get(k)) for k in set(entry) | set(expected_entry)
                    if entry.get(k) != expected_entry.get(k)}
            fail(f"index row {i} mismatch: {diff}")
        digest = expected_entry["sample_sha256"]
        if digest in seen_samples:
            fail(f"{sample_rel(row)}: duplicate of an earlier sample")
        seen_samples.add(digest)
        fill_counts[profile["fill_count"]] += 1
        global_values.update(set(values))
        total += len(payload)
        if (i + 1) % 100 == 0:
            print(f"verified {i + 1}/{len(rows)}")
    if len(global_values) < 5000:
        fail(f"only {len(global_values)} distinct values across the series")
    series = manifest_series(Path(args.manifest))
    if series["sample_count"] != len(rows) or series["total_size_bytes"] != total:
        fail(f"manifest totals {series['sample_count']}/{series['total_size_bytes']} != realized {len(rows)}/{total}")
    if series["bit_width"] != 16 or series["numeric_kind"] != "int" or series["role"] != "primary":
        fail("manifest series typing mismatch")
    print(f"fill_count_distribution={dict(fill_counts)}")
    print(f"verify ok samples={len(rows)} total_size_bytes={total} distinct_values={len(global_values)}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("select"); p.add_argument("--catalogs", required=True); p.add_argument("--out", required=True)
    p = sub.add_parser("pin")
    p.add_argument("--selection", required=True); p.add_argument("--headers", required=True); p.add_argument("--out", required=True)
    p = sub.add_parser("plan")
    p.add_argument("--file-list", required=True); p.add_argument("--downloads", required=True); p.add_argument("--config", required=True)
    p = sub.add_parser("check-downloads"); p.add_argument("--file-list", required=True); p.add_argument("--downloads", required=True)
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--file-list", required=True); p.add_argument("--downloads", required=True)
        p.add_argument("--data-root", required=True); p.add_argument("--manifest", required=True)
    sub.add_parser("selftest")
    args = parser.parse_args()
    if args.command == "selftest":
        import selftest
        selftest.main()
        return
    {"select": cmd_select, "pin": cmd_pin, "plan": cmd_plan, "check-downloads": cmd_check_downloads,
     "build": cmd_build, "verify": cmd_verify}[args.command](args)


if __name__ == "__main__":
    main()
