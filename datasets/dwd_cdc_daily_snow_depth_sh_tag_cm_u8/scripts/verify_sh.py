#!/usr/bin/env python3
"""Independent verifier for dwd_cdc_daily_snow_depth_sh_tag_cm_u8.

Usage: verify_sh.py <data_root> <manifest.toml>

Re-derives every station sample from the downloaded zips with its own parser
(csv module, date ordinals, header-name column lookup) under the same rules
and missing-value policy as scripts/sh.py:
  * station excluded if dates are not strictly increasing, if any SH_TAG is
    negative other than -999, or if any Metadaten_Geographie elevation
    exceeds 600 m;
  * a calendar year fully reports when valid SH_TAG days >= 90% of its days
    and valid June-August days >= 83; keep the longest run of consecutive
    fully reporting years (earliest on ties), all rows of those years in date
    order, -999 -> 255 in place;
  * station needs >= 3650 valid values, valid max <= 254 and >= 2 distinct
    valid values.
Then compares bytes, sha256, the sample index (sizes, min/max, missing count)
and the manifest totals, and rejects constant or degenerate output.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import sys
import tomllib
import zipfile
from datetime import date
from pathlib import Path

DATASET_ID = "dwd_cdc_daily_snow_depth_sh_tag_cm_u8"
SERIES_ID = "snow_depth_sh_tag_cm_u8"
REQUIRED = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
            "element_size_bytes", "sample_size_bytes", "value_count"]


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {msg}")


def derive(path: Path, sid: int) -> tuple[bytes | None, str]:
    with zipfile.ZipFile(path) as z:
        prods = [n for n in z.namelist() if n.startswith("produkt_nieder_tag_")]
        if len(prods) != 1:
            fail(f"{path.name}: product members {prods}")
        table = list(csv.reader(io.StringIO(z.read(prods[0]).decode("latin-1")), delimiter=";"))
        gname = "Metadaten_Geographie_%05d.txt" % sid
        geo = list(csv.reader(io.StringIO(z.read(gname).decode("latin-1")), delimiter=";")) \
            if gname in z.namelist() else []
    head = [h.strip() for h in table[0]]
    if head[:2] != ["STATIONS_ID", "MESS_DATUM"] or "SH_TAG" not in head:
        fail(f"{path.name}: header {head}")
    col = head.index("SH_TAG")
    for g in geo[1:]:
        if len(g) > 1 and g[0].strip().isdigit() and float(g[1]) > 600.0:
            return None, "elevation"
    recs = []
    prev = 0
    for r in table[1:]:
        if not r:
            continue
        if int(r[0]) != sid:
            fail(f"{path.name}: station {r[0]}")
        t = r[1].strip()
        o = date(int(t[0:4]), int(t[4:6]), int(t[6:8])).toordinal()
        if o <= prev:
            return None, "dates"
        prev = o
        v = int(r[col])
        if v < 0 and v != -999:
            return None, "domain"
        recs.append((int(t[0:4]), int(t[4:6]), v))
    per_year: dict[int, list[int]] = {}
    for y, m, v in recs:
        if v != -999:
            c = per_year.setdefault(y, [0, 0])
            c[0] += 1
            if 6 <= m <= 8:
                c[1] += 1
    good = sorted(y for y, (n, s) in per_year.items()
                  if n * 10 >= 9 * (date(y + 1, 1, 1) - date(y, 1, 1)).days and s >= 83)
    if not good:
        return None, "no_full_year"
    runs = []
    start = good[0]
    for i in range(1, len(good) + 1):
        if i == len(good) or good[i] != good[i - 1] + 1:
            runs.append((good[i - 1] - start, -start, start, good[i - 1]))
            if i < len(good):
                start = good[i]
    _, _, a, b = max(runs)
    window = [v for y, _m, v in recs if a <= y <= b]
    valid = [v for v in window if v != -999]
    if len(valid) < 3650:
        return None, "thin"
    if max(valid) > 254:
        return None, "valid_max"
    if len(set(valid)) < 2:
        return None, "constant"
    return bytes(255 if v == -999 else v for v in window), "ok"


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
    hist = [0] * 256
    for name, _size, _m, sid_s, *_ in plan:
        data, why = derive(dl / "historical" / name, int(sid_s))
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/station_{sid_s}.bin"
        if data is None:
            reasons[why] = reasons.get(why, 0) + 1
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
        if r.get("min") != min(got) or r.get("max") != max(got):
            fail(f"{rel}: index min/max wrong")
        if r.get("missing_255_count") != got.count(255):
            fail(f"{rel}: missing_255_count wrong")
        if 10 * got.count(255) > len(got):
            fail(f"{rel}: missing share above 10% (impossible under the full-year rule)")
        if len(set(got) - {255}) < 2:
            fail(f"{rel}: constant")
        for b in got:
            hist[b] += 1
        total_vals += len(got)
    if expected != set(by_path):
        fail("index has samples the verifier did not derive")
    if len(expected) < 100:
        fail(f"only {len(expected)} samples")
    distinct = sum(1 for i in range(255) if hist[i])
    if distinct < 30:
        fail(f"only {distinct} distinct valid values across the family")
    valid_total = total_vals - hist[255]
    if hist[0] >= 0.99 * valid_total:
        fail("zero fills >= 99% of valid values (degenerate)")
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
          f"missing_255={hist[255]} zero_share_of_valid={hist[0] / valid_total:.4f} "
          f"distinct_valid={distinct} max_valid={max(i for i in range(255) if hist[i])} excluded={reasons}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
