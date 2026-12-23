#!/usr/bin/env python3
"""Build int32 nm samples of the measured X-axis encoder position (ENC_POS|1).

For every "keep" member of members.tsv: stream-inflate the local .member file
(raw deflate, never written to disk inflated), split CRLF lines, select the
column whose header is exactly 'ENC_POS|1', convert each decimal-mm token to
integer nanometres with integer arithmetic only, and write the values in
CYCLE order as little-endian int32 to
samples/<id>/enc_pos_x_nm_i32/<EXP>.bin.

Usage: build.py DATA_ROOT RECIPE_DIR
"""
import hashlib
import json
import os
import re
import struct
import sys
import zlib
from array import array

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from zipcd import read_members_tsv  # noqa: E402

DATASET_ID = "kit_radar_dmc60h_sinumerik_edge_enc_pos_x_nm_i32"
SERIES_ID = "enc_pos_x_nm_i32"
COLUMN = "ENC_POS|1"
CHUNK = 1 << 22
INT32_MIN, INT32_MAX = -(1 << 31), (1 << 31) - 1
MAX_MISSING_FRACTION = 0.001
MIN_VALUES = 1000
MIN_DISTINCT = 100

# Python-repr style decimal: optional '-', digits, optional fraction, optional exponent.
TOKEN_RE = re.compile(r"^(-?)(\d+)(?:\.(\d+))?(?:[eE]([+-]?\d+))?$")
MISSING_TOKENS = {"", "nan", "NaN", "NAN"}


class Fatal(Exception):
    pass


def parse_nm(tok):
    """Exact decimal mm string -> integer nm.  Raises Fatal on finer than 1 nm or junk."""
    m = TOKEN_RE.match(tok)
    if not m:
        raise Fatal("unparseable ENC_POS token %r" % tok)
    sign, ip, fp, ex = m.groups()
    fp = fp or ""
    scale = 6 - len(fp) + (int(ex) if ex else 0)   # nm = int(ip+fp) * 10**scale
    digits = int(ip + fp)
    if scale >= 0:
        v = digits * 10 ** scale
    else:
        q, r = divmod(digits, 10 ** (-scale))
        if r:
            raise Fatal("ENC_POS token %r has sub-nanometre digits (more than 6 decimals)" % tok)
        v = q
    if sign:
        v = -v
    if not INT32_MIN <= v <= INT32_MAX:
        raise Fatal("ENC_POS token %r -> %d nm outside int32" % (tok, v))
    return v


def iter_lines(path, csize):
    """Yield decoded CRLF-terminated lines of the inflated member (without CRLF)."""
    with open(path, "rb") as f:
        head = f.read(30)
        if head[:4] != b"PK\x03\x04":
            raise Fatal("%s: no local header" % path)
        nl, el = struct.unpack("<HH", head[26:30])
        f.seek(30 + nl + el)
        d = zlib.decompressobj(-15)
        carry = b""
        left = csize
        while left > 0:
            buf = f.read(min(CHUNK, left))
            if not buf:
                raise Fatal("%s: truncated member" % path)
            left -= len(buf)
            data = carry + d.decompress(buf)
            parts = data.split(b"\r\n")
            carry = parts.pop()
            for p in parts:
                yield p.decode("ascii")
        data = carry + d.flush()
        if not d.eof:
            raise Fatal("%s: deflate stream incomplete" % path)
        parts = data.split(b"\r\n")
        last = parts.pop()
        if last:
            raise Fatal("%s: last line lacks CRLF" % path)
        for p in parts:
            yield p.decode("ascii")


def process_member(path, csize):
    """Return (array('i') values, stats dict) for one member."""
    lines = iter_lines(path, csize)
    header = next(lines).split(",")
    if header[0] != "CYCLE" or header.count(COLUMN) != 1:
        raise Fatal("%s: header lacks CYCLE or a unique %s" % (path, COLUMN))
    col = header.index(COLUMN)
    ncommas = len(header) - 1
    vals = array("i")
    rows = missing = gaps = missing_cycles = 0
    prev = None
    first_cycle = None
    for line in lines:
        if line.count(",") != ncommas:
            raise Fatal("%s: data row %d has %d fields, header %d" % (path, rows + 1, line.count(",") + 1, ncommas + 1))
        rows += 1
        fields = line.split(",", col + 1)
        cyc = int(fields[0])
        if prev is not None:
            if cyc <= prev:
                raise Fatal("%s: CYCLE not strictly increasing at row %d (%d after %d)" % (path, rows, cyc, prev))
            if cyc != prev + 1:
                gaps += 1
                missing_cycles += cyc - prev - 1
        else:
            first_cycle = cyc
        prev = cyc
        tok = fields[col]
        if tok in MISSING_TOKENS:
            missing += 1
            continue
        vals.append(parse_nm(tok))
    if rows == 0:
        raise Fatal("%s: no data rows" % path)
    if missing > MAX_MISSING_FRACTION * rows:
        raise Fatal("%s: %d of %d ENC_POS|1 cells missing (> %.1f%%)" % (path, missing, rows, 100 * MAX_MISSING_FRACTION))
    stats = {"rows": rows, "skipped_missing_rows": missing, "value_count": len(vals),
             "enc_pos_x_col": col, "ncols": ncommas + 1,
             "cycle_first": first_cycle, "cycle_last": prev, "cycle_gaps": gaps,
             "missing_cycles": missing_cycles}
    return vals, stats


def describe(vals):
    counts = {}
    for v in vals:
        counts[v] = counts.get(v, 0) + 1
    mode_v, mode_n = max(counts.items(), key=lambda kv: kv[1])
    return {"min": min(vals), "max": max(vals), "distinct": len(counts),
            "mode_value": mode_v, "mode_fraction": round(mode_n / len(vals), 6)}


def main():
    data_root, recipe_dir = sys.argv[1], sys.argv[2]
    members_dir = os.path.join(data_root, "downloads", DATASET_ID, "members")
    out_dir = os.path.join(data_root, "samples", DATASET_ID, SERIES_ID)
    idx_dir = os.path.join(data_root, "index", DATASET_ID)
    filt_dir = os.path.join(data_root, "filtered", DATASET_ID)
    for d in (out_dir, idx_dir, filt_dir):
        os.makedirs(d, exist_ok=True)
    for name in os.listdir(out_dir):
        if name.endswith(".bin"):
            os.remove(os.path.join(out_dir, name))
    rows = read_members_tsv(os.path.join(recipe_dir, "members.tsv"))
    index, stats_all = [], {}
    excluded = {}
    total_bytes = total_values = 0
    for r in rows:
        exp, csize, status = r[0], int(r[5]), r[8]
        if status != "keep":
            excluded[exp] = r[9]
            continue
        path = os.path.join(members_dir, exp + ".member")
        try:
            vals, st = process_member(path, csize)
        except Fatal as e:
            raise SystemExit("FATAL: %s" % e)
        if len(vals) < MIN_VALUES:
            raise SystemExit("FATAL: %s has only %d values" % (exp, len(vals)))
        st.update(describe(vals))
        if st["distinct"] < MIN_DISTINCT:
            raise SystemExit("FATAL: %s degenerate (%d distinct values)" % (exp, st["distinct"]))
        if sys.byteorder != "little":
            vals.byteswap()
        blob = vals.tobytes()
        rel = os.path.join("samples", DATASET_ID, SERIES_ID, exp + ".bin")
        with open(os.path.join(data_root, rel), "wb") as f:
            f.write(blob)
        st["sha256"] = hashlib.sha256(blob).hexdigest()
        stats_all[exp] = st
        total_bytes += len(blob)
        total_values += len(vals)
        index.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "int", "bit_width": 32, "endianness": "little",
            "element_size_bytes": 4, "sample_size_bytes": len(blob), "value_count": len(vals),
            "experiment": exp, "source_member": r[1], "source_field": COLUMN, "unit": "nm",
            "rows": st["rows"], "skipped_missing_rows": st["skipped_missing_rows"],
            "cycle_first": st["cycle_first"], "cycle_last": st["cycle_last"],
            "cycle_gaps": st["cycle_gaps"], "missing_cycles": st["missing_cycles"],
            "min": st["min"], "max": st["max"], "distinct_values": st["distinct"],
            "mode_fraction": st["mode_fraction"], "sha256": st["sha256"],
        })
        print("%-12s rows=%d values=%d missing=%d gaps=%d range=[%d,%d] distinct=%d mode=%.3f"
              % (exp, st["rows"], len(vals), st["skipped_missing_rows"], st["cycle_gaps"],
                 st["min"], st["max"], st["distinct"], st["mode_fraction"]), flush=True)
    with open(os.path.join(idx_dir, "samples.jsonl"), "w") as f:
        for row in index:
            f.write(json.dumps(row, sort_keys=True) + "\n")
    counts = sorted(s["value_count"] for s in stats_all.values())
    summary = {"samples": len(index), "total_values": total_values, "total_bytes": total_bytes,
               "median_values": counts[len(counts) // 2] if len(counts) % 2 else (counts[len(counts) // 2 - 1] + counts[len(counts) // 2]) / 2,
               "fill_warnings": sorted(e for e, s in stats_all.items() if s["mode_fraction"] >= 0.8),
               "excluded": excluded, "per_sample": stats_all}
    with open(os.path.join(filt_dir, "build_stats.json"), "w") as f:
        json.dump(summary, f, indent=1, sort_keys=True)
    print("built samples=%d values=%d bytes=%d median=%s fill_warnings=%s excluded=%s"
          % (len(index), total_values, total_bytes, summary["median_values"], summary["fill_warnings"], sorted(excluded)))


if __name__ == "__main__":
    main()
