#!/usr/bin/env python3
"""Shared constants and the strict RR text parser for the build side.

verify uses its own parser and does not import this module.
"""
from __future__ import annotations

import hashlib
import math
import re
from collections import Counter
from pathlib import Path

DATASET_ID = "physionet_rr_healthy_holter_intervals_u16"
SERIES_ID = "rr_healthy_holter_interval_ms_u16"
NATURAL_RECORD_KIND = "complete_subject_24h_holter_rr_interval_series"
SHA256SUMS_SHA256 = "569d6d3e4f9b33fbe22400341cfbc84e273dd12b90a294c81da431ef5d0e745e"
EXPECTED_FILES = 147
EXPECTED_SOURCE_BYTES = 92_185_383
# Realized scope, pinned after the first successful build (None = not yet pinned).
EXPECTED_PRIMARY_VALUES: int | None = 22_494_691
EXPECTED_PRIMARY_BYTES: int | None = 44_989_382

# Holter write-out rate is 128 Hz, so RR intervals sit on a 1000/128 ms lattice
# before being rounded to integer milliseconds. Disclosure only, not a filter.
LATTICE_STEP_MS = 1000.0 / 128.0
LATTICE_TOLERANCE_MS = 1.0

# Non-degeneracy rules (fatal).
MIN_VALUES = 1000
MIN_DISTINCT = 32
MIN_CHANGE_FRACTION = 0.5

SUBJECT_FILE_RE = re.compile(r"^[0-9]+\.txt$")
TOKEN_RE = re.compile(rb"[1-9][0-9]*")
ALLOWED_BYTES = frozenset(b"0123456789\r\n")
# The published 008.txt (sha256 45cc9e15...cc6a3, pinned via SHA256SUMS.txt)
# ends with a final line containing only "@" after its last RR value. That
# single sentinel line is dropped; nothing else is ever skipped.
TRAILING_SENTINELS = {"008.txt": b"@"}
# The release publishes 404.txt as a byte-identical copy of 403.txt (both are
# listed in SHA256SUMS.txt with sha256 ac2c7974...3f400). The copy is not a
# distinct subject series and is skipped; it must keep sharing its source
# sha256 with its original, and any other duplicate sample stays fatal.
SOURCE_DUPLICATES = {"404.txt": "403.txt"}


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def read_sums(path: Path) -> dict[str, str]:
    sums: dict[str, str] = {}
    for line in path.read_text(encoding="ascii").splitlines():
        if not line.strip():
            continue
        parts = line.split()
        if len(parts) != 2 or not re.fullmatch(r"[0-9a-f]{64}", parts[0]):
            raise SystemExit(f"malformed SHA256SUMS.txt line: {line!r}")
        sums[parts[1]] = parts[0]
    return sums


def subject_files(sums: dict[str, str]) -> list[str]:
    """Subject file names sorted by numeric subject ID."""
    names = [name for name in sums if SUBJECT_FILE_RE.match(name)]
    ids = [int(name[:-4]) for name in names]
    if len(set(ids)) != len(ids):
        raise SystemExit("duplicate numeric subject IDs in SHA256SUMS.txt")
    return sorted(names, key=lambda name: int(name[:-4]))


def parse_rr_text(data: bytes, label: str) -> list[int]:
    """Strictly parse one subject file: ASCII digits, one integer per line.

    Only digits, CR and LF may occur. Every whitespace-separated token must be
    a positive decimal integer without sign or leading zero, and <= 65535.
    Blank lines are tolerated (some files end with an empty CRLF line).
    Anything else is fatal; nothing is clipped or skipped.
    """
    tokens = data.split()
    sentinel = TRAILING_SENTINELS.get(label)
    if sentinel is not None:
        # Published quirk of one sha256-pinned file: its last line is a lone
        # sentinel character, not an RR value. Drop exactly that final token;
        # a sentinel anywhere else (or a missing one) is still fatal.
        if not tokens or tokens[-1] != sentinel:
            raise SystemExit(f"{label}: expected trailing sentinel {sentinel!r} not found")
        cut = data.rstrip(b"\r\n")
        if not cut.endswith(b"\n" + sentinel):
            raise SystemExit(f"{label}: sentinel {sentinel!r} is not on its own final line")
        data = cut[: -len(sentinel)]
        tokens = tokens[:-1]
    bad = set(data) - ALLOWED_BYTES
    if bad:
        raise SystemExit(f"{label}: unexpected bytes {sorted(bad)[:10]}")
    values: list[int] = []
    for token in tokens:
        if not TOKEN_RE.fullmatch(token):
            raise SystemExit(f"{label}: non-integer or non-positive token {token[:20]!r}")
        value = int(token)
        if value > 65535:
            raise SystemExit(f"{label}: value {value} exceeds uint16")
        values.append(value)
    if not values:
        raise SystemExit(f"{label}: no values")
    return values


def entropy_bits(counter: Counter) -> float:
    total = sum(counter.values())
    return -sum(n / total * math.log2(n / total) for n in counter.values())


def lattice_on(value: int) -> bool:
    residual = value - LATTICE_STEP_MS * round(value / LATTICE_STEP_MS)
    return abs(residual) <= LATTICE_TOLERANCE_MS
