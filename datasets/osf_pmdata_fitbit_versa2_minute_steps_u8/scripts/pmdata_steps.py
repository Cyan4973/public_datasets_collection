#!/usr/bin/env python3
"""PMData (Simula, OSF vx4bk) Fitbit Versa 2 per-minute steps -> uint8 samples.

Subcommands:
  osf-child       print the files-relationship href of one named child in an
                  OSF API folder listing (used by download.sh to walk
                  pmdata/pNN/fitbit without guessing ids)
  osf-steps       print "<size> <sha256> <download-url>" for steps.json in an
                  OSF fitbit/ folder listing
  pins            print the pinned table "pNN size sha256" for download.sh
  check-download  validate every downloaded steps.json semantically
  build           emit one uint8 sample per participant
  verify          independently re-derive every sample and check index/manifest

Pure standard library. Only pmdata/pNN/fitbit/steps.json files are read.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import tomllib
from datetime import datetime
from pathlib import Path

DATASET_ID = "osf_pmdata_fitbit_versa2_minute_steps_u8"
SERIES_ID = "fitbit_steps_per_minute_u8"
MIN_VALUES = 1000
DT_FMT = "%Y-%m-%d %H:%M:%S"

# Pinned from the OSF API listing of node vx4bk, folder pmdata
# (5e99d05ef135350590d5316d) -> pNN -> fitbit -> steps.json, probed 2026-12-21.
# All files are OSF version 1, last modified 2020-04-18.
# participant  size_bytes  sha256 (OSF extra.hashes.sha256)
PINS = [
    ("p01", 11203988, "24149da71e88fc8d1c058ba932f4bda8acc48821b596dbdb88fc7cd66075429b"),
    ("p02", 5520756, "9ea3ccb41615066de51a829827acf190d91b019a50785c390709cfdc921887c5"),
    ("p03", 2720044, "248b569e4b8ccb77c71b108c26105797df52d89762b4b344f23c80db503a9b42"),
    ("p04", 4443147, "c60f82fda204f89a6004b3792f88f2f903cf260d38d63f5fc29c4d89c2c1d443"),
    ("p05", 5711633, "3dc29f62d810e0fde2630392eedb692dfb5970bca346bd51e1406cc736429c28"),
    ("p06", 6058609, "b7e447816bfb838707b6307fb94c9cc574a346a11e9459b7fce23de0c9dc517f"),
    ("p07", 5557049, "9834642cd9056ed5545535e812375f09b881df1faf3bc4de7cd222efb49f6c20"),
    ("p08", 5168033, "b45df9a9904627abbec7317264bf1602570ffca6a4d514f13936f7ab01cb7de9"),
    ("p09", 4369720, "d7cec94a9dae62a26a6fcfad51d73d8ea6cedd5566676bf2a904b2abc23e640d"),
    ("p10", 3878359, "d46be87c28bf9cb5def02e6db1fbedb3e8a334ed195213f27e5f8da314645624"),
    ("p11", 4778957, "d66ea4ab6041be1267925ff5245ec9d5b14c9f99db90c26dcf3e237cbd2e4c05"),
    ("p12", 4299815, "4371aa89321fbc795db51cfd5384253999673e348ff9ec2a286a66e5b01c1da7"),
    ("p13", 2499782, "84ce5a99c98dc7f548f7ef0db6af951cffc49eb692bde1c1ebbb0dc681ea7be9"),
    ("p14", 3534888, "5c43d75a4bd5a77fd3bd98c35307cbe2a81d2edf12928dc3eb617c488ca66e64"),
    ("p15", 5049018, "1b5ba056489de7646d8e415e9c60aa35e1455d3833ad2965fa41ff4a9c816776"),
    ("p16", 4015489, "89a60d64417064f7e8883db59e9d0d050ba9f8dfd34e6083cc13b3ca5b9c1f11"),
]


def paths(repo_root: Path, data_dir: str) -> dict[str, Path]:
    root = Path(data_dir) if Path(data_dir).is_absolute() else (repo_root / data_dir).resolve()
    return {
        "data": root,
        "downloads": root / "downloads" / DATASET_ID,
        "samples": root / "samples" / DATASET_ID / SERIES_ID,
        "index": root / "index" / DATASET_ID,
        "filtered": root / "filtered" / DATASET_ID,
    }


def steps_file(p: dict[str, Path], pid: str) -> Path:
    return p["downloads"] / pid / "steps.json"


def read_pinned(path: Path, size: int, sha: str) -> bytes:
    raw = path.read_bytes()
    if len(raw) != size:
        raise SystemExit(f"{path}: {len(raw)} bytes, pinned {size}")
    got = hashlib.sha256(raw).hexdigest()
    if got != sha:
        raise SystemExit(f"{path}: sha256 {got} != pinned {sha}")
    return raw


# ------------------------------------------------------------ OSF discovery

def _listing(path: str) -> list[dict]:
    doc = json.loads(Path(path).read_text(encoding="utf-8"))
    if doc.get("links", {}).get("next"):
        raise SystemExit(f"{path}: listing is paginated beyond one page; raise page[size]")
    return doc["data"]


def cmd_osf_child(args) -> None:
    hits = [e for e in _listing(args.listing) if e["attributes"]["name"] == args.name]
    if len(hits) != 1 or hits[0]["attributes"]["kind"] != "folder":
        raise SystemExit(f"{args.listing}: expected exactly one folder named {args.name!r}, found {len(hits)}")
    print(hits[0]["relationships"]["files"]["links"]["related"]["href"])


def cmd_osf_steps(args) -> None:
    hits = [e for e in _listing(args.listing) if e["attributes"]["name"] == "steps.json"]
    if len(hits) != 1 or hits[0]["attributes"]["kind"] != "file":
        raise SystemExit(f"{args.listing}: expected exactly one file steps.json, found {len(hits)}")
    a = hits[0]["attributes"]
    print(a["size"], a["extra"]["hashes"]["sha256"], hits[0]["links"]["download"])


def cmd_pins(args) -> None:
    for pid, size, sha in PINS:
        print(pid, size, sha)


# --------------------------------------------------------------- build path

def parse_build(raw: bytes, label: str) -> dict:
    """json-module parser. Returns values in published order plus diagnostics."""
    records = json.loads(raw.decode("utf-8"))
    if not isinstance(records, list) or not records:
        raise SystemExit(f"{label}: top level is not a non-empty JSON list")
    seen: set[tuple[str, str]] = set()
    seen_time: dict[str, str] = {}
    values: list[int] = []
    times: list[datetime] = []
    exact_dups = 0
    conflicts = 0
    for i, rec in enumerate(records):
        if not isinstance(rec, dict) or set(rec) != {"dateTime", "value"}:
            raise SystemExit(f"{label}: record {i} is not {{dateTime, value}}: {rec!r}")
        dt, val = rec["dateTime"], rec["value"]
        if not isinstance(dt, str) or not isinstance(val, str):
            raise SystemExit(f"{label}: record {i} has non-string fields: {rec!r}")
        if not val.isascii() or not val.isdigit():
            raise SystemExit(f"{label}: record {i} value {val!r} is not a non-negative integer string")
        v = int(val)
        if v > 255:
            raise SystemExit(f"{label}: record {i} value {v} exceeds 255")
        t = datetime.strptime(dt, DT_FMT)
        key = (dt, val)
        if key in seen:
            exact_dups += 1
            continue
        seen.add(key)
        if dt in seen_time:
            conflicts += 1
        seen_time[dt] = val
        values.append(v)
        times.append(t)
    gaps = [int((b - a).total_seconds()) for a, b in zip(times, times[1:])]
    return {
        "values": values,
        "source_records": len(records),
        "exact_duplicate_rows_removed": exact_dups,
        "same_datetime_conflicts_kept": conflicts,
        "out_of_order_steps": sum(1 for g in gaps if g < 0),
        "zero_gap_steps": sum(1 for g in gaps if g == 0),
        "non_minute_aligned_records": sum(1 for t in times if t.second != 0),
        "gaps_over_1_min": sum(1 for g in gaps if g > 60),
        "max_gap_minutes": (max(gaps) // 60) if gaps else 0,
        "first_datetime": times[0].strftime(DT_FMT),
        "last_datetime": times[-1].strftime(DT_FMT),
    }


def cmd_check_download(args) -> None:
    p = paths(Path(args.repo_root), args.data_dir)
    for pid, size, sha in PINS:
        info = parse_build(read_pinned(steps_file(p, pid), size, sha), f"{pid}/steps.json")
        vals = info["values"]
        if len(vals) < MIN_VALUES or len(set(vals)) < 10:
            raise SystemExit(f"{pid}: degenerate steps.json ({len(vals)} values, {len(set(vals))} distinct)")
        print(f"ok {pid} records={info['source_records']} kept={len(vals)} max={max(vals)} "
              f"exact_dups={info['exact_duplicate_rows_removed']} out_of_order={info['out_of_order_steps']} "
              f"span={info['first_datetime']}..{info['last_datetime']}")


def cmd_build(args) -> None:
    p = paths(Path(args.repo_root), args.data_dir)
    for key in ("samples", "index", "filtered"):
        p[key].mkdir(parents=True, exist_ok=True)
    for old in p["samples"].glob("*.bin"):
        old.unlink()

    rows = []
    stats = {"dataset_id": DATASET_ID, "participants": []}
    for pid, size, sha in PINS:
        info = parse_build(read_pinned(steps_file(p, pid), size, sha), f"{pid}/steps.json")
        payload = bytes(info.pop("values"))
        n = len(payload)
        if n < MIN_VALUES:
            raise SystemExit(f"{pid}: only {n} values")
        rel = Path("samples") / DATASET_ID / SERIES_ID / f"{pid}.bin"
        (p["data"] / rel).write_bytes(payload)
        row = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": rel.as_posix(),
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": n,
            "value_count": n,
            "participant": pid,
            "source_file": f"pmdata/{pid}/fitbit/steps.json",
            "source_sha256": sha,
            "min": min(payload),
            "max": max(payload),
            "distinct_values": len(set(payload)),
            "zero_fraction": round(payload.count(0) / n, 6),
            "sha256": hashlib.sha256(payload).hexdigest(),
            **info,
        }
        rows.append(row)
        stats["participants"].append({k: row[k] for k in (
            "participant", "source_records", "value_count", "exact_duplicate_rows_removed",
            "same_datetime_conflicts_kept", "out_of_order_steps", "zero_gap_steps",
            "non_minute_aligned_records", "gaps_over_1_min", "max_gap_minutes",
            "first_datetime", "last_datetime", "zero_fraction", "max")})
        print(f"{pid}: values={n} max={row['max']} zero_frac={row['zero_fraction']} "
              f"exact_dups={row['exact_duplicate_rows_removed']} conflicts={row['same_datetime_conflicts_kept']} "
              f"out_of_order={row['out_of_order_steps']} gaps>1min={row['gaps_over_1_min']}")

    with open(p["index"] / "samples.jsonl", "w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    stats["sample_count"] = len(rows)
    stats["total_values"] = sum(r["value_count"] for r in rows)
    stats["exact_duplicate_rows_removed"] = sum(r["exact_duplicate_rows_removed"] for r in rows)
    stats["out_of_order_steps"] = sum(r["out_of_order_steps"] for r in rows)
    (p["filtered"] / "ingest_stats.json").write_text(json.dumps(stats, indent=2) + "\n", encoding="utf-8")
    sizes = sorted(r["value_count"] for r in rows)
    print(json.dumps({"sample_count": len(rows), "total_values": stats["total_values"],
                      "median_values": sizes[len(sizes) // 2],
                      "exact_duplicate_rows_removed": stats["exact_duplicate_rows_removed"],
                      "out_of_order_steps": stats["out_of_order_steps"]}))


# -------------------------------------------------------------- verify path
# Deliberately separate: a regex tokenizer over the raw text instead of the
# json module, tuple-keyed dict.fromkeys dedupe, byte-for-byte comparison.

REC_RE = re.compile(rb'\{\s*"dateTime"\s*:\s*"(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})"\s*,\s*"value"\s*:\s*"([^"]*)"\s*\}')


def derive_verify(raw: bytes, label: str) -> bytes:
    pairs = REC_RE.findall(raw)
    if len(pairs) != raw.count(b"{"):
        raise SystemExit(f"verify: {label}: regex matched {len(pairs)} records but text has {raw.count(b'{')} objects")
    if re.sub(rb"[\s,]", b"", REC_RE.sub(b"", raw)) != b"[]":
        raise SystemExit(f"verify: {label}: unexpected content outside records")
    out = bytearray()
    for dt, val in dict.fromkeys(pairs):
        if not re.fullmatch(rb"[0-9]+", val):
            raise SystemExit(f"verify: {label}: bad value {val!r}")
        v = int(val)
        if v > 255:
            raise SystemExit(f"verify: {label}: value {v} > 255")
        out.append(v)
    return bytes(out)


def cmd_verify(args) -> None:
    p = paths(Path(args.repo_root), args.data_dir)
    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or series[0].get("role") != "primary":
        raise SystemExit("verify: manifest must declare the primary series exactly once")
    series = series[0]
    pinned = {r["id"]: r for r in manifest["resources"]}

    expected: dict[str, bytes] = {}
    for pid, size, sha in PINS:
        res = pinned.get(f"steps_{pid}")
        if not res or res["size_bytes"] != size or res["sha256"] != sha:
            raise SystemExit(f"verify: manifest resource steps_{pid} disagrees with script pins")
        raw = read_pinned(steps_file(p, pid), size, sha)
        expected[f"samples/{DATASET_ID}/{SERIES_ID}/{pid}.bin"] = derive_verify(raw, pid)

    index_rows = [json.loads(l) for l in (p["index"] / "samples.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    indexed = {r["sample_path"]: r for r in index_rows}
    if len(indexed) != len(index_rows):
        raise SystemExit("verify: duplicate sample_path rows in index")
    if set(indexed) != set(expected):
        raise SystemExit(f"verify: index/sample set mismatch {sorted(set(indexed) ^ set(expected))}")
    on_disk = {f"samples/{DATASET_ID}/{SERIES_ID}/{f.name}" for f in p["samples"].iterdir()}
    if on_disk != set(expected):
        raise SystemExit(f"verify: stray or missing sample files {sorted(on_disk ^ set(expected))}")

    hashes: set[str] = set()
    total = 0
    for rel, payload in sorted(expected.items()):
        row = indexed[rel]
        if (p["data"] / rel).read_bytes() != payload:
            raise SystemExit(f"verify: {rel} differs from independent re-derivation")
        for key, want in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "uint"),
                          ("bit_width", 8), ("endianness", "little"), ("element_size_bytes", 1),
                          ("sample_size_bytes", len(payload)), ("value_count", len(payload)),
                          ("min", min(payload)), ("max", max(payload)),
                          ("distinct_values", len(set(payload))),
                          ("sha256", hashlib.sha256(payload).hexdigest())):
            if row.get(key) != want:
                raise SystemExit(f"verify: {rel} index {key}={row.get(key)!r} expected {want!r}")
        if len(payload) < MIN_VALUES:
            raise SystemExit(f"verify: {rel} below {MIN_VALUES} values")
        if len(set(payload)) < 10:
            raise SystemExit(f"verify: {rel} degenerate ({len(set(payload))} distinct values)")
        if payload.count(0) == len(payload):
            raise SystemExit(f"verify: {rel} is all zeros")
        if row["sha256"] in hashes:
            raise SystemExit(f"verify: duplicate payload {rel}")
        hashes.add(row["sha256"])
        total += len(payload)
        print(f"ok {rel} values={len(payload)} max={max(payload)} zero_frac={payload.count(0) / len(payload):.3f}")

    if series["sample_count"] != len(expected) or series["total_size_bytes"] != total:
        raise SystemExit(f"verify: manifest sample_count/total_size_bytes {series['sample_count']}/"
                         f"{series['total_size_bytes']} != realized {len(expected)}/{total}")
    sizes = sorted(len(v) for v in expected.values())
    print(f"verify ok samples={len(expected)} values={total} median={sizes[len(sizes) // 2]} "
          f"min_sample={sizes[0]} max_sample={sizes[-1]}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=["osf-child", "osf-steps", "pins", "check-download", "build", "verify"])
    ap.add_argument("--repo-root")
    ap.add_argument("--data-dir", default=".data")
    ap.add_argument("--manifest")
    ap.add_argument("--listing")
    ap.add_argument("--name")
    args = ap.parse_args()
    {"osf-child": cmd_osf_child, "osf-steps": cmd_osf_steps, "pins": cmd_pins,
     "check-download": cmd_check_download, "build": cmd_build, "verify": cmd_verify}[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
