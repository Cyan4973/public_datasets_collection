#!/usr/bin/env python3
"""HMDA 2018 + 2019 snapshot public LAR: per-record loan_amount as uint32 US dollars.

Subcommands:
  validate  check one downloaded zip (single zip64 Deflate member with the
            pinned name, uncompressed size and CRC-32; pinned 99-column header)
            by streaming the whole member once through zipfile
  build     emit one little-endian uint32 sample per (year, state) for the 50
            states + DC + PR, values in published row order
  verify    independently re-derive every sample: own local-header parse,
            raw zlib.decompressobj(-15) inflate with its own CRC-32 and size
            check, byte-split line parser (csv only for quoted lines), and
            divmod-based lattice check; then check index, stats and manifest

Policy (identical in build and verify):
  * loan_amount tokens '', 'NA', 'Exempt' are missing: skipped and tallied
    (none are expected; Reg C partial exemptions do not cover loan amount).
  * every other token must match ^[0-9]+$, and the value must satisfy
    value % 10000 == 5000 and 0 < value < 2**32. Any violation aborts the
    run; nothing is ever clamped, rounded or dropped silently.
  * exactly four pinned source rows carry corrupt, int32-overflow-like
    loan_amount tokens (CORRUPT_ROWS: 2018 row 3925528 = 2147483647 = INT32_MAX;
    2019 rows 3252066/5854170/6513806 = negative values). They are excluded
    by (year, data-row number, exact token) and tallied; the run aborts if a
    pinned row does not carry exactly its pinned token. Any other violation
    still aborts.
  * rows with state_code 'NA' or blank are excluded and counted; rows with
    other two-letter codes outside the 50 states + DC + PR (GU, VI, AS, MP)
    are excluded and counted per code.

Pure standard library.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import re
import struct
import sys
import tomllib
import zipfile
import zlib
from array import array
from collections import Counter
from pathlib import Path

DATASET_ID = "cfpb_hmda_lar_2018_2019_loan_amount_usd_u32"
SERIES_ID = "hmda_loan_amount_usd_u32"
# Pinned from the central directories and first-MiB header probes (2026-12-23).
YEARS = {
    "2018": {
        "zip_name": "2018_public_lar_csv.zip",
        "zip_bytes": 823_719_647,
        "member": "2018_public_lar_csv.csv",
        "member_bytes": 5_856_369_323,
        "member_crc": 2_944_868_335,
        # 2018 names column 22 loan_to_value_ratio; 2019+ renamed it combined_loan_to_value_ratio.
        "header_sha256": "a2d1719d910a173ab36e314ed1cc035559bc8638e597c9c715ad3af2f3497a5a",
    },
    "2019": {
        "zip_name": "2019_public_lar_csv.zip",
        "zip_bytes": 980_129_414,
        "member": "2019_public_lar_csv.csv",
        "member_bytes": 6_816_270_981,
        "member_crc": 1_813_827_924,
        "header_sha256": "dbef604276f5b4e28b72634d143f23f6b3b5a7ed9284671ac79cbba8bd126063",
    },
}
HEADER_COLUMNS = 99
AMOUNT_FIELD = "loan_amount"
STATE_FIELD = "state_code"
YEAR_FIELD = "activity_year"
ACTION_FIELD = "action_taken"
STATES = sorted(
    "AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT "
    "NE NV NH NJ NM NY NC ND OH OK OR PA PR RI SC SD TN TX UT VT VA WA WV WI WY".split()
)
assert len(STATES) == 52
STATE_SET = frozenset(STATES)
MISSING_TOKENS = ("", "NA", "Exempt")
# Source corruption found by a full scan on 2026-12-23 (all four are withdrawn
# or incomplete applications, action_taken 4/5): INT32_MAX and three negative
# amounts, i.e. 32-bit signed overflow in the filer's or the publisher's
# pipeline. The true amount is not recoverable (v + 2^32 is off the lattice),
# so these rows are excluded, keyed by (year, 1-based data-row number) and
# the exact published token.
CORRUPT_ROWS = {
    ("2018", 3_925_528): "2147483647",
    ("2019", 3_252_066): "-1396245000",
    ("2019", 5_854_170): "-1292105000",
    ("2019", 6_513_806): "-894895000",
}
MIN_VALUES_PER_SAMPLE = 1_000
STATE_RE = re.compile(r"^[A-Z]{2}$")
INT_RE = re.compile(r"^[0-9]+$")
LATTICE_STEP = 10_000
LATTICE_OFFSET = 5_000
U32_LIMIT = 1 << 32
CHUNK = 8 << 20


def log(message: str) -> None:
    print(message, flush=True)


def check_header(year: str, line: str) -> list[str]:
    line = line.rstrip("\r\n")
    if hashlib.sha256(line.encode("ascii")).hexdigest() != YEARS[year]["header_sha256"]:
        raise SystemExit(f"{year}: CSV header does not match pinned header sha256: {line[:200]!r}")
    columns = line.split(",")
    if len(columns) != HEADER_COLUMNS:
        raise SystemExit(f"{year}: header has {len(columns)} columns, expected {HEADER_COLUMNS}")
    for name in (AMOUNT_FIELD, STATE_FIELD, YEAR_FIELD, ACTION_FIELD):
        if columns.count(name) != 1:
            raise SystemExit(f"{year}: header column {name!r} missing or duplicated")
    return columns


def open_member(archive: Path, spec: dict) -> tuple[zipfile.ZipFile, zipfile.ZipInfo]:
    zf = zipfile.ZipFile(archive)
    infos = zf.infolist()
    if len(infos) != 1 or infos[0].filename != spec["member"]:
        raise SystemExit(f"unexpected zip members: {[i.filename for i in infos]}")
    info = infos[0]
    if (
        info.file_size != spec["member_bytes"]
        or info.CRC != spec["member_crc"]
        or info.compress_type != zipfile.ZIP_DEFLATED
    ):
        raise SystemExit(
            f"member identity mismatch: size={info.file_size} crc={info.CRC} method={info.compress_type}"
        )
    return zf, info


def new_counts() -> dict:
    return {
        "rows": 0,
        "amount_missing": {t if t else "<blank>": 0 for t in MISSING_TOKENS},
        "amount_corrupt_excluded": 0,
        "state_missing_excluded": 0,
        "state_other_excluded": {},
        "kept": 0,
        "kept_by_action_taken": {},
    }


def build_value(year: str, rows: int, token: str) -> int:
    """Parse one non-missing loan_amount token; abort on any policy violation."""
    if not INT_RE.match(token):
        raise SystemExit(f"{year} row {rows}: non-integer loan_amount token {token!r}")
    value = int(token)
    if value % LATTICE_STEP != LATTICE_OFFSET:
        raise SystemExit(f"{year} row {rows}: loan_amount {value} is off the $10,000-midpoint lattice")
    if not 0 < value < U32_LIMIT:
        raise SystemExit(f"{year} row {rows}: loan_amount {value} outside (0, 2^32)")
    return value


# ---------------------------------------------------------------- validate


def cmd_validate(args: argparse.Namespace) -> None:
    spec = YEARS[args.year]
    archive = Path(args.archive)
    if archive.stat().st_size != spec["zip_bytes"]:
        raise SystemExit(f"zip size {archive.stat().st_size} != {spec['zip_bytes']}")
    zf, info = open_member(archive, spec)
    total = newlines = 0
    first = b""
    with zf.open(info) as fh:  # zipfile checks the CRC-32 when the stream is exhausted
        while True:
            block = fh.read(CHUNK)
            if not block:
                break
            if not first:
                first = block[: block.index(b"\n") + 1]
            total += len(block)
            newlines += block.count(b"\n")
    if total != spec["member_bytes"]:
        raise SystemExit(f"decompressed {total} bytes, expected {spec['member_bytes']}")
    check_header(args.year, first.decode("ascii"))
    if newlines < 1_000_000:
        raise SystemExit(f"only {newlines} lines; not a national LAR")
    log(
        f"member_ok year={args.year} name={spec['member']} bytes={total} crc={info.CRC} "
        f"lines={newlines} header_sha256={spec['header_sha256']}"
    )


# ------------------------------------------------------------------- build


def build_year(year: str, archive: Path, buckets: dict, c: dict) -> None:
    spec = YEARS[year]
    zf, info = open_member(archive, spec)
    with zf.open(info) as raw:
        text = io.TextIOWrapper(raw, encoding="latin-1", newline="")
        reader = csv.reader(text)
        header = next(reader)
        check_header(year, ",".join(header))
        amount_i = header.index(AMOUNT_FIELD)
        state_i = header.index(STATE_FIELD)
        year_i = header.index(YEAR_FIELD)
        action_i = header.index(ACTION_FIELD)
        log(
            f"year={year} columns: {AMOUNT_FIELD}={amount_i} {STATE_FIELD}={state_i} "
            f"{YEAR_FIELD}={year_i} {ACTION_FIELD}={action_i}"
        )
        missing = c["amount_missing"]
        other = c["state_other_excluded"]
        by_action = c["kept_by_action_taken"]
        rows = 0
        for row in reader:
            rows += 1
            if len(row) != HEADER_COLUMNS:
                raise SystemExit(f"{year} row {rows}: {len(row)} columns")
            if row[year_i] != year:
                raise SystemExit(f"{year} row {rows}: activity_year {row[year_i]!r}")
            token = row[amount_i]
            pinned = CORRUPT_ROWS.get((year, rows))
            if pinned is not None:
                if token != pinned:
                    raise SystemExit(f"{year} row {rows}: pinned corrupt token {pinned!r} not found (got {token!r})")
                c["amount_corrupt_excluded"] += 1
                log(f"NOTE year={year} row={rows}: pinned corrupt loan_amount {token} excluded (state={row[state_i]!r} action_taken={row[action_i]!r})")
                continue
            if token in MISSING_TOKENS:
                missing[token if token else "<blank>"] += 1
                continue
            value = build_value(year, rows, token)
            state = row[state_i]
            if state not in STATE_SET:
                if state in ("NA", ""):
                    c["state_missing_excluded"] += 1
                elif STATE_RE.match(state):
                    other[state] = other.get(state, 0) + 1
                else:
                    raise SystemExit(f"{year} row {rows}: unexpected state_code {state!r}")
                continue
            key = (year, state)
            bucket = buckets.get(key)
            if bucket is None:
                bucket = buckets[key] = array("I")
            bucket.append(value)
            c["kept"] += 1
            act = row[action_i]
            by_action[act] = by_action.get(act, 0) + 1
            if rows % 2_000_000 == 0:
                log(f"year={year} rows={rows} kept={c['kept']}")
        c["rows"] = rows
    n_pinned = sum(1 for (y, _r) in CORRUPT_ROWS if y == year)
    if c["amount_corrupt_excluded"] != n_pinned:
        raise SystemExit(f"{year}: excluded {c['amount_corrupt_excluded']} pinned corrupt rows, expected {n_pinned}")
    log(f"year={year} done " + json.dumps(c, sort_keys=True))
    n_missing = sum(missing.values())
    if n_missing:
        log(f"NOTE year={year}: {n_missing} missing loan_amount tokens skipped: {missing}")
    log(
        f"year={year} state_code NA/blank rows excluded={c['state_missing_excluded']} "
        f"other territories excluded={other}"
    )


def cmd_build(args: argparse.Namespace) -> None:
    if array("I").itemsize != 4:
        raise SystemExit("array('I') is not 4 bytes on this platform")
    downloads = Path(args.downloads)
    data_root = Path(args.data_root)
    samples_dir = Path(args.samples_dir)
    index_path = Path(args.index)
    stats_path = Path(args.stats)
    buckets: dict[tuple[str, str], array] = {}
    counts = {}
    for year, spec in YEARS.items():
        counts[year] = new_counts()
        build_year(year, downloads / spec["zip_name"], buckets, counts[year])
    for year in YEARS:
        for state in STATES:
            n = len(buckets.get((year, state), ()))
            if n < MIN_VALUES_PER_SAMPLE:
                raise SystemExit(f"{year}/{state}: only {n} kept values (< {MIN_VALUES_PER_SAMPLE}); scope not realized")

    out_dir = samples_dir / SERIES_ID
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in samples_dir.glob("*/*.bin"):
        old.unlink()
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    index_rows = []
    for year in YEARS:
        for state in STATES:
            values = buckets[(year, state)]
            lo, hi = min(values), max(values)
            if lo == hi:
                raise SystemExit(f"constant sample {year}/{state}")
            out = array("I", values)
            if sys.byteorder != "little":
                out.byteswap()
            payload = out.tobytes()
            path = out_dir / f"{year}_{state}.u32le.bin"
            path.write_bytes(payload)
            distinct = len(set(values))
            top_value, top_count = Counter(values).most_common(1)[0]
            log(
                f"sample year={year} state={state} values={len(values)} min={lo} max={hi} "
                f"distinct={distinct} mode={top_value} mode_fraction={top_count / len(values):.4f}"
            )
            index_rows.append(
                {
                    "dataset_id": DATASET_ID,
                    "series_id": SERIES_ID,
                    "sample_path": str(path.relative_to(data_root)),
                    "numeric_kind": "uint",
                    "bit_width": 32,
                    "endianness": "little",
                    "element_size_bytes": 4,
                    "sample_size_bytes": len(payload),
                    "value_count": len(values),
                    "source_field": AMOUNT_FIELD,
                    "unit": "US dollars (midpoint of the $10,000 disclosure interval)",
                    "activity_year": int(year),
                    "state_code": state,
                    "min": lo,
                    "max": hi,
                    "distinct_values": distinct,
                    "sha256": hashlib.sha256(payload).hexdigest(),
                }
            )
    with index_path.open("w", encoding="utf-8") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    per_year = {
        y: {
            "samples": sum(1 for r in index_rows if r["activity_year"] == int(y)),
            "values": sum(r["value_count"] for r in index_rows if r["activity_year"] == int(y)),
            "max": max(r["max"] for r in index_rows if r["activity_year"] == int(y)),
        }
        for y in YEARS
    }
    stats = {
        "counts": counts,
        "per_year": per_year,
        "samples_total": len(index_rows),
        "values_total": sum(r["value_count"] for r in index_rows),
        "bytes_total": sum(r["sample_size_bytes"] for r in index_rows),
        "global_max": max(r["max"] for r in index_rows),
    }
    stats_path.write_text(json.dumps(stats, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    sizes = sorted(r["value_count"] for r in index_rows)
    log(json.dumps(per_year, sort_keys=True))
    log(
        f"samples_total={len(index_rows)} values_total={stats['values_total']} bytes_total={stats['bytes_total']} "
        f"global_max={stats['global_max']} values_per_sample_min={sizes[0]} "
        f"median={sizes[len(sizes) // 2]} max={sizes[-1]}"
    )


# ------------------------------------------------------------------ verify


def iter_member_lines(archive: Path, spec: dict):
    """Own local-header parse + raw inflate; checks CRC-32 and size independently of zipfile."""
    with archive.open("rb") as fh:
        lh = fh.read(30)
        sig, _ver, _flags, method, _t, _d, _crc, _cs, _us, nlen, xlen = struct.unpack("<IHHHHHIIIHH", lh)
        if sig != 0x04034B50 or method != 8:
            raise SystemExit(f"{archive.name}: bad local header sig={sig:#x} method={method}")
        name = fh.read(nlen).decode("cp437")
        fh.read(xlen)
        if name != spec["member"]:
            raise SystemExit(f"{archive.name}: first member {name!r} != {spec['member']!r}")
        inflater = zlib.decompressobj(-15)
        crc = 0
        total = 0
        tail = b""
        while not inflater.eof:
            comp = fh.read(CHUNK)
            if not comp:
                raise SystemExit(f"{archive.name}: truncated Deflate stream")
            block = inflater.decompress(comp)
            if not block:
                continue
            crc = zlib.crc32(block, crc)
            total += len(block)
            block = tail + block
            lines = block.split(b"\n")
            tail = lines.pop()
            yield from lines
        block = inflater.flush()
        if block:
            crc = zlib.crc32(block, crc)
            total += len(block)
            tail += block
        if tail:
            lines = tail.split(b"\n")
            yield from (l for l in lines if l)
    if total != spec["member_bytes"] or crc != spec["member_crc"]:
        raise SystemExit(
            f"{archive.name}: inflated size/crc {total}/{crc} != pinned {spec['member_bytes']}/{spec['member_crc']}"
        )
    log(f"verify_inflate_ok member={spec['member']} bytes={total} crc={crc}")


def verify_value(year: str, rows: int, token: str):
    """Return int value, or 'missing'. Abort on violations. Independent arithmetic (divmod, bit length)."""
    if token in MISSING_TOKENS:
        return "missing"
    if not token or not token.isascii() or not token.isdigit():
        raise SystemExit(f"verify {year} row {rows}: non-integer loan_amount token {token!r}")
    value = int(token, 10)
    k, rem = divmod(value, LATTICE_STEP)
    if rem != LATTICE_OFFSET or k < 0:
        raise SystemExit(f"verify {year} row {rows}: loan_amount {value} off lattice")
    if value.bit_length() > 32:
        raise SystemExit(f"verify {year} row {rows}: loan_amount {value} exceeds uint32")
    return value


def cmd_verify(args: argparse.Namespace) -> None:
    downloads = Path(args.downloads)
    data_root = Path(args.data_root)
    index_path = Path(args.index)
    stats = json.loads(Path(args.stats).read_text(encoding="utf-8"))
    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    expect: dict[tuple[str, str], array] = {}  # int64 storage; packed to <u32 by struct
    for year, spec in YEARS.items():
        lines = iter_member_lines(downloads / spec["zip_name"], spec)
        header = next(lines).decode("ascii").rstrip("\r").split(",")
        check_header(year, ",".join(header))
        amount_i = header.index(AMOUNT_FIELD)
        state_i = header.index(STATE_FIELD)
        year_i = header.index(YEAR_FIELD)
        need = max(amount_i, state_i, year_i) + 1
        rows = quoted = 0
        tallies = {"missing": 0, "corrupt": 0, "state_missing": 0, "state_other": 0, "kept": 0}
        for raw in lines:
            if not raw:
                continue
            rows += 1
            raw = raw.rstrip(b"\r")
            if b'"' in raw:
                quoted += 1
                parts = next(csv.reader([raw.decode("latin-1")]))
                if len(parts) != HEADER_COLUMNS:
                    raise SystemExit(f"verify {year} row {rows}: {len(parts)} columns")
            else:
                if raw.count(b",") != HEADER_COLUMNS - 1:
                    raise SystemExit(f"verify {year} row {rows}: {raw.count(b',') + 1} columns")
                parts = raw.decode("latin-1").split(",", need)
            if parts[year_i] != year:
                raise SystemExit(f"verify {year} row {rows}: activity_year {parts[year_i]!r}")
            token = parts[amount_i]
            if (year, rows) in CORRUPT_ROWS:
                if CORRUPT_ROWS[(year, rows)] != token:
                    raise SystemExit(f"verify {year} row {rows}: pinned corrupt token mismatch {token!r}")
                tallies["corrupt"] += 1
                continue
            result = verify_value(year, rows, token)
            if result == "missing":
                tallies["missing"] += 1
                continue
            state = parts[state_i]
            if state not in STATE_SET:
                if state in ("NA", ""):
                    tallies["state_missing"] += 1
                elif STATE_RE.match(state):
                    tallies["state_other"] += 1
                else:
                    raise SystemExit(f"verify {year} row {rows}: bad state {state!r}")
                continue
            bucket = expect.get((year, state))
            if bucket is None:
                bucket = expect[(year, state)] = array("q")
            bucket.append(result)
            tallies["kept"] += 1
        c = stats["counts"][year]
        cross = {
            "rows": (rows, c["rows"]),
            "missing": (tallies["missing"], sum(c["amount_missing"].values())),
            "corrupt": (tallies["corrupt"], c["amount_corrupt_excluded"]),
            "corrupt_pinned": (tallies["corrupt"], sum(1 for (y, _r) in CORRUPT_ROWS if y == year)),
            "state_missing": (tallies["state_missing"], c["state_missing_excluded"]),
            "state_other": (tallies["state_other"], sum(c["state_other_excluded"].values())),
            "kept": (tallies["kept"], c["kept"]),
        }
        for k, (mine, theirs) in cross.items():
            if mine != theirs:
                raise SystemExit(f"verify {year}: {k} count {mine} != build stats {theirs}")
        log(f"verify_year={year} rows={rows} quoted_rows={quoted} " + json.dumps(tallies, sort_keys=True))

    index_rows = [json.loads(l) for l in index_path.read_text(encoding="utf-8").splitlines() if l.strip()]
    by_key = {(str(r["activity_year"]), r["state_code"]): r for r in index_rows}
    expected_keys = {(y, s) for y in YEARS for s in STATES}
    if set(by_key) != expected_keys or len(index_rows) != len(expected_keys):
        raise SystemExit(
            f"sample set mismatch: missing={sorted(expected_keys - set(by_key))} extra={sorted(set(by_key) - expected_keys)}"
        )
    if set(expect) != expected_keys:
        raise SystemExit(f"re-derived key set mismatch: {sorted(set(expect) ^ expected_keys)}")
    for key in sorted(expected_keys):
        row = by_key[key]
        values = expect[key]
        if len(values) < MIN_VALUES_PER_SAMPLE:
            raise SystemExit(f"{key}: only {len(values)} values")
        ref_bytes = struct.pack(f"<{len(values)}I", *values)
        payload = (data_root / row["sample_path"]).read_bytes()
        if row["dataset_id"] != DATASET_ID or row["series_id"] != SERIES_ID:
            raise SystemExit(f"{key}: wrong dataset/series id")
        if (
            row["numeric_kind"] != "uint"
            or row["bit_width"] != 32
            or row["endianness"] != "little"
            or row["element_size_bytes"] != 4
        ):
            raise SystemExit(f"{key}: wrong dtype metadata")
        if payload != ref_bytes:
            raise SystemExit(f"{key}: sample bytes differ from independent re-derivation")
        if row["value_count"] != len(values) or row["sample_size_bytes"] != len(payload):
            raise SystemExit(f"{key}: count/size mismatch")
        if row["sha256"] != hashlib.sha256(payload).hexdigest():
            raise SystemExit(f"{key}: sha256 mismatch")
        lo, hi = min(values), max(values)
        if lo == hi:
            raise SystemExit(f"{key}: constant sample")
        if row["min"] != lo or row["max"] != hi:
            raise SystemExit(f"{key}: index min/max mismatch")
        distinct = len(set(values))
        if distinct < 20 or row["distinct_values"] != distinct:
            raise SystemExit(f"{key}: degenerate or mismatched distinct count ({distinct})")
        top_value, top_count = Counter(values).most_common(1)[0]
        if top_count / len(values) > 0.8:
            raise SystemExit(f"{key}: value {top_value} fills {top_count}/{len(values)} (>80%)")
    sample_files = sorted((data_root / "samples" / DATASET_ID).glob("*/*.bin"))
    if len(sample_files) != len(index_rows):
        raise SystemExit(f"{len(sample_files)} sample files on disk vs {len(index_rows)} index rows")
    series = [s for s in manifest["series"] if s.get("role", "primary") == "primary"]
    if len(series) != 1 or series[0]["id"] != SERIES_ID:
        raise SystemExit("manifest must declare exactly the one primary series")
    size = sum(r["sample_size_bytes"] for r in index_rows)
    if series[0]["sample_count"] != len(index_rows) or series[0]["total_size_bytes"] != size:
        raise SystemExit(
            f"manifest sample_count={series[0]['sample_count']} total_size_bytes={series[0]['total_size_bytes']} "
            f"realized={len(index_rows)}/{size}"
        )
    log(f"verify_ok samples={len(index_rows)} values={size // 4} bytes={size} global_max={max(r['max'] for r in index_rows)}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("validate")
    p.add_argument("--year", required=True, choices=sorted(YEARS))
    p.add_argument("--archive", required=True)
    p.set_defaults(func=cmd_validate)
    p = sub.add_parser("build")
    for name in ("downloads", "samples-dir", "index", "stats", "data-root"):
        p.add_argument(f"--{name}", required=True)
    p.set_defaults(func=cmd_build)
    p = sub.add_parser("verify")
    for name in ("downloads", "index", "stats", "data-root", "manifest"):
        p.add_argument(f"--{name}", required=True)
    p.set_defaults(func=cmd_verify)
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
