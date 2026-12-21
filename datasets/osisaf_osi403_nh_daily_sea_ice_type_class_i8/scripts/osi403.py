#!/usr/bin/env python3
"""OSI SAF OSI-403 daily sea ice type analysis, NH 10 km polar-stereographic grid.

Subcommands:
  select           choose the 1st/15th-of-month NH files from local THREDDS catalogs
  pin              join the selection with per-file DAS responses into file_list.tsv
  plan             write a curl config for DAS/DAP responses that are missing or invalid
  check-downloads  semantically validate every DAS + DAP pair, record sha256s
  build            emit one raw int8 1120x760 ice_type grid per file
  verify           independently re-parse and re-check every sample
  selftest         run the synthetic DAS/DAP parse and rejection tests

The source variable is fetched through OPeNDAP DAP2 as a binary subset
``<file>.nc.dods?ice_type.ice_type`` (DDS text, ``Data:\\n``, XDR big-endian
uint32 element count sent twice, then the raw Byte array; 851,200 is a multiple
of 4 so there is no XDR padding).  The DAS text response of every file is also
downloaded and its product / variable / projection attributes are checked.

Pure standard library.
"""
from __future__ import annotations

import argparse
import calendar
import hashlib
import json
import os
import re
import struct
import sys
import tomllib
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

DATASET_ID = "osisaf_osi403_nh_daily_sea_ice_type_class_i8"
SERIES_ID = "ice_type_nh_i8"
URL_PREFIX = "osisaf/met.no/ice/type"
DAP_BASE = "https://thredds.met.no/thredds/dodsC/" + URL_PREFIX
DAP_QUERY = "ice_type.ice_type"
NY, NX = 1120, 760
VALUE_COUNT = NY * NX
DODS_SIZE = 851_392  # header length is constant: every rel_path has the same length
FILL_BYTE = 0xFF  # int8 -1, the variable's _FillValue
CLASS_CODES = (1, 2, 3, 4)
ALLOWED_BYTES = bytes(CLASS_CODES) + bytes([FILL_BYTE])
MAX_SINGLE_VALUE_FRACTION = 0.80
MIN_OPEN_WATER = 1000
MIN_ICE = 1000
FIRST_MONTH = (2005, 3)
LAST_MONTH = (2026, 11)
NAME_RE = re.compile(r"ice_type_nh_polstere-100_multi_(\d{8})1200\.nc")
URLPATH_RE = re.compile(r'urlPath="([^"]+)"')
FILE_LIST_HEADER = ["date", "slot", "rel_path", "product_id", "product_version",
                    "catalog_modified", "catalog_size_mbytes"]
# (product_id, product_version) pairs seen over 2005-03..2026-11 (see README); anything else is fatal
ALLOWED_PRODUCTS = {("OSI-403", "3.1"), ("OSI-403", "4.0"), ("OSI-403", "5.1"),
                    ("OSI-403-d", "5.0"), ("OSI-403-d", "5.1"), ("OSI-403-d", "6.0")}
FLAG_MEANINGS = "open_water first_year_ice multi_year_ice ambiguous"
LICENSE_PREFIX = "All intellectual property rights of the Ocean and Sea Ice SAF products belong to EUMETSAT."


def fail(message: str) -> None:
    raise SystemExit(f"FATAL: {message}")


class SourceError(Exception):
    pass


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def iso_date(date: str) -> str:
    return f"{date[:4]}-{date[4:6]}-{date[6:8]}"


def months():
    year, month = FIRST_MONTH
    while (year, month) <= LAST_MONTH:
        yield year, month
        month += 1
        if month == 13:
            year, month = year + 1, 1


def expected_row_count() -> int:
    return 2 * sum(1 for _ in months())


# ----------------------------------------------------------------- file list
def load_file_list(path: Path) -> list[dict]:
    lines = path.read_text().splitlines()
    if not lines or lines[0].split("\t") != FILE_LIST_HEADER:
        fail(f"{path}: unexpected header")
    rows = []
    for line in lines[1:]:
        date, slot, rel_path, product_id, version, modified, size_mb = line.split("\t")
        name = Path(rel_path).name
        match = NAME_RE.fullmatch(name)
        if not match or match.group(1) != date or rel_path != f"{date[:4]}/{date[4:6]}/{name}":
            fail(f"{path}: inconsistent row {line!r}")
        if (product_id, version) not in ALLOWED_PRODUCTS:
            fail(f"{path}: unexpected product {product_id} v{version} in {line!r}")
        day = int(date[6:8])
        if (slot == "a" and not 1 <= day <= 14) or (slot == "b" and day < 15) or slot not in "ab":
            fail(f"{path}: slot/day mismatch in {line!r}")
        rows.append({"date": date, "slot": slot, "rel_path": rel_path, "name": name,
                     "product_id": product_id, "product_version": version})
    if len(rows) != expected_row_count():
        fail(f"{path}: {len(rows)} rows, expected {expected_row_count()}")
    if len({r["date"] for r in rows}) != len(rows):
        fail(f"{path}: duplicate dates")
    if [r["date"] for r in rows] != sorted(r["date"] for r in rows):
        fail(f"{path}: rows not sorted by date")
    return rows


def das_path(downloads: Path, row: dict) -> Path:
    return downloads / "das" / f"{row['date']}.das"


def dods_path(downloads: Path, row: dict) -> Path:
    return downloads / "dods" / f"{row['date']}.dods"


def sample_rel(row: dict) -> str:
    return f"samples/{DATASET_ID}/{SERIES_ID}/ice_type_nh_{row['date']}.bin"


# ------------------------------------------------------------------- select
def cmd_select(args: argparse.Namespace) -> None:
    out = []
    others = 0
    for year, month in months():
        text = (Path(args.catalogs) / f"{year}{month:02d}.xml").read_text()
        days = {}
        for block in re.findall(r"<dataset [^>]*urlPath=\"[^\"]+\"[^>]*>.*?</dataset>", text, flags=re.S):
            url_path = URLPATH_RE.search(block).group(1)
            name = url_path.rsplit("/", 1)[-1]
            match = NAME_RE.fullmatch(name)
            if not match:
                if "_nh_" in name:
                    print(f"note: other NH name {url_path}")
                others += 1
                continue
            date = match.group(1)
            if url_path != f"{URL_PREFIX}/{year}/{month:02d}/{name}" or date[:6] != f"{year}{month:02d}":
                fail(f"unexpected urlPath {url_path}")
            modified = re.search(r'<date type="modified">([^<]+)</date>', block)
            size = re.search(r'<dataSize units="Mbytes">([^<]+)</dataSize>', block)
            days[int(date[6:8])] = (modified.group(1) if modified else "", size.group(1) if size else "")
        last = calendar.monthrange(year, month)[1]
        for slot, lo, hi in (("a", 1, 14), ("b", 15, last)):
            chosen = [d for d in range(lo, hi + 1) if d in days]
            if not chosen:
                fail(f"no NH file in {year}-{month:02d} days {lo}..{hi}")
            day = chosen[0]
            if day != lo:
                print(f"note: {year}-{month:02d} slot {slot} uses day {day} (day {lo} absent)")
            date = f"{year}{month:02d}{day:02d}"
            modified, size = days[day]
            out.append(f"{date}\t{slot}\t{year}/{month:02d}/ice_type_nh_polstere-100_multi_{date}1200.nc\t{modified}\t{size}")
    Path(args.out).write_text("\n".join(out) + "\n")
    print(f"selected={len(out)} non_matching_entries={others}")


def cmd_pin(args: argparse.Namespace) -> None:
    out = ["\t".join(FILE_LIST_HEADER)]
    versions: dict[str, int] = {}
    for line in Path(args.selection).read_text().splitlines():
        if not line:
            continue
        date, slot, rel_path, modified, size = line.split("\t")
        text = (Path(args.das) / f"{date}.das").read_text()
        try:
            product_id, version = check_das(text, date)
        except SourceError as error:
            fail(f"{rel_path}: {error}")
        versions[f"{product_id} v{version}"] = versions.get(f"{product_id} v{version}", 0) + 1
        out.append("\t".join([date, slot, rel_path, product_id, version, modified, size]))
    Path(args.out).write_text("\n".join(out) + "\n")
    print(f"pinned={len(out) - 1} versions={versions}")


# ---------------------------------------------------------------------- DAS
def das_tokens(text: str):
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c.isspace():
            i += 1
        elif c in "{};,":
            yield c
            i += 1
        elif c == '"':
            j = i + 1
            buf = []
            while True:
                if j >= n:
                    raise SourceError("unterminated DAS string")
                if text[j] == "\\" and j + 1 < n:
                    buf.append(text[j + 1])
                    j += 2
                elif text[j] == '"':
                    break
                else:
                    buf.append(text[j])
                    j += 1
            yield ("str", "".join(buf))
            i = j + 1
        else:
            j = i
            while j < n and not text[j].isspace() and text[j] not in '{};,"':
                j += 1
            yield ("word", text[i:j])
            i = j


def parse_das(text: str) -> dict:
    tokens = list(das_tokens(text))
    pos = 0

    def take():
        nonlocal pos
        if pos >= len(tokens):
            raise SourceError("truncated DAS")
        tok = tokens[pos]
        pos += 1
        return tok

    def container() -> dict:
        out: dict = {}
        while True:
            tok = take()
            if tok == "}":
                return out
            if not isinstance(tok, tuple) or tok[0] != "word":
                raise SourceError(f"unexpected DAS token {tok!r}")
            nxt = take()
            if nxt == "{":
                out[tok[1]] = container()
                continue
            if not isinstance(nxt, tuple) or nxt[0] != "word":
                raise SourceError(f"bad attribute name after {tok[1]!r}")
            values = []
            while True:
                val = take()
                if not isinstance(val, tuple):
                    raise SourceError(f"bad value for {nxt[1]!r}")
                values.append(val[1])
                sep = take()
                if sep == ";":
                    break
                if sep != ",":
                    raise SourceError(f"bad separator for {nxt[1]!r}")
            out[nxt[1]] = (tok[1], values)

    if take() != ("word", "Attributes") or take() != "{":
        raise SourceError("DAS does not start with 'Attributes {'")
    root = container()
    if pos != len(tokens):
        raise SourceError("trailing DAS content")
    return root


def das_string(block: dict, key: str) -> str:
    entry = block.get(key)
    if entry is None or entry[0] != "String" or len(entry[1]) != 1:
        raise SourceError(f"missing String attribute {key}")
    return entry[1][0]


def check_das(text: str, date: str) -> tuple[str, str]:
    das = parse_das(text)
    try:
        glob, var, grid = das["NC_GLOBAL"], das["ice_type"], das["Polar_Stereographic_Grid"]
    except KeyError as error:
        raise SourceError(f"DAS lacks block {error}") from None
    product_id = das_string(glob, "product_id")
    version = das_string(glob, "product_version")
    if (product_id, version) not in ALLOWED_PRODUCTS:
        raise SourceError(f"unexpected product_id/version {product_id!r} {version!r}")
    expect_str = [
        (glob, "title", "Daily Sea Ice Type Analysis from OSI SAF EUMETSAT"),
        (glob, "area", "Northern Hemisphere"),
        (glob, "start_date", f"{iso_date(date)} 00:00:00"),
        (var, "_Unsigned", "false"),
        (var, "standard_name", "sea_ice_classification"),
        (var, "flag_meanings", FLAG_MEANINGS),
        (grid, "grid_mapping_name", "polar_stereographic"),
    ]
    for block, key, want in expect_str:
        got = das_string(block, key)
        if got != want:
            raise SourceError(f"attribute {key}={got!r}, expected {want!r}")
    if var.get("_FillValue") != ("Int16", ["-1"]):
        raise SourceError(f"ice_type _FillValue {var.get('_FillValue')!r}")
    if var.get("flag_values") != ("Byte", ["1", "2", "3", "4"]):
        raise SourceError(f"ice_type flag_values {var.get('flag_values')!r}")
    for key, want in (("straight_vertical_longitude_from_pole", -45.0), ("latitude_of_projection_origin", 90.0),
                      ("standard_parallel", 70.0), ("semi_major_axis", 6378273.0)):
        entry = grid.get(key)
        if entry is None or len(entry[1]) != 1 or float(entry[1][0]) != want:
            raise SourceError(f"projection {key}={entry!r}")
    if product_id == "OSI-403-d" and not das_string(glob, "license").startswith(LICENSE_PREFIX):
        raise SourceError("OSI-403-d file without the OSI SAF license attribute")
    return product_id, version


# ---------------------------------------------------------------------- DAP
def expected_dds(rel_path: str) -> str:
    return ("Dataset {\n    Structure {\n        Byte ice_type[time = 1][yc = %d][xc = %d];\n"
            "    } ice_type;\n} %s/%s;\n\nData:\n") % (NY, NX, URL_PREFIX, rel_path)


def parse_dods_build(raw: bytes, rel_path: str) -> bytes:
    """Build path: forward scan for the DDS terminator, normalized-text DDS compare."""
    marker = raw.find(b"\nData:\n")
    if marker < 0:
        raise SourceError("no 'Data:' marker in DAP response")
    header_end = marker + len(b"\nData:\n")
    dds = raw[:header_end].decode("ascii", errors="strict")
    if " ".join(dds.split()) != " ".join(expected_dds(rel_path).split()):
        raise SourceError(f"unexpected DDS: {dds!r}")
    body = raw[header_end:]
    if len(body) != 8 + VALUE_COUNT:
        raise SourceError(f"DAP body is {len(body)} bytes, expected {8 + VALUE_COUNT}")
    n1, n2 = struct.unpack(">II", body[:8])
    if n1 != VALUE_COUNT or n2 != VALUE_COUNT:
        raise SourceError(f"DAP element counts {n1}/{n2} != {VALUE_COUNT}")
    return body[8:]


DDS_ARRAY_RE = re.compile(rb"\b(Byte|Int8|UInt8|Int16|UInt16|Int32|UInt32|Float32|Float64|String|Url)\s+(\w+)\s*((?:\[[^\]]*\])+)\s*;")
DIM_RE = re.compile(rb"\[\s*(\w+)\s*=\s*(\d+)\s*\]")


def parse_dods_verify(raw: bytes, rel_path: str) -> bytes:
    """Verify path: slice from the end, regex-parse the DDS declarations."""
    if len(raw) < VALUE_COUNT + 8:
        raise SourceError("DAP response too short")
    payload = raw[-VALUE_COUNT:]
    counts = raw[-VALUE_COUNT - 8:-VALUE_COUNT]
    head = raw[:-VALUE_COUNT - 8]
    if not head.endswith(b"\nData:\n") or head.count(b"Data:") != 1:
        raise SourceError("DDS does not end with a single 'Data:' line")
    decls = DDS_ARRAY_RE.findall(head)
    if len(decls) != 1:
        raise SourceError(f"expected exactly one array declaration, found {len(decls)}")
    dtype, name, dims = decls[0]
    if dtype != b"Byte" or name != b"ice_type":
        raise SourceError(f"unexpected declaration {dtype!r} {name!r}")
    if DIM_RE.findall(dims) != [(b"time", b"1"), (b"yc", str(NY).encode()), (b"xc", str(NX).encode())]:
        raise SourceError(f"unexpected dims {dims!r}")
    if not re.search(rb"\}\s*" + re.escape(f"{URL_PREFIX}/{rel_path}".encode()) + rb"\s*;\s*\n\s*Data:\n$", head):
        raise SourceError("DDS dataset name does not match the file")
    if int.from_bytes(counts[:4], "big") != VALUE_COUNT or counts[4:] != counts[:4]:
        raise SourceError("XDR element counts mismatch")
    return payload


# ------------------------------------------------------------------ profile
def grid_profile_build(payload: bytes) -> dict:
    hist = [0] * 256
    for value in payload:
        hist[value] += 1
    return profile_from_counts({b: hist[b] for b in range(256) if hist[b]}, len(payload))


def grid_profile_verify(payload: bytes) -> dict:
    stray = payload.translate(None, ALLOWED_BYTES)
    if stray:
        raise SourceError(f"value {stray[0] - 256 if stray[0] > 127 else stray[0]} outside {{1,2,3,4,-1}}")
    counts = {b: payload.count(bytes([b])) for b in ALLOWED_BYTES}
    return profile_from_counts({b: c for b, c in counts.items() if c}, len(payload))


def profile_from_counts(counts: dict, total: int) -> dict:
    if total != VALUE_COUNT:
        raise SourceError(f"grid has {total} values, expected {VALUE_COUNT}")
    bad = sorted(set(counts) - set(ALLOWED_BYTES))
    if bad:
        raise SourceError(f"value {bad[0] - 256 if bad[0] > 127 else bad[0]} outside {{1,2,3,4,-1}}")
    fill = counts.get(FILL_BYTE, 0)
    if fill == 0:
        raise SourceError("grid has no fill (land/outside) cells")
    top = max(counts.values())
    if top >= MAX_SINGLE_VALUE_FRACTION * total:
        raise SourceError(f"one value covers {top / total:.1%} of the grid")
    if counts.get(1, 0) < MIN_OPEN_WATER:
        raise SourceError(f"only {counts.get(1, 0)} open-water cells")
    ice = sum(counts.get(c, 0) for c in (2, 3, 4))
    if ice < MIN_ICE:
        raise SourceError(f"only {ice} ice cells")
    signed = [b - 256 if b > 127 else b for b in counts]
    return {
        "min": min(signed),
        "max": max(signed),
        "fill_count": fill,
        "class_counts": {str(c): counts.get(c, 0) for c in CLASS_CODES},
    }


def index_row(row: dict, payload: bytes, profile: dict, dods_sha: str, das_sha: str) -> dict:
    return {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_path": sample_rel(row),
        "numeric_kind": "int",
        "bit_width": 8,
        "endianness": "little",
        "element_size_bytes": 1,
        "sample_size_bytes": len(payload),
        "value_count": len(payload),
        "shape": [NY, NX],
        "axes": ["y", "x"],
        "date": iso_date(row["date"]),
        "slot": row["slot"],
        "source_file": row["rel_path"],
        "product_id": row["product_id"],
        "product_version": row["product_version"],
        "dap_response_sha256": dods_sha,
        "das_response_sha256": das_sha,
        "sample_sha256": sha256_hex(payload),
        "fill_value": -1,
        **profile,
    }


# --------------------------------------------------------------- download
def validate_pair(downloads: Path, row: dict, verify_path: bool = False) -> tuple[bytes, bytes, bytes]:
    das_raw = das_path(downloads, row).read_bytes()
    dods_raw = dods_path(downloads, row).read_bytes()
    if len(dods_raw) != DODS_SIZE:
        raise SourceError(f"DAP response is {len(dods_raw)} bytes, expected {DODS_SIZE}")
    product_id, version = check_das(das_raw.decode("utf-8"), row["date"])
    if (product_id, version) != (row["product_id"], row["product_version"]):
        raise SourceError(f"DAS says {product_id} v{version}, pinned {row['product_id']} v{row['product_version']}")
    if verify_path:
        payload = parse_dods_verify(dods_raw, row["rel_path"])
    else:
        payload = parse_dods_build(dods_raw, row["rel_path"])
    return das_raw, dods_raw, payload


def cmd_plan(args: argparse.Namespace) -> None:
    rows = load_file_list(Path(args.file_list))
    downloads = Path(args.downloads)
    (downloads / "das").mkdir(parents=True, exist_ok=True)
    (downloads / "dods").mkdir(parents=True, exist_ok=True)
    lines = []
    for row in rows:
        das_p, dods_p = das_path(downloads, row), dods_path(downloads, row)
        if das_p.exists() and dods_p.exists():
            try:
                _, _, payload = validate_pair(downloads, row)
                grid_profile_build(payload)
                continue
            except (SourceError, UnicodeDecodeError, ValueError) as error:
                print(f"discard {row['date']}: {error}")
        for path in (das_p, dods_p):
            if path.exists():
                path.unlink()
        url = f"{DAP_BASE}/{row['rel_path']}"
        lines.append(f'url = "{url}.das"\noutput = "{das_p}"\n')
        lines.append(f'url = "{url}.dods?{DAP_QUERY}"\noutput = "{dods_p}"\n')
    Path(args.config).write_text("".join(lines))
    print(f"pending_files={len(lines) // 2} of {len(rows)}")


def cmd_check_downloads(args: argparse.Namespace) -> None:
    rows = load_file_list(Path(args.file_list))
    downloads = Path(args.downloads)
    lines = []
    total = 0
    for i, row in enumerate(rows):
        try:
            das_raw, dods_raw, payload = validate_pair(downloads, row)
            grid_profile_build(payload)
        except (SourceError, UnicodeDecodeError, ValueError, OSError) as error:
            fail(f"{row['date']}: semantic check failed: {error}")
        lines.append(f"{row['date']}\t{len(das_raw)}\t{sha256_hex(das_raw)}\t{len(dods_raw)}\t{sha256_hex(dods_raw)}")
        total += len(das_raw) + len(dods_raw)
        if (i + 1) % 100 == 0:
            print(f"checked {i + 1}/{len(rows)}")
    (downloads / "sha256.tsv").write_text("\n".join(lines) + "\n")
    print(f"check-downloads ok files={len(rows)} bytes={total}")


def load_sha_table(downloads: Path) -> dict[str, tuple[int, str, int, str]]:
    path = downloads / "sha256.tsv"
    if not path.exists():
        fail(f"{path} missing; run download.sh first")
    out = {}
    for line in path.read_text().splitlines():
        date, das_size, das_sha, dods_size, dods_sha = line.split("\t")
        out[date] = (int(das_size), das_sha, int(dods_size), dods_sha)
    return out


def checked_pair(downloads: Path, row: dict, shas: dict, verify_path: bool) -> tuple[bytes, str, str]:
    try:
        das_raw, dods_raw, payload = validate_pair(downloads, row, verify_path)
    except (SourceError, UnicodeDecodeError, ValueError, OSError) as error:
        fail(f"{row['date']}: {error}")
    das_sha, dods_sha = sha256_hex(das_raw), sha256_hex(dods_raw)
    if shas.get(row["date"]) != (len(das_raw), das_sha, len(dods_raw), dods_sha):
        fail(f"{row['date']}: size/sha256 differs from the download-time record")
    return payload, dods_sha, das_sha


def manifest_series(manifest: Path) -> dict:
    data = tomllib.loads(manifest.read_text())
    series = [s for s in data["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or len(data["series"]) != 1:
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
        payload, dods_sha, das_sha = checked_pair(downloads, row, shas, verify_path=False)
        try:
            profile = grid_profile_build(payload)
        except SourceError as error:
            fail(f"{row['date']}: {error}")
        tmp = data_root / (sample_rel(row) + ".tmp")
        tmp.write_bytes(payload)  # DAP Byte with _Unsigned=false == int8 two's complement, unchanged
        os.replace(tmp, data_root / sample_rel(row))
        out_rows.append(index_row(row, payload, profile, dods_sha, das_sha))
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
    if on_disk != sorted(Path(sample_rel(r)).name for r in rows):
        fail("sample directory does not hold exactly the expected sample files")
    seen = set()
    series_counts = {b: 0 for b in ALLOWED_BYTES}
    with_multiyear = 0
    versions: dict[str, int] = {}
    total = 0
    for i, (row, entry) in enumerate(zip(rows, index_rows)):
        expected_payload, dods_sha, das_sha = checked_pair(downloads, row, shas, verify_path=True)
        payload = (data_root / sample_rel(row)).read_bytes()
        if payload != expected_payload:
            fail(f"{sample_rel(row)}: bytes differ from the independent re-parse")
        signed = struct.unpack(f"<{len(payload)}b", payload)
        if min(signed) < -1 or max(signed) > 4 or 0 in signed:
            fail(f"{sample_rel(row)}: int8 values outside {{-1,1,2,3,4}}")
        try:
            profile = grid_profile_verify(payload)
        except SourceError as error:
            fail(f"{sample_rel(row)}: {error}")
        if profile["min"] != min(signed) or profile["max"] != max(signed):
            fail(f"{sample_rel(row)}: min/max mismatch")
        expected_entry = index_row(row, payload, profile, dods_sha, das_sha)
        if entry != expected_entry:
            diff = {k: (entry.get(k), expected_entry.get(k)) for k in set(entry) | set(expected_entry)
                    if entry.get(k) != expected_entry.get(k)}
            fail(f"index row {i} mismatch: {diff}")
        if expected_entry["sample_sha256"] in seen:
            fail(f"{sample_rel(row)}: duplicate of an earlier sample")
        seen.add(expected_entry["sample_sha256"])
        for b in ALLOWED_BYTES:
            series_counts[b] += payload.count(bytes([b]))
        if profile["class_counts"]["3"] > 0:
            with_multiyear += 1
        key = f"{row['product_id']} v{row['product_version']}"
        versions[key] = versions.get(key, 0) + 1
        total += len(payload)
        if (i + 1) % 100 == 0:
            print(f"verified {i + 1}/{len(rows)}")
    if any(c == 0 for c in series_counts.values()):
        fail(f"series lacks a code: {series_counts}")
    if with_multiyear < len(rows) // 2:
        fail(f"only {with_multiyear} grids contain multi-year ice")
    series = manifest_series(Path(args.manifest))
    if series["sample_count"] != len(rows) or series["total_size_bytes"] != total:
        fail(f"manifest totals {series['sample_count']}/{series['total_size_bytes']} != realized {len(rows)}/{total}")
    if series["bit_width"] != 8 or series["numeric_kind"] != "int" or series["role"] != "primary":
        fail("manifest series typing mismatch")
    shares = {("-1" if b == FILL_BYTE else str(b)): round(c / total, 4) for b, c in series_counts.items()}
    print(f"versions={versions} grids_with_multiyear={with_multiyear} value_shares={shares}")
    print(f"verify ok samples={len(rows)} total_size_bytes={total}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("select"); p.add_argument("--catalogs", required=True); p.add_argument("--out", required=True)
    p = sub.add_parser("pin")
    p.add_argument("--selection", required=True); p.add_argument("--das", required=True); p.add_argument("--out", required=True)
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
