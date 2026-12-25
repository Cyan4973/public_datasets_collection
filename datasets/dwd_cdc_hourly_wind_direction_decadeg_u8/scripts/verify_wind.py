#!/usr/bin/env python3
"""Independent verifier for dwd_cdc_hourly_wind_direction_decadeg_u8.

Usage: verify_wind.py <data_root> <manifest.toml>

Re-derives every station sample from the downloaded zips with its own parser
(csv module, integer timestamps, a string lookup table for the 37 lattice
values "0".."360"), using the same policy as scripts/wind.py:
  * drop D = -999 (missing) and D = 990 (variable); other integers outside
    {0, 10, ..., 360} are dropped as keying errors, at most 3 per station and
    20 overall (failure beyond that, and for non-integer text); store D / 10;
  * per calendar year: >= 100 non-calm values, odd-code share 0.25..0.75,
    all codes 1..36 present when the year has >= 4000 non-calm values, and
    >= 30 distinct codes 1..36 when it has 1000..3999 non-calm values;
  * per month of a kept year: dropped when it has >= 300 non-calm values and
    an odd-code share outside 0.15..0.85;
  * cross-station duplicates: in ascending station order, a month with >= 100
    kept values whose ordered (MESS_DATUM, code) sequence equals a month
    already emitted by an earlier kept station is dropped;
  * station (on what remains): >= 1000 values, >= 10 distinct codes, top
    code < 80%.
After the rule it also fails if any two emitted samples still share an
identical station month (>= 100 values).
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
from array import array
import zipfile
from pathlib import Path

DATASET_ID = "dwd_cdc_hourly_wind_direction_decadeg_u8"
SERIES_ID = "wind_direction_decadeg_u8"
REQUIRED = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
            "element_size_bytes", "sample_size_bytes", "value_count"]
CODE = {str(10 * i): i for i in range(37)}
DROP = {"-999", "990"}
OFF = [0]
STATS = {"odd_months": 0, "dup_months": 0, "dup_values": 0}


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {msg}")


def year_ok(codes: list[int]) -> bool:
    counts = [0] * 37
    for v in codes:
        counts[v] += 1
    noncalm = sum(counts[1:])
    if noncalm < 100:
        return False
    odd = sum(counts[1::2])
    if odd * 4 < noncalm or odd * 4 > 3 * noncalm:
        return False
    if noncalm >= 4000 and min(counts[1:]) == 0:
        return False
    if 1000 <= noncalm < 4000 and 36 - counts[1:].count(0) < 30:
        return False
    return True


def month_ok(codes: list[int]) -> bool:
    noncalm = len(codes) - codes.count(0)
    if noncalm < 300:
        return True
    odd = sum(v & 1 for v in codes)
    return 0.15 * noncalm <= odd <= 0.85 * noncalm


def seq_key(ts: list[int], codes: list[int]) -> bytes:
    a = array("q", (t * 100 + v for t, v in zip(ts, codes)))
    return hashlib.blake2b(a.tobytes(), digest_size=20).digest()


def derive(path: Path, sid: int) -> list:
    with zipfile.ZipFile(path) as z:
        hits = [n for n in z.namelist() if n.startswith("produkt_ff_stunde_") and n.endswith(".txt")]
        if len(hits) != 1:
            fail(f"{path.name}: product members {hits}")
        rows = list(csv.reader(io.StringIO(z.read(hits[0]).decode("latin-1")), delimiter=";"))
    if [c.strip() for c in rows[0]] != ["STATIONS_ID", "MESS_DATUM", "QN_3", "F", "D", "eor"]:
        fail(f"{path.name}: header {rows[0]}")
    by_year: dict[int, list[tuple[int, int]]] = {}
    last = -1
    off_here = 0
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
        s = r[4].strip()
        if s in DROP:
            continue
        v = CODE.get(s)
        if v is None:
            int(s)  # non-integer text raises
            OFF[0] += 1
            off_here += 1
            if off_here > 3:
                fail(f"{path.name}: more than 3 off-lattice D values")
            continue
        by_year.setdefault(t // 1_000_000, []).append((t, v))
    months: list[tuple[int, list[int], list[int]]] = []
    for y in sorted(by_year):
        pairs = by_year[y]
        if not year_ok([v for _, v in pairs]):
            continue
        groups: dict[int, tuple[list[int], list[int]]] = {}
        for t, v in pairs:
            g = groups.setdefault(t // 10_000, ([], []))
            g[0].append(t)
            g[1].append(v)
        for m in sorted(groups):
            ts, codes = groups[m]
            if month_ok(codes):
                months.append((m, ts, codes))
            else:
                STATS["odd_months"] += 1
    return months


def finish(months, sid_s: str, emitted: dict) -> tuple[bytes | None, str, list]:
    kept = []
    for m, ts, codes in months:
        k = seq_key(ts, codes) if len(codes) >= 100 else None
        if k is not None and k in emitted:
            STATS["dup_months"] += 1
            STATS["dup_values"] += len(codes)
            continue
        kept.append((m, ts, codes, k))
    out = bytearray()
    for _, _, codes, _ in kept:
        out.extend(codes)
    n = len(out)
    if n < 1000:
        return None, f"thin ({n})", kept
    counts = [out.count(i) for i in range(37)]
    if sum(1 for c in counts if c) < 10 or max(counts) * 5 >= 4 * n:
        return None, "degenerate", kept
    for _, _, _, k in kept:
        if k is not None:
            emitted.setdefault(k, sid_s)
    return bytes(out), "ok", kept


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
    hist = [0] * 37
    max_top = 0.0
    emitted: dict[bytes, str] = {}
    seen_month: dict[tuple[int, bytes], str] = {}
    prev_sid = ""
    for name, _size, _m, sid_s, *_ in plan:
        if sid_s <= prev_sid:
            fail("plan.tsv not in ascending station order")
        prev_sid = sid_s
        data, why, kept = finish(derive(dl / "historical" / name, int(sid_s)), sid_s, emitted)
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/station_{sid_s}.bin"
        if data is None:
            key = why.split(" ")[0]
            reasons[key] = reasons.get(key, 0) + 1
            if rel in by_path:
                fail(f"{rel} present but verifier excludes it: {why}")
            continue
        expected.add(rel)
        for m, ts, codes, _ in kept:
            if len(codes) < 100:
                continue
            pk = (m, hashlib.sha1(bytes(codes) + "".join(map(str, ts)).encode()).digest())
            if pk in seen_month:
                fail(f"station {sid_s} month {m} duplicates emitted station {seen_month[pk]}")
            seen_month[pk] = sid_s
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
        if max(got) > 36 or len(set(got)) < 10:
            fail(f"{rel}: degenerate or out of range")
        if r.get("min") != min(got) or r.get("max") != max(got):
            fail(f"{rel}: index min/max wrong")
        c = [got.count(i) for i in range(37)]
        for i in range(37):
            hist[i] += c[i]
        max_top = max(max_top, max(c) / len(got))
        total_vals += len(got)
    if expected != set(by_path):
        fail("index has samples the verifier did not derive")
    if OFF[0] > 20:
        fail(f"{OFF[0]} off-lattice D values overall")
    if len(expected) < 50:
        fail(f"only {len(expected)} samples")
    if max(hist) >= 0.8 * total_vals:
        fail("one code fills >= 80% of the whole series")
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
          f"histogram={hist} max_station_top_share={max_top:.4f} excluded={reasons} off_lattice_dropped={OFF[0]} "
          f"odd_share_months_dropped={STATS['odd_months']} duplicate_months_dropped={STATS['dup_months']} "
          f"duplicate_values_dropped={STATS['dup_values']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
