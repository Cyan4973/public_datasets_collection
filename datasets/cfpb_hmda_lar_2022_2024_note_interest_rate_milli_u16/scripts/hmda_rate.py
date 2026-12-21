#!/usr/bin/env python3
"""HMDA 2022 + 2024 snapshot public LAR: per-loan note interest rate as uint16 milli-percent.

Subcommands:
  validate  check one downloaded zip (single zip64 Deflate member with the
            pinned name, uncompressed size and CRC-32; pinned 99-column header)
            by streaming the whole member once through zipfile
  build     emit one little-endian uint16 sample per (year, state) for the 50
            states + DC + PR, values in source row order
  verify    independently re-derive every sample: own local-header parse,
            raw zlib.decompressobj(-15) inflate with its own CRC-32 and size
            check, byte-split line parser (csv only for quoted lines), and
            decimal.Decimal value parse; then check index, stats and manifest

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
from decimal import Decimal
from pathlib import Path

DATASET_ID = "cfpb_hmda_lar_2022_2024_note_interest_rate_milli_u16"
SERIES_ID = "hmda_note_interest_rate_milli_u16"
# Pinned from the central directories (tail range reads, 2026-12-21).
YEARS = {
    "2022": {
        "zip_name": "2022_public_lar_csv.zip",
        "zip_bytes": 877_742_261,
        "member": "2022_public_lar_csv.csv",
        "member_bytes": 6_058_473_013,
        "member_crc": 1_375_731_785,
    },
    "2024": {
        "zip_name": "2024_public_lar_csv.zip",
        "zip_bytes": 664_242_987,
        "member": "2024_public_lar_csv.csv",
        "member_bytes": 4_625_405_352,
        "member_crc": 2_535_746_951,
    },
}
# Identical 99-column header in 2022, 2023 and 2024 (same Reg C public LAR schema).
HEADER_SHA256 = "dbef604276f5b4e28b72634d143f23f6b3b5a7ed9284671ac79cbba8bd126063"
HEADER_COLUMNS = 99
RATE_FIELD = "interest_rate"
STATE_FIELD = "state_code"
YEAR_FIELD = "activity_year"
ACTION_FIELD = "action_taken"
# The emitted scope: 50 states + DC + PR. Other valid codes (GU, VI, AS, MP) are
# counted and excluded; NA/blank state rows are counted and excluded.
STATES = sorted(
    "AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT "
    "NE NV NH NJ NM NY NC ND OH OK OR PA PR RI SC SD TN TX UT VT VA WA WV WI WY".split()
)
assert len(STATES) == 52
STATE_SET = frozenset(STATES)
MISSING_TOKENS = ("", "NA", "Exempt")
MIN_VALUES_PER_SAMPLE = 1_000
STATE_RE = re.compile(r"^[A-Z]{2}$")
RATE_RE = re.compile(r"^([0-9]+)(?:\.([0-9]+))?$")
NEG_RE = re.compile(r"^-[0-9]+(?:\.[0-9]+)?$")
U16_MAX = 65_535
CHUNK = 8 << 20


def log(message: str) -> None:
    print(message, flush=True)


def check_header(line: str) -> list[str]:
    line = line.rstrip("\r\n")
    if hashlib.sha256(line.encode("ascii")).hexdigest() != HEADER_SHA256:
        raise SystemExit(f"CSV header does not match pinned header sha256: {line[:200]!r}")
    columns = line.split(",")
    if len(columns) != HEADER_COLUMNS:
        raise SystemExit(f"header has {len(columns)} columns, expected {HEADER_COLUMNS}")
    for name in (RATE_FIELD, STATE_FIELD, YEAR_FIELD, ACTION_FIELD):
        if columns.count(name) != 1:
            raise SystemExit(f"header column {name!r} missing or duplicated")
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
        "rate_missing": {t if t else "<blank>": 0 for t in MISSING_TOKENS},
        "rate_negative": 0,
        "rate_malformed": 0,
        "rate_sub_milli_dropped": 0,
        "rate_trailing_zero_beyond_3_kept": 0,
        "rate_over_u16_dropped": 0,
        "rate_ok_state_missing": 0,
        "rate_ok_state_excluded": {},
        "kept": 0,
        "kept_by_action_taken": {},
        "fraction_digits_kept": {},
    }


def enforce_thresholds(year: str, c: dict) -> None:
    kept = c["kept"]
    bad = c["rate_negative"] + c["rate_malformed"]
    if bad > max(100, kept // 1000):
        raise SystemExit(f"{year}: {bad} negative/malformed rate tokens (> 0.1% of {kept} kept)")
    if c["rate_over_u16_dropped"] > max(100, kept // 10000):
        raise SystemExit(f"{year}: {c['rate_over_u16_dropped']} rates above 65.535% (> 0.01% of {kept})")
    if c["rate_sub_milli_dropped"] > kept // 100:
        raise SystemExit(f"{year}: {c['rate_sub_milli_dropped']} sub-milli rates (> 1% of {kept})")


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
    check_header(first.decode("ascii"))
    if newlines < 1_000_000:
        raise SystemExit(f"only {newlines} lines; not a national LAR")
    log(
        f"member_ok year={args.year} name={spec['member']} bytes={total} crc={info.CRC} "
        f"lines={newlines} header_sha256={HEADER_SHA256}"
    )


# ------------------------------------------------------------------- build


def build_year(year: str, archive: Path, buckets: dict, c: dict) -> None:
    spec = YEARS[year]
    zf, info = open_member(archive, spec)
    with zf.open(info) as raw:
        text = io.TextIOWrapper(raw, encoding="latin-1", newline="")
        reader = csv.reader(text)
        header = next(reader)
        check_header(",".join(header))
        rate_i = header.index(RATE_FIELD)
        state_i = header.index(STATE_FIELD)
        year_i = header.index(YEAR_FIELD)
        action_i = header.index(ACTION_FIELD)
        log(f"year={year} columns: {RATE_FIELD}={rate_i} {STATE_FIELD}={state_i} {YEAR_FIELD}={year_i}")
        missing = c["rate_missing"]
        excluded = c["rate_ok_state_excluded"]
        by_action = c["kept_by_action_taken"]
        by_fd = c["fraction_digits_kept"]
        rows = 0
        for row in reader:
            rows += 1
            if len(row) != HEADER_COLUMNS:
                raise SystemExit(f"{year} row {rows}: {len(row)} columns")
            if row[year_i] != year:
                raise SystemExit(f"{year} row {rows}: activity_year {row[year_i]!r}")
            token = row[rate_i]
            if token in MISSING_TOKENS:
                missing[token if token else "<blank>"] += 1
                continue
            m = RATE_RE.match(token)
            if m is None:
                if NEG_RE.match(token):
                    c["rate_negative"] += 1
                else:
                    c["rate_malformed"] += 1
                continue
            whole, frac = m.group(1), m.group(2) or ""
            if len(frac) > 3:
                if frac[3:].strip("0"):
                    c["rate_sub_milli_dropped"] += 1
                    continue
                c["rate_trailing_zero_beyond_3_kept"] += 1
                frac = frac[:3]
            value = int(whole) * 1000 + int(frac.ljust(3, "0"))
            if value > U16_MAX:
                c["rate_over_u16_dropped"] += 1
                continue
            state = row[state_i]
            if state not in STATE_SET:
                if state in ("NA", ""):
                    c["rate_ok_state_missing"] += 1
                elif STATE_RE.match(state):
                    excluded[state] = excluded.get(state, 0) + 1
                else:
                    raise SystemExit(f"{year} row {rows}: unexpected state_code {state!r}")
                continue
            key = (year, state)
            bucket = buckets.get(key)
            if bucket is None:
                bucket = buckets[key] = array("H")
            bucket.append(value)
            c["kept"] += 1
            act = row[action_i]
            by_action[act] = by_action.get(act, 0) + 1
            fd = str(len(m.group(2) or ""))
            by_fd[fd] = by_fd.get(fd, 0) + 1
            if rows % 2_000_000 == 0:
                log(f"year={year} rows={rows} kept={c['kept']}")
        c["rows"] = rows
    log(f"year={year} done " + json.dumps(c, sort_keys=True))
    enforce_thresholds(year, c)


def cmd_build(args: argparse.Namespace) -> None:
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
    if sys.byteorder != "little":
        for bucket in buckets.values():
            bucket.byteswap()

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
            payload = values.tobytes()
            if sys.byteorder != "little":
                values.byteswap()
            lo, hi = min(values), max(values)
            if lo == hi:
                raise SystemExit(f"constant sample {year}/{state}")
            path = out_dir / f"{year}_{state}.u16le.bin"
            path.write_bytes(payload)
            zeros = values.count(0)
            index_rows.append(
                {
                    "dataset_id": DATASET_ID,
                    "series_id": SERIES_ID,
                    "sample_path": str(path.relative_to(data_root)),
                    "numeric_kind": "uint",
                    "bit_width": 16,
                    "endianness": "little",
                    "element_size_bytes": 2,
                    "sample_size_bytes": len(payload),
                    "value_count": len(values),
                    "source_field": RATE_FIELD,
                    "unit": "0.001 percentage point (milli-percent)",
                    "activity_year": int(year),
                    "state_code": state,
                    "min": lo,
                    "max": hi,
                    "zero_fraction": round(zeros / len(values), 6),
                    "distinct_values": len(set(values)),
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
        }
        for y in YEARS
    }
    stats = {
        "counts": counts,
        "per_year": per_year,
        "samples_total": len(index_rows),
        "values_total": sum(r["value_count"] for r in index_rows),
        "bytes_total": sum(r["sample_size_bytes"] for r in index_rows),
    }
    stats_path.write_text(json.dumps(stats, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    sizes = sorted(r["value_count"] for r in index_rows)
    log(json.dumps(per_year, sort_keys=True))
    log(
        f"samples_total={len(index_rows)} values_total={stats['values_total']} bytes_total={stats['bytes_total']} "
        f"values_per_sample_min={sizes[0]} median={sizes[len(sizes) // 2]} max={sizes[-1]}"
    )


# ------------------------------------------------------------------ verify


def iter_member_lines(archive: Path, spec: dict):
    """Own local-header parse + raw inflate; checks CRC-32 and size independently of zipfile."""
    with archive.open("rb") as fh:
        lh = fh.read(30)
        sig, _ver, flags, method, _t, _d, _crc, _cs, _us, nlen, xlen = struct.unpack("<IHHHHHIIIHH", lh)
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
        raise SystemExit(f"{archive.name}: inflated size/crc {total}/{crc} != pinned {spec['member_bytes']}/{spec['member_crc']}")
    log(f"verify_inflate_ok member={spec['member']} bytes={total} crc={crc}")


def verify_parse_rate(token: str):
    """Return int milli value, or a reason string. Independent of build's arithmetic."""
    if token in MISSING_TOKENS:
        return "missing"
    if not RATE_RE.match(token):
        return "bad"
    milli = Decimal(token) * 1000
    if milli != milli.to_integral_value():
        return "sub_milli"
    value = int(milli)
    if value > U16_MAX:
        return "over"
    return value


def cmd_verify(args: argparse.Namespace) -> None:
    downloads = Path(args.downloads)
    data_root = Path(args.data_root)
    index_path = Path(args.index)
    stats = json.loads(Path(args.stats).read_text(encoding="utf-8"))
    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    expect: dict[tuple[str, str], array] = {}
    for year, spec in YEARS.items():
        lines = iter_member_lines(downloads / spec["zip_name"], spec)
        header = next(lines).decode("ascii").rstrip("\r").split(",")
        check_header(",".join(header))
        rate_i = header.index(RATE_FIELD)
        state_i = header.index(STATE_FIELD)
        year_i = header.index(YEAR_FIELD)
        need = max(rate_i, state_i, year_i) + 1
        rows = quoted = 0
        tallies = {"missing": 0, "bad": 0, "sub_milli": 0, "over": 0, "state_missing": 0, "state_excluded": 0}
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
            result = verify_parse_rate(parts[rate_i])
            if isinstance(result, str):
                tallies[result] += 1
                continue
            state = parts[state_i]
            if state not in STATE_SET:
                if state in ("NA", ""):
                    tallies["state_missing"] += 1
                elif STATE_RE.match(state):
                    tallies["state_excluded"] += 1
                else:
                    raise SystemExit(f"verify {year} row {rows}: bad state {state!r}")
                continue
            bucket = expect.get((year, state))
            if bucket is None:
                bucket = expect[(year, state)] = array("H")
            bucket.append(result)
        c = stats["counts"][year]
        cross = {
            "rows": (rows, c["rows"]),
            "missing": (tallies["missing"], sum(c["rate_missing"].values())),
            "bad": (tallies["bad"], c["rate_negative"] + c["rate_malformed"]),
            "sub_milli": (tallies["sub_milli"], c["rate_sub_milli_dropped"]),
            "over": (tallies["over"], c["rate_over_u16_dropped"]),
            "state_missing": (tallies["state_missing"], c["rate_ok_state_missing"]),
            "state_excluded": (tallies["state_excluded"], sum(c["rate_ok_state_excluded"].values())),
        }
        for k, (mine, theirs) in cross.items():
            if mine != theirs:
                raise SystemExit(f"verify {year}: {k} count {mine} != build stats {theirs}")
        log(f"verify_year={year} rows={rows} quoted_rows={quoted} " + json.dumps(tallies, sort_keys=True))

    index_rows = [json.loads(l) for l in index_path.read_text(encoding="utf-8").splitlines() if l.strip()]
    by_key = {(str(r["activity_year"]), r["state_code"]): r for r in index_rows}
    expected_keys = {(y, s) for y in YEARS for s in STATES}
    if set(by_key) != expected_keys or len(index_rows) != len(expected_keys):
        raise SystemExit(f"sample set mismatch: missing={sorted(expected_keys - set(by_key))} extra={sorted(set(by_key) - expected_keys)}")
    if set(expect) != expected_keys:
        raise SystemExit(f"re-derived key set mismatch: {sorted(set(expect) ^ expected_keys)}")
    for key in sorted(expected_keys):
        row = by_key[key]
        values = expect[key]
        if len(values) < MIN_VALUES_PER_SAMPLE:
            raise SystemExit(f"{key}: only {len(values)} values")
        ref = array("H", values)
        if sys.byteorder != "little":
            ref.byteswap()
        ref_bytes = ref.tobytes()
        payload = (data_root / row["sample_path"]).read_bytes()
        if row["dataset_id"] != DATASET_ID or row["series_id"] != SERIES_ID:
            raise SystemExit(f"{key}: wrong dataset/series id")
        if row["numeric_kind"] != "uint" or row["bit_width"] != 16 or row["endianness"] != "little" or row["element_size_bytes"] != 2:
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
        if distinct < 50 or row["distinct_values"] != distinct:
            raise SystemExit(f"{key}: degenerate or mismatched distinct count ({distinct})")
        zeros = values.count(0)
        if zeros / len(values) > 0.5:
            raise SystemExit(f"{key}: zero-dominated ({zeros}/{len(values)})")
        if abs(row["zero_fraction"] - round(zeros / len(values), 6)) > 1e-9:
            raise SystemExit(f"{key}: zero_fraction mismatch")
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
    zf = sorted(r["zero_fraction"] for r in index_rows)
    log(f"zero_fraction min={zf[0]} median={zf[len(zf) // 2]} max={zf[-1]}")
    log(f"verify_ok samples={len(index_rows)} values={size // 2} bytes={size}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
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
