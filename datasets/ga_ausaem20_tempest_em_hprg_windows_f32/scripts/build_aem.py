#!/usr/bin/env python3
"""Build EMX_HPRG / EMZ_HPRG float32 samples from the AusAEM 2020 TEMPEST .dat.

Local files only. For each survey block the validated ZIP entry
(<block>_em_dat.zipentry) is stream-inflated with zlib raw deflate; every
1218-byte record (1216 fixed-width characters + CRLF) is sliced by the column
layout derived from the block's ASEG-GDF2 .dfn (never hard-coded positions
alone: the derived positions are also asserted against the DEFN order).

Kept rows: traverse lines only (line ranges read from the block's .des;
repeat lines and pre/post high-altitude zero lines are skipped). A row is
dropped when any of its 30 HPRG window values equals the .dfn NULL
(-999.999999), so EMX and EMZ samples stay fiducial-aligned.

One sample per (block, Line) and series: the fiducial x 15-window matrix,
fiducial-major, window-minor, as little-endian IEEE-754 float32.
"""
import argparse
import array
import hashlib
import json
import os
import re
import struct
import sys
import zlib

DATASET_ID = "ga_ausaem20_tempest_em_hprg_windows_f32"
BLOCKS = [("eastern_goldfields", "eg"), ("east_yilgarn", "ey")]
SERIES = [("emx_hprg_f32", "EMX_HPRG"), ("emz_hprg_f32", "EMZ_HPRG")]
RECORD_CHARS = 1216
RECORD_BYTES = 1218
TOKENS_PER_ROW = 114
EXPECTED_TOKEN_START = {"EMX_HPRG": 51, "EMZ_HPRG": 90}
WINDOWS = 15


def die(msg):
    print(f"FATAL: {msg}", file=sys.stderr)
    sys.exit(1)


def parse_dfn(path):
    """Return {field: (char_offset, token_offset, count, width, null)} and record width."""
    fields = {}
    char_off = 0
    tok_off = 0
    order = []
    for line in open(path, encoding="latin1"):
        line = line.rstrip("\r\n")
        if not line.startswith("DEFN") or "RT=COMM" in line:
            continue
        body = line.split(";", 1)[1] if ";" in line else ""
        if body.startswith("END DEFN"):
            break
        parts = body.split(":")
        name, fmt = parts[0], parts[1]
        m = re.fullmatch(r"(\d*)([AaIiFfEeDd])(\d+)(?:\.(\d+))?", fmt)
        if not m:
            die(f"unparsed DEFN format {fmt!r} for {name}")
        count = int(m.group(1) or 1)
        width = int(m.group(3))
        null = None
        for p in parts[2:]:
            if p.startswith("NULL="):
                null = p[5:].split(",")[0]
        fields[name] = (char_off, tok_off, count, width, null)
        order.append(name)
        char_off += count * width
        tok_off += count
    return fields, order, char_off, tok_off


def parse_des_ranges(path):
    ranges = {}
    keys = {"TRAVERSE LINE NUMBERS": "traverse", "REPEAT LINE NUMBERS": "repeat",
            "PRE ZERO LINE NUMBERS": "pre_zero", "POST ZERO LINE NUMBERS": "post_zero"}
    for line in open(path, encoding="latin1"):
        for k, v in keys.items():
            if line.startswith("COMM " + k + ":"):
                m = re.search(r"(\d+)\s*-\s*(\d+)\s*$", line.strip())
                ranges[v] = (int(m.group(1)), int(m.group(2)))
    if set(ranges) != set(keys.values()):
        die(f"{path}: missing line-number ranges, got {ranges}")
    return ranges


def classify(line_no, ranges):
    hits = [k for k, (lo, hi) in ranges.items() if lo <= line_no <= hi]
    if len(hits) != 1:
        die(f"Line {line_no} matches line-number classes {hits}")
    return hits[0]


def iter_records(entry_path):
    with open(entry_path, "rb") as fh:
        head = fh.read(30)
        if head[:4] != b"PK\x03\x04":
            die(f"{entry_path}: no local header")
        nl, el = struct.unpack("<HH", head[26:30])
        fh.seek(30 + nl + el)
        dec = zlib.decompressobj(-15)
        pending = b""
        while True:
            chunk = fh.read(1 << 22)
            data = dec.decompress(chunk) if chunk else dec.flush()
            pending += data
            n = len(pending) // RECORD_BYTES
            for r in range(n):
                yield pending[r * RECORD_BYTES:(r + 1) * RECORD_BYTES]
            pending = pending[n * RECORD_BYTES:]
            if not chunk:
                break
        if not dec.eof or pending:
            die(f"{entry_path}: truncated deflate stream or partial record")


def f32_minmax(arr):
    return (min(arr), max(arr)) if len(arr) else (None, None)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    a = ap.parse_args()
    dl = os.path.join(a.data_root, "downloads", DATASET_ID)
    sample_root = os.path.join(a.data_root, "samples", DATASET_ID)
    index_dir = os.path.join(a.data_root, "index", DATASET_ID)
    os.makedirs(index_dir, exist_ok=True)
    for sid, _ in SERIES:
        os.makedirs(os.path.join(sample_root, sid), exist_ok=True)

    index_rows = []
    summary = {"dataset_id": DATASET_ID, "blocks": {}}
    for block, short in BLOCKS:
        fields, order, width, ntok = parse_dfn(os.path.join(dl, f"{short}_em_dfn.txt"))
        if width != RECORD_CHARS or ntok != TOKENS_PER_ROW:
            die(f"{short}: DEFN width {width} tokens {ntok}, expected {RECORD_CHARS}/{TOKENS_PER_ROW}")
        if order[0] != "Line" or fields["Line"][0] != 0:
            die(f"{short}: first DEFN field is {order[0]}")
        layout = {}
        for _sid, fname in SERIES:
            c_off, t_off, count, w, null = fields[fname]
            if count != WINDOWS or w != 12 or null != "-999.999999":
                die(f"{short}: {fname} DEFN is {count}x{w} NULL={null}")
            if t_off != EXPECTED_TOKEN_START[fname]:
                die(f"{short}: {fname} token offset {t_off} != {EXPECTED_TOKEN_START[fname]}")
            layout[fname] = (c_off, t_off)
        null_str = "-999.999999"
        line_w = fields["Line"][3]
        ranges = parse_des_ranges(os.path.join(dl, f"{short}_em_des.txt"))
        print(f"block={block} layout={layout} ranges={ranges}")

        stats = {"records": 0, "skipped_by_class": {}, "dropped_null_rows": 0,
                 "kept_rows": 0, "samples": 0, "lines_without_valid_rows": [],
                 "values_abs_ge_16": 0, "nonincreasing_fiducial_steps": 0}
        seen_lines = set()
        cur = None  # dict for the current traverse line

        def flush(cur):
            if cur is None:
                return
            if cur["rows"] == 0:
                stats["lines_without_valid_rows"].append(cur["line"])
                return
            for sid, fname in SERIES:
                arr = cur[fname]
                if sys.byteorder != "little":
                    arr.byteswap()
                raw = arr.tobytes()
                if sys.byteorder != "little":
                    arr.byteswap()
                rel = os.path.join("samples", DATASET_ID, sid, f"{block}_L{cur['line']}.bin")
                with open(os.path.join(a.data_root, rel), "wb") as out:
                    out.write(raw)
                vmin, vmax = f32_minmax(arr)
                index_rows.append({
                    "dataset_id": DATASET_ID, "series_id": sid, "sample_path": rel,
                    "numeric_kind": "float", "bit_width": 32, "endianness": "little",
                    "element_size_bytes": 4, "sample_size_bytes": len(raw),
                    "value_count": len(arr), "float_format": "ieee754",
                    "block": block, "line": cur["line"], "fiducial_rows": cur["rows"],
                    "windows_per_row": WINDOWS, "dropped_null_rows": cur["dropped"],
                    "flights": sorted(cur["flights"]), "dates": sorted(cur["dates"]),
                    "fiducial_first": cur["fid_first"], "fiducial_last": cur["fid_last"],
                    "min": vmin, "max": vmax, "sha256": hashlib.sha256(raw).hexdigest(),
                })
            stats["samples"] += 1

        xo = layout["EMX_HPRG"][0]
        zo = layout["EMZ_HPRG"][0]
        xt = layout["EMX_HPRG"][1]
        zt = layout["EMZ_HPRG"][1]
        prev_line = None
        for rec in iter_records(os.path.join(dl, f"{short}_em_dat.zipentry")):
            stats["records"] += 1
            if rec[RECORD_CHARS:] != b"\r\n":
                die(f"{short}: record {stats['records']} not CRLF-terminated")
            row = rec[:RECORD_CHARS].decode("ascii")
            tokens = row.split()
            if len(tokens) != TOKENS_PER_ROW:
                die(f"{short}: record {stats['records']} has {len(tokens)} tokens")
            line_no = int(row[:line_w])
            if line_no != prev_line:
                if line_no in seen_lines:
                    die(f"{short}: Line {line_no} reappears non-contiguously at record {stats['records']}")
                seen_lines.add(line_no)
                if prev_line is not None and cur is not None:
                    flush(cur)
                cur = None
                cls = classify(line_no, ranges)
                if cls == "traverse":
                    cur = {"line": line_no, "rows": 0, "dropped": 0, "flights": set(),
                           "dates": set(), "fid_first": None, "fid_last": None,
                           "EMX_HPRG": array.array("f"), "EMZ_HPRG": array.array("f")}
                prev_line = line_no
            if cur is None:
                stats["skipped_by_class"][cls] = stats["skipped_by_class"].get(cls, 0) + 1
                continue
            xs = [row[xo + 12 * i:xo + 12 * (i + 1)].strip() for i in range(WINDOWS)]
            zs = [row[zo + 12 * i:zo + 12 * (i + 1)].strip() for i in range(WINDOWS)]
            if xs != tokens[xt:xt + WINDOWS] or zs != tokens[zt:zt + WINDOWS]:
                die(f"{short}: record {stats['records']} fixed-width slices disagree with tokens")
            xv = [float(s) for s in xs]
            zv = [float(s) for s in zs]
            if null_str in xs or null_str in zs or float(null_str) in xv or float(null_str) in zv:
                cur["dropped"] += 1
                stats["dropped_null_rows"] += 1
                continue
            fid = float(tokens[2])
            if cur["fid_last"] is not None and fid <= cur["fid_last"]:
                stats["nonincreasing_fiducial_steps"] += 1
            if cur["fid_first"] is None:
                cur["fid_first"] = fid
            cur["fid_last"] = fid
            cur["flights"].add(int(tokens[1]))
            cur["dates"].add(int(tokens[5]))
            cur["EMX_HPRG"].extend(xv)
            cur["EMZ_HPRG"].extend(zv)
            stats["values_abs_ge_16"] += sum(1 for v in xv + zv if abs(v) >= 16.0)
            cur["rows"] += 1
            stats["kept_rows"] += 1
        flush(cur)
        summary["blocks"][block] = stats
        print(f"block={block} " + json.dumps(stats, sort_keys=True))

    index_rows.sort(key=lambda r: (r["series_id"], r["block"], r["line"]))
    tmp = os.path.join(index_dir, "samples.jsonl.tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    os.replace(tmp, os.path.join(index_dir, "samples.jsonl"))
    per_series = {}
    for r in index_rows:
        s = per_series.setdefault(r["series_id"], {"sample_count": 0, "total_size_bytes": 0, "value_count": 0})
        s["sample_count"] += 1
        s["total_size_bytes"] += r["sample_size_bytes"]
        s["value_count"] += r["value_count"]
    sizes = sorted(r["value_count"] for r in index_rows)
    summary["series"] = per_series
    summary["median_value_count"] = sizes[len(sizes) // 2] if sizes else 0
    summary["total_samples"] = len(index_rows)
    summary["total_size_bytes"] = sum(r["sample_size_bytes"] for r in index_rows)
    with open(os.path.join(index_dir, "build_summary.json"), "w", encoding="utf-8") as fh:
        json.dump(summary, fh, indent=2, sort_keys=True)
    print(json.dumps({k: summary[k] for k in ("series", "median_value_count", "total_samples", "total_size_bytes")}, sort_keys=True))


if __name__ == "__main__":
    main()
