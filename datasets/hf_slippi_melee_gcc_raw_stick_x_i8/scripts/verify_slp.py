#!/usr/bin/env python3
"""Independent verifier for hf_slippi_melee_gcc_raw_stick_x_i8.

Re-walks every pinned .slp with its own event walker (written separately from
slp_raw_stick.py), re-applies the same policy (human ports only, Nana
follower events skipped, last pre-frame event per (frame, port) wins, frames
must be contiguous, >= 1,000 values, not constant, analog (>= 64 distinct codes), top-value share <= 0.60,
no duplicate streams) and checks sample bytes, index rows, stored-int8
min/max, manifest totals and the acceptance floors.
"""
import argparse
import collections
import hashlib
import json
import os
import re
import struct
import tomllib

DATASET_ID = "hf_slippi_melee_gcc_raw_stick_x_i8"
SERIES_ID = "gcc_raw_stick_x_i8"
MAGIC = bytes.fromhex("7b55037261775b2455236c")
MIN_VALUES = 1000
MAX_TOP_SHARE = 0.60
MIN_DISTINCT = 64
NAME_RE = re.compile(r"^samples/%s/%s/g\d{4}_[0-9a-f]{12}_p[1-4]\.i8$" % (DATASET_ID, SERIES_ID))
INDEX_KEYS = {"dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
              "element_size_bytes", "sample_size_bytes", "value_count", "replay_key", "port",
              "first_frame", "last_frame", "slippi_version", "min", "max", "top_value_share", "sha256"}


def fail(msg):
    raise SystemExit(f"VERIFY FAILED: {msg}")


def derive(buf: bytes):
    """Return (version_str, {port: (first_frame, last_frame, bytes)}) or raise ValueError."""
    mv = memoryview(buf)
    if bytes(mv[:11]) != MAGIC:
        raise ValueError("bad_header")
    (length,) = struct.unpack_from(">I", buf, 11)
    stop = 15 + length if length else len(buf)
    if stop > len(buf) or buf[15] != 0x35:
        raise ValueError("bad_raw")
    tsize = buf[16]
    table = {buf[17 + 3 * k]: int.from_bytes(buf[18 + 3 * k:20 + 3 * k], "big") for k in range((tsize - 1) // 3)}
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
        elif c == 0x37:
            if version is None:
                raise ValueError("pre_frame_before_game_start")
            if ln < 0x3B:
                raise ValueError("pre_frame_without_raw_x")
            frame, port, follower = struct.unpack_from(">iBB", buf, i + 1)
            if follower == 0:
                streams[port][frame] = buf[i + 1 + 0x3A]
        i += 1 + ln
    if version is None:
        raise ValueError("no_game_start")
    kept = {}
    for port, frames in streams.items():
        if kinds[port] != 0:
            continue
        lo, hi = min(frames), max(frames)
        if hi - lo + 1 != len(frames):
            continue
        payload = bytes(frames[f] for f in range(lo, hi + 1))
        if len(payload) < MIN_VALUES:
            continue
        hist = collections.Counter(payload)
        top = max(hist.values())
        if len(hist) < MIN_DISTINCT or top / len(payload) > MAX_TOP_SHARE:
            continue
        kept[port] = (lo, hi, payload)
    return version, kept


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--sources", required=True)
    ap.add_argument("--manifest", required=True)
    args = ap.parse_args()
    d = args.data_dir
    with open(args.sources, encoding="utf-8") as fh:
        hdr = fh.readline().rstrip("\n").split("\t")
        sources = [dict(zip(hdr, line.rstrip("\n").split("\t"))) for line in fh]
    if len(sources) != 1200 or len({s["sha256"] for s in sources}) != 1200:
        fail("sources.tsv must list 1,200 distinct replays")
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
            lo, hi, payload = kept[port]
            h = hashlib.sha256(payload).hexdigest()
            if h in seen:
                continue
            seen.add(h)
            rel = f"samples/{DATASET_ID}/{SERIES_ID}/{s['replay_key']}_p{port + 1}.i8"
            expected[rel] = (s["replay_key"], port + 1, lo, hi, version, payload, h)

    index_path = os.path.join(d, "index", DATASET_ID, "samples.jsonl")
    with open(index_path, encoding="utf-8") as fh:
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
    for rel, (key, port, lo, hi, version, payload, h) in sorted(expected.items()):
        r = by_path[rel]
        if set(r) != INDEX_KEYS or not NAME_RE.match(rel):
            fail(f"unexpected index schema or sample name: {rel}")
        with open(os.path.join(d, rel), "rb") as fh:
            data = fh.read()
        if data != payload:
            fail(f"sample bytes differ: {rel}")
        signed = struct.unpack(f"{len(data)}b", data)
        top = max(collections.Counter(data).values()) / len(data)
        want = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "int", "bit_width": 8,
                "endianness": "little", "element_size_bytes": 1, "sample_size_bytes": len(data),
                "value_count": len(data), "replay_key": key, "port": port, "first_frame": lo,
                "last_frame": hi, "slippi_version": version, "min": min(signed), "max": max(signed),
                "top_value_share": round(top, 6), "sha256": h}
        for k, v in want.items():
            if r[k] != v:
                fail(f"index field {k} mismatch for {rel}: {r[k]!r} != {v!r}")
        if len(set(data)) < 16 or max(signed) - min(signed) < 40:
            fail(f"degenerate stick stream: {rel}")
        total += len(data)
        counts.append(len(data))
    counts.sort()
    median = counts[len(counts) // 2]
    if total < 10_000 or median < MIN_VALUES:
        fail("acceptance floor not met")
    with open(args.manifest, "rb") as fh:
        man = tomllib.load(fh)
    series = [s for s in man["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or series[0]["sample_count"] != len(counts) or series[0]["total_size_bytes"] != total:
        fail(f"manifest totals mismatch: realized samples={len(counts)} bytes={total}")
    games = len({v[0] for v in expected.values()})
    print(json.dumps({"verified_samples": len(counts), "games_with_samples": games, "total_values": total,
                      "median_values": median, "min_values": counts[0], "max_values": counts[-1]}, indent=1))
    print("VERIFY OK")


if __name__ == "__main__":
    main()
