#!/usr/bin/env python3
"""Semantic check of one downloaded vehicleNN.csv byte window.

Rejects a payload that is not the BMS frame CSV: non-ASCII bytes, too few
row starts, rows that csv.reader does not split into the 17 known columns,
too few 102-cell frames, timestamps outside 2024..2026 or a window whose
dates run backwards overall.
"""
import csv
import io
import re
import sys

path, expect_len = sys.argv[1], int(sys.argv[2])
raw = open(path, "rb").read()
if len(raw) != expect_len:
    raise SystemExit(f"FATAL: {path}: {len(raw)} bytes, expected {expect_len}")
try:
    text = raw.decode("ascii")
except UnicodeDecodeError as e:
    raise SystemExit(f"FATAL: {path}: non-ASCII payload ({e})")
starts = [m.start() + 1 for m in re.finditer(r"\n(\d+),(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d),", text)]
if len(starts) < 10000:
    raise SystemExit(f"FATAL: {path}: only {len(starts)} BMS row starts")
rows = list(csv.reader(io.StringIO(text[starts[0]:starts[-1]])))
ok17 = sum(1 for r in rows if len(r) == 17)
frames = sum(1 for r in rows if len(r) == 17 and r[10] == "102.0"
             and len(r[9].strip("[]").split()) == 102)
dates = [r[1][:10] for r in rows if len(r) >= 2]
if ok17 < 0.98 * len(rows):
    raise SystemExit(f"FATAL: {path}: only {ok17}/{len(rows)} rows have 17 fields")
if frames < 0.9 * len(rows):
    raise SystemExit(f"FATAL: {path}: only {frames}/{len(rows)} rows are 102-cell frames")
if not ("2024-01-01" <= dates[0] <= dates[-1] <= "2026-12-31"):
    raise SystemExit(f"FATAL: {path}: implausible date span {dates[0]}..{dates[-1]}")
print(f"window_validation=ok rows={len(rows)} frames102={frames} dates={dates[0]}..{dates[-1]}")
