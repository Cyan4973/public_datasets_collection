#!/usr/bin/env python3
"""GOES-16 SEISS SGPS L1b daily files: spacecraft solar-array current, group 1-4.

Subcommands:
  select           parse the monthly Apache listings and apply the weekly
                   selection rule (every 7th UTC day from 2020-01-01 through
                   2025-04-07); write the selected date/filename table
  write-inventory  combine the selection with HTTP HEAD sizes (and any
                   SHA-256 already pinned in files.tsv) into files.tsv
  check-listings   confirm every pinned filename is still listed upstream
  plan             write a curl config for files that are missing or partial,
                   promoting completed .part files after size/SHA-256 checks
  check-downloads  fully decode every downloaded file (semantic validation)
  build            emit one raw little-endian uint16 sample per UTC day
                   (column 0 of solar_array_current[86400,4]) plus the index

The NetCDF4/HDF5 files are decoded with the pure-stdlib reader h5lite.py,
copied unchanged from datasets/noaa_cdr_seaice_conc_nh_daily_u8.  Variables
are always selected by link name, never by position.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import re
import struct
import sys
import zlib
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from h5lite import H5Error, H5File  # noqa: E402

DATASET_ID = "noaa_ncei_goes16_seiss_sgps_l1b_solar_array_current_dn_u16"
SERIES_ID = "goes16_solar_array_current_grp1_dn_u16"
BASE_URL = (
    "https://data.ngdc.noaa.gov/platforms/solar-space-observing-satellites/"
    "goes/goes16/l1b/seis-l1b-sgps"
)
FIRST_DAY = dt.date(2020, 1, 1)   # first day in the GOES-16 SGPS L1b archive
LAST_DAY = dt.date(2025, 4, 7)    # last GOES-16 (GOES-East) day in the archive
STEP_DAYS = 7
NAME_RE = re.compile(r"^ops_seis-l1b-sgps_g16_d(\d{8})_v(\d+)-(\d+)-(\d+)\.nc$")

N_ROWS = 86400
N_GROUPS = 4
CHUNK_ROWS = 2048
N_CHUNKS = (N_ROWS + CHUNK_ROWS - 1) // CHUNK_ROWS          # 43
CHUNK_BYTES = CHUNK_ROWS * N_GROUPS * 2                      # 16384
# HDF5 datatype messages: class 0 fixed-point v1, little-endian, unsigned,
# size 2, offset 0, precision 16 / class 1 float64 LE / class 3 string size 1.
U16_TYPE = bytes.fromhex("100000000200000000001000")
F64_TYPE = bytes.fromhex("11203f000800000000004000340b0034ff030000")
STR1_TYPE = bytes.fromhex("1300000001000000")
FILL = 65535
LONG_NAME = "solar array current in DN for 4 channel groups (1-4, 5-8, 9-12, 13-16)"
LABEL_RE = re.compile(r"^EPS_SA_CHAN_0?1_0?4_RETRN_I$")
LICENSE_ATTR = "Unclassified data."
TIME_FILL = -999.0
EPOCH = dt.datetime(2000, 1, 1, 12, 0, 0)

# Day policy (identical in verify_sgps_sac.py).
MAX_FILL_FRACTION = 0.5
MIN_DISTINCT_VALID = 10


class RecipeError(ValueError):
    """Semantic validation failure."""


# ------------------------------------------------------------- selection
def selected_dates() -> list[dt.date]:
    out = []
    day = FIRST_DAY
    while day <= LAST_DAY:
        out.append(day)
        day += dt.timedelta(days=STEP_DAYS)
    return out


def month_keys() -> list[str]:
    return sorted({d.strftime("%Y%m") for d in selected_dates()})


def listed_names(listing_dir: Path) -> dict[str, list[str]]:
    """date (YYYY-MM-DD) -> listed G16 SGPS filenames, from the monthly listings."""
    by_date: dict[str, list[str]] = {}
    for key in month_keys():
        path = listing_dir / f"{key}.html"
        if not path.is_file():
            raise RecipeError(f"missing listing {path}")
        text = path.read_text(encoding="utf-8", errors="replace")
        if "Index of" not in text:
            raise RecipeError(f"{path} is not an Apache directory listing")
        for name in sorted(set(re.findall(r'href="(ops_seis-l1b-sgps_g16_d\d{8}_v[0-9-]+\.nc)"', text))):
            m = NAME_RE.match(name)
            if not m:
                continue
            stamp = m.group(1)
            if stamp[:6] != key:
                raise RecipeError(f"{name} listed under month {key}")
            by_date.setdefault(f"{stamp[:4]}-{stamp[4:6]}-{stamp[6:]}", []).append(name)
    return by_date


def version_key(name: str) -> tuple[int, int, int]:
    m = NAME_RE.match(name)
    assert m
    return int(m.group(2)), int(m.group(3)), int(m.group(4))


def cmd_select(args: argparse.Namespace) -> None:
    by_date = listed_names(Path(args.listings))
    lines = ["date\tfilename"]
    missing = []
    for day in selected_dates():
        iso = day.isoformat()
        names = by_date.get(iso, [])
        if not names:
            missing.append(iso)      # no substitution: the day is simply not collected
            continue
        lines.append(f"{iso}\t{max(names, key=version_key)}")
    Path(args.output).write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"select: {len(selected_dates())} rule dates, {len(lines) - 1} listed, missing={missing}")


def cmd_write_inventory(args: argparse.Namespace) -> None:
    sel = [line.split("\t") for line in Path(args.selected).read_text(encoding="utf-8").splitlines()[1:]]
    sizes = {}
    for line in Path(args.heads).read_text(encoding="utf-8").splitlines():
        name, size = line.split("\t")[:2]
        sizes[name] = int(size)
    pinned = {}
    old = Path(args.inventory)
    if old.is_file():
        for row in read_inventory(old):
            pinned[row["filename"]] = (row["size"], row["sha256"])
    lines = ["date\tfilename\tsize_bytes\tsha256"]
    for date, name in sel:
        size = sizes[name]
        sha = "-"
        if name in pinned:
            if pinned[name][0] != size:
                raise RecipeError(f"{name}: upstream size {size} != pinned {pinned[name][0]}")
            sha = pinned[name][1] or "-"
        lines.append(f"{date}\t{name}\t{size}\t{sha}")
    old.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"write-inventory: {len(lines) - 1} rows, total {sum(sizes[n] for _d, n in sel)} bytes")


def cmd_check_listings(args: argparse.Namespace) -> None:
    by_date = listed_names(Path(args.listings))
    rows = read_inventory(Path(args.inventory))
    for row in rows:
        names = by_date.get(row["date"], [])
        if row["filename"] not in names:
            raise RecipeError(f"{row['filename']} is no longer listed upstream (listed: {names}); "
                              "re-run discover.sh and re-pin files.tsv")
        newer = [n for n in names if version_key(n) > version_key(row["filename"])]
        if newer:
            print(f"warning: {row['date']} also lists newer versions {newer}; keeping pinned {row['filename']}")
    print(f"check-listings: all {len(rows)} pinned files are listed upstream")


# ------------------------------------------------------------- inventory
def read_inventory(path: Path) -> list[dict]:
    lines = path.read_text(encoding="utf-8").splitlines()
    if not lines or lines[0].split("\t") != ["date", "filename", "size_bytes", "sha256"]:
        raise RecipeError(f"unexpected inventory header in {path}")
    rule = {d.isoformat() for d in selected_dates()}
    rows = []
    for line in lines[1:]:
        date, name, size, sha = line.split("\t")
        m = NAME_RE.match(name)
        if not m or m.group(1) != date.replace("-", ""):
            raise RecipeError(f"inventory filename {name} does not match date {date}")
        if date not in rule:
            raise RecipeError(f"inventory date {date} is not on the weekly selection rule")
        if sha != "-" and (len(sha) != 64 or any(c not in "0123456789abcdef" for c in sha)):
            raise RecipeError(f"bad sha256 field for {name}")
        rows.append({"date": date, "filename": name, "size": int(size), "sha256": "" if sha == "-" else sha})
    dates = [row["date"] for row in rows]
    if dates != sorted(set(dates)):
        raise RecipeError("inventory dates are not unique and sorted")
    return rows


def file_url(name: str) -> str:
    stamp = NAME_RE.match(name).group(1)
    return f"{BASE_URL}/{stamp[0:4]}/{stamp[4:6]}/{name}"


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def check_file_bytes(path: Path, row: dict) -> None:
    size = path.stat().st_size
    if size != row["size"]:
        raise RecipeError(f"{row['filename']}: size {size} != pinned {row['size']}")
    if row["sha256"] and sha256_of(path) != row["sha256"]:
        raise RecipeError(f"{row['filename']}: SHA-256 mismatch against pinned value")


# ---------------------------------------------------------------- decode
def unshuffle(data: bytes, element: int) -> bytes:
    """Inverse of the HDF5 byte-shuffle filter (all bytes 0, then all bytes 1, ...)."""
    if len(data) % element:
        raise RecipeError("shuffled buffer is not a whole number of elements")
    count = len(data) // element
    out = bytearray(len(data))
    for lane in range(element):
        out[lane::element] = data[lane * count:(lane + 1) * count]
    return bytes(out)


def check_pipeline(info: dict, element: int, what: str) -> None:
    filters = [(fid, values) for fid, _flags, values in info["filters"]]
    if len(filters) != 2 or filters[0] != (2, (element,)) or filters[1][0] != 1 or len(filters[1][1]) != 1:
        raise RecipeError(f"{what}: unexpected filter pipeline {info['filters']}")
    if info["layout_class"] != 2:
        raise RecipeError(f"{what}: layout class {info['layout_class']} is not chunked")


def read_chunked(f: H5File, info: dict, rows: int, row_elems: int, chunk_rows: int,
                 element: int, what: str) -> bytes:
    """Inflate + un-shuffle a rank-2 (rows, row_elems) chunked variable chunked only along rows."""
    if tuple(info["chunk_dims"]) != (chunk_rows, row_elems, element):
        raise RecipeError(f"{what}: chunk dims {info['chunk_dims']}")
    n_chunks = (rows + chunk_rows - 1) // chunk_rows
    entries, _final = f.chunk_index(info["chunk_btree"], 3)
    offsets = sorted(tuple(e[2]) for e in entries)
    if offsets != [(k * chunk_rows, 0, 0) for k in range(n_chunks)]:
        raise RecipeError(f"{what}: chunk offsets do not tile the variable ({len(entries)} chunks)")
    chunk_bytes = chunk_rows * row_elems * element
    out = bytearray()
    for stored, mask, offs, addr in sorted(entries, key=lambda e: tuple(e[2])):
        if mask != 0:
            raise RecipeError(f"{what}: chunk filter mask {mask}")
        if addr + stored > len(f.raw):
            raise RecipeError(f"{what}: chunk exceeds file")
        inflater = zlib.decompressobj()
        plain = inflater.decompress(f.raw[addr:addr + stored])
        if not inflater.eof or inflater.unused_data or len(plain) != chunk_bytes:
            raise RecipeError(f"{what}: chunk at row {offs[0]} inflated to {len(plain)} bytes "
                              f"(want {chunk_bytes}) or did not end cleanly")
        out += unshuffle(plain, element)
    return bytes(out[:rows * row_elems * element])


def check_globals(attrs: dict, filename: str, date: str) -> None:
    expected = {
        "dataset_name": filename,
        "platform_ID": "G16",
        "orbital_slot": "GOES-East",
        "license": LICENSE_ATTR,
        "time_coverage_start": f"{date}T00:00:00.000Z",
    }
    for key, value in expected.items():
        if attrs.get(key) != value:
            raise RecipeError(f"global attribute {key}={attrs.get(key)!r} != {value!r}")
    if not str(attrs.get("title", "")).startswith("SEISS SGPS L1b"):
        raise RecipeError(f"global title {attrs.get('title')!r}")
    if not str(attrs.get("institution", "")).startswith("DOC/NOAA/NESDIS"):
        raise RecipeError(f"global institution {attrs.get('institution')!r}")


def check_product_time(f: H5File, addr: int, date: str) -> dict:
    info = f.dataset(addr)
    if len(info["shape"]) != 2 or info["shape"][1] != 2 or not 1 <= info["shape"][0] <= 1440:
        raise RecipeError(f"product_time shape {info['shape']}")
    if info["datatype"] != F64_TYPE:
        raise RecipeError("product_time is not little-endian float64")
    check_pipeline(info, 8, "product_time")
    rows = info["shape"][0]
    raw = read_chunked(f, info, rows, 2, info["chunk_dims"][0], 8, "product_time")
    values = struct.unpack(f"<{2 * rows}d", raw)
    starts = [values[2 * i] for i in range(rows) if values[2 * i] != TIME_FILL]
    if not starts:
        raise RecipeError("product_time is all fill")
    day0 = (dt.datetime.fromisoformat(date) - EPOCH).total_seconds()
    if any(b <= a for a, b in zip(starts, starts[1:])):
        raise RecipeError("product_time start times are not strictly increasing")
    if starts[0] < day0 or starts[-1] >= day0 + N_ROWS:
        raise RecipeError(f"product_time {starts[0] - day0:.0f}..{starts[-1] - day0:.0f} s is outside the UTC day")
    return {"product_minutes": len(starts)}


def check_label(f: H5File, addr: int) -> str:
    info = f.dataset(addr)
    if info["shape"] != (N_GROUPS, 25) or info["datatype"] != STR1_TYPE:
        raise RecipeError(f"label variable shape/datatype {info['shape']} {info['datatype'].hex()}")
    check_pipeline(info, 1, "solar_array_current_channel_index_label")
    raw = read_chunked(f, info, N_GROUPS, 25, N_GROUPS, 1, "solar_array_current_channel_index_label")
    label = raw[:25].split(b"\x00", 1)[0].decode("ascii")
    if not LABEL_RE.match(label):
        raise RecipeError(f"group-1 label {label!r} is not the solar-array channel 1-4 return current")
    return label


def decode_day(raw: bytes, filename: str, date: str, index: str = "name") -> tuple[bytes, dict]:
    """Return the 86,400 little-endian uint16 codes of column 0 and per-file metadata."""
    f = H5File(raw)
    if f.superblock_version not in (0, 2):
        raise RecipeError(f"superblock version {f.superblock_version}")
    links = f.links(f.root_addr, index)
    check_globals(f.attributes(f.root_addr), filename, date)
    for name in ("solar_array_current", "solar_array_current_channel_index_label", "product_time"):
        if name not in links:
            raise RecipeError(f"missing variable {name}")
    addr = links["solar_array_current"]
    attrs = f.attributes(addr)
    if (attrs.get("units"), attrs.get("long_name"), attrs.get("_FillValue"), attrs.get("valid_range")) != (
            "count", LONG_NAME, [FILL], [0, FILL - 1]):
        raise RecipeError(f"solar_array_current attributes {attrs}")
    info = f.dataset(addr)
    if info["shape"] != (N_ROWS, N_GROUPS) or info["datatype"] != U16_TYPE:
        raise RecipeError(f"solar_array_current shape/datatype {info['shape']} {info['datatype'].hex()}")
    check_pipeline(info, 2, "solar_array_current")
    table = read_chunked(f, info, N_ROWS, N_GROUPS, CHUNK_ROWS, 2, "solar_array_current")
    column = b"".join(table[8 * r:8 * r + 2] for r in range(N_ROWS))
    meta = check_product_time(f, links["product_time"], date)
    meta["group1_label"] = check_label(f, links["solar_array_current_channel_index_label"])
    meta["superblock_version"] = f.superblock_version
    meta["checked_metadata_blocks"] = f.checked_blocks
    return column, meta


def profile(payload: bytes) -> dict:
    if len(payload) != 2 * N_ROWS:
        raise RecipeError("payload length is not 86400 uint16 values")
    values = struct.unpack(f"<{N_ROWS}H", payload)
    valid = [v for v in values if v != FILL]
    return {
        "fill_count": N_ROWS - len(valid),
        "fill_fraction": round((N_ROWS - len(valid)) / N_ROWS, 6),
        "distinct_valid": len(set(valid)),
        "off_lattice_count": sum(1 for v in valid if v % 16),
        "min": min(valid) if valid else None,
        "max": max(valid) if valid else None,
    }


def day_is_kept(prof: dict) -> tuple[bool, str]:
    if prof["fill_fraction"] > MAX_FILL_FRACTION:
        return False, f"fill fraction {prof['fill_fraction']} > {MAX_FILL_FRACTION}"
    if prof["distinct_valid"] < MIN_DISTINCT_VALID:
        return False, f"only {prof['distinct_valid']} distinct valid values"
    return True, ""


# -------------------------------------------------------------- commands
def cmd_plan(args: argparse.Namespace) -> None:
    rows = read_inventory(Path(args.inventory))
    daily = Path(args.downloads) / "daily"
    daily.mkdir(parents=True, exist_ok=True)
    pending = []
    for row in rows:
        final = daily / row["filename"]
        part = daily / (row["filename"] + ".part")
        if final.exists():
            if final.stat().st_size == row["size"]:
                continue
            print(f"removing wrong-size file {final.name}")
            final.unlink()
        if part.exists():
            size = part.stat().st_size
            if size == row["size"]:
                if row["sha256"] and sha256_of(part) != row["sha256"]:
                    print(f"removing {part.name}: SHA-256 mismatch")
                    part.unlink()
                else:
                    part.rename(final)
                    continue
            elif size > row["size"]:
                print(f"removing oversized {part.name}")
                part.unlink()
        pending.append(row)
    with open(args.config, "w", encoding="utf-8") as fh:
        for row in pending:
            fh.write(f'url = "{file_url(row["filename"])}"\n')
            fh.write(f'output = "{daily / (row["filename"] + ".part")}"\n')
    print(f"plan: {len(rows) - len(pending)} complete, {len(pending)} pending")


def cmd_check_downloads(args: argparse.Namespace) -> None:
    downloads = Path(args.downloads)
    rows = read_inventory(Path(args.inventory))
    sha_lines = ["filename\tsize_bytes\tsha256"]
    for number, row in enumerate(rows, 1):
        path = downloads / "daily" / row["filename"]
        if not path.is_file():
            raise RecipeError(f"missing download {row['filename']}")
        check_file_bytes(path, row)
        raw = path.read_bytes()
        try:
            payload, _meta = decode_day(raw, row["filename"], row["date"])
            profile(payload)
        except (H5Error, struct.error, KeyError, IndexError, UnicodeDecodeError) as exc:
            raise RecipeError(f"{row['filename']}: {exc}") from exc
        sha_lines.append(f"{row['filename']}\t{len(raw)}\t{hashlib.sha256(raw).hexdigest()}")
        if number % 25 == 0:
            print(f"checked {number}/{len(rows)}")
    (downloads / "observed_sha256.tsv").write_text("\n".join(sha_lines) + "\n", encoding="utf-8")
    print(f"check-downloads: {len(rows)} files decode to valid solar_array_current days")


def cmd_build(args: argparse.Namespace) -> None:
    data_root = Path(args.data_root)
    downloads = data_root / "downloads" / DATASET_ID
    rows = read_inventory(Path(args.inventory))
    sample_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_dir = data_root / "index" / DATASET_ID
    filtered = data_root / "filtered" / DATASET_ID
    for directory in (sample_dir, index_dir, filtered):
        directory.mkdir(parents=True, exist_ok=True)
    for stale in sample_dir.glob("*.u16"):
        stale.unlink()
    index_rows = []
    excluded = []
    days = []
    for number, row in enumerate(rows, 1):
        path = downloads / "daily" / row["filename"]
        check_file_bytes(path, row)
        payload, meta = decode_day(path.read_bytes(), row["filename"], row["date"])
        prof = profile(payload)
        keep, reason = day_is_kept(prof)
        days.append({"date": row["date"], "kept": keep, "reason": reason, "meta": meta, "profile": prof})
        if not keep:
            excluded.append({"date": row["date"], "reason": reason})
            print(f"exclude {row['date']}: {reason}")
            continue
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{row['date'].replace('-', '')}.u16"
        (data_root / rel).write_bytes(payload)
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": rel,
            "numeric_kind": "uint",
            "bit_width": 16,
            "endianness": "little",
            "element_size_bytes": 2,
            "sample_size_bytes": len(payload),
            "value_count": N_ROWS,
            "date": row["date"],
            "source_file": row["filename"],
            "source_variable": "solar_array_current[:,0]",
            "fill_count": prof["fill_count"],
            "distinct_valid": prof["distinct_valid"],
            "off_lattice_count": prof["off_lattice_count"],
            "min": prof["min"],
            "max": prof["max"],
        })
        if number % 25 == 0:
            print(f"built {number}/{len(rows)}")
    with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as fh:
        for item in index_rows:
            fh.write(json.dumps(item, sort_keys=True) + "\n")
    stats = {
        "dataset_id": DATASET_ID,
        "rule_dates": len(selected_dates()),
        "inventory_days": len(rows),
        "kept_days": len(index_rows),
        "excluded_days": excluded,
        "max_fill_fraction": MAX_FILL_FRACTION,
        "min_distinct_valid": MIN_DISTINCT_VALID,
        "series": {
            SERIES_ID: {
                "sample_count": len(index_rows),
                "total_size_bytes": sum(item["sample_size_bytes"] for item in index_rows),
                "fill_values": sum(item["fill_count"] for item in index_rows),
                "off_lattice_values": sum(item["off_lattice_count"] for item in index_rows),
                "max_day_fill_fraction": max((item["fill_count"] / N_ROWS for item in index_rows), default=0),
                "min_day_distinct_valid": min((item["distinct_valid"] for item in index_rows), default=0),
                "min": min((item["min"] for item in index_rows), default=None),
                "max": max((item["max"] for item in index_rows), default=None),
            }
        },
        "days": days,
    }
    (filtered / "ingest_stats.json").write_text(json.dumps(stats, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    info = stats["series"][SERIES_ID]
    print(f"series {SERIES_ID}: samples={info['sample_count']} bytes={info['total_size_bytes']} "
          f"fill={info['fill_values']} off_lattice={info['off_lattice_values']} "
          f"max_day_fill={info['max_day_fill_fraction']:.4f} min_distinct={info['min_day_distinct_valid']} "
          f"range={info['min']}..{info['max']}")
    print(f"build: kept {len(index_rows)}/{len(rows)} days, excluded {len(excluded)}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("select")
    p.add_argument("--listings", required=True)
    p.add_argument("--output", required=True)
    p = sub.add_parser("write-inventory")
    p.add_argument("--selected", required=True)
    p.add_argument("--heads", required=True)
    p.add_argument("--inventory", required=True)
    p = sub.add_parser("check-listings")
    p.add_argument("--listings", required=True)
    p.add_argument("--inventory", required=True)
    p = sub.add_parser("plan")
    p.add_argument("--inventory", required=True)
    p.add_argument("--downloads", required=True)
    p.add_argument("--config", required=True)
    p = sub.add_parser("check-downloads")
    p.add_argument("--inventory", required=True)
    p.add_argument("--downloads", required=True)
    p = sub.add_parser("build")
    p.add_argument("--inventory", required=True)
    p.add_argument("--data-root", required=True)
    p = sub.add_parser("months")
    args = parser.parse_args()
    if args.command == "months":
        print("\n".join(month_keys()))
        return
    commands = {"select": cmd_select, "write-inventory": cmd_write_inventory, "check-listings": cmd_check_listings,
                "plan": cmd_plan, "check-downloads": cmd_check_downloads, "build": cmd_build}
    try:
        commands[args.command](args)
    except (RecipeError, H5Error) as exc:
        raise SystemExit(f"FATAL: {exc}")


if __name__ == "__main__":
    main()
