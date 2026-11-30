#!/usr/bin/env python3
"""NOAA PSL HMT-West OTT Parsivel raw telegram parser (pure stdlib).

Each pinned hourly zip holds exactly one text member <stem>.txt:
  line 1   : 'MM/DD/YYYY HH:00 OTT Parsivel (SN: NNNNNNNN)'
  line 2.. : one 10-s telegram record per line, whitespace-separated:
             7 scalar fields, a 32-value comma list (field 90, log10 number
             density, -9.999 = missing), a 32-value comma list (field 91, mean
             fall velocity per diameter class), and finally field 93 'raw
             data': a comma list of exactly 1024 integer particle counts,
             32 velocity classes x 32 diameter classes (velocity-major, i.e.
             diameter is the fast index; diameter classes 1-2 are never
             populated by the instrument).

Only field 93 is emitted. Subcommands:
  check-zips  structural validation used by download.sh
  build       scan every pinned hour, fail on any count > 255, then emit one
              uint8 sample per wet station-hour plus samples.jsonl
  verify      independent re-derivation and comparison of the build output
  selftest    synthetic round-trip test of the record parser
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import io
import json
import re
import sys
import tomllib
import zipfile
from pathlib import Path

DATASET_ID = "noaa_psl_hmt_parsivel_raw_dsd_velocity_counts_u8"
SERIES_ID = "parsivel_raw_velocity_diameter_counts_u8"
STATIONS = ("ata", "bbd", "blu")
N_CLASSES = 32
RECORD_VALUES = N_CLASSES * N_CLASSES
RECORDS_PER_HOUR = 360
NATIVE_MAX = 999
U8_MAX = 255
MIN_NONEMPTY_RECORDS = 30
FILE_RE = re.compile(r"^(ata|bbd|blu)(\d{3})(\d{3})(\d{2})_raw\.zip$")
HEADER_RE = re.compile(r"^(\d{2})/(\d{2})/(\d{4}) (\d{2}):00 OTT Parsivel \(SN: (\d{8})\)\s*$")


# --------------------------------------------------------------------------
# shared helpers
# --------------------------------------------------------------------------

def read_sources(path: Path) -> list[dict]:
    with path.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle, delimiter="\t"))
    for row in rows:
        if row["station"] not in STATIONS:
            raise SystemExit(f"unexpected station in sources: {row['station']}")
        if not FILE_RE.match(row["file"]):
            raise SystemExit(f"unexpected file name in sources: {row['file']}")
    return rows


def open_member(zip_path: Path) -> tuple[str, list[str]]:
    with zipfile.ZipFile(zip_path) as zf:
        names = zf.namelist()
        expected = zip_path.name[: -len(".zip")] + ".txt"
        if names != [expected]:
            raise ValueError(f"{zip_path.name}: members {names!r}, expected [{expected!r}]")
        bad = zf.testzip()
        if bad is not None:
            raise ValueError(f"{zip_path.name}: CRC failure in {bad}")
        text = zf.read(expected).decode("latin-1")
    lines = [line.rstrip("\r") for line in text.split("\n")]
    if lines and lines[-1] == "":
        lines.pop()
    if not lines:
        raise ValueError(f"{zip_path.name}: empty member")
    return lines[0], lines[1:]


def check_header(file_name: str, header: str) -> str:
    m_file = FILE_RE.match(file_name)
    m_head = HEADER_RE.match(header)
    if not m_file or not m_head:
        raise ValueError(f"{file_name}: bad header {header!r}")
    yyy, doy, hh = int(m_file.group(2)), int(m_file.group(3)), int(m_file.group(4))
    month, day, year, hour = (int(m_head.group(i)) for i in range(1, 5))
    serial = m_head.group(5)
    date = dt.date(year, month, day)
    if year - 2000 != yyy or date.timetuple().tm_yday != doy or hour != hh:
        raise ValueError(f"{file_name}: header {header!r} does not match file name")
    return serial


def parse_record(line: str) -> tuple[list[int] | None, str]:
    """Return (counts, reason). counts is None when the record is skipped.

    Policy: the record's last whitespace token must be a comma list of exactly
    1024 unsigned decimal integers. Anything else (truncated or garbled line,
    blank line, wrong length, non-digit token) is skipped and counted.
    """
    tokens = line.split()
    if not tokens:
        return None, "blank"
    parts = tokens[-1].split(",")
    if len(parts) != RECORD_VALUES:
        return None, "not_1024_values"
    counts = []
    for part in parts:
        if not part.isdigit() or not part.isascii():
            return None, "non_integer_value"
        counts.append(int(part))
    return counts, "ok"


def decode_hour(zip_path: Path) -> dict:
    header, lines = open_member(zip_path)
    serial = check_header(zip_path.name, header)
    records: list[list[int]] = []
    skipped: dict[str, int] = {}
    for line in lines:
        counts, reason = parse_record(line)
        if counts is None:
            skipped[reason] = skipped.get(reason, 0) + 1
            continue
        records.append(counts)
    return {"header": header.strip(), "serial": serial, "records": records,
            "skipped": skipped, "lines": len(lines)}


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


# --------------------------------------------------------------------------
# check-zips
# --------------------------------------------------------------------------

def cmd_check_zips(args: argparse.Namespace) -> int:
    rows = read_sources(Path(args.sources))
    downloads = Path(args.downloads)
    serials: dict[str, set[str]] = {}
    total_lines = 0
    for row in rows:
        path = downloads / row["station"] / row["year"] / row["file"]
        header, lines = open_member(path)
        serial = check_header(row["file"], header)
        serials.setdefault(row["station"], set()).add(serial)
        total_lines += len(lines)
        if len(lines) > RECORDS_PER_HOUR + 5:
            raise SystemExit(f"{row['file']}: {len(lines)} record lines, more than one hour")
    for station, sers in sorted(serials.items()):
        if len(sers) != 1:
            raise SystemExit(f"station {station}: multiple serial numbers {sorted(sers)}")
        print(f"station={station} serial={next(iter(sers))}")
    print(f"zips_ok={len(rows)} record_lines={total_lines}")
    return 0


# --------------------------------------------------------------------------
# build
# --------------------------------------------------------------------------

def cmd_build(args: argparse.Namespace) -> int:
    rows = read_sources(Path(args.sources))
    downloads = Path(args.downloads)
    data_root = Path(args.data_root)
    samples_dir = Path(args.samples_dir) / SERIES_ID
    index_path = Path(args.index)
    stats_path = Path(args.stats)

    # Pass 1: decode every pinned hour and check the uint8 bound before
    # emitting anything. No clipping, no value-based dropping.
    decoded = []
    over: list[str] = []
    global_max = 0
    for row in rows:
        path = downloads / row["station"] / row["year"] / row["file"]
        hour = decode_hour(path)
        hmax = max((max(r) for r in hour["records"]), default=0)
        global_max = max(global_max, hmax)
        if hmax > NATIVE_MAX:
            raise SystemExit(f"{row['file']}: count {hmax} exceeds native field range {NATIVE_MAX}")
        if hmax > U8_MAX:
            over.append(f"{row['file']} max={hmax}")
        decoded.append((row, hour))
    if over:
        print("FATAL: counts above 255 found; the material is not honest uint8:", file=sys.stderr)
        for item in over:
            print(f"  {item}", file=sys.stderr)
        return 2
    print(f"pass1 hours={len(decoded)} global_max={global_max}")

    # Pass 2: emit wet hours.
    samples_dir.mkdir(parents=True, exist_ok=True)
    for old in samples_dir.glob("*.u8"):
        old.unlink()
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    index_rows = []
    dropped = []
    skipped_total: dict[str, int] = {}
    for row, hour in decoded:
        for reason, count in hour["skipped"].items():
            skipped_total[reason] = skipped_total.get(reason, 0) + count
        records = hour["records"]
        nonempty = sum(1 for r in records if any(r))
        stem = row["file"][: -len(".zip")]
        if nonempty < MIN_NONEMPTY_RECORDS:
            dropped.append({"file": row["file"], "valid_records": len(records), "nonempty_records": nonempty})
            continue
        payload = bytes(v for r in records for v in r)
        out = samples_dir / f"{stem}.u8"
        out.write_bytes(payload)
        zeros = payload.count(0)
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": str(out.relative_to(data_root)),
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": len(payload),
            "value_count": len(payload),
            "shape": [len(records), N_CLASSES, N_CLASSES],
            "axes": ["record_10s", "velocity_class", "diameter_class"],
            "station": row["station"],
            "instrument_serial": hour["serial"],
            "header": hour["header"],
            "source_file": row["file"],
            "source_url": row["url"],
            "record_lines": hour["lines"],
            "valid_records": len(records),
            "skipped_records": sum(hour["skipped"].values()),
            "nonempty_records": nonempty,
            "zero_fraction": round(zeros / len(payload), 6),
            "min": min(payload),
            "max": max(payload),
            "total_particles": sum(payload),
            "sha256": hashlib.sha256(payload).hexdigest(),
        })
    with index_path.open("w", encoding="utf-8") as handle:
        for item in index_rows:
            handle.write(json.dumps(item, sort_keys=True) + "\n")
    total = sum(r["sample_size_bytes"] for r in index_rows)
    stats = {
        "pinned_hours": len(decoded),
        "emitted_hours": len(index_rows),
        "dropped_dry_hours": len(dropped),
        "min_nonempty_records": MIN_NONEMPTY_RECORDS,
        "skipped_records_by_reason": skipped_total,
        "global_max": global_max,
        "total_size_bytes": total,
        "per_station": {s: sum(1 for r in index_rows if r["station"] == s) for s in STATIONS},
        "mean_zero_fraction": round(sum(r["zero_fraction"] * r["value_count"] for r in index_rows) / max(total, 1), 6),
        "dropped": dropped,
    }
    stats_path.write_text(json.dumps(stats, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"emitted={len(index_rows)} dropped_dry={len(dropped)} total_bytes={total} "
          f"skipped_records={skipped_total} per_station={stats['per_station']} "
          f"mean_zero_fraction={stats['mean_zero_fraction']}")
    return 0


# --------------------------------------------------------------------------
# verify (independent re-derivation)
# --------------------------------------------------------------------------

def rederive(zip_path: Path) -> tuple[bytearray, int, int, int]:
    """Second implementation: byte-level split on the member, not parse_record."""
    with zipfile.ZipFile(zip_path) as zf:
        (info,) = zf.infolist()
        raw = zf.read(info)
    body = raw.split(b"\n")
    if body and body[-1] == b"":
        body.pop()
    out = bytearray()
    valid = nonempty = skipped = 0
    for line in body[1:]:
        line = line.rstrip(b"\r")
        if not line.split():
            skipped += 1
            continue
        last = line.split()[-1]
        fields = last.split(b",")
        if len(fields) != RECORD_VALUES or not all(f and f.isdigit() for f in fields):
            skipped += 1
            continue
        values = [int(f) for f in fields]
        if max(values) > U8_MAX:
            raise SystemExit(f"{zip_path.name}: value {max(values)} > 255 in emitted material")
        out.extend(values)
        valid += 1
        if max(values) > 0:
            nonempty += 1
    return out, valid, nonempty, skipped


def cmd_verify(args: argparse.Namespace) -> int:
    rows = read_sources(Path(args.sources))
    downloads = Path(args.downloads)
    data_root = Path(args.data_root)
    index_rows = [json.loads(line) for line in Path(args.index).read_text(encoding="utf-8").splitlines() if line.strip()]
    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    by_source = {r["source_file"]: r for r in index_rows}
    if len(by_source) != len(index_rows):
        raise SystemExit("duplicate source_file in index")
    errors: list[str] = []
    emitted = 0
    total = 0
    zero_bytes = 0
    for row in rows:
        path = downloads / row["station"] / row["year"] / row["file"]
        if int(row["size_bytes"]) != path.stat().st_size:
            errors.append(f"{row['file']}: size differs from pin")
        if row.get("sha256", "-") not in ("", "-") and sha256_file(path) != row["sha256"]:
            errors.append(f"{row['file']}: sha256 differs from pin")
        payload, valid, nonempty, skipped = rederive(path)
        item = by_source.get(row["file"])
        if nonempty < MIN_NONEMPTY_RECORDS:
            if item is not None:
                errors.append(f"{row['file']}: dry hour ({nonempty} non-empty records) was emitted")
            continue
        if item is None:
            errors.append(f"{row['file']}: wet hour ({nonempty} non-empty records) missing from index")
            continue
        sample = data_root / item["sample_path"]
        data = sample.read_bytes()
        checks = {
            "bytes": data == bytes(payload),
            "sha256": hashlib.sha256(data).hexdigest() == item["sha256"],
            "size": len(data) == item["sample_size_bytes"] == item["value_count"] == valid * RECORD_VALUES,
            "shape": item["shape"] == [valid, N_CLASSES, N_CLASSES],
            "valid": item["valid_records"] == valid,
            "nonempty": item["nonempty_records"] == nonempty,
            "skipped": item["skipped_records"] == skipped,
            "kind": (item["numeric_kind"], item["bit_width"], item["element_size_bytes"], item["endianness"]) == ("uint", 8, 1, "little"),
            "minmax": (item["min"], item["max"]) == (min(data), max(data)),
            "zero_fraction": abs(item["zero_fraction"] - data.count(0) / len(data)) < 1e-6,
            "nonconstant": min(data) != max(data),
            "dataset": (item["dataset_id"], item["series_id"]) == (DATASET_ID, SERIES_ID),
        }
        bad = [name for name, ok in checks.items() if not ok]
        if bad:
            errors.append(f"{row['file']}: failed {bad}")
        emitted += 1
        total += len(data)
        zero_bytes += data.count(0)
    if emitted != len(index_rows):
        errors.append(f"index has {len(index_rows)} rows but {emitted} wet hours re-derived")
    on_disk = sorted(p.name for p in (Path(args.samples_dir) / SERIES_ID).glob("*"))
    if on_disk != sorted(Path(r["sample_path"]).name for r in index_rows):
        errors.append("sample directory contents differ from index")
    (series,) = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if series["sample_count"] != emitted or series["total_size_bytes"] != total:
        errors.append(f"manifest sample_count/total_size_bytes {series['sample_count']}/{series['total_size_bytes']} "
                      f"!= realized {emitted}/{total}")
    if emitted < 20:
        errors.append(f"only {emitted} samples")
    if errors:
        for err in errors[:50]:
            print(f"FAIL {err}", file=sys.stderr)
        return 1
    print(f"verify_ok samples={emitted} total_bytes={total} zero_fraction={zero_bytes / max(total, 1):.4f}")
    return 0


# --------------------------------------------------------------------------
# selftest
# --------------------------------------------------------------------------

def cmd_selftest(args: argparse.Namespace) -> int:
    import random
    import tempfile

    rng = random.Random(7)
    work = Path(tempfile.mkdtemp(prefix="parsivel_selftest_", dir=args.workdir))
    stem = "bbd00734110_raw"
    header = "12/07/2007 10:00 OTT Parsivel (SN: 00213149)"
    expected = []
    lines = [header]
    for i in range(40):
        counts = [0] * RECORD_VALUES
        if i % 3 != 2:
            for _ in range(rng.randint(1, 60)):
                counts[rng.randrange(RECORD_VALUES)] = rng.randint(1, 255)
        floats = ",".join("-9.999" for _ in range(N_CLASSES))
        lines.append(f"{i:03d}3900   1.234  0.01 30.000   12 0   0 {floats} {floats} " + ",".join(map(str, counts)))
        expected.append(counts)
    lines.insert(5, "0043900   1.234  0.01 30.000   12 0   0 truncated,1,2,3")  # wrong length
    lines.insert(9, "")  # blank
    bad = [0] * RECORD_VALUES
    lines.insert(12, "x " + ",".join(map(str, bad[:-1])) + ",-1")  # negative token
    zpath = work / f"{stem}.zip"
    with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(f"{stem}.txt", "\r\n".join(lines) + "\r\n")
    hour = decode_hour(zpath)
    assert hour["serial"] == "00213149"
    assert hour["records"] == expected, "parse_record mismatch"
    assert hour["skipped"] == {"not_1024_values": 1, "blank": 1, "non_integer_value": 1}, hour["skipped"]
    payload, valid, nonempty, skipped = rederive(zpath)
    assert bytes(payload) == bytes(v for r in expected for v in r)
    assert valid == 40 and skipped == 3 and nonempty == sum(1 for r in expected if any(r)), (valid, skipped, nonempty)
    try:
        check_header(f"{stem}.zip", "12/08/2007 10:00 OTT Parsivel (SN: 00213149)")
    except ValueError:
        pass
    else:
        raise AssertionError("header/file mismatch not detected")
    print(f"selftest_ok records={valid} skipped={skipped} nonempty={nonempty} dir={work}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("check-zips")
    p.add_argument("--sources", required=True)
    p.add_argument("--downloads", required=True)
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--sources", required=True)
        p.add_argument("--downloads", required=True)
        p.add_argument("--samples-dir", required=True)
        p.add_argument("--index", required=True)
        p.add_argument("--data-root", required=True)
        if name == "build":
            p.add_argument("--stats", required=True)
        else:
            p.add_argument("--manifest", required=True)
    p = sub.add_parser("selftest")
    p.add_argument("--workdir", default=None)
    args = parser.parse_args()
    return {"check-zips": cmd_check_zips, "build": cmd_build, "verify": cmd_verify, "selftest": cmd_selftest}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
