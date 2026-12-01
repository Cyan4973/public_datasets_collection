#!/usr/bin/env python3
"""Independent verifier for imos_atf_acoustic_tag_pressure_adc_u8.

Shares no code with imos_atf.py: TagMetadata and detection CSVs are parsed by
plain line splitting (not the csv module), deployment selection, row filters,
the duplicate policy and the degeneracy drops are re-implemented here, and
every sample byte is re-derived and compared. Also checks the index fields,
per-series floors, absence of stray sample files and the manifest totals.
"""
from __future__ import annotations

import argparse
import collections
import datetime
import hashlib
import json
import sys
import tomllib
from pathlib import Path

DATASET_ID = "imos_atf_acoustic_tag_pressure_adc_u8"
HERE = Path(__file__).resolve().parent
WANT = {  # series id -> (sensor_type, accepted slope strings)
    "pressure_adc_u8": ("PRESSURE", {"0.3032", "0.303"}),
    "temperature_adc_u8": ("TEMPERATURE", {"0.1569"}),
}
N_META_FIELDS = 22
N_CSV_FIELDS = 17
INDEX_KEYS = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
              "element_size_bytes", "sample_size_bytes", "value_count"]
errors: list[str] = []


def err(msg: str) -> None:
    errors.append(msg)
    print(f"ERROR: {msg}")


def is_uint_text(s: str) -> bool:
    return s != "" and all("0" <= ch <= "9" for ch in s)


def load_meta(path: Path) -> list[list[str]]:
    lines = path.read_text(encoding="utf-8").split("\n")
    head = lines[0].split(";")
    if len(head) != N_META_FIELDS or head[0] != "transmitter_id" or head[13] != "sensor_type" or head[11] != "sensor_slope":
        raise SystemExit(f"FATAL: unexpected TagMetadata header {head}")
    out = []
    for line in lines[1:]:
        if line == "":
            continue
        f = line.split(";")
        if len(f) != N_META_FIELDS:
            raise SystemExit(f"FATAL: TagMetadata row with {len(f)} fields")
        out.append(f)
    return out


def pinned_names(path: Path) -> set[str]:
    return {line.split("\t")[0] for line in path.read_text(encoding="utf-8").split("\n") if line and not line.startswith("#")}


def expected_samples(meta: list[list[str]], names: set[str]) -> dict[str, list[tuple[str, str]]]:
    """series -> [(sample stem, csv name)] by tag-level file lookup."""
    now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    tx_of_tag: dict[tuple[str, str], set[str]] = collections.defaultdict(set)
    for f in meta:
        tx_of_tag[(f[1], f[2])].add(f[0])
    file_of_tag: dict[tuple[str, str], list[str]] = collections.defaultdict(list)
    for name in names:
        if not name.endswith(".csv"):
            continue
        parts = name[:-4].split("_")
        if len(parts) == 3 and parts[0] in tx_of_tag.get((parts[1], parts[2]), ()):
            file_of_tag[(parts[1], parts[2])].append(name)
    out = {}
    for sid, (typ, slopes) in WANT.items():
        lst = []
        for f in meta:
            tx, tag, rel, embargo, protected, slope, styp = f[0], f[1], f[2], f[6], f[7], f[11], f[13]
            if styp != typ or slope not in slopes:
                continue
            if protected != "FALSE" or (embargo != "NA" and embargo > now):
                continue
            files = file_of_tag.get((tag, rel), [])
            if len(files) != 1:
                continue
            lst.append((f"{tx}_{tag}_{rel}", files[0]))
        out[sid] = sorted(lst)
    return out


def rederive(path: Path, tx: str) -> list[int]:
    lines = path.read_text(encoding="utf-8").split("\n")
    head = lines[0].split(";")
    if len(head) != N_CSV_FIELDS or head[7] != "sensor_value" or head[8] != "sensor_unit" or head[16] != "Detection_QC":
        raise SystemExit(f"FATAL: {path.name}: unexpected header")
    vals: list[int] = []
    seen = set()
    for line in lines[1:]:
        if line == "":
            continue
        f = line.split(";")
        if len(f) != N_CSV_FIELDS:
            raise SystemExit(f"FATAL: {path.name}: row with {len(f)} fields")
        if f[0] != tx or f[8] != "ADC" or f[16] != "1" or not is_uint_text(f[7]):
            continue
        v = int(f[7])
        if v > 255:
            continue
        k = f[4] + "|" + str(v)
        if k in seen:
            continue
        seen.add(k)
        vals.append(v)
    return vals


def drop_reason(vals: list[int]) -> str:
    if len(vals) < 1000:
        return "short"
    hist = collections.Counter(vals)
    if len(hist) < 8:
        return "few_distinct"
    if max(hist.values()) > 0.9 * len(vals):
        return "mode"
    return ""


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--files-tsv", default=str(HERE / "files.tsv"))
    ap.add_argument("--selftest", action="store_true", help="synthetic self-test mode: skip manifest totals and the aggregate floor")
    args = ap.parse_args()
    root = Path(args.data_root)
    dl = root / "downloads" / DATASET_ID
    meta = load_meta(dl / "TagMetadata.txt")
    exp = expected_samples(meta, pinned_names(Path(args.files_tsv)))

    idx_path = root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in idx_path.read_text(encoding="utf-8").split("\n") if line]
    by_path = {}
    for r in rows:
        for k in INDEX_KEYS:
            if k not in r:
                err(f"index row missing {k}: {r.get('sample_path')}")
        if r.get("dataset_id") != DATASET_ID or r.get("numeric_kind") != "uint" or r.get("bit_width") != 8 \
                or r.get("endianness") != "little" or r.get("element_size_bytes") != 1:
            err(f"bad index typing: {r.get('sample_path')}")
        if r["sample_path"] in by_path:
            err(f"duplicate index path {r['sample_path']}")
        by_path[r["sample_path"]] = r

    totals = {}
    for sid, items in exp.items():
        kept_counts = []
        total_bytes = 0
        for stem, csv_name in items:
            tx = stem.split("_")[0]
            vals = rederive(dl / "csv" / csv_name, tx)
            why = drop_reason(vals)
            rel = f"samples/{DATASET_ID}/{sid}/{stem}.bin"
            if why:
                if rel in by_path or (root / rel).exists():
                    err(f"{rel}: should have been dropped ({why}, {len(vals)} values)")
                continue
            r = by_path.pop(rel, None)
            if r is None:
                err(f"{rel}: missing from index")
                continue
            if r["series_id"] != sid:
                err(f"{rel}: series_id {r['series_id']}")
            try:
                data = (root / rel).read_bytes()
            except FileNotFoundError:
                err(f"{rel}: sample file missing")
                continue
            if data != bytes(vals):
                err(f"{rel}: bytes differ from re-derived codes")
            if r["value_count"] != len(vals) or r["sample_size_bytes"] != len(data):
                err(f"{rel}: index counts {r['value_count']}/{r['sample_size_bytes']} != {len(vals)}/{len(data)}")
            if "sha256" in r and r["sha256"] != hashlib.sha256(data).hexdigest():
                err(f"{rel}: sha256 mismatch")
            if r.get("min") != min(vals) or r.get("max") != max(vals) or r.get("distinct_values") != len(set(vals)):
                err(f"{rel}: min/max/distinct mismatch")
            if r.get("transmitter_id") != tx or r.get("source_csv") != csv_name:
                err(f"{rel}: provenance mismatch")
            kept_counts.append(len(vals))
            total_bytes += len(data)
        if not kept_counts:
            err(f"series {sid}: no samples")
            continue
        kc = sorted(kept_counts)
        median = kc[len(kc) // 2] if len(kc) % 2 else (kc[len(kc) // 2 - 1] + kc[len(kc) // 2]) / 2
        if not args.selftest and sum(kc) < 10000 and total_bytes < 100_000:
            err(f"series {sid}: below aggregate floor ({sum(kc)} values)")
        if median < 1000:
            err(f"series {sid}: median {median} < 1000 values")
        totals[sid] = (len(kc), total_bytes)
        print(f"series {sid}: {len(kc)} samples, {total_bytes} bytes, values min/median/max {kc[0]}/{median}/{kc[-1]}")
    for rel in by_path:
        err(f"unexpected index row {rel}")
    on_disk = {f"samples/{DATASET_ID}/{p.parent.name}/{p.name}" for p in (root / "samples" / DATASET_ID).glob("*/*")}
    indexed = {r["sample_path"] for r in rows}
    for extra in sorted(on_disk - indexed):
        err(f"stray sample file {extra}")
    if not args.selftest:
        man = tomllib.loads((HERE.parent / "manifest.toml").read_text(encoding="utf-8"))
        for s in man["series"]:
            if s.get("role") != "primary":
                continue
            got = totals.get(s["id"], (0, 0))
            if (s["sample_count"], s["total_size_bytes"]) != got:
                err(f"manifest {s['id']}: sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} != realized {got[0]}/{got[1]}")
    if errors:
        print(f"verify FAILED: {len(errors)} errors")
        return 1
    print("verify ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
