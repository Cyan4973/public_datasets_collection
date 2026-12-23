#!/usr/bin/env python3
"""PhysioNet Pulse Transit Time PPG 1.1.0: HX711 load cell lc_1 helper.

Subcommands:
  selftest         validate both CSV parsers, the degeneracy screen and the
                   int32 writer on synthetic inputs (run by download, build,
                   verify)
  plan             download helper: promote verified .part files, drop bad
                   ones, write a resumable curl config for what is missing
  check-downloads  download helper: pinned size/SHA-256 of every record CSV
                   plus a semantic check (exact 20-column header, the first
                   rows carry an integer 24-bit lc_1 code)
  build            stream every record CSV with the csv module and emit the
                   lc_1 column of each subject-activity record as one
                   little-endian int32 sample, plus index and ingest stats
  verify           independently re-parse every CSV (manual byte splitting,
                   struct packing; no csv module) and check sample bytes,
                   index, exclusions, stats, floors and manifest totals

Pure standard library; no network access (download.sh does all transfers).
"""
from __future__ import annotations

import argparse
import array
import collections
import csv
import hashlib
import json
import os
from pathlib import Path
import re
import statistics
import struct
import sys
import tomllib

DATASET_ID = "physionet_ptt_ppg_hx711_finger_loadcell_counts_i32"
SERIES_ID = "ptt_ppg_hx711_lc1_finger_attachment_counts_i32"
VERSION = "1.1.0"
EXPECTED_RECORDS = 66
EXPECTED_SUBJECTS = 22
ACTIVITIES = ("sit", "walk", "run")
EXPECTED_TOTAL_BYTES = 2_663_993_933
HEADER = ["time", "ecg", "peaks", "pleth_1", "pleth_2", "pleth_3", "pleth_4",
          "pleth_5", "pleth_6", "lc_1", "lc_2", "temp_1", "temp_2", "temp_3",
          "a_x", "a_y", "a_z", "g_x", "g_y", "g_z"]
FIELD = "lc_1"
N_FIELDS = len(HEADER)
# 24-bit ADC code space. The HX711 emits 24-bit two's complement words; the
# published lc_1 counts are all positive and some records exceed 0x7FFFFF
# (s8_sit about 8.65 M), so the rig logged them in an offset/unsigned 24-bit
# code space. Anything outside the union of both 24-bit interpretations is
# not an HX711 word and is fatal.
CODE_MIN, CODE_MAX = -(1 << 23), (1 << 24) - 1
# Codes an HX711 or its offset/unsigned rendering would sit on when the
# bridge is disconnected or saturated.
RAIL_CODES = frozenset({0x7FFFFF, 0x800000, -0x800000, 0, 0xFFFFFF})
MIN_ROWS = 100_000          # records are about 8 min at 500 Hz (242k-276k rows)
MAX_MODE_SHARE = 0.80       # one value on >= 80% of rows = disconnected/constant
MAX_RAIL_SHARE = 0.01       # > 1% of rows on a rail code = saturated/pinned
MIN_DISTINCT = 1000         # fewer distinct codes in a whole record = degenerate
MIN_RANGE = 1000            # max - min below this = degenerate
MAX_EXCLUDED_FRACTION = 0.10
INT_RE = re.compile(r"^-?[0-9]+$")
INT_RE_B = re.compile(rb"^-?[0-9]+$")
SCRIPT_DIR = Path(__file__).resolve().parent
FILE_TABLE = SCRIPT_DIR / "csv_files.tsv"
RECORD_RE = re.compile(r"^s([0-9]{1,2})_(sit|walk|run)$")


# --------------------------------------------------------------------------
# inventory
# --------------------------------------------------------------------------

def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_checksums(download_dir: Path) -> dict[str, str]:
    sums: dict[str, str] = {}
    for line in (download_dir / "SHA256SUMS.txt").read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        match = re.fullmatch(r"([0-9a-fA-F]{64})\s+\*?(?:\./)?(\S.*)", line.strip())
        if not match:
            raise SystemExit(f"malformed SHA256SUMS line: {line!r}")
        sums[match.group(2)] = match.group(1).lower()
    return sums


def record_key(record: str) -> tuple[int, int]:
    match = RECORD_RE.fullmatch(record)
    if not match:
        raise SystemExit(f"not a subject-activity record name: {record}")
    return int(match.group(1)), ACTIVITIES.index(match.group(2))


def load_file_table(download_dir: Path | None = None) -> list[dict]:
    """Pinned 66-record table; cross-checked against RECORDS and SHA256SUMS.txt if given."""
    lines = FILE_TABLE.read_text(encoding="utf-8").splitlines()
    if lines[0] != "record\tpath\tsize_bytes\tsha256":
        raise SystemExit("csv_files.tsv header changed")
    rows = []
    for line in lines[1:]:
        record, path, size, sha = line.split("\t")
        if path != f"csv/{record}.csv":
            raise SystemExit(f"path/record mismatch in table: {line}")
        subject, act = record_key(record)
        rows.append({"record": record, "path": path, "subject": subject,
                     "activity": ACTIVITIES[act], "size_bytes": int(size), "sha256": sha})
    if len(rows) != EXPECTED_RECORDS or len({r["record"] for r in rows}) != EXPECTED_RECORDS:
        raise SystemExit(f"file table must list {EXPECTED_RECORDS} distinct records")
    if len({r["subject"] for r in rows}) != EXPECTED_SUBJECTS:
        raise SystemExit("subject count changed")
    per_subject = collections.Counter(r["subject"] for r in rows)
    if set(per_subject.values()) != {3}:
        raise SystemExit("every subject must have exactly sit, walk and run")
    if sum(r["size_bytes"] for r in rows) != EXPECTED_TOTAL_BYTES:
        raise SystemExit("aggregate size in file table changed")
    rows.sort(key=lambda r: record_key(r["record"]))
    if download_dir is not None:
        sums = load_checksums(download_dir)
        listed = sorted(p for p in sums if p.startswith("csv/") and p.endswith(".csv"))
        expected = sorted([r["path"] for r in rows] + ["csv/subjects_info.csv"])
        if listed != expected:
            raise SystemExit("SHA256SUMS.txt csv/ set differs from the pinned 66 records + subjects_info.csv")
        for r in rows:
            if sums[r["path"]] != r["sha256"]:
                raise SystemExit(f"SHA256SUMS.txt hash differs from pinned table for {r['path']}")
        records_file = (download_dir / "RECORDS").read_text(encoding="ascii").split()
        if sorted(records_file) != sorted(r["record"] for r in rows):
            raise SystemExit("RECORDS differs from the pinned 66-record table")
    return rows


# --------------------------------------------------------------------------
# build-side parser (csv module, streaming)
# --------------------------------------------------------------------------

def parse_build(path: Path) -> array.array:
    """Stream one record CSV; return lc_1 as array('i'); raise on any defect."""
    out = array.array("i")
    with path.open("r", encoding="ascii", newline="") as handle:
        reader = csv.reader(handle)
        header = next(reader)
        if header != HEADER:
            raise ValueError(f"{path.name}: header mismatch {header}")
        col = header.index(FIELD)
        for lineno, row in enumerate(reader, start=2):
            if len(row) != N_FIELDS:
                raise ValueError(f"{path.name} line {lineno}: {len(row)} fields")
            cell = row[col]
            if not INT_RE.fullmatch(cell):
                raise ValueError(f"{path.name} line {lineno}: non-integer or empty lc_1 {cell!r}")
            v = int(cell)
            if v < CODE_MIN or v > CODE_MAX:
                raise ValueError(f"{path.name} line {lineno}: lc_1={v} outside 24-bit code space")
            out.append(v)
    return out


# --------------------------------------------------------------------------
# verify-side parser (manual byte splitting, struct packing)
# --------------------------------------------------------------------------

HEADER_BYTES = ",".join(HEADER).encode("ascii")


def parse_verify(path: Path) -> bytes:
    """Independent parser: split raw bytes on CRLF/LF and commas; return packed '<i4' bytes."""
    vals: list[int] = []
    col = HEADER.index(FIELD)
    with path.open("rb") as handle:
        first = handle.readline().rstrip(b"\r\n")
        if first != HEADER_BYTES:
            raise ValueError(f"{path.name}: header bytes differ")
        lineno = 1
        for raw in handle:
            lineno += 1
            line = raw.rstrip(b"\r\n")
            if not line:
                raise ValueError(f"{path.name} line {lineno}: blank line")
            parts = line.split(b",")
            if len(parts) != N_FIELDS:
                raise ValueError(f"{path.name} line {lineno}: {len(parts)} fields")
            cell = parts[col]
            if not INT_RE_B.fullmatch(cell):
                raise ValueError(f"{path.name} line {lineno}: non-integer or empty lc_1 {cell!r}")
            v = int(cell)
            if not (CODE_MIN <= v <= CODE_MAX):
                raise ValueError(f"{path.name} line {lineno}: lc_1={v} outside 24-bit code space")
            vals.append(v)
    return struct.pack(f"<{len(vals)}i", *vals)


# --------------------------------------------------------------------------
# shared statistics and degeneracy screen
# --------------------------------------------------------------------------

def series_stats(vals) -> dict:
    n = len(vals)
    counts = collections.Counter(vals)
    mode_value, mode_count = counts.most_common(1)[0]
    rail = sum(counts.get(c, 0) for c in RAIL_CODES)
    runs = 1
    steps = []
    prev = vals[0]
    for v in vals[1:]:
        if v != prev:
            runs += 1
            steps.append(abs(v - prev))
            prev = v
    return {
        "value_count": n,
        "min": min(vals),
        "max": max(vals),
        "distinct": len(counts),
        "mode_value": mode_value,
        "mode_share": round(mode_count / n, 6),
        "rail_count": rail,
        "hold_runs": runs,
        "mean_hold_run": round(n / runs, 4),
        "median_abs_step": statistics.median(steps) if steps else 0,
        "above_0x7fffff": sum(1 for v in vals if v > 0x7FFFFF),
    }


def degeneracy_reason(st: dict) -> str | None:
    if st["value_count"] < MIN_ROWS:
        return f"only {st['value_count']} rows"
    if st["mode_share"] >= MAX_MODE_SHARE:
        return f"one value on {st['mode_share']:.3f} of rows (disconnected/constant)"
    if st["rail_count"] > MAX_RAIL_SHARE * st["value_count"]:
        return f"{st['rail_count']} rows on a 24-bit rail code (saturated/pinned)"
    if st["distinct"] < MIN_DISTINCT:
        return f"only {st['distinct']} distinct codes"
    if st["max"] - st["min"] < MIN_RANGE:
        return f"span {st['max'] - st['min']} codes"
    return None


def le_bytes(values: array.array) -> bytes:
    out = array.array("i", values)
    if out.itemsize != 4:
        raise SystemExit("array('i') is not 32-bit on this platform")
    if sys.byteorder != "little":
        out.byteswap()
    return out.tobytes()


# --------------------------------------------------------------------------
# selftest
# --------------------------------------------------------------------------

def cmd_selftest(_args) -> int:
    import tempfile
    rows = []
    vals = []
    v = 6_300_000
    for i in range(MIN_ROWS + 50):
        if i % 6 == 0:
            v += ((i * 7919) % 2001) - 1000
        vals.append(v)
        cells = ["2021-01-01 00:00:00.%06d" % (i % 1000000), "30000", "0", "1", "2", "3", "4", "5",
                 "6", str(v), str(5_000_000 + i), "33.8", "36.5", "33.7", "4.3", "1.3", "-8.4",
                 "0.007", "-0.0004", "0.0045"]
        rows.append(",".join(cells))
    big = 8_650_000  # > 0x7FFFFF must be accepted
    rows[3] = rows[3].replace(f",{vals[3]},", f",{big},", 1)
    vals[3] = big
    text = ",".join(HEADER) + "\r\n" + "\r\n".join(rows) + "\r\n"
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp) / "s1_sit.csv"
        p.write_bytes(text.encode("ascii"))
        a = parse_build(p)
        b = parse_verify(p)
        if list(a) != vals or le_bytes(a) != b or b != struct.pack(f"<{len(vals)}i", *vals):
            raise SystemExit("selftest: parsers disagree with synthetic truth")
        if struct.unpack_from("<i", b, 12)[0] != big:
            raise SystemExit("selftest: little-endian packing wrong")
        st = series_stats(a)
        if degeneracy_reason(st) is not None or st["above_0x7fffff"] != 1:
            raise SystemExit(f"selftest: healthy synthetic flagged: {degeneracy_reason(st)}")
        if abs(st["mean_hold_run"] - 6) > 0.5:
            raise SystemExit(f"selftest: hold-run stat wrong {st['mean_hold_run']}")
        # constant record must be flagged
        if degeneracy_reason(series_stats([7] * (MIN_ROWS + 1))) is None:
            raise SystemExit("selftest: constant series not flagged")
        rail = list(vals)
        for i in range(0, len(rail), 50):
            rail[i] = 0x7FFFFF
        if degeneracy_reason(series_stats(rail)) is None:
            raise SystemExit("selftest: rail-pinned series not flagged")
        # defects must be fatal in both parsers
        bad_cases = {
            "empty": rows[10].replace(f",{vals[10]},", ",,", 1),
            "float": rows[10].replace(f",{vals[10]},", f",{vals[10]}.5,", 1),
            "range": rows[10].replace(f",{vals[10]},", f",{1 << 24},", 1),
            "fields": rows[10] + ",9",
        }
        for name, bad in bad_cases.items():
            rr = list(rows)
            rr[10] = bad
            p.write_bytes((",".join(HEADER) + "\r\n" + "\r\n".join(rr) + "\r\n").encode("ascii"))
            for fn in (parse_build, parse_verify):
                try:
                    fn(p)
                except ValueError:
                    continue
                raise SystemExit(f"selftest: {fn.__name__} accepted defect {name}")
        p.write_bytes(text.replace("lc_1", "lc_x", 1).encode("ascii"))
        for fn in (parse_build, parse_verify):
            try:
                fn(p)
            except ValueError:
                continue
            raise SystemExit(f"selftest: {fn.__name__} accepted wrong header")
    print("selftest ok")
    return 0


# --------------------------------------------------------------------------
# download helpers
# --------------------------------------------------------------------------

def cmd_plan(args) -> int:
    ddir = Path(args.download_dir)
    rows = load_file_table(ddir)
    lines = []
    pending = 0
    for r in rows:
        final = ddir / r["path"]
        part = final.with_name(final.name + ".part")
        if final.exists():
            if final.stat().st_size == r["size_bytes"] and sha256_file(final) == r["sha256"]:
                continue
            print(f"drop corrupt {r['path']}")
            final.unlink()
        if part.exists():
            size = part.stat().st_size
            if size == r["size_bytes"]:
                if sha256_file(part) == r["sha256"]:
                    part.rename(final)
                    print(f"promoted {r['path']}")
                    continue
                print(f"drop corrupt {part.name}")
                part.unlink()
            elif size > r["size_bytes"]:
                print(f"drop oversize {part.name}")
                part.unlink()
        pending += 1
        lines.append(f'url = "{args.base_url}/{r["path"]}"')
        lines.append(f'output = "{part}"')
        lines.append('continue-at = "-"')
    Path(args.config).write_text("\n".join(lines) + "\n", encoding="utf-8")
    Path(args.pending_out).write_text(str(pending), encoding="utf-8")
    print(f"plan pending={pending}")
    return 0


def cmd_check_downloads(args) -> int:
    ddir = Path(args.download_dir)
    rows = load_file_table(ddir)
    col = HEADER.index(FIELD)
    total = 0
    for r in rows:
        path = ddir / r["path"]
        if not path.is_file() or path.stat().st_size != r["size_bytes"]:
            raise SystemExit(f"missing or wrong size: {r['path']}")
        if sha256_file(path) != r["sha256"]:
            raise SystemExit(f"sha256 mismatch: {r['path']}")
        with path.open("rb") as handle:
            if handle.readline().rstrip(b"\r\n") != HEADER_BYTES:
                raise SystemExit(f"{r['path']}: header differs from the pinned 20-column header")
            for _ in range(1000):
                parts = handle.readline().rstrip(b"\r\n").split(b",")
                if len(parts) != N_FIELDS or not INT_RE_B.fullmatch(parts[col]) \
                        or not CODE_MIN <= int(parts[col]) <= CODE_MAX:
                    raise SystemExit(f"{r['path']}: first rows do not carry a 24-bit integer lc_1")
        total += r["size_bytes"]
    print(f"check_downloads ok records={len(rows)} bytes={total}")
    return 0


# --------------------------------------------------------------------------
# build
# --------------------------------------------------------------------------

def cmd_build(args) -> int:
    ddir = Path(args.download_dir)
    data_root = Path(args.data_root)
    rows = load_file_table(ddir)
    samples_dir = Path(args.samples_root) / SERIES_ID
    index_path = Path(args.index)
    stats_path = Path(args.stats)
    if samples_dir.exists():
        for old in samples_dir.glob("*.bin"):
            old.unlink()
    samples_dir.mkdir(parents=True, exist_ok=True)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    entries, excluded, per_record = [], [], []
    seen: dict[str, str] = {}
    agg = hashlib.sha256()
    for r in rows:
        path = ddir / r["path"]
        if path.stat().st_size != r["size_bytes"]:
            raise SystemExit(f"{r['path']}: size differs from pinned table")
        vals = parse_build(path)
        st = series_stats(vals)
        payload = le_bytes(vals)
        digest = hashlib.sha256(payload).hexdigest()
        reason = degeneracy_reason(st)
        if reason is None and digest in seen:
            reason = f"duplicate payload of {seen[digest]}"
        rec = {"record": r["record"], **st, "sha256": digest}
        per_record.append(rec)
        if reason is not None:
            excluded.append({"record": r["record"], "reason": reason})
            print(f"exclude {r['record']}: {reason}")
            continue
        seen[digest] = r["record"]
        out = samples_dir / f"{r['record']}.bin"
        out.write_bytes(payload)
        agg.update(payload)
        entries.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_id": r["record"],
            "sample_path": os.path.relpath(out, data_root),
            "source_record": r["record"],
            "source_file": r["path"],
            "source_sha256": r["sha256"],
            "subject": r["subject"],
            "activity": r["activity"],
            "numeric_kind": "int",
            "bit_width": 32,
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": len(payload),
            "value_count": st["value_count"],
            "min": st["min"],
            "max": st["max"],
            "distinct": st["distinct"],
            "mode_share": st["mode_share"],
            "mean_hold_run": st["mean_hold_run"],
            "sha256": digest,
        })
        print(f"sample {r['record']} values={st['value_count']} min={st['min']} max={st['max']} "
              f"distinct={st['distinct']} mode_share={st['mode_share']} hold={st['mean_hold_run']}")
    if len(excluded) > MAX_EXCLUDED_FRACTION * len(rows):
        raise SystemExit(f"{len(excluded)} of {len(rows)} records excluded (> {MAX_EXCLUDED_FRACTION:.0%})")
    with index_path.open("w", encoding="utf-8") as handle:
        for e in entries:
            handle.write(json.dumps(e, sort_keys=True) + "\n")
    values = sum(e["value_count"] for e in entries)
    sizes = sorted(e["value_count"] for e in entries)
    stats = {
        "dataset_id": DATASET_ID,
        "version": VERSION,
        "records_in_table": len(rows),
        "sample_count": len(entries),
        "excluded_count": len(excluded),
        "excluded": excluded,
        "total_values": values,
        "total_size_bytes": 4 * values,
        "median_values_per_sample": statistics.median(sizes),
        "global_min": min(e["min"] for e in entries),
        "global_max": max(e["max"] for e in entries),
        "values_above_0x7fffff": sum(p["above_0x7fffff"] for p in per_record
                                     if p["record"] in seen.values()),
        "mean_hold_run_overall": round(values / sum(p["hold_runs"] for p in per_record
                                                    if p["record"] in seen.values()), 4),
        "aggregate_sha256": agg.hexdigest(),
        "per_record": per_record,
    }
    stats_path.write_text(json.dumps(stats, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"build ok samples={len(entries)} excluded={len(excluded)} values={values} "
          f"bytes={4 * values} aggregate_sha256={agg.hexdigest()}")
    return 0


# --------------------------------------------------------------------------
# verify
# --------------------------------------------------------------------------

def cmd_verify(args) -> int:
    ddir = Path(args.download_dir)
    data_root = Path(args.data_root)
    rows = load_file_table(ddir)
    samples_dir = Path(args.samples_root) / SERIES_ID
    index = [json.loads(l) for l in Path(args.index).read_text(encoding="utf-8").splitlines() if l.strip()]
    stats = json.loads(Path(args.stats).read_text(encoding="utf-8"))
    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    by_record = {e["source_record"]: e for e in index}
    if len(by_record) != len(index):
        raise SystemExit("duplicate records in index")
    excluded_expected: dict[str, str] = {}
    seen: dict[str, str] = {}
    agg = hashlib.sha256()
    order = []
    for r in rows:
        payload = parse_verify(ddir / r["path"])
        n = len(payload) // 4
        vals = struct.unpack(f"<{n}i", payload)
        st = series_stats(vals)
        digest = hashlib.sha256(payload).hexdigest()
        reason = degeneracy_reason(st)
        if reason is None and digest in seen:
            reason = f"duplicate payload of {seen[digest]}"
        if reason is not None:
            excluded_expected[r["record"]] = reason
            if r["record"] in by_record:
                raise SystemExit(f"{r['record']} should be excluded ({reason}) but is in the index")
            if (samples_dir / f"{r['record']}.bin").exists():
                raise SystemExit(f"{r['record']}: excluded record has a sample file")
            continue
        seen[digest] = r["record"]
        e = by_record.get(r["record"])
        if e is None:
            raise SystemExit(f"{r['record']} missing from index")
        out = data_root / e["sample_path"]
        if out.resolve() != (samples_dir / f"{r['record']}.bin").resolve():
            raise SystemExit(f"{r['record']}: unexpected sample_path {e['sample_path']}")
        if out.read_bytes() != payload:
            raise SystemExit(f"{r['record']}: sample bytes differ from independent re-parse")
        expect = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "int",
            "bit_width": 32, "endianness": "little", "element_size_bytes": 4,
            "sample_size_bytes": len(payload), "value_count": n, "min": st["min"],
            "max": st["max"], "distinct": st["distinct"], "mode_share": st["mode_share"],
            "mean_hold_run": st["mean_hold_run"], "sha256": digest,
            "source_sha256": r["sha256"], "subject": r["subject"], "activity": r["activity"],
        }
        for k, v in expect.items():
            if e.get(k) != v:
                raise SystemExit(f"{r['record']}: index {k}={e.get(k)!r} != {v!r}")
        if st["min"] == st["max"]:
            raise SystemExit(f"{r['record']}: constant series")
        agg.update(payload)
        order.append(r["record"])
    if [e["source_record"] for e in index] != order:
        raise SystemExit("index order differs from canonical (subject, sit/walk/run) order")
    on_disk = sorted(p.name for p in samples_dir.glob("*"))
    if on_disk != sorted(f"{rec}.bin" for rec in order):
        raise SystemExit("sample directory holds unexpected files")
    if {x["record"]: x["reason"] for x in stats["excluded"]} != excluded_expected:
        raise SystemExit(f"exclusions differ: stats={stats['excluded']} verify={excluded_expected}")
    if len(excluded_expected) > MAX_EXCLUDED_FRACTION * len(rows):
        raise SystemExit("too many exclusions")
    values = sum(e["value_count"] for e in index)
    total_bytes = sum(e["sample_size_bytes"] for e in index)
    if stats["aggregate_sha256"] != agg.hexdigest() or stats["total_values"] != values \
            or stats["sample_count"] != len(index) or stats["total_size_bytes"] != total_bytes:
        raise SystemExit("ingest stats differ from verify re-derivation")
    median = statistics.median(e["value_count"] for e in index)
    if values < 10_000 and total_bytes < 100_000:
        raise SystemExit("below repository volume floor")
    if median < 1000:
        raise SystemExit("median sample below 1,000 values")
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        raise SystemExit("manifest must declare the series exactly once")
    s = series[0]
    for k in ("role", "representation_class", "natural_record_kind", "source_format", "source_field"):
        if not s.get(k):
            raise SystemExit(f"manifest series lacks {k}")
    if s["sample_count"] != len(index) or s["total_size_bytes"] != total_bytes:
        raise SystemExit(f"manifest totals sample_count={s['sample_count']} total_size_bytes="
                         f"{s['total_size_bytes']} != realized {len(index)} / {total_bytes}")
    if s["bit_width"] != 32 or s["numeric_kind"] != "int" or s["endianness"] != "little":
        raise SystemExit("manifest dtype differs")
    print(f"verify ok samples={len(index)} excluded={len(excluded_expected)} values={values} "
          f"bytes={total_bytes} median_values={median} aggregate_sha256={agg.hexdigest()}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    p = sub.add_parser("plan")
    p.add_argument("--download-dir", required=True)
    p.add_argument("--base-url", required=True)
    p.add_argument("--config", required=True)
    p.add_argument("--pending-out", required=True)
    p = sub.add_parser("check-downloads")
    p.add_argument("--download-dir", required=True)
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--download-dir", required=True)
        p.add_argument("--samples-root", required=True)
        p.add_argument("--index", required=True)
        p.add_argument("--stats", required=True)
        p.add_argument("--data-root", required=True)
        if name == "verify":
            p.add_argument("--manifest", required=True)
    args = ap.parse_args()
    return {"selftest": cmd_selftest, "plan": cmd_plan, "check-downloads": cmd_check_downloads,
            "build": cmd_build, "verify": cmd_verify}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
