#!/usr/bin/env python3
"""Movebank MPIAB juvenile greylag goose training flights: e-obs raw ACC -> uint16.

Subcommands
  check-item <item.json> <bundles.json>   license, DOI and bitstream identity
  check-readme <README.txt>               CC0 terms + attribute definition
  check-ref <reference-data.csv>          reference-data schema and deployments
  check-acc <acc.csv>                     full structural scan of the ACC table
  selftest                                synthetic end-to-end test of build+verify
  build  --data-root DIR                  emit samples + index
  verify --data-root DIR                  independent re-derivation and checks

Pure standard library. build parses with the csv module; verify parses every
line with an independent split-based parser and re-derives the selection,
sample bytes and statistics from scratch.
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
import struct
import sys
import tempfile
from array import array
from pathlib import Path

DATASET_ID = "movebank_greylag_eobs_acc_raw_u16"
SERIES_ID = "eobs_acc_raw_xyz_u16"
STUDY_NAME = "MPIAB training flights of juvenile greylag geese"
ITEM_UUID = "bdb9c032-ddb8-4620-b29b-16020ba15023"
DOI = "doi:10.5441/001/1.1n4d187p"

BITSTREAMS = {
    # local name: (uuid, upstream name, size, md5)
    "acc.csv": ("2ac5a397-7bf9-45db-b162-4796916656e5",
                "MPIAB training flights of juvenile greylag geese-acc.csv",
                188445394, "351c0e9b3ab652ff5cef2b8afad86bc9"),
    "reference-data.csv": ("2e5cfcc6-00c0-4577-860d-b8092c67797b",
                           "MPIAB training flights of juvenile greylag geese-reference-data.csv",
                           39945, "fac3073b6395dc8b7af49fce423b974f"),
    "README.txt": ("efdbabc6-16ee-4ffb-9a75-25ae2462bbb9", "README.txt",
                   17543, "5040ee26bad8777dbefe8a2ba2b76733"),
}

ACC_HEADER = [
    "event-id", "visible", "timestamp", "eobs:acceleration-axes",
    "eobs:acceleration-sampling-frequency-per-axis", "eobs:accelerations-raw",
    "eobs:key-bin-checksum", "eobs:start-timestamp", "sensor-type",
    "individual-taxon-canonical-name", "tag-local-identifier",
    "individual-local-identifier", "study-name",
]
REF_HEADER = [
    "tag-id", "animal-id", "animal-taxon", "deploy-on-date", "deploy-off-date",
    "animal-comments", "animal-exact-date-of-birth", "animal-life-stage",
    "animal-sex", "attachment-type", "deployment-comments", "deployment-id",
    "duty-cycle", "manipulation-comments", "manipulation-type",
    "tag-failure-comments", "tag-manufacturer-name", "tag-model",
]
EXPECTED_REF_ROWS = 147
TS_RE = re.compile(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d{3}")
VALUES_PER_BURST = 36
CODE_MAX = 4095
MIN_VALUES = 1000              # drop deployments with fewer emitted values
MAX_BAD_ROW_FRACTION = 0.01    # structural row failures tolerated (then dropped)
# degeneracy (deployments failing are excluded in build; verify re-derives)
MIN_DISTINCT_CODES = 64
MAX_MODE_SHARE = 0.5
# floors
FLOOR_VALUES = 10_000
FLOOR_MEDIAN = 1_000


def log(msg: str) -> None:
    print(msg, flush=True)


def fail(msg: str) -> "NoReturn":  # type: ignore[name-defined]
    print(f"FATAL: {msg}", file=sys.stderr, flush=True)
    raise SystemExit(1)


def file_digest(path: Path, algo: str) -> str:
    h = hashlib.new(algo)
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# --------------------------------------------------------------------------
# reference data and deployment selection (shared rule, re-applied in verify)
# --------------------------------------------------------------------------

def exclusion_reason(row: dict) -> str | None:
    """Return why a reference deployment is not a goose training-flight record."""
    did = row["deployment-id"]
    if re.search(r"calib", did, re.IGNORECASE):
        return "calibration_session"
    if row["animal-taxon"] != "Anser anser" or row["animal-id"] == "Ultralight":
        return "microlight_aircraft_deployment"
    return None


def load_ref(path: Path) -> list[dict]:
    with open(path, newline="", encoding="utf-8") as f:
        reader = csv.reader(f)
        header = next(reader)
        if header != REF_HEADER:
            fail(f"reference header mismatch: {header}")
        rows = []
        for i, rec in enumerate(reader, start=1):
            if len(rec) != len(REF_HEADER):
                fail(f"reference row {i}: {len(rec)} fields")
            row = dict(zip(REF_HEADER, rec))
            row["ordinal"] = i
            for key in ("deploy-on-date", "deploy-off-date"):
                if not TS_RE.fullmatch(row[key]):
                    fail(f"reference row {i}: bad {key} {row[key]!r}")
            if not row["deploy-on-date"] < row["deploy-off-date"]:
                fail(f"reference row {i}: empty deployment window")
            if row["tag-manufacturer-name"] != "e-obs GmbH" or row["tag-model"] != "bird battery tags MC-2":
                fail(f"reference row {i}: unexpected tag {row['tag-manufacturer-name']} {row['tag-model']}")
            rows.append(row)
    if len(rows) != EXPECTED_REF_ROWS:
        fail(f"reference has {len(rows)} deployments, expected {EXPECTED_REF_ROWS}")
    ids = [r["deployment-id"] for r in rows]
    if len(set(ids)) != len(ids):
        fail("duplicate deployment-id in reference data")
    # windows of one tag must not overlap (otherwise row matching is ambiguous)
    by_tag = collections.defaultdict(list)
    for r in rows:
        by_tag[r["tag-id"]].append((r["deploy-on-date"], r["deploy-off-date"], r["deployment-id"]))
    for tag, wins in by_tag.items():
        wins.sort()
        for a, b in zip(wins, wins[1:]):
            if b[0] <= a[1]:
                fail(f"overlapping windows for tag {tag}: {a} {b}")
    return rows


def sample_name(row: dict) -> str:
    on = row["deploy-on-date"]
    stamp = on[0:4] + on[5:7] + on[8:10] + "T" + on[11:13] + on[14:16]
    return f"d{row['ordinal']:03d}_{stamp}_tag{row['tag-id']}"


def parse_ts(s: str) -> dt.datetime:
    return dt.datetime.strptime(s, "%Y-%m-%d %H:%M:%S.%f")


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
        fail(f"dc.rights is {rights}, expected CC0 1.0 Universal")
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
    needles = [
        "licensed by the Creative Commons Zero (CC0 1.0) license",
        "http://creativecommons.org/publicdomain/zero/1.0",
        "The values are digital readings between 0 and 4095 of the analogue digital converter on the tag",
        STUDY_NAME,
    ]
    for n in needles:
        if n not in text:
            fail(f"README lacks {n!r}")
    log("check-readme ok: CC0 1.0 terms and eobs:accelerations-raw definition present")


def cmd_check_ref(path: Path) -> None:
    rows = load_ref(path)
    reasons = collections.Counter(exclusion_reason(r) or "goose_training_flight" for r in rows)
    keep = [r for r in rows if exclusion_reason(r) is None]
    bad_duty = [r["deployment-id"] for r in keep if r["duty-cycle"] != "ACC 12 Hz; GPS 1 Hz"]
    if bad_duty:
        fail(f"kept deployments with unexpected duty cycle: {bad_duty}")
    log(f"check-ref ok: deployments={len(rows)} classes={dict(reasons)}")


FREQ_RE = re.compile(r"[1-9]\d*\.\d+")


def regime_reason(freq: str, raw: str) -> str | None:
    """'regime_freq_<f>' when a non-12 Hz row is a well-formed XYZ burst
    (positive decimal frequency, multiple-of-3 canonical codes in 0..4095)."""
    if not FREQ_RE.fullmatch(freq):
        return None
    toks = raw.split(" ")
    if not toks or len(toks) % 3:
        return None
    if not all(t.isdigit() and (t == "0" or t[0] != "0") and int(t) <= CODE_MAX for t in toks):
        return None
    return f"regime_freq_{freq}"


def parse_acc_row(rec: list[str]):
    """Structural validation of one csv-module row; returns (reason, data)."""
    if len(rec) != len(ACC_HEADER):
        return "field_count", None
    (event_id, visible, ts, axes, freq, raw, _ck, start, sensor, _taxon, tag, ind, study) = rec
    if study != STUDY_NAME or sensor != "acceleration":
        return "study_or_sensor", None
    if axes != "XYZ":
        return "axes_not_XYZ", None
    if freq != "12.0":
        # Well-formed bursts at another sampling rate (the study also logged
        # 316.23 / 100 / 10 Hz bursts of 792 codes) are a different regime:
        # counted and dropped, not structural failures. Anything else is.
        rr = regime_reason(freq, raw)
        return (rr or "freq_not_12_malformed"), None
    if not TS_RE.fullmatch(start):
        return "bad_start_timestamp", None
    parts = raw.split(" ")
    if len(parts) != VALUES_PER_BURST:
        return "not_36_values", None
    try:
        vals = [int(p) for p in parts]
    except ValueError:
        return "non_integer_value", None
    if any(p != str(v) for p, v in zip(parts, vals)):
        return "non_canonical_integer", None
    if min(vals) < 0 or max(vals) > CODE_MAX:
        return "value_out_of_0_4095", None
    if visible not in ("true", "false"):
        return "bad_visible", None
    if not event_id.isdigit():
        return "bad_event_id", None
    return None, (event_id, visible, ts, start, tag, ind, vals)


def cmd_check_acc(path: Path) -> None:
    with open(path, newline="", encoding="utf-8") as f:
        reader = csv.reader(f)
        header = next(reader)
        if header != ACC_HEADER:
            fail(f"acc header mismatch: {header}")
        n = 0
        bad = collections.Counter()
        regime = collections.Counter()
        tags = collections.Counter()
        lo, hi = CODE_MAX, 0
        for rec in reader:
            n += 1
            reason, data = parse_acc_row(rec)
            if reason:
                (regime if reason.startswith("regime_") else bad)[reason] += 1
                continue
            tags[(data[4], data[5])] += 1
            lo = min(lo, min(data[6]))
            hi = max(hi, max(data[6]))
    nbad = sum(bad.values())
    n12 = n - nbad - sum(regime.values())
    if n < 100_000 or n12 < 100_000:
        fail(f"acc table has only {n} rows ({n12} valid 12 Hz rows)")
    if nbad > MAX_BAD_ROW_FRACTION * n:
        fail(f"{nbad} of {n} rows fail structural checks: {dict(bad)}")
    log(f"check-acc ok: rows={n} valid_12hz_rows={n12} other_rate_rows={dict(regime)} "
        f"bad_rows={nbad} {dict(bad)} tag_individual_pairs={len(tags)} code_range={lo}..{hi}")


# --------------------------------------------------------------------------
# build
# --------------------------------------------------------------------------

def paths(data_root: Path) -> dict[str, Path]:
    return {
        "downloads": data_root / "downloads" / DATASET_ID,
        "samples": data_root / "samples" / DATASET_ID / SERIES_ID,
        "index": data_root / "index" / DATASET_ID / "samples.jsonl",
        "filtered": data_root / "filtered" / DATASET_ID,
    }


def series_stats(buf: bytes) -> dict:
    vals = array("H")
    vals.frombytes(buf)
    if sys.byteorder != "little":
        vals.byteswap()
    counts = collections.Counter(vals)
    axes = [vals[i::3] for i in range(3)]
    return {
        "min": min(vals), "max": max(vals),
        "distinct_codes": len(counts),
        "mode_share": round(max(counts.values()) / len(vals), 6),
        "axis_min": [min(a) for a in axes], "axis_max": [max(a) for a in axes],
    }


def degenerate(st: dict) -> str | None:
    if any(lo == hi for lo, hi in zip(st["axis_min"], st["axis_max"])):
        return "constant_axis"
    if st["distinct_codes"] < MIN_DISTINCT_CODES:
        return "too_few_distinct_codes"
    if st["mode_share"] > MAX_MODE_SHARE:
        return "mode_dominated"
    return None


def cmd_build(data_root: Path) -> None:
    p = paths(data_root)
    acc_path = p["downloads"] / "acc.csv"
    ref_path = p["downloads"] / "reference-data.csv"
    for f in (acc_path, ref_path):
        if not f.is_file():
            fail(f"missing local input {f}; run download.sh")
    for local, path in (("acc.csv", acc_path), ("reference-data.csv", ref_path)):
        size = BITSTREAMS[local][2]
        if path.stat().st_size != size:
            fail(f"{path} size {path.stat().st_size} != {size}")
    ref = load_ref(ref_path)
    # (individual, tag) -> list of (on, off, row)
    windows = collections.defaultdict(list)
    for r in ref:
        windows[(r["animal-id"], r["tag-id"])].append((r["deploy-on-date"], r["deploy-off-date"], r))

    counters = collections.Counter()
    bad = collections.Counter()
    # deployment-id -> [(start_ts, event_id, bytes)]
    raw_bursts: dict[str, list] = collections.defaultdict(list)
    with open(acc_path, newline="", encoding="utf-8") as f:
        reader = csv.reader(f)
        if next(reader) != ACC_HEADER:
            fail("acc header mismatch")
        for rec in reader:
            counters["rows_total"] += 1
            reason, data = parse_acc_row(rec)
            if reason:
                if reason.startswith("regime_"):
                    # report where other-rate bursts fall (kept deployment or not)
                    tag, ind, start = rec[10], rec[11], rec[7]
                    m = [w for w in windows.get((ind, tag), []) if w[0] <= start <= w[1]]
                    where = ("outside_windows" if not m else
                             (exclusion_reason(m[0][2]) or "goose_training_flight"))
                    counters[f"dropped_{reason}_in_{where}"] += 1
                    counters["dropped_other_sampling_rate"] += 1
                else:
                    bad[reason] += 1
                continue
            event_id, visible, ts, start, tag, ind, vals = data
            if ts != start:
                counters["timestamp_ne_start_timestamp"] += 1
            if visible != "true":
                counters["dropped_visible_false"] += 1
                continue
            match = [w for w in windows.get((ind, tag), []) if w[0] <= start <= w[1]]
            if not match:
                counters["dropped_outside_every_window"] += 1
                continue
            row = match[0][2]
            why = exclusion_reason(row)
            if why:
                counters[f"dropped_in_{why}"] += 1
                continue
            did = row["deployment-id"]
            payload = array("H", vals)
            if sys.byteorder != "little":
                payload.byteswap()
            blob = payload.tobytes()
            raw_bursts[did].append((start, int(event_id), blob))
    # Order by (start-timestamp, event-id). The tag occasionally logs two
    # consecutive, distinct bursts with the same start second (event-ids
    # consecutive, 1-s steps on both sides): both are kept in event-id order.
    # Byte-identical bursts at the same start are kept once (lowest event-id).
    bursts: dict[str, list] = {}
    for did, lst in raw_bursts.items():
        lst.sort(key=lambda t: (t[0], t[1]))
        kept, seen_start, seen_blobs, seen_ev = [], None, set(), set()
        for start, ev, blob in lst:
            if ev in seen_ev:
                fail(f"duplicate event-id {ev} in deployment {did}")
            seen_ev.add(ev)
            if start != seen_start:
                seen_start, seen_blobs = start, set()
            elif blob not in seen_blobs:
                counters["same_start_distinct_bursts_kept"] += 1
            if blob in seen_blobs:
                counters["dropped_duplicate_identical_burst"] += 1
                continue
            seen_blobs.add(blob)
            kept.append((start, blob))
        bursts[did] = kept
    counters["dropped_structural"] = sum(bad.values())
    if counters["dropped_structural"] > MAX_BAD_ROW_FRACTION * counters["rows_total"]:
        fail(f"too many structurally invalid rows: {dict(bad)}")

    out_dir = p["samples"]
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True)
    p["index"].parent.mkdir(parents=True, exist_ok=True)
    p["filtered"].mkdir(parents=True, exist_ok=True)

    dropped_deployments = []
    index_rows = []
    for r in ref:
        why = exclusion_reason(r)
        did = r["deployment-id"]
        if why:
            dropped_deployments.append({"deployment_id": did, "reason": why,
                                        "bursts": len(bursts.get(did, []))})
            continue
        bs = bursts.get(did, [])
        starts = [t[0] for t in bs]
        nvals = VALUES_PER_BURST * len(starts)
        if nvals < MIN_VALUES:
            dropped_deployments.append({"deployment_id": did, "reason": "under_1000_values",
                                        "bursts": len(starts), "tag_failure_comments": r["tag-failure-comments"]})
            continue
        buf = b"".join(t[1] for t in bs)
        st = series_stats(buf)
        deg = degenerate(st)
        if deg:
            dropped_deployments.append({"deployment_id": did, "reason": deg, "bursts": len(starts), **st})
            continue
        tsd = [parse_ts(s) for s in starts]
        gaps = sum(1 for a, b in zip(tsd, tsd[1:]) if (b - a).total_seconds() != 1.0)
        same_start = sum(1 for a, b in zip(starts, starts[1:]) if a == b)
        name = sample_name(r)
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{name}.bin"
        (data_root / rel).write_bytes(buf)
        index_rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_id": name,
            "sample_path": rel, "numeric_kind": "uint", "bit_width": 16,
            "endianness": "little", "element_size_bytes": 2,
            "sample_size_bytes": len(buf), "value_count": len(buf) // 2,
            "sha256": hashlib.sha256(buf).hexdigest(),
            "deployment_id": did, "individual": r["animal-id"], "tag_id": r["tag-id"],
            "deploy_on": r["deploy-on-date"], "deploy_off": r["deploy-off-date"],
            "bursts": len(starts), "first_burst": starts[0], "last_burst": starts[-1],
            "non_1s_burst_steps": gaps, "same_start_burst_pairs": same_start, **st,
        })
    with open(p["index"], "w", encoding="utf-8") as f:
        for row in index_rows:
            f.write(json.dumps(row, sort_keys=True) + "\n")
    values = sorted(r["value_count"] for r in index_rows)
    total_bytes = sum(r["sample_size_bytes"] for r in index_rows)
    agg = hashlib.sha256("".join(r["sha256"] for r in index_rows).encode()).hexdigest()
    summary = {
        "rows": dict(counters), "structural_failures": dict(bad),
        "deployments_reference": len(ref), "samples": len(index_rows),
        "dropped_deployments": dropped_deployments,
        "dropped_deployment_reasons": dict(collections.Counter(d["reason"] for d in dropped_deployments)),
        "total_values": sum(values), "total_bytes": total_bytes,
        "median_values": median(values), "min_values": values[0] if values else 0,
        "max_values": values[-1] if values else 0, "aggregate_sha256": agg,
    }
    (p["filtered"] / "ingest_stats.json").write_text(json.dumps(summary, indent=1, sort_keys=True) + "\n")
    log(json.dumps({k: v for k, v in summary.items() if k != "dropped_deployments"}, sort_keys=True))
    for d in dropped_deployments:
        log("dropped_deployment " + json.dumps(d, sort_keys=True))
    check_floors(values)
    log(f"build ok: samples={len(index_rows)} values={sum(values)} bytes={total_bytes}")


def median(v: list[int]) -> float:
    if not v:
        return 0
    n = len(v)
    return v[n // 2] if n % 2 else (v[n // 2 - 1] + v[n // 2]) / 2


def check_floors(values: list[int]) -> None:
    if not values:
        fail("no samples emitted")
    if sum(values) < FLOOR_VALUES and sum(values) * 2 < 100_000:
        fail("primary floor not met")
    if median(values) < FLOOR_MEDIAN:
        fail(f"median sample {median(values)} values below {FLOOR_MEDIAN}")


# --------------------------------------------------------------------------
# verify (independent parser and re-derivation)
# --------------------------------------------------------------------------

def split_line(line: str) -> list[str] | None:
    """Independent parser for this table: quoted fields never contain commas
    or quotes, so a plain split followed by quote stripping is exact."""
    fields = line.split(",")
    out = []
    for fld in fields:
        if fld.startswith('"'):
            if len(fld) < 2 or not fld.endswith('"') or '"' in fld[1:-1]:
                return None
            fld = fld[1:-1]
        elif '"' in fld:
            return None
        out.append(fld)
    return out


def cmd_verify(data_root: Path) -> None:
    p = paths(data_root)
    acc_path = p["downloads"] / "acc.csv"
    ref_path = p["downloads"] / "reference-data.csv"
    ref = load_ref(ref_path)
    by_key = collections.defaultdict(list)
    for r in ref:
        by_key[(r["animal-id"], r["tag-id"])].append(r)

    acc: dict[str, list[tuple[str, tuple]]] = collections.defaultdict(list)
    rows = invalid = other_rate = 0
    with open(acc_path, "rb") as f:
        header = f.readline().decode("utf-8").rstrip("\r\n")
        if split_line(header) != ACC_HEADER:
            fail("acc header mismatch (verify parser)")
        for raw_line in f:
            rows += 1
            line = raw_line.decode("utf-8").rstrip("\r\n")
            fl = split_line(line)
            if fl is None or len(fl) != 13:
                invalid += 1
                continue
            if (fl[12] == STUDY_NAME and fl[8] == "acceleration" and fl[3] == "XYZ"
                    and fl[4] != "12.0"):
                # other sampling rate: excluded regime if well formed, else invalid
                try:
                    rate_ok = float(fl[4]) > 0 and "." in fl[4] and fl[4][0] != "0"
                except ValueError:
                    rate_ok = False
                toks = fl[5].split(" ")
                if (rate_ok and len(toks) % 3 == 0
                        and all(t.isdigit() and (t == "0" or t[0] != "0") and int(t) <= CODE_MAX for t in toks)):
                    other_rate += 1
                else:
                    invalid += 1
                continue
            if (fl[12] != STUDY_NAME or fl[8] != "acceleration" or fl[3] != "XYZ"
                    or not TS_RE.fullmatch(fl[7]) or fl[1] not in ("true", "false")):
                invalid += 1
                continue
            toks = fl[5].split(" ")
            if len(toks) != VALUES_PER_BURST or not all(t.isdigit() and (t == "0" or t[0] != "0") for t in toks):
                invalid += 1
                continue
            codes = tuple(map(int, toks))
            if max(codes) > CODE_MAX:
                invalid += 1
                continue
            if not fl[0].isdigit():
                invalid += 1
                continue
            if fl[1] != "true":
                continue
            start = fl[7]
            owner = None
            for r in by_key.get((fl[11], fl[10]), ()):
                if r["deploy-on-date"] <= start <= r["deploy-off-date"]:
                    owner = r
                    break
            if owner is None or exclusion_reason(owner):
                continue
            acc[owner["deployment-id"]].append((start, int(fl[0]), codes))
    if invalid > MAX_BAD_ROW_FRACTION * rows:
        fail(f"verify: {invalid} invalid rows of {rows}")

    expected = []
    for r in ref:
        if exclusion_reason(r):
            continue
        # group by start second; within a second keep distinct bursts in
        # event-id order, skipping exact repeats
        per_start: dict[str, list] = collections.defaultdict(list)
        for start, ev, codes in acc.get(r["deployment-id"], ()):
            per_start[start].append((ev, codes))
        seq = []
        same_start = 0
        for start in sorted(per_start):
            emitted = []
            for ev, codes in sorted(per_start[start]):
                if codes not in emitted:
                    emitted.append(codes)
                    seq.extend(codes)
            same_start += len(emitted) - 1
        if len(seq) < MIN_VALUES:
            continue
        counts = collections.Counter(seq)
        axes_const = any(len(set(seq[i::3])) == 1 for i in range(3))
        if axes_const or len(counts) < MIN_DISTINCT_CODES or max(counts.values()) / len(seq) > MAX_MODE_SHARE:
            continue
        expected.append((sample_name(r), r, seq, counts, same_start))

    index = [json.loads(l) for l in p["index"].read_text(encoding="utf-8").splitlines() if l.strip()]
    if [e[0] for e in expected] != [row["sample_id"] for row in index]:
        fail(f"sample set mismatch: expected {len(expected)} index {len(index)}")
    on_disk = sorted(x.name for x in p["samples"].iterdir())
    if on_disk != sorted(f"{e[0]}.bin" for e in expected):
        fail("sample directory contains unexpected or missing files")
    values = []
    for (name, r, seq, counts, same_start), row in zip(expected, index):
        want = struct.pack(f"<{len(seq)}H", *seq)
        got = (data_root / row["sample_path"]).read_bytes()
        if got != want:
            fail(f"{name}: sample bytes differ from independent re-derivation")
        checks = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint",
            "bit_width": 16, "endianness": "little", "element_size_bytes": 2,
            "sample_size_bytes": len(want), "value_count": len(seq),
            "sha256": hashlib.sha256(want).hexdigest(), "deployment_id": r["deployment-id"],
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}.bin",
            "min": min(seq), "max": max(seq), "distinct_codes": len(counts),
            "bursts": len(seq) // VALUES_PER_BURST, "same_start_burst_pairs": same_start,
        }
        for k, v in checks.items():
            if row.get(k) != v:
                fail(f"{name}: index {k}={row.get(k)!r} expected {v!r}")
        if len(seq) % 3:
            fail(f"{name}: value count not a multiple of 3")
        values.append(len(seq))
    check_floors(sorted(values))
    if rows - invalid - other_rate < 100_000:
        fail(f"verify: only {rows - invalid - other_rate} valid 12 Hz rows")
    log(f"verify ok: rows={rows} invalid_rows={invalid} other_rate_rows={other_rate} "
        f"samples={len(index)} values={sum(values)} "
        f"bytes={2 * sum(values)} median_values={median(sorted(values))}")


# --------------------------------------------------------------------------
# synthetic self-test
# --------------------------------------------------------------------------

def cmd_selftest() -> None:
    import random
    rnd = random.Random(7)
    tmp = Path(tempfile.mkdtemp(prefix="eobs_selftest_"))
    try:
        dl = tmp / "downloads" / DATASET_ID
        dl.mkdir(parents=True)
        base = {k: "" for k in REF_HEADER}
        base.update({"animal-taxon": "Anser anser", "duty-cycle": "ACC 12 Hz; GPS 1 Hz",
                     "tag-manufacturer-name": "e-obs GmbH", "tag-model": "bird battery tags MC-2"})
        refs = []
        for i in range(EXPECTED_REF_ROWS):
            day = dt.datetime(2015, 7, 1) + dt.timedelta(days=i)
            r = dict(base)
            r.update({"tag-id": "4076", "animal-id": "Calimero orange",
                      "deploy-on-date": day.strftime("%Y-%m-%d 06:00:00.000"),
                      "deploy-off-date": day.strftime("%Y-%m-%d 06:10:00.000"),
                      "deployment-id": day.strftime("%Y-%m-%d C")})
            refs.append(r)
        refs[3]["deployment-id"] += " calib"
        refs[4].update({"animal-id": "Ultralight", "animal-taxon": "", "tag-id": "4076"})
        with open(dl / "reference-data.csv", "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f, lineterminator="\n")
            w.writerow(REF_HEADER)
            for r in refs:
                w.writerow([r[k] for k in REF_HEADER])
        lines = [",".join(ACC_HEADER)]
        ev = 1000
        planted: dict[int, list[int]] = {}

        def row(day_idx, sec, vals, ind="Calimero orange", axes="XYZ", freq="12.0", vis="true"):
            nonlocal ev
            ev += 1
            t = (dt.datetime(2015, 7, 1) + dt.timedelta(days=day_idx, hours=6, seconds=sec)).strftime("%Y-%m-%d %H:%M:%S.000")
            raw = " ".join(map(str, vals))
            return f'{ev},{vis},{t},"{axes}",{freq},"{raw}",123,{t},"acceleration","Anser anser","4076","{ind}","{STUDY_NAME}"'

        def burst():
            return [rnd.randint(0, CODE_MAX) for _ in range(VALUES_PER_BURST)]

        for d in (0, 1, 2, 3, 4, 5):
            n = 120 if d != 2 else 10         # day 2 under 1000 values -> dropped
            seq = []
            secs = list(range(n))
            rnd.shuffle(secs)                 # out-of-order rows must be sorted
            by_sec = {s: burst() for s in secs}
            if d == 0:
                by_sec[0][0], by_sec[1][0] = 0, CODE_MAX   # extremes
            for s in secs:
                ind = "Ultralight" if d == 4 else "Calimero orange"
                lines.append(row(d, s, by_sec[s], ind=ind))
            for s in sorted(by_sec):
                seq.extend(by_sec[s])
            planted[d] = seq
        # duplicate identical (kept once); distinct burst sharing a start second
        # (kept after the earlier event-id of that second)
        lines.append(row(0, 5, planted[0][5 * 36:6 * 36]))
        extra = burst()
        lines.append(row(1, 7, extra))
        planted[1] = planted[1][:8 * 36] + extra + planted[1][8 * 36:]
        # invalid rows (dropped): axes, freq, count, range, outside windows
        lines.append(row(0, 100, burst(), axes="XY"))
        lines.append(row(0, 101, burst(), freq="12"))          # malformed rate field
        lines.append(row(0, 105, burst() * 22, freq="316.23"))  # other-rate regime (792 codes)
        lines.append(row(1, 106, burst(), freq="10.0"))         # other-rate regime (36 codes)
        lines.append(row(0, 102, burst()[:35]))
        lines.append(row(0, 103, [4096] + burst()[1:]))
        lines.append(row(0, 3600, burst()))     # 07:00, outside 06:00-06:10
        lines.append(row(0, 104, burst(), vis="false"))
        # pad to the minimum realistic row count for check-acc (outside every window)
        for s in range(100_000):
            lines.append(row(EXPECTED_REF_ROWS + s // 600, s % 600, burst()))
        (dl / "acc.csv").write_text("\r\n".join(lines) + "\r\n", encoding="utf-8")
        cmd_check_ref(dl / "reference-data.csv")
        cmd_check_acc(dl / "acc.csv")
        global BITSTREAMS
        saved = BITSTREAMS
        BITSTREAMS = dict(saved)
        BITSTREAMS["acc.csv"] = saved["acc.csv"][:2] + ((dl / "acc.csv").stat().st_size,) + saved["acc.csv"][3:]
        BITSTREAMS["reference-data.csv"] = (saved["reference-data.csv"][:2]
                                            + ((dl / "reference-data.csv").stat().st_size,)
                                            + saved["reference-data.csv"][3:])
        try:
            cmd_build(tmp)
            cmd_verify(tmp)
        finally:
            BITSTREAMS = saved
        idx = [json.loads(l) for l in (tmp / "index" / DATASET_ID / "samples.jsonl").read_text().splitlines()]
        got = {r["deployment_id"]: r for r in idx}
        for d, name in ((0, refs[0]), (1, refs[1]), (5, refs[5])):
            r = got.get(name["deployment-id"])
            if r is None:
                fail(f"selftest: deployment {name['deployment-id']} missing")
            buf = (tmp / r["sample_path"]).read_bytes()
            if list(struct.unpack(f"<{len(buf) // 2}H", buf)) != planted[d]:
                fail(f"selftest: planted values differ for day {d}")
        for d in (2, 3, 4):
            if refs[d]["deployment-id"] in got:
                fail(f"selftest: deployment day {d} should be excluded")
        stats = json.loads((tmp / "filtered" / DATASET_ID / "ingest_stats.json").read_text())
        rows = stats["rows"]
        assert rows["dropped_duplicate_identical_burst"] == 1, rows
        assert rows["same_start_distinct_bursts_kept"] == 1, rows
        assert got[refs[1]["deployment-id"]]["same_start_burst_pairs"] == 1, got
        assert rows["dropped_visible_false"] == 1, rows
        assert stats["structural_failures"] == {"axes_not_XYZ": 1, "freq_not_12_malformed": 1,
                                                "not_36_values": 1, "value_out_of_0_4095": 1}, stats
        assert rows["dropped_other_sampling_rate"] == 2, rows
        assert rows["dropped_regime_freq_316.23_in_goose_training_flight"] == 1, rows
        assert rows["dropped_in_calibration_session"] == 120, rows
        assert rows["dropped_in_microlight_aircraft_deployment"] == 120, rows
        # corruption must be detected by verify
        victim = tmp / idx[0]["sample_path"]
        data = bytearray(victim.read_bytes())
        data[10] ^= 1
        victim.write_bytes(bytes(data))
        try:
            cmd_verify(tmp)
        except SystemExit:
            pass
        else:
            fail("selftest: verify accepted a corrupted sample")
        log("selftest ok")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("check-item"); a.add_argument("item"); a.add_argument("bundles")
    a = sub.add_parser("check-readme"); a.add_argument("path")
    a = sub.add_parser("check-ref"); a.add_argument("path")
    a = sub.add_parser("check-acc"); a.add_argument("path")
    sub.add_parser("selftest")
    for name in ("build", "verify"):
        a = sub.add_parser(name); a.add_argument("--data-root", required=True)
    args = ap.parse_args()
    if args.cmd == "check-item":
        cmd_check_item(Path(args.item), Path(args.bundles))
    elif args.cmd == "check-readme":
        cmd_check_readme(Path(args.path))
    elif args.cmd == "check-ref":
        cmd_check_ref(Path(args.path))
    elif args.cmd == "check-acc":
        cmd_check_acc(Path(args.path))
    elif args.cmd == "selftest":
        cmd_selftest()
    elif args.cmd == "build":
        cmd_build(Path(args.data_root))
    elif args.cmd == "verify":
        cmd_verify(Path(args.data_root))


if __name__ == "__main__":
    main()
