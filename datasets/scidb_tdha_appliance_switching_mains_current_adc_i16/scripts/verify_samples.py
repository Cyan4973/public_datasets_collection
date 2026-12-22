#!/usr/bin/env python3
"""Independent re-derivation and checks for the TDHA mains-current samples.

Does not import the build decoder: it re-parses each local header with its
own struct code, inflates the fixed DEFLATE slice in 1 MiB chunks, reads the
complete rows with csv.reader, converts every Channel-2 token with int(),
checks the int16 range, packs with struct '<h', and byte-compares the result
with the emitted sample.  It then checks the index, the degeneracy rules,
and the manifest totals.
"""
from __future__ import annotations

import argparse
import collections
import csv
import hashlib
import io
import json
import os
import struct
import sys
import tomllib
import zlib

DATASET_ID = "scidb_tdha_appliance_switching_mains_current_adc_i16"
SERIES_ID = "tdha_mains_current_adc_i16"
PREFIX_BYTES = 8 * 1024 * 1024
HEADER_SLACK = 1024
EXPECTED_SAMPLES = 89
HEADER = ["id", "DeviceTime", "HomeID", "RecvTime", "InternalIndex", "Channel", "Rate", "Value"]
MIN_DISTINCT = 8
MAX_TOP_FRACTION = 0.8
MIN_CYCLES = 1000
REQUIRED_INDEX = {
    "dataset_id": DATASET_ID,
    "series_id": SERIES_ID,
    "numeric_kind": "int",
    "bit_width": 16,
    "endianness": "little",
    "element_size_bytes": 2,
}


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {msg}")


def read_members(path: str) -> list[dict]:
    with open(path, newline="") as fh:
        return [r for r in csv.DictReader(fh, delimiter="\t") if r["kind"] == "data"]


def rederive(payload: bytes, member: str) -> tuple[bytes, int]:
    if payload[:4] != b"PK\x03\x04":
        fail(f"{member}: no local header")
    method = struct.unpack("<H", payload[8:10])[0]
    name_len, extra_len = struct.unpack("<HH", payload[26:30])
    if method != 8 or payload[30 : 30 + name_len].decode("utf-8") != member:
        fail(f"{member}: local header method/name mismatch")
    if len(payload) != 30 + name_len + HEADER_SLACK + PREFIX_BYTES:
        fail(f"{member}: prefix file length {len(payload)}")
    start = 30 + name_len + extra_len
    deflate = payload[start : start + PREFIX_BYTES]
    if len(deflate) != PREFIX_BYTES:
        fail(f"{member}: short DEFLATE slice")
    inflater = zlib.decompressobj(-15)
    parts = []
    for pos in range(0, PREFIX_BYTES, 1 << 20):
        parts.append(inflater.decompress(deflate[pos : pos + (1 << 20)]))
    if inflater.eof:
        fail(f"{member}: DEFLATE ended inside slice")
    text = b"".join(parts)
    cut = text.rfind(b"\n")
    body = text[: cut + 1].decode("ascii")  # rows after the last newline are partial
    reader = csv.reader(io.StringIO(body, newline=""))
    if next(reader) != HEADER:
        fail(f"{member}: header")
    out = []
    cycles = 0
    for n, row in enumerate(reader):
        if len(row) != 8 or int(row[0]) != n or row[6] != "1024":
            fail(f"{member}: row {n} malformed")
        toks = row[7].split("|")
        if len(toks) != 1024:
            fail(f"{member}: row {n} has {len(toks)} values")
        ints = [int(t) for t in toks]
        if min(ints) < -32768 or max(ints) > 32767:
            fail(f"{member}: row {n} outside int16")
        if row[5] == "2":
            out.extend(ints)
            cycles += 1
        elif row[5] != "1":
            fail(f"{member}: row {n} channel {row[5]!r}")
    if cycles < MIN_CYCLES:
        fail(f"{member}: only {cycles} current cycles")
    return struct.pack(f"<{len(out)}h", *out), cycles


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--data-root", required=True)
    p.add_argument("--recipe-dir", required=True)
    args = p.parse_args()
    dl = os.path.join(args.data_root, "downloads", DATASET_ID)
    sample_dir = os.path.join(args.data_root, "samples", DATASET_ID, SERIES_ID)
    index_path = os.path.join(args.data_root, "index", DATASET_ID, "samples.jsonl")
    members = sorted(read_members(os.path.join(args.recipe_dir, "members.tsv")),
                     key=lambda m: (m["archive"], m["member"]))
    if len(members) != EXPECTED_SAMPLES:
        fail(f"members.tsv lists {len(members)} data members")
    rows = [json.loads(line) for line in open(index_path)]
    if len(rows) != EXPECTED_SAMPLES:
        fail(f"index has {len(rows)} rows")
    expected_names = set()
    total_bytes = 0
    hashes = set()
    for m, row in zip(members, rows):
        arch_stem = m["archive"][:-4]
        stem = m["member"].rsplit("/", 1)[-1][:-4]
        name = f"{arch_stem}__{stem}.bin"
        expected_names.add(name)
        for key, value in REQUIRED_INDEX.items():
            if row.get(key) != value:
                fail(f"{name}: index {key}={row.get(key)!r}")
        if row["sample_path"] != f"samples/{DATASET_ID}/{SERIES_ID}/{name}" or row["member"] != m["member"]:
            fail(f"{name}: index path/member mismatch")
        payload = open(os.path.join(dl, "prefix", arch_stem, stem + ".prefix"), "rb").read()
        expected, cycles = rederive(payload, m["member"])
        actual = open(os.path.join(args.data_root, row["sample_path"]), "rb").read()
        if actual != expected:
            fail(f"{name}: sample bytes differ from independent re-derivation")
        if cycles != row["current_cycles"]:
            fail(f"{name}: cycles {cycles} != index {row['current_cycles']}")
        count = len(actual) // 2
        if row["sample_size_bytes"] != len(actual) or row["value_count"] != count or count != cycles * 1024:
            fail(f"{name}: size fields")
        digest = hashlib.sha256(actual).hexdigest()
        if digest != row["sha256"] or digest in hashes:
            fail(f"{name}: sha256 mismatch or duplicate sample")
        hashes.add(digest)
        values = struct.unpack(f"<{count}h", actual)
        counter = collections.Counter(values)
        lo, hi = min(values), max(values)
        top = counter.most_common(1)[0][1] / count
        if lo == hi or len(counter) < MIN_DISTINCT or top >= MAX_TOP_FRACTION:
            fail(f"{name}: degenerate (range {lo}..{hi}, {len(counter)} distinct, top {top:.1%})")
        if (lo, hi, len(counter)) != (row["min"], row["max"], row["distinct_values"]):
            fail(f"{name}: index min/max/distinct mismatch")
        total_bytes += len(actual)
        print(f"ok {name}: {count} values, {lo}..{hi}, {len(counter)} distinct", flush=True)
    on_disk = set(os.listdir(sample_dir))
    if on_disk != expected_names:
        fail(f"sample directory mismatch: extra {sorted(on_disk - expected_names)[:5]} "
             f"missing {sorted(expected_names - on_disk)[:5]}")
    manifest = tomllib.load(open(os.path.join(args.recipe_dir, "manifest.toml"), "rb"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        fail("manifest series entry missing")
    if series[0]["sample_count"] != len(rows) or series[0]["total_size_bytes"] != total_bytes:
        fail(f"manifest totals {series[0]['sample_count']}/{series[0]['total_size_bytes']} "
             f"!= realized {len(rows)}/{total_bytes}")
    if total_bytes > 1_000_000_000:
        fail("primary output exceeds 1 GB")
    print(f"VERIFY OK: {len(rows)} samples, {total_bytes} bytes")


if __name__ == "__main__":
    sys.exit(main())
