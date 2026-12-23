"""Independently re-derive and check the Y-axis rate-gyro samples (local files only).

usage: verify.py <data_root> <recipe_dir>

Independent of build.py: one-shot zlib.decompress + binascii.crc32 instead of
the streaming inflater, csv.reader on decoded text instead of byte splitting,
and a residual-based lattice test. Checks: every one of the 4,200 expected
samples is byte-identical to the re-derived float64 column, the index rows
match (paths, sizes, counts, stored-dtype min/max, sha256), manifest totals
match, every value is an integer multiple of 0.005 deg/s in rad/s, no sample
is constant or degenerate, and the float32-exact share stays low.
"""
import binascii
import csv
import hashlib
import io
import json
import math
import multiprocessing
import os
import re
import struct
import sys
import tomllib
import zlib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gyro_common as gc  # noqa: E402

TOKEN_RE = re.compile(r"-?\d\.\d{16}E[+-]\d{1,3}")
MAX_SAMPLE_F32_SHARE = 0.25
MAX_OVERALL_F32_SHARE = 0.10
MIN_DISTINCT = 20


def parse_gyro_y_independent(text):
    """Column 2 of a 'Rate Gyroscopes.txt' member; raises ValueError on any defect."""
    if not text.endswith(b"\r\n") or text.count(b"\n") != text.count(b"\r\n"):
        raise ValueError("line endings are not uniform CRLF")
    s = text.decode("ascii")
    out = []
    last_t = None
    n = 0
    for n, row in enumerate(csv.reader(io.StringIO(s, newline=""), delimiter="\t", quoting=csv.QUOTE_NONE), 1):
        if len(row) != 5:
            raise ValueError("row %d has %d columns" % (n, len(row)))
        nums = [float(x) for x in row]
        if any(math.isnan(x) or math.isinf(x) for x in nums):
            raise ValueError("row %d non-finite" % n)
        if last_t is not None and nums[0] <= last_t:
            raise ValueError("row %d time not increasing" % n)
        last_t = nums[0]
        if TOKEN_RE.fullmatch(row[2]) is None:
            raise ValueError("row %d gyro token not full precision: %r" % (n, row[2]))
        v = nums[2]
        k = round(v / gc.STEP)
        if abs(v - k * gc.STEP) > 1e-9 * max(gc.STEP, abs(v)):
            raise ValueError("row %d gyro value off lattice: %r" % (n, row[2]))
        out.append(v)
    if n != text.count(b"\r\n"):
        raise ValueError("row count %d != line count %d" % (n, text.count(b"\r\n")))
    return out


def check_one(job):
    date, m, dl_dir, sample_path = job
    raw = open(os.path.join(dl_dir, date, "gyro", m["member_id"] + ".deflate"), "rb").read()
    if len(raw) != m["csize"]:
        raise ValueError("%s %s compressed size" % (date, m["member_id"]))
    text = zlib.decompress(raw, -15)
    if len(text) != m["usize"] or (binascii.crc32(text) & 0xFFFFFFFF) != m["crc32"]:
        raise ValueError("%s %s size/CRC32 mismatch" % (date, m["member_id"]))
    vals = parse_gyro_y_independent(text)
    expect = struct.pack("<%dd" % len(vals), *vals)
    got = open(sample_path, "rb").read()
    if got != expect:
        raise ValueError("%s differs from the re-derived column" % sample_path)
    stored = struct.unpack("<%dd" % (len(got) // 8), got)
    distinct = len(set(stored))
    mean = sum(stored) / len(stored)
    var = sum((v - mean) ** 2 for v in stored) / len(stored)
    f32 = sum(1 for v in stored if struct.unpack("<f", struct.pack("<f", v))[0] == v)
    return {"path": sample_path, "n": len(stored), "bytes": len(got), "min": min(stored), "max": max(stored),
            "distinct": distinct, "var": var, "f32": f32, "sha256": hashlib.sha256(got).hexdigest()}


def main():
    data_root, recipe_dir = sys.argv[1], sys.argv[2]
    dl_dir = os.path.join(data_root, "downloads", gc.DATASET_ID)
    out_dir = os.path.join(data_root, "samples", gc.DATASET_ID, gc.SERIES_ID)
    idx_path = os.path.join(data_root, "index", gc.DATASET_ID, "samples.jsonl")
    jobs = []
    for s in gc.load_sources(recipe_dir):
        mem = gc.load_members(os.path.join(dl_dir, s["date"], "members.tsv"))
        ids = {m["member_id"] for m in mem}
        want = {gc.member_id(d, r, sp) for d in gc.DIRECTIONS for r in gc.RUNS for sp in gc.SPEEDS}
        if ids != want:
            raise SystemExit("FATAL: %s member set incomplete" % s["date"])
        for m in mem:
            jobs.append((s["date"], m, dl_dir, os.path.join(out_dir, gc.sample_name(s["date"], m["member_id"]) + ".bin")))
    if len(jobs) != 4200:
        raise SystemExit("FATAL: expected 4200 samples, planned %d" % len(jobs))
    on_disk = set(os.listdir(out_dir))
    planned = {os.path.basename(j[3]) for j in jobs}
    if on_disk != planned:
        raise SystemExit("FATAL: sample dir mismatch: missing=%r extra=%r"
                         % (sorted(planned - on_disk)[:5], sorted(on_disk - planned)[:5]))
    workers = max(1, min(16, (os.cpu_count() or 2) - 1))
    with multiprocessing.get_context("fork").Pool(workers) as pool:
        res = pool.map(check_one, jobs, chunksize=4)
    by_path = {os.path.relpath(r["path"], data_root): r for r in res}

    rows = [json.loads(l) for l in open(idx_path, encoding="utf-8")]
    if len(rows) != len(res) or {r["sample_path"] for r in rows} != set(by_path):
        raise SystemExit("FATAL: index rows do not match the sample set")
    for r in rows:
        st = by_path[r["sample_path"]]
        fixed = {"dataset_id": gc.DATASET_ID, "series_id": gc.SERIES_ID, "numeric_kind": "float",
                 "bit_width": 64, "float_format": "ieee754", "endianness": "little", "element_size_bytes": 8}
        for k, v in fixed.items():
            if r.get(k) != v:
                raise SystemExit("FATAL: index %s %s=%r" % (r["sample_path"], k, r.get(k)))
        if (r["sample_size_bytes"], r["value_count"], r["sha256"]) != (st["bytes"], st["n"], st["sha256"]):
            raise SystemExit("FATAL: index size/count/hash mismatch for %s" % r["sample_path"])
        if struct.pack("<d", r["min"]) != struct.pack("<d", st["min"]) or r["max"] != st["max"]:
            if not (r["min"] == st["min"] and r["max"] == st["max"]):
                raise SystemExit("FATAL: index min/max mismatch for %s" % r["sample_path"])
    for st in res:
        if st["n"] < 1000:
            raise SystemExit("FATAL: %s below 1000 values" % st["path"])
        if st["distinct"] < MIN_DISTINCT or st["var"] <= 0 or st["min"] == st["max"]:
            raise SystemExit("FATAL: degenerate sample %s (distinct=%d)" % (st["path"], st["distinct"]))
        if st["f32"] / st["n"] > MAX_SAMPLE_F32_SHARE:
            raise SystemExit("FATAL: %s float32-exact share %.3f" % (st["path"], st["f32"] / st["n"]))
    if len({st["sha256"] for st in res}) != len(res):
        raise SystemExit("FATAL: duplicate samples")
    n = sum(st["n"] for st in res)
    tot = sum(st["bytes"] for st in res)
    f32 = sum(st["f32"] for st in res)
    if f32 / n > MAX_OVERALL_F32_SHARE:
        raise SystemExit("FATAL: overall float32-exact share %.4f" % (f32 / n))

    man = tomllib.load(open(os.path.join(recipe_dir, "manifest.toml"), "rb"))
    prim = [s for s in man["series"] if s.get("role") == "primary"]
    if len(prim) != 1 or prim[0]["id"] != gc.SERIES_ID:
        raise SystemExit("FATAL: manifest must declare exactly one primary series %s" % gc.SERIES_ID)
    if (prim[0]["sample_count"], prim[0]["total_size_bytes"]) != (len(res), tot):
        raise SystemExit("FATAL: manifest sample_count/total_size_bytes %r/%r != realized %d/%d"
                         % (prim[0]["sample_count"], prim[0]["total_size_bytes"], len(res), tot))
    print("verify ok: samples=%d values=%d bytes=%d f32_exact_share=%.5f distinct_min=%d lattice=100%%"
          % (len(res), n, tot, f32 / n, min(st["distinct"] for st in res)))


if __name__ == "__main__":
    main()
