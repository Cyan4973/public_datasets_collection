#!/usr/bin/env python3
"""eICU-CRD Demo 2.0.1 vitalPeriodic.sao2 -> one uint8 sample per ICU unit stay.

Subcommands:
  selftest        synthetic-input tests of both the build and verify parsers
  check-download  semantic validation of the downloaded vitalPeriodic.csv.gz
  build           emit samples, sample index and ingest stats
  verify          independent re-derivation and consistency checks

Pure standard library. The build parser uses csv.DictReader keyed on header
names; the verify parser splits lines on ',' itself and locates the columns
by name in the header, so the two paths share no parsing code.
"""
from __future__ import annotations

import argparse
import collections
import csv
import gzip
import hashlib
import io
import json
import re
import sys
import tomllib
from pathlib import Path

DATASET_ID = "physionet_eicu_demo_vitalperiodic_spo2_pct_u8"
SERIES_ID = "sao2_pct_u8"
SRC_NAME = "vitalPeriodic.csv.gz"
SRC_SIZE = 19391070
SRC_SHA256 = "04dc093a2e77cd4c52ac7f2a47a8356fbb7456c7f15deb20d5abb1ca4303231d"
HEADER = [
    "vitalperiodicid", "patientunitstayid", "observationoffset", "temperature", "sao2",
    "heartrate", "respiration", "cvp", "etco2", "systemicsystolic", "systemicdiastolic",
    "systemicmean", "pasystolic", "padiastolic", "pamean", "st1", "st2", "st3", "icp",
]
MIN_VALUES_PER_STAY = 1000
VALUE_MIN, VALUE_MAX = 0, 100
INT_RE = re.compile(r"^-?[0-9]+$")
SAO2_RE = re.compile(r"^[0-9]{1,3}$")


class RecipeError(Exception):
    pass


def fail(message: str) -> None:
    raise RecipeError(message)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def paths(args) -> dict:
    root = Path(args.repo_root).resolve() / args.data_dir
    return {
        "root": root,
        "download": root / "downloads" / DATASET_ID,
        "samples": root / "samples" / DATASET_ID / SERIES_ID,
        "index": root / "index" / DATASET_ID / "samples.jsonl",
        "filtered": root / "filtered" / DATASET_ID,
    }


def read_source_text(download_dir: Path) -> str:
    src = download_dir / SRC_NAME
    if not src.is_file():
        fail(f"missing {src}; run download.sh first")
    if src.stat().st_size != SRC_SIZE or sha256_file(src) != SRC_SHA256:
        fail(f"{SRC_NAME}: size/sha256 differ from the pinned release file")
    # gzip.decompress checks the gzip CRC32 and ISIZE trailer.
    return gzip.decompress(src.read_bytes()).decode("ascii")


# --------------------------------------------------------------------------
# build-side parser (csv.DictReader keyed on header names)
# --------------------------------------------------------------------------

def parse_build(text: str) -> tuple[dict[int, list[int]], dict]:
    reader = csv.DictReader(io.StringIO(text, newline=""))
    if reader.fieldnames != HEADER:
        fail(f"unexpected header {reader.fieldnames}")
    per_stay: dict[int, dict[int, tuple[int, int]]] = collections.defaultdict(dict)
    stats = collections.Counter()
    seen_ids: set[int] = set()
    all_offsets: dict[tuple[int, int], int] = collections.Counter()
    for row in reader:
        stats["rows"] += 1
        if None in row or any(v is None for v in row.values()):
            fail(f"row {stats['rows']}: wrong field count")
        for key in ("vitalperiodicid", "patientunitstayid", "observationoffset"):
            if not INT_RE.match(row[key]):
                fail(f"row {stats['rows']}: non-integer {key}={row[key]!r}")
        vpid = int(row["vitalperiodicid"])
        stay = int(row["patientunitstayid"])
        offset = int(row["observationoffset"])
        if vpid in seen_ids:
            fail(f"duplicate vitalperiodicid {vpid}")
        seen_ids.add(vpid)
        all_offsets[(stay, offset)] += 1
        token = row["sao2"]
        if token == "":
            stats["blank_sao2"] += 1
            continue
        if not SAO2_RE.match(token):
            fail(f"vitalperiodicid {vpid}: sao2 token {token!r} is not a plain integer")
        value = int(token)
        if value < VALUE_MIN or value > VALUE_MAX:
            fail(f"vitalperiodicid {vpid}: sao2 {value} outside {VALUE_MIN}..{VALUE_MAX}")
        stats["nonblank_sao2"] += 1
        if value == 0:
            stats["zero_sao2"] += 1
        slot = per_stay[stay]
        prev = slot.get(offset)
        if prev is None:
            slot[offset] = (vpid, value)
            continue
        # Duplicate (stay, offset) among non-blank sao2 rows: keep the row with
        # the smallest vitalperiodicid.
        stats["dup_offset_nonblank_dropped"] += 1
        if prev[1] != value:
            stats["dup_offset_nonblank_conflicting"] += 1
        if vpid < prev[0]:
            slot[offset] = (vpid, value)
    stats["dup_offset_any_rows_extra"] = sum(c - 1 for c in all_offsets.values() if c > 1)
    stats["stays_total"] = len({s for s, _ in all_offsets})
    stays = {stay: [slot[o][1] for o in sorted(slot)] for stay, slot in per_stay.items()}
    stats["stays_with_sao2"] = len(stays)
    return stays, dict(stats)


# --------------------------------------------------------------------------
# verify-side parser (manual split, independent of the csv module)
# --------------------------------------------------------------------------

def parse_verify(text: str) -> dict[int, bytes]:
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    head = lines[0].rstrip("\r").split(",")
    if head != HEADER:
        fail("verify: header mismatch")
    i_id, i_stay, i_off, i_val = (head.index(k) for k in
                                  ("vitalperiodicid", "patientunitstayid", "observationoffset", "sao2"))
    width = len(head)
    rows: dict[int, list[tuple[int, int, int]]] = collections.defaultdict(list)
    for n, line in enumerate(lines[1:], start=2):
        parts = line.rstrip("\r").split(",")
        if len(parts) != width:
            fail(f"verify: line {n} has {len(parts)} fields")
        tok = parts[i_val]
        if not tok:
            continue
        if not tok.isdigit() or not tok.isascii() or len(tok) > 3:
            fail(f"verify: line {n} sao2 {tok!r} not a plain integer")
        v = int(tok)
        if not 0 <= v <= 100:
            fail(f"verify: line {n} sao2 {v} out of range")
        rows[int(parts[i_stay])].append((int(parts[i_off]), int(parts[i_id]), v))
    out = {}
    for stay, items in rows.items():
        items.sort()
        vals = bytearray()
        last = None
        for off, _vid, v in items:
            if off == last:
                continue  # same offset, larger vitalperiodicid: dropped
            vals.append(v)
            last = off
        out[stay] = bytes(vals)
    return out


# --------------------------------------------------------------------------
# commands
# --------------------------------------------------------------------------

def cmd_check_download(args) -> None:
    p = paths(args)
    text = read_source_text(p["download"])
    stays, stats = parse_build(text)
    if stats["rows"] < 1_000_000:
        fail(f"only {stats['rows']} data rows; expected well over 1e6 for the full table")
    kept = sum(1 for v in stays.values() if len(v) >= MIN_VALUES_PER_STAY)
    if kept < 20:
        fail(f"only {kept} stays reach {MIN_VALUES_PER_STAY} sao2 values")
    print("check-download ok " + " ".join(f"{k}={stats[k]}" for k in sorted(stats))
          + f" qualifying_stays={kept}")


def cmd_build(args) -> None:
    p = paths(args)
    text = read_source_text(p["download"])
    stays, stats = parse_build(text)
    del text
    keep = sorted(s for s, v in stays.items() if len(v) >= MIN_VALUES_PER_STAY)
    excluded = sorted(s for s in stays if s not in set(keep))
    p["samples"].mkdir(parents=True, exist_ok=True)
    for old in p["samples"].glob("*.bin"):
        old.unlink()
    p["index"].parent.mkdir(parents=True, exist_ok=True)
    p["filtered"].mkdir(parents=True, exist_ok=True)
    rows = []
    for stay in keep:
        data = bytes(stays[stay])
        rel = Path("samples") / DATASET_ID / SERIES_ID / f"stay_{stay}.bin"
        (p["root"] / rel).write_bytes(data)
        rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": rel.as_posix(),
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": len(data),
            "value_count": len(data),
            "patientunitstayid": stay,
            "min": min(data),
            "max": max(data),
            "sha256": hashlib.sha256(data).hexdigest(),
        })
    with p["index"].open("w", encoding="utf-8") as handle:
        for r in rows:
            handle.write(json.dumps(r, sort_keys=True) + "\n")
    counts = sorted(r["value_count"] for r in rows)
    total = sum(counts)
    hist = collections.Counter()
    for stay in keep:
        hist.update(stays[stay])
    summary = dict(stats)
    summary.update({
        "min_values_per_stay": MIN_VALUES_PER_STAY,
        "samples": len(rows),
        "excluded_stays_below_threshold": len(excluded),
        "excluded_values": sum(len(stays[s]) for s in excluded),
        "total_values": total,
        "median_values": counts[len(counts) // 2] if counts else 0,
        "min_len": counts[0] if counts else 0,
        "max_len": counts[-1] if counts else 0,
        "kept_value_histogram": {str(k): hist[k] for k in sorted(hist)},
    })
    (p["filtered"] / "ingest_stats.json").write_text(json.dumps(summary, indent=1, sort_keys=True) + "\n",
                                                     encoding="utf-8")
    print("build ok " + " ".join(f"{k}={v}" for k, v in sorted(summary.items()) if k != "kept_value_histogram"))


def cmd_verify(args) -> None:
    p = paths(args)
    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    if len(manifest["series"]) != 1 or manifest["series"][0]["id"] != SERIES_ID:
        fail("manifest must declare exactly the one primary series")
    series = manifest["series"][0]
    res = [r for r in manifest["resources"] if r["id"] == "vitalperiodic_csv_gz"][0]
    if res["size_bytes"] != SRC_SIZE or res["sha256"] != SRC_SHA256:
        fail("manifest resource pin differs from script pin")
    expected = parse_verify(read_source_text(p["download"]))
    qualifying = {s: b for s, b in expected.items() if len(b) >= MIN_VALUES_PER_STAY}
    rows = [json.loads(x) for x in p["index"].read_text(encoding="utf-8").splitlines() if x.strip()]
    if sorted(r["patientunitstayid"] for r in rows) != sorted(qualifying):
        fail(f"index stays ({len(rows)}) differ from independently derived qualifying stays ({len(qualifying)})")
    on_disk = sorted(x.name for x in p["samples"].glob("*"))
    if on_disk != sorted(Path(r["sample_path"]).name for r in rows):
        fail("sample directory and index disagree")
    total = 0
    digests = set()
    counts = []
    dominated = []
    for r in rows:
        sample = (p["root"] / r["sample_path"]).read_bytes()
        stay = r["patientunitstayid"]
        if sample != qualifying[stay]:
            fail(f"stay {stay}: sample bytes differ from independent re-derivation")
        if Path(r["sample_path"]).name != f"stay_{stay}.bin":
            fail(f"stay {stay}: unexpected file name")
        for key, want in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "uint"),
                          ("bit_width", 8), ("endianness", "little"), ("element_size_bytes", 1),
                          ("sample_size_bytes", len(sample)), ("value_count", len(sample)),
                          ("min", min(sample)), ("max", max(sample)),
                          ("sha256", hashlib.sha256(sample).hexdigest())):
            if r.get(key) != want:
                fail(f"stay {stay}: index {key}={r.get(key)!r} expected {want!r}")
        if len(set(sample)) < 3:
            fail(f"stay {stay}: degenerate ({len(set(sample))} distinct values)")
        top = collections.Counter(sample).most_common(1)[0][1] / len(sample)
        if top >= 0.8:
            dominated.append((stay, round(top, 3)))
        if r["sha256"] in digests:
            fail(f"stay {stay}: duplicate sample content")
        digests.add(r["sha256"])
        counts.append(len(sample))
        total += len(sample)
    if series["sample_count"] != len(rows) or series["total_size_bytes"] != total:
        fail(f"manifest sample_count/total_size_bytes {series['sample_count']}/{series['total_size_bytes']} "
             f"!= realized {len(rows)}/{total}")
    counts.sort()
    median = counts[len(counts) // 2]
    if total < 10_000 or median < 1_000:
        fail(f"below floor values={total} median={median}")
    if len(dominated) > len(rows) // 10:
        fail(f"{len(dominated)} of {len(rows)} stays have one value >=80%")
    print(f"verify ok samples={len(rows)} values={total} bytes={total} median={median} "
          f"min_len={counts[0]} max_len={counts[-1]} stays_with_sao2={len(expected)} "
          f"dominated_ge80pct={len(dominated)} {dominated[:10]}")


def cmd_selftest(_args) -> None:
    h = ",".join(HEADER)
    pad = "," * (len(HEADER) - 5)  # trailing empty columns after sao2

    def row(vid, stay, off, val):
        return f"{vid},{stay},{off},,{val}{pad}"

    lines = [h,
             row(10, 7, 10, "97"), row(11, 8, 5, "100"), row(12, 7, 0, "99"),
             row(13, 7, 5, ""), row(14, 8, 0, "0"), row(9, 7, 10, "95"),  # dup offset 10: vid 9 wins
             row(15, 7, -5, "88"), row(16, 8, 5, "")]                      # blank at dup offset: ignored
    text = "\n".join(lines) + "\n"
    stays, stats = parse_build(text)
    assert stays == {7: [88, 99, 95], 8: [0, 100]}, stays
    assert stats["blank_sao2"] == 2 and stats["dup_offset_nonblank_dropped"] == 1, stats
    assert stats["dup_offset_nonblank_conflicting"] == 1 and stats["zero_sao2"] == 1, stats
    assert stats["dup_offset_any_rows_extra"] == 2, stats
    v = parse_verify(text)
    assert v == {7: bytes([88, 99, 95]), 8: bytes([0, 100])}, v
    assert parse_verify(text.replace("\n", "\r\n")) == v
    bad = {
        "decimal": row(20, 9, 0, "97.5"),
        "above": row(20, 9, 0, "101"),
        "negative": row(20, 9, 0, "-1"),
        "text": row(20, 9, 0, "NaN"),
        "short_row": "20,9,0,,97",
    }
    for name, line in bad.items():
        t = h + "\n" + line + "\n"
        for func in (parse_build, parse_verify):
            try:
                func(t)
            except RecipeError:
                continue
            raise AssertionError(f"selftest case {name} not rejected by {func.__name__}")
    try:
        parse_build(h + "\n" + row(1, 9, 0, "97") + "\n" + row(1, 9, 5, "96") + "\n")
        raise AssertionError("duplicate vitalperiodicid not rejected")
    except RecipeError:
        pass
    print("selftest ok")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["check-download", "build", "verify", "selftest"])
    parser.add_argument("--repo-root", default=".")
    parser.add_argument("--data-dir", default=".data")
    parser.add_argument("--manifest", default="")
    args = parser.parse_args()
    try:
        {"check-download": cmd_check_download, "build": cmd_build, "verify": cmd_verify,
         "selftest": cmd_selftest}[args.command](args)
    except RecipeError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
