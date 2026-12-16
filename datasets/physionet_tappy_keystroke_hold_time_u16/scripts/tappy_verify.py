#!/usr/bin/env python3
"""Independently verify the Tappy keystroke hold-time uint16 output.

Does not import the build helpers or zipfile. It re-hashes the pinned ZIP,
walks the ZIP end-of-central-directory / central directory / local headers
with struct, inflates each member with raw zlib and checks its CRC-32 and
size, and re-parses every line with its own split-based field parser
(bytes.split on TAB, per-field length / alphabet checks, no regex). It
applies the same missing-value policy as build (malformed line, UserKey not
equal to the file key, date outside the file's YYMM or invalid, invalid
time, direction's second letter != hand, hold == 0 or > 65535 tenths of a
ms -> line dropped; members with < 1000 valid holds -> no sample), decodes
every sample with struct '<H', requires it to equal the re-derived holds
exactly and in order, re-computes the index fields, applies the same
non-degeneracy rules, rejects duplicate or stray samples, and checks the
manifest's sample_count and total_size_bytes.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import statistics
import struct
import tomllib
import zlib
from collections import Counter
from pathlib import Path

DATASET_ID = "physionet_tappy_keystroke_hold_time_u16"
SERIES_ID = "keystroke_hold_time_0p1ms_u16"
NATURAL_RECORD_KIND = "per_user_monthly_tappy_keystroke_log_file"
ZIP_NAME = "Archived-Data.zip"
ZIP_SIZE = 89_176_393
ZIP_SHA256 = "d5fb550625211deed5a712705316bb4c79593d752f8403d9dc25e58c8230e580"
FILE_MEMBERS = 622
UNCOMPRESSED_TOTAL = 549_701_714
MIN_KEEP = 1000
MIN_DISTINCT = 16
MIN_CHANGE_FRACTION = 0.30
MAX_MODE_FRACTION = 0.80
KEY_ALPHABET = frozenset(b"0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ")
DIGITS = frozenset(b"0123456789")
HANDS = frozenset(b"LRS")
PREFIX = "Tappy Data/"


def fail(message: str) -> None:
    raise SystemExit(f"verify failed: {message}")


def all_in(chunk: bytes, alphabet: frozenset) -> bool:
    return all(c in alphabet for c in chunk)


def is_dddd_d(field: bytes) -> bool:
    return len(field) == 6 and field[4:5] == b"." and all_in(field[:4] + field[5:], DIGITS)


def month_days(year2: int, month: int) -> int:
    if month in (1, 3, 5, 7, 8, 10, 12):
        return 31
    if month in (4, 6, 9, 11):
        return 30
    y = 2000 + year2
    return 29 if (y % 4 == 0 and (y % 100 != 0 or y % 400 == 0)) else 28


def zip_entries(blob: bytes) -> list[tuple[str, int, int, int, int, int]]:
    """Return (name, method, crc, csize, usize, data_offset) for file members."""
    eocd = blob.rfind(b"PK\x05\x06")
    if eocd < 0:
        fail("no end-of-central-directory record")
    _sig, _d, _cd, _n1, entries, cd_size, cd_off, _cl = struct.unpack_from("<IHHHHIIH", blob, eocd)
    out = []
    pos = cd_off
    for _ in range(entries):
        (sig, _vm, _vn, flags, method, _t, _dt, crc, csize, usize, nlen, xlen, clen,
         _dn, _ia, _ea, lho) = struct.unpack_from("<IHHHHHHIIIHHHHHII", blob, pos)
        if sig != 0x02014B50:
            fail("bad central directory signature")
        name = blob[pos + 46:pos + 46 + nlen].decode("cp437")
        pos += 46 + nlen + xlen + clen
        if name.endswith("/"):
            continue
        if flags & 0x1:
            fail(f"{name}: encrypted member")
        if method not in (0, 8):
            fail(f"{name}: unsupported compression method {method}")
        lsig, _lv, _lf, _lm, _lt, _ld, _lc, _lcs, _lus, lnlen, lxlen = struct.unpack_from("<IHHHHHIIIHH", blob, lho)
        if lsig != 0x04034B50:
            fail(f"{name}: bad local header signature")
        out.append((name, method, crc, csize, usize, lho + 30 + lnlen + lxlen))
    if pos != cd_off + cd_size:
        fail("central directory size mismatch")
    return out


def inflate(blob: bytes, entry: tuple[str, int, int, int, int, int]) -> bytes:
    name, method, crc, csize, usize, start = entry
    body = blob[start:start + csize]
    data = zlib.decompress(body, -15) if method == 8 else body
    if len(data) != usize or (zlib.crc32(data) & 0xFFFFFFFF) != crc:
        fail(f"{name}: size or CRC-32 mismatch")
    return data


def holds_of(data: bytes, key: bytes, yy: int, mm: int) -> tuple[list[int], int]:
    holds: list[int] = []
    dropped = 0
    for raw in data.split(b"\n"):
        line = raw[:-1] if raw[-1:] == b"\r" else raw
        if line == b"":
            continue
        f = line.split(b"\t")
        if len(f) == 9 and f[8] == b"":
            f = f[:8]
        ok = (
            len(f) == 8
            and len(f[0]) == 10 and all_in(f[0], KEY_ALPHABET)
            and len(f[1]) == 6 and all_in(f[1], DIGITS)
            and len(f[2]) == 12 and f[2][2:3] == b":" and f[2][5:6] == b":" and f[2][8:9] == b"."
            and all_in(f[2][0:2] + f[2][3:5] + f[2][6:8] + f[2][9:12], DIGITS)
            and len(f[3]) == 1 and f[3][0] in HANDS
            and is_dddd_d(f[4])
            and len(f[5]) == 2 and all_in(f[5], HANDS)
            and is_dddd_d(f[6]) and is_dddd_d(f[7])
        )
        if ok:
            day = int(f[1][4:6])
            ok = (
                f[0] == key
                and int(f[1][0:2]) == yy and int(f[1][2:4]) == mm
                and 1 <= day <= month_days(yy, mm)
                and int(f[2][0:2]) < 24 and int(f[2][3:5]) < 60 and int(f[2][6:8]) < 60
                and f[5][1:2] == f[3]
            )
        if ok:
            value = int(f[4][:4]) * 10 + int(f[4][5:6])
            ok = 0 < value <= 0xFFFF
        if ok:
            holds.append(value)
        else:
            dropped += 1
    return holds, dropped


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, required=True)
    args = parser.parse_args()
    root: Path = args.data_root.resolve()
    zip_path = root / "downloads" / DATASET_ID / ZIP_NAME
    series_dir = root / "samples" / DATASET_ID / SERIES_ID
    index_path = root / "index" / DATASET_ID / "samples.jsonl"

    blob = zip_path.read_bytes()
    if len(blob) != ZIP_SIZE or hashlib.sha256(blob).hexdigest() != ZIP_SHA256:
        fail("Archived-Data.zip size/sha256 differs from the pin")
    entries = sorted(zip_entries(blob))
    if len(entries) != FILE_MEMBERS:
        fail(f"{len(entries)} file members != {FILE_MEMBERS}")
    if sum(e[4] for e in entries) != UNCOMPRESSED_TOTAL:
        fail("uncompressed total differs from the pin")

    rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    by_path = {}
    for row in rows:
        if row.get("dataset_id") != DATASET_ID or row.get("series_id") != SERIES_ID:
            fail(f"bad dataset/series id in index row {row.get('sample_path')}")
        if row["sample_path"] in by_path:
            fail(f"duplicate index row {row['sample_path']}")
        by_path[row["sample_path"]] = row

    expected_paths = set()
    digests = set()
    total_values = 0
    total_bytes = 0
    skipped_coarse = 0
    for entry in entries:
        name = entry[0]
        data = inflate(blob, entry)
        if not name.startswith(PREFIX) or not name.endswith(".txt"):
            fail(f"unexpected member {name!r}")
        stem = name[len(PREFIX):-4]
        if len(stem) != 15 or stem[10] != "_" or not stem[11:].isdecimal():
            fail(f"unexpected member stem {stem!r}")
        key = stem[:10].encode("ascii")
        if not all_in(key, KEY_ALPHABET):
            fail(f"unexpected user key in {stem!r}")
        holds, dropped = holds_of(data, key, int(stem[11:13]), int(stem[13:15]))
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{stem}.bin"
        if len(holds) < MIN_KEEP:
            if rel in by_path or (root / rel).exists():
                fail(f"{stem}: has a sample but only {len(holds)} valid holds")
            continue
        counts = Counter(holds)
        if len(counts) < MIN_DISTINCT:
            # Coarse-timer member: skipped by policy (same rule as build).
            if rel in by_path or (root / rel).exists():
                fail(f"{stem}: has a sample but only {len(counts)} distinct holds")
            skipped_coarse += 1
            continue
        expected_paths.add(rel)
        row = by_path.get(rel)
        if row is None:
            fail(f"{stem}: missing index row")
        payload = (root / rel).read_bytes()
        n = len(holds)
        if len(payload) != 2 * n:
            fail(f"{stem}: sample size {len(payload)} != 2*{n}")
        decoded = list(struct.unpack(f"<{n}H", payload))
        if decoded != holds:
            fail(f"{stem}: sample values differ from the re-derived holds")
        mode_value, mode_count = max(counts.items(), key=lambda kv: (kv[1], -kv[0]))
        changes = sum(1 for a, b in zip(holds, holds[1:]) if a != b)
        if changes < MIN_CHANGE_FRACTION * (n - 1) or mode_count > MAX_MODE_FRACTION * n:
            fail(f"{stem}: degenerate series (distinct={len(counts)} changes={changes} mode={mode_count})")
        digest = hashlib.sha256(payload).hexdigest()
        if digest in digests:
            fail(f"{stem}: duplicate sample")
        digests.add(digest)
        checks = {
            "numeric_kind": "uint", "bit_width": 16, "endianness": "little", "element_size_bytes": 2,
            "sample_size_bytes": 2 * n, "value_count": n, "role": "primary",
            "natural_record_kind": NATURAL_RECORD_KIND, "sample_shape": [n], "sha256": digest,
            "minimum": min(holds), "maximum": max(holds), "median": statistics.median_low(holds),
            "distinct_values": len(counts), "mode_fraction": round(mode_count / n, 6),
            "dropped_lines": dropped, "user_key": stem[:10], "yymm": stem[11:], "source_member": name,
        }
        for k, v in checks.items():
            if row.get(k) != v:
                fail(f"{stem}: index field {k}={row.get(k)!r} expected {v!r}")
        if row.get("mode_value") != mode_value and counts[row.get("mode_value")] != mode_count:
            fail(f"{stem}: index mode_value inconsistent")
        total_values += n
        total_bytes += 2 * n

    if set(by_path) != expected_paths:
        fail(f"index rows without matching member: {sorted(set(by_path) - expected_paths)[:5]}")
    on_disk = {p.relative_to(root).as_posix() for p in series_dir.glob("*")}
    if on_disk != expected_paths:
        fail(f"stray or missing sample files: {sorted(on_disk ^ expected_paths)[:5]}")
    if not expected_paths:
        fail("no samples")

    manifest = tomllib.loads(args.manifest.read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        fail("manifest series entry missing")
    if series[0]["sample_count"] != len(expected_paths) or series[0]["total_size_bytes"] != total_bytes:
        fail(
            f"manifest sample_count/total_size_bytes {series[0]['sample_count']}/{series[0]['total_size_bytes']}"
            f" != realized {len(expected_paths)}/{total_bytes}"
        )
    counts_sorted = sorted(int(by_path[p]["value_count"]) for p in expected_paths)
    median_count = statistics.median_low(counts_sorted)
    if total_values < 10000 or median_count < 1000:
        fail(f"below floor: values={total_values} median={median_count}")
    print(json.dumps({
        "verified_samples": len(expected_paths), "primary_values": total_values,
        "primary_bytes": total_bytes, "median_values_per_sample": median_count,
        "skipped_below_min_distinct": skipped_coarse,
    }))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
