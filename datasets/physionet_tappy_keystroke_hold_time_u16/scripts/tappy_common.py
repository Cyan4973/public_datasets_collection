#!/usr/bin/env python3
"""Shared constants and the build-side strict line parser for the Tappy
keystroke hold-time recipe.

verify (tappy_verify.py) deliberately does NOT import the parser defined
here: it re-implements line validation with a split-based field parser and
reads the ZIP with its own central-directory + zlib reader. Only the pinned
constants below are shared.
"""
from __future__ import annotations

import hashlib
import math
import re
from collections import Counter
from pathlib import Path

DATASET_ID = "physionet_tappy_keystroke_hold_time_u16"
SERIES_ID = "keystroke_hold_time_0p1ms_u16"
NATURAL_RECORD_KIND = "per_user_monthly_tappy_keystroke_log_file"

ZIP_NAME = "Archived-Data.zip"
ZIP_SIZE = 89176393
ZIP_SHA256 = "d5fb550625211deed5a712705316bb4c79593d752f8403d9dc25e58c8230e580"
SHA256SUMS_SHA256 = "87b669ca48a0a38238f3fe388d21537dd07562c99e18ec2c67a26f4fbfbaa2df"
SHA256SUMS_SIZE = 167
ZIP_FILE_MEMBERS = 622  # 'Tappy Data/<KEY>_<YYMM>.txt' members (plus one directory entry)
ZIP_UNCOMPRESSED_TOTAL = 549701714

MEMBER_RE = re.compile(r"^Tappy Data/([0-9A-Z]{10})_([0-9]{4})\.txt$")

# A sample is emitted for a member only if it has at least this many valid
# keystrokes (after the missing-value policy). Smaller files are skipped.
MIN_VALID_KEYSTROKES = 1000
HOLD_MIN = 1        # 0.1 ms units; a 0000.0 hold is treated as missing
HOLD_MAX = 65535    # 6553.5 ms; larger holds do not fit uint16 and are dropped

# Non-degeneracy (fatal, checked by build and verify).
MIN_DISTINCT = 16
MIN_CHANGE_FRACTION = 0.30
MAX_MODE_FRACTION = 0.80

# Pinned realized output (filled in after the first build; None = not pinned).
EXPECTED_SAMPLES: int | None = 421
EXPECTED_PRIMARY_VALUES: int | None = 9214344

# Disclosure-only timer lattice classes (ms). A member is labelled with the
# coarsest step on which >= 99% of its holds lie (within 0.055 ms after the
# source's 0.1 ms rounding).
LATTICE_STEPS_MS = (15.625, 7.8125, 3.90625, 1.953125, 0.9765625)
LATTICE_TOL_TENTHS = 0.55
LATTICE_MIN_FRACTION = 0.99

LINE_RE = re.compile(
    rb"^([0-9A-Z]{10})\t([0-9]{2})([0-9]{2})([0-9]{2})\t([0-9]{2}):([0-9]{2}):([0-9]{2})\.[0-9]{3}"
    rb"\t([LRS])\t([0-9]{4})\.([0-9])\t([LRS])([LRS])\t[0-9]{4}\.[0-9]\t[0-9]{4}\.[0-9]\t?\Z"
)

DAYS_IN_MONTH = (31, 29, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31)


def days_in_month(yy: int, mm: int) -> int:
    year = 2000 + yy
    if mm == 2:
        leap = year % 4 == 0 and (year % 100 != 0 or year % 400 == 0)
        return 29 if leap else 28
    return DAYS_IN_MONTH[mm - 1]


def parse_member(data: bytes, user_key: str, yymm: str) -> tuple[list[int], Counter]:
    """Return (holds in 0.1 ms, drop-reason counter) for one member file.

    Policy (identical in verify): a line is kept only if it has exactly the
    8 tab-separated fields of the documented layout (optional trailing tab,
    optional trailing CR), UserKey equals the file's key, the date is a valid
    calendar day inside the file's YYMM, the time is a valid HH:MM:SS.sss,
    hand is L/R/S, direction is two of L/R/S whose second letter equals the
    hand, and hold/latency/flight match dddd.d. The hold is then converted to
    an integer count of 0.1 ms by digit concatenation (no float) and kept if
    1 <= hold <= 65535. Empty lines are ignored.
    """
    key_b = user_key.encode("ascii")
    yy_f = int(yymm[:2])
    mm_f = int(yymm[2:])
    holds: list[int] = []
    drops: Counter = Counter()
    for raw in data.split(b"\n"):
        line = raw[:-1] if raw.endswith(b"\r") else raw
        if not line:
            drops["empty_line"] += 1
            continue
        m = LINE_RE.match(line)
        if m is None:
            drops["malformed_line"] += 1
            continue
        key, yy, mo, dd, hh, mi, ss, hand, hint, hdec, d_prev, d_cur = m.groups()
        if key != key_b:
            drops["user_key_mismatch"] += 1
            continue
        if int(yy) != yy_f or int(mo) != mm_f:
            drops["date_outside_file_month"] += 1
            continue
        day = int(dd)
        if day < 1 or day > days_in_month(yy_f, mm_f):
            drops["invalid_date"] += 1
            continue
        if int(hh) > 23 or int(mi) > 59 or int(ss) > 59:
            drops["invalid_time"] += 1
            continue
        if d_cur != hand:
            drops["direction_hand_mismatch"] += 1
            continue
        hold = int(hint + hdec)
        if hold < HOLD_MIN:
            drops["hold_zero"] += 1
            continue
        if hold > HOLD_MAX:
            drops["hold_above_6553_5ms"] += 1
            continue
        holds.append(hold)
    return holds, drops


def lattice_class(counts: Counter) -> tuple[str, dict[str, float]]:
    n = sum(counts.values())
    fracs: dict[str, float] = {}
    label = "finer_than_0.977ms"
    for step in LATTICE_STEPS_MS:
        s10 = step * 10.0
        on = sum(c for v, c in counts.items() if abs(v - s10 * round(v / s10)) <= LATTICE_TOL_TENTHS)
        fracs[f"{step:g}"] = round(on / n, 6)
    for step in LATTICE_STEPS_MS:
        if fracs[f"{step:g}"] >= LATTICE_MIN_FRACTION:
            label = f"{step:g}ms"
            break
    return label, fracs


def entropy_bits(counts: Counter) -> float:
    n = sum(counts.values())
    if n == 0:
        return 0.0
    return -sum(c / n * math.log2(c / n) for c in counts.values() if c)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()
