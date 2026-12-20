#!/usr/bin/env python3
"""Independent verification of the HiSPARC ext_timestamp samples.

Separate implementation from build_timestamps.py / validate_download.py:
inflates each <station>/<date>.tsv.gz with zlib (gzip wrapper, wbits=31),
works on bytes, checks the license line, the 'Data taken from' range, the
trailer and the pinned row count / sha256, re-derives ext_timestamp with
integer arithmetic (seconds * 10**9 + nanoseconds, 0 <= ns < 1e9), re-applies
the same exclusion rules (>1% of events with pulseheight -1 on detector 3/4,
non-increasing timestamps, >1800 s coverage gaps), and checks byte equality of every emitted sample with
struct-packed '<Q' values, every index field, the sample inventory, manifest
totals, repository floors and degeneracy rules.
"""
import argparse
import hashlib
import json
import statistics
import struct
import sys
import time
import tomllib
import zlib
from pathlib import Path

DATASET_ID = "hisparc_station_shower_trigger_ext_timestamp_ns_u64"
SERIES = "ext_timestamp_ns_u64"
LICENSE = b"# HiSPARC data is licensed under Creative Commons Attribution-ShareAlike 4.0."
TRAILER = b"# Finished downloading."
G = 1_000_000_000
LIMIT = 1800 * G


def fail(msg):
    print(f"VERIFY FAIL: {msg}", file=sys.stderr)
    sys.exit(1)


def utc_seconds(date):
    y, m, d = (int(x) for x in date.split("-"))
    # days from civil (Howard Hinnant), independent of calendar.timegm
    y2 = y - (m <= 2)
    era = y2 // 400
    yoe = y2 - era * 400
    doy = (153 * (m + (-3 if m > 2 else 9)) + 2) // 5 + d - 1
    doe = yoe * 365 + yoe // 4 - yoe // 100 + doy
    return (era * 146097 + doe - 719468) * 86400


def civil(secs):
    return time.strftime("%Y-%m-%d", time.gmtime(secs))


def derive(blob, station, date, num_events, sha_pin, bytes_pin):
    raw = zlib.decompress(blob, 31)
    if sha_pin and hashlib.sha256(raw).hexdigest() != sha_pin:
        fail(f"{station} {date}: raw TSV sha256 differs from pin")
    if bytes_pin and len(raw) != int(bytes_pin):
        fail(f"{station} {date}: raw TSV size differs from pin")
    lines = raw.rstrip(b"\n").split(b"\n")
    if lines[-1] != TRAILER:
        fail(f"{station} {date}: trailer missing")
    hdr = [ln for ln in lines if ln.startswith(b"#")]
    if hdr[6] != LICENSE:
        fail(f"{station} {date}: license line {hdr[6]!r}")
    t0 = utc_seconds(date)
    want = f"# Data taken from {date} 00:00:00 to {civil(t0 + 86400)} 00:00:00".encode()
    if hdr[4] != want or not hdr[2].startswith(f"# Station: ({station}) ".encode()):
        fail(f"{station} {date}: station/range header {hdr[2]!r} {hdr[4]!r}")
    vals = []
    m1 = bad = 0
    for ln in lines:
        if ln[:1] == b"#":
            continue
        f = ln.split(b"\t")
        if len(f) != 23:
            fail(f"{station} {date}: row with {len(f)} fields")
        if not (f[2].isdigit() and f[3].isdigit()):
            fail(f"{station} {date}: non-integer time fields")
        s, ns = int(f[2]), int(f[3])
        if ns >= G or not (t0 <= s < t0 + 86400):
            fail(f"{station} {date}: time out of range {s} {ns}")
        if f[6] == b"-1" or f[7] == b"-1":
            m1 += 1
        if any(x.startswith(b"-") and x != b"-1" for x in f[4:8]):
            bad += 1
        vals.append(s * G + ns)
    if len(vals) != int(num_events):
        fail(f"{station} {date}: {len(vals)} rows != pinned {num_events}")
    reasons = []
    if 100 * m1 > len(vals):
        reasons.append("two_detector")
    inc = all(b > a for a, b in zip(vals, vals[1:]))
    if not inc:
        reasons.append("not_increasing")
    mg = max((b - a for a, b in zip(vals, vals[1:])), default=0)
    if vals[0] - t0 * G > LIMIT or (t0 + 86400) * G - vals[-1] > LIMIT or mg > LIMIT:
        reasons.append("coverage")
    return vals, reasons, (m1, bad)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--sources", required=True)
    ap.add_argument("--download-dir", required=True)
    ap.add_argument("--data-root", required=True)
    a = ap.parse_args()
    root = Path(a.data_root)
    man = tomllib.loads(Path(a.manifest).read_text())
    if man["dataset_id"] != DATASET_ID:
        fail("manifest dataset_id")
    prim = [s for s in man["series"] if s.get("role") == "primary"]
    if len(prim) != 1 or prim[0]["id"] != SERIES:
        fail("manifest must declare exactly one primary series ext_timestamp_ns_u64")
    ser = prim[0]
    for k in ("role", "representation_class", "natural_record_kind", "source_format", "source_field"):
        if not ser.get(k):
            fail(f"manifest series missing {k}")
    if (ser["numeric_kind"], ser["bit_width"], ser["endianness"]) != ("uint", 64, "little"):
        fail("manifest series type")

    src_lines = Path(a.sources).read_text().splitlines()
    srcs = [dict(zip(src_lines[0].split("\t"), ln.split("\t"))) for ln in src_lines[1:]]
    for s in srcs:
        for k in ("bytes", "sha256"):
            if s[k] == "-":
                s[k] = ""
    idx_path = root / "index" / DATASET_ID / "samples.jsonl"
    index = [json.loads(ln) for ln in idx_path.read_text().splitlines() if ln.strip()]
    by_key = {(str(r["station"]), r["date"]): r for r in index}
    if len(by_key) != len(index):
        fail("duplicate index rows")
    stats = json.loads((root / "filtered" / DATASET_ID / "build_stats.json").read_text())
    build_excl = {(str(e["station"]), e["date"]): sorted(e["reasons"]) for e in stats["excluded"]}

    my_excl = {}
    hashes = set()
    total_vals = total_bytes = 0
    counts = []
    for s in srcs:
        st, date = s["station"], s["date"]
        blob = (Path(a.download_dir) / st / f"{date}.tsv.gz").read_bytes()
        vals, reasons, phc = derive(blob, st, date, s["num_events"], s["sha256"], s["bytes"])
        if reasons:
            my_excl[(st, date)] = sorted(reasons)
            if (st, date) in by_key:
                fail(f"{st} {date} should have been excluded ({reasons}) but is indexed")
            continue
        r = by_key.get((st, date))
        if r is None:
            fail(f"{st} {date} missing from index")
        expect = struct.pack(f"<{len(vals)}Q", *vals)
        sp = root / r["sample_path"]
        got = sp.read_bytes()
        if got != expect:
            fail(f"{sp}: bytes differ from re-derived values")
        h = hashlib.sha256(got).hexdigest()
        if h in hashes:
            fail(f"{sp}: duplicate sample")
        hashes.add(h)
        gaps = sorted(b - x for x, b in zip(vals, vals[1:]))
        checks = {
            "dataset_id": DATASET_ID, "series_id": SERIES, "numeric_kind": "uint", "bit_width": 64,
            "endianness": "little", "element_size_bytes": 8, "sample_size_bytes": len(got),
            "value_count": len(vals), "min": vals[0], "max": vals[-1], "min_gap_ns": gaps[0],
            "median_gap_ns": gaps[len(gaps) // 2], "max_gap_ns": gaps[-1], "sample_sha256": h,
            "events_ph34_minus1": phc[0], "events_ph_minus999": phc[1],
            "sample_path": f"samples/{DATASET_ID}/{SERIES}/s{st}_{date}.bin",
        }
        for k, v in checks.items():
            if r.get(k) != v:
                fail(f"{st} {date}: index {k}={r.get(k)!r} expected {v!r}")
        if len(set(vals)) < 1000 or gaps[0] <= 0:
            fail(f"{st} {date}: degenerate series")
        total_vals += len(vals)
        total_bytes += len(got)
        counts.append(len(vals))
    if my_excl != build_excl:
        fail(f"exclusion sets differ: verify={my_excl} build={build_excl}")
    on_disk = sorted(p.name for p in (root / "samples" / DATASET_ID / SERIES).iterdir())
    if on_disk != sorted(Path(r["sample_path"]).name for r in index):
        fail("sample directory inventory differs from index")
    if len(index) != len(srcs) - len(my_excl):
        fail("index row count")
    if ser["sample_count"] != len(index) or ser["total_size_bytes"] != total_bytes:
        fail(f"manifest totals sample_count={ser['sample_count']} total_size_bytes={ser['total_size_bytes']} "
             f"realized {len(index)} / {total_bytes}")
    if total_vals < 10000 or statistics.median(counts) < 1000:
        fail("repository floors")
    print(f"verify ok: samples={len(index)} values={total_vals} bytes={total_bytes} "
          f"excluded={len(my_excl)} stations={sorted({r['station'] for r in index})}")


if __name__ == "__main__":
    main()
