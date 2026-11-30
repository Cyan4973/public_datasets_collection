#!/usr/bin/env python3
"""Independently re-derive and check the int8 sub-link timelines.

Re-parses every validated 2014 NOKIA .csv.gz member with a separate code path
(plain str.split, first-wins dict per sub-link, string timestamps), applies the
same documented policy, and checks sample bytes, index rows and manifest totals.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import sys
import tomllib
import zlib
from pathlib import Path

DATASET_ID = "tudelft_4tu_nl_cml_nokia_received_power_i8"
SERIES_ID = "cml_nokia_rsl_minmax_i8"
EXPECTED_HEADER = (
    "LINK_ID,SITE_ID,SITE_LAT_SECS,SITE_LON_SECS,FAR_END_SITE_ID,FAR_END_LAT_SECS,"
    "FAR_END_LON_SECS,FREQ,YYYYMMDDHHMMSS,NAME,PERIOD_DURATION,ERR_SEC,ERR_SEC_SEVERE,"
    "RF_INPUT_LEVEL_MIN,RF_INPUT_LEVEL_MAX"
)
MIN_RECORDS = 1000


def fail(msg: str) -> None:
    print(f"VERIFY FAIL: {msg}", file=sys.stderr)
    raise SystemExit(1)


def is_int(s: str) -> bool:
    t = s[1:] if s.startswith("-") else s
    return t.isdigit() and t.isascii()


def member_date_key(base: str) -> tuple[int, int]:
    stem = base[len("NOKIA_FH_"):-len("-2014.csv.gz")]
    mo, dy = stem.split("-")
    return int(mo), int(dy)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe-dir", required=True)
    ap.add_argument("--data-root", required=True)
    args = ap.parse_args()
    recipe = Path(args.recipe_dir)
    root = Path(args.data_root)
    members_dir = root / "downloads" / DATASET_ID / "RawCMLdata_2014_NOKIA"
    sample_dir = root / "samples" / DATASET_ID / SERIES_ID
    index_path = root / "index" / DATASET_ID / "samples.jsonl"

    pinned = []
    with (recipe / "members_2014.tsv").open(encoding="utf-8") as fh:
        cols = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            if line.strip():
                pinned.append(dict(zip(cols, line.rstrip("\n").split("\t"))))
    if len(pinned) != 333:
        fail(f"pinned member count {len(pinned)}")

    # Source identity: every member must still match the central-directory CRC-32.
    bases = []
    for p in pinned:
        base = p["name"].rsplit("/", 1)[1]
        data = (members_dir / base).read_bytes()
        if len(data) != int(p["uncompressed_size"]) or f"{zlib.crc32(data):08x}" != p["crc32"]:
            fail(f"source member {base} changed")
        bases.append(base)
    bases.sort(key=member_date_key)

    # Re-derive: sub-link -> {timestamp string: (pmin, pmax)} with first occurrence winning.
    links: dict[str, dict[str, tuple[int, int]]] = {}
    dups: dict[str, int] = {}
    total_rows = 0
    for base in bases:
        with gzip.open(members_dir / base, "rb") as fh:
            text = fh.read().decode("utf-8")
        if not text:
            continue
        lines = text.split("\n")
        if lines[0].rstrip("\r") != EXPECTED_HEADER:
            fail(f"{base}: header")
        for line in lines[1:]:
            line = line.rstrip("\r")
            if not line:
                continue
            if '"' in line:
                fail(f"{base}: quoted CSV field not handled by the build policy: {line[:120]}")
            total_rows += 1
            f = line.split(",")
            if len(f) != 15 or f[10] != "15":
                continue
            ts = f[8]
            if len(ts) != 14 or not ts.isdigit() or not ts.endswith("00"):
                continue
            if not (is_int(f[13]) and is_int(f[14])):
                continue
            a, b = int(f[13]), int(f[14])
            if a < -128 or a > 127 or b < -128 or b > 127:
                continue
            key = "\x1f".join((f[0], f[1], f[2], f[3], f[4], f[5], f[6], f[7], f[9]))
            d = links.get(key)
            if d is None:
                d = links[key] = {}
                dups[key] = 0
            if ts in d:
                dups[key] += 1
            else:
                d[ts] = (a, b)

    expected: dict[str, bytes] = {}
    for key, d in links.items():
        n_raw = len(d) + dups[key]
        if dups[key] > 0.01 * n_raw or len(d) < MIN_RECORDS:
            continue
        buf = bytearray()
        for ts in sorted(d):
            a, b = d[ts]
            buf.append(a & 0xFF)
            buf.append(b & 0xFF)
        if len(set(buf)) < 2:
            continue
        expected[key] = bytes(buf)

    rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(rows) != len(expected):
        fail(f"index has {len(rows)} samples, re-derivation gives {len(expected)}")
    on_disk = sorted(p.name for p in sample_dir.iterdir())
    if len(on_disk) != len(rows):
        fail(f"{len(on_disk)} files in sample dir vs {len(rows)} index rows")
    seen = set()
    total_values = 0
    lengths = []
    for r in rows:
        for k, v in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "int"),
                     ("bit_width", 8), ("endianness", "little"), ("element_size_bytes", 1)):
            if r.get(k) != v:
                fail(f"index field {k}={r.get(k)!r} in {r.get('sample_path')}")
        key = "\x1f".join((r["link_id"], r["site_id"], r["site_lat_msec"], r["site_lon_msec"], r["far_end_site_id"],
                           r["far_end_lat_msec"], r["far_end_lon_msec"], r["freq_khz"], r["name"]))
        if key in seen:
            fail(f"duplicate sub-link in index: {r['sample_path']}")
        seen.add(key)
        exp = expected.get(key)
        if exp is None:
            fail(f"index sample not re-derived: {r['sample_path']}")
        data = (root / r["sample_path"]).read_bytes()
        if data != exp:
            fail(f"sample bytes differ from re-derivation: {r['sample_path']}")
        if len(data) != r["sample_size_bytes"] or len(data) != r["value_count"] or len(data) % 2:
            fail(f"size fields wrong: {r['sample_path']}")
        if r["record_count"] * 2 != len(data) or r["record_count"] < MIN_RECORDS:
            fail(f"record_count wrong: {r['sample_path']}")
        if hashlib.sha256(data).hexdigest() != r["sha256"]:
            fail(f"sha256 wrong: {r['sample_path']}")
        signed = [x - 256 if x > 127 else x for x in set(data)]
        if min(signed) != r["min"] or max(signed) != r["max"] or r["min"] == r["max"]:
            fail(f"min/max wrong or constant: {r['sample_path']}")
        total_values += len(data)
        lengths.append(len(data))

    lengths.sort()
    median = lengths[len(lengths) // 2]
    manifest = tomllib.loads((recipe / "manifest.toml").read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        fail("manifest series missing")
    s = series[0]
    if s["sample_count"] != len(rows) or s["total_size_bytes"] != total_values:
        fail(f"manifest totals sample_count={s['sample_count']} total_size_bytes={s['total_size_bytes']} "
             f"vs realized {len(rows)} / {total_values}")
    if total_values < 10_000 or median < 1000:
        fail("below acceptance floor")
    print(json.dumps({"verified_samples": len(rows), "total_values": total_values, "median_values": median,
                      "source_rows": total_rows, "sub_links_seen": len(links)}, indent=1))


if __name__ == "__main__":
    main()
