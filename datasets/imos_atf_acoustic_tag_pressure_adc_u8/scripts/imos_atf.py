#!/usr/bin/env python3
"""IMOS ATF acoustic-tag sensor ADC codes: discovery, download checks, build, self-test.

Pure standard library. Network I/O is done by download.sh / discover.sh with
curl; this module only parses local files.

Subcommands
  plan          <TagMetadata.txt> <listing.xml>...   print files.tsv derived from an S3 listing
  check-readme  <AA_README.txt>
  check-license <geonetwork.xml>
  check-meta    <TagMetadata.txt> <files.tsv>        header + selection == pinned file list
  check-csvs    <TagMetadata.txt> <files.tsv> <dir>  header / field-count / transmitter checks
  build         --data-root DIR [--files-tsv F]
  selftest                                           synthetic end-to-end build + verify
"""
from __future__ import annotations

import argparse
import collections
import csv
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

DATASET_ID = "imos_atf_acoustic_tag_pressure_adc_u8"
HERE = Path(__file__).resolve().parent
DEFAULT_FILES_TSV = HERE / "files.tsv"
S3_PREFIX = "IMOS/AATAMS/acoustic_tagging/"

META_HEADER = [
    "transmitter_id", "tag_id", "release_id", "tag_project_name", "scientific_name", "common_name",
    "embargo_date", "is_protected", "release_longitude", "release_latitude", "ReleaseDate",
    "sensor_slope", "sensor_intercept", "sensor_type", "sensor_unit", "tag_model_name",
    "tag_serial_number", "tag_expected_life_time_days", "tag_status", "sex", "measurement",
    "dual_sensor_tag",
]
CSV_HEADER = [
    "transmitter_id", "installation_name", "station_name", "receiver_name", "detection_timestamp",
    "longitude", "latitude", "sensor_value", "sensor_unit", "FDA_QC", "Velocity_QC", "Distance_QC",
    "DetectionDistribution_QC", "DistanceRelease_QC", "ReleaseDate_QC", "ReleaseLocation_QC",
    "Detection_QC",
]
COL = {name: i for i, name in enumerate(CSV_HEADER)}

# One primary series per (sensor type, calibration slope set). Slopes are
# compared as the exact TagMetadata strings; '0.303' is the 4-digit rounding of
# 0.3032 used for 4 rows. Other slopes (0.2198, 0.4397, 0.9097, 0.157, NA, ...)
# and combined types such as 'PRESSURE, PINGER' are excluded.
SERIES = {
    "pressure_adc_u8": {"sensor_type": "PRESSURE", "slopes": ("0.3032", "0.303")},
    "temperature_adc_u8": {"sensor_type": "TEMPERATURE", "slopes": ("0.1569",)},
}
KEEP_QC = ("1",)  # Detection_QC 1 = "valid"; 2 ("likely valid"), 3, 4 are dropped
MIN_VALUES = 1000
MIN_DISTINCT = 8
MAX_MODE_SHARE = 0.90
VALUE_RE = re.compile(r"[0-9]+")
FILE_RE = re.compile(r"(A[0-9]+-[0-9]+-[0-9]+)_([0-9]+)_([0-9]+)\.csv")
README_DOI_LINE = "This is a static dataset under a DOI: http://dx.doi.org/10.4225/69/5979810a7dd6f"
LICENSE_STRINGS = [
    "Creative Commons Attribution 4.0 International License",
    "10.4225/69/5979810a7dd6f",
    "Any users of IMOS data are required to clearly acknowledge the source of the material derived from IMOS",
]


def fail(msg: str) -> None:
    print(f"FATAL: {msg}", file=sys.stderr)
    raise SystemExit(1)


# ---------------------------------------------------------------- metadata

def read_meta(path: Path) -> list[dict]:
    with open(path, encoding="utf-8", newline="") as fh:
        reader = csv.reader(fh, delimiter=";")
        header = next(reader)
        if header != META_HEADER:
            fail(f"{path}: unexpected TagMetadata header {header}")
        rows = []
        for n, rec in enumerate(reader, start=2):
            if len(rec) != len(META_HEADER):
                fail(f"{path}:{n}: {len(rec)} fields, expected {len(META_HEADER)}")
            rows.append(dict(zip(META_HEADER, rec)))
    keys = collections.Counter((r["transmitter_id"], r["tag_id"], r["release_id"]) for r in rows)
    dups = [k for k, v in keys.items() if v > 1]
    if dups:
        fail(f"{path}: duplicate (transmitter_id, tag_id, release_id) rows: {dups[:3]}")
    return rows


def access_excluded(row: dict, now: str) -> str:
    """Return a reason when the row must be skipped for access reasons, else ''."""
    if row["is_protected"] != "FALSE":
        return "is_protected"
    emb = row["embargo_date"]
    if emb != "NA":
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}", emb):
            return "embargo_unparsable"
        if emb > now:
            return "embargo_future"
    return ""


def now_utc() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def select(meta: list[dict], available: set[str], now: str) -> tuple[dict, collections.Counter]:
    """Map series -> sorted list of (meta_row, csv_name).

    The static release has one CSV per (tag_id, release_id), named after ONE of
    the tag's transmitter IDs; a dual-sensor tag's file holds both siblings'
    detections. So the file is found by (tag_id, release_id) and the rows are
    later filtered on the selected transmitter_id.
    """
    tag_tx = collections.defaultdict(set)
    for r in meta:
        tag_tx[(r["tag_id"], r["release_id"])].add(r["transmitter_id"])
    by_tag = collections.defaultdict(list)
    for name in available:
        m = FILE_RE.fullmatch(name)
        if not m:
            continue
        key = (m.group(2), m.group(3))
        if m.group(1) in tag_tx.get(key, ()):
            by_tag[key].append(name)
    out = {}
    stats = collections.Counter()
    for sid, spec in SERIES.items():
        chosen = []
        for r in meta:
            if r["sensor_type"] != spec["sensor_type"] or r["sensor_slope"] not in spec["slopes"]:
                continue
            stats[f"{sid}:candidate_rows"] += 1
            why = access_excluded(r, now)
            if why:
                stats[f"{sid}:{why}"] += 1
                continue
            files = by_tag.get((r["tag_id"], r["release_id"]), [])
            if not files:
                stats[f"{sid}:no_csv"] += 1
                continue
            if len(files) > 1:
                fail(f"several CSVs for tag {r['tag_id']} release {r['release_id']}: {files}")
            chosen.append((r, files[0]))
            stats[f"{sid}:selected"] += 1
            own = files[0].split("_")[0] == r["transmitter_id"]
            stats[f"{sid}:{'own_file' if own else 'sibling_file'}"] += 1
        chosen.sort(key=lambda item: (item[0]["transmitter_id"], item[0]["tag_id"], item[0]["release_id"]))
        out[sid] = chosen
    return out, stats


def read_files_tsv(path: Path) -> dict[str, tuple[int, str]]:
    out = {}
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if not line or line.startswith("#"):
            continue
        name, size, etag = line.split("\t")
        out[name] = (int(size), etag)
    return out


def sample_name(row: dict) -> str:
    return f"{row['transmitter_id']}_{row['tag_id']}_{row['release_id']}"


# ---------------------------------------------------------------- subcommands: discovery & checks

def cmd_plan(args) -> int:
    meta = read_meta(Path(args.meta))
    objs = {}
    pat = re.compile(r"<Contents><Key>([^<]*)</Key><LastModified>[^<]*</LastModified><ETag>([^<]*)</ETag><Size>(\d+)</Size>")
    for xml in args.listing:
        for m in pat.finditer(Path(xml).read_text(encoding="utf-8")):
            key = m.group(1)
            if key.startswith(S3_PREFIX):
                objs[key[len(S3_PREFIX):]] = (int(m.group(3)), m.group(2).replace("&quot;", "").strip('"'))
    sel, stats = select(meta, set(objs), now_utc())
    names = sorted({name for items in sel.values() for _, name in items})
    print(f"# {DATASET_ID}: CSVs needed by the selected deployments (name, size_bytes, S3 ETag)")
    for name in names:
        size, etag = objs[name]
        print(f"{name}\t{size}\t{etag}")
    total = sum(objs[n][0] for n in names)
    print(f"plan: {len(names)} files, {total} bytes; {dict(sorted(stats.items()))}", file=sys.stderr)
    return 0


def cmd_check_readme(args) -> int:
    text = Path(args.path).read_text(encoding="utf-8")
    if README_DOI_LINE not in text:
        fail(f"{args.path}: DOI line not found")
    if "2007" not in text or "2017" not in text:
        fail(f"{args.path}: 2007-2017 static-release statement not found")
    print("readme ok: static release DOI 10.4225/69/5979810a7dd6f")
    return 0


def cmd_check_license(args) -> int:
    text = Path(args.path).read_text(encoding="utf-8")
    for s in LICENSE_STRINGS:
        if s not in text:
            fail(f"{args.path}: license/DOI text {s!r} not found")
    print("license ok: CC BY 4.0 + IMOS acknowledgement in GeoNetwork record 0ede6b3d-8635-472f-b91c-56a758b4e091")
    return 0


def cmd_check_meta(args) -> int:
    meta = read_meta(Path(args.meta))
    pinned = read_files_tsv(Path(args.files_tsv))
    sel, stats = select(meta, set(pinned), now_utc())
    needed = {name for items in sel.values() for _, name in items}
    if needed != set(pinned):
        fail(f"selection/pinned mismatch: missing {sorted(set(pinned) - needed)[:5]} extra {sorted(needed - set(pinned))[:5]}")
    for sid, items in sel.items():
        print(f"meta ok: {sid}: {len(items)} deployments")
    print(f"meta stats: {dict(sorted(stats.items()))}")
    return 0


def cmd_check_csvs(args) -> int:
    meta = read_meta(Path(args.meta))
    pinned = read_files_tsv(Path(args.files_tsv))
    sel, _ = select(meta, set(pinned), now_utc())
    targets = collections.defaultdict(set)
    for items in sel.values():
        for r, name in items:
            targets[name].add(r["transmitter_id"])
    tag_tx = collections.defaultdict(set)
    for r in meta:
        tag_tx[(r["tag_id"], r["release_id"])].add(r["transmitter_id"])
    totals = collections.Counter()
    for name in sorted(pinned):
        path = Path(args.dir) / name
        m = FILE_RE.fullmatch(name)
        allowed = tag_tx[(m.group(2), m.group(3))]
        c = collections.Counter()
        with open(path, encoding="utf-8", newline="") as fh:
            reader = csv.reader(fh, delimiter=";")
            header = next(reader, None)
            if header != CSV_HEADER:
                fail(f"{name}: unexpected header {header}")
            for n, rec in enumerate(reader, start=2):
                if len(rec) != len(CSV_HEADER):
                    fail(f"{name}:{n}: {len(rec)} fields")
                c["rows"] += 1
                if rec[0] not in allowed:
                    c["foreign_transmitter"] += 1
                if rec[0] in targets[name]:
                    c["target_rows"] += 1
                    if rec[COL["sensor_unit"]] == "ADC":
                        c["target_adc_rows"] += 1
        if c["foreign_transmitter"]:
            print(f"warn: {name}: {c['foreign_transmitter']} rows from transmitters outside the tag's metadata rows")
        if not c["target_adc_rows"]:
            print(f"note: {name}: no ADC rows for selected transmitter(s) {sorted(targets[name])}; build will drop it")
        totals.update(c)
        totals["files"] += 1
    print(f"csvs ok: {dict(totals)}")
    return 0


# ---------------------------------------------------------------- build

def extract(path: Path, transmitter_id: str) -> tuple[list[int], collections.Counter]:
    """Kept codes of one transmitter, in file order (csv-module parser)."""
    c = collections.Counter()
    values: list[int] = []
    seen: set[tuple[str, int]] = set()
    prev_ts = ""
    with open(path, encoding="utf-8", newline="") as fh:
        reader = csv.reader(fh, delimiter=";")
        if next(reader, None) != CSV_HEADER:
            fail(f"{path}: unexpected header")
        for rec in reader:
            if len(rec) != len(CSV_HEADER):
                fail(f"{path}: row with {len(rec)} fields")
            c["rows_in_file"] += 1
            if rec[COL["transmitter_id"]] != transmitter_id:
                c["rows_other_transmitter"] += 1
                continue
            c["rows_transmitter"] += 1
            if rec[COL["sensor_unit"]] != "ADC":
                c["rows_non_adc"] += 1
                continue
            raw = rec[COL["sensor_value"]]
            if not VALUE_RE.fullmatch(raw) or int(raw) > 255:
                c["rows_bad_value"] += 1
                continue
            if rec[COL["Detection_QC"]] not in KEEP_QC:
                c["rows_qc_rejected"] += 1
                continue
            v = int(raw)
            ts = rec[COL["detection_timestamp"]]
            if (ts, v) in seen:
                c["rows_duplicate_ts_value"] += 1
                continue
            seen.add((ts, v))
            if ts < prev_ts:
                c["timestamp_decreases"] += 1
            prev_ts = ts
            values.append(v)
    return values, c


def degeneracy(values: list[int]) -> str:
    if len(values) < MIN_VALUES:
        return "under_min_values"
    cnt = collections.Counter(values)
    if len(cnt) < MIN_DISTINCT:
        return "few_distinct_values"
    if cnt.most_common(1)[0][1] / len(values) > MAX_MODE_SHARE:
        return "mode_dominated"
    return ""


def cmd_build(args) -> int:
    root = Path(args.data_root)
    dl = root / "downloads" / DATASET_ID
    pinned = read_files_tsv(Path(args.files_tsv))
    meta = read_meta(dl / "TagMetadata.txt")
    sel, stats = select(meta, set(pinned), now_utc())
    print(f"selection: {dict(sorted(stats.items()))}")
    samples_root = root / "samples" / DATASET_ID
    index_dir = root / "index" / DATASET_ID
    filt_dir = root / "filtered" / DATASET_ID
    for d in (samples_root, index_dir, filt_dir):
        if d.exists():
            shutil.rmtree(d)
        d.mkdir(parents=True)
    index_rows = []
    report = {"selection_stats": dict(sorted(stats.items())), "deployments": []}
    for sid, items in sel.items():
        (samples_root / sid).mkdir()
        kept = 0
        for r, name in items:
            values, c = extract(dl / "csv" / name, r["transmitter_id"])
            why = degeneracy(values)
            entry = {"series_id": sid, "sample": sample_name(r), "source_csv": name, "values": len(values),
                     "dropped": why, **dict(c)}
            report["deployments"].append(entry)
            if why:
                print(f"drop {sid} {sample_name(r)} ({name}): {why} values={len(values)} {dict(c)}")
                continue
            data = bytes(values)
            rel = f"samples/{DATASET_ID}/{sid}/{sample_name(r)}.bin"
            (root / rel).write_bytes(data)
            cnt = collections.Counter(values)
            index_rows.append({
                "dataset_id": DATASET_ID, "series_id": sid, "sample_path": rel,
                "numeric_kind": "uint", "bit_width": 8, "endianness": "little",
                "element_size_bytes": 1, "sample_size_bytes": len(data), "value_count": len(values),
                "sha256": hashlib.sha256(data).hexdigest(),
                "min": min(values), "max": max(values), "distinct_values": len(cnt),
                "mode_share": round(cnt.most_common(1)[0][1] / len(values), 6),
                "transmitter_id": r["transmitter_id"], "tag_id": r["tag_id"], "release_id": r["release_id"],
                "source_csv": name, "sensor_type": r["sensor_type"], "sensor_slope": r["sensor_slope"],
                "sensor_intercept": r["sensor_intercept"], "tag_model_name": r["tag_model_name"],
                "tag_project_name": r["tag_project_name"], "common_name": r["common_name"],
                **{k: c.get(k, 0) for k in ("rows_in_file", "rows_other_transmitter", "rows_non_adc", "rows_bad_value",
                                            "rows_qc_rejected", "rows_duplicate_ts_value", "timestamp_decreases")},
            })
            kept += 1
        print(f"series {sid}: {kept} samples kept of {len(items)} selected deployments")
    with open(index_dir / "samples.jsonl", "w", encoding="utf-8") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=False) + "\n")
    summary = collections.defaultdict(lambda: {"samples": 0, "bytes": 0, "values": []})
    for row in index_rows:
        s = summary[row["series_id"]]
        s["samples"] += 1
        s["bytes"] += row["sample_size_bytes"]
        s["values"].append(row["value_count"])
    report["series"] = {}
    for sid, s in summary.items():
        vs = sorted(s["values"])
        report["series"][sid] = {"samples": s["samples"], "total_bytes": s["bytes"], "min_values": vs[0],
                                 "median_values": vs[len(vs) // 2] if len(vs) % 2 else (vs[len(vs) // 2 - 1] + vs[len(vs) // 2]) / 2,
                                 "max_values": vs[-1]}
        print(f"summary {sid}: {report['series'][sid]}")
    drops = collections.Counter(f"{d['series_id']}:{d['dropped']}" for d in report["deployments"] if d["dropped"])
    report["drops"] = dict(sorted(drops.items()))
    print(f"drops: {report['drops']}")
    (filt_dir / "ingest_stats.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    if not index_rows:
        fail("no samples built")
    return 0


# ---------------------------------------------------------------- self-test

def _synthetic(root: Path) -> tuple[Path, dict]:
    """Write a synthetic download tree and return (files.tsv path, expectations)."""
    import random
    rng = random.Random(7)
    dl = root / "downloads" / DATASET_ID
    dl.mkdir(parents=True)

    def mrow(tx, tag, rel, typ, slope, protected="FALSE", embargo="NA", dual="FALSE"):
        vals = {k: "NA" for k in META_HEADER}
        vals.update(transmitter_id=tx, tag_id=tag, release_id=rel, tag_project_name="Synthetic Reef",
                    common_name="Test Shark", embargo_date=embargo, is_protected=protected,
                    sensor_slope=slope, sensor_intercept="-1.2129", sensor_type=typ, sensor_unit="m",
                    tag_model_name="V16", dual_sensor_tag=dual)
        return ";".join(vals[k] for k in META_HEADER)

    meta = [
        mrow("A69-9002-1", "11", "101", "PRESSURE", "0.3032"),             # A: good, own file
        mrow("A69-9002-2", "12", "102", "PRESSURE", "0.303"),              # B: good, own file, with noise rows
        mrow("A69-9002-3", "13", "103", "TEMPERATURE", "0.1569", dual="TRUE"),  # C: temp, file named after it
        mrow("A69-9002-4", "13", "103", "PRESSURE", "0.3032", dual="TRUE"),     # D: pressure via sibling file
        mrow("A69-9002-5", "15", "105", "PRESSURE", "0.3032"),             # E: under 1000 values
        mrow("A69-9002-6", "16", "106", "PRESSURE", "0.3032"),             # F: constant
        mrow("A69-9002-7", "17", "107", "PRESSURE", "0.2198"),             # other slope, not selected
        mrow("A69-9002-8", "18", "108", "PRESSURE", "0.3032", protected="TRUE"),
        mrow("A69-9002-9", "19", "109", "PRESSURE", "0.3032", embargo="2999-01-01 00:00:00"),
        mrow("A69-9002-10", "20", "110", "PRESSURE, PINGER", "0.3032"),
        mrow("A69-9002-11", "21", "111", "TEMPERATURE", "0.1569"),          # G: no ADC rows at all
    ]
    (dl / "TagMetadata.txt").write_text(";".join(META_HEADER) + "\n" + "\n".join(meta) + "\n", encoding="utf-8")

    def det(tx, i, v, unit="ADC", qc="1", ts=None):
        ts = ts or (dt.datetime(2014, 1, 1) + dt.timedelta(minutes=3 * i)).strftime("%Y-%m-%d %H:%M:%S")
        return ";".join([tx, "Reef", "St 1", "VR2W-1", ts, "147.0", "-18.6", str(v), unit,
                         "1", "1", "1", "1", "1", "1", "1", qc])

    files = {}
    expect = {}
    a = [rng.randrange(0, 256) for _ in range(1500)]
    a[0], a[1] = 0, 255
    files["A69-9002-1_11_101.csv"] = [det("A69-9002-1", i, v) for i, v in enumerate(a)]
    expect[("pressure_adc_u8", "A69-9002-1_11_101")] = a
    b_rows, b_keep = [], []
    for i in range(1300):
        v = 40 + (i * 7) % 60
        b_rows.append(det("A69-9002-2", i, v))
        b_keep.append(v)
        if i == 10:
            b_rows.append(det("A69-9002-2", i, v))                         # exact (ts, value) repeat: dropped
        if i == 11:
            b_rows.append(det("A69-9002-2", i, v + 1))                     # same ts, other value: kept
            b_keep.append(v + 1)
        if i == 20:
            b_rows.append(det("A69-9002-2", i, "256"))                     # out of range
            b_rows.append(det("A69-9002-2", i, "12.5"))                    # not an integer
            b_rows.append(det("A69-9002-2", i, "NA"))
            b_rows.append(det("A69-9002-2", i, "33", unit="m"))            # converted unit
            b_rows.append(det("A69-9002-2", i, "34", qc="3"))              # likely invalid
            b_rows.append(det("A69-9002-2", i, "35", qc="4"))              # invalid
            b_rows.append(det("A69-9002-2", i, "36", qc="2"))              # likely valid: dropped (QC 1 only)
            b_rows.append(det("A69-9002-99", i, "37"))                     # foreign transmitter
    files["A69-9002-2_12_102.csv"] = b_rows
    expect[("pressure_adc_u8", "A69-9002-2_12_102")] = b_keep
    c_rows, c_keep, d_keep = [], [], []
    for i in range(2400):
        if i % 2:
            v = 100 + (i % 37)
            c_rows.append(det("A69-9002-3", i, v))
            c_keep.append(v)
        else:
            v = 5 + (i % 90)
            c_rows.append(det("A69-9002-4", i, v))
            d_keep.append(v)
    files["A69-9002-3_13_103.csv"] = c_rows
    expect[("temperature_adc_u8", "A69-9002-3_13_103")] = c_keep
    expect[("pressure_adc_u8", "A69-9002-4_13_103")] = d_keep
    files["A69-9002-5_15_105.csv"] = [det("A69-9002-5", i, i % 50) for i in range(999)]
    files["A69-9002-6_16_106.csv"] = [det("A69-9002-6", i, 17) for i in range(2000)]
    files["A69-9002-7_17_107.csv"] = [det("A69-9002-7", i, i % 50) for i in range(2000)]
    files["A69-9002-8_18_108.csv"] = [det("A69-9002-8", i, i % 50) for i in range(2000)]
    files["A69-9002-9_19_109.csv"] = [det("A69-9002-9", i, i % 50) for i in range(2000)]
    files["A69-9002-10_20_110.csv"] = [det("A69-9002-10", i, i % 50) for i in range(2000)]
    files["A69-9002-11_21_111.csv"] = [det("A69-9002-11", i, str(i % 50) + ".5", unit="degC") for i in range(2000)]
    selected = {"A69-9002-1_11_101.csv", "A69-9002-2_12_102.csv", "A69-9002-3_13_103.csv",
                "A69-9002-5_15_105.csv", "A69-9002-6_16_106.csv", "A69-9002-11_21_111.csv"}
    tsv = []
    for name, rows in files.items():
        text = ";".join(CSV_HEADER) + "\n" + "\n".join(rows) + "\n"
        (dl / "csv").mkdir(exist_ok=True)
        (dl / "csv" / name).write_text(text, encoding="utf-8")
        if name in selected:
            tsv.append(f"{name}\t{len(text.encode())}\t{hashlib.md5(text.encode()).hexdigest()}")
    files_tsv = root / "files.tsv"
    files_tsv.write_text("# synthetic\n" + "\n".join(sorted(tsv)) + "\n", encoding="utf-8")
    return files_tsv, expect


def cmd_selftest(args) -> int:
    base = Path(tempfile.mkdtemp(prefix=f"{DATASET_ID}_selftest_"))
    try:
        root = base / "data"
        files_tsv, expect = _synthetic(root)
        # plan/check-meta consistency on the synthetic tree
        meta = read_meta(root / "downloads" / DATASET_ID / "TagMetadata.txt")
        sel, stats = select(meta, set(read_files_tsv(files_tsv)), now_utc())
        assert stats["pressure_adc_u8:is_protected"] == 1, stats
        assert stats["pressure_adc_u8:embargo_future"] == 1, stats
        assert stats["pressure_adc_u8:sibling_file"] == 1, stats
        assert [sample_name(r) for r, _ in sel["temperature_adc_u8"]] == ["A69-9002-11_21_111", "A69-9002-3_13_103"]
        rc = cmd_build(argparse.Namespace(data_root=str(root), files_tsv=str(files_tsv)))
        assert rc == 0
        rows = [json.loads(line) for line in (root / "index" / DATASET_ID / "samples.jsonl").read_text().splitlines()]
        got = {(r["series_id"], Path(r["sample_path"]).stem): list((root / r["sample_path"]).read_bytes()) for r in rows}
        assert set(got) == set(expect), (sorted(got), sorted(expect))
        for key, vals in expect.items():
            assert got[key] == vals, key
        b = next(r for r in rows if r["transmitter_id"] == "A69-9002-2")
        assert b["rows_duplicate_ts_value"] == 1 and b["rows_bad_value"] == 3 and b["rows_non_adc"] == 1, b
        assert b["rows_qc_rejected"] == 3 and b["rows_other_transmitter"] == 1, b
        stats_json = json.loads((root / "filtered" / DATASET_ID / "ingest_stats.json").read_text())
        drops = {d["sample"]: d["dropped"] for d in stats_json["deployments"] if d["dropped"]}
        assert drops == {"A69-9002-5_15_105": "under_min_values", "A69-9002-6_16_106": "few_distinct_values",
                         "A69-9002-11_21_111": "under_min_values"}, drops
        verify = [sys.executable, "-I", str(HERE / "verify_imos_atf.py"), "--data-root", str(root),
                  "--files-tsv", str(files_tsv), "--selftest"]
        res = subprocess.run(verify, capture_output=True, text=True)
        if res.returncode != 0:
            print(res.stdout, res.stderr)
            fail("verify rejected the synthetic build")
        # corruption must be detected
        victim = root / rows[0]["sample_path"]
        data = bytearray(victim.read_bytes())
        data[5] ^= 1
        victim.write_bytes(bytes(data))
        res = subprocess.run(verify, capture_output=True, text=True)
        if res.returncode == 0:
            fail("verify accepted a corrupted sample")
        print("selftest ok: selection, sibling-file routing, row filters, duplicate policy, drops, verify, corruption detection")
        return 0
    finally:
        shutil.rmtree(base, ignore_errors=True)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("plan"); p.add_argument("meta"); p.add_argument("listing", nargs="+"); p.set_defaults(func=cmd_plan)
    p = sub.add_parser("check-readme"); p.add_argument("path"); p.set_defaults(func=cmd_check_readme)
    p = sub.add_parser("check-license"); p.add_argument("path"); p.set_defaults(func=cmd_check_license)
    p = sub.add_parser("check-meta"); p.add_argument("meta"); p.add_argument("files_tsv"); p.set_defaults(func=cmd_check_meta)
    p = sub.add_parser("check-csvs"); p.add_argument("meta"); p.add_argument("files_tsv"); p.add_argument("dir"); p.set_defaults(func=cmd_check_csvs)
    p = sub.add_parser("build"); p.add_argument("--data-root", required=True)
    p.add_argument("--files-tsv", default=str(DEFAULT_FILES_TSV)); p.set_defaults(func=cmd_build)
    p = sub.add_parser("selftest"); p.set_defaults(func=cmd_selftest)
    args = ap.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
