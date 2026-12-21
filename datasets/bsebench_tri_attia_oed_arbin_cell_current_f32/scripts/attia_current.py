#!/usr/bin/env python3
"""Arbin per-cell CSV -> float32 'Current' samples for the TRI/Attia CLO dataset.

Subcommands:
  selftest                         synthetic-input tests of the parser
  preflight --selection --downloads   header + first-rows semantic check (download.sh)
  build --selection --downloads --samples-dir --index --stats --data-root

Pure standard library. The column is located by header name ('Current'), never
by position. Every printed value must be a float32 rendered with at most 8
significant digits; anything that needs more digits (a float64 print) is fatal
rather than silently narrowed.

Batch_oed_2 exports may begin with a verbatim copy of the last rows of the oed_1
cell previously on the same channel (Cycle_Index then resets to 0). The build
drops exactly that prefix after proving it row-by-row equal (DateTime and
Current) to the oed_1 file's tail; any other Cycle_Index decrease is fatal.
"""
import argparse
import csv
import hashlib
import io
import json
import math
import os
import struct
import sys
import tempfile
from decimal import Decimal, ROUND_HALF_UP

DATASET_ID = "bsebench_tri_attia_oed_arbin_cell_current_f32"
SERIES_ID = "cell_current_f32"
REQUIRED_COLUMNS = ("Data_Point", "Test_Time", "DateTime", "Step_Index", "Cycle_Index", "Current", "Voltage")
CURRENT_ABS_MAX = 12.0  # A; the A123 APR18650M1A protocols stay within about +-8 A
MIN_VALUES = 1000
_F32 = struct.Struct("<f")


class ParseError(Exception):
    pass


def to_f32(value: float) -> float:
    return _F32.unpack(_F32.pack(value))[0]


def significant_digits(text: str) -> int:
    mantissa = text.lstrip("+-").split("e")[0].split("E")[0].replace(".", "")
    mantissa = mantissa.lstrip("0").rstrip("0")
    return len(mantissa)


def is_float32_print(text: str, f32: float) -> bool:
    """True when `text` is a <=8-significant-digit rendering of float32 `f32`.

    The export prints float32 values with 8 significant digits (trailing zeros
    dropped). The check accepts the rendering of `f32` at the string's own
    digit count up to 8 digits, with round-half-even ('%.Ng' on the exact
    binary value) or round-half-up (the export rounds exact ties up, e.g. the
    float32 6.16015625 is printed '6.1601563').
    """
    digits = significant_digits(text)
    if digits > 8:
        return False
    value = float(text)
    if digits == 0:
        return value == 0.0 and f32 == 0.0
    exact = Decimal(f32)
    for p in range(digits, 9):
        if float("%.*g" % (p, f32)) == value:
            return True
        rounded = exact.quantize(Decimal(1).scaleb(exact.adjusted() - (p - 1)), rounding=ROUND_HALF_UP)
        if rounded == Decimal(text):
            return True
    return False


def scan_rows(stream, label: str, max_rows: int | None = None):
    """Return (header, rows) with rows = [(data_point, cycle_index, datetime_str, current_str)].

    Validates the header (each required column exactly once), every row's field
    count and the integer Data_Point/Cycle_Index cells. Strings are kept verbatim
    (Current stripped) so prefix comparisons against another file are exact.
    """
    reader = csv.reader(stream)
    try:
        header = next(reader)
    except StopIteration:
        raise ParseError(f"{label}: empty file")
    for col in REQUIRED_COLUMNS:
        if header.count(col) != 1:
            raise ParseError(f"{label}: header must contain column {col!r} exactly once: {header}")
    i_cur = header.index("Current")
    i_cyc = header.index("Cycle_Index")
    i_dp = header.index("Data_Point")
    i_dt = header.index("DateTime")
    ncol = len(header)
    rows = []
    for row in reader:
        if len(row) != ncol:
            raise ParseError(f"{label}: row {len(rows) + 1} has {len(row)} fields, header has {ncol}")
        try:
            dp = int(row[i_dp])
            cyc = int(row[i_cyc])
        except ValueError:
            raise ParseError(f"{label}: row {len(rows) + 1} has non-integer Data_Point/Cycle_Index")
        rows.append((dp, cyc, row[i_dt], row[i_cur].strip()))
        if max_rows is not None and len(rows) >= max_rows:
            break
    if not rows:
        raise ParseError(f"{label}: no data rows")
    return header, rows


def cycle_decreases(rows) -> list:
    """Row indices N (0-based, data rows) where Cycle_Index drops below the previous row's."""
    return [n for n in range(1, len(rows)) if rows[n][1] < rows[n - 1][1]]


def prior_round_prefix(batch: str, rows, load_prior, label: str) -> int:
    """Number of leading rows that are a verbatim copy of the previous round's cell.

    oed_0/oed_1/oed_3: no Cycle_Index decrease allowed (fatal) -> 0.
    oed_2 without a decrease: must start at Cycle_Index 0 -> 0.
    oed_2 with a decrease at row N: exactly one decrease, row N has Cycle_Index 0,
    and rows[:N] must equal the LAST N rows of the same channel's oed_1 file
    (DateTime and Current strings, row by row) -> N. `load_prior()` returns
    that file's rows or None when the channel has no oed_1 file (fatal).
    """
    dec = cycle_decreases(rows)
    if batch != "oed_2":
        if dec:
            raise ParseError(f"{label}: Cycle_Index decreases at data row {dec[0]} (only oed_2 may carry a prior-round prefix)")
        return 0
    if not dec:
        if rows[0][1] != 0:
            raise ParseError(f"{label}: oed_2 file without a Cycle_Index reset does not start at Cycle_Index 0")
        return 0
    if len(dec) != 1:
        raise ParseError(f"{label}: {len(dec)} Cycle_Index decreases (expected exactly one)")
    n = dec[0]
    if rows[n][1] != 0:
        raise ParseError(f"{label}: Cycle_Index reset at row {n} goes to {rows[n][1]}, not 0")
    prior = load_prior()
    if prior is None:
        raise ParseError(f"{label}: Cycle_Index reset but no oed_1 file on the same channel to match the prefix against")
    if len(prior) < n:
        raise ParseError(f"{label}: prefix of {n} rows is longer than the oed_1 file ({len(prior)} rows)")
    tail = prior[len(prior) - n:]
    for k in range(n):
        if rows[k][2] != tail[k][2] or rows[k][3] != tail[k][3]:
            raise ParseError(f"{label}: prefix row {k} ({rows[k][2]},{rows[k][3]}) differs from oed_1 tail row "
                             f"({tail[k][2]},{tail[k][3]})")
    return n


def encode_current(rows, label: str, start: int = 0):
    """Return (packed float32 bytes, stats) for the Current strings of rows[start:]."""
    out = bytearray()
    skipped_empty = 0
    max_cycle = 0
    dp_gaps = 0
    prev_dp = None
    cycle_resets = 0
    prev_cyc = None
    zero_count = 0
    lo = math.inf
    hi = -math.inf
    distinct = set()
    for k in range(start, len(rows)):
        dp, cyc, _dt, text = rows[k]
        rowno = k + 1
        if prev_dp is not None and dp != prev_dp + 1:
            dp_gaps += 1
        prev_dp = dp
        if prev_cyc is not None and cyc < prev_cyc:
            cycle_resets += 1
        prev_cyc = cyc
        max_cycle = max(max_cycle, cyc)
        if text == "":
            skipped_empty += 1
            continue
        try:
            value = float(text)
        except ValueError:
            raise ParseError(f"{label}: row {rowno} Current {text!r} is not a number")
        if not math.isfinite(value):
            raise ParseError(f"{label}: row {rowno} Current {text!r} is not finite")
        if abs(value) > CURRENT_ABS_MAX:
            raise ParseError(f"{label}: row {rowno} Current {text!r} outside +-{CURRENT_ABS_MAX} A")
        f32 = to_f32(value)
        if not is_float32_print(text, f32):
            raise ParseError(f"{label}: row {rowno} Current {text!r} is not a float32 print "
                             f"(more than 8 significant digits or no float32 rounds to it); refusing to narrow")
        out += _F32.pack(f32)
        if f32 == 0.0:
            zero_count += 1
        lo = min(lo, f32)
        hi = max(hi, f32)
        if len(distinct) < 1_000_000:
            distinct.add(f32)
    stats = {
        "row_count": len(rows),
        "kept_row_count": len(rows) - start,
        "skipped_empty_current": skipped_empty,
        "value_count": len(out) // 4,
        "max_cycle_index": max_cycle,
        "data_point_discontinuities": dp_gaps,
        "cycle_index_resets": cycle_resets,
        "zero_count": zero_count,
        "distinct_values": len(distinct),
        "min": lo if out else None,
        "max": hi if out else None,
    }
    return bytes(out), stats


def parse_current(stream, label: str, max_rows: int | None = None):
    """Return (packed float32 bytes, stats) for the whole 'Current' column of one CSV."""
    header, rows = scan_rows(stream, label, max_rows)
    data, stats = encode_current(rows, label)
    stats["header"] = header
    return data, stats


def read_selection(path: str):
    rows = []
    with open(path, encoding="utf-8") as fh:
        head = fh.readline().rstrip("\n").split("\t")
        assert head == ["sample_id", "batch", "channel", "test_date", "repo_path", "size_bytes", "sha256"], head
        for line in fh:
            sample_id, batch, channel, date, repo_path, size, sha = line.rstrip("\n").split("\t")
            rows.append({"sample_id": sample_id, "batch": batch, "channel": int(channel), "test_date": date,
                         "repo_path": repo_path, "size_bytes": int(size), "sha256": sha,
                         "local_name": f"{batch}/{os.path.basename(repo_path)}"})
    return rows


def open_text(path: str):
    return open(path, encoding="ascii", newline="")


# ---------------------------------------------------------------- selftest
def selftest() -> None:
    def run(text, **kw):
        return parse_current(io.StringIO(text), "synthetic", **kw)

    # Column order permuted, empty Current skipped, tie printed half-up, 0.0 rest.
    good = ("Voltage,Cycle_Index,Current,Data_Point,Test_Time,DateTime,Step_Index,Temperature\n"
            "3.29,0,0.0,0,60.0,100.5,0,21.452025276206665\n"
            "3.30,0,,1,61.0,101.5,0,\n"
            "3.31,1,-4.4000921,2,62.0,102.5,1,\n"
            "3.32,1,6.1601563,3,63.0,103.5,1,\n"
            "3.33,1,1.1992187e-08,4,64.0,104.5,1,\n"
            "3.34,2,-0.093530387,6,65.0,105.5,2,\n"
            "3.35,2,5.5,7,66.0,106.5,2,\n")
    data, st = run(good)
    vals = list(struct.unpack("<%df" % (len(data) // 4), data))
    assert st["value_count"] == 6 and st["skipped_empty_current"] == 1 and st["row_count"] == 7, st
    assert vals[0] == 0.0 and vals[2] == 6.16015625 and vals[5] == 5.5, vals
    assert vals[1] == to_f32(-4.4000921) and vals[3] == to_f32(1.1992187e-08), vals
    assert st["max_cycle_index"] == 2 and st["data_point_discontinuities"] == 1 and st["zero_count"] == 1, st
    assert data == b"".join(_F32.pack(to_f32(v)) for v in (0.0, -4.4000921, 6.1601563, 1.1992187e-08, -0.093530387, 5.5))
    # Shortest-repr inputs (fewer digits) are accepted too.
    assert is_float32_print("1.1", to_f32(1.1)) and is_float32_print("-4.399568", to_f32(-4.399568))
    assert is_float32_print("-0.0", to_f32(-0.0))
    # Failures: float64 print, NaN, ragged row, missing column, out-of-range.
    hdr = "Data_Point,Test_Time,DateTime,Step_Index,Cycle_Index,Current,Voltage\n"
    bad_cases = {
        "float64 print": hdr + "0,1.0,9.5,1,1,1.10009876543,3.3\n",
        "nan": hdr + "0,1.0,9.5,1,1,nan,3.3\n",
        "ragged": hdr + "0,1.0,9.5,1,1,1.1\n",
        "range": hdr + "0,1.0,9.5,1,1,25.0,3.3\n",
        "text": hdr + "0,1.0,9.5,1,1,abc,3.3\n",
        "missing column": "Data_Point,Test_Time,DateTime,Step_Index,Cycle_Index,Voltage\n0,1,9.5,1,1,3.3\n",
        "missing DateTime": "Data_Point,Test_Time,Step_Index,Cycle_Index,Current,Voltage\n0,1,1,1,1,3.3\n",
        "duplicate column": "Data_Point,Test_Time,DateTime,Step_Index,Cycle_Index,Current,Current,Voltage\n0,1,9.5,1,1,1,1,3\n",
        "empty": "",
        "no rows": hdr,
    }
    for name, text in bad_cases.items():
        try:
            run(text)
        except ParseError:
            continue
        raise AssertionError(f"selftest: {name} case was accepted")
    # A 9-digit string that is NOT a float32 print must be rejected even with <= 9 digits.
    assert not is_float32_print("1.10000001", to_f32(1.10000001))
    # Every float32 rendered with '%.8g' passes the check (sampled bit patterns).
    for bits in range(0x3D000000, 0x41000000, 9973):
        f = struct.unpack("<f", struct.pack("<I", bits))[0]
        assert is_float32_print("%.8g" % f, to_f32(float("%.8g" % f))), f
    # max_rows truncation (used by preflight).
    _, st2 = run(good, max_rows=3)
    assert st2["row_count"] == 3
    # Prior-round prefix trim (oed_2 starts with the tail of the oed_1 cell on its channel).
    def rows_of(spec):  # spec: list of (cycle, datetime, current)
        return [(i, c, d, v) for i, (c, d, v) in enumerate(spec)]
    prior = rows_of([(0, "10.0", "0.0"), (110, "11.0", "1.5"), (111, "12.0", "-4.4"), (111, "13.0", "0.0")])
    o2 = rows_of([(110, "11.0", "1.5"), (111, "12.0", "-4.4"), (111, "13.0", "0.0"),
                  (0, "20.0", "0.0"), (0, "21.0", "-1.1"), (1, "22.0", "5.5")])
    assert cycle_decreases(o2) == [3]
    assert prior_round_prefix("oed_2", o2, lambda: prior, "syn") == 3
    data3, st3 = encode_current(o2, "syn", 3)
    assert st3["value_count"] == 3 and st3["kept_row_count"] == 3 and st3["max_cycle_index"] == 1, st3
    assert data3 == b"".join(_F32.pack(to_f32(v)) for v in (0.0, -1.1, 5.5))
    clean = rows_of([(0, "20.0", "0.0"), (1, "21.0", "5.5")])
    assert prior_round_prefix("oed_2", clean, lambda: None, "syn") == 0
    assert prior_round_prefix("oed_3", clean, lambda: None, "syn") == 0
    o2_bad_cur = [r if r[0] != 1 else (1, 111, "12.0", "-4.5") for r in o2]
    o2_bad_dt = [r if r[0] != 2 else (2, 111, "13.5", "0.0") for r in o2]
    o2_not_zero = [r if r[0] != 3 else (3, 2, "20.0", "0.0") for r in o2]
    o2_two = o2 + [(6, 0, "30.0", "0.0")]  # second decrease (cycle 1 -> 0)
    fail_cases = {
        "prefix current differs": ("oed_2", o2_bad_cur, lambda: prior),
        "prefix datetime differs": ("oed_2", o2_bad_dt, lambda: prior),
        "reset not to 0": ("oed_2", o2_not_zero, lambda: prior),
        "two decreases": ("oed_2", o2_two, lambda: prior),
        "no oed_1 file": ("oed_2", o2, lambda: None),
        "prior too short": ("oed_2", o2, lambda: prior[:2]),
        "prefix not the tail": ("oed_2", o2, lambda: prior + [(4, 111, "14.0", "0.0")]),
        "decrease outside oed_2": ("oed_1", o2, lambda: prior),
        "oed_2 clean but not from 0": ("oed_2", rows_of([(3, "20.0", "0.0"), (4, "21.0", "5.5")]), lambda: None),
    }
    for name, (batch, rws, loader) in fail_cases.items():
        try:
            prior_round_prefix(batch, rws, loader, "syn")
        except ParseError:
            continue
        raise AssertionError(f"selftest: trim case {name!r} was accepted")
    print("selftest ok")


# ---------------------------------------------------------------- preflight
def preflight(args) -> None:
    sel = read_selection(args.selection)
    for row in sel:
        path = os.path.join(args.downloads, "files", row["local_name"])
        with open_text(path) as fh:
            data, st = parse_current(fh, row["local_name"], max_rows=5000)
        if st["value_count"] < 1000:
            raise SystemExit(f"{row['local_name']}: fewer than 1000 Current values in first 5000 rows")
    print(f"preflight ok: {len(sel)} files, header and first 5000 rows parse as float32 Current")


# ---------------------------------------------------------------- build
def build(args) -> None:
    sel = read_selection(args.selection)
    series_dir = os.path.join(args.samples_dir, SERIES_ID)
    os.makedirs(series_dir, exist_ok=True)
    os.makedirs(os.path.dirname(args.index), exist_ok=True)
    os.makedirs(os.path.dirname(args.stats), exist_ok=True)
    expected = {f"{r['sample_id']}.bin" for r in sel}
    for name in os.listdir(series_dir):
        if name not in expected:
            os.remove(os.path.join(series_dir, name))
    index_rows = []
    per_sample = []
    headers = {}
    total_values = 0
    total_bytes = 0
    total_skipped = 0
    total_dropped = 0
    oed1_by_channel = {r["channel"]: r for r in sel if r["batch"] == "oed_1"}

    def load_rows(r):
        p = os.path.join(args.downloads, "files", r["local_name"])
        if os.path.getsize(p) != r["size_bytes"]:
            raise SystemExit(f"{p}: size differs from selection.tsv")
        with open_text(p) as fh:
            return scan_rows(fh, r["local_name"])

    for n, row in enumerate(sel, 1):
        header, rows = load_rows(row)
        prior_row = oed1_by_channel.get(row["channel"])
        dropped = prior_round_prefix(row["batch"], rows,
                                     lambda: load_rows(prior_row)[1] if prior_row else None,
                                     row["local_name"])
        data, st = encode_current(rows, row["local_name"], dropped)
        st["header"] = header
        del rows
        if st["value_count"] < MIN_VALUES:
            raise SystemExit(f"{row['local_name']}: only {st['value_count']} values")
        if st["max_cycle_index"] < 1:
            raise SystemExit(f"{row['local_name']}: no completed cycle (max Cycle_Index 0)")
        headers.setdefault(",".join(st["header"]), []).append(row["sample_id"])
        out_path = os.path.join(series_dir, f"{row['sample_id']}.bin")
        fd, tmp = tempfile.mkstemp(dir=series_dir, prefix=".tmp_")
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.replace(tmp, out_path)
        rel = os.path.relpath(out_path, args.data_root)
        idx = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_id": row["sample_id"],
            "sample_path": rel,
            "numeric_kind": "float",
            "bit_width": 32,
            "float_format": "ieee754",
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": len(data),
            "value_count": st["value_count"],
            "batch": row["batch"],
            "channel": row["channel"],
            "source_file": row["repo_path"],
            "source_sha256": row["sha256"],
            "row_count": st["row_count"],
            "dropped_prior_round_rows": dropped,
            "skipped_empty_current": st["skipped_empty_current"],
            "max_cycle_index": st["max_cycle_index"],
            "zero_count": st["zero_count"],
            "distinct_values": st["distinct_values"],
            "min": st["min"],
            "max": st["max"],
            "sample_sha256": hashlib.sha256(data).hexdigest(),
        }
        index_rows.append(idx)
        per_sample.append({"sample_id": row["sample_id"],
                           "dropped_prior_round_rows": dropped,
                           "data_point_discontinuities": st["data_point_discontinuities"]})
        total_values += st["value_count"]
        total_bytes += len(data)
        total_skipped += st["skipped_empty_current"]
        total_dropped += dropped
        print(f"[{n}/{len(sel)}] {row['sample_id']} values={st['value_count']} dropped={dropped} cycles={st['max_cycle_index']} "
              f"empty={st['skipped_empty_current']} min={st['min']} max={st['max']}", flush=True)
    with open(args.index + ".tmp", "w", encoding="utf-8") as fh:
        for idx in index_rows:
            fh.write(json.dumps(idx, sort_keys=True) + "\n")
    os.replace(args.index + ".tmp", args.index)
    counts = sorted(r["value_count"] for r in index_rows)
    stats = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_count": len(index_rows),
        "total_values": total_values,
        "total_size_bytes": total_bytes,
        "median_values": counts[len(counts) // 2] if len(counts) % 2 else (counts[len(counts) // 2 - 1] + counts[len(counts) // 2]) / 2,
        "min_values": counts[0],
        "max_values": counts[-1],
        "skipped_empty_current": total_skipped,
        "dropped_prior_round_rows_total": total_dropped,
        "samples_with_dropped_prior_round_rows": sum(1 for p in per_sample if p["dropped_prior_round_rows"]),
        "dropped_prior_round_rows_note": ("Batch_oed_2 CSV exports that begin with a verbatim copy (DateTime and Current) "
                                          "of the last rows of the oed_1 cell previously on the same channel; those rows "
                                          "are dropped so each sample is one cell's own test."),
        "samples_with_data_point_discontinuity": sum(1 for p in per_sample if p["data_point_discontinuities"]),
        "distinct_headers": {h: len(ids) for h, ids in headers.items()},
        "per_sample": per_sample,
    }
    with open(args.stats, "w", encoding="utf-8") as fh:
        json.dump(stats, fh, indent=1, sort_keys=True)
    print(json.dumps({k: v for k, v in stats.items() if k != "per_sample"}, indent=1))


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    p = sub.add_parser("preflight")
    p.add_argument("--selection", required=True)
    p.add_argument("--downloads", required=True)
    b = sub.add_parser("build")
    for name in ("--selection", "--downloads", "--samples-dir", "--index", "--stats", "--data-root"):
        b.add_argument(name, required=True)
    args = ap.parse_args()
    try:
        if args.cmd == "selftest":
            selftest()
        elif args.cmd == "preflight":
            preflight(args)
        else:
            build(args)
    except ParseError as exc:
        print(f"FATAL: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
