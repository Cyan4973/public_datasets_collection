#!/usr/bin/env python3
"""Independent verifier for dwd_cdc_hourly_sunshine_duration_u8.

Usage: verify_sun.py <data_root> <manifest.toml>

Re-derives every station sample from the downloaded zips with its own parser
(csv module, integer day numbers, merged interval lists) using the same
selection and missing-value policy as scripts/sunshine.py, then compares the
bytes, the sample index and the manifest totals. Rejects degenerate output.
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

DATASET_ID = "dwd_cdc_hourly_sunshine_duration_u8"
SERIES_ID = "sunshine_minutes_u8"
REQUIRED = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
            "element_size_bytes", "sample_size_bytes", "value_count"]


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {msg}")


def member(z: zipfile.ZipFile, prefix: str) -> list[list[str]]:
    hits = [n for n in z.namelist() if n.startswith(prefix) and n.endswith(".txt")]
    if len(hits) != 1:
        fail(f"{z.filename}: {prefix} members {hits}")
    return list(csv.reader(io.StringIO(z.read(hits[0]).decode("latin-1")), delimiter=";"))


def is_sonie(device: str, method: str) -> bool:
    if method != "Sonnenscheindauer, elektr.":
        return False
    base = "SONIe Sonnenenergie-Sensor"
    if device == base:
        return True
    rest = device[len(base):] if device.startswith(base) else ""
    return rest.startswith(" e") and rest[2:].isdigit()


def merged(intervals: list[tuple[int, int]]) -> list[tuple[int, int]]:
    out: list[list[int]] = []
    for a, b in sorted(intervals):
        if out and a <= out[-1][1] + 1:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return [(a, b) for a, b in out]


def covered(iv: list[tuple[int, int]], d: int) -> bool:
    lo, hi = 0, len(iv)
    while lo < hi:
        mid = (lo + hi) // 2
        if iv[mid][1] < d:
            lo = mid + 1
        else:
            hi = mid
    return lo < len(iv) and iv[lo][0] <= d


def derive(path: Path, sid: int) -> tuple[bytes | None, str]:
    with zipfile.ZipFile(path) as z:
        dev = member(z, "Metadaten_Geraete_Stundensumme_Sonnenschein_")
        par = member(z, "Metadaten_Parameter_sd_stunde_")
        prod = member(z, "produkt_sd_stunde_")
    good_d, bad_d, good_p, bad_p = [], [], [], []
    for r in dev[1:]:
        if len(r) < 11 or r[10].strip() != "eor":
            continue
        a, b = int(r[6]), int(r[7] or 99999999)
        (good_d if is_sonie(r[8].strip(), r[9].strip()) else bad_d).append((a, b))
    for r in par[1:]:
        if len(r) < 12 or r[11].strip() != "eor" or r[4].strip() != "SD_SO":
            continue
        a, b = int(r[1]), int(r[2] or 99999999)
        ok = "SYNOP" in r[7] and r[8].strip() == "Stundenwerte in UTC"
        (good_p if ok else bad_p).append((a, b))
    gd, bd, gp, bp = merged(good_d), merged(bad_d), merged(good_p), merged(bad_p)
    if [c.strip() for c in prod[0]] != ["STATIONS_ID", "MESS_DATUM", "QN_7", "SD_SO", "eor"]:
        fail(f"{path.name}: header {prod[0]}")
    vals: list[int] = []
    yrs: list[int] = []
    last = -1
    for r in prod[1:]:
        if not r:
            continue
        if int(r[0]) != sid:
            fail(f"{path.name}: station {r[0]}")
        t = int(r[1])
        if t <= last:
            fail(f"{path.name}: non-increasing MESS_DATUM {t}")
        last = t
        day, hour = divmod(t, 100)
        if not (covered(gd, day) and not covered(bd, day) and covered(gp, day) and not covered(bp, day)):
            continue
        if hour < 3 or hour > 20:
            continue
        cents = round(float(r[3]) * 100)
        if cents == -99900:
            continue
        if cents % 100 != 0 or not 0 <= cents <= 6000:
            return None, f"off-lattice value {r[3].strip()}"
        vals.append(cents // 100)
        yrs.append(day // 10000)
    mid: dict[int, int] = {}
    off: dict[int, int] = {}
    for v, y in zip(vals, yrs):
        if 1 <= v <= 59:
            mid[y] = mid.get(y, 0) + 1
            off[y] = off.get(y, 0) + (v % 6 != 0)
    bad_years = {y for y in mid if mid[y] >= 50 and 2 * off[y] < mid[y]}
    vals = [v for v, y in zip(vals, yrs) if y not in bad_years]
    if len(vals) < 1000:
        return None, f"thin ({len(vals)})"
    counts = [0] * 61
    for v in vals:
        counts[v] += 1
    if sum(1 for c in counts if c) < 20 or max(counts) * 20 >= 19 * len(vals):
        return None, "degenerate"
    return bytes(vals), "ok"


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
    total_vals = zeros = sixties = 0
    max_zero = 0.0
    for name, _size, _m, sid_s, *_ in plan:
        data, why = derive(dl / "historical" / name, int(sid_s))
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/station_{sid_s}.bin"
        if data is None:
            reasons[why.split(" ")[0]] = reasons.get(why.split(" ")[0], 0) + 1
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
        if max(got) > 60 or len(set(got)) < 20:
            fail(f"{rel}: degenerate or out of range")
        z = got.count(0)
        zeros += z
        sixties += got.count(60)
        total_vals += len(got)
        max_zero = max(max_zero, z / len(got))
        mid = [v for v in got if 0 < v < 60]
        if mid and sum(1 for v in mid if v % 6) / len(mid) < 0.6:
            fail(f"{rel}: overall share of 1..59 values off the 6-minute lattice below 0.6")
    if expected != set(by_path):
        fail("index has samples the verifier did not derive")
    if len(expected) < 50:
        fail(f"only {len(expected)} samples")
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
          f"zero_fraction={zeros / total_vals:.4f} sixty_fraction={sixties / total_vals:.4f} "
          f"max_station_zero_fraction={max_zero:.4f} excluded={reasons}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
