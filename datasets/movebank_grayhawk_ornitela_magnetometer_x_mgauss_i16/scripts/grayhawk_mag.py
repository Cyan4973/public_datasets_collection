#!/usr/bin/env python3
"""Gray Hawk (Buteo plagiatus) Ornitela OrniTrack-10/10E per-fix raw magnetometer -> int16 milli-units.

Subcommands (pure standard library, no network):
  selftest                     synthetic end-to-end test of both the build and the verify parsers
  check-meta  --data-root D    license / DOI / bitstream identity of the local DSpace JSON + README
  check-csv   --data-root D    pinned header + first rows of the downloaded study CSV
  build       --data-root D    write samples, index and ingest stats
  verify      --data-root D --manifest M   independent re-parse and re-derivation of everything

Build path: csv.reader + decimal.Decimal.  Verify path: hand-written quote-aware line splitter +
integer string arithmetic + calendar.timegm; it re-derives the row set, the exclusions, every sample
byte and every index statistic, then compares.
"""
from __future__ import annotations

import argparse
import calendar
import collections
import csv
import decimal
import hashlib
import json
import os
import re
import shutil
import struct
import sys
import tempfile
import tomllib
from datetime import datetime, timezone
from pathlib import Path

DATASET_ID = "movebank_grayhawk_ornitela_magnetometer_x_mgauss_i16"
CSV_NAME = "grayhawk_2020-2026.csv"
REF_NAME = "grayhawk_2020-2026-reference-data.csv"
README_NAME = "README.txt"
STUDY_NAME = "Multi-Scale Spatial and Movement Ecology of Gray Hawks in a Fragmented Subtropical Landscape"
TAXON = "Buteo plagiatus"

ITEM_UUID = "39364640-e673-428e-8d6f-aa728f4f9cba"
HANDLE = "10255/move.3475"
DOI = "https://doi.org/10.5441/001/1.664"
RIGHTS = "CC0 1.0 Universal"
RIGHTS_URI = "http://creativecommons.org/publicdomain/zero/1.0/"
README_LICENSE_LINE = "Creative Commons Zero (CC0 1.0) license: http://creativecommons.org/publicdomain/zero/1.0"
ORIGINAL_BITSTREAMS = {
    ("e4cea47c-b3e6-40b1-a17f-df8469761cba",
     "Multi-Scale Spatial and Movement Ecology of Gray Hawks in a Fragmented Subtropical Landscape_2020-2026.csv",
     239177366, "be2ed81cc3e0a4f6c9b46ecb83cbe891"),
    ("5e66bfe1-7851-47e7-8571-ceeea4892329",
     "Multi-Scale Spatial and Movement Ecology of Gray Hawks in a Fragmented Subtropical Landscape_2020-2026-reference-data.csv",
     46936, "a4b854cb0c0aef2a2c7e1fe6394ff3d1"),
    ("5f5fd6cf-4f49-4c28-97f4-10ef7d536b3f", "README.txt", 33963, "5f884e426d08eb200e927f13d9e9d851"),
}

HEADER = (
    "event-id,visible,timestamp,location-long,location-lat,acceleration-raw-x,acceleration-raw-y,"
    "acceleration-raw-z,gps:activity-count,algorithm-marked-outlier,battery-charge-percent,"
    "battery-charging-current,ctt:solar-current-since-last-fix,external-temperature,gps:fix-type,gps:hdop,"
    "gps:pdop,gps:satellite-count,gps-time-to-fix,gps:vdop,ground-speed,heading,height-above-msl,"
    "import-marked-outlier,gls:light-level,mag:magnetic-field-raw-x,mag:magnetic-field-raw-y,"
    "mag:magnetic-field-raw-z,manually-marked-outlier,orn:transmission-protocol,solar-cell-voltage,"
    "tag-voltage,transmission-timestamp,sensor-type,individual-taxon-canonical-name,tag-local-identifier,"
    "individual-local-identifier,study-name"
).split(",")
COL = {name: i for i, name in enumerate(HEADER)}
MAG_COLS = ("mag:magnetic-field-raw-x", "mag:magnetic-field-raw-y", "mag:magnetic-field-raw-z")
AXES = ("x", "y", "z")         # row filters and degeneracy checks use the whole triplet
# Emitted axes.  Z was measured as a Strict v2 sibling clone of X at build time (fdist 0.096,
# d_bf 0.013, c_top3 0.043) and is therefore not emitted; Y was not flagged and is kept.
EMIT_AXES = ("x", "y")
SERIES = {axis: f"ornitrack_gps_fix_mag_raw_{axis}_milli_i16" for axis in EMIT_AXES}
KEPT_MODELS = ("OrniTrack-10", "OrniTrack-10E")

# Fixed rules (identical in build and verify).
MIN_VALUES = 1000              # deployments with fewer kept fixes are excluded
MIN_DISTINCT = 50              # per axis; fewer distinct codes = failed / stuck sensor
MAX_MODE_SHARE = 0.80          # per axis; one code >= 80% = stuck sensor
BURST_STEP_S = 600             # steps shorter than 10 min count as high-rate schedule
MAX_BURST_SHARE = 0.20         # deployments with > 20% high-rate steps are a different regime
MAX_MALFORMED_SHARE = 0.001
MAX_RANGE_REJECTS = 50         # out-of-int16 triplets are dropped (never clipped); fatal above this
MAX_DUP_CONFLICT_SHARE = 0.01
MIN_KEPT_SAMPLES = 30
TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\.\d{3}$")
VAL_RE = re.compile(r"^-?\d+(\.\d{1,3})?$")
# ~0.06% of the published tokens are float64 repr noise around a 0.001-lattice value (e.g.
# '0.14400000000000002' = 0.144 + 2e-17, from upstream float arithmetic).  Such a token is accepted
# only if it has 4..20 decimals AND lies within 1e-9 of a 0.001 lattice point (in units of the
# published value); it is snapped to that lattice point and counted.  Anything else is fatal.
ARTIFACT_RE = re.compile(r"^-?\d+\.\d{4,20}$")
ARTIFACT_TOL = decimal.Decimal("1e-9")
MAX_ARTIFACT_SHARE = 0.005     # of converted magnetometer tokens; fatal above


def log(msg: str) -> None:
    print(msg, flush=True)


def fatal(msg: str) -> None:
    raise SystemExit(f"FATAL: {msg}")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def safe_name(tag: str, ind: str) -> str:
    s = re.sub(r"[^A-Za-z0-9]+", "_", f"{tag}__{ind}").strip("_")
    return s.replace("___", "__")


# ----------------------------------------------------------------------------------------------
# Reference data (shared by build and verify: small, plain csv)
# ----------------------------------------------------------------------------------------------
def load_reference(path: Path) -> dict:
    with open(path, newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    ref = {}
    for r in rows:
        key = (r["tag-id"], r["animal-id"])
        if key in ref:
            fatal(f"duplicate reference deployment {key}")
        if r["animal-taxon"] != TAXON:
            fatal(f"reference taxon {r['animal-taxon']!r}")
        ref[key] = {
            "manufacturer": r["tag-manufacturer-name"],
            "model": r["tag-model"],
            "deploy_on": r["deploy-on-date"],
            "deploy_off": r["deploy-off-date"],
            "attachment": r["attachment-type"],
        }
        for k in ("deploy_on", "deploy_off"):
            if ref[key][k] and not TS_RE.match(ref[key][k]):
                fatal(f"reference {k} {ref[key][k]!r} for {key}")
    return ref


def is_kept_tag(info: dict) -> bool:
    return info["manufacturer"] == "Ornitela" and info["model"] in KEPT_MODELS


# ----------------------------------------------------------------------------------------------
# BUILD path: csv.reader + Decimal
# ----------------------------------------------------------------------------------------------
def dec_to_milli(tok: str, c=None) -> int:
    if c is not None:
        c["mag_tokens_converted"] += 1
    if not VAL_RE.match(tok):
        if ARTIFACT_RE.match(tok):
            d = decimal.Decimal(tok)
            n = int((d * 1000).to_integral_value(rounding=decimal.ROUND_HALF_EVEN))
            if abs(d - decimal.Decimal(n) / 1000) <= ARTIFACT_TOL:
                if c is not None:
                    c["mag_tokens_float_artifact_snapped"] += 1
                return n
        fatal(f"magnetometer token {tok!r} is not a plain decimal with <= 3 places")
    v = decimal.Decimal(tok) * 1000
    if v != v.to_integral_value():
        fatal(f"magnetometer token {tok!r} not on the 0.001 lattice")
    return int(v)


def ts_seconds_build(ts: str) -> float:
    return datetime.strptime(ts, "%Y-%m-%d %H:%M:%S.%f").replace(tzinfo=timezone.utc).timestamp()


def ingest_build(csv_path: Path, ref: dict):
    c = collections.Counter()
    per = collections.defaultdict(list)   # key -> [(ts, eid, x, y, z)]
    native_last = {}
    with open(csv_path, newline="", encoding="utf-8") as fh:
        rd = csv.reader(fh)
        if next(rd) != HEADER:
            fatal("study CSV header differs from the pinned 38-column header")
        for row in rd:
            c["rows"] += 1
            if (len(row) != len(HEADER) or not row[COL["event-id"]].isdigit()
                    or not TS_RE.match(row[COL["timestamp"]]) or row[COL["study-name"]] != STUDY_NAME
                    or row[COL["individual-taxon-canonical-name"]] != TAXON):
                c["drop_malformed"] += 1
                continue
            key = (row[COL["tag-local-identifier"]], row[COL["individual-local-identifier"]])
            if key not in ref:
                fatal(f"row deployment {key} absent from reference data")
            if not is_kept_tag(ref[key]):
                c["drop_non_ornitrack_tag"] += 1
                continue
            st = row[COL["sensor-type"]]
            if st != "gps":
                c["drop_sensor_type_other"] += 1
                if any(row[COL[m]] for m in MAG_COLS):
                    c["drop_sensor_type_other_with_mag"] += 1
                continue
            if row[COL["visible"]] != "true":
                c["drop_invisible"] += 1
                continue
            if "true" in (row[COL["algorithm-marked-outlier"]], row[COL["manually-marked-outlier"]],
                          row[COL["import-marked-outlier"]]):
                c["drop_outlier_flag"] += 1
                continue
            toks = [row[COL[m]] for m in MAG_COLS]
            if any(t == "" for t in toks):
                c["drop_mag_empty"] += 1
                continue
            vals = [dec_to_milli(t, c) for t in toks]
            if vals == [0, 0, 0]:
                c["drop_mag_all_zero"] += 1
                continue
            if any(v < -32768 or v > 32767 for v in vals):
                c["drop_mag_out_of_int16"] += 1
                continue
            ts = row[COL["timestamp"]]
            info = ref[key]
            if ts < info["deploy_on"] or (info["deploy_off"] and ts > info["deploy_off"]):
                c["drop_outside_deploy_window"] += 1
                continue
            eid = int(row[COL["event-id"]])
            if key in native_last and (ts, eid) < native_last[key]:
                c["native_order_inversions"] += 1
            native_last[key] = (ts, eid)
            c["proto_" + (row[COL["orn:transmission-protocol"]] or "empty")] += 1
            per[key].append((ts, eid, *vals))
            c["kept_rows_pre_dedup"] += 1
    return per, c


def finalize(per: dict, c: collections.Counter, ts_seconds) -> tuple[dict, dict]:
    """Sort, de-duplicate, apply exclusion rules. Returns (kept, excluded)."""
    kept, excluded = {}, {}
    for key in sorted(per):
        rows = sorted(per[key], key=lambda r: (r[0], r[1]))
        out = []
        for r in rows:
            if out and out[-1][0] == r[0]:
                c["dup_timestamp_dropped"] += 1
                if out[-1][2:] != r[2:]:
                    c["dup_timestamp_conflicting"] += 1
                continue
            out.append(r)
        n = len(out)
        steps = [ts_seconds(b[0]) - ts_seconds(a[0]) for a, b in zip(out, out[1:])]
        burst = sum(1 for s in steps if s < BURST_STEP_S)
        burst_share = burst / len(steps) if steps else 0.0
        stats = {"n": n, "burst_steps": burst, "burst_share": round(burst_share, 6)}
        reason = None
        if n < MIN_VALUES:
            reason = f"fewer than {MIN_VALUES} kept fixes ({n})"
        elif burst_share > MAX_BURST_SHARE:
            reason = f"high-rate schedule: {burst_share:.3f} of steps < {BURST_STEP_S} s"
        else:
            for ai, axis in enumerate(AXES):
                col = [r[2 + ai] for r in out]
                cnt = collections.Counter(col)
                if len(cnt) < MIN_DISTINCT:
                    reason = f"axis {axis}: only {len(cnt)} distinct codes"
                    break
                if cnt.most_common(1)[0][1] >= MAX_MODE_SHARE * n:
                    reason = f"axis {axis}: one code holds >= {MAX_MODE_SHARE:.0%}"
                    break
        if reason:
            excluded["|".join(key)] = {"reason": reason, **stats}
        else:
            kept[key] = (out, steps, stats)
    return kept, excluded


def axis_stats(vals: list[int]) -> dict:
    cnt = collections.Counter(vals)
    mode, mode_n = cnt.most_common(1)[0]
    return {"min": min(vals), "max": max(vals), "distinct_values": len(cnt), "mode": mode,
            "mode_share": round(mode_n / len(vals), 6)}


def median(xs):
    s = sorted(xs)
    return s[len(s) // 2] if s else None


def cmd_build(data_root: Path) -> None:
    dl = data_root / "downloads" / DATASET_ID
    samples = data_root / "samples" / DATASET_ID
    index_dir = data_root / "index" / DATASET_ID
    filtered = data_root / "filtered" / DATASET_ID
    ref = load_reference(dl / REF_NAME)
    log(f"reference deployments: {len(ref)} kept-model: {sum(is_kept_tag(v) for v in ref.values())}")
    per, c = ingest_build(dl / CSV_NAME, ref)
    kept, excluded = finalize(per, c, ts_seconds_build)
    check_counters(c)
    if len(kept) < MIN_KEPT_SAMPLES:
        fatal(f"only {len(kept)} kept deployments")
    for d in (samples, index_dir, filtered):
        if d.exists():
            shutil.rmtree(d)
    filtered.mkdir(parents=True)
    index_dir.mkdir(parents=True)
    index_rows = []
    names = set()
    for key in sorted(kept):
        out, steps, stats = kept[key]
        name = safe_name(*key)
        if name in names:
            fatal(f"sample name collision {name}")
        names.add(name)
        info = ref[key]
        for axis in EMIT_AXES:
            ai = AXES.index(axis)
            sid = SERIES[axis]
            vals = [r[2 + ai] for r in out]
            rel = f"samples/{DATASET_ID}/{sid}/{name}.bin"
            p = data_root / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            blob = struct.pack(f"<{len(vals)}h", *vals)
            p.write_bytes(blob)
            index_rows.append({
                "dataset_id": DATASET_ID, "series_id": sid, "sample_path": rel,
                "numeric_kind": "int", "bit_width": 16, "endianness": "little",
                "element_size_bytes": 2, "sample_size_bytes": len(blob), "value_count": len(vals),
                "tag_local_identifier": key[0], "individual_local_identifier": key[1],
                "tag_model": info["model"], "axis": axis,
                "first_timestamp": out[0][0], "last_timestamp": out[-1][0],
                **axis_stats(vals),
                "median_step_s": round(median(steps), 3), "max_step_s": round(max(steps), 3),
                "burst_step_share": stats["burst_share"],
                "sha256": hashlib.sha256(blob).hexdigest(),
            })
    with open(index_dir / "samples.jsonl", "w", encoding="utf-8") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    all_steps = collections.Counter()
    for key in kept:
        for s in kept[key][1]:
            all_steps[int(round(s / 60.0))] += 1
    summary = {
        "counters": dict(sorted(c.items())),
        "kept_deployments": len(kept),
        "excluded_deployments": excluded,
        "step_minutes_top": all_steps.most_common(15),
        "series_totals": {SERIES[a]: {
            "sample_count": len(kept),
            "value_count": sum(len(kept[k][0]) for k in kept),
            "total_size_bytes": 2 * sum(len(kept[k][0]) for k in kept)} for a in EMIT_AXES},
    }
    (filtered / "ingest_stats.json").write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n")
    log(json.dumps(summary, indent=2, sort_keys=True))
    log(f"build ok: {len(kept)} deployments x {len(EMIT_AXES)} axes, {len(index_rows)} samples")


def check_counters(c: collections.Counter) -> None:
    rows = c["rows"]
    if rows == 0:
        fatal("no rows")
    if c["drop_malformed"] > MAX_MALFORMED_SHARE * rows:
        fatal(f"malformed rows {c['drop_malformed']} of {rows}")
    if c["mag_tokens_float_artifact_snapped"] > MAX_ARTIFACT_SHARE * max(1, c["mag_tokens_converted"]):
        fatal(f"{c['mag_tokens_float_artifact_snapped']} float-artifact magnetometer tokens")
    if c["drop_mag_out_of_int16"] > MAX_RANGE_REJECTS:
        fatal(f"{c['drop_mag_out_of_int16']} out-of-int16 triplets")
    if c["dup_timestamp_conflicting"] > MAX_DUP_CONFLICT_SHARE * max(1, c["kept_rows_pre_dedup"]):
        fatal(f"conflicting duplicate timestamps {c['dup_timestamp_conflicting']}")


# ----------------------------------------------------------------------------------------------
# VERIFY path: own tokenizer, integer arithmetic, calendar.timegm
# ----------------------------------------------------------------------------------------------
def split_line(line: str) -> list[str]:
    out, cur, i, n, q = [], [], 0, len(line), False
    while i < n:
        ch = line[i]
        if q:
            if ch == '"':
                if i + 1 < n and line[i + 1] == '"':
                    cur.append('"')
                    i += 1
                else:
                    q = False
            else:
                cur.append(ch)
        elif ch == '"':
            q = True
        elif ch == ",":
            out.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
        i += 1
    if q:
        return None
    out.append("".join(cur))
    return out


def int_milli(tok: str, c=None):
    if c is not None:
        c["mag_tokens_converted"] += 1
    neg = tok.startswith("-")
    body = tok[1:] if neg else tok
    if "." in body:
        ip, fp = body.split(".", 1)
    else:
        ip, fp = body, ""
    if not ip or not ip.isdigit() or (fp and not fp.isdigit()) or ("." in body and not fp):
        fatal(f"verify: bad magnetometer token {tok!r}")
    if len(fp) > 3:
        # float-artifact rule in pure integer arithmetic: |value - n/1000| <= 1e-9
        if len(fp) > 20:
            fatal(f"verify: bad magnetometer token {tok!r}")
        L = len(fp)
        full = int(ip) * 10 ** L + int(fp)              # value = full / 10^L (unsigned)
        q, r = divmod(full * 1000, 10 ** L)
        n = q + (1 if 2 * r > 10 ** L or (2 * r == 10 ** L and q % 2) else 0)
        resid = abs(full * 1000 - n * 10 ** L)           # |value*1000 - n| * 10^L
        if resid * 10 ** 12 > 10 ** L:                   # i.e. |value - n/1000| > 1e-9
            fatal(f"verify: bad magnetometer token {tok!r}")
        if c is not None:
            c["mag_tokens_float_artifact_snapped"] += 1
        return -n if neg else n
    v = int(ip) * 1000 + int((fp + "000")[:3])
    return -v if neg else v


def ts_seconds_verify(ts: str) -> int:
    y, mo, d = int(ts[0:4]), int(ts[5:7]), int(ts[8:10])
    hh, mm, ss = int(ts[11:13]), int(ts[14:16]), int(ts[17:19])
    ms = int(ts[20:23])
    return calendar.timegm((y, mo, d, hh, mm, ss, 0, 0, 0)) + ms / 1000.0


def ingest_verify(csv_path: Path, ref: dict):
    c = collections.Counter()
    per = collections.defaultdict(list)
    native_last = {}
    with open(csv_path, "r", encoding="utf-8", newline="") as fh:
        head = fh.readline().rstrip("\r\n")
        if split_line(head) != HEADER:
            fatal("verify: header mismatch")
        pending = ""
        for raw in fh:
            line = pending + raw
            fields = split_line(line.rstrip("\r\n"))
            if fields is None:          # newline inside a quoted field: keep accumulating
                pending = line
                continue
            pending = ""
            c["rows"] += 1
            f = fields
            ts = f[COL["timestamp"]] if len(f) == len(HEADER) else ""
            ok = (len(f) == len(HEADER) and f[COL["event-id"]].isdigit() and len(ts) == 23
                  and ts[4] == "-" and ts[7] == "-" and ts[10] == " " and ts[13] == ":" and ts[16] == ":"
                  and ts[19] == "." and (ts[:4] + ts[5:7] + ts[8:10] + ts[11:13] + ts[14:16] + ts[17:19] + ts[20:]).isdigit()
                  and f[COL["study-name"]] == STUDY_NAME and f[COL["individual-taxon-canonical-name"]] == TAXON)
            if not ok:
                c["drop_malformed"] += 1
                continue
            key = (f[COL["tag-local-identifier"]], f[COL["individual-local-identifier"]])
            info = ref.get(key)
            if info is None:
                fatal(f"verify: unknown deployment {key}")
            if not is_kept_tag(info):
                c["drop_non_ornitrack_tag"] += 1
                continue
            if f[COL["sensor-type"]] != "gps":
                c["drop_sensor_type_other"] += 1
                if f[COL[MAG_COLS[0]]] or f[COL[MAG_COLS[1]]] or f[COL[MAG_COLS[2]]]:
                    c["drop_sensor_type_other_with_mag"] += 1
                continue
            if f[COL["visible"]] != "true":
                c["drop_invisible"] += 1
                continue
            if (f[COL["algorithm-marked-outlier"]] == "true" or f[COL["manually-marked-outlier"]] == "true"
                    or f[COL["import-marked-outlier"]] == "true"):
                c["drop_outlier_flag"] += 1
                continue
            toks = (f[COL[MAG_COLS[0]]], f[COL[MAG_COLS[1]]], f[COL[MAG_COLS[2]]])
            if not toks[0] or not toks[1] or not toks[2]:
                c["drop_mag_empty"] += 1
                continue
            x, y, z = int_milli(toks[0], c), int_milli(toks[1], c), int_milli(toks[2], c)
            if x == 0 and y == 0 and z == 0:
                c["drop_mag_all_zero"] += 1
                continue
            if max(x, y, z) > 32767 or min(x, y, z) < -32768:
                c["drop_mag_out_of_int16"] += 1
                continue
            if ts < info["deploy_on"] or (info["deploy_off"] and ts > info["deploy_off"]):
                c["drop_outside_deploy_window"] += 1
                continue
            eid = int(f[COL["event-id"]])
            if key in native_last and (ts, eid) < native_last[key]:
                c["native_order_inversions"] += 1
            native_last[key] = (ts, eid)
            c["proto_" + (f[COL["orn:transmission-protocol"]] or "empty")] += 1
            per[key].append((ts, eid, x, y, z))
            c["kept_rows_pre_dedup"] += 1
        if pending:
            fatal("verify: unterminated quoted field at EOF")
    return per, c


def cmd_verify(data_root: Path, manifest_path: Path) -> None:
    dl = data_root / "downloads" / DATASET_ID
    ref = load_reference(dl / REF_NAME)
    per, c = ingest_verify(dl / CSV_NAME, ref)
    kept, excluded = finalize(per, c, ts_seconds_verify)
    check_counters(c)
    stats_path = data_root / "filtered" / DATASET_ID / "ingest_stats.json"
    built = json.loads(stats_path.read_text())
    if built["counters"] != dict(sorted(c.items())):
        fatal(f"verify: counters differ\n built={built['counters']}\n verify={dict(sorted(c.items()))}")
    if built["excluded_deployments"] != excluded:
        fatal("verify: exclusion set differs")
    if len(kept) < MIN_KEPT_SAMPLES:
        fatal(f"verify: only {len(kept)} kept deployments")
    idx_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(l) for l in idx_path.read_text(encoding="utf-8").splitlines() if l.strip()]
    by_path = {r["sample_path"]: r for r in rows}
    if len(by_path) != len(rows):
        fatal("verify: duplicate sample_path in index")
    expected_paths = set()
    totals = collections.Counter()
    counts = collections.Counter()
    for key, (out, steps, stats) in kept.items():
        name = safe_name(*key)
        for axis in EMIT_AXES:
            ai = AXES.index(axis)
            sid = SERIES[axis]
            rel = f"samples/{DATASET_ID}/{sid}/{name}.bin"
            expected_paths.add(rel)
            r = by_path.get(rel)
            if r is None:
                fatal(f"verify: missing index row {rel}")
            vals = [t[2 + ai] for t in out]
            blob = b"".join(v.to_bytes(2, "little", signed=True) for v in vals)
            disk = (data_root / rel).read_bytes()
            if disk != blob:
                fatal(f"verify: sample bytes differ {rel}")
            # independent stats
            cnt = {}
            for v in vals:
                cnt[v] = cnt.get(v, 0) + 1
            mode_n = max(cnt.values())
            exp = {
                "dataset_id": DATASET_ID, "series_id": sid, "numeric_kind": "int", "bit_width": 16,
                "endianness": "little", "element_size_bytes": 2, "sample_size_bytes": 2 * len(vals),
                "value_count": len(vals), "tag_local_identifier": key[0],
                "individual_local_identifier": key[1], "tag_model": ref[key]["model"], "axis": axis,
                "first_timestamp": out[0][0], "last_timestamp": out[-1][0],
                "min": min(vals), "max": max(vals), "distinct_values": len(cnt),
                "mode_share": round(mode_n / len(vals), 6),
                "burst_step_share": stats["burst_share"],
                "sha256": hashlib.sha256(blob).hexdigest(),
            }
            for k, v in exp.items():
                if r.get(k) != v:
                    fatal(f"verify: index {rel} field {k}: index={r.get(k)!r} expected={v!r}")
            if cnt.get(r.get("mode"), -1) != mode_n:
                fatal(f"verify: index mode {r['mode']} of {rel} is not a modal value")
            if len(cnt) < MIN_DISTINCT or len(vals) < MIN_VALUES:
                fatal(f"verify: degenerate sample {rel}")
            totals[sid] += 2 * len(vals)
            counts[sid] += 1
    if set(by_path) != expected_paths:
        fatal(f"verify: index has extra rows {sorted(set(by_path) - expected_paths)[:5]}")
    on_disk = {str(p.relative_to(data_root)) for p in (data_root / "samples" / DATASET_ID).rglob("*.bin")}
    if on_disk != expected_paths:
        fatal(f"verify: stray or missing sample files {sorted(on_disk ^ expected_paths)[:5]}")
    # cross-axis guard: the three axes of one deployment must not be identical streams
    for key, (out, _, _) in kept.items():
        if [t[2] for t in out] == [t[3] for t in out] or [t[3] for t in out] == [t[4] for t in out]:
            fatal(f"verify: identical axes in {key}")
    manifest = tomllib.loads(manifest_path.read_text(encoding="utf-8"))
    for s in manifest["series"]:
        if s.get("role") != "primary":
            continue
        sid = s["id"]
        if s["sample_count"] != counts[sid] or s["total_size_bytes"] != totals[sid]:
            fatal(f"verify: manifest {sid} sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']}"
                  f" != realized {counts[sid]}/{totals[sid]}")
    if {s["id"] for s in manifest["series"] if s.get("role") == "primary"} != set(SERIES.values()):
        fatal("verify: manifest primary series set differs from the emitted axes")
    log(f"verify ok: {len(kept)} deployments, excluded {len(excluded)}, "
        + ", ".join(f"{sid}={counts[sid]} samples/{totals[sid]} B" for sid in sorted(counts)))


# ----------------------------------------------------------------------------------------------
# Metadata checks
# ----------------------------------------------------------------------------------------------
def cmd_check_meta(data_root: Path) -> None:
    dl = data_root / "downloads" / DATASET_ID
    item = json.loads((dl / "item.json").read_text(encoding="utf-8"))
    md = item["metadata"]

    def one(k):
        return [x["value"] for x in md.get(k, [])]
    if item["uuid"] != ITEM_UUID or item["handle"] != HANDLE or item.get("withdrawn"):
        fatal("item uuid/handle/withdrawn mismatch")
    if one("dc.rights") != [RIGHTS] or one("dc.rights.uri") != [RIGHTS_URI]:
        fatal(f"license metadata changed: {one('dc.rights')} {one('dc.rights.uri')}")
    if one("dc.identifier.doi") != [DOI]:
        fatal(f"DOI changed: {one('dc.identifier.doi')}")
    bundles = json.loads((dl / "bundles.json").read_text(encoding="utf-8"))
    got = set()
    for b in bundles["_embedded"]["bundles"]:
        if b["name"] != "ORIGINAL":
            continue
        for s in b["_embedded"]["bitstreams"]["_embedded"]["bitstreams"]:
            got.add((s["uuid"], s["name"], s["sizeBytes"], s["checkSum"]["value"]))
    if got != ORIGINAL_BITSTREAMS:
        fatal(f"ORIGINAL bitstream set changed: {sorted(got)}")
    readme = (dl / README_NAME).read_text(encoding="utf-8")
    if README_LICENSE_LINE not in readme.replace("\r\n", "\n").replace("by the \n", "by the "):
        fatal("README CC0 terms-of-use line not found")
    if "magnetic field raw x: Raw magnetic field values provided by the tag for the X axis. May include an unknown offset." not in readme:
        fatal("README magnetic-field-raw-x definition not found")
    log("check-meta ok: CC0 1.0 Universal, DOI 10.5441/001/1.664, 3 pinned ORIGINAL bitstreams, README terms line")


def cmd_check_csv(data_root: Path) -> None:
    p = data_root / "downloads" / DATASET_ID / CSV_NAME
    with open(p, newline="", encoding="utf-8") as fh:
        rd = csv.reader(fh)
        if next(rd) != HEADER:
            fatal("study CSV header differs from pinned header")
        n = 0
        for row in rd:
            if len(row) != len(HEADER) or row[COL["study-name"]] != STUDY_NAME:
                fatal(f"study CSV row {n + 2} malformed")
            n += 1
            if n >= 20000:
                break
    if n < 20000:
        fatal(f"study CSV has only {n} rows")
    ref = load_reference(p.parent / REF_NAME)
    if len(ref) != 62 or sum(is_kept_tag(v) for v in ref.values()) != 61:
        fatal("reference data no longer has 62 deployments / 61 OrniTrack")
    log("check-csv ok: pinned header, first 20,000 rows well formed, reference 62 deployments / 61 OrniTrack")


# ----------------------------------------------------------------------------------------------
# Self-test
# ----------------------------------------------------------------------------------------------
def _row(eid, ts, tag, ind, mag, visible="true", alg="", man="", imp="false", sensor="gps", proto="GPRS"):
    d = {h: "" for h in HEADER}
    d.update({"event-id": str(eid), "visible": visible, "timestamp": ts, "algorithm-marked-outlier": alg,
              "manually-marked-outlier": man, "import-marked-outlier": imp, "sensor-type": sensor,
              "orn:transmission-protocol": proto, "individual-taxon-canonical-name": TAXON,
              "tag-local-identifier": tag, "individual-local-identifier": ind, "study-name": STUDY_NAME})
    for col, v in zip(MAG_COLS, mag):
        d[col] = v
    return [d[h] for h in HEADER]


def cmd_selftest() -> None:
    global MIN_VALUES, MIN_KEPT_SAMPLES
    import random
    rnd = random.Random(7)
    tmp = Path(tempfile.mkdtemp(prefix="grayhawk_selftest_"))
    try:
        dl = tmp / "downloads" / DATASET_ID
        dl.mkdir(parents=True)
        refh = ["tag-id", "animal-id", "animal-taxon", "deploy-on-date", "deploy-off-date", "attachment-type",
                "tag-manufacturer-name", "tag-model"]
        refrows = [
            ["1", "Orange 0/D", TAXON, "2020-01-01 00:00:00.000", "", "backpack-harness", "Ornitela", "OrniTrack-10"],
            ["1", "Black 1/3", TAXON, "2021-01-01 00:00:00.000", "2021-12-31 00:00:00.000", "backpack-harness", "Ornitela", "OrniTrack-10E"],
            ["2", "Red, 2", TAXON, "2020-01-01 00:00:00.000", "", "backpack-harness", "Ornitela", "OrniTrack-10E"],
            ["9", "CTT", TAXON, "2020-01-01 00:00:00.000", "", "backpack-harness", "Cellular Tracking Technologies", "ES420"],
            ["3", "Burst", TAXON, "2020-01-01 00:00:00.000", "", "backpack-harness", "Ornitela", "OrniTrack-10"],
            ["4", "Short", TAXON, "2020-01-01 00:00:00.000", "", "backpack-harness", "Ornitela", "OrniTrack-10"],
        ]
        with open(dl / REF_NAME, "w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(refh)
            w.writerows(refrows)
        rows, eid = [], 100
        expect = collections.defaultdict(list)

        def tok(v):
            s = f"{v / 1000:.3f}".rstrip("0").rstrip(".")
            return s if s not in ("-0", "") else "0.0"

        def emit(tag, ind, start, step, n, keep=True):
            nonlocal eid
            base = calendar.timegm(time_tuple(start))
            for i in range(n):
                eid += 1
                t = datetime.fromtimestamp(base + i * step, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S.000")
                mag = [rnd.randint(-900, 900), rnd.randint(-900, 900), rnd.randint(-300, 1300)]
                if mag == [0, 0, 0]:
                    mag = [1, 0, 0]
                rows.append(_row(eid, t, tag, ind, [tok(v) for v in mag]))
                if keep:
                    expect[(tag, ind)].append(tuple(mag))
        emit("1", "Orange 0/D", "2020-02-01 00:00:00", 1800, 1300)
        emit("1", "Black 1/3", "2021-02-01 00:00:00", 3600, 1100)
        emit("2", "Red, 2", "2020-03-01 00:00:00", 1800, 1200)
        emit("9", "CTT", "2020-03-01 00:00:00", 1800, 50, keep=False)
        emit("3", "Burst", "2020-03-01 00:00:00", 60, 1500, keep=False)
        emit("4", "Short", "2020-03-01 00:00:00", 1800, 999, keep=False)
        # rows that must be dropped
        eid += 1; rows.append(_row(eid, "2020-02-05 00:00:01.000", "1", "Orange 0/D", ["0.1", "0.2", "0.3"], visible="false"))
        eid += 1; rows.append(_row(eid, "2020-02-05 00:00:02.000", "1", "Orange 0/D", ["0.1", "0.2", "0.3"], alg="true"))
        eid += 1; rows.append(_row(eid, "2020-02-05 00:00:03.000", "1", "Orange 0/D", ["0.0", "0.0", "0.0"]))
        eid += 1; rows.append(_row(eid, "2020-02-05 00:00:04.000", "1", "Orange 0/D", ["", "", ""]))
        eid += 1; rows.append(_row(eid, "2020-02-05 00:00:05.000", "1", "Orange 0/D", ["1672.5", "0.2", "0.3"]))
        eid += 1; rows.append(_row(eid, "2020-02-05 00:00:06.000", "1", "Orange 0/D", ["0.1", "0.2", "0.3"], sensor="acceleration"))
        eid += 1; rows.append(_row(eid, "2020-02-05 00:00:07.000", "1", "Orange 0/D", ["0.1", "0.2", "0.3"], man="true"))
        eid += 1; rows.append(_row(eid, "2019-02-05 00:00:07.000", "1", "Orange 0/D", ["0.1", "0.2", "0.3"]))
        # duplicate timestamp (higher event-id, conflicting value) -> dropped
        dup_ts = rows[5][COL["timestamp"]]
        eid += 1; rows.append(_row(eid, dup_ts, "1", "Orange 0/D", ["0.5", "0.5", "0.5"], proto="SMS"))
        rnd.shuffle(rows)  # native order deliberately scrambled; build must sort by (timestamp, event-id)
        with open(dl / CSV_NAME, "w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh, lineterminator="\n")
            w.writerow(HEADER)
            w.writerows(rows)
        # unit checks
        assert dec_to_milli("-0.5197".rstrip("7")) == -519 and int_milli("-0.519") == -519
        assert dec_to_milli("1.3") == 1300 == int_milli("1.3") and int_milli("-0.0") == 0
        assert dec_to_milli("12") == 12000 == int_milli("12")
        for t, want in (("0.14400000000000002", 144), ("-0.08600000000000001", -86),
                        ("0.5660000000000001", 566), ("-0.026000000000000002", -26),
                        ("0.28499999999999998", 285), ("1.2999999999999998", 1300)):
            cc = collections.Counter()
            assert dec_to_milli(t, cc) == want == int_milli(t), t
            assert cc["mag_tokens_float_artifact_snapped"] == 1
        for t in ("0.1445", "0.14400001", "0.1440000000000000000000002"):
            for fn in (dec_to_milli, int_milli):
                try:
                    fn(t)
                except SystemExit:
                    pass
                else:
                    raise AssertionError(f"{fn.__name__} accepted {t!r}")
        assert split_line('a,"b, c",d') == ["a", "b, c", "d"] and split_line('"x""y",z') == ['x"y', "z"]
        assert abs(ts_seconds_verify("2021-03-04 05:06:07.250") - ts_seconds_build("2021-03-04 05:06:07.250")) < 1e-6
        cmd_build(tmp)
        stats = json.loads((tmp / "filtered" / DATASET_ID / "ingest_stats.json").read_text())
        exc = stats["excluded_deployments"]
        assert set(exc) == {"3|Burst", "4|Short"}, exc
        cnt = stats["counters"]
        for k in ("drop_invisible", "drop_outlier_flag", "drop_mag_all_zero", "drop_mag_empty",
                  "drop_mag_out_of_int16", "drop_sensor_type_other", "drop_outside_deploy_window",
                  "dup_timestamp_dropped", "dup_timestamp_conflicting"):
            assert cnt.get(k) in (1, 2), (k, cnt.get(k))
        assert cnt["drop_outlier_flag"] == 2 and cnt["drop_non_ornitrack_tag"] == 50
        for key, mags in expect.items():
            for axis in EMIT_AXES:
                ai = AXES.index(axis)
                b = (tmp / "samples" / DATASET_ID / SERIES[axis] / f"{safe_name(*key)}.bin").read_bytes()
                got = list(struct.unpack(f"<{len(b) // 2}h", b))
                assert got == [m[ai] for m in mags], (key, axis)
        man = tmp / "m.toml"
        tot = stats["series_totals"]
        man.write_text("".join(
            f'[[series]]\nid = "{sid}"\nrole = "primary"\nsample_count = {t["sample_count"]}\n'
            f'total_size_bytes = {t["total_size_bytes"]}\n' for sid, t in tot.items()))
        saved = MIN_KEPT_SAMPLES
        MIN_KEPT_SAMPLES = 3
        try:
            cmd_verify(tmp, man)
            # tamper detection
            p = tmp / "samples" / DATASET_ID / SERIES["y"] / f"{safe_name('2', 'Red, 2')}.bin"
            b = bytearray(p.read_bytes()); b[10] ^= 1; p.write_bytes(bytes(b))
            try:
                cmd_verify(tmp, man)
            except SystemExit as e:
                assert "bytes differ" in str(e), e
            else:
                raise AssertionError("tamper not detected")
        finally:
            MIN_KEPT_SAMPLES = saved
        log("selftest ok")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def time_tuple(s: str):
    return (int(s[0:4]), int(s[5:7]), int(s[8:10]), int(s[11:13]), int(s[14:16]), int(s[17:19]), 0, 0, 0)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["selftest", "check-meta", "check-csv", "build", "verify"])
    ap.add_argument("--data-root", type=Path)
    ap.add_argument("--manifest", type=Path)
    a = ap.parse_args()
    if a.cmd == "selftest":
        global MIN_KEPT_SAMPLES
        saved = MIN_KEPT_SAMPLES
        MIN_KEPT_SAMPLES = 3
        try:
            cmd_selftest()
        finally:
            MIN_KEPT_SAMPLES = saved
    elif a.cmd == "check-meta":
        cmd_check_meta(a.data_root)
    elif a.cmd == "check-csv":
        cmd_check_csv(a.data_root)
    elif a.cmd == "build":
        cmd_build(a.data_root)
    elif a.cmd == "verify":
        cmd_verify(a.data_root, a.manifest)


if __name__ == "__main__":
    main()
