#!/usr/bin/env python3
"""Independent verifier for dwd_cdc_hourly_total_cloud_cover_okta_u8.

Usage: verify_cloud.py <data_root> <manifest.toml>

Re-derives every station sample from the downloaded zips with its own parser
(csv module, integer timestamps, a 0..8 lookup table) using the same selection
and missing-value policy as scripts/cloud.py (keep V_N_I == 'P' rows with V_N
in 0..8; drop 'I', '-999' and -1/-999 values; >= 1000 values, >= 5 distinct,
top value < 80%), then compares the bytes, the sample index and the manifest
totals. Rejects constant, degenerate or out-of-range output.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import sys
import tomllib
import zipfile
from pathlib import Path

DATASET_ID = "dwd_cdc_hourly_total_cloud_cover_okta_u8"
SERIES_ID = "total_cloud_cover_okta_u8"
REQUIRED = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
            "element_size_bytes", "sample_size_bytes", "value_count"]
OKTA = {str(i): i for i in range(9)}


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {msg}")


def derive(path: Path, sid: int) -> tuple[bytes | None, str]:
    with zipfile.ZipFile(path) as z:
        hits = [n for n in z.namelist() if n.startswith("produkt_n_stunde_") and n.endswith(".txt")]
        if len(hits) != 1:
            fail(f"{path.name}: product members {hits}")
        rows = list(csv.reader(io.StringIO(z.read(hits[0]).decode("latin-1")), delimiter=";"))
    if [c.strip() for c in rows[0]] != ["STATIONS_ID", "MESS_DATUM", "QN_8", "V_N_I", "V_N", "eor"]:
        fail(f"{path.name}: header {rows[0]}")
    out = bytearray()
    last = -1
    for r in rows[1:]:
        if not r:
            continue
        if len(r) != 6:
            fail(f"{path.name}: row with {len(r)} fields")
        if int(r[0]) != sid:
            fail(f"{path.name}: station {r[0]}")
        t = int(r[1])
        if not 1_000_000_000 <= t <= 9_999_999_999:
            fail(f"{path.name}: MESS_DATUM {r[1]!r}")
        if t <= last:
            fail(f"{path.name}: non-increasing MESS_DATUM {t}")
        last = t
        if r[3].strip() != "P":
            continue
        v = OKTA.get(r[4].strip())
        if v is not None:
            out.append(v)
    n = len(out)
    if n < 1000:
        return None, f"thin ({n})"
    counts = [out.count(i) for i in range(9)]
    if sum(1 for c in counts if c) < 5 or max(counts) * 5 >= 4 * n:
        return None, "degenerate"
    return bytes(out), "ok"


def main() -> int:
    root, manifest_path = Path(sys.argv[1]), Path(sys.argv[2])
    dl = root / "downloads" / DATASET_ID
    plan = [l.split("\t") for l in (dl / "plan.tsv").read_text(encoding="utf-8").splitlines()[1:] if l.strip()]
    rows = [json.loads(l) for l in (root / "index" / DATASET_ID / "samples.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    by_path = {}
    for r in rows:
        for k in REQUIRED:
            if k not in r:
                fail(f"index row missing {k}: {r.get('sample_path')}")
        if (r["dataset_id"], r["series_id"], r["numeric_kind"], r["bit_width"], r["endianness"], r["element_size_bytes"]) != \
                (DATASET_ID, SERIES_ID, "uint", 8, "little", 1):
            fail(f"index metadata wrong: {r}")
        if r["sample_path"] in by_path:
            fail(f"duplicate sample_path {r['sample_path']}")
        by_path[r["sample_path"]] = r
    on_disk = {f"samples/{DATASET_ID}/{SERIES_ID}/{p.name}" for p in (root / "samples" / DATASET_ID / SERIES_ID).glob("*")}
    if on_disk != set(by_path):
        fail(f"sample files and index disagree: {sorted(on_disk ^ set(by_path))[:5]}")
    expected = set()
    reasons: dict[str, int] = {}
    total_vals = 0
    hist = [0] * 9
    max_top = 0.0
    for name, _size, _m, sid_s, *_ in plan:
        data, why = derive(dl / "historical" / name, int(sid_s))
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/station_{sid_s}.bin"
        if data is None:
            key = why.split(" ")[0]
            reasons[key] = reasons.get(key, 0) + 1
            if rel in by_path:
                fail(f"{rel} present but verifier excludes it: {why}")
            continue
        expected.add(rel)
        if rel not in by_path:
            fail(f"{rel} missing (verifier keeps {len(data)} values)")
        got = (root / rel).read_bytes()
        if got != data:
            fail(f"{rel}: bytes differ from independent derivation ({len(got)} vs {len(data)})")
        r = by_path[rel]
        if r["sample_size_bytes"] != len(got) or r["value_count"] != len(got):
            fail(f"{rel}: index sizes wrong")
        if r.get("sha256") != hashlib.sha256(got).hexdigest():
            fail(f"{rel}: sha256 mismatch")
        if max(got) > 8 or len(set(got)) < 5:
            fail(f"{rel}: degenerate or out of range")
        if r.get("min") != min(got) or r.get("max") != max(got):
            fail(f"{rel}: index min/max wrong")
        c = [got.count(i) for i in range(9)]
        for i in range(9):
            hist[i] += c[i]
        max_top = max(max_top, max(c) / len(got))
        total_vals += len(got)
    if expected != set(by_path):
        fail("index has samples the verifier did not derive")
    if len(expected) < 50:
        fail(f"only {len(expected)} samples")
    if max(hist) >= 0.8 * total_vals:
        fail("one okta value fills >= 80% of the whole series")
    sizes = sorted(by_path[p]["value_count"] for p in expected)
    median = sizes[len(sizes) // 2]
    man = tomllib.loads(manifest_path.read_text(encoding="utf-8"))
    ser = [s for s in man["series"] if s["id"] == SERIES_ID]
    if len(ser) != 1:
        fail("manifest series missing")
    s = ser[0]
    if s["sample_count"] != len(expected) or s["total_size_bytes"] != total_vals:
        fail(f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} "
             f"!= realized {len(expected)}/{total_vals}")
    print(f"verify ok: samples={len(expected)} values={total_vals} median_values={median} "
          f"histogram={hist} max_station_top_share={max_top:.4f} excluded={reasons}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
