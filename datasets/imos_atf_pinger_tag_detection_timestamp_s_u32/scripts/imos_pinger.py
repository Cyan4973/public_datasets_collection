#!/usr/bin/env python3
"""IMOS ATF PINGER-tag detection timestamps (UTC Unix seconds, uint32).

Pure standard library. Network I/O is done by download.sh / discover.sh with
curl; this module only parses local files.

Subcommands
  plan          <TagMetadata.txt> <listing.xml>...     print pinger_files.tsv derived from an S3 listing
  check-readme  <AA_README.txt>
  check-license <record>                               GeoNetwork ISO XML or AODN OGC-API JSON
  check-meta    <TagMetadata.txt>                      header + pinger_files.tsv == PINGER-only tags; u8 disjointness
  picks                                                print the selected CSVs (name, size, etag) for download
  check-csvs    <TagMetadata.txt> <dir>                header / field-count / transmitter checks of the picks
  build         --data-root DIR
  selftest                                             synthetic end-to-end build + verify
"""
from __future__ import annotations

import argparse
import calendar
import collections
import csv
import datetime as dt
import hashlib
import json
import re
import shutil
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

DATASET_ID = "imos_atf_pinger_tag_detection_timestamp_s_u32"
SERIES_ID = "detection_timestamp_s_u32"
HERE = Path(__file__).resolve().parent
PINGER_TSV = HERE / "pinger_files.tsv"
EXCLUDE_U8 = HERE / "exclude_u8_files.txt"
S3_PREFIX = "IMOS/AATAMS/acoustic_tagging/"
GN_UUID = "0ede6b3d-8635-472f-b91c-56a758b4e091"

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

# Selection parameters (pinned; see README).
MIN_FILE_BYTES = 130_000   # CSV object size floor (about 1,000 detection rows)
PICK_STRIDE = 2            # every 2nd qualifying CSV in sorted name order, starting at the first
KEEP_QC = ("1", "2")       # Detection_QC 1 = valid, 2 = likely valid; 3, 4 dropped
NO_SENSOR = ("NA", "")     # a pinger row carries no sensor reading
MIN_VALUES = 1000
MIN_DISTINCT = 100
FLAG_MIN_ROWS = 200        # receiver-level minute-lattice rule (see cmd_build PASS 1)
FLAG_MIN_SHARE = 0.10      # share of collapsed rows with seconds == 00; whole-second clocks sit near 1/60
TS_RE = re.compile(r"(\d{4})-(\d{2})-(\d{2}) (\d{2}):(\d{2}):(\d{2})")
FILE_RE = re.compile(r"(A[0-9]+-[0-9]+-[0-9]+)_([0-9]+)_([0-9]+)\.csv")
README_DOI_LINE = "This is a static dataset under a DOI: http://dx.doi.org/10.4225/69/5979810a7dd6f"
LICENSE_TITLE = "Creative Commons Attribution 4.0 International License"
DOI = "10.4225/69/5979810a7dd6f"
ACK = "Any users of IMOS data are required to clearly acknowledge the source of the material derived from IMOS"


def fail(msg: str) -> None:
    print(f"FATAL: {msg}", file=sys.stderr)
    raise SystemExit(1)


# ---------------------------------------------------------------- metadata & selection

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
    return rows


def now_utc() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def access_excluded(row: dict, now: str) -> str:
    if row["is_protected"] != "FALSE":
        return "is_protected"
    emb = row["embargo_date"]
    if emb != "NA":
        if not TS_RE.fullmatch(emb):
            return "embargo_unparsable"
        if emb > now:
            return "embargo_future"
    return ""


def tag_rows(meta: list[dict]) -> dict[tuple[str, str], list[dict]]:
    out = collections.defaultdict(list)
    for r in meta:
        out[(r["tag_id"], r["release_id"])].append(r)
    return out


def pinger_only(meta: list[dict], names, now: str) -> tuple[dict[str, list[dict]], collections.Counter]:
    """CSV name -> TagMetadata rows of its tag, for tags whose EVERY transmitter row is sensor_type 'PINGER'.

    A CSV is named after one transmitter of the tag but holds the detections
    of all of the tag's transmitter IDs, so the whole tag must be PINGER-only:
    a dual-ID tag with any sensor transmitter is excluded.
    """
    tags = tag_rows(meta)
    out = {}
    c = collections.Counter()
    for name in sorted(names):
        m = FILE_RE.fullmatch(name)
        if not m:
            c["name_unmatched"] += 1
            continue
        rows = tags.get((m.group(2), m.group(3)))
        if not rows or m.group(1) not in {r["transmitter_id"] for r in rows}:
            c["no_metadata"] += 1
            continue
        if {r["sensor_type"] for r in rows} != {"PINGER"}:
            c["tag_has_non_pinger_row"] += 1
            continue
        why = next((w for w in (access_excluded(r, now) for r in rows) if w), "")
        if why:
            c[why] += 1
            continue
        out[name] = rows
        c["pinger_only"] += 1
    return out, c


def read_tsv(path: Path) -> dict[str, tuple[int, str]]:
    out = {}
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if not line or line.startswith("#"):
            continue
        name, size, etag = line.split("\t")
        out[name] = (int(size), etag)
    return out


def read_exclusions(path: Path) -> set[str]:
    return {ln for ln in Path(path).read_text(encoding="utf-8").splitlines() if ln and not ln.startswith("#")}


def picks_from(pinger: dict[str, tuple[int, str]], exclude: set[str]) -> list[str]:
    """Deterministic pick: names >= MIN_FILE_BYTES, minus the u8 recipe's files, sorted, every PICK_STRIDE-th."""
    qual = sorted(n for n, (size, _) in pinger.items() if size >= MIN_FILE_BYTES and n not in exclude)
    return qual[::PICK_STRIDE]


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
    sel, stats = pinger_only(meta, objs, now_utc())
    print(f"# {DATASET_ID}: every PINGER-only per-tag CSV of the S3 listing (name, size_bytes, S3 ETag)")
    for name in sorted(sel):
        print(f"{name}\t{objs[name][0]}\t{objs[name][1]}")
    print(f"plan: {len(objs)} objects; {dict(sorted(stats.items()))}", file=sys.stderr)
    return 0


def cmd_check_readme(args) -> int:
    text = Path(args.path).read_text(encoding="utf-8")
    if README_DOI_LINE not in text or "2007" not in text or "2017" not in text:
        fail(f"{args.path}: static 2007-2017 release DOI statement not found")
    print(f"readme ok: static release DOI {DOI}")
    return 0


def cmd_check_license(args) -> int:
    """Accept either the GeoNetwork ISO XML record or the AODN portal OGC-API JSON of the same record."""
    raw = Path(args.path).read_bytes()
    text = raw.decode("utf-8", errors="replace")
    head = text.lstrip()[:200].lower()
    if head.startswith("<!doctype html") or head.startswith("<html") or "service temporarily unavailable" in text.lower():
        fail(f"{args.path}: HTML page instead of the metadata record (catalogue maintenance page?); retry later")
    if head.startswith("{"):
        try:
            doc = json.loads(text)
        except json.JSONDecodeError as exc:
            fail(f"{args.path}: invalid JSON ({exc})")
        props = doc.get("properties") or {}
        if doc.get("id") != GN_UUID:
            fail(f"{args.path}: OGC record id {doc.get('id')!r} != {GN_UUID}")
        if props.get("license") != LICENSE_TITLE:
            fail(f"{args.path}: OGC record license {props.get('license')!r}")
        cit = json.dumps(props.get("citation"))
        if ACK not in cit or DOI not in cit:
            fail(f"{args.path}: OGC record lacks the acknowledgement clause or the DOI")
        kind = "AODN OGC-API JSON"
    else:
        for s in (LICENSE_TITLE, DOI, ACK, GN_UUID):
            if s not in text:
                fail(f"{args.path}: license/DOI text {s!r} not found")
        kind = "GeoNetwork ISO XML"
    print(f"license ok ({kind}): CC BY 4.0 + IMOS acknowledgement + DOI in record {GN_UUID}")
    return 0


def cmd_check_meta(args) -> int:
    meta = read_meta(Path(args.meta))
    pinned = read_tsv(PINGER_TSV)
    sel, stats = pinger_only(meta, pinned, now_utc())
    if set(sel) != set(pinned):
        fail(f"pinger_files.tsv rows that are not PINGER-only tags: {sorted(set(pinned) - set(sel))[:5]}")
    for name, rows in sel.items():
        if len({r['transmitter_id'] for r in rows}) != len(rows):
            fail(f"{name}: duplicate transmitter rows in TagMetadata")
    exclude = read_exclusions(EXCLUDE_U8)
    overlap = exclude & set(pinned)
    if overlap:
        fail(f"u8 recipe files are PINGER-only?? {sorted(overlap)[:5]}")
    picks = picks_from(pinned, exclude)
    print(f"meta ok: {len(pinned)} PINGER-only CSVs pinned, {len(picks)} picked "
          f"({sum(pinned[n][0] for n in picks)} bytes); 0 overlap with the u8 recipe's {len(exclude)} files; {dict(stats)}")
    return 0


def cmd_picks(args) -> int:
    pinned = read_tsv(PINGER_TSV)
    for name in picks_from(pinned, read_exclusions(EXCLUDE_U8)):
        print(f"{name}\t{pinned[name][0]}\t{pinned[name][1]}")
    return 0


def cmd_check_csvs(args) -> int:
    meta = read_meta(Path(args.meta))
    pinned = read_tsv(PINGER_TSV)
    sel, _ = pinger_only(meta, pinned, now_utc())
    totals = collections.Counter()
    for name in picks_from(pinned, read_exclusions(EXCLUDE_U8)):
        allowed = {r["transmitter_id"] for r in sel[name]}
        with open(Path(args.dir) / name, encoding="utf-8", newline="") as fh:
            reader = csv.reader(fh, delimiter=";")
            if next(reader, None) != CSV_HEADER:
                fail(f"{name}: unexpected header")
            for n, rec in enumerate(reader, start=2):
                if len(rec) != len(CSV_HEADER):
                    fail(f"{name}:{n}: {len(rec)} fields")
                if not TS_RE.fullmatch(rec[COL["detection_timestamp"]]):
                    fail(f"{name}:{n}: bad timestamp {rec[COL['detection_timestamp']]!r}")
                totals["rows"] += 1
                if rec[0] not in allowed:
                    totals["foreign_transmitter_rows"] += 1
        totals["files"] += 1
    print(f"csvs ok: {dict(totals)}")
    return 0


# ---------------------------------------------------------------- build

def parse_ts(s: str) -> int:
    m = TS_RE.fullmatch(s)
    if not m:
        fail(f"unparsable detection_timestamp {s!r}")
    y, mo, d, h, mi, se = (int(g) for g in m.groups())
    t = calendar.timegm((y, mo, d, h, mi, se, 0, 0, 0))
    # round-trip guards against impossible dates such as 2014-02-30
    if dt.datetime.fromtimestamp(t, dt.timezone.utc).strftime("%Y-%m-%d %H:%M:%S") != s:
        fail(f"invalid calendar timestamp {s!r}")
    if not 0 < t < 2**32:
        fail(f"timestamp {s!r} outside uint32")
    return t


def extract(path: Path, allowed: set[str], flagged: frozenset[str] = frozenset()
            ) -> tuple[list[int], collections.Counter, dict[str, list[int]]]:
    """Kept detection seconds in stored file order (csv-module parser).

    Repeats of (transmitter_id, receiver_name, detection_timestamp) within the
    file are dropped, first occurrence in stored order wins: a Vemco receiver
    cannot decode the same transmitter ID twice within one second, so a repeat
    is a database join/upload artifact. Same-second rows from a different
    receiver are genuine multi-receiver ties and are kept.

    After the repeat collapse, every row of a receiver in `flagged` is dropped
    (rows_flagged_receiver). The third return value maps receiver_name to
    [n_rows, n_min]: the collapsed rows (before the flagged-receiver drop) and
    how many of them have seconds field "00"; pass 1 of cmd_build uses it.
    """
    c = collections.Counter()
    out: list[int] = []
    per_rx: dict[str, list[int]] = {}
    first_seen: dict[tuple[str, str, str], list[str]] = {}
    i_tx, i_rx, i_ts = COL["transmitter_id"], COL["receiver_name"], COL["detection_timestamp"]
    with open(path, encoding="utf-8", newline="") as fh:
        reader = csv.reader(fh, delimiter=";")
        if next(reader, None) != CSV_HEADER:
            fail(f"{path}: unexpected header")
        for rec in reader:
            if len(rec) != len(CSV_HEADER):
                fail(f"{path}: row with {len(rec)} fields")
            c["rows_in_file"] += 1
            if rec[COL["transmitter_id"]] not in allowed:
                c["rows_foreign_transmitter"] += 1
                continue
            if rec[COL["Detection_QC"]] not in KEEP_QC:
                c["rows_qc_rejected"] += 1
                continue
            if rec[COL["sensor_value"]] not in NO_SENSOR or rec[COL["sensor_unit"]] not in NO_SENSOR:
                c["rows_with_sensor_value"] += 1
            t = parse_ts(rec[i_ts])
            key = (rec[i_tx], rec[i_rx], rec[i_ts])
            prev = first_seen.get(key)
            if prev is not None:
                c["rows_exact_duplicate" if prev == rec else "rows_same_receiver_second"] += 1
                continue
            first_seen[key] = rec
            rx = per_rx.setdefault(rec[i_rx], [0, 0])
            rx[0] += 1
            if rec[i_ts].endswith(":00"):
                rx[1] += 1
            if rec[i_rx] in flagged:
                c["rows_flagged_receiver"] += 1
                continue
            if out:
                if t < out[-1]:
                    c["timestamp_decreases"] += 1
                elif t == out[-1]:
                    c["zero_gaps"] += 1
            out.append(t)
    c["rows_kept"] = len(out)
    return out, c, per_rx


def drop_reason(values: list[int], c: collections.Counter) -> str:
    if c["rows_with_sensor_value"]:
        return "sensor_value_present"
    if c["timestamp_decreases"]:
        return "non_monotonic"
    if len(values) < MIN_VALUES:
        return "under_min_values"
    if len(set(values)) < MIN_DISTINCT:
        return "few_distinct_values"
    return ""


def cmd_build(args) -> int:
    root = Path(args.data_root)
    dl = root / "downloads" / DATASET_ID
    pinned = read_tsv(Path(args.pinger_tsv))
    exclude = read_exclusions(Path(args.exclude))
    meta = read_meta(dl / "TagMetadata.txt")
    sel, stats = pinger_only(meta, pinned, now_utc())
    if set(sel) != set(pinned):
        fail("pinger_files.tsv no longer matches the PINGER-only tags of TagMetadata")
    picks = picks_from(pinned, exclude)
    print(f"selection: {len(pinned)} PINGER-only CSVs, {len(picks)} picked; {dict(stats)}")
    samples_dir = root / "samples" / DATASET_ID
    index_dir = root / "index" / DATASET_ID
    filt_dir = root / "filtered" / DATASET_ID
    for d in (samples_dir, index_dir, filt_dir):
        if d.exists():
            shutil.rmtree(d)
        d.mkdir(parents=True)
    (samples_dir / SERIES_ID).mkdir()

    # PASS 1: per-receiver minute-lattice audit over the collapsed rows of every
    # pick that is not dropped for sensor values (picks later dropped as
    # under_min_values still count). A receiver is FLAGGED when it has
    # >= FLAG_MIN_ROWS rows and >= FLAG_MIN_SHARE of them have seconds == 00
    # (an honest whole-second clock gives about 1/60). In this release the rule
    # flags VR2W-101775 (Mangrove Bay MBS6): from 2013-03 to 2014-05 it carries
    # a second, minute-truncated copy of each detection, sometimes shifted by
    # 1-5 min from the full-second copy, so its clock cannot be trusted.
    # Dropping only its ':00' rows would also remove its genuine second-00
    # detections and keep a possibly mis-corrected copy, so PASS 2 drops ALL
    # rows of a flagged receiver (both copies).
    rx_tot: dict[str, list[int]] = {}
    for name in picks:
        allowed = {r["transmitter_id"] for r in sel[name]}
        _, c, per_rx = extract(dl / "csv" / name, allowed)
        if c["rows_with_sensor_value"]:
            continue
        for rx, (n_rows, n_min) in per_rx.items():
            t = rx_tot.setdefault(rx, [0, 0])
            t[0] += n_rows
            t[1] += n_min
    flagged_info = {rx: {"n_rows": n, "n_min": m, "share_min": round(m / n, 4)}
                    for rx, (n, m) in sorted(rx_tot.items()) if n >= FLAG_MIN_ROWS and m / n >= FLAG_MIN_SHARE}
    flagged = frozenset(flagged_info)
    print(f"flagged receivers (n_rows >= {FLAG_MIN_ROWS}, seconds==00 share >= {FLAG_MIN_SHARE}): {flagged_info}")
    runner_up = sorted(((m / n, rx, n) for rx, (n, m) in rx_tot.items() if n >= FLAG_MIN_ROWS and rx not in flagged),
                       reverse=True)[:3]
    print("highest unflagged receivers: " + ", ".join(f"{rx} {s:.4f} ({n} rows)" for s, rx, n in runner_up))

    # PASS 2: same extraction, then drop the flagged receivers' rows.
    rows_out = []
    report = {"picked": len(picks), "flag_rule": {"min_rows": FLAG_MIN_ROWS, "min_share_seconds_00": FLAG_MIN_SHARE},
              "flagged_receivers": flagged_info, "deployments": []}
    agg = collections.Counter()
    for name in picks:
        meta_rows = sel[name]
        allowed = {r["transmitter_id"] for r in meta_rows}
        values, c, _ = extract(dl / "csv" / name, allowed, flagged)
        why = drop_reason(values, c)
        stem = name[:-4]
        report["deployments"].append({"source_csv": name, "values": len(values), "dropped": why,
                                      "rows_flagged_receiver": c.get("rows_flagged_receiver", 0), **dict(c)})
        agg["picks_rows_flagged_receiver"] += c.get("rows_flagged_receiver", 0)
        agg["picks_with_flagged_receiver"] += 1 if c.get("rows_flagged_receiver") else 0
        if why:
            agg[f"drop:{why}"] += 1
            print(f"drop {stem}: {why} values={len(values)} {dict(c)}")
            continue
        agg.update({k: v for k, v in c.items()})
        data = struct.pack(f"<{len(values)}I", *values)
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{stem}.bin"
        (root / rel).write_bytes(data)
        r0 = meta_rows[0]
        rows_out.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "uint", "bit_width": 32, "endianness": "little",
            "element_size_bytes": 4, "sample_size_bytes": len(data), "value_count": len(values),
            "sha256": hashlib.sha256(data).hexdigest(),
            "min": values[0], "max": values[-1], "distinct_values": len(set(values)),
            "source_csv": name, "transmitter_ids": sorted(allowed), "tag_id": r0["tag_id"],
            "release_id": r0["release_id"], "tag_model_name": r0["tag_model_name"],
            **{k: c.get(k, 0) for k in ("rows_in_file", "rows_foreign_transmitter", "rows_qc_rejected",
                                         "rows_exact_duplicate", "rows_same_receiver_second",
                                         "rows_flagged_receiver", "zero_gaps")},
        })
    with open(index_dir / "samples.jsonl", "w", encoding="utf-8") as fh:
        for row in rows_out:
            fh.write(json.dumps(row) + "\n")
    counts = sorted(r["value_count"] for r in rows_out)
    if not counts:
        fail("no samples built")
    n = len(counts)
    median = counts[n // 2] if n % 2 else (counts[n // 2 - 1] + counts[n // 2]) / 2
    report["summary"] = {"samples": n, "total_bytes": sum(r["sample_size_bytes"] for r in rows_out),
                         "total_values": sum(counts), "min_values": counts[0], "median_values": median,
                         "max_values": counts[-1], **dict(sorted(agg.items()))}
    print(f"summary: {report['summary']}")
    (filt_dir / "ingest_stats.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    return 0


# ---------------------------------------------------------------- self-test

def _synthetic(root: Path) -> tuple[Path, Path, dict]:
    import random
    rng = random.Random(11)
    dl = root / "downloads" / DATASET_ID
    (dl / "csv").mkdir(parents=True)

    def mrow(tx, tag, rel, typ="PINGER", protected="FALSE", embargo="NA"):
        vals = {k: "NA" for k in META_HEADER}
        vals.update(transmitter_id=tx, tag_id=tag, release_id=rel, embargo_date=embargo, is_protected=protected,
                    sensor_type=typ, tag_model_name="V13")
        return ";".join(vals[k] for k in META_HEADER)

    meta = [
        mrow("A69-1303-1", "11", "101"),                           # A good
        mrow("A69-1303-2", "12", "102"),                           # B good with noise rows and ties
        mrow("A69-1303-3", "13", "103"), mrow("A69-1303-4", "13", "103"),  # C dual-ID pinger: both IDs kept
        mrow("A69-1303-5", "15", "105"),                           # D decreasing timestamp -> non_monotonic
        mrow("A69-1303-6", "16", "106"),                           # E kept row with sensor value -> dropped
        mrow("A69-1303-7", "17", "107"),                           # F only QC 3/4 -> under_min_values
        mrow("A69-1303-8", "18", "108"), mrow("A69-1303-9", "18", "108", typ="PRESSURE"),  # dual with sensor: not pinger-only
        mrow("A69-1303-10", "20", "110", protected="TRUE"),
        mrow("A69-1303-11", "21", "111", embargo="2999-01-01 00:00:00"),
        mrow("A69-1303-12", "22", "112"),                          # small file (< MIN_FILE_BYTES): not picked
        mrow("A69-1303-13", "23", "113"),                          # skipped by the stride
        mrow("A69-1303-14", "24", "114"),                          # in the u8 exclusion list
    ]
    (dl / "TagMetadata.txt").write_text(";".join(META_HEADER) + "\n" + "\n".join(meta) + "\n", encoding="utf-8")

    def det(tx, t, qc="1", sv="NA", su="NA", rx="VR2W-1", st="St 1"):
        ts = dt.datetime.fromtimestamp(t, dt.timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        return ";".join([tx, "Inst", st, rx, ts, "153.1", "-27.5", sv, su,
                         "1", "1", "1", "1", "1", "1", "1", qc])

    def walk(n, t0):
        t, out = t0, []
        for _ in range(n):
            # non-60 jitter so ordinary synthetic receivers sit near the 1/60 seconds==00 share
            t += rng.choice([60, 90, 120, 150, 240, 3600, 86400]) + rng.randint(1, 59)
            out.append(t)
        return out

    files, expect = {}, {}
    a = walk(1500, 1_200_000_000)
    a[-1] = 2**32 - 7  # upper uint32 range must survive packing
    # VR2W-77: each detection twice, at t (never :00) and minute-truncated (every 7th shifted +60 s);
    # gaps >= 180 s keep all copies distinct. The receiver must be flagged and all its rows dropped.
    t77, a_rows = a[100], [(t, "VR2W-1") for t in a]
    for i in range(260):
        t77 += 180 + rng.randint(0, 600)
        t77 += 1 if t77 % 60 == 0 else 0
        a_rows += [(t77, "VR2W-77"), (t77 - t77 % 60 + (60 if i % 7 == 0 else 0), "VR2W-77")]
    a_rows.sort(key=lambda p: p[0])
    files["A69-1303-1_11_101.csv"] = [det("A69-1303-1", t, rx=rx) for t, rx in a_rows]
    expect["A69-1303-1_11_101"] = a
    b_rows, b_keep = [], []
    for i, t in enumerate(walk(1400, 1_300_000_000)):
        b_rows.append(det("A69-1303-2", t)); b_keep.append(t)
        if i == 5:
            b_rows.append(det("A69-1303-2", t))                                    # exact duplicate line: dropped
            b_rows.append(det("A69-1303-2", t, st="St 2"))                         # same receiver+second, other station: dropped
            b_rows.append(det("A69-1303-2", t, rx="VR2W-2")); b_keep.append(t)     # tie on a second receiver: kept
        if i == 9:
            b_rows.append(det("A69-1303-2", t + 1, qc="2")); b_keep.append(t + 1)  # likely valid: kept
            b_rows.append(det("A69-1303-2", t + 2, qc="3"))                        # dropped
            b_rows.append(det("A69-1303-2", t + 2, qc="4"))                        # dropped
            b_rows.append(det("A69-1303-99", t + 2))                               # foreign transmitter: dropped
    files["A69-1303-2_12_102.csv"] = b_rows
    expect["A69-1303-2_12_102"] = b_keep
    c = walk(2200, 1_250_000_000)
    files["A69-1303-3_13_103.csv"] = [det("A69-1303-3" if i % 3 else "A69-1303-4", t) for i, t in enumerate(c)]
    expect["A69-1303-3_13_103"] = c
    d = walk(1500, 1_250_000_000); d[700], d[701] = d[701], d[700]
    files["A69-1303-5_15_105.csv"] = [det("A69-1303-5", t) for t in d]
    e = walk(1500, 1_250_000_000)
    files["A69-1303-6_16_106.csv"] = [det("A69-1303-6", t, sv="-0.4" if i == 50 else "NA", su="m" if i == 50 else "NA")
                                      for i, t in enumerate(e)]
    # a minute-lattice receiver inside a sensor-dropped pick must NOT be flagged (pass 1 skips such picks)
    files["A69-1303-6_16_106.csv"] += [det("A69-1303-6", e[-1] + 60 * (k + 1) - e[-1] % 60, rx="VR2W-88") for k in range(250)]
    files["A69-1303-7_17_107.csv"] = [det("A69-1303-7", t, qc="3" if i % 2 else "4") for i, t in enumerate(walk(1500, 1_250_000_000))]
    for tx, tag, rel in (("A69-1303-8", "18", "108"), ("A69-1303-10", "20", "110"), ("A69-1303-11", "21", "111"),
                         ("A69-1303-13", "23", "113"), ("A69-1303-14", "24", "114")):
        files[f"{tx}_{tag}_{rel}.csv"] = [det(tx, t) for t in walk(1500, 1_250_000_000)]
    files["A69-1303-12_22_112.csv"] = [det("A69-1303-12", t) for t in walk(50, 1_250_000_000)]
    pinger_tsv, sizes = [], {}
    for name, rows in files.items():
        text = ";".join(CSV_HEADER) + "\n" + "\n".join(rows) + "\n"
        (dl / "csv" / name).write_text(text, encoding="utf-8")
        sizes[name] = len(text.encode())
        if name.split("_")[0] not in ("A69-1303-8", "A69-1303-10", "A69-1303-11"):
            pinger_tsv.append(f"{name}\t{sizes[name]}\t{hashlib.md5(text.encode()).hexdigest()}")
    ptsv = root / "pinger_files.tsv"
    ptsv.write_text("# synthetic\n" + "\n".join(sorted(pinger_tsv)) + "\n", encoding="utf-8")
    excl = root / "exclude.txt"
    excl.write_text("# synthetic\nA69-1303-14_24_114.csv\n", encoding="utf-8")
    return ptsv, excl, expect


def cmd_selftest(args) -> int:
    global MIN_FILE_BYTES, PICK_STRIDE
    base = Path(tempfile.mkdtemp(prefix=f"{DATASET_ID}_selftest_"))
    saved = MIN_FILE_BYTES
    try:
        root = base / "data"
        ptsv, excl, expect = _synthetic(root)
        MIN_FILE_BYTES = 20_000  # synthetic files are smaller than real ones
        meta = read_meta(root / "downloads" / DATASET_ID / "TagMetadata.txt")
        pinned = read_tsv(ptsv)
        sel, stats = pinger_only(meta, {**pinned, "A69-1303-8_18_108.csv": (0, ""), "A69-1303-10_20_110.csv": (0, ""),
                                        "A69-1303-11_21_111.csv": (0, "")}, now_utc())
        assert stats["tag_has_non_pinger_row"] == 1 and stats["is_protected"] == 1 and stats["embargo_future"] == 1, stats
        picks = picks_from(pinned, read_exclusions(excl))
        # sorted qualifying names: -13_, -1_, -2_, -3_, -5_, -6_, -7_ (-12 too small, -14 excluded) -> stride 2
        assert [p.split("_")[0] for p in picks] == ["A69-1303-13", "A69-1303-2", "A69-1303-5", "A69-1303-7"], picks
        # force the deliberate cases into the build by using stride 1 for the remainder of the test
        PICK_STRIDE = 1
        try:
            assert cmd_build(argparse.Namespace(data_root=str(root), pinger_tsv=str(ptsv), exclude=str(excl))) == 0
        finally:
            PICK_STRIDE = 2
        rows = [json.loads(x) for x in (root / "index" / DATASET_ID / "samples.jsonl").read_text().splitlines()]
        got = {Path(r["sample_path"]).stem: list(struct.unpack(f"<{r['value_count']}I", (root / r["sample_path"]).read_bytes()))
               for r in rows}
        for k, v in expect.items():
            assert got.get(k) == v, k
        assert set(got) == set(expect) | {"A69-1303-13_23_113"}, sorted(got)
        b = next(r for r in rows if r["source_csv"].startswith("A69-1303-2_"))
        assert b["rows_qc_rejected"] == 2 and b["rows_foreign_transmitter"] == 1 and b["zero_gaps"] == 1, b
        assert b["rows_exact_duplicate"] == 1 and b["rows_same_receiver_second"] == 1, b
        rep = json.loads((root / "filtered" / DATASET_ID / "ingest_stats.json").read_text())
        assert set(rep["flagged_receivers"]) == {"VR2W-77"}, rep["flagged_receivers"]
        assert rep["flagged_receivers"]["VR2W-77"]["n_rows"] == 520, rep["flagged_receivers"]
        a_row = next(r for r in rows if r["source_csv"].startswith("A69-1303-1_"))
        assert a_row["rows_flagged_receiver"] == 520 and a_row["value_count"] == len(expect["A69-1303-1_11_101"]), a_row
        assert all(r["rows_flagged_receiver"] == 0 for r in rows if r is not a_row), rows
        drops ={d["source_csv"].split("_")[0]: d["dropped"] for d in rep["deployments"] if d["dropped"]}
        assert drops == {"A69-1303-5": "non_monotonic", "A69-1303-6": "sensor_value_present",
                         "A69-1303-7": "under_min_values"}, drops
        verify = [sys.executable, "-I", str(HERE / "verify_imos_pinger.py"), "--data-root", str(root),
                  "--pinger-tsv", str(ptsv), "--exclude", str(excl), "--selftest"]
        res = subprocess.run(verify, capture_output=True, text=True)
        if res.returncode != 0:
            print(res.stdout, res.stderr)
            fail("verify rejected the synthetic build")
        victim = root / rows[0]["sample_path"]
        data = bytearray(victim.read_bytes()); data[9] ^= 1
        victim.write_bytes(bytes(data))
        res = subprocess.run(verify, capture_output=True, text=True)
        if res.returncode == 0:
            fail("verify accepted a corrupted sample")
        victim.write_bytes(bytes(data[:9]) + bytes([data[9] ^ 1]) + bytes(data[10:]))  # restore
        stats_path = root / "filtered" / DATASET_ID / "ingest_stats.json"
        rep["flagged_receivers"] = {}
        stats_path.write_text(json.dumps(rep), encoding="utf-8")
        res = subprocess.run(verify, capture_output=True, text=True)
        if res.returncode == 0 or "flagged receivers" not in res.stdout:
            fail("verify accepted a wrong flagged-receiver set")
        print("selftest ok: PINGER-only tag selection, access exclusion, size floor, u8 exclusion, stride, QC {1,2}, "
              "foreign rows, same-receiver repeats dropped, multi-receiver ties kept, minute-lattice receiver flagged and dropped "
              "(not from sensor-dropped picks), sensor-value and non-monotonic drops, uint32 packing, verify, corruption detection")
        return 0
    finally:
        MIN_FILE_BYTES = saved
        shutil.rmtree(base, ignore_errors=True)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("plan"); p.add_argument("meta"); p.add_argument("listing", nargs="+"); p.set_defaults(func=cmd_plan)
    p = sub.add_parser("check-readme"); p.add_argument("path"); p.set_defaults(func=cmd_check_readme)
    p = sub.add_parser("check-license"); p.add_argument("path"); p.set_defaults(func=cmd_check_license)
    p = sub.add_parser("check-meta"); p.add_argument("meta"); p.set_defaults(func=cmd_check_meta)
    p = sub.add_parser("picks"); p.set_defaults(func=cmd_picks)
    p = sub.add_parser("check-csvs"); p.add_argument("meta"); p.add_argument("dir"); p.set_defaults(func=cmd_check_csvs)
    p = sub.add_parser("build"); p.add_argument("--data-root", required=True)
    p.add_argument("--pinger-tsv", default=str(PINGER_TSV)); p.add_argument("--exclude", default=str(EXCLUDE_U8))
    p.set_defaults(func=cmd_build)
    p = sub.add_parser("selftest"); p.set_defaults(func=cmd_selftest)
    args = ap.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
