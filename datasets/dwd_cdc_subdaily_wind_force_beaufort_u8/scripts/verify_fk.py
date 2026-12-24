#!/usr/bin/env python3
"""Independent verifier for dwd_cdc_subdaily_wind_force_beaufort_u8.

Usage: verify_fk.py <data_root> <manifest.toml>

Re-derives every station sample from the downloaded zips with its own parser
(csv module, integer MESS_DATUM arithmetic, an interval list built from the
FK_TER lines of the parameter metadata with the csv module) under the same
rules and missing-value policy as scripts/fk.py:
  every product row must have 6 fields, the zip's station id, a strictly
  increasing MESS_DATUM and FK_TER in 0..12 or -999; keep rows with
  MESS_DATUM >= 1936010100 whose date lies in exactly one FK_TER metadata
  period of class BAK (term hours 7/14/21) or SYNOP-derived (term hours
  6/12/18) and whose hour is one of that class's terms; drop FK_TER = -999;
  a station needs >= 1000 kept values and >= 3 distinct values.
Then compares the bytes, the sample index and the manifest totals, and rejects
constant, degenerate or out-of-range output.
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

DATASET_ID = "dwd_cdc_subdaily_wind_force_beaufort_u8"
SERIES_ID = "wind_force_fk_ter_bft_u8"
REQUIRED = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
            "element_size_bytes", "sample_size_bytes", "value_count"]
HOURS = {"B": {7, 14, 21}, "S": {6, 12, 18}}


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {msg}")


def period_class(text: str) -> str:
    if "eMD" in text:
        return "E"
    if "SYNOP" in text and "nach 1.4.2001" in text:
        return "S"
    if "Beobachteranleitung" in text and "BAK" in text and "des DWD" in text:
        return "B"
    return "O"


def derive(path: Path, sid: int) -> tuple[bytes | None, str]:
    with zipfile.ZipFile(path) as z:
        hits = [n for n in z.namelist() if n.startswith("produkt_fk_termin_")]
        if len(hits) != 1:
            fail(f"{path.name}: product members {hits}")
        rows = list(csv.reader(io.StringIO(z.read(hits[0]).decode("latin-1")), delimiter=";"))
        meta = list(csv.reader(io.StringIO(
            z.read(f"Metadaten_Parameter_fk_termin_{sid:05d}.txt").decode("latin-1")), delimiter=";"))
    periods = []
    for m in meta[1:]:
        if len(m) >= 8 and m[0].strip().isdigit() and m[4].strip() == "FK_TER":
            periods.append((int(m[1]), int(m[2]), period_class(m[7])))
    if [c.strip() for c in rows[0]] != ["STATIONS_ID", "MESS_DATUM", "QN_4", "DK_TER", "FK_TER", "eor"]:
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
            fail(f"{path.name}: non-increasing / duplicate MESS_DATUM {t}")
        last = t
        v = int(r[4])
        if v != -999 and not 0 <= v <= 12:
            fail(f"{path.name}: FK_TER {v} at {t}")
        if t < 1936010100 or v == -999:
            continue
        day, hour = divmod(t, 100)
        cls = [c for a, b, c in periods if a <= day <= b]
        if len(cls) != 1:
            continue
        if cls[0] not in HOURS or hour not in HOURS[cls[0]]:
            continue
        out.append(v)
    if len(out) < 1000:
        return None, f"thin ({len(out)})"
    if len(set(out)) < 3:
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
    hist = [0] * 13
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
        if max(got) > 12:
            fail(f"{rel}: value outside 0..12")
        if r.get("min") != min(got) or r.get("max") != max(got):
            fail(f"{rel}: index min/max wrong")
        c = [got.count(i) for i in range(13)]
        if sum(1 for x in c if x) < 3:
            fail(f"{rel}: degenerate")
        if r.get("distinct_values") != sum(1 for x in c if x):
            fail(f"{rel}: distinct_values wrong")
        for i in range(13):
            hist[i] += c[i]
        max_top = max(max_top, max(c) / len(got))
        total_vals += len(got)
    if expected != set(by_path):
        fail("index has samples the verifier did not derive")
    if len(expected) < 100:
        fail(f"only {len(expected)} samples")
    if sum(1 for i in range(13) if hist[i]) < 10:
        fail("fewer than 10 distinct Beaufort numbers across the family")
    if max(hist) >= 0.8 * total_vals:
        fail("one value fills >= 80% of the family")
    sizes = sorted(by_path[p]["value_count"] for p in expected)
    median = sizes[len(sizes) // 2]
    if median < 1000:
        fail(f"median sample size {median} < 1000")
    man = tomllib.loads(manifest_path.read_text(encoding="utf-8"))
    ser = [s for s in man["series"] if s["id"] == SERIES_ID]
    if len(ser) != 1:
        fail("manifest series missing")
    s = ser[0]
    if s["sample_count"] != len(expected) or s["total_size_bytes"] != total_vals:
        fail(f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} "
             f"!= realized {len(expected)}/{total_vals}")
    print(f"verify ok: samples={len(expected)} values={total_vals} median_values={median} "
          f"histogram={ {i: hist[i] for i in range(13)} } "
          f"max_station_top_share={max_top:.4f} excluded={reasons}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
