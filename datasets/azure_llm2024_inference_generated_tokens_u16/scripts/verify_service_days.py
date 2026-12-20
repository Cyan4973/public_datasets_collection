#!/usr/bin/env python3
"""Independently re-derive every (series, UTC day) uint16 sample of the Azure
LLM Inference Trace 2024 recipe and check bytes, index, stats and manifest.

Parser differs from the build: raw binary chunks split on b"\\n", manual
field splitting, string-level UTC day assignment for "+00:00" timestamps
(datetime fallback only for any other offset), struct packing, dict tallies.
"""
from __future__ import annotations

import argparse
import array
import datetime
import hashlib
import json
import struct
import sys
import tomllib
from pathlib import Path

SERVICES = {
    "code": ("AzureLLMInferenceTrace_code_1week.csv", "2024-05-10", 7),
    "conv": ("AzureLLMInferenceTrace_conv_1week.csv", "2024-05-12", 7),
}
SERIES_COLUMN = {"generated_tokens": 2, "context_tokens": 1}
MIN_VALUES = 1000
MIN_DISTINCT = 16
MAX_MODE_SHARE = 0.99


def fail(msg: str) -> None:
    print(f"VERIFY FAILED: {msg}", file=sys.stderr)
    raise SystemExit(1)


def iter_lines(path: Path):
    tail = b""
    with open(path, "rb") as handle:
        while True:
            chunk = handle.read(1 << 24)
            if not chunk:
                break
            parts = (tail + chunk).split(b"\n")
            tail = parts.pop()
            yield from parts
    if tail.strip():
        yield tail


def utc_key(ts: bytes) -> tuple[str, str]:
    """Return (UTC date 'YYYY-MM-DD', sortable UTC 'YYYY-MM-DD HH:MM:SS.ffffff')."""
    if len(ts) >= 25 and ts.endswith(b"+00:00") and ts[10:11] in (b" ", b"T"):
        body = ts[:-6].decode("ascii")
        date, clock = body[:10], body[11:]
        whole, _, frac = clock.partition(".")
        if len(whole) == 8 and (frac.isdigit() or frac == "") and len(frac) <= 6:
            return date, f"{date} {whole}.{frac.ljust(6, '0')}"
    try:
        dt = datetime.datetime.fromisoformat(ts.decode("ascii"))
    except ValueError:
        fail(f"bad timestamp {ts!r}")
    if dt.utcoffset() is None:
        fail(f"timestamp without offset {ts!r}")
    dt = dt.astimezone(datetime.timezone.utc)
    return dt.strftime("%Y-%m-%d"), dt.strftime("%Y-%m-%d %H:%M:%S.%f")


def to_u16(token: bytes, where: str) -> int:
    if not token or not token.isdigit():
        fail(f"{where}: non-integer token count {token!r}")
    value = int(token)
    if value > 0xFFFF:
        fail(f"{where}: token count {value} exceeds uint16")
    return value


def rederive(path: Path, service: str):
    _, first, ndays = SERVICES[service]
    d0 = datetime.date.fromisoformat(first)
    allowed = {str(d0 + datetime.timedelta(days=i)) for i in range(ndays)}
    lines = iter_lines(path)
    if next(lines).rstrip(b"\r") != b"TIMESTAMP,ContextTokens,GeneratedTokens":
        fail(f"{path.name}: header mismatch")
    days: dict[str, dict] = {}
    rows = decreases = 0
    prev = ""
    for n, line in enumerate(lines, 2):
        fields = line.rstrip(b"\r").split(b",")
        if len(fields) != 3:
            fail(f"{path.name}:{n}: field count {len(fields)}")
        date, key = utc_key(fields[0])
        if date not in allowed:
            fail(f"{path.name}:{n}: UTC day {date} outside window")
        ctx = to_u16(fields[1], f"{path.name}:{n}")
        gen = to_u16(fields[2], f"{path.name}:{n}")
        if key < prev:
            decreases += 1
        prev = key
        rec = days.get(date)
        if rec is None:
            rec = days[date] = {"generated_tokens": array.array("I"), "context_tokens": array.array("I"),
                                "first": key, "last": key}
        rec["generated_tokens"].append(gen)
        rec["context_tokens"].append(ctx)
        rec["last"] = key
        rows += 1
    if set(days) != allowed:
        fail(f"{service}: day set {sorted(days)} != expected {sorted(allowed)}")
    return days, rows, decreases


def tally(values) -> dict:
    counts: dict[int, int] = {}
    for v in values:
        counts[v] = counts.get(v, 0) + 1
    best = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[0]
    return {"min": min(counts), "max": max(counts), "distinct": len(counts),
            "zero_count": counts.get(0, 0), "mode_value": best[0], "mode_count": best[1],
            "mode_share": round(best[1] / len(values), 6), "sum": sum(values)}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset-id", required=True)
    ap.add_argument("--data-root", required=True, type=Path)
    ap.add_argument("--manifest", required=True, type=Path)
    args = ap.parse_args()
    root, did = args.data_root, args.dataset_id

    manifest = tomllib.loads(args.manifest.read_text(encoding="utf-8"))
    if manifest.get("dataset_id") != did:
        fail("manifest dataset_id mismatch")
    mseries = {s["id"]: s for s in manifest.get("series", [])}

    index_path = root / "index" / did / "samples.jsonl"
    index = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    by_path = {}
    for row in index:
        if row["sample_path"] in by_path:
            fail(f"duplicate index row {row['sample_path']}")
        by_path[row["sample_path"]] = row
    stats = json.loads((root / "filtered" / did / "ingest_stats.json").read_text(encoding="utf-8"))

    expected_paths = set()
    per_series = {}
    for service, (fname, _, _) in SERVICES.items():
        days, rows, decreases = rederive(root / "downloads" / did / fname, service)
        sstats = stats["services"][service]
        if (sstats["rows"], sstats["timestamp_decreases"]) != (rows, decreases):
            fail(f"{service}: ingest stats rows/decreases {sstats['rows']}/{sstats['timestamp_decreases']} != {rows}/{decreases}")
        print(f"{service}: rows={rows} timestamp_decreases={decreases}", flush=True)
        for prefix in SERIES_COLUMN:
            sid = f"{prefix}_{service}_u16"
            if sid not in mseries or mseries[sid].get("role") != "primary":
                fail(f"manifest lacks primary series {sid}")
            acc = per_series.setdefault(sid, {"samples": 0, "bytes": 0, "values": 0, "zeros": 0})
            for date in sorted(days):
                values = days[date][prefix]
                rel = f"samples/{did}/{sid}/{date.replace('-', '')}.u16"
                expected_paths.add(rel)
                row = by_path.get(rel)
                if row is None:
                    fail(f"missing index row {rel}")
                payload = struct.pack(f"<{len(values)}H", *values)
                actual = (root / rel).read_bytes()
                if actual != payload:
                    fail(f"{rel}: bytes differ from re-derivation")
                t = tally(values)
                if len(values) < MIN_VALUES or t["distinct"] < MIN_DISTINCT or t["mode_share"] >= MAX_MODE_SHARE:
                    fail(f"{rel}: degenerate sample n={len(values)} {t}")
                want = {"dataset_id": did, "series_id": sid, "numeric_kind": "uint", "bit_width": 16,
                        "endianness": "little", "element_size_bytes": 2, "sample_size_bytes": len(payload),
                        "value_count": len(values), "service": service, "utc_date": date,
                        "first_timestamp_utc": days[date]["first"], "last_timestamp_utc": days[date]["last"],
                        "sha256": hashlib.sha256(payload).hexdigest(), **t}
                for k, v in want.items():
                    got = row.get(k)
                    if k.endswith("timestamp_utc"):
                        got = str(got).replace("T", " ").replace("+00:00", "")
                        if "." not in got:
                            got += ".000000"
                    if got != v:
                        fail(f"{rel}: index {k}={row.get(k)!r} expected {v!r}")
                acc["samples"] += 1
                acc["bytes"] += len(payload)
                acc["values"] += len(values)
                acc["zeros"] += t["zero_count"]
        del days

    if set(by_path) != expected_paths:
        fail(f"index paths differ: extra={sorted(set(by_path) - expected_paths)[:5]}")
    on_disk = {str(p.relative_to(root)) for p in (root / "samples" / did).rglob("*") if p.is_file()}
    if on_disk != expected_paths:
        fail(f"stray or missing sample files: {sorted(on_disk ^ expected_paths)[:5]}")

    for sid, acc in per_series.items():
        m = mseries[sid]
        if (m.get("sample_count"), m.get("total_size_bytes")) != (acc["samples"], acc["bytes"]):
            fail(f"manifest {sid}: sample_count/total_size_bytes {m.get('sample_count')}/{m.get('total_size_bytes')} "
                 f"!= realized {acc['samples']}/{acc['bytes']}")
        if stats["series"][sid]["zero_count"] != acc["zeros"]:
            fail(f"{sid}: zero count mismatch")
        print(f"series {sid}: samples={acc['samples']} values={acc['values']} bytes={acc['bytes']} zeros={acc['zeros']}")
    extra = [sid for sid, s in mseries.items() if s.get("role") == "primary" and sid not in per_series]
    if extra:
        fail(f"manifest declares unrealized primary series {extra}")

    total_values = sum(a["values"] for a in per_series.values())
    total_bytes = sum(a["bytes"] for a in per_series.values())
    sizes = sorted(r["value_count"] for r in index)
    median = sizes[len(sizes) // 2]
    if total_values < 10000 and total_bytes < 100000:
        fail("below the primary floor")
    if median < 1000:
        fail(f"median sample size {median} below 1,000 values")
    if total_bytes > 1_000_000_000:
        fail("primary output exceeds 1 GB")
    print(f"verify ok samples={len(index)} values={total_values} bytes={total_bytes} median_values={median}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
