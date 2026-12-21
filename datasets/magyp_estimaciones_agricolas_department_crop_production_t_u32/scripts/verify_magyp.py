#!/usr/bin/env python3
"""Independently re-derive and check the MAGyP produccion_tm samples.

Does not use the csv module or build_magyp.py: each CSV line is matched with
one anchored bytes regex. Checks sample bytes, index fields, the row-drop
policy (including that dropped totals really duplicate their components),
degeneracy, manifest totals and the repository floors.
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import re
import struct
import sys
import tomllib
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import policy as P  # noqa: E402

# Numeric cells are quoted ("123") on 158,499 rows and bare integers on the
# first 2,000 data rows; a matched optional quote pair is accepted via backrefs.
# The four location cells are quoted strings, except on 8 unlocated rows where
# they are the bare token NULL (normalized to "NULL" below).
def _loc(name: str) -> bytes:
    return rb'(?:"(?P<%s>[^"]*)"|(?P<%s_null>NULL))' % (name.encode(), name.encode())


def _num(name: str) -> bytes:
    return rb'(?P<%s_q>"?)(?P<%s>\d+)(?P=%s_q)' % (name.encode(), name.encode(), name.encode())


LINE_RE = re.compile(
    rb'"(?P<cultivo>[^"]*)","(?P<anio>\d{4})","(?P<ca>\d{4})/(?P<cb>\d{4})",'
    + b",".join([_loc("prov"), _loc("prov_id"), _loc("dept"), _loc("dept_id"),
                 _num("sembrada"), _num("cosechada"), _num("prod"), _num("rend")])
)


def _cell(m: re.Match, name: str) -> str:
    return "NULL" if m.group(name + "_null") is not None else m.group(name).decode("utf-8")
HEADER_LINE = ",".join(f'"{h}"' for h in P.HEADER).encode()


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {msg}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--csv", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--manifest", required=True)
    args = ap.parse_args()
    data_root = Path(args.data_root)
    raw = Path(args.csv).read_bytes()
    if len(raw) != P.CSV_SIZE or hashlib.sha256(raw).hexdigest() != P.CSV_SHA256:
        fail("source CSV does not match pinned size/sha256")
    lines = raw.split(b"\n")
    if lines and lines[-1] == b"":
        lines.pop()
    lines = [ln[:-1] if ln.endswith(b"\r") else ln for ln in lines]
    if lines[0] != HEADER_LINE:
        fail(f"header {lines[0][:200]!r}")
    recs = []
    quoted_numeric = 0
    for i, ln in enumerate(lines[1:], 2):
        m = LINE_RE.fullmatch(ln)
        if not m:
            fail(f"line {i} does not match the expected layout: {ln[:160]!r}")
        crop = m.group("cultivo").decode("utf-8")
        a, b = int(m.group("ca")), int(m.group("cb"))
        if b != a + 1 or int(m.group("anio")) not in (a, b):
            fail(f"line {i}: inconsistent anio/campania {m.group('anio')!r} {a}/{b}")
        if crop not in P.CROPS:
            fail(f"line {i}: unknown crop {crop!r}")
        if m.group("prod_q"):
            quoted_numeric += 1
        recs.append((crop, f"{a}/{b}", _cell(m, "prov_id"), _cell(m, "dept_id"), int(m.group("prod"))))
    if len(recs) != P.CSV_ROWS:
        fail(f"{len(recs)} rows, expected {P.CSV_ROWS}")
    print(f"parsed rows={len(recs)} rows_with_quoted_numeric_cells={quoted_numeric}")
    if {r[0] for r in recs} != P.CROPS:
        fail("crop vocabulary differs from the pinned 41 crops")

    by_key = collections.defaultdict(dict)
    for crop, camp, prov, dept, prod in recs:
        by_key[(camp, prov, dept)][crop] = prod
    expected: dict[str, list[int]] = {P.campaign_label(y): [] for y in range(P.FIRST_CAMPAIGN, P.LAST_CAMPAIGN + 1)}
    null_rows = 0
    dup_checks = collections.Counter()
    for crop, camp, prov, dept, prod in recs:
        if camp not in expected:
            fail(f"unexpected campaign {camp}")
        if prov == "NULL" or dept == "NULL":
            null_rows += 1
            continue
        if crop in P.SUBSET_CROPS:
            parent = by_key[(camp, prov, dept)].get("trigo total")
            dup_checks["subset_rows"] += 1
            if parent is not None and prod <= parent:
                dup_checks["subset_le_parent"] += 1
            continue
        comps = P.TOTAL_COMPONENTS.get(crop)
        if comps:
            d = by_key[(camp, prov, dept)]
            present = [d[c] for c in comps if c in d]
            if present:
                dup_checks["total_dropped"] += 1
                if abs(sum(present) - prod) <= 1:
                    dup_checks["total_eq_sum_pm1"] += 1
                continue
        if prod > P.U32_MAX:
            fail(f"produccion_tm {prod} exceeds uint32")
        expected[camp].append(prod)
    if null_rows > P.MAX_NULL_LOCATION_ROWS:
        fail(f"{null_rows} NULL-location rows")
    if dup_checks["total_eq_sum_pm1"] < 0.97 * dup_checks["total_dropped"]:
        fail(f"dropped totals do not match component sums: {dict(dup_checks)}")
    if dup_checks["subset_le_parent"] < 0.97 * dup_checks["subset_rows"]:
        fail(f"trigo candeal is not a subset of trigo total: {dict(dup_checks)}")
    print(f"row_policy null_rows={null_rows} checks={dict(dup_checks)}")

    index_path = data_root / "index" / P.DATASET_ID / "samples.jsonl"
    rows = [json.loads(x) for x in index_path.read_text(encoding="utf-8").splitlines() if x.strip()]
    if len(rows) != P.N_CAMPAIGNS:
        fail(f"index has {len(rows)} rows, expected {P.N_CAMPAIGNS}")
    out_dir = data_root / "samples" / P.DATASET_ID / P.SERIES_ID
    on_disk = sorted(p.name for p in out_dir.glob("*.bin"))
    if on_disk != sorted(P.sample_name(c) for c in expected):
        fail("sample files on disk differ from the expected campaign set")
    total_vals = total_bytes = 0
    counts = []
    seen = set()
    for row, (camp, vals) in zip(rows, expected.items()):
        rel = f"samples/{P.DATASET_ID}/{P.SERIES_ID}/{P.sample_name(camp)}"
        want = {"dataset_id": P.DATASET_ID, "series_id": P.SERIES_ID, "sample_path": rel,
                "numeric_kind": "uint", "bit_width": 32, "endianness": "little",
                "element_size_bytes": 4, "sample_size_bytes": 4 * len(vals),
                "value_count": len(vals), "campania": camp}
        for k, v in want.items():
            if row.get(k) != v:
                fail(f"{camp}: index {k}={row.get(k)!r}, expected {v!r}")
        blob = (data_root / rel).read_bytes()
        ref = struct.pack(f"<{len(vals)}I", *vals)
        if blob != ref:
            fail(f"{camp}: sample bytes differ from the independent re-derivation")
        if row.get("sha256") != hashlib.sha256(blob).hexdigest():
            fail(f"{camp}: sha256 mismatch")
        n = len(vals)
        top = collections.Counter(vals).most_common(1)[0][1]
        distinct = len(set(vals))
        gt16 = sum(1 for x in vals if x > 0xFFFF)
        for k, v in (("min", min(vals)), ("max", max(vals)), ("distinct", distinct),
                     ("zero_count", vals.count(0)), ("gt_65535_count", gt16)):
            if row.get(k) != v:
                fail(f"{camp}: index {k}={row.get(k)!r}, recomputed {v}")
        if n < 1000:
            fail(f"{camp}: {n} values below the 1,000 median floor guard")
        if distinct < 500 or top / n >= 0.5:
            fail(f"{camp}: degenerate (distinct={distinct}, top_frac={top / n:.3f})")
        if max(vals) < 1 << 20 or gt16 < 0.01 * n:
            fail(f"{camp}: upper bytes unused (max={max(vals)}, gt65535={gt16})")
        digest = hashlib.sha256(blob).digest()
        if digest in seen:
            fail(f"{camp}: duplicate sample")
        seen.add(digest)
        total_vals += n
        total_bytes += len(blob)
        counts.append(n)
        print(f"ok campania={camp} values={n} max={max(vals)} zeros={vals.count(0)} gt65535={gt16} distinct={distinct}")

    counts.sort()
    median = counts[len(counts) // 2] if len(counts) % 2 else (counts[len(counts) // 2 - 1] + counts[len(counts) // 2]) / 2
    if not (total_vals >= 10000 or total_bytes >= 100000) or median < 1000:
        fail(f"floors: values={total_vals} bytes={total_bytes} median={median}")

    man = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    series = [s for s in man["series"] if s["id"] == P.SERIES_ID]
    if len(series) != 1 or len(man["series"]) != 1:
        fail("manifest must declare exactly the one primary series")
    s = series[0]
    if s["sample_count"] != len(rows) or s["total_size_bytes"] != total_bytes:
        fail(f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} "
             f"!= realized {len(rows)}/{total_bytes}")
    print(f"verify_ok samples={len(rows)} values={total_vals} bytes={total_bytes} median_values={median}")


if __name__ == "__main__":
    main()
