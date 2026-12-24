#!/usr/bin/env python3
"""Independent verifier for imos_atf_pinger_tag_detection_timestamp_s_u32.

Shares no code with imos_pinger.py: TagMetadata and the detection CSVs are
parsed by plain line splitting (not the csv module), timestamps are converted
with datetime (not calendar.timegm), and the PINGER-only selection, size
floor, u8 exclusion, stride, row filters, the (transmitter, receiver, second)
repeat collapse, the receiver-level minute-lattice flag (>= 200 collapsed rows,
>= 10 % with seconds '00', sensor-dropped picks excluded; flagged receivers'
rows dropped) and the drops are re-implemented here.
Every sample is re-derived and compared byte for byte; the index fields,
non-decreasing order, floors, stray files and manifest totals are checked.
"""
from __future__ import annotations

import argparse
import collections
import datetime
import hashlib
import json
import struct
import sys
import tomllib
from pathlib import Path

DATASET_ID = "imos_atf_pinger_tag_detection_timestamp_s_u32"
SERIES = "detection_timestamp_s_u32"
HERE = Path(__file__).resolve().parent
EPOCH = datetime.datetime(1970, 1, 1, tzinfo=datetime.timezone.utc)
INDEX_KEYS = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
              "element_size_bytes", "sample_size_bytes", "value_count"]
errors: list[str] = []


def err(msg: str) -> None:
    errors.append(msg)
    print(f"ERROR: {msg}")


def table(path: Path, nfields: int, first: str) -> list[list[str]]:
    lines = path.read_text(encoding="utf-8").split("\n")
    head = lines[0].split(";")
    if len(head) != nfields or head[0] != first:
        raise SystemExit(f"FATAL: {path.name}: unexpected header {head}")
    out = []
    for line in lines[1:]:
        if line:
            f = line.split(";")
            if len(f) != nfields:
                raise SystemExit(f"FATAL: {path.name}: row with {len(f)} fields")
            out.append(f)
    return out


def tsv(path: Path) -> dict[str, int]:
    out = {}
    for line in path.read_text(encoding="utf-8").split("\n"):
        if line and not line.startswith("#"):
            name, size, _ = line.split("\t")
            out[name] = int(size)
    return out


def expected_picks(meta: list[list[str]], pinned: dict[str, int], exclude: set[str], min_bytes: int, stride: int):
    now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    by_tag = collections.defaultdict(list)
    for f in meta:
        by_tag[(f[1], f[2])].append(f)
    ok = {}
    for name in pinned:
        tx, tag, rel = name[:-4].split("_")
        rows = by_tag.get((tag, rel), [])
        if tx not in [f[0] for f in rows]:
            continue
        if any(f[13] != "PINGER" or f[7] != "FALSE" or (f[6] != "NA" and f[6] > now) for f in rows):
            continue
        ok[name] = {f[0] for f in rows}
    if set(ok) != set(pinned):
        err(f"pinned PINGER list has non-PINGER-only tags: {sorted(set(pinned) - set(ok))[:5]}")
    names = sorted(n for n in ok if pinned[n] >= min_bytes and n not in exclude)
    return [(n, ok[n]) for n in names[::stride]]


def to_epoch(s: str) -> int:
    d = datetime.datetime.strptime(s, "%Y-%m-%d %H:%M:%S").replace(tzinfo=datetime.timezone.utc)
    return int((d - EPOCH).total_seconds())


def collapsed(path: Path, allowed: set[str]):
    """Rows passing transmitter + QC filters after the (transmitter, receiver, second) collapse; sensor-row count; repeat counts."""
    rows = table(path, 17, "transmitter_id")
    sensor = 0
    kept: dict[tuple[str, str, str], list[str]] = {}
    dup = {"rows_exact_duplicate": 0, "rows_same_receiver_second": 0}
    out: list[list[str]] = []
    for f in rows:
        if f[0] not in allowed or f[16] not in ("1", "2"):
            continue
        if f[7] not in ("NA", "") or f[8] not in ("NA", ""):
            sensor += 1
        key = (f[0], f[3], f[4])  # transmitter, receiver, second: a receiver decodes an ID at most once per second
        if key in kept:
            dup["rows_exact_duplicate" if kept[key] == f else "rows_same_receiver_second"] += 1
            continue
        kept[key] = f
        out.append(f)
    return out, sensor, dup


def flagged_receivers(picks, dl: Path) -> dict[str, tuple[int, int]]:
    """Receiver-level minute-lattice rule: >= 200 collapsed rows and >= 10% with seconds field '00' (sensor picks excluded)."""
    tot: dict[str, list[int]] = collections.defaultdict(lambda: [0, 0])
    for name, allowed in picks:
        out, sensor, _ = collapsed(dl / "csv" / name, allowed)
        if sensor:
            continue
        for f in out:
            tot[f[3]][0] += 1
            tot[f[3]][1] += f[4][17:19] == "00"
    return {rx: (n, m) for rx, (n, m) in tot.items() if n >= 200 and m * 10 >= n}


def rederive(path: Path, allowed: set[str], flagged: set[str]) -> tuple[list[int], str, dict[str, int]]:
    out, sensor, dup = collapsed(path, allowed)
    dup["rows_flagged_receiver"] = sum(1 for f in out if f[3] in flagged)
    vals = [to_epoch(f[4]) for f in out if f[3] not in flagged]
    if sensor:
        return vals, "sensor_value_present", dup
    if any(b < a for a, b in zip(vals, vals[1:])):
        return vals, "non_monotonic", dup
    if len(vals) < 1000:
        return vals, "under_min_values", dup
    if len(set(vals)) < 100:
        return vals, "few_distinct_values", dup
    return vals, "", dup


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--pinger-tsv", default=str(HERE / "pinger_files.tsv"))
    ap.add_argument("--exclude", default=str(HERE / "exclude_u8_files.txt"))
    ap.add_argument("--selftest", action="store_true", help="synthetic mode: size floor 20,000, stride 1, no manifest/floor totals")
    args = ap.parse_args()
    root = Path(args.data_root)
    dl = root / "downloads" / DATASET_ID
    meta = table(dl / "TagMetadata.txt", 22, "transmitter_id")
    exclude = {ln for ln in Path(args.exclude).read_text(encoding="utf-8").split("\n") if ln and not ln.startswith("#")}
    picks = expected_picks(meta, tsv(Path(args.pinger_tsv)), exclude,
                           20_000 if args.selftest else 130_000, 1 if args.selftest else 2)

    rows = [json.loads(x) for x in (root / "index" / DATASET_ID / "samples.jsonl").read_text(encoding="utf-8").split("\n") if x]
    by_path = {}
    for r in rows:
        missing = [k for k in INDEX_KEYS if k not in r]
        if missing:
            err(f"index row missing {missing}: {r.get('sample_path')}")
            continue
        if (r["dataset_id"], r["series_id"], r["numeric_kind"], r["bit_width"], r["endianness"], r["element_size_bytes"]) != \
                (DATASET_ID, SERIES, "uint", 32, "little", 4):
            err(f"bad index typing: {r['sample_path']}")
        if r["sample_path"] in by_path:
            err(f"duplicate index path {r['sample_path']}")
        by_path[r["sample_path"]] = r

    flag = flagged_receivers(picks, dl)
    stats = json.loads((root / "filtered" / DATASET_ID / "ingest_stats.json").read_text(encoding="utf-8"))
    built_flag = {rx: (v["n_rows"], v["n_min"]) for rx, v in stats.get("flagged_receivers", {}).items()}
    if built_flag != flag:
        err(f"flagged receivers {built_flag} != re-derived {flag}")
    print(f"flagged receivers (re-derived): {flag}")
    counts, total_bytes, drops, dup_totals = [], 0, collections.Counter(), collections.Counter()
    minute_aligned: list[int] = []
    for name, allowed in picks:
        vals, why, dup = rederive(dl / "csv" / name, allowed, set(flag))
        dup_totals.update(dup)
        rel = f"samples/{DATASET_ID}/{SERIES}/{name[:-4]}.bin"
        if why:
            drops[why] += 1
            if rel in by_path or (root / rel).exists():
                err(f"{rel}: should have been dropped ({why})")
            continue
        r = by_path.pop(rel, None)
        if r is None:
            err(f"{rel}: missing from index")
            continue
        p = root / rel
        if not p.is_file():
            err(f"{rel}: sample file missing")
            continue
        data = p.read_bytes()
        if any(not 0 < v < 4294967296 for v in vals):
            err(f"{rel}: value outside uint32")
            continue
        if data != b"".join(struct.pack("<I", v) for v in vals):
            err(f"{rel}: bytes differ from re-derived timestamps")
        stored = struct.unpack(f"<{len(data) // 4}I", data)
        if any(b < a for a, b in zip(stored, stored[1:])):
            err(f"{rel}: stored order not non-decreasing")
        if stored[0] == stored[-1] or len(set(stored)) < 100:
            err(f"{rel}: degenerate (constant or < 100 distinct values)")
        if r["value_count"] != len(vals) or r["sample_size_bytes"] != len(data) or len(data) != 4 * len(vals):
            err(f"{rel}: index counts mismatch")
        if r.get("sha256") != hashlib.sha256(data).hexdigest():
            err(f"{rel}: sha256 mismatch")
        if r.get("min") != min(vals) or r.get("max") != max(vals) or r.get("distinct_values") != len(set(vals)):
            err(f"{rel}: min/max/distinct mismatch")
        if r.get("zero_gaps") != sum(1 for a, b in zip(stored, stored[1:]) if a == b):
            err(f"{rel}: zero_gaps does not match the stored bytes")
        if any(r.get(k) != v for k, v in dup.items()):
            err(f"{rel}: duplicate counters {[r.get(k) for k in dup]} != re-derived {dup}")
        if r.get("source_csv") != name or set(r.get("transmitter_ids", [])) != allowed:
            err(f"{rel}: provenance mismatch")
        counts.append(len(vals))
        minute_aligned.append(sum(1 for v in stored if v % 60 == 0))
        total_bytes += len(data)
    for rel in by_path:
        err(f"unexpected index row {rel}")
    on_disk = {f"samples/{DATASET_ID}/{p.parent.name}/{p.name}" for p in (root / "samples" / DATASET_ID).glob("*/*")}
    for extra in sorted(on_disk - {r["sample_path"] for r in rows}):
        err(f"stray sample file {extra}")
    if not counts:
        err("no samples")
    else:
        kc = sorted(counts)
        n = len(kc)
        median = kc[n // 2] if n % 2 else (kc[n // 2 - 1] + kc[n // 2]) / 2
        if median < 1000:
            err(f"median {median} < 1000 values")
        if not args.selftest and sum(kc) < 10000 and total_bytes < 100_000:
            err("below aggregate floor")
        print(f"series {SERIES}: {n} samples of {len(picks)} picked, {total_bytes} bytes, {sum(kc)} values, "
              f"values min/median/max {kc[0]}/{median}/{kc[-1]}; drops {dict(drops)}; "
              f"repeat/flagged rows dropped (all picks) {dict(dup_totals)}; "
              f"seconds==00 share of kept values {sum(minute_aligned)}/{sum(kc)} = {sum(minute_aligned) / sum(kc):.5f}")
    if not args.selftest:
        man = tomllib.loads((HERE.parent / "manifest.toml").read_text(encoding="utf-8"))
        prim = [s for s in man["series"] if s.get("role") == "primary"]
        if len(prim) != 1 or prim[0]["id"] != SERIES:
            err("manifest must declare exactly one primary series")
        elif (prim[0]["sample_count"], prim[0]["total_size_bytes"]) != (len(counts), total_bytes):
            err(f"manifest sample_count/total_size_bytes {prim[0]['sample_count']}/{prim[0]['total_size_bytes']} "
                f"!= realized {len(counts)}/{total_bytes}")
    if errors:
        print(f"verify FAILED: {len(errors)} errors")
        return 1
    print("verify ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
