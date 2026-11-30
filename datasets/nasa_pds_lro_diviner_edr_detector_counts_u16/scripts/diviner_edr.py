#!/usr/bin/env python3
"""LRO Diviner EDR (LRO-L-DLRE-2-EDR-V1.0) parser: pure standard library.

The hourly YYYYMMDDHH_EDR.TAB is a PDS3 FIXED_LENGTH ASCII table described by
DLRE_EDR.FMT: RECORD_BYTES = 2656 (CRLF terminated), a 4-record text HEADER
(three '#' comment lines plus a column-heading line starting with 'Q,'), then
ROWS table records of 283 comma-separated, space-aligned columns. Columns 95..283
are the 189 thermopile detector counts A1_01..A6_21, B1_01..B3_21 (ASCII_INTEGER,
5 bytes each, START_BYTE 1334 + 7*k).

This module locates every column by NAME/START_BYTE/BYTES taken from the
format file (never by "last 189 fields"). Kept rows: Q == '0' (good data).
For kept rows every detector field must be a plain non-negative decimal
integer in 0..65535 (no -9999, no blanks): anything else is fatal. Rows with
Q in 2..9 (bad data per the format file) are dropped and counted. Any other Q
character inside the table is fatal.

Subcommands: self-test, check-fmt, check-label, check-tab, build.
"""
import argparse
import hashlib
import json
import os
import re
import struct
import sys

RECORD_BYTES = 2656
N_COLUMNS = 283
CHANNELS = ["A1", "A2", "A3", "A4", "A5", "A6", "B1", "B2", "B3"]
DETECTORS_PER_CHANNEL = 21
DETECTOR_NAMES = [f"{c}_{d:02d}" for c in CHANNELS for d in range(1, DETECTORS_PER_CHANNEL + 1)]
N_DET = len(DETECTOR_NAMES)  # 189
DATA_SET_ID = "LRO-L-DLRE-2-EDR-V1.0"
_INT_RE = re.compile(rb"^ *[0-9]+$")
_SCLK_RE = re.compile(rb"^ *[0-9]+\.[0-9]+$")


def die(msg):
    print(f"FATAL: {msg}", file=sys.stderr)
    sys.exit(1)


# ----------------------------------------------------------------- format file
def parse_fmt_text(text):
    cols = []
    for blk in re.findall(r"^\s*OBJECT\s*=\s*COLUMN\s*$(.*?)^\s*END_OBJECT\s*=\s*COLUMN\s*$", text, re.S | re.M):
        d = {}
        for key in ("COLUMN_NUMBER", "NAME", "DATA_TYPE", "START_BYTE", "BYTES"):
            m = re.search(r"^\s*" + key + r"\s*=\s*(\S+)", blk, re.M)
            if not m:
                raise ValueError(f"column block without {key}")
            d[key] = m.group(1)
        cols.append({
            "number": int(d["COLUMN_NUMBER"]),
            "name": d["NAME"],
            "type": d["DATA_TYPE"],
            "start": int(d["START_BYTE"]),
            "bytes": int(d["BYTES"]),
        })
    return cols


def load_layout(fmt_path):
    """Return (q_slice, sclk_slice, detector_slices) from the format file,
    after checking the structure the recipe depends on."""
    with open(fmt_path, "r", encoding="ascii") as fh:
        cols = parse_fmt_text(fh.read())
    if len(cols) != N_COLUMNS:
        raise ValueError(f"format file has {len(cols)} columns, expected {N_COLUMNS}")
    if [c["number"] for c in cols] != list(range(1, N_COLUMNS + 1)):
        raise ValueError("COLUMN_NUMBER sequence is not 1..283")
    by_name = {c["name"]: c for c in cols}
    for name in ("Q", "SCLK", *DETECTOR_NAMES):
        if name not in by_name:
            raise ValueError(f"format file lacks column {name}")
    q, sclk = by_name["Q"], by_name["SCLK"]
    if (q["start"], q["bytes"], q["type"]) != (1, 1, "ASCII_INTEGER"):
        raise ValueError(f"unexpected Q column {q}")
    if sclk["type"] != "ASCII_REAL":
        raise ValueError(f"unexpected SCLK column {sclk}")
    dets = []
    prev_end = 0
    for name in DETECTOR_NAMES:
        c = by_name[name]
        if c["type"] != "ASCII_INTEGER" or c["bytes"] != 5:
            raise ValueError(f"detector column {name} is {c['type']}/{c['bytes']} bytes")
        if c["start"] <= prev_end:
            raise ValueError(f"detector column {name} overlaps or is out of order")
        prev_end = c["start"] + c["bytes"] - 1
        dets.append((c["start"] - 1, c["start"] - 1 + c["bytes"]))
    if prev_end + 2 != RECORD_BYTES:
        raise ValueError(f"last detector ends at byte {prev_end}, expected {RECORD_BYTES - 2} before CRLF")
    return (q["start"] - 1, q["start"]), (sclk["start"] - 1, sclk["start"] - 1 + sclk["bytes"]), dets


# ----------------------------------------------------------------- PDS3 label
def parse_label(path):
    with open(path, "r", encoding="ascii", errors="strict") as fh:
        text = fh.read()
    out = {}

    def get(key, obj=None):
        scope = text
        if obj:
            m = re.search(r"^\s*OBJECT\s*=\s*" + obj + r"\s*$(.*?)^\s*END_OBJECT\s*=\s*" + obj, text, re.S | re.M)
            if not m:
                raise ValueError(f"label lacks OBJECT {obj}")
            scope = m.group(1)
        m = re.search(r"^\s*" + re.escape(key) + r"\s*=\s*(.+?)\s*$", scope, re.M)
        if not m:
            raise ValueError(f"label lacks {key}")
        return m.group(1).strip().strip('"')

    out["record_bytes"] = int(get("RECORD_BYTES"))
    out["file_records"] = int(get("FILE_RECORDS"))
    out["data_set_id"] = get("DATA_SET_ID")
    out["product_id"] = get("PRODUCT_ID")
    out["start_time"] = get("START_TIME")
    out["stop_time"] = get("STOP_TIME")
    out["header_bytes"] = int(get("BYTES", "HEADER"))
    out["row_bytes"] = int(get("ROW_BYTES", "TABLE"))
    out["rows"] = int(get("ROWS", "TABLE"))
    out["columns"] = int(get("COLUMNS", "TABLE"))
    out["structure"] = get("^STRUCTURE", "TABLE")
    m = re.search(r"^\s*\^TABLE\s*=\s*\(\s*\"([^\"]+)\"\s*,\s*(\d+)\s*\)", text, re.M)
    if not m:
        raise ValueError("label lacks ^TABLE pointer")
    out["table_file"], out["table_record"] = m.group(1), int(m.group(2))
    return out


def check_label_dict(lab, product):
    want_name = f"{product}_EDR.TAB"
    problems = []
    if lab["data_set_id"] != DATA_SET_ID:
        problems.append(f"DATA_SET_ID {lab['data_set_id']}")
    if lab["product_id"].upper() != want_name or lab["table_file"].upper() != want_name:
        problems.append(f"PRODUCT_ID/^TABLE {lab['product_id']}/{lab['table_file']} != {want_name}")
    if lab["record_bytes"] != RECORD_BYTES or lab["row_bytes"] != RECORD_BYTES:
        problems.append(f"RECORD_BYTES/ROW_BYTES {lab['record_bytes']}/{lab['row_bytes']}")
    if lab["columns"] != N_COLUMNS:
        problems.append(f"COLUMNS {lab['columns']}")
    if lab["structure"].upper() != "DLRE_EDR.FMT":
        problems.append(f"^STRUCTURE {lab['structure']}")
    hdr_records = lab["header_bytes"] // RECORD_BYTES
    if lab["header_bytes"] % RECORD_BYTES or lab["table_record"] != hdr_records + 1:
        problems.append(f"HEADER BYTES {lab['header_bytes']} vs ^TABLE record {lab['table_record']}")
    if lab["file_records"] != hdr_records + lab["rows"]:
        problems.append(f"FILE_RECORDS {lab['file_records']} != header {hdr_records} + ROWS {lab['rows']}")
    if problems:
        raise ValueError("; ".join(problems))
    return hdr_records


# ----------------------------------------------------------------- table decode
def decode_tab(tab_path, layout, lab, product):
    """Yield (sclk_bytes, detector_values_tuple) for every Q=='0' row.

    Returns via StopIteration value a stats dict (use run_decode)."""
    (q0, q1), (s0, s1), dets = layout
    hdr_records = check_label_dict(lab, product)
    size = os.path.getsize(tab_path)
    if size != lab["file_records"] * RECORD_BYTES:
        raise ValueError(f"{tab_path}: {size} bytes != FILE_RECORDS*RECORD_BYTES {lab['file_records'] * RECORD_BYTES}")
    stats = {"rows": 0, "kept": 0, "dropped_bad_q": 0}
    with open(tab_path, "rb") as fh:
        for i in range(hdr_records):
            rec = fh.read(RECORD_BYTES)
            if len(rec) != RECORD_BYTES or not rec.endswith(b"\r\n"):
                raise ValueError(f"header record {i} malformed")
            if i < hdr_records - 1:
                if not rec.startswith(b"#"):
                    raise ValueError(f"header record {i} is not a '#' comment")
            else:
                if not rec.startswith(b"Q,"):
                    raise ValueError("last header record is not the column-heading line")
                for name, (a, b) in zip(DETECTOR_NAMES, dets):
                    if rec[a:b].strip().decode("ascii") != name:
                        raise ValueError(f"column heading at bytes {a + 1}-{b} is {rec[a:b]!r}, expected {name}")
                    if rec[b:b + 1] not in (b",", b"\r"):
                        raise ValueError(f"no separator after heading {name}")
        unpack_ok = _INT_RE.match
        for r in range(lab["rows"]):
            rec = fh.read(RECORD_BYTES)
            if len(rec) != RECORD_BYTES or rec[-2:] != b"\r\n":
                raise ValueError(f"table row {r}: truncated or not CRLF terminated")
            stats["rows"] += 1
            q = rec[q0:q1]
            if q != b"0":
                if q in (b"2", b"3", b"4", b"5", b"6", b"7", b"8", b"9"):
                    stats["dropped_bad_q"] += 1
                    continue
                raise ValueError(f"table row {r}: unexpected Q {q!r}")
            vals = []
            for a, b in dets:
                f = rec[a:b]
                if not unpack_ok(f):
                    raise ValueError(f"table row {r}: detector field {f!r} at byte {a + 1} is not a non-negative integer")
                v = int(f)
                if v > 65535:
                    raise ValueError(f"table row {r}: detector value {v} exceeds uint16")
                vals.append(v)
            sclk = rec[s0:s1]
            if not _SCLK_RE.match(sclk):
                raise ValueError(f"table row {r}: SCLK {sclk!r} malformed")
            stats["kept"] += 1
            yield sclk, vals
        if fh.read(1):
            raise ValueError("trailing bytes after the last table row")
    return stats


def run_decode(tab_path, layout, lab, product, on_row):
    gen = decode_tab(tab_path, layout, lab, product)
    while True:
        try:
            sclk, vals = next(gen)
        except StopIteration as stop:
            return stop.value
        on_row(sclk, vals)


# ----------------------------------------------------------------- sources
def read_sources(path):
    rows = []
    with open(path, "r", encoding="ascii") as fh:
        header = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            if not line.strip():
                continue
            rows.append(dict(zip(header, line.rstrip("\n").split("\t"))))
    return rows


def source_for(sources, product):
    for s in sources:
        if s["product"] == product:
            return s
    die(f"{product} not pinned in sources.tsv")


# ----------------------------------------------------------------- commands
def cmd_check_fmt(a):
    try:
        load_layout(a.fmt)
    except ValueError as e:
        die(f"format file: {e}")
    print(f"fmt=ok columns={N_COLUMNS} detectors={N_DET}")


def cmd_check_label(a):
    src = source_for(read_sources(a.sources), a.product)
    try:
        lab = parse_label(a.label)
        check_label_dict(lab, a.product)
    except ValueError as e:
        die(f"{a.label}: {e}")
    if str(lab["rows"]) != src["rows"] or str(lab["file_records"] * RECORD_BYTES) != src["tab_bytes"]:
        die(f"{a.label}: ROWS/size {lab['rows']}/{lab['file_records'] * RECORD_BYTES} differ from pin {src['rows']}/{src['tab_bytes']}")
    print(f"label=ok product={a.product} rows={lab['rows']} start={lab['start_time']}")


def cmd_check_tab(a):
    src = source_for(read_sources(a.sources), a.product)
    if str(os.path.getsize(a.tab)) != src["tab_bytes"]:
        die(f"{a.tab}: size {os.path.getsize(a.tab)} != pinned {src['tab_bytes']}")
    h = hashlib.md5()
    with open(a.tab, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 22), b""):
            h.update(chunk)
    if h.hexdigest() != src["tab_md5"].lower():
        die(f"{a.tab}: MD5 {h.hexdigest()} != pinned {src['tab_md5']}")
    try:
        layout = load_layout(a.fmt)
        lab = parse_label(a.label)
        lo, hi = [65535] * N_DET, [0] * N_DET

        def on_row(_s, vals):
            for k, v in enumerate(vals):
                if v < lo[k]:
                    lo[k] = v
                if v > hi[k]:
                    hi[k] = v
        stats = run_decode(a.tab, layout, lab, a.product, on_row)
    except ValueError as e:
        die(f"{a.tab}: {e}")
    if stats["kept"] < 1000:
        die(f"{a.tab}: only {stats['kept']} good rows")
    flat = sum(1 for k in range(N_DET) if lo[k] == hi[k])
    if flat == N_DET:
        die(f"{a.tab}: every detector column is constant")
    print(f"tab=ok product={a.product} rows={stats['rows']} kept={stats['kept']} dropped_bad_q={stats['dropped_bad_q']} "
          f"min={min(lo)} max={max(hi)} constant_detectors={flat}")


def cmd_build(a):
    sources = read_sources(a.sources)
    layout = load_layout(a.fmt)
    det_dir = os.path.join(a.data_root, "samples", a.dataset_id, "detector_counts_u16")
    aux_dir = os.path.join(a.data_root, "samples", a.dataset_id, "sclk_f64")
    os.makedirs(det_dir, exist_ok=True)
    os.makedirs(aux_dir, exist_ok=True)
    index_rows = []
    totals = {"det_bytes": 0, "aux_bytes": 0, "kept": 0, "dropped": 0}
    pack_row = struct.Struct("<%dH" % N_DET).pack
    pack_d = struct.Struct("<d").pack
    for src in sources:
        product = src["product"]
        tab = os.path.join(a.download_dir, src["rel_dir"], f"{product}_edr.tab")
        lbl = os.path.join(a.download_dir, src["rel_dir"], f"{product}_edr.lbl")
        lab = parse_label(lbl)
        det_rel = f"samples/{a.dataset_id}/detector_counts_u16/{product}.u16"
        aux_rel = f"samples/{a.dataset_id}/sclk_f64/{product}.f64"
        det_tmp = os.path.join(a.data_root, det_rel + ".tmp")
        aux_tmp = os.path.join(a.data_root, aux_rel + ".tmp")
        lo, hi = [65535] * N_DET, [0] * N_DET
        levels = [set() for _ in CHANNELS]
        with open(det_tmp, "wb") as fd, open(aux_tmp, "wb") as fa:
            def on_row(sclk, vals):
                fd.write(pack_row(*vals))
                fa.write(pack_d(float(sclk)))
                for k, v in enumerate(vals):
                    if v < lo[k]:
                        lo[k] = v
                    if v > hi[k]:
                        hi[k] = v
                for c in range(len(CHANNELS)):
                    levels[c].update(vals[c * DETECTORS_PER_CHANNEL:(c + 1) * DETECTORS_PER_CHANNEL])
            try:
                stats = run_decode(tab, layout, lab, product, on_row)
            except ValueError as e:
                die(f"{tab}: {e}")
        if stats["kept"] < 1000:
            die(f"{product}: only {stats['kept']} good rows")
        os.replace(det_tmp, os.path.join(a.data_root, det_rel))
        os.replace(aux_tmp, os.path.join(a.data_root, aux_rel))
        n = stats["kept"]
        det_bytes = n * N_DET * 2
        per_channel = {CHANNELS[c]: {"min": min(lo[c * 21:(c + 1) * 21]), "max": max(hi[c * 21:(c + 1) * 21]),
                                     "distinct_levels": len(levels[c])} for c in range(len(CHANNELS))}
        common = {"dataset_id": a.dataset_id, "endianness": "little", "source_product": f"{product}_EDR.TAB",
                  "source_rel_dir": src["rel_dir"], "start_time": lab["start_time"], "stop_time": lab["stop_time"],
                  "table_rows": stats["rows"], "dropped_bad_q_rows": stats["dropped_bad_q"]}
        index_rows.append(dict(common, series_id="detector_counts_u16", sample_path=det_rel, numeric_kind="uint",
                               bit_width=16, element_size_bytes=2, sample_size_bytes=det_bytes, value_count=n * N_DET,
                               shape=[n, N_DET], axes=["sounding", "detector"], min=min(lo), max=max(hi),
                               constant_detectors=sum(1 for k in range(N_DET) if lo[k] == hi[k]),
                               per_channel=per_channel, role="primary"))
        index_rows.append(dict(common, series_id="sclk_f64", sample_path=aux_rel, numeric_kind="float",
                               bit_width=64, element_size_bytes=8, sample_size_bytes=n * 8, value_count=n,
                               shape=[n], axes=["sounding"], role="auxiliary"))
        totals["det_bytes"] += det_bytes
        totals["aux_bytes"] += n * 8
        totals["kept"] += n
        totals["dropped"] += stats["dropped_bad_q"]
        print(f"built {product} soundings={n} dropped_bad_q={stats['dropped_bad_q']} bytes={det_bytes} "
              f"min={min(lo)} max={max(hi)} levels=" + ",".join(f"{k}:{v['distinct_levels']}" for k, v in per_channel.items()),
              flush=True)
    idx_dir = os.path.join(a.data_root, "index", a.dataset_id)
    os.makedirs(idx_dir, exist_ok=True)
    tmp = os.path.join(idx_dir, "samples.jsonl.tmp")
    with open(tmp, "w", encoding="ascii") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(tmp, os.path.join(idx_dir, "samples.jsonl"))
    print(f"build_totals samples={len(sources)} soundings={totals['kept']} dropped_bad_q={totals['dropped']} "
          f"primary_bytes={totals['det_bytes']} primary_values={totals['det_bytes'] // 2} aux_bytes={totals['aux_bytes']}")


# ----------------------------------------------------------------- self-test
def _synthetic(tmpdir):
    """Build a tiny fmt/label/tab triple that mimics the real layout."""
    names = ["Q", "DATE", "UTC", "SCLK"] + [f"HK_{i:02d}" for i in range(5, 95)] + DETECTOR_NAMES
    # widths: Q=1, DATE=13, UTC=14, SCLK=14, 90 housekeeping cols of varying width, detectors 5
    widths = [1, 13, 14, 14] + [5 + (i % 4) for i in range(90)] + [5] * N_DET
    # place columns: col k starts at start_k; separator ", " (2 bytes) between columns
    starts, pos = [], 1
    for w in widths:
        starts.append(pos)
        pos += w + 2
    # shift so the last detector ends at RECORD_BYTES-2: pad housekeeping col 94
    deficit = (RECORD_BYTES - 2) - (starts[-1] + 4)
    widths[93] += deficit
    starts, pos = [], 1
    for w in widths:
        starts.append(pos)
        pos += w + 2
    assert starts[-1] + 4 == RECORD_BYTES - 2
    fmt_lines = []
    for k, (n, w, s) in enumerate(zip(names, widths, starts), 1):
        typ = "ASCII_REAL" if n == "SCLK" else ("CHARACTER" if n in ("DATE", "UTC") else "ASCII_INTEGER")
        fmt_lines += ["", "OBJECT                 = COLUMN", f"  COLUMN_NUMBER        = {k}", f"  NAME                 = {n}",
                      f"  DATA_TYPE            = {typ}", f"  START_BYTE           = {s}", f"  BYTES                = {w}",
                      '  DESCRIPTION          = "synthetic"', "END_OBJECT             = COLUMN"]
    fmt = os.path.join(tmpdir, "dlre_edr.fmt")
    with open(fmt, "w") as fh:
        fh.write("\r\n".join(fmt_lines) + "\r\n")

    def record(fields):
        buf = bytearray(b" " * RECORD_BYTES)
        for f, w, s in zip(fields, widths, starts):
            fb = f.encode().rjust(w)
            assert len(fb) == w, (f, w)
            buf[s - 1:s - 1 + w] = fb
            if s - 1 + w < RECORD_BYTES - 2:
                buf[s - 1 + w] = ord(",")
        buf[-2:] = b"\r\n"
        return bytes(buf)

    rows, expect = [], []
    import random
    rng = random.Random(7)
    for r in range(1200):
        q = "3" if r % 97 == 5 else "0"
        vals = [rng.randrange(0, 65536) if r == 0 else 20000 + 300 * (k // 21) + rng.randrange(0, 500) for k in range(N_DET)]
        if q == "3":
            vals = [0] * N_DET
        sclk = f"{347068800.739 + 0.128 * r:.3f}"
        fields = [q, '"01-Jan-2012"', '"00:00:00.785"', sclk] + ["-9999"] * 90 + [str(v) for v in vals]
        if q == "3":
            fields[-1] = "-9999"  # bad rows may carry sentinels; they are dropped
        rows.append(record(fields))
        if q == "0":
            expect.append((sclk, vals))
    head = [record(["#"] + [""] * (len(widths) - 1))[:1] + b" comment" + b" " * (RECORD_BYTES - 11) + b"\r\n" for _ in range(3)]
    heading = record(["Q"] + names[1:])
    head.append(heading)
    tab = os.path.join(tmpdir, "2012010100_edr.tab")
    with open(tab, "wb") as fh:
        fh.write(b"".join(head) + b"".join(rows))
    lbl = os.path.join(tmpdir, "2012010100_edr.lbl")
    with open(lbl, "w") as fh:
        fh.write(f"""PDS_VERSION_ID = PDS3
RECORD_TYPE                  = FIXED_LENGTH
RECORD_BYTES                 = {RECORD_BYTES}
FILE_RECORDS                 = {4 + len(rows)}
^HEADER                      = ("2012010100_EDR.TAB", 1)
^TABLE                       = ("2012010100_EDR.TAB", 5)
DATA_SET_ID                  = "{DATA_SET_ID}"
PRODUCT_ID                   = "2012010100_EDR.TAB"
START_TIME                   = 2012-01-01T00:00:00.785
STOP_TIME                    = 2012-01-01T01:00:01.099
OBJECT                       = HEADER
  BYTES                      = {4 * RECORD_BYTES}
  HEADER_TYPE                = "TEXT"
END_OBJECT                   = HEADER
OBJECT                       = TABLE
  INTERCHANGE_FORMAT         = ASCII
  ROW_BYTES                  = {RECORD_BYTES}
  ROWS                       = {len(rows)}
  COLUMNS                    = {N_COLUMNS}
  ^STRUCTURE                 = "DLRE_EDR.FMT"
END_OBJECT                   = TABLE
END
""")
    return fmt, lbl, tab, expect, rows, head, widths, starts


def cmd_self_test(_a):
    import tempfile
    with tempfile.TemporaryDirectory(prefix="diviner_selftest_") as td:
        fmt, lbl, tab, expect, rows, head, widths, starts = _synthetic(td)
        layout = load_layout(fmt)
        lab = parse_label(lbl)
        got = []
        stats = run_decode(tab, layout, lab, "2012010100", lambda s, v: got.append((s.strip().decode(), v)))
        assert got == expect, "decoded rows differ from the synthetic truth"
        assert stats["kept"] == len(expect) and stats["dropped_bad_q"] == len(rows) - len(expect), stats
        # A -9999 in a good row must be fatal.
        bad = bytearray(rows[1])
        a = starts[-1] - 1
        bad[a:a + 5] = b"-9999"
        with open(tab, "wb") as fh:
            fh.write(b"".join(head) + bytes(bad) + b"".join(rows[1:]))
        try:
            run_decode(tab, layout, lab, "2012010100", lambda s, v: None)
            raise AssertionError("-9999 in a good row was accepted")
        except ValueError:
            pass
        # A value above 65535 must be fatal.
        bad[a:a + 5] = b"70000"
        with open(tab, "wb") as fh:
            fh.write(b"".join(head) + bytes(bad) + b"".join(rows[1:]))
        try:
            run_decode(tab, layout, lab, "2012010100", lambda s, v: None)
            raise AssertionError("70000 was accepted")
        except ValueError:
            pass
    print(f"self-test=ok rows={len(rows)} kept={len(expect)}")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("self-test")
    s = sub.add_parser("check-fmt")
    s.add_argument("--fmt", required=True)
    s = sub.add_parser("check-label")
    s.add_argument("--sources", required=True)
    s.add_argument("--product", required=True)
    s.add_argument("--label", required=True)
    s = sub.add_parser("check-tab")
    for k in ("sources", "product", "fmt", "label", "tab"):
        s.add_argument("--" + k, required=True)
    s = sub.add_parser("build")
    for k in ("sources", "fmt", "download-dir", "data-root", "dataset-id"):
        s.add_argument("--" + k, required=True)
    a = p.parse_args()
    {"self-test": cmd_self_test, "check-fmt": cmd_check_fmt, "check-label": cmd_check_label,
     "check-tab": cmd_check_tab, "build": cmd_build}[a.cmd](a)


if __name__ == "__main__":
    main()
