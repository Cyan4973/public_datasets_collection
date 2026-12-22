#!/usr/bin/env python3
"""Independent verifier for hf_slippi_melee_post_frame_damage_percent_f32.

Re-walks every pinned .slp with its own event walker (written separately from
slp_percent.py: decodes percent with struct '>f' and re-encodes '<f', which is
bit-exact for every finite float32), re-applies the same policy (human ports
only, Nana follower events skipped, last post-frame event per (frame, port)
wins, frames contiguous, >= 1,000 values, finite 0 <= percent <= 999, not
constant, no duplicate streams) and checks sample bytes, every index field,
stored-float32 min/max, fill and f16-recoverability statistics, disjointness
from the accepted stick-X replay set, manifest totals and floors.
"""
import argparse
import collections
import hashlib
import json
import math
import os
import re
import struct
import tomllib

DATASET_ID = "hf_slippi_melee_post_frame_damage_percent_f32"
SERIES_ID = "damage_percent_f32"
MAGIC = bytes.fromhex("7b55037261775b2455236c")
MIN_VALUES = 1000
NAME_RE = re.compile(r"^samples/%s/%s/[0-9a-f]{16}_p[1-4]\.f32$" % (DATASET_ID, SERIES_ID))
INDEX_KEYS = {"dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
              "float_format", "element_size_bytes", "sample_size_bytes", "value_count",
              "replay_sha256_prefix", "port", "first_frame", "last_frame", "slippi_version",
              "min", "max", "top_value_share", "distinct_values", "runs",
              "f16_recoverable_fraction", "integer_fraction", "sha256"}
# A widened-binary16 code would sit near 1.0 (openipf precedent: guard 0.90 per sample).
MAX_MEDIAN_F16_FRACTION = 0.90


def fail(msg):
    raise SystemExit(f"VERIFY FAILED: {msg}")


def derive(buf: bytes):
    """Return (version_str, {port: (first_frame, last_frame, [float values])}) or raise ValueError."""
    if buf[:11] != MAGIC:
        raise ValueError("bad_header")
    (length,) = struct.unpack_from(">I", buf, 11)
    stop = 15 + length if length else len(buf)
    if stop > len(buf) or buf[15] != 0x35:
        raise ValueError("bad_raw")
    tsize = buf[16]
    table = {buf[17 + 3 * k]: int.from_bytes(buf[18 + 3 * k:20 + 3 * k], "big") for k in range((tsize - 1) // 3)}
    if table.get(0x38, 0) < 0x19:
        raise ValueError("post_frame_without_percent")
    i = 16 + tsize
    version = None
    kinds = None
    streams = collections.defaultdict(dict)
    while i < stop:
        c = buf[i]
        if c not in table:
            if length:
                raise ValueError("unknown_command")
            break
        ln = table[c]
        if i + 1 + ln > stop:
            if length:
                raise ValueError("event_truncated")
            break
        if c == 0x36:
            version = "%d.%d.%d" % (buf[i + 1], buf[i + 2], buf[i + 3])
            kinds = [buf[i + 1 + 0x65 + 0x24 * p] for p in range(4)]
        elif c == 0x38:
            if version is None:
                raise ValueError("post_frame_before_game_start")
            frame, port, follower = struct.unpack_from(">iBB", buf, i + 1)
            if follower == 0:
                # spec offset 0x16 counted from the command byte at i
                streams[port][frame] = struct.unpack_from(">f", buf, i + 0x16)[0]
        i += 1 + ln
    if version is None:
        raise ValueError("no_game_start")
    kept = {}
    for port, frames in streams.items():
        if kinds[port] != 0:
            continue
        lo, hi = min(frames), max(frames)
        if hi - lo + 1 != len(frames) or len(frames) < MIN_VALUES:
            continue
        vals = [frames[f] for f in range(lo, hi + 1)]
        if not all(math.isfinite(v) and 0.0 <= v <= 999.0 for v in vals):
            continue
        if min(vals) == max(vals):
            continue
        kept[port] = (lo, hi, vals)
    return version, kept


def half_exact(v):
    try:
        return struct.unpack("<e", struct.pack("<e", v))[0] == v
    except OverflowError:
        return False


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--sources", required=True)
    ap.add_argument("--excluded", required=True)
    ap.add_argument("--manifest", required=True)
    args = ap.parse_args()
    d = args.data_dir

    def tsv(path):
        with open(path, encoding="utf-8") as fh:
            hdr = fh.readline().rstrip("\n").split("\t")
            return [dict(zip(hdr, line.rstrip("\n").split("\t"))) for line in fh]

    sources = tsv(args.sources)
    excluded = {r["sha256"] for r in tsv(args.excluded)}
    if len(sources) != 1199 or len({s["sha256"] for s in sources}) != 1199:
        fail("sources.tsv must list 1,199 distinct replays")
    if len(excluded) != 1200 or excluded & {s["sha256"] for s in sources}:
        fail("selection is not disjoint from the 1,200 stick-X replays")

    expected = {}
    seen = set()
    for s in sources:
        path = os.path.join(d, "downloads", DATASET_ID, "slp", s["sha256"] + ".slp")
        if not os.path.isfile(path) or os.path.getsize(path) != int(s["size_bytes"]):
            fail(f"missing or wrong-size download for {s['replay_key']}")
        with open(path, "rb") as fh:
            buf = fh.read()
        try:
            version, kept = derive(buf)
        except ValueError:
            continue
        for port in sorted(kept):
            lo, hi, vals = kept[port]
            payload = struct.pack(f"<{len(vals)}f", *vals)
            h = hashlib.sha256(payload).hexdigest()
            if h in seen:
                continue
            seen.add(h)
            rel = f"samples/{DATASET_ID}/{SERIES_ID}/{s['sha256'][:16]}_p{port + 1}.f32"
            expected[rel] = (s["sha256"][:16], port + 1, lo, hi, version, vals, payload, h)

    with open(os.path.join(d, "index", DATASET_ID, "samples.jsonl"), encoding="utf-8") as fh:
        rows = [json.loads(line) for line in fh]
    by_path = {r["sample_path"]: r for r in rows}
    if len(by_path) != len(rows):
        fail("duplicate index rows")
    if set(by_path) != set(expected):
        fail(f"index/derivation mismatch: {len(set(by_path) ^ set(expected))} paths differ")
    sample_dir = os.path.join(d, "samples", DATASET_ID, SERIES_ID)
    on_disk = {f"samples/{DATASET_ID}/{SERIES_ID}/{n}" for n in os.listdir(sample_dir)}
    if on_disk != set(expected):
        fail("sample directory contents differ from derivation")

    total = 0
    counts = []
    f16_fracs = []
    top_shares = []
    for rel, (key, port, lo, hi, version, vals, payload, h) in sorted(expected.items()):
        r = by_path[rel]
        if set(r) != INDEX_KEYS or not NAME_RE.match(rel):
            fail(f"unexpected index schema or sample name: {rel}")
        with open(os.path.join(d, rel), "rb") as fh:
            data = fh.read()
        if data != payload:
            fail(f"sample bytes differ: {rel}")
        stored = struct.unpack(f"<{len(data) // 4}f", data)
        n = len(stored)
        hist = collections.Counter(data[k:k + 4] for k in range(0, len(data), 4))
        top = round(max(hist.values()) / n, 6)
        runs = 1 + sum(1 for k in range(1, n) if stored[k] != stored[k - 1])
        f16 = round(sum(1 for v in stored if half_exact(v)) / n, 6)
        integ = round(sum(1 for v in stored if v == math.floor(v)) / n, 6)
        want = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "float", "bit_width": 32,
                "endianness": "little", "float_format": "ieee754", "element_size_bytes": 4,
                "sample_size_bytes": len(data), "value_count": n, "replay_sha256_prefix": key, "port": port,
                "first_frame": lo, "last_frame": hi, "slippi_version": version,
                "min": min(stored), "max": max(stored), "top_value_share": top,
                "distinct_values": len(hist), "runs": runs, "f16_recoverable_fraction": f16,
                "integer_fraction": integ, "sha256": h}
        for k, v in want.items():
            if r[k] != v:
                fail(f"index field {k} mismatch for {rel}: {r[k]!r} != {v!r}")
        if len(hist) < 2 or min(stored) < 0.0 or max(stored) > 999.0:
            fail(f"degenerate or out-of-range percent stream: {rel}")
        total += n
        counts.append(n)
        f16_fracs.append(f16)
        top_shares.append(top)
    counts.sort()
    f16_fracs.sort()
    top_shares.sort()
    median = counts[len(counts) // 2]
    if total < 10_000 or median < MIN_VALUES:
        fail("acceptance floor not met")
    if f16_fracs[len(f16_fracs) // 2] > MAX_MEDIAN_F16_FRACTION:
        fail("median per-sample f16-recoverable fraction above 0.90: widened half-precision code")
    with open(args.manifest, "rb") as fh:
        man = tomllib.load(fh)
    series = [s for s in man["series"] if s["id"] == SERIES_ID]
    if len(man["series"]) != 1 or len(series) != 1:
        fail("manifest must declare exactly one series")
    if series[0]["sample_count"] != len(counts) or series[0]["total_size_bytes"] != 4 * total:
        fail(f"manifest totals mismatch: realized samples={len(counts)} bytes={4 * total}")
    games = len({v[0] for v in expected.values()})
    print(json.dumps({
        "verified_samples": len(counts), "games_with_samples": games, "total_values": total,
        "total_bytes": 4 * total, "median_values": median, "min_values": counts[0], "max_values": counts[-1],
        "median_f16_recoverable_fraction": f16_fracs[len(f16_fracs) // 2],
        "samples_f16_recoverable_gt_0.9": sum(1 for f in f16_fracs if f > 0.9),
        "median_top_value_share": top_shares[len(top_shares) // 2], "max_top_value_share": top_shares[-1],
    }, indent=1))
    print("VERIFY OK")


if __name__ == "__main__":
    main()
