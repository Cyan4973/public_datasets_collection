#!/usr/bin/env python3
"""Movebank 'White-bearded wildebeest in Kenya': Lotek WildCell collar activity X:Y -> uint8.

Subcommands
  check-item <item.json> <bundles.json>   license, DOI and bitstream identity
  check-readme <README.txt>               CC0 terms + tag-tech-spec definition
  check-ref <reference-data.csv>          reference-data schema and deployments
  check-acc <accessory.csv>               full structural scan of the accessory table
  selftest                                synthetic end-to-end test of build+verify
  build  --data-root DIR                  emit samples + index
  verify --data-root DIR                  independent re-derivation and checks

Pure standard library. build parses with the csv module; verify parses every
line with an independent split-based parser and re-derives the deployment
selection, sample bytes and statistics from scratch.
"""
from __future__ import annotations

import argparse
import collections
import csv
import datetime as dt
import hashlib
import json
import re
import shutil
import sys
import tempfile
from pathlib import Path

DATASET_ID = "movebank_lotek_collar_activity_xy_u8"
SERIES_ID = "lotek_activity_xy_u8"
STUDY_NAME = "White-bearded wildebeest in Kenya"
ITEM_UUID = "5b6706c8-e7e5-46e4-82ba-da5a82324298"
DOI = "doi:10.5441/001/1.h0t27719"

BITSTREAMS = {
    # local name: (uuid, upstream name, size, md5)
    "accessory.csv": ("a2675fbc-6c23-43e2-9b67-966e4dd71c77",
                      "White-bearded wildebeest in Kenya-accessory.csv",
                      192738961, "65db4b9f755de53a784cabeb1a0f1cbb"),
    "reference-data.csv": ("62a3e43e-faa8-4e8e-83b5-93c6204bdc45",
                           "White-bearded wildebeest in Kenya-reference-data.csv",
                           9770, "9a442ebb35eece154a0dec5fb1c47499"),
    "README.txt": ("e0281ca4-c3da-4571-a499-de967f151c1a", "README.txt",
                   13782, "75ebd9526ffb9ad97ad376e3fb5b4353"),
}

ACC_HEADER = [
    "event-id", "visible", "timestamp", "external-temperature", "tag-tech-spec",
    "sensor-type", "individual-taxon-canonical-name", "tag-local-identifier",
    "individual-local-identifier", "study-name",
]
REF_HEADER = [
    "tag-id", "animal-id", "animal-taxon", "deploy-on-date", "deploy-off-date",
    "animal-death-comments", "animal-life-stage", "animal-sex", "attachment-type",
    "deploy-on-latitude", "deploy-on-longitude", "deployment-end-comments",
    "deployment-end-type", "deployment-id", "duty-cycle", "manipulation-type",
    "study-site", "tag-manufacturer-name", "tag-model",
]
EXPECTED_REF_ROWS = 36
ACTIVITY_SENSOR = "accessory-measurements"
TS_RE = re.compile(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d{3}")
# canonical decimal integers, at most 3 digits each; range 0..255 checked after
SPEC_RE = re.compile(r"(0|[1-9]\d{0,2}):(0|[1-9]\d{0,2})")
CODE_MAX = 255
STEP_SECONDS = 300             # documented 5-minute summary interval
MIN_ROWS = 100_000             # check-acc sanity floor for the real table
MIN_VALUES = 1000              # drop deployments with fewer emitted values
MAX_BAD_ROW_FRACTION = 0.01    # structural / malformed rows tolerated (then dropped)
# degeneracy (deployments failing are excluded in build; verify re-derives)
MIN_DISTINCT_VALUES = 16
MAX_MODE_SHARE = 0.9
# floors
FLOOR_VALUES = 10_000
FLOOR_MEDIAN = 1_000


def log(msg: str) -> None:
    print(msg, flush=True)


def fail(msg: str) -> "NoReturn":  # type: ignore[name-defined]
    print(f"FATAL: {msg}", file=sys.stderr, flush=True)
    raise SystemExit(1)


# --------------------------------------------------------------------------
# reference data (shared, re-applied in verify)
# --------------------------------------------------------------------------

def load_ref(path: Path, expected_rows: int = EXPECTED_REF_ROWS) -> list[dict]:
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
            if row["tag-manufacturer-name"] != "Lotek" or row["tag-model"] != "WildCell GPS":
                fail(f"reference row {i}: unexpected tag {row['tag-manufacturer-name']!r} {row['tag-model']!r}")
            if row["animal-taxon"] != "Connochaetes taurinus":
                fail(f"reference row {i}: unexpected taxon {row['animal-taxon']!r}")
            if not re.fullmatch(r"[0-9]+", row["tag-id"]) or not re.fullmatch(r"[A-Za-z0-9]+", row["animal-id"]):
                fail(f"reference row {i}: unexpected tag/animal id {row['tag-id']!r} {row['animal-id']!r}")
            rows.append(row)
    if len(rows) != expected_rows:
        fail(f"reference has {len(rows)} deployments, expected {expected_rows}")
    ids = [r["deployment-id"] for r in rows]
    if len(set(ids)) != len(ids):
        fail("duplicate deployment-id in reference data")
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
    return f"d{row['ordinal']:02d}_tag{row['tag-id']}_{row['animal-id']}"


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


README_NEEDLES = [
    "This data file is licensed by the Creative Commons Zero (CC0 1.0) license",
    "http://creativecommons.org/publicdomain/zero/1.0",
    'THIS DATASET: Values are activity X and activity Y, separated by ":". '
    "Activity values are provided by Lotek collars and represent results summarized in 5-minute intervals.",
    STUDY_NAME,
]


def cmd_check_readme(path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    for n in README_NEEDLES:
        if n not in text:
            fail(f"README lacks {n!r}")
    log("check-readme ok: CC0 1.0 terms and tag-tech-spec (activity X:Y) definition present")


def cmd_check_ref(path: Path, expected_rows: int = EXPECTED_REF_ROWS) -> None:
    rows = load_ref(path, expected_rows)
    sites = collections.Counter(r["study-site"] for r in rows)
    log(f"check-ref ok: deployments={len(rows)} tags={len({r['tag-id'] for r in rows})} sites={dict(sites)}")


def parse_acc_row(rec: list[str]):
    """Validate one csv-module row; returns (reason, data).

    reason is None for a kept activity row, 'drop:<why>' for a well-formed row
    that is not an activity value (other sensor type, empty spec), and
    'bad:<why>' for a structurally invalid or malformed row."""
    if len(rec) != len(ACC_HEADER):
        return "bad:field_count", None
    (event_id, visible, ts, _temp, spec, sensor, _taxon, tag, ind, study) = rec
    if study != STUDY_NAME:
        return "bad:study_name", None
    if not event_id.isdigit():
        return "bad:event_id", None
    if not TS_RE.fullmatch(ts):
        return "bad:timestamp", None
    if visible not in ("true", "false"):
        return "bad:visible", None
    if sensor != ACTIVITY_SENSOR:
        return f"drop:sensor_type_{sensor or 'empty'}", None
    if spec == "":
        return "drop:empty_tag_tech_spec", None
    m = SPEC_RE.fullmatch(spec)
    if not m:
        return "bad:malformed_tag_tech_spec", None
    x, y = int(m.group(1)), int(m.group(2))
    if x > CODE_MAX or y > CODE_MAX:
        return "bad:activity_out_of_0_255", None
    return None, (event_id, visible, ts, tag, ind, x, y)


def cmd_check_acc(path: Path, min_rows: int = MIN_ROWS) -> None:
    with open(path, newline="", encoding="utf-8") as f:
        reader = csv.reader(f)
        header = next(reader)
        if header != ACC_HEADER:
            fail(f"accessory header mismatch: {header}")
        n = 0
        reasons = collections.Counter()
        pairs = collections.Counter()
        lo, hi = CODE_MAX, 0
        for rec in reader:
            n += 1
            reason, data = parse_acc_row(rec)
            if reason:
                reasons[reason] += 1
                continue
            pairs[(data[3], data[4])] += 1
            lo = min(lo, data[5], data[6])
            hi = max(hi, data[5], data[6])
    nbad = sum(v for k, v in reasons.items() if k.startswith("bad:"))
    nkeep = n - sum(reasons.values())
    if n < min_rows or nkeep < min_rows:
        fail(f"accessory table has only {n} rows ({nkeep} valid activity rows)")
    if nbad > MAX_BAD_ROW_FRACTION * n:
        fail(f"{nbad} of {n} rows invalid: {dict(reasons)}")
    if hi == 0:
        fail("every activity value is 0")
    log(f"check-acc ok: rows={n} activity_rows={nkeep} other={dict(reasons)} "
        f"tag_individual_pairs={len(pairs)} value_range={lo}..{hi}")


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
    counts = collections.Counter(buf)
    xs, ys = buf[0::2], buf[1::2]
    mode_value, mode_count = max(counts.items(), key=lambda kv: (kv[1], -kv[0]))
    return {
        "min": min(buf), "max": max(buf),
        "distinct_values": len(counts),
        "mode_value": mode_value,
        "mode_share": round(mode_count / len(buf), 6),
        "zero_share": round(counts.get(0, 0) / len(buf), 6),
        "zero_share_x": round(xs.count(0) / len(xs), 6),
        "zero_share_y": round(ys.count(0) / len(ys), 6),
        "axis_min": [min(xs), min(ys)], "axis_max": [max(xs), max(ys)],
    }


def degenerate(st: dict) -> str | None:
    if st["max"] == 0:
        return "all_zero"
    if any(lo == hi for lo, hi in zip(st["axis_min"], st["axis_max"])):
        return "constant_axis"
    if st["distinct_values"] < MIN_DISTINCT_VALUES:
        return "too_few_distinct_values"
    if st["mode_share"] > MAX_MODE_SHARE:
        return "mode_dominated"
    return None


def check_input_sizes(p: dict) -> tuple[Path, Path]:
    acc_path = p["downloads"] / "accessory.csv"
    ref_path = p["downloads"] / "reference-data.csv"
    for local, path in (("accessory.csv", acc_path), ("reference-data.csv", ref_path)):
        if not path.is_file():
            fail(f"missing local input {path}; run download.sh")
        size = BITSTREAMS[local][2]
        if path.stat().st_size != size:
            fail(f"{path} size {path.stat().st_size} != {size}")
    return acc_path, ref_path


def cmd_build(data_root: Path, expected_rows: int = EXPECTED_REF_ROWS) -> None:
    p = paths(data_root)
    acc_path, ref_path = check_input_sizes(p)
    ref = load_ref(ref_path, expected_rows)
    windows = collections.defaultdict(list)   # (individual, tag) -> [(on, off, row)]
    for r in ref:
        windows[(r["animal-id"], r["tag-id"])].append((r["deploy-on-date"], r["deploy-off-date"], r))

    counters = collections.Counter()
    reasons = collections.Counter()
    recs: dict[str, list] = collections.defaultdict(list)   # deployment-id -> [(ts, ev, x, y)]
    with open(acc_path, newline="", encoding="utf-8") as f:
        reader = csv.reader(f)
        if next(reader) != ACC_HEADER:
            fail("accessory header mismatch")
        for rec in reader:
            counters["rows_total"] += 1
            reason, data = parse_acc_row(rec)
            if reason:
                reasons[reason] += 1
                continue
            event_id, visible, ts, tag, ind, x, y = data
            if visible != "true":
                counters["dropped_visible_false"] += 1
                continue
            match = [w for w in windows.get((ind, tag), []) if w[0] <= ts <= w[1]]
            if not match:
                counters["dropped_outside_every_window"] += 1
                continue
            recs[match[0][2]["deployment-id"]].append((ts, int(event_id), x, y))
    nbad = sum(v for k, v in reasons.items() if k.startswith("bad:"))
    if nbad > MAX_BAD_ROW_FRACTION * counters["rows_total"]:
        fail(f"too many invalid rows: {dict(reasons)}")

    out_dir = p["samples"]
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True)
    p["index"].parent.mkdir(parents=True, exist_ok=True)
    p["filtered"].mkdir(parents=True, exist_ok=True)

    dropped_deployments = []
    index_rows = []
    for r in ref:
        did = r["deployment-id"]
        lst = sorted(recs.get(did, []), key=lambda t: (t[0], t[1]))
        evs = [t[1] for t in lst]
        if len(set(evs)) != len(evs):
            fail(f"repeated event-id in deployment {did}")
        nvals = 2 * len(lst)
        if nvals < MIN_VALUES:
            dropped_deployments.append({"deployment_id": did, "reason": "under_1000_values", "records": len(lst)})
            continue
        buf = bytes(v for t in lst for v in (t[2], t[3]))
        st = series_stats(buf)
        deg = degenerate(st)
        if deg:
            dropped_deployments.append({"deployment_id": did, "reason": deg, "records": len(lst), **st})
            continue
        tss = [t[0] for t in lst]
        tsd = [parse_ts(s) for s in tss]
        steps = [(b - a).total_seconds() for a, b in zip(tsd, tsd[1:])]
        name = sample_name(r)
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{name}.bin"
        (data_root / rel).write_bytes(buf)
        counters["records_emitted"] += len(lst)
        index_rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_id": name,
            "sample_path": rel, "numeric_kind": "uint", "bit_width": 8,
            "endianness": "little", "element_size_bytes": 1,
            "sample_size_bytes": len(buf), "value_count": len(buf),
            "sha256": hashlib.sha256(buf).hexdigest(),
            "deployment_id": did, "individual": r["animal-id"], "tag_id": r["tag-id"],
            "study_site": r["study-site"],
            "deploy_on": r["deploy-on-date"], "deploy_off": r["deploy-off-date"],
            "records": len(lst), "first_timestamp": tss[0], "last_timestamp": tss[-1],
            "same_timestamp_records": sum(1 for s in steps if s == 0),
            "non_300s_steps": sum(1 for s in steps if s != STEP_SECONDS),
            **st,
        })
    with open(p["index"], "w", encoding="utf-8") as f:
        for row in index_rows:
            f.write(json.dumps(row, sort_keys=True) + "\n")
    values = sorted(r["value_count"] for r in index_rows)
    total_bytes = sum(r["sample_size_bytes"] for r in index_rows)
    agg = hashlib.sha256("".join(r["sha256"] for r in index_rows).encode()).hexdigest()
    all_counts = collections.Counter()
    for r in index_rows:
        all_counts.update((data_root / r["sample_path"]).read_bytes())
    summary = {
        "rows": dict(counters), "row_reasons": dict(reasons),
        "deployments_reference": len(ref), "samples": len(index_rows),
        "dropped_deployments": dropped_deployments,
        "dropped_deployment_reasons": dict(collections.Counter(d["reason"] for d in dropped_deployments)),
        "total_values": sum(values), "total_bytes": total_bytes,
        "median_values": median(values), "min_values": values[0] if values else 0,
        "max_values": values[-1] if values else 0, "aggregate_sha256": agg,
        "overall_zero_share": round(all_counts.get(0, 0) / max(1, sum(values)), 6),
        "overall_distinct_values": len(all_counts),
    }
    (p["filtered"] / "ingest_stats.json").write_text(json.dumps(summary, indent=1, sort_keys=True) + "\n")
    log(json.dumps({k: v for k, v in summary.items() if k != "dropped_deployments"}, sort_keys=True))
    for d in dropped_deployments:
        log("dropped_deployment " + json.dumps(d, sort_keys=True))
    for r in index_rows:
        log(f"sample {r['sample_id']} values={r['value_count']} zero_x={r['zero_share_x']} "
            f"zero_y={r['zero_share_y']} mode={r['mode_value']}@{r['mode_share']} "
            f"distinct={r['distinct_values']} max={r['max']} non300={r['non_300s_steps']} "
            f"same_ts={r['same_timestamp_records']}")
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
    if sum(values) < FLOOR_VALUES and sum(values) < 100_000:
        fail("primary floor not met")
    if median(values) < FLOOR_MEDIAN:
        fail(f"median sample {median(values)} values below {FLOOR_MEDIAN}")


# --------------------------------------------------------------------------
# verify (independent parser and re-derivation)
# --------------------------------------------------------------------------

def split_line(line: str) -> list[str] | None:
    """Independent parser for this table: quoted fields never contain commas
    or quotes, so a plain split followed by quote stripping is exact."""
    out = []
    for fld in line.split(","):
        if fld.startswith('"'):
            if len(fld) < 2 or not fld.endswith('"') or '"' in fld[1:-1]:
                return None
            fld = fld[1:-1]
        elif '"' in fld:
            return None
        out.append(fld)
    return out


def verify_spec(spec: str) -> tuple[int, int] | None:
    """Independent X:Y check: two canonical decimal integers in 0..255."""
    parts = spec.split(":")
    if len(parts) != 2:
        return None
    vals = []
    for t in parts:
        if not t.isdigit() or not t.isascii() or (len(t) > 1 and t[0] == "0") or len(t) > 3:
            return None
        v = int(t)
        if v > 255:
            return None
        vals.append(v)
    return vals[0], vals[1]


def cmd_verify(data_root: Path, expected_rows: int = EXPECTED_REF_ROWS) -> None:
    p = paths(data_root)
    acc_path, ref_path = check_input_sizes(p)
    ref = load_ref(ref_path, expected_rows)
    by_key = collections.defaultdict(list)
    for r in ref:
        by_key[(r["animal-id"], r["tag-id"])].append(r)

    acc: dict[str, list] = collections.defaultdict(list)
    rows = invalid = not_activity = 0
    with open(acc_path, "rb") as f:
        header = f.readline().decode("utf-8").rstrip("\r\n")
        if split_line(header) != ACC_HEADER:
            fail("accessory header mismatch (verify parser)")
        for raw_line in f:
            rows += 1
            fl = split_line(raw_line.decode("utf-8").rstrip("\r\n"))
            if (fl is None or len(fl) != 10 or fl[9] != STUDY_NAME or not fl[0].isdigit()
                    or not TS_RE.fullmatch(fl[2]) or fl[1] not in ("true", "false")):
                invalid += 1
                continue
            if fl[5] != ACTIVITY_SENSOR or fl[4] == "":
                not_activity += 1
                continue
            xy = verify_spec(fl[4])
            if xy is None:
                invalid += 1
                continue
            if fl[1] != "true":
                continue
            ts = fl[2]
            owner = None
            for r in by_key.get((fl[8], fl[7]), ()):
                if r["deploy-on-date"] <= ts <= r["deploy-off-date"]:
                    owner = r
                    break
            if owner is None:
                continue
            acc[owner["deployment-id"]].append((ts, int(fl[0]), xy))
    if invalid > MAX_BAD_ROW_FRACTION * rows:
        fail(f"verify: {invalid} invalid rows of {rows}")

    expected = []
    for r in ref:
        lst = sorted(acc.get(r["deployment-id"], ()))
        if len({ev for _, ev, _ in lst}) != len(lst):
            fail(f"verify: repeated event-id in {r['deployment-id']}")
        seq = [v for _, _, xy in lst for v in xy]
        if len(seq) < MIN_VALUES:
            continue
        counts = collections.Counter(seq)
        xs, ys = seq[0::2], seq[1::2]
        if (max(seq) == 0 or len(set(xs)) == 1 or len(set(ys)) == 1
                or len(counts) < MIN_DISTINCT_VALUES
                or max(counts.values()) / len(seq) > MAX_MODE_SHARE):
            continue
        same_ts = sum(1 for a, b in zip(lst, lst[1:]) if a[0] == b[0])
        expected.append((sample_name(r), r, seq, counts, len(lst), same_ts))

    index = [json.loads(l) for l in p["index"].read_text(encoding="utf-8").splitlines() if l.strip()]
    if [e[0] for e in expected] != [row["sample_id"] for row in index]:
        fail(f"sample set mismatch: expected {[e[0] for e in expected]} index {[r['sample_id'] for r in index]}")
    on_disk = sorted(x.name for x in p["samples"].iterdir())
    if on_disk != sorted(f"{e[0]}.bin" for e in expected):
        fail("sample directory contains unexpected or missing files")
    values = []
    for (name, r, seq, counts, nrec, same_ts), row in zip(expected, index):
        want = bytes(seq)
        got = (data_root / row["sample_path"]).read_bytes()
        if got != want:
            fail(f"{name}: sample bytes differ from independent re-derivation")
        checks = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint",
            "bit_width": 8, "endianness": "little", "element_size_bytes": 1,
            "sample_size_bytes": len(want), "value_count": len(seq),
            "sha256": hashlib.sha256(want).hexdigest(), "deployment_id": r["deployment-id"],
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}.bin",
            "min": min(seq), "max": max(seq), "distinct_values": len(counts),
            "records": nrec, "same_timestamp_records": same_ts,
            "zero_share": round(counts.get(0, 0) / len(seq), 6),
        }
        for k, v in checks.items():
            if row.get(k) != v:
                fail(f"{name}: index {k}={row.get(k)!r} expected {v!r}")
        values.append(len(seq))
    check_floors(sorted(values))
    stats = json.loads((p["filtered"] / "ingest_stats.json").read_text(encoding="utf-8"))
    if stats["samples"] != len(index) or stats["total_values"] != sum(values):
        fail("ingest_stats.json disagrees with verify re-derivation")
    log(f"verify ok: rows={rows} invalid_rows={invalid} non_activity_rows={not_activity} "
        f"samples={len(index)} values={sum(values)} bytes={sum(values)} "
        f"median_values={median(sorted(values))}")


# --------------------------------------------------------------------------
# synthetic self-test
# --------------------------------------------------------------------------

def cmd_selftest() -> None:
    import random
    rnd = random.Random(11)
    tmp = Path(tempfile.mkdtemp(prefix="lotek_selftest_"))
    n_ref = 6
    try:
        dl = tmp / "downloads" / DATASET_ID
        dl.mkdir(parents=True)
        base = {k: "" for k in REF_HEADER}
        base.update({"animal-taxon": "Connochaetes taurinus", "tag-manufacturer-name": "Lotek",
                     "tag-model": "WildCell GPS", "study-site": "Mara",
                     "duty-cycle": "16 fixes/day: hourly 06:00-18:00; 3-hourly 18:00-06:00 (local time)"})
        refs = []
        for i in range(n_ref):
            r = dict(base)
            r.update({"tag-id": str(2800 + i), "animal-id": f"Animal{i}",
                      "deploy-on-date": "2010-05-01 00:00:00.000",
                      "deploy-off-date": "2010-05-10 23:59:00.000",
                      "deployment-id": f"{2800 + i}_Animal{i}"})
            refs.append(r)
        with open(dl / "reference-data.csv", "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f, lineterminator="\r\n")
            w.writerow(REF_HEADER)
            for r in refs:
                w.writerow([r[k] for k in REF_HEADER])

        lines = [",".join(ACC_HEADER)]
        ev = [16534651000]
        t0 = dt.datetime(2010, 5, 1, 0, 0)

        def row(i, minute, spec, sensor=ACTIVITY_SENSOR, vis="true", ind=None, evid=None):
            ev[0] += 1
            t = (t0 + dt.timedelta(minutes=minute)).strftime("%Y-%m-%d %H:%M:%S.000")
            e = ev[0] if evid is None else evid
            return (f'{e},{vis},{t},21.0,"{spec}","{sensor}","Connochaetes taurinus",'
                    f'"{2800 + i}","{ind or f"Animal{i}"}","{STUDY_NAME}"')

        planted: dict[int, list[int]] = {}
        body = []
        for i in range(n_ref):
            n = 2000 if i != 3 else 100               # deployment 3: under 1000 values
            recs = []
            for k in range(n):
                if i == 1:
                    x, y = 0, 0                       # all-zero collar (like 30073)
                elif i == 2:
                    x, y = 0, rnd.choice([0, 0, rnd.randint(0, 255)])   # dead X axis
                else:
                    x = rnd.choice([0, 0, rnd.randint(0, 120)])
                    y = rnd.choice([0, rnd.randint(0, 255)])
                recs.append((5 * k, x, y))
            if i == 0:
                recs[0] = (0, 0, 255)
                recs[1] = (5, 255, 0)
            planted[i] = recs
        # same-timestamp distinct record (kept, after the earlier event-id)
        planted[0].insert(11, (50, 7, 9))
        for i, recs in planted.items():
            for minute, x, y in recs:
                body.append((i, minute, f"{x}:{y}"))
        rnd.shuffle(body)                              # rows out of order on purpose
        for i, minute, spec in body:
            lines.append(row(i, minute, spec))
        # event-ids follow the shuffled file order, so the expected sample is
        # rebuilt from the written lines: sort by (timestamp, event-id).
        written0 = []
        for l in lines[1:]:
            fl = l.split(",")
            if fl[7] == '"2800"':
                x, y = map(int, fl[4].strip('"').split(":"))
                written0.append((fl[2], int(fl[0]), x, y))
        written0.sort()
        want0 = [v for t in written0 for v in (t[2], t[3])]
        # rows that must be dropped and counted
        lines.append(row(0, 5000, "", ))                          # empty spec (drop)
        lines.append(row(0, 5005, "12:", ))                       # malformed
        lines.append(row(0, 5010, "256:3"))                       # out of range
        lines.append(row(0, 5015, "07:3"))                        # non-canonical
        lines.append(row(0, 5020, "15.0:3"))                      # non-integral
        lines.append(row(0, 5025, "1:2", sensor="gps"))           # other sensor type
        lines.append(row(0, 5030, "1:2", vis="false"))            # visible false
        lines.append(row(0, 60 * 24 * 20, "1:2"))                 # after deploy-off
        lines.append(row(0, 5035, "1:2", ind="Stranger"))         # unknown individual
        # filler outside every window so check-acc sees a realistic row count
        for k in range(2000):
            lines.append(row(4, 60 * 24 * 30 + 5 * k, f"{k % 256}:{(3 * k) % 256}"))
        (dl / "accessory.csv").write_text("\r\n".join(lines) + "\r\n", encoding="utf-8")

        cmd_check_ref(dl / "reference-data.csv", n_ref)
        cmd_check_acc(dl / "accessory.csv", min_rows=1000)
        global BITSTREAMS
        saved = BITSTREAMS
        BITSTREAMS = dict(saved)
        for local in ("accessory.csv", "reference-data.csv"):
            BITSTREAMS[local] = saved[local][:2] + ((dl / local).stat().st_size,) + saved[local][3:]
        try:
            cmd_build(tmp, n_ref)
            cmd_verify(tmp, n_ref)
            idx = [json.loads(l) for l in (tmp / "index" / DATASET_ID / "samples.jsonl").read_text().splitlines()]
            got = {r["deployment_id"]: r for r in idx}
            if sorted(got) != sorted([refs[0]["deployment-id"], refs[4]["deployment-id"], refs[5]["deployment-id"]]):
                fail(f"selftest: unexpected sample set {sorted(got)}")
            buf0 = (tmp / got[refs[0]["deployment-id"]]["sample_path"]).read_bytes()
            if list(buf0) != want0:
                fail("selftest: planted values differ for deployment 0")
            if buf0[:4] != bytes([0, 255, 255, 0]):
                fail("selftest: extremes not preserved")
            if got[refs[0]["deployment-id"]]["same_timestamp_records"] != 1:
                fail("selftest: same-timestamp record not counted")
            stats = json.loads((tmp / "filtered" / DATASET_ID / "ingest_stats.json").read_text())
            rr = stats["row_reasons"]
            assert rr == {"drop:empty_tag_tech_spec": 1, "bad:malformed_tag_tech_spec": 3,
                          "bad:activity_out_of_0_255": 1, "drop:sensor_type_gps": 1}, rr
            assert stats["rows"]["dropped_visible_false"] == 1, stats
            assert stats["rows"]["dropped_outside_every_window"] == 2002, stats
            reasons = {d["deployment_id"]: d["reason"] for d in stats["dropped_deployments"]}
            assert reasons == {refs[1]["deployment-id"]: "all_zero", refs[2]["deployment-id"]: "constant_axis",
                               refs[3]["deployment-id"]: "under_1000_values"}, reasons
            # corruption must be detected by verify
            victim = tmp / idx[0]["sample_path"]
            data = bytearray(victim.read_bytes())
            data[10] ^= 1
            victim.write_bytes(bytes(data))
            try:
                cmd_verify(tmp, n_ref)
            except SystemExit:
                pass
            else:
                fail("selftest: verify accepted a corrupted sample")
        finally:
            BITSTREAMS = saved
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
