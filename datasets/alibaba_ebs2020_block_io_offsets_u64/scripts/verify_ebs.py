#!/usr/bin/env python3
"""Independently re-derive and check the Alibaba EBS 2020 offset samples.

Uses a different decode path from build_ebs.py: pass 1 finds the last complete
line (window end), pass 2 re-parses every row with split()/isdigit() checks and
rebuilds each device's offset stream for rows strictly before the window end.
"""
from __future__ import annotations

import argparse
import array
import hashlib
import json
import statistics
import subprocess
import sys
import tomllib
from pathlib import Path

T0_US = 1577808000000000
MINUTE_US = 60_000_000
MAX_REJECT_FRACTION = 1e-4
MIN_TOTAL_VALUES = 10_000
MIN_MEDIAN_VALUES = 1_000
MAX_PRIMARY_BYTES = 1_000_000_000
HEAD_BYTES = 4_194_304
INDEX_KEYS = ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
              "element_size_bytes", "sample_size_bytes", "value_count")


def fail(msg: str) -> None:
    raise SystemExit(f"FATAL: {msg}")


def stream(prefix: Path):
    proc = subprocess.Popen(["zstd", "-dcq", "--", str(prefix)], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    out, err = proc.stdout, proc.stderr
    carry = b""
    while True:
        chunk = out.read(1 << 24)
        if not chunk:
            break
        data = carry + chunk
        pos = data.rfind(b"\n")
        if pos < 0:
            carry = data
            continue
        carry = data[pos + 1:]
        yield data[:pos]
    rc = proc.wait()
    msg = err.read().decode("utf-8", "replace")
    if rc != 0 and "premature end" not in msg.lower():
        fail(f"zstd unexpected error rc={rc}: {msg[:300]}")


def parse(line: bytes):
    f = line.split(b",")
    if len(f) != 5:
        return None
    d, op, off, ln, ts = f
    if not (d.isdigit() and off.isdigit() and ln.isdigit() and ts.isdigit()) or op not in (b"R", b"W"):
        return None
    if len(d) > 3 or len(ts) != 16 or len(off) > 20 or len(ln) > 10:
        return None
    dv, ov, lv = int(d), int(off), int(ln)
    if dv > 999 or ov >= 1 << 64 or lv == 0:
        return None
    return dv, op, ov, int(ts)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--prefix", required=True, type=Path)
    ap.add_argument("--manifest", required=True, type=Path)
    ap.add_argument("--samples-dir", required=True, type=Path)
    ap.add_argument("--index", required=True, type=Path)
    ap.add_argument("--stats", required=True, type=Path)
    ap.add_argument("--data-root", required=True, type=Path)
    ap.add_argument("--dataset-id", required=True)
    ap.add_argument("--series-id", required=True)
    ap.add_argument("--expected-prefix-bytes", required=True, type=int)
    ap.add_argument("--expected-head-sha256", required=True)
    ap.add_argument("--min-device-offsets", type=int, default=1000)
    ap.add_argument("--min-window-minutes", type=int, default=30)
    ap.add_argument("--skip-manifest-check", action="store_true", help="self-test only")
    args = ap.parse_args()

    # Prefix identity.
    if args.prefix.stat().st_size != args.expected_prefix_bytes:
        fail(f"prefix size {args.prefix.stat().st_size} != {args.expected_prefix_bytes}")
    full = hashlib.sha256()
    with args.prefix.open("rb") as fh:
        head = fh.read(HEAD_BYTES)
        full.update(head)
        for block in iter(lambda: fh.read(1 << 22), b""):
            full.update(block)
    if hashlib.sha256(head).hexdigest() != args.expected_head_sha256:
        fail("sha256 of the first 4 MiB of the prefix does not match the pin")
    manifest = tomllib.loads(args.manifest.read_text(encoding="utf-8"))
    pinned_full = next((r.get("sha256", "") for r in manifest.get("resources", []) if r.get("id") == "trace_prefix"), "")
    if pinned_full and pinned_full != full.hexdigest():
        fail("full-prefix sha256 does not match manifest resources.trace_prefix.sha256")
    stats = json.loads(args.stats.read_text(encoding="utf-8"))

    # Pass 1: last complete line -> window end.
    last_line = b""
    for body in stream(args.prefix):
        last_line = body[body.rfind(b"\n") + 1:]
    rec = parse(last_line)
    if rec is None:
        fail(f"last complete line does not parse: {last_line[:100]!r}")
    window_minutes = (rec[3] - T0_US) // MINUTE_US
    window_end = T0_US + window_minutes * MINUTE_US
    if window_minutes < args.min_window_minutes:
        fail(f"window too short: {window_minutes} min")
    if window_minutes != stats.get("window_minutes") or window_end != stats.get("window_end_us"):
        fail("window disagrees with build stats")

    # Pass 2: rebuild per-device streams.
    per_dev: dict[int, array.array] = {}
    reads: dict[int, int] = {}
    total = rejected = 0
    prev_ts = None
    for body in stream(args.prefix):
        for line in body.split(b"\n"):
            total += 1
            rec = parse(line)
            if rec is None:
                rejected += 1
                continue
            dv, op, ov, ts = rec
            if prev_ts is None and not (T0_US <= ts < T0_US + 1_000_000):
                fail(f"first timestamp {ts} not within 1 s of T0")
            if prev_ts is not None and ts < prev_ts:
                fail(f"timestamps not monotone at line {total}")
            prev_ts = ts
            if ts >= window_end:
                continue
            a = per_dev.get(dv)
            if a is None:
                a = per_dev[dv] = array.array("Q")
                reads[dv] = 0
            a.append(ov)
            if op == b"R":
                reads[dv] += 1
    if rejected > total * MAX_REJECT_FRACTION:
        fail(f"too many malformed rows {rejected}/{total}")
    if rejected != stats.get("rejected_rows") or total != stats.get("decoded_complete_lines"):
        fail(f"row accounting disagrees with build stats: total={total} rejected={rejected}")

    expected = {dv: a for dv, a in per_dev.items() if len(a) >= args.min_device_offsets and len(set(a)) > 1}

    rows = [json.loads(x) for x in args.index.read_text(encoding="utf-8").splitlines() if x.strip()]
    if len(rows) != len(expected):
        fail(f"index has {len(rows)} samples, re-derivation expects {len(expected)}")
    seen_paths = set()
    for r in rows:
        missing = [k for k in INDEX_KEYS if k not in r]
        if missing:
            fail(f"index row missing {missing}")
        if (r["dataset_id"], r["series_id"], r["numeric_kind"], r["bit_width"], r["endianness"], r["element_size_bytes"]) != (
                args.dataset_id, args.series_id, "uint", 64, "little", 8):
            fail(f"bad index row metadata {r['sample_path']}")
        dv = int(r["device_id"])
        if dv not in expected:
            fail(f"device {dv} is not expected by re-derivation")
        a = expected[dv]
        ref = array.array("Q", a)
        if sys.byteorder == "big":
            ref.byteswap()
        ref_bytes = ref.tobytes()
        path = args.data_root / r["sample_path"]
        raw = path.read_bytes()
        if raw != ref_bytes:
            fail(f"sample bytes differ from re-derivation for device {dv}")
        if len(raw) != r["sample_size_bytes"] or len(a) != r["value_count"]:
            fail(f"size/count mismatch for device {dv}")
        if r["min"] != min(a) or r["max"] != max(a) or r["read_count"] != reads[dv] or r["write_count"] != len(a) - reads[dv]:
            fail(f"min/max/read/write mismatch for device {dv}")
        if r["sha256"] != hashlib.sha256(raw).hexdigest():
            fail(f"sha256 mismatch for device {dv}")
        if min(a) == max(a):
            fail(f"constant sample device {dv}")
        seen_paths.add(path.resolve())
    on_disk = {p.resolve() for p in (args.samples_dir / args.series_id).glob("*")}
    if on_disk != seen_paths:
        fail(f"sample directory has {len(on_disk - seen_paths)} unindexed files")

    values = [r["value_count"] for r in rows]
    nbytes = sum(r["sample_size_bytes"] for r in rows)
    median = statistics.median(values)
    if sum(values) < MIN_TOTAL_VALUES or median < MIN_MEDIAN_VALUES:
        fail(f"below floor: values={sum(values)} median={median}")
    if nbytes > MAX_PRIMARY_BYTES:
        fail(f"primary bytes {nbytes} exceed cap")
    if nbytes != stats.get("total_primary_bytes"):
        fail("stats/index primary byte mismatch")
    if not args.skip_manifest_check:
        series = next((s for s in manifest.get("series", []) if s.get("id") == args.series_id), None)
        if series is None:
            fail("series missing from manifest")
        if series.get("sample_count") != len(rows) or series.get("total_size_bytes") != nbytes:
            fail(f"manifest sample_count/total_size_bytes ({series.get('sample_count')}/{series.get('total_size_bytes')}) "
                 f"!= realized ({len(rows)}/{nbytes})")
    print(f"verified samples={len(rows)} values={sum(values)} bytes={nbytes} median={median} "
          f"window_minutes={window_minutes} rows={total} rejected={rejected} prefix_sha256={full.hexdigest()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
