#!/usr/bin/env python3
"""Independent verifier for ooi_rca_axial_botpt_nano_bottom_pressure_f64.

Re-derives every sample from the pinned downloads with a separate parser
(comma split + character-class checks + exact integer micro-psia arithmetic
instead of the build's regex + float()), then checks sample bytes, index rows,
manifest totals, download hashes, and degeneracy. Same missing-value policy as
build: only strictly well-formed NANO,P rows with 2200 <= p <= 2300 psia are
kept, in file order; nothing is imputed.
"""
import argparse
import hashlib
import json
import math
import struct
import sys
import tomllib
from pathlib import Path

DATASET_ID = "ooi_rca_axial_botpt_nano_bottom_pressure_f64"
SERIES_ID = "botpt_nano_bottom_pressure_psia_f64"
DIG = set(b"0123456789")


def digits(b, n=None):
    return len(b) > 0 and (n is None or len(b) == n) and all(c in DIG for c in b)


def ts_ok(ts):
    # YYYY/MM/DD HH:MM:SS.fff
    if len(ts) != 23 or ts[4:5] != b"/" or ts[7:8] != b"/" or ts[10:11] != b" " \
            or ts[13:14] != b":" or ts[16:17] != b":" or ts[19:20] != b".":
        return False
    for a, b in ((0, 4), (5, 7), (8, 10), (11, 13), (14, 16), (17, 19), (20, 23)):
        if not digits(ts[a:b]):
            return False
    mo, d = int(ts[5:7]), int(ts[8:10])
    return 1 <= mo <= 12 and 1 <= d <= 31 and int(ts[11:13]) < 24 and int(ts[14:16]) < 60 and int(ts[17:19]) < 60


def rederive(path):
    out = []
    malformed = 0
    with open(path, "rb") as fh:
        for raw in fh:
            line = raw.rstrip(b"\r\n")
            if not line.startswith(b"NANO,P,"):
                continue
            f = line.split(b",")
            if len(f) != 5 or not ts_ok(f[2]):
                malformed += 1
                continue
            p = f[3].split(b".")
            t = f[4].lstrip(b"-").split(b".")
            if len(p) != 2 or not digits(p[0], 4) or not digits(p[1], 6) \
                    or len(t) != 2 or not (1 <= len(t[0]) <= 3) or not digits(t[0]) \
                    or not (6 <= len(t[1]) <= 9) or not digits(t[1]):
                malformed += 1
                continue
            micro = int(p[0]) * 1_000_000 + int(p[1])
            if not (2_200_000_000 <= micro <= 2_300_000_000):
                malformed += 1
                continue
            out.append(micro / 1_000_000)   # correctly rounded int/int division
    return out, malformed


def sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def tsv(path):
    with open(path, encoding="utf-8") as fh:
        hdr = fh.readline().rstrip("\n").split("\t")
        return [dict(zip(hdr, l.rstrip("\n").split("\t"))) for l in fh if l.strip()]


def fail(msg):
    print(f"VERIFY FAIL: {msg}", file=sys.stderr)
    sys.exit(1)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo-root", required=True)
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--recipe-dir", required=True)
    a = ap.parse_args()
    data_root = Path(a.data_dir)
    if not data_root.is_absolute():
        data_root = Path(a.repo_root) / data_root
    recipe = Path(a.recipe_dir)
    manifest = tomllib.loads((recipe / "manifest.toml").read_text())
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        fail("manifest series missing")
    series = series[0]
    sources = tsv(recipe / "sources.tsv")
    plan = {r["day"]: r for r in tsv(data_root / "downloads" / DATASET_ID / "download_plan.tsv")}
    idx_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(l) for l in idx_path.read_text().splitlines() if l.strip()]
    if len(rows) != len(sources):
        fail(f"index has {len(rows)} rows, sources {len(sources)}")
    by_day = {r["day"]: r for r in rows}
    days = sorted(by_day)
    for x, y in zip(days, days[1:]):
        if (int(y) - int(x)) < 2 and y[:6] == x[:6]:
            fail(f"adjacent days {x} {y} (would share boundary rows)")
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    on_disk = {p.name for p in out_dir.iterdir()}
    total_bytes = total_vals = 0
    for src in sources:
        day = src["day"]
        r = by_day.get(day)
        if r is None:
            fail(f"no index row for {day}")
        for k, v in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "float"),
                     ("bit_width", 64), ("endianness", "little"), ("element_size_bytes", 8),
                     ("float_format", "ieee754"), ("source_file", src["filename"])):
            if r.get(k) != v:
                fail(f"{day}: index {k}={r.get(k)!r} expected {v!r}")
        dl = data_root / "downloads" / DATASET_ID / src["filename"]
        if dl.stat().st_size != int(src["size_bytes"]):
            fail(f"{day}: download size mismatch")
        if sha(dl) != plan[day]["sha256"]:
            fail(f"{day}: download sha256 mismatch")
        vals, malformed = rederive(dl)
        if malformed > 200:
            fail(f"{day}: {malformed} malformed NANO,P lines")
        if len(vals) < 1_700_000:
            fail(f"{day}: only {len(vals)} NANO,P rows")
        expected = struct.pack(f"<{len(vals)}d", *vals)
        sp = data_root / r["sample_path"]
        got = sp.read_bytes()
        if got != expected:
            fail(f"{day}: sample bytes differ from re-derivation")
        if r["sample_size_bytes"] != len(got) or r["value_count"] != len(vals) or r["sha256"] != hashlib.sha256(got).hexdigest():
            fail(f"{day}: index size/count/sha mismatch")
        if r["min"] != min(vals) or r["max"] != max(vals):
            fail(f"{day}: index min/max mismatch")
        distinct = len(set(vals))
        mean = math.fsum(vals) / len(vals)
        sd = math.sqrt(math.fsum((v - mean) ** 2 for v in vals) / len(vals))
        run = best = 1
        zero = 0
        for x, y in zip(vals, vals[1:]):
            if x == y:
                zero += 1
                run += 1
                best = max(best, run)
            else:
                run = 1
        if distinct < 10_000 or sd <= 0 or best > 200:
            fail(f"{day}: degenerate (distinct={distinct} sd={sd} max_run={best})")
        if not (2240 <= mean <= 2265):
            fail(f"{day}: mean {mean} outside the Axial caldera BOTPTA301 scale")
        on_disk.discard(sp.name)
        total_bytes += len(got)
        total_vals += len(vals)
        print(f"ok day={day} n={len(vals)} malformed={malformed} distinct={distinct} mean={mean:.6f} "
              f"sd={sd:.6f} zero_delta={zero / (len(vals) - 1):.5f} max_run={best}", flush=True)
    if on_disk:
        fail(f"stray sample files: {sorted(on_disk)}")
    if series["sample_count"] != len(rows) or series["total_size_bytes"] != total_bytes:
        fail(f"manifest totals sample_count={series['sample_count']} total_size_bytes={series['total_size_bytes']} "
             f"vs realized {len(rows)} / {total_bytes}")
    print(f"verify ok samples={len(rows)} values={total_vals} bytes={total_bytes}")


if __name__ == "__main__":
    main()
