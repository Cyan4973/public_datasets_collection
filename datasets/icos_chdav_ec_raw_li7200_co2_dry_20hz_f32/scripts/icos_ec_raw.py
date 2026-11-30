#!/usr/bin/env python3
"""ICOS ETC CH-Dav raw eddy-covariance CO2_DRY extraction (pure stdlib).

Subcommands:
  check-meta  validate one ICOS object metadata JSON against the pinned row
  check-zip   validate one downloaded daily ZIP (magic, member list)
  build       emit one little-endian float32 sample per half-hour member
  verify      independently re-derive every sample and check the index

Missing-value policy (shared by build and verify): a CO2_DRY token that is
empty, `NaN`/`nan`/`NA`, non-finite, or the ICOS sentinel -9999 is dropped;
any other non-numeric token is fatal.  A member whose retained values number
fewer than MIN_VALUES, or are all identical, is skipped and logged.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import io
import json
import math
import re
import struct
import sys
import tomllib
import zipfile
from pathlib import Path

DATASET_ID = "icos_chdav_ec_raw_li7200_co2_dry_20hz_f32"
SERIES_ID = "co2_dry_20hz_f32"
FIELD = "CO2_DRY"
MIN_VALUES = 1000
MISSING_TOKENS = {"", "nan", "na", "-9999", "-9999.0", "-9999.00"}
SENTINEL = -9999.0
MEMBER_RE = re.compile(r"^CH-Dav_EC_(\d{12})_L01_F05\.csv$")
ZIP_RE = re.compile(r"^CH-Dav_EC_(\d{8})_L01_F05\.zip$")
LICENCE_NAME = "ICOS CCBY4 Data Licence"
LICENCE_BASE = "https://creativecommons.org/licenses/by/4.0"
SPEC_URI = "http://meta.icos-cp.eu/resources/cpmeta/etcEddyFluxRawSeriesCsv"
STATION_URI = "http://meta.icos-cp.eu/resources/stations/ES_CH-Dav"


def load_resources(path: Path) -> list[dict]:
    rows = []
    with path.open(newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle, delimiter="\t"):
            row["size_bytes"] = int(row["size_bytes"])
            row["member_count"] = int(row["member_count"])
            rows.append(row)
    if not rows:
        raise SystemExit("empty resources table")
    return rows


def expected_members(zip_name: str, count: int) -> list[str]:
    """Half-hour files are named by their END time: 0030 .. 2330, then 0000 of the next day."""
    match = ZIP_RE.match(zip_name)
    if not match:
        raise SystemExit(f"unexpected zip name {zip_name!r}")
    day = dt.datetime.strptime(match.group(1), "%Y%m%d")
    names = [
        f"CH-Dav_EC_{(day + dt.timedelta(minutes=30 * k)).strftime('%Y%m%d%H%M')}_L01_F05.csv"
        for k in range(1, 49)
    ]
    if not 1 <= count <= 48:
        raise SystemExit(f"bad pinned member count {count}")
    return names[:count]


# ---------------------------------------------------------------- download checks

def cmd_check_meta(args) -> int:
    import base64

    meta = json.loads(Path(args.json).read_text(encoding="utf-8"))
    problems = []
    digest = base64.urlsafe_b64decode(str(meta.get("hash", "")) + "=" * (-len(str(meta.get("hash", ""))) % 4)).hex()
    if digest != args.sha256:
        problems.append(f"hash {digest} != pinned {args.sha256}")
    if int(meta.get("size") or -1) != args.size:
        problems.append(f"size {meta.get('size')} != pinned {args.size}")
    if meta.get("fileName") != args.file_name:
        problems.append(f"fileName {meta.get('fileName')!r} != {args.file_name!r}")
    licence = (meta.get("references") or {}).get("licence") or {}
    if licence.get("name") != LICENCE_NAME or str(licence.get("baseLicence", "")).rstrip("/") != LICENCE_BASE:
        problems.append(f"licence changed: {licence}")
    spec = ((meta.get("specification") or {}).get("self") or {}).get("uri")
    if spec != SPEC_URI:
        problems.append(f"specification {spec!r}")
    station = (((meta.get("specificInfo") or {}).get("acquisition") or {}).get("station") or {}).get("org", {})
    station_uri = (station.get("self") or {}).get("uri") if isinstance(station, dict) else None
    if station_uri is None:
        station_uri = ((((meta.get("specificInfo") or {}).get("acquisition") or {}).get("station") or {}).get("self") or {}).get("uri")
    if station_uri != STATION_URI:
        problems.append(f"station {station_uri!r}")
    if problems:
        raise SystemExit(f"metadata check failed for {args.object_id}: " + "; ".join(problems))
    print(f"meta_ok object={args.object_id} file={args.file_name} size={args.size} licence={LICENCE_NAME}")
    return 0


def cmd_check_zip(args) -> int:
    path = Path(args.zip)
    with path.open("rb") as handle:
        if handle.read(4) != b"PK\x03\x04":
            raise SystemExit(f"{path.name}: not a ZIP (bad local-header magic)")
    with zipfile.ZipFile(path) as archive:
        names = [info.filename for info in archive.infolist()]
        methods = {info.compress_type for info in archive.infolist()}
    want = expected_members(args.file_name, args.members)
    if names != want:
        raise SystemExit(f"{path.name}: member list differs from pinned F05 half-hour list: {names[:3]}..{names[-2:]}")
    if not methods <= {zipfile.ZIP_DEFLATED, zipfile.ZIP_STORED}:
        raise SystemExit(f"{path.name}: unsupported compression {methods}")
    print(f"zip_ok file={args.file_name} members={len(names)}")
    return 0


# ---------------------------------------------------------------- decoding

def parse_ts(token: str) -> dt.datetime:
    whole, _, frac = token.partition(".")
    if len(whole) != 14 or not whole.isdigit() or not frac.isdigit():
        raise ValueError(f"bad TIMESTAMP {token!r}")
    base = dt.datetime.strptime(whole, "%Y%m%d%H%M%S")
    return base + dt.timedelta(microseconds=round(float("0." + frac) * 1_000_000))


def decode_member(text: str, member: str) -> dict:
    """Return CO2_DRY values (Python floats, source order) and diagnostics."""
    match = MEMBER_RE.match(member)
    if not match:
        raise SystemExit(f"unexpected member name {member!r}")
    end = dt.datetime.strptime(match.group(1), "%Y%m%d%H%M")
    start = end - dt.timedelta(minutes=30)
    reader = csv.reader(io.StringIO(text, newline=""))
    header = [name.strip().strip('"') for name in next(reader)]
    if header.count(FIELD) != 1 or header.count("TIMESTAMP") != 1:
        raise SystemExit(f"{member}: header lacks a unique {FIELD}/TIMESTAMP column: {header}")
    k = header.index(FIELD)
    t = header.index("TIMESTAMP")
    width = len(header)
    values: list[float] = []
    rows = dropped = non_increasing = 0
    previous = None
    first = last = None
    for line_no, row in enumerate(reader, 2):
        if not row:
            continue
        if len(row) != width:
            raise SystemExit(f"{member}:{line_no}: {len(row)} fields, header has {width}")
        rows += 1
        stamp = parse_ts(row[t].strip())
        if not (start <= stamp < end):
            raise SystemExit(f"{member}:{line_no}: TIMESTAMP {row[t]} outside [{start}, {end})")
        if previous is not None and stamp <= previous:
            non_increasing += 1
        previous = stamp
        first = first or row[t].strip()
        last = row[t].strip()
        token = row[k].strip()
        if token.lower() in MISSING_TOKENS:
            dropped += 1
            continue
        try:
            value = float(token)
        except ValueError:
            raise SystemExit(f"{member}:{line_no}: non-numeric {FIELD} token {token!r}") from None
        if not math.isfinite(value) or value == SENTINEL:
            dropped += 1
            continue
        values.append(value)
    return {
        "header": header,
        "values": values,
        "rows": rows,
        "dropped": dropped,
        "non_increasing": non_increasing,
        "first_ts": first,
        "last_ts": last,
    }


def pack_f32(values: list[float]) -> bytes:
    return struct.pack(f"<{len(values)}f", *values)


def stored_minmax(payload: bytes) -> tuple[float, float]:
    stored = struct.unpack(f"<{len(payload) // 4}f", payload)
    return min(stored), max(stored)


def skip_reason(values: list[float], payload: bytes) -> str | None:
    if len(values) < MIN_VALUES:
        return f"only {len(values)} retained values (< {MIN_VALUES})"
    if len(set(payload[i : i + 4] for i in range(0, len(payload), 4))) < 2:
        return "constant stored values"
    return None


def iter_members(downloads: Path, resources: list[dict]):
    for res in resources:
        path = downloads / res["file_name"]
        if not path.is_file() or path.stat().st_size != res["size_bytes"]:
            raise SystemExit(f"missing or wrong-sized download {path}")
        want = expected_members(res["file_name"], res["member_count"])
        with zipfile.ZipFile(path) as archive:
            names = [info.filename for info in archive.infolist()]
            if names != want:
                raise SystemExit(f"{path.name}: member list differs from pinned list")
            for name in names:
                raw = archive.read(name)  # zipfile verifies CRC-32
                yield res, name, raw.decode("ascii")


# ---------------------------------------------------------------- build

def cmd_build(args) -> int:
    data_root = Path(args.data_root).resolve()
    resources = load_resources(Path(args.resources))
    downloads = Path(args.downloads)
    out_dir = Path(args.samples_dir) / SERIES_ID
    out_dir.mkdir(parents=True, exist_ok=True)
    for stale in out_dir.glob("*.bin"):
        stale.unlink()
    index_path = Path(args.index)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path = Path(args.stats)
    stats_path.parent.mkdir(parents=True, exist_ok=True)

    rows_out = []
    skipped = []
    headers: dict[str, int] = {}
    totals = {"members": 0, "rows": 0, "dropped": 0, "values": 0, "bytes": 0, "non_increasing": 0}
    aggregate = hashlib.sha256()
    for res, member, text in iter_members(downloads, resources):
        decoded = decode_member(text, member)
        headers[",".join(decoded["header"])] = headers.get(",".join(decoded["header"]), 0) + 1
        totals["members"] += 1
        totals["rows"] += decoded["rows"]
        totals["dropped"] += decoded["dropped"]
        totals["non_increasing"] += decoded["non_increasing"]
        payload = pack_f32(decoded["values"])
        reason = skip_reason(decoded["values"], payload)
        if reason:
            skipped.append({"member": member, "reason": reason, "rows": decoded["rows"], "dropped": decoded["dropped"]})
            print(f"skip member={member} reason={reason}", flush=True)
            continue
        sample = out_dir / (member[: -len(".csv")] + ".bin")
        sample.write_bytes(payload)
        aggregate.update(payload)
        lo, hi = stored_minmax(payload)
        count = len(decoded["values"])
        totals["values"] += count
        totals["bytes"] += len(payload)
        rows_out.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": sample.resolve().relative_to(data_root).as_posix(),
            "numeric_kind": "float",
            "bit_width": 32,
            "float_format": "ieee754",
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": len(payload),
            "value_count": count,
            "source_object_id": res["object_id"],
            "source_pid": f"11676/{res['object_id']}",
            "source_file": res["file_name"],
            "source_member": member,
            "source_field": FIELD,
            "source_rows": decoded["rows"],
            "dropped_missing": decoded["dropped"],
            "first_timestamp": decoded["first_ts"],
            "last_timestamp": decoded["last_ts"],
            "min": lo,
            "max": hi,
            "sha256": hashlib.sha256(payload).hexdigest(),
        })
        if totals["members"] % 48 == 0:
            print(f"progress members={totals['members']} samples={len(rows_out)} values={totals['values']}", flush=True)
    if not rows_out:
        raise SystemExit("no samples emitted")
    with index_path.open("w", encoding="utf-8") as handle:
        for row in rows_out:
            handle.write(json.dumps(row, sort_keys=True) + "\n")
    counts = sorted(row["value_count"] for row in rows_out)
    stats = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "zips": len(resources),
        **totals,
        "samples": len(rows_out),
        "skipped": skipped,
        "median_value_count": counts[len(counts) // 2] if len(counts) % 2 else (counts[len(counts) // 2 - 1] + counts[len(counts) // 2]) / 2,
        "min_value_count": counts[0],
        "max_value_count": counts[-1],
        "global_min": min(row["min"] for row in rows_out),
        "global_max": max(row["max"] for row in rows_out),
        "header_variants": headers,
        "aggregate_sha256": aggregate.hexdigest(),
    }
    stats_path.write_text(json.dumps(stats, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in stats.items() if k != "header_variants"}, sort_keys=True))
    return 0


# ---------------------------------------------------------------- verify

def cmd_verify(args) -> int:
    data_root = Path(args.data_root).resolve()
    resources = load_resources(Path(args.resources))
    index_rows = [json.loads(line) for line in Path(args.index).read_text(encoding="utf-8").splitlines() if line.strip()]
    by_member = {row["source_member"]: row for row in index_rows}
    if len(by_member) != len(index_rows):
        raise SystemExit("duplicate members in index")
    stats = json.loads(Path(args.stats).read_text(encoding="utf-8"))
    out_dir = Path(args.samples_dir) / SERIES_ID
    on_disk = {path.name for path in out_dir.glob("*")}
    expected_files = {Path(row["sample_path"]).name for row in index_rows}
    if on_disk != expected_files:
        raise SystemExit(f"sample directory and index disagree: extra={sorted(on_disk - expected_files)[:5]} missing={sorted(expected_files - on_disk)[:5]}")

    seen = set()
    skipped = []
    total_values = total_bytes = 0
    aggregate = hashlib.sha256()
    for res, member, text in iter_members(Path(args.downloads), resources):
        # Independent decode path: DictReader keyed by column name.
        reader = csv.DictReader(io.StringIO(text, newline=""))
        names = [name.strip().strip('"') for name in (reader.fieldnames or [])]
        if names.count(FIELD) != 1:
            raise SystemExit(f"{member}: {FIELD} not unique in header")
        key = (reader.fieldnames or [])[names.index(FIELD)]
        kept = []
        rows = dropped = 0
        for record in reader:
            rows += 1
            token = (record.get(key) or "").strip()
            if token.lower() in MISSING_TOKENS:
                dropped += 1
                continue
            value = float(token)
            if math.isinf(value) or math.isnan(value) or value == SENTINEL:
                dropped += 1
                continue
            kept.append(value)
        expected = b"".join(struct.pack("<f", value) for value in kept)
        distinct = len(set(struct.unpack(f"<{len(kept)}f", expected)))
        if len(kept) < MIN_VALUES or distinct < 2:
            skipped.append(member)
            if member in by_member:
                raise SystemExit(f"{member}: degenerate member (values={len(kept)}, distinct={distinct}) present in index")
            continue
        row = by_member.get(member)
        if row is None:
            raise SystemExit(f"{member}: valid member missing from index")
        seen.add(member)
        sample = data_root / row["sample_path"]
        payload = sample.read_bytes()
        if payload != expected:
            raise SystemExit(f"{member}: sample bytes differ from independent re-derivation")
        stored = struct.unpack(f"<{len(payload) // 4}f", payload)
        if any(not math.isfinite(x) for x in stored):
            raise SystemExit(f"{member}: non-finite stored value")
        checks = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "float", "bit_width": 32,
            "float_format": "ieee754", "endianness": "little", "element_size_bytes": 4,
            "sample_size_bytes": len(payload), "value_count": len(kept), "source_object_id": res["object_id"],
            "source_file": res["file_name"], "source_rows": rows, "dropped_missing": dropped,
            "min": min(stored), "max": max(stored), "sha256": hashlib.sha256(payload).hexdigest(),
        }
        for field, want in checks.items():
            if row.get(field) != want:
                raise SystemExit(f"{member}: index {field}={row.get(field)!r} expected {want!r}")
        if not 100.0 < min(stored) <= max(stored) < 5000.0:
            print(f"warning member={member} unusual CO2_DRY range {min(stored)}..{max(stored)}", flush=True)
        total_values += len(kept)
        total_bytes += len(payload)
        aggregate.update(payload)
    if seen != set(by_member):
        raise SystemExit(f"index has members not in downloads: {sorted(set(by_member) - seen)[:5]}")
    if sorted(skipped) != sorted(item["member"] for item in stats.get("skipped", [])):
        raise SystemExit("skipped-member set differs between build stats and verify")
    if stats.get("aggregate_sha256") != aggregate.hexdigest() or stats.get("values") != total_values:
        raise SystemExit("aggregate statistics differ from build stats")

    counts = sorted(row["value_count"] for row in index_rows)
    median = counts[len(counts) // 2] if len(counts) % 2 else (counts[len(counts) // 2 - 1] + counts[len(counts) // 2]) / 2
    if median < 1000 or total_values < 10000:
        raise SystemExit(f"below floor: values={total_values} median={median}")
    if len({row["sha256"] for row in index_rows}) != len(index_rows):
        raise SystemExit("duplicate sample payloads")

    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    series = [s for s in manifest.get("series", []) if s.get("id") == SERIES_ID]
    if len(series) != 1:
        raise SystemExit("manifest series missing")
    if series[0].get("sample_count") != len(index_rows) or series[0].get("total_size_bytes") != total_bytes:
        raise SystemExit(
            f"manifest sample_count/total_size_bytes {series[0].get('sample_count')}/{series[0].get('total_size_bytes')} "
            f"!= realized {len(index_rows)}/{total_bytes}"
        )
    print(json.dumps({
        "verify": "ok", "samples": len(index_rows), "values": total_values, "bytes": total_bytes,
        "median_value_count": median, "skipped": len(skipped), "aggregate_sha256": aggregate.hexdigest(),
    }, sort_keys=True))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("check-meta")
    p.add_argument("--json", required=True)
    p.add_argument("--object-id", required=True)
    p.add_argument("--file-name", required=True)
    p.add_argument("--size", type=int, required=True)
    p.add_argument("--sha256", required=True)
    p.set_defaults(func=cmd_check_meta)
    p = sub.add_parser("check-zip")
    p.add_argument("--zip", required=True)
    p.add_argument("--file-name", required=True)
    p.add_argument("--members", type=int, required=True)
    p.set_defaults(func=cmd_check_zip)
    for name, func in (("build", cmd_build), ("verify", cmd_verify)):
        p = sub.add_parser(name)
        p.add_argument("--resources", required=True)
        p.add_argument("--downloads", required=True)
        p.add_argument("--samples-dir", required=True)
        p.add_argument("--index", required=True)
        p.add_argument("--stats", required=True)
        p.add_argument("--data-root", required=True)
        if name == "verify":
            p.add_argument("--manifest", required=True)
        p.set_defaults(func=func)
    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
