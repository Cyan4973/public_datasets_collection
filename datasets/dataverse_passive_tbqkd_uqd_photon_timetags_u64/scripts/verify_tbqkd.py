#!/usr/bin/env python3
"""Independent verification for dataverse_passive_tbqkd_uqd_photon_timetags_u64.

Separate code path from scripts/tbqkd.py: the 9-byte records are split into
byte lanes with extended slicing (no struct), the emitted samples are compared
byte for byte, statistics are recomputed from the stored words alone, and the
index, inventory and manifest totals are cross-checked.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import tomllib
from array import array
from pathlib import Path

DATASET_ID = "dataverse_passive_tbqkd_uqd_photon_timetags_u64"
STATION_CHANNELS = {"bob": frozenset({11, 12, 13}), "alice": frozenset({1, 2, 3, 4, 5, 6, 7, 8, 9, 11})}
TAG_SERIES = {"bob": "bob_timetag_u64", "alice": "alice_timetag_u64"}
CHANNEL_SERIES = "channel_u8"
WINDOW = 65529
BACKSTEP_LIMIT = 10_000


def die(msg: str) -> None:
    sys.exit(f"VERIFY FAILED: {msg}")


def read_sources(path: Path) -> list[dict]:
    lines = path.read_text(encoding="utf-8").splitlines()
    header = lines[0].split("\t")
    out = []
    for line in lines[1:]:
        if line.strip():
            out.append(dict(zip(header, line.split("\t"))))
    return out


def local_file(downloads: Path, src: dict) -> Path:
    fetch, size = int(src["fetch_bytes"]), int(src["file_bytes"])
    if fetch < size:
        return downloads / src["station"] / f"{src['datafile_id']}_prefix_0-{fetch - 1}.dat"
    return downloads / src["station"] / f"{src['datafile_id']}_{src['filename']}"


def lanes(buf: bytes) -> tuple[bytes, bytes]:
    n = len(buf) // 9
    words = bytearray(8 * n)
    for k in range(8):
        words[k::8] = buf[k + 1::9]
    return bytes(words), bytes(buf[0::9])


def word_stats(raw: bytes) -> dict:
    vals = array("Q")
    vals.frombytes(raw)
    if sys.byteorder != "little":
        vals.byteswap()
    inc = eq = back = 0
    max_back = 0
    it = iter(vals)
    prev = next(it)
    for v in it:
        if v > prev:
            inc += 1
        elif v == prev:
            eq += 1
        else:
            back += 1
            max_back = max(max_back, prev - v)
        prev = v
    return {"n": len(vals), "min": min(vals), "max": max(vals), "first": vals[0], "last": vals[-1],
            "inc": inc, "eq": eq, "back": back, "max_back": max_back}


def epoch_counts(raw: bytes, chans: bytes) -> tuple[int, int]:
    """Non-GPS tags whose upper 32-bit word is 10 / 13, read from byte lanes (bytes 4-7 of each word)."""
    n = len(chans)
    upper = array("I")
    hi = bytearray(4 * n)
    for k in range(4):
        hi[k::4] = raw[4 + k::8]
    upper.frombytes(bytes(hi))
    if sys.byteorder != "little":
        upper.byteswap()
    e10 = e13 = 0
    for u, c in zip(upper, chans):
        if c != 11:
            if u == 10:
                e10 += 1
            elif u == 13:
                e13 += 1
    return e10, e13


def main() -> None:
    ap = argparse.ArgumentParser()
    for name in ("--sources", "--downloads", "--samples-dir", "--index", "--data-root", "--manifest"):
        ap.add_argument(name, required=True)
    a = ap.parse_args()
    data_root = Path(a.data_root).resolve()
    downloads = Path(a.downloads)
    samples_dir = Path(a.samples_dir).resolve()
    sources = read_sources(Path(a.sources))
    if len(sources) != 14 or sorted(s["station"] for s in sources).count("bob") != 7:
        die("sources.tsv must pin 7 Bob files and 7 Alice prefixes")

    rows = [json.loads(l) for l in Path(a.index).read_text(encoding="utf-8").splitlines() if l.strip()]
    by_key = {}
    for r in rows:
        if r.get("dataset_id") != DATASET_ID:
            die(f"index row with dataset_id {r.get('dataset_id')}")
        key = (r["series_id"], r["source_sample_id"])
        if key in by_key:
            die(f"duplicate index row {key}")
        by_key[key] = r
    if len(rows) != 28:
        die(f"expected 28 index rows, got {len(rows)}")

    digests = set()
    expected_files = set()
    for src in sources:
        sid, station = src["sample_id"], src["station"]
        fetch, size = int(src["fetch_bytes"]), int(src["file_bytes"])
        path = local_file(downloads, src)
        buf = path.read_bytes()
        if len(buf) != fetch or fetch % 9:
            die(f"{sid}: local size {len(buf)} vs pinned {fetch}")
        is_prefix = fetch < size
        if station == "bob" and is_prefix:
            die(f"{sid}: Bob sample must be a whole file")
        if is_prefix:
            if hashlib.sha256(buf[:WINDOW]).hexdigest() != src["head_sha256"] or hashlib.sha256(buf[-WINDOW:]).hexdigest() != src["ptail_sha256"]:
                die(f"{sid}: pinned window hash mismatch")
        elif hashlib.md5(buf).hexdigest() != src["md5"]:
            die(f"{sid}: md5 mismatch")
        words, chans = lanes(buf)
        del buf
        present = set(chans)
        if not present <= STATION_CHANNELS[station] or 11 not in present or len(present - {11}) < (2 if station == "bob" else 4):
            die(f"{sid}: channel set {sorted(present)} invalid for {station}")

        tseries = TAG_SERIES[station]
        tag_row = by_key.get((tseries, sid)) or die(f"{sid}: missing {tseries} index row")
        ch_row = by_key.get((CHANNEL_SERIES, sid)) or die(f"{sid}: missing channel index row")
        tag_file = samples_dir / tseries / f"{sid}.bin"
        ch_file = samples_dir / CHANNEL_SERIES / f"{sid}.bin"
        expected_files |= {tag_file, ch_file}
        stored = tag_file.read_bytes()
        if stored != words:
            die(f"{sid}: stored tag sample differs from re-derived lanes")
        if ch_file.read_bytes() != chans:
            die(f"{sid}: stored channel sample differs from re-derived lanes")
        st = word_stats(stored)
        e10, e13 = epoch_counts(stored, chans)
        n = st["n"]
        if n != fetch // 9 or n < 100_000:
            die(f"{sid}: value count {n}")
        if st["first"] != 0:
            die(f"{sid}: first tag is {st['first']}, expected 0")
        if st["max"] == st["min"] or st["inc"] < 1_000:
            die(f"{sid}: degenerate tag stream")
        if st["back"] > BACKSTEP_LIMIT:
            die(f"{sid}: {st['back']} backward steps")
        if st["max"] < 1 << 32:
            die(f"{sid}: tags never leave the 32-bit range (max {st['max']})")
        h = hashlib.sha256(stored).hexdigest()
        if h in digests:
            die(f"{sid}: duplicate sample")
        digests.add(h)
        want_tag = {
            "sample_path": str(tag_file.relative_to(data_root)), "numeric_kind": "uint", "bit_width": 64,
            "endianness": "little", "element_size_bytes": 8, "sample_size_bytes": 8 * n, "value_count": n,
            "role": "primary", "station": station, "datafile_id": int(src["datafile_id"]),
            "source_filename": src["filename"], "source_file_bytes": size, "fetched_bytes": fetch,
            "is_bounded_prefix": is_prefix, "byte_range": f"0-{fetch - 1}", "record_count": n,
            "min": st["min"], "max": st["max"], "first": st["first"], "last": st["last"],
            "max_tag_bits": st["max"].bit_length(), "increasing_steps": st["inc"], "equal_steps": st["eq"],
            "backsteps": st["back"], "max_backstep_ticks": st["max_back"], "gps_tags": chans.count(11), "sha256": h,
        }
        for k, v in want_tag.items():
            if tag_row.get(k) != v:
                die(f"{sid}: index {tseries}.{k} = {tag_row.get(k)!r}, re-derived {v!r}")
        # descriptive (non-fatal as a property) source-defect stats; the index must still match
        for k, v in (("detector_tags_epoch10", e10), ("detector_tags_epoch13", e13)):
            if tag_row.get(k) != v:
                die(f"{sid}: index {tseries}.{k} = {tag_row.get(k)!r}, re-derived {v!r}")
        counts = {str(c): chans.count(c) for c in sorted(present)}
        want_ch = {
            "sample_path": str(ch_file.relative_to(data_root)), "numeric_kind": "uint", "bit_width": 8,
            "element_size_bytes": 1, "sample_size_bytes": n, "value_count": n, "role": "auxiliary",
            "min": min(present), "max": max(present), "channel_counts": counts,
            "sha256": hashlib.sha256(chans).hexdigest(),
        }
        for k, v in want_ch.items():
            if ch_row.get(k) != v:
                die(f"{sid}: index channel_u8.{k} = {ch_row.get(k)!r}, re-derived {v!r}")
        print(f"ok {sid}: {n} tags, max {st['max']} ({st['max'].bit_length()} bits), backsteps {st['back']}, equal {st['eq']}, detector epoch10/13 {e10}/{e13}")

    on_disk = {p.resolve() for p in samples_dir.rglob("*") if p.is_file()}
    if on_disk != expected_files:
        die(f"sample inventory mismatch: extra {sorted(map(str, on_disk - expected_files))[:5]} missing {sorted(map(str, expected_files - on_disk))[:5]}")

    manifest = tomllib.loads(Path(a.manifest).read_text(encoding="utf-8"))
    primary_values = 0
    primary_counts = []
    for s in manifest["series"]:
        mine = [r for r in rows if r["series_id"] == s["id"]]
        if s["sample_count"] != len(mine) or s["total_size_bytes"] != sum(r["sample_size_bytes"] for r in mine):
            die(f"manifest totals for {s['id']}: {s['sample_count']}/{s['total_size_bytes']} vs realized {len(mine)}/{sum(r['sample_size_bytes'] for r in mine)}")
        if s["role"] == "primary":
            primary_values += sum(r["value_count"] for r in mine)
            primary_counts += [r["value_count"] for r in mine]
    primary_counts.sort()
    median = primary_counts[len(primary_counts) // 2]
    primary_bytes = 8 * primary_values
    if primary_values < 10_000 or median < 1_000 or primary_bytes > 1_000_000_000:
        die(f"floors/cap: values {primary_values}, median {median}, bytes {primary_bytes}")
    print(f"verify ok: {len(primary_counts)} primary samples, {primary_values} values, {primary_bytes} bytes, median {median}")


if __name__ == "__main__":
    main()
