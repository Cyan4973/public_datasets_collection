#!/usr/bin/env python3
"""Bewick's swan GNSSlogGPRS collar accelerometry (Movebank move.1017) -> int8 codes.

Subcommands
  check-item <item.json> <bundles.json>   license, DOI and bitstream identity
  check-readme <README.txt>               CC0 terms + package identity
  check-ref <reference-data.csv>          reference-data schema and the 10 deployments
  check-acc <acceleration.csv>            full structural + lattice scan of the ACC table
  selftest                                synthetic end-to-end test of build + verify
  build  --data-root DIR                  emit samples + index
  verify --data-root DIR                  independent re-derivation and checks

Pure standard library. build parses with the csv module and maps each value
token to its code by float division + rounding + exact string round-trip;
verify parses every line with an independent split-based parser and maps
tokens through a precomputed 256-entry string table.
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
import sys
import tempfile
from array import array
from pathlib import Path

DATASET_ID = "movebank_bewick_swan_gnsslog_acc_raw_i8"
STUDY_NAME = "Biotelemetry of Bewick's swans"
TAXON = "Cygnus columbianus"
ITEM_UUID = "b5d3bdc9-f60b-413d-b92e-377d37dc994f"
DOI = "doi:10.5441/001/1.8ms7mm80"

BITSTREAMS = {
    # local name: (uuid, upstream name, size, md5)
    "acceleration.csv": ("9bf9bc58-f748-41bb-9af4-9c74990420de",
                         "Biotelemetry of Bewick's swans-acceleration.csv",
                         102168058, "b1feaec2453b9e968f915f48ce36239e"),
    "reference-data.csv": ("795ab2bd-755d-4627-8649-3a407ac83134",
                           "Biotelemetry of Bewick's swans-reference-data.csv",
                           1681, "d7e0a49cc1bc4bcf3125dceb061d3e5d"),
    "README.txt": ("32fe8527-8bc7-4b39-a221-947d2cefa0fc", "README.txt",
                   14197, "8f6fd1b87dcfa4610b9ca9ad6719e65f"),
}

ACC_HEADER = [
    "event-id", "visible", "timestamp", "acceleration-axes",
    "acceleration-sampling-frequency-per-axis", "accelerations-raw",
    "sensor-type", "individual-taxon-canonical-name", "tag-local-identifier",
    "individual-local-identifier", "study-name",
]
REF_HEADER = [
    "tag-id", "animal-id", "animal-taxon", "deploy-on-date", "deploy-off-date",
    "animal-taxon-detail", "attachment-type", "deployment-id", "duty-cycle",
    "manipulation-type", "tag-manufacturer-name", "tag-model", "tag-readout-method",
]
# animal-id -> tag-id, pinned from reference-data.csv
EXPECTED_SWANS = {
    "213E": "6213", "229E": "6229", "230E": "6230", "232E": "6232", "233E": "6233",
    "234E": "6234", "235E": "6235", "236E": "6236", "237E": "6237", "239E": "6239",
}
TAG_MAKER = "madebytheo"
TAG_MODEL = "GNSSlogGPRS v2.5"

# collected regime
AXES = "XYZ"
FREQ = "20.0"
VALUES_PER_BURST = 120          # 40 samples per axis x 3 axes, XYZ interleaved
LSB_G = 0.0234375               # 6 g / 256
CODE_MIN, CODE_MAX = -128, 127

# emitted series: (series_id, axis offset within the XYZ frame)
SERIES = [("swan_collar_acc_x_i8", 0), ("swan_collar_acc_z_i8", 2)]

TS_RE = re.compile(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d{3}")
TOKEN_RE = re.compile(r"-?\d\.\d{3}")
MAX_DROP_FRACTION = 0.01        # rows outside the collected regime (then dropped)
MIN_VALUES = 1000               # per-sample floor (every swan must clear it)
MIN_DISTINCT = 32
MAX_MODE_SHARE = 0.5
FLOOR_VALUES = 10_000
FLOOR_MEDIAN = 1_000


def log(msg: str) -> None:
    print(msg, flush=True)


class Fatal(Exception):
    pass


def fail(msg: str) -> "NoReturn":  # type: ignore[name-defined]
    raise Fatal(msg)


def file_digest(path: Path, algo: str) -> str:
    h = hashlib.new(algo)
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# --------------------------------------------------------------------------
# token -> code (build path: arithmetic + exact string round-trip)
# --------------------------------------------------------------------------

def format_code(code: int) -> str:
    s = format(code * LSB_G, ".3f")
    return "0.000" if s == "-0.000" else s


def token_to_code(tok: str) -> int:
    """Exact inverse of the source's 3-decimal g rendering of an int8 code."""
    if not TOKEN_RE.fullmatch(tok):
        fail(f"malformed acceleration token {tok!r}")
    norm = "0.000" if tok == "-0.000" else tok
    code = round(float(norm) / LSB_G)
    if not CODE_MIN <= code <= CODE_MAX:
        fail(f"token {tok!r} -> code {code} outside int8 range")
    if format_code(code) != norm:
        fail(f"token {tok!r} is off the 6g/256 lattice (nearest code {code} renders {format_code(code)!r})")
    return code


# --------------------------------------------------------------------------
# reference data
# --------------------------------------------------------------------------

def load_ref(path: Path, expected: dict[str, str] = EXPECTED_SWANS) -> dict[str, dict]:
    with open(path, newline="", encoding="utf-8") as f:
        reader = csv.reader(f)
        header = next(reader)
        if header != REF_HEADER:
            fail(f"reference header mismatch: {header}")
        rows = {}
        for i, rec in enumerate(reader, start=1):
            if len(rec) != len(REF_HEADER):
                fail(f"reference row {i}: {len(rec)} fields")
            row = dict(zip(REF_HEADER, rec))
            if row["animal-taxon"] != TAXON or row["animal-taxon-detail"] != "ssp. bewickii":
                fail(f"reference row {i}: taxon {row['animal-taxon']} {row['animal-taxon-detail']}")
            if row["tag-manufacturer-name"] != TAG_MAKER or row["tag-model"] != TAG_MODEL:
                fail(f"reference row {i}: tag {row['tag-manufacturer-name']} {row['tag-model']}")
            if row["attachment-type"] != "collar":
                fail(f"reference row {i}: attachment {row['attachment-type']}")
            if row["animal-id"] in rows:
                fail(f"duplicate animal-id {row['animal-id']}")
            rows[row["animal-id"]] = row
    got = {a: r["tag-id"] for a, r in rows.items()}
    if got != expected:
        fail(f"reference deployments {got} != pinned {expected}")
    return rows


# --------------------------------------------------------------------------
# build-side parse (csv module)
# --------------------------------------------------------------------------

def classify_row(row: list[str]) -> str | None:
    """Return a drop reason for rows outside the collected regime, else None.
    Structural problems (field count, unknown identity, bad timestamp) are fatal."""
    if row[1] != "true":
        return "visible_false"
    if row[6] != "acceleration":
        return "sensor_type_other"
    if row[3] != AXES:
        return "axes_not_xyz"
    if row[4] != FREQ:
        return "freq_not_20"
    n = len(row[5].split(" ")) if row[5] else 0
    if n != VALUES_PER_BURST:
        return "burst_len_not_120"
    return None


def parse_acc_build(path: Path, expected: dict[str, str]) -> tuple[dict, dict]:
    """Return ({animal: [(ts, eid, burst_codes array('b'))...]}, stats)."""
    bursts: dict[str, list] = {a: [] for a in expected}
    drops = {a: collections.Counter() for a in expected}
    rows_total = collections.Counter()
    eids = set()
    stored_order_ok = {a: True for a in expected}
    last_key: dict[str, tuple] = {}
    with open(path, newline="", encoding="utf-8") as f:
        reader = csv.reader(f)
        header = next(reader)
        if header != ACC_HEADER:
            fail(f"acceleration header mismatch: {header}")
        for lineno, row in enumerate(reader, start=2):
            if len(row) != len(ACC_HEADER):
                fail(f"line {lineno}: {len(row)} fields")
            animal = row[9]
            if animal not in expected:
                fail(f"line {lineno}: unknown individual {animal!r}")
            if row[8] != expected[animal]:
                fail(f"line {lineno}: tag {row[8]} != {expected[animal]} for {animal}")
            if row[10] != STUDY_NAME or row[7] != TAXON:
                fail(f"line {lineno}: study/taxon {row[10]!r} {row[7]!r}")
            if not TS_RE.fullmatch(row[2]):
                fail(f"line {lineno}: bad timestamp {row[2]!r}")
            if not row[0].isdigit():
                fail(f"line {lineno}: bad event-id {row[0]!r}")
            eid = int(row[0])
            if eid in eids:
                fail(f"line {lineno}: repeated event-id {eid}")
            eids.add(eid)
            rows_total[animal] += 1
            reason = classify_row(row)
            if reason:
                drops[animal][reason] += 1
                continue
            codes = array("b", (token_to_code(t) for t in row[5].split(" ")))
            key = (row[2], eid)
            if animal in last_key and key < last_key[animal]:
                stored_order_ok[animal] = False
            last_key[animal] = key
            bursts[animal].append((row[2], eid, codes))
    return bursts, {"rows": rows_total, "drops": drops, "stored_order_ok": stored_order_ok}


def order_and_dedup(blist: list) -> tuple[list, int, int]:
    """Sort by (timestamp, event-id); drop byte-identical repeats at one timestamp
    (counted); keep distinct bursts sharing a timestamp in event-id order (counted)."""
    blist = sorted(blist, key=lambda b: (b[0], b[1]))
    out = []
    ident = same_ts = 0
    for b in blist:
        if out and out[-1][0] == b[0]:
            if out[-1][2] == b[2]:
                ident += 1
                continue
            same_ts += 1
        out.append(b)
    return out, ident, same_ts


def ts_seconds(s: str) -> float:
    try:
        return dt.datetime.strptime(s, "%Y-%m-%d %H:%M:%S.%f").replace(tzinfo=dt.timezone.utc).timestamp()
    except ValueError:
        fail(f"invalid timestamp {s!r}")


def series_stats(data: bytes) -> dict:
    vals = array("b", data)
    cnt = collections.Counter(vals)
    mode, mode_n = cnt.most_common(1)[0]
    return {"min": min(vals), "max": max(vals), "distinct": len(cnt),
            "mode": mode, "mode_share": round(mode_n / len(vals), 6),
            "clip_lo": cnt.get(CODE_MIN, 0), "clip_hi": cnt.get(CODE_MAX, 0)}


def check_series(name: str, n: int, st: dict) -> None:
    if n < MIN_VALUES:
        fail(f"{name}: {n} values below per-sample floor {MIN_VALUES}")
    if st["min"] == st["max"]:
        fail(f"{name}: constant series")
    if st["distinct"] < MIN_DISTINCT:
        fail(f"{name}: only {st['distinct']} distinct codes")
    if st["mode_share"] > MAX_MODE_SHARE:
        fail(f"{name}: mode {st['mode']} holds {st['mode_share']:.3f} of values")


def build(data_root: Path, downloads: Path | None = None,
          expected: dict[str, str] = EXPECTED_SWANS, min_values: int = MIN_VALUES) -> dict:
    global MIN_VALUES
    MIN_VALUES = min_values
    dl = downloads or data_root / "downloads" / DATASET_ID
    load_ref(dl / "reference-data.csv", expected)
    bursts, st = parse_acc_build(dl / "acceleration.csv", expected)
    total_rows = sum(st["rows"].values())
    total_drop = sum(sum(c.values()) for c in st["drops"].values())
    if total_rows == 0:
        fail("acceleration table has no rows")
    if total_drop > MAX_DROP_FRACTION * total_rows:
        fail(f"{total_drop} of {total_rows} rows outside the collected regime (> {MAX_DROP_FRACTION:.0%})")

    samples_root = data_root / "samples" / DATASET_ID
    index_dir = data_root / "index" / DATASET_ID
    filt_dir = data_root / "filtered" / DATASET_ID
    for d in (samples_root, index_dir):
        if d.exists():
            shutil.rmtree(d)
    for sid, _ in SERIES:
        (samples_root / sid).mkdir(parents=True, exist_ok=True)
    index_dir.mkdir(parents=True, exist_ok=True)
    filt_dir.mkdir(parents=True, exist_ok=True)

    index_rows = []
    per_swan = {}
    for animal in sorted(expected):
        blist, ident, same_ts = order_and_dedup(bursts[animal])
        if not blist:
            fail(f"swan {animal}: no kept bursts")
        steps = [round(ts_seconds(b[0]) - ts_seconds(a[0])) for a, b in zip(blist, blist[1:])]
        off15 = sum(1 for s in steps if s != 900)
        per_swan[animal] = {
            "tag_id": expected[animal], "rows": st["rows"][animal],
            "dropped": dict(st["drops"][animal]), "identical_duplicates_dropped": ident,
            "distinct_same_timestamp_kept": same_ts, "bursts_kept": len(blist),
            "stored_order_was_sorted": st["stored_order_ok"][animal],
            "first_timestamp": blist[0][0], "last_timestamp": blist[-1][0],
            "steps_not_15min": off15,
        }
        log(f"swan {animal} tag {expected[animal]}: rows={st['rows'][animal]} "
            f"dropped={dict(st['drops'][animal])} ident_dup={ident} same_ts={same_ts} "
            f"kept={len(blist)} {blist[0][0]} .. {blist[-1][0]} steps!=15min={off15} "
            f"stored_sorted={st['stored_order_ok'][animal]}")
        for sid, off in SERIES:
            out = array("b")
            for b in blist:
                out.extend(b[2][off::3])
            data = out.tobytes()   # int8: byte order irrelevant
            sst = series_stats(data)
            check_series(f"{sid}/{animal}", len(out), sst)
            rel = f"samples/{DATASET_ID}/{sid}/{animal}.bin"
            (data_root / rel).write_bytes(data)
            index_rows.append({
                "dataset_id": DATASET_ID, "series_id": sid, "sample_path": rel,
                "numeric_kind": "int", "bit_width": 8, "endianness": "little",
                "element_size_bytes": 1, "sample_size_bytes": len(data), "value_count": len(out),
                "individual_local_identifier": animal, "tag_local_identifier": expected[animal],
                "burst_count": len(blist), "first_timestamp": blist[0][0], "last_timestamp": blist[-1][0],
                "min": sst["min"], "max": sst["max"], "distinct_codes": sst["distinct"],
                "clip_lo_count": sst["clip_lo"], "clip_hi_count": sst["clip_hi"],
                "sha256": hashlib.sha256(data).hexdigest(),
            })
            log(f"  {sid}: values={len(out)} min={sst['min']} max={sst['max']} distinct={sst['distinct']} "
                f"mode={sst['mode']}({sst['mode_share']:.3f}) clip={sst['clip_lo']}/{sst['clip_hi']}")
    with open(index_dir / "samples.jsonl", "w", encoding="utf-8") as f:
        for r in index_rows:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    summary = {}
    for sid, _ in SERIES:
        rows = [r for r in index_rows if r["series_id"] == sid]
        vc = sorted(r["value_count"] for r in rows)
        summary[sid] = {"samples": len(rows), "values": sum(vc), "bytes": sum(r["sample_size_bytes"] for r in rows),
                        "min_values": vc[0], "median_values": (vc[(len(vc) - 1) // 2] + vc[len(vc) // 2]) / 2,
                        "max_values": vc[-1]}
    stats = {"total_rows": total_rows, "total_dropped": total_drop, "per_swan": per_swan, "series": summary,
             "aggregate_sha256": hashlib.sha256("".join(r["sha256"] for r in index_rows).encode()).hexdigest()}
    (filt_dir / "ingest_stats.json").write_text(json.dumps(stats, indent=1, sort_keys=True), encoding="utf-8")
    log(f"build summary: rows={total_rows} dropped={total_drop} series={json.dumps(summary)}")
    log(f"aggregate_sha256={stats['aggregate_sha256']}")
    return stats


# --------------------------------------------------------------------------
# verify-side (independent split parser + string lookup table)
# --------------------------------------------------------------------------

def lookup_table() -> dict[str, int]:
    table = {}
    for c in range(CODE_MIN, CODE_MAX + 1):
        g = c * 3 / 128.0          # same exact binary value as c * 0.0234375
        s = "%.3f" % g
        if s == "-0.000":
            s = "0.000"
        if s in table:
            raise Fatal(f"lookup collision {s}")
        table[s] = c
    table["-0.000"] = 0
    return table


def verify(data_root: Path, downloads: Path | None = None,
           expected: dict[str, str] = EXPECTED_SWANS, min_values: int = MIN_VALUES) -> dict:
    dl = downloads or data_root / "downloads" / DATASET_ID
    table = lookup_table()
    # reference re-check (split-based)
    lines = (dl / "reference-data.csv").read_text(encoding="utf-8").splitlines()
    if lines[0].split(",") != REF_HEADER:
        fail("verify: reference header mismatch")
    ref = {}
    for ln in lines[1:]:
        p = ln.split(",")
        if len(p) != len(REF_HEADER) or p[10] != TAG_MAKER or p[11] != TAG_MODEL:
            fail(f"verify: bad reference row {ln!r}")
        ref[p[1]] = p[0]
    if ref != expected:
        fail(f"verify: reference {ref} != {expected}")

    per: dict[str, list] = {a: [] for a in expected}
    rows_total = 0
    dropped = 0
    seen_eid = set()
    with open(dl / "acceleration.csv", "rb") as f:
        head = f.readline().decode("utf-8").rstrip("\r\n")
        if head.split(",") != ACC_HEADER:
            fail("verify: acceleration header mismatch")
        for raw in f:
            line = raw.decode("utf-8").rstrip("\r\n")
            if not line:
                continue
            p = line.split(",")
            if len(p) != 11:
                fail(f"verify: {len(p)} comma fields in {line[:80]!r}")
            p = [x[1:-1] if len(x) >= 2 and x[0] == '"' and x[-1] == '"' else x for x in p]
            eid, vis, ts, axes, freq, burst, sensor, taxon, tag, animal, study = p
            if animal not in expected or tag != expected[animal] or study != STUDY_NAME or taxon != TAXON:
                fail(f"verify: identity mismatch in event {eid}")
            if eid in seen_eid:
                fail(f"verify: repeated event-id {eid}")
            seen_eid.add(eid)
            rows_total += 1
            toks = burst.split(" ")
            if vis != "true" or sensor != "acceleration" or axes != AXES or freq != FREQ or len(toks) != VALUES_PER_BURST:
                dropped += 1
                continue
            try:
                codes = bytes((table[t] & 0xFF) for t in toks)
            except KeyError as e:
                fail(f"verify: event {eid} token {e} off lattice")
            per[animal].append((ts, int(eid), codes))
    if dropped > MAX_DROP_FRACTION * rows_total:
        fail(f"verify: {dropped}/{rows_total} rows dropped")

    idx_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    idx = [json.loads(l) for l in idx_path.read_text(encoding="utf-8").splitlines() if l.strip()]
    by_key = {(r["series_id"], r["individual_local_identifier"]): r for r in idx}
    if len(by_key) != len(idx) or len(idx) != len(SERIES) * len(expected):
        fail(f"verify: index has {len(idx)} rows, expected {len(SERIES) * len(expected)}")
    on_disk = sorted(str(p.relative_to(data_root)) for p in (data_root / "samples" / DATASET_ID).rglob("*") if p.is_file())
    if on_disk != sorted(r["sample_path"] for r in idx):
        fail("verify: sample files on disk differ from index")
    totals = collections.Counter()
    counts = collections.defaultdict(list)
    for animal in sorted(expected):
        bl = sorted(per[animal], key=lambda b: (b[0], b[1]))
        kept = []
        for b in bl:
            if kept and kept[-1][0] == b[0] and kept[-1][2] == b[2]:
                continue
            kept.append(b)
        for sid, off in SERIES:
            expect = b"".join(b[2][off::3] for b in kept)
            r = by_key.get((sid, animal))
            if r is None:
                fail(f"verify: missing index row {sid}/{animal}")
            got = (data_root / r["sample_path"]).read_bytes()
            if got != expect:
                fail(f"verify: {sid}/{animal} bytes differ from re-derivation")
            vals = [v - 256 if v > 127 else v for v in got]
            cnt = collections.Counter(vals)
            want = {"dataset_id": DATASET_ID, "numeric_kind": "int", "bit_width": 8, "endianness": "little",
                    "element_size_bytes": 1, "sample_size_bytes": len(got), "value_count": len(got),
                    "tag_local_identifier": expected[animal], "burst_count": len(kept),
                    "min": min(vals), "max": max(vals), "distinct_codes": len(cnt),
                    "clip_lo_count": cnt.get(CODE_MIN, 0), "clip_hi_count": cnt.get(CODE_MAX, 0),
                    "sha256": hashlib.sha256(got).hexdigest(),
                    "sample_path": f"samples/{DATASET_ID}/{sid}/{animal}.bin"}
            for k, v in want.items():
                if r.get(k) != v:
                    fail(f"verify: {sid}/{animal} index {k}={r.get(k)!r} != {v!r}")
            if len(got) % (VALUES_PER_BURST // 3):
                fail(f"verify: {sid}/{animal} length not a multiple of 40")
            if len(got) < min_values or len(cnt) < MIN_DISTINCT or cnt.most_common(1)[0][1] / len(got) > MAX_MODE_SHARE:
                fail(f"verify: {sid}/{animal} degenerate or below floor")
            totals[sid] += len(got)
            counts[sid].append(len(got))
            log(f"verify ok {sid}/{animal}: values={len(got)} min={min(vals)} max={max(vals)} distinct={len(cnt)}")
    # the two axes must not be the same stream
    for animal in expected:
        a = (data_root / by_key[(SERIES[0][0], animal)]["sample_path"]).read_bytes()
        b = (data_root / by_key[(SERIES[1][0], animal)]["sample_path"]).read_bytes()
        if a == b:
            fail(f"verify: X and Z identical for {animal}")
    all_counts = sorted(c for v in counts.values() for c in v)
    total = sum(all_counts)
    median = (all_counts[(len(all_counts) - 1) // 2] + all_counts[len(all_counts) // 2]) / 2
    if total < FLOOR_VALUES or median < FLOOR_MEDIAN:
        fail(f"verify: floors not met total={total} median={median}")
    log(f"verify summary: rows={rows_total} dropped={dropped} samples={len(idx)} values={total} "
        f"median={median} per_series={dict(totals)}")
    return {"total": total, "median": median}


# --------------------------------------------------------------------------
# download-time checks
# --------------------------------------------------------------------------

def cmd_check_item(item_path: Path, bundles_path: Path) -> None:
    item = json.loads(item_path.read_text(encoding="utf-8"))
    if item.get("uuid") != ITEM_UUID:
        fail(f"item uuid {item.get('uuid')}")
    md = item.get("metadata", {})
    rights = [v["value"] for v in md.get("dc.rights", [])]
    rights_uri = [v["value"] for v in md.get("dc.rights.uri", [])]
    doi = [v["value"] for v in md.get("dc.identifier.doi", [])]
    if rights != ["CC0 1.0 Universal"]:
        fail(f"dc.rights is {rights}")
    if not any("publicdomain/zero/1.0" in u for u in rights_uri):
        fail(f"dc.rights.uri is {rights_uri}")
    if doi != [DOI]:
        fail(f"DOI is {doi}")
    bundles = json.loads(bundles_path.read_text(encoding="utf-8"))
    seen = {}
    for b in bundles["_embedded"]["bundles"]:
        if b.get("name") != "ORIGINAL":
            continue
        for s in b["_embedded"]["bitstreams"]["_embedded"]["bitstreams"]:
            seen[s["uuid"]] = (s["name"], s["sizeBytes"], s["checkSum"]["value"], s["checkSum"]["checkSumAlgorithm"])
    for local, (uuid, name, size, md5) in BITSTREAMS.items():
        got = seen.get(uuid)
        if got != (name, size, md5, "MD5"):
            fail(f"bitstream {local} ({uuid}) listing {got} != pinned {(name, size, md5, 'MD5')}")
    log(f"check-item ok: dc.rights={rights[0]!r} doi={doi[0]} bitstreams pinned={len(BITSTREAMS)}")


def cmd_check_readme(path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    for n in ["licensed by the Creative Commons Zero (CC0 1.0) license",
              "http://creativecommons.org/publicdomain/zero/1.0",
              "Biotelemetry of Bewick's swans-acceleration.csv",
              "https://doi.org/10.5441/001/1.8ms7mm80",
              "accelerations raw: Burst of acceleration sensor values."]:
        if n not in text:
            fail(f"README lacks {n!r}")
    log("check-readme ok: CC0 1.0 terms and package identity present")


def cmd_check_acc(path: Path) -> None:
    with open(path, "rb") as f:
        head = f.readline().decode("utf-8").rstrip("\r\n")
    if head.split(",") != ACC_HEADER:
        fail(f"acceleration header mismatch: {head!r}")
    bursts, st = parse_acc_build(path, EXPECTED_SWANS)   # full parse incl. lattice check
    total = sum(st["rows"].values())
    drop = sum(sum(c.values()) for c in st["drops"].values())
    missing = [a for a in EXPECTED_SWANS if not bursts[a]]
    if missing:
        fail(f"swans without kept bursts: {missing}")
    if drop > MAX_DROP_FRACTION * total:
        fail(f"{drop}/{total} rows outside the collected regime")
    log(f"check-acc ok: rows={total} dropped={drop} kept_bursts="
        f"{ {a: len(b) for a, b in sorted(bursts.items())} }")


# --------------------------------------------------------------------------
# synthetic self-test
# --------------------------------------------------------------------------

def selftest() -> None:
    # 1. token mapping: every code round-trips, -0.000 accepted, off-lattice rejected
    table = lookup_table()
    for c in range(CODE_MIN, CODE_MAX + 1):
        s = format_code(c)
        assert token_to_code(s) == c and table[s] == c, c
    assert token_to_code("-0.000") == 0
    assert format_code(-128) == "-3.000" and format_code(127) == "2.977"
    assert format_code(23) == "0.539" and format_code(8) == "0.188"
    for bad in ("0.540", "3.000", "-3.023", "0.5", "1e-3", "0.0234"):
        try:
            token_to_code(bad)
        except Fatal:
            continue
        raise AssertionError(f"accepted bad token {bad}")

    exp = {"A1E": "6001", "B2E": "6002"}
    ref = ",".join(REF_HEADER) + "\n" + "".join(
        f"{t},{a},{TAXON},,,ssp. bewickii,collar,BS_{a},x,none,{TAG_MAKER},{TAG_MODEL},phone-network\n"
        for a, t in exp.items())

    def burst(seed: int, n: int = VALUES_PER_BURST) -> str:
        return " ".join(format_code(((seed * 37 + i * 11) % 256) - 128) for i in range(n))

    def row(eid, animal, ts, b, vis="true", axes="XYZ", freq="20.0"):
        return (f'{eid},{vis},{ts},"{axes}",{freq},"{b}","acceleration","{TAXON}",'
                f'"{exp[animal]}","{animal}","{STUDY_NAME}"\r\n')

    rows = []
    eid = 1000
    # A1E: 120 valid bursts stored out of order, + one identical duplicate, one distinct same-ts
    for k in range(120):
        rows.append((k, row(eid, "A1E", f"2017-03-{1 + k // 96:02d} {(k % 96) // 4:02d}:{(k % 4) * 15:02d}:00.000", burst(k))))
        eid += 1
    rows.sort(key=lambda r: -r[0])
    body = [r for _, r in rows]
    body.append(row(eid, "A1E", "2017-03-01 00:15:00.000", burst(1))); eid += 1        # identical dup
    body.append(row(eid, "A1E", "2017-03-01 00:30:00.000", burst(999))); eid += 1      # distinct same ts
    # B2E: valid bursts, with -0.000 and extremes, + regime drops (within 1% of rows needs many rows)
    for k in range(300):
        b = burst(k + 7)
        if k == 0:
            b = "-0.000 -3.000 2.977 " + burst(k + 7, VALUES_PER_BURST - 3)
        body.append(row(eid, "B2E", f"2017-04-{1 + k // 96:02d} {(k % 96) // 4:02d}:{(k % 4) * 15:02d}:00.000", b))
        eid += 1
    body.append(row(eid, "B2E", "2017-05-01 00:00:00.000", burst(3), freq="10.0")); eid += 1
    body.append(row(eid, "B2E", "2017-05-01 00:15:00.000", burst(3, 60))); eid += 1
    body.append(row(eid, "B2E", "2017-05-01 00:30:00.000", burst(3), vis="false")); eid += 1
    body.append(row(eid, "B2E", "2017-05-01 00:45:00.000", burst(3), axes="XY")); eid += 1
    acc = ",".join(ACC_HEADER) + "\r\n" + "".join(body)

    with tempfile.TemporaryDirectory(prefix="swan_selftest_") as td:
        root = Path(td)
        dl = root / "dl"
        dl.mkdir()
        (dl / "reference-data.csv").write_text(ref, encoding="utf-8")
        (dl / "acceleration.csv").write_bytes(acc.encode("utf-8"))
        st = build(root, dl, exp, min_values=100)
        a = st["per_swan"]["A1E"]
        b = st["per_swan"]["B2E"]
        assert a["identical_duplicates_dropped"] == 1 and a["distinct_same_timestamp_kept"] == 1, a
        assert a["bursts_kept"] == 121 and not a["stored_order_was_sorted"], a
        assert b["bursts_kept"] == 300 and sum(b["dropped"].values()) == 4, b
        x = array("b", (root / f"samples/{DATASET_ID}/{SERIES[0][0]}/B2E.bin").read_bytes())
        z = array("b", (root / f"samples/{DATASET_ID}/{SERIES[1][0]}/B2E.bin").read_bytes())
        assert x[0] == 0 and z[0] == 127 and len(x) == 300 * 40, (x[0], z[0])
        xa = array("b", (root / f"samples/{DATASET_ID}/{SERIES[0][0]}/A1E.bin").read_bytes())
        first = [token_to_code(t) for t in burst(0).split(" ")]
        assert list(xa[:40]) == first[0::3], "time order / de-interleave"
        verify(root, dl, exp, min_values=100)
        # corruption must be detected
        p = root / f"samples/{DATASET_ID}/{SERIES[1][0]}/A1E.bin"
        data = bytearray(p.read_bytes()); data[5] ^= 1; p.write_bytes(bytes(data))
        try:
            verify(root, dl, exp, min_values=100)
        except Fatal:
            pass
        else:
            raise AssertionError("verify missed corrupted sample")
        # an off-lattice value must be fatal in build
        (dl / "acceleration.csv").write_bytes(acc.replace("-3.000 2.977", "-3.000 2.978", 1).encode("utf-8"))
        try:
            build(root, dl, exp, min_values=100)
        except Fatal:
            pass
        else:
            raise AssertionError("build accepted off-lattice value")
    global MIN_VALUES
    MIN_VALUES = 1000
    log("selftest ok")


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("check-item"); p.add_argument("item"); p.add_argument("bundles")
    p = sub.add_parser("check-readme"); p.add_argument("path")
    p = sub.add_parser("check-ref"); p.add_argument("path")
    p = sub.add_parser("check-acc"); p.add_argument("path")
    sub.add_parser("selftest")
    p = sub.add_parser("build"); p.add_argument("--data-root", required=True)
    p = sub.add_parser("verify"); p.add_argument("--data-root", required=True)
    args = ap.parse_args()
    try:
        if args.cmd == "check-item":
            cmd_check_item(Path(args.item), Path(args.bundles))
        elif args.cmd == "check-readme":
            cmd_check_readme(Path(args.path))
        elif args.cmd == "check-ref":
            load_ref(Path(args.path))
            log(f"check-ref ok: {len(EXPECTED_SWANS)} {TAG_MAKER} {TAG_MODEL} collar deployments")
        elif args.cmd == "check-acc":
            cmd_check_acc(Path(args.path))
        elif args.cmd == "selftest":
            selftest()
        elif args.cmd == "build":
            build(Path(args.data_root))
        elif args.cmd == "verify":
            verify(Path(args.data_root))
    except Fatal as e:
        print(f"FATAL: {e}", file=sys.stderr, flush=True)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
