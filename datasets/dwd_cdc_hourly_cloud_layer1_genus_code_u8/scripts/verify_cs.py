#!/usr/bin/env python3
"""Independent verifier for dwd_cdc_hourly_cloud_layer1_genus_code_u8.

Usage: verify_cs.py <data_root> <manifest.toml>

Re-derives every station sample from the downloaded zips with its own parser
(csv module, header-name column lookup, integer timestamps,
year = MESS_DATUM // 1_000_000, integer-ratio year tests) using the same
selection and missing-value policy as scripts/cs.py:
  years >= 1991 with >= 8000 rows, >= 75% rows with V_S1_CS != -999 and
  >= 98% rows with V_N_I == 'P' qualify; the longest run of consecutive
  qualifying years (earliest on ties) must span >= 2 years; inside it rows
  with V_N == -999 are dropped, V_S1_CS 0..9 kept, -1 -> 254, -999 -> 255;
  a station needs >= 6 distinct genus codes and no value at >= 80%.
Then compares the bytes, the sample index and the manifest totals, and rejects
constant, degenerate or out-of-alphabet output (allowed: 0..9, 254, 255).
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

DATASET_ID = "dwd_cdc_hourly_cloud_layer1_genus_code_u8"
SERIES_ID = "cloud_layer1_genus_code_u8"
REQUIRED = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
            "element_size_bytes", "sample_size_bytes", "value_count"]
ALPHABET = set(range(10)) | {254, 255}
MAP = {i: i for i in range(10)}
MAP[-1] = 254
MAP[-999] = 255


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {msg}")


def derive(path: Path, sid: int) -> tuple[bytes | None, str, int]:
    with zipfile.ZipFile(path) as z:
        hits = [n for n in z.namelist() if n.startswith("produkt_cs_stunde_") and n.endswith(".txt")]
        if len(hits) != 1:
            fail(f"{path.name}: product members {hits}")
        rows = list(csv.reader(io.StringIO(z.read(hits[0]).decode("latin-1")), delimiter=";"))
    head = [c.strip() for c in rows[0]]
    if len(head) != 22 or head[-1] != "eor":
        fail(f"{path.name}: header {head}")
    col = {h: i for i, h in enumerate(head)}
    i_sid, i_t, i_vn, i_vni, i_cs = (col["STATIONS_ID"], col["MESS_DATUM"], col["V_N"],
                                     col["V_N_I"], col["V_S1_CS"])
    recs = []
    last = -1
    for r in rows[1:]:
        if not r:
            continue
        if len(r) != 22:
            fail(f"{path.name}: row with {len(r)} fields")
        if int(r[i_sid]) != sid:
            fail(f"{path.name}: station {r[i_sid]}")
        t = int(r[i_t])
        if not 1_000_000_000 <= t <= 9_999_999_999:
            fail(f"{path.name}: MESS_DATUM {r[i_t]!r}")
        if t <= last:
            fail(f"{path.name}: non-increasing / duplicate MESS_DATUM {t}")
        last = t
        cs = int(r[i_cs])
        if cs not in MAP:
            fail(f"{path.name}: V_S1_CS {cs}")
        recs.append((t // 1_000_000, int(r[i_vn]), r[i_vni].strip() == "P", cs))
    n_rows: dict[int, int] = {}
    n_rep: dict[int, int] = {}
    n_obs: dict[int, int] = {}
    for y, _vn, obs, cs in recs:
        n_rows[y] = n_rows.get(y, 0) + 1
        n_rep[y] = n_rep.get(y, 0) + (cs != -999)
        n_obs[y] = n_obs.get(y, 0) + obs
    good = sorted(y for y, n in n_rows.items()
                  if y >= 1991 and n >= 8000 and 4 * n_rep[y] >= 3 * n and 50 * n_obs[y] >= 49 * n)
    # longest consecutive run, earliest on ties
    best_start, best_len = None, 0
    i = 0
    while i < len(good):
        j = i
        while j + 1 < len(good) and good[j + 1] == good[j] + 1:
            j += 1
        if j - i + 1 > best_len:
            best_start, best_len = good[i], j - i + 1
        i = j + 1
    if best_len < 2:
        return None, f"short_run ({best_len})", 0
    lo, hi = best_start, best_start + best_len - 1
    dropped = sum(1 for y, vn, _o, _c in recs if lo <= y <= hi and vn == -999)
    out = bytes(MAP[cs] for y, vn, _o, cs in recs if lo <= y <= hi and vn != -999)
    n = len(out)
    counts = {v: out.count(v) for v in ALPHABET}
    if sum(1 for v in range(10) if counts[v]) < 6 or max(counts.values()) * 5 >= 4 * n:
        return None, "degenerate", dropped
    return out, "ok", dropped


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
    hist = {v: 0 for v in ALPHABET}
    max_top = 0.0
    for name, _size, _m, sid_s, *_ in plan:
        data, why, dropped = derive(dl / "historical" / name, int(sid_s))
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
        if r.get("rows_vn_missing_dropped") != dropped:
            fail(f"{rel}: V_N=-999 dropped count {r.get('rows_vn_missing_dropped')} != {dropped}")
        if not set(got) <= ALPHABET or len(set(got)) < 3:
            fail(f"{rel}: degenerate or out-of-alphabet values {sorted(set(got) - ALPHABET)[:5]}")
        if r.get("min") != min(got) or r.get("max") != max(got):
            fail(f"{rel}: index min/max wrong")
        c = {v: got.count(v) for v in ALPHABET}
        for v in ALPHABET:
            hist[v] += c[v]
        max_top = max(max_top, max(c.values()) / len(got))
        total_vals += len(got)
    if expected != set(by_path):
        fail("index has samples the verifier did not derive")
    if len(expected) < 20:
        fail(f"only {len(expected)} samples")
    if max(hist.values()) >= 0.8 * total_vals:
        fail("one value fills >= 80% of the whole series")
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
          f"histogram={ {v: hist[v] for v in sorted(hist)} } max_station_top_share={max_top:.4f} excluded={reasons}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
