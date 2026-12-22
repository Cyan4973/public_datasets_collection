#!/usr/bin/env python3
"""IRS SOI annual extract of tax-exempt organization financial data, full
Form 990 filers -> per-return totrevenue and totassetsend (whole US dollars)
as signed int64 little-endian, one sample per annual extract file per column.

Subcommands:
  cd-entry      parse a range-fetched zip tail, print the member entry (discover.sh)
  validate-zip  structural / semantic check of one downloaded zip (download.sh)
  build         one int64 sample per annual extract per series + samples.jsonl
  verify        independent re-derivation (second parser) and checks
  selftest      run both parsers on synthetic zips (both layouts, edge cases)

Two upstream layouts, both keyed by header name (case-insensitive):
  dat  (2012-2017): single-space separated text, CRLF, no BOM.  Split on ONE
       space byte only, so an empty field (seen as a trailing empty field in
       2014) keeps its slot instead of shifting columns.
  csv  (2018-2025): comma CSV, CRLF, optional UTF-8 BOM, rare quoted fields
       (e.g. '","' in 2020).

Pure standard library. Run with `python3 -I`.
"""
import argparse
import array
import csv
import hashlib
import io
import json
import os
import re
import struct
import sys
import tempfile
import zipfile
import zlib
from collections import Counter

DATASET_ID = "irs_soi_eo_extract990_total_revenue_assets_usd_i64"
# series_id -> source column (lower-case header name)
SERIES = {
    "eo990_total_revenue_usd_i64": "totrevenue",
    "eo990_total_assets_eoy_usd_i64": "totassetsend",
}
FIRST_YEAR, LAST_YEAR = 2012, 2025
EXPECTED_YEARS = list(range(FIRST_YEAR, LAST_YEAR + 1))
BOM = b"\xef\xbb\xbf"
INT_RE = re.compile(rb"^-?[0-9]+$")
# Spreadsheet-style scientific notation with a truncated mantissa, e.g.
# b'1.00652E+11' (2021-2025 totassetsend, one cell per file: the largest
# filer). The exact dollar value is unrecoverable, so the cell is dropped as
# missing (never rounded/coerced), counted as lossy_exponent, and more than
# MAX_LOSSY_EXPONENT_PER_FILE such cells per column per file is fatal. Every
# other non-integer token stays fatal.
LOSSY_EXP_RE = re.compile(rb"^-?[0-9]\.[0-9]{1,8}[Ee][+][0-9]{1,2}$")
LOSSY = object()
MAX_LOSSY_EXPONENT_PER_FILE = 2
INT64_MIN, INT64_MAX = -(1 << 63), (1 << 63) - 1
# Fatal thresholds, per annual file. (Any row whose field count differs
# from the header is fatal outright, in both parsers.)
MAX_MISSING_FRAC = 0.01               # blank cells per column
MIN_DATA_ROWS = 100_000               # an annual full-990 extract has ~0.3-0.4M returns
MIN_VALUES_PER_SAMPLE = 1000
MIN_DISTINCT_PER_SAMPLE = 500
MAX_TOP_FILL = 0.5
CHUNK = 1 << 20


class Fatal(Exception):
    pass


def die(msg):
    raise Fatal(msg)


def read_resources(path):
    lines = open(path, encoding="utf-8").read().splitlines()
    hdr = lines[0].split("\t")
    rows = []
    for ln in lines[1:]:
        if not ln.strip():
            continue
        f = ln.split("\t")
        if len(f) == len(hdr) - 1:  # trailing empty sha256 column
            f.append("")
        if len(f) != len(hdr):
            die(f"resources.tsv malformed line: {ln!r}")
        r = dict(zip(hdr, f))
        if r["sha256"] == "-":      # explicit "not yet pinned" placeholder
            r["sha256"] = ""
        r["year"] = int(r["year"])
        for k in ("size_bytes", "member_uncompressed_bytes", "member_compressed_bytes"):
            r[k] = int(r[k])
        r["zip_name"] = r["url"].rsplit("/", 1)[1]
        yy = f"{r['year'] % 100:02d}"
        if not (r["zip_name"].startswith(yy) and "990" in r["zip_name"]
                and "ez" not in r["zip_name"].lower() and "pf" not in r["zip_name"].lower()):
            die(f"{r['year']}: unexpected zip name {r['zip_name']}")
        if r["layout"] not in ("dat", "csv") or not r["member"].endswith("." + r["layout"]):
            die(f"{r['year']}: layout {r['layout']} inconsistent with member {r['member']}")
        rows.append(r)
    if [r["year"] for r in rows] != EXPECTED_YEARS:
        die(f"resources.tsv years {[r['year'] for r in rows]} != {EXPECTED_YEARS}")
    return rows


def file_sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(CHUNK), b""):
            h.update(chunk)
    return h.hexdigest()


def require_sha_pin(path, res, label):
    """Build and verify only run on zips whose exact bytes are sha256-pinned
    in resources.tsv (fill once with `pin-sha256` after the first validated
    download; afterwards upstream re-issues are detected and fatal)."""
    if not re.fullmatch(r"[0-9a-f]{64}", res["sha256"]):
        die(f"{label}: resources.tsv has no sha256 pin for {res['zip_name']}; run "
            f"`eo990.py pin-sha256` on the validated download first")
    got = file_sha256(path)
    if got != res["sha256"]:
        die(f"{label}: {res['zip_name']} sha256 {got} != pinned {res['sha256']} (upstream drift)")
    return got


def classify(tok):
    """tok already stripped of surrounding blanks. Returns int value or None
    (blank). Any non-integer token is fatal (no coercion)."""
    if tok == b"":
        return None
    if not INT_RE.match(tok):
        if LOSSY_EXP_RE.match(tok):
            return LOSSY
        die(f"non-integer token {tok[:40]!r}")
    v = int(tok)
    if not (INT64_MIN <= v <= INT64_MAX):
        die(f"token out of int64 range {tok[:40]!r}")
    return v


def header_columns(raw_header, layout):
    h = raw_header
    if h.startswith(BOM):
        h = h[len(BOM):]
    h = h.rstrip(b"\r\n")
    if layout == "dat":
        if b"," in h or b"\t" in h:
            die("dat header contains comma/tab")
        cols = h.split(b" ")
    else:
        if b"," not in h:
            die("csv header has no comma")
        cols = h.split(b",")
    cols = [c.strip().strip(b'"').decode("ascii").lower() for c in cols]
    for c in SERIES.values():
        if cols.count(c) != 1:
            die(f"header has {cols.count(c)} '{c}' columns")
    if "ein" not in cols:
        die("header lacks ein")
    return cols


# --------------------------------------------------------------------------
# Build parser: zipfile streaming; dat = bytes split(b' '); csv = csv module.
# --------------------------------------------------------------------------
def check_pin_zipfile(zf, res):
    names = zf.namelist()
    if names != [res["member"]]:
        die(f"{res['year']}: zip members {names} != pinned [{res['member']}]")
    info = zf.getinfo(res["member"])
    if (f"{info.CRC:08x}" != res["member_crc32"] or info.file_size != res["member_uncompressed_bytes"]
            or info.compress_size != res["member_compressed_bytes"]):
        die(f"{res['year']}: member CRC/sizes {info.CRC:08x}/{info.file_size}/{info.compress_size} differ from pin")
    return info


def iter_rows_build(fh, layout):
    """Yields (header_cols, None) once, then (line_no, fields-as-bytes-list)."""
    first = fh.readline()
    cols = header_columns(first, layout)
    yield cols, None
    if layout == "dat":
        n = 1
        for line in fh:
            n += 1
            if line.endswith(b"\n"):
                line = line[:-1]
            if line.endswith(b"\r"):
                line = line[:-1]
            yield n, line.split(b" ")
    else:
        text = io.TextIOWrapper(fh, encoding="latin-1", newline="")
        rd = csv.reader(text, strict=True)
        for fields in rd:
            yield rd.line_num + 1, [f.encode("latin-1") for f in fields]


def parse_file_build(fh, layout, label):
    it = iter_rows_build(fh, layout)
    cols, _ = next(it)
    idx = {sid: cols.index(c) for sid, c in SERIES.items()}
    ncol = len(cols)
    vals = {sid: array.array("q") for sid in SERIES}
    st = Counter()
    rej_examples = []
    for line_no, f in it:
        if not f or (len(f) == 1 and f[0].strip(b" \t") in (b"", b"\x1a")):
            st["blank_lines"] += 1
            continue
        if len(f) != ncol:
            die(f"{label} line {line_no}: {len(f)} fields != header {ncol} (field-count mismatch is fatal)")
        st["data_rows"] += 1
        for sid, i in idx.items():
            try:
                v = classify(f[i].strip(b" \t"))
            except Fatal as e:
                die(f"{label} line {line_no} column {SERIES[sid]}: {e}")
            if v is None:
                st[f"missing:{sid}"] += 1
            elif v is LOSSY:
                st[f"lossy_exponent:{sid}"] += 1
                rej_examples.append({"series": sid, "line": line_no, "token": f[i].strip(b" \t").decode("ascii")})
            else:
                vals[sid].append(v)
    return cols, vals, st, rej_examples


def check_thresholds(label, st):
    rows = st["data_rows"]
    if rows < MIN_DATA_ROWS:
        die(f"{label}: only {rows} data rows (< {MIN_DATA_ROWS})")
    for sid in SERIES:
        if st[f"missing:{sid}"] > MAX_MISSING_FRAC * rows:
            die(f"{label}: {st[f'missing:{sid}']} blank {SERIES[sid]} cells > {MAX_MISSING_FRAC:%} of {rows} rows")
        if st[f"lossy_exponent:{sid}"] > MAX_LOSSY_EXPONENT_PER_FILE:
            die(f"{label}: {st[f'lossy_exponent:{sid}']} exponent-notation {SERIES[sid]} cells "
                f"> {MAX_LOSSY_EXPONENT_PER_FILE} per file")


def sample_stats(a):
    n = len(a)
    s = sorted(a)
    c = Counter(a)
    top_val, top_n = c.most_common(1)[0]
    raw = a.tobytes() if sys.byteorder == "little" else _swapped(a)
    return {
        "value_count": n,
        "min": s[0], "max": s[-1], "median": s[n // 2],
        "distinct": len(c), "top_value": top_val, "top_fill": round(top_n / n, 6),
        "negatives": sum(1 for v in a if v < 0),
        "zeros": c.get(0, 0),
        "ge_2_31": sum(1 for v in a if v >= (1 << 31)),
        "ge_2_32": sum(1 for v in a if v >= (1 << 32)),
        "lt_neg_2_31": sum(1 for v in a if v < -(1 << 31)),
        "nonzero_mult_1000": sum(1 for v in a if v != 0 and v % 1000 == 0),
        "sha256": hashlib.sha256(raw).hexdigest(),
    }


def _swapped(a):
    b = array.array("q", a)
    b.byteswap()
    return b.tobytes()


def le_bytes(a):
    return a.tobytes() if sys.byteorder == "little" else _swapped(a)


def sample_name(res):
    return f"irs_eo990_extract_{res['year']}.bin"


def cmd_build(args):
    resources = read_resources(args.resources)
    data_root = os.path.abspath(args.data_root)
    os.makedirs(os.path.dirname(args.index), exist_ok=True)
    os.makedirs(os.path.dirname(args.stats), exist_ok=True)
    index_rows, all_stats = [], {}
    for res in resources:
        label = f"{res['year']} {res['member']}"
        zp = os.path.join(args.downloads, res["zip_name"])
        if not os.path.isfile(zp) or os.path.getsize(zp) != res["size_bytes"]:
            die(f"{label}: missing or wrong-size local zip {zp} (run download.sh)")
        require_sha_pin(zp, res, label)
        with zipfile.ZipFile(zp) as zf:
            check_pin_zipfile(zf, res)
            with zf.open(res["member"]) as fh:   # zipfile checks the CRC-32 at EOF
                cols, vals, st, rej = parse_file_build(fh, res["layout"], label)
        check_thresholds(label, st)
        fs = {"year": res["year"], "zip": res["zip_name"], "member": res["member"], "layout": res["layout"],
              "header_columns": len(cols), "data_rows": st["data_rows"],
              "fieldcount_rejects": st["fieldcount_rejects"],
              "blank_lines": st["blank_lines"], "series": {}}
        for sid in SERIES:
            a = vals[sid]
            if len(a) < MIN_VALUES_PER_SAMPLE:
                die(f"{label}: {sid} has only {len(a)} values")
            out_dir = os.path.join(args.samples_dir, sid)
            os.makedirs(out_dir, exist_ok=True)
            out = os.path.join(out_dir, sample_name(res))
            with open(out, "wb") as f:
                f.write(le_bytes(a))
            ss = sample_stats(a)
            ss["missing"] = st[f"missing:{sid}"]
            ss["lossy_exponent_dropped"] = st[f"lossy_exponent:{sid}"]
            ss["lossy_exponent_cells"] = [e for e in rej if e["series"] == sid]
            fs["series"][sid] = ss
            index_rows.append({
                "dataset_id": DATASET_ID, "series_id": sid,
                "sample_path": os.path.relpath(out, data_root),
                "numeric_kind": "int", "bit_width": 64, "endianness": "little",
                "element_size_bytes": 8, "sample_size_bytes": 8 * len(a), "value_count": len(a),
                "filing_year": res["year"], "source_zip": res["zip_name"], "source_member": res["member"],
                "source_column": SERIES[sid], "data_rows": st["data_rows"],
                "missing": ss["missing"], "lossy_exponent_dropped": ss["lossy_exponent_dropped"],
                "fieldcount_rejects": st["fieldcount_rejects"],
                "min": ss["min"], "max": ss["max"], "negatives": ss["negatives"],
                "ge_2_31": ss["ge_2_31"], "ge_2_32": ss["ge_2_32"], "sha256": ss["sha256"],
            })
            print(f"{res['year']} {sid}: values={len(a)} missing={ss['missing']} "
                  f"lossy_exponent={ss['lossy_exponent_dropped']} min={ss['min']} "
                  f"median={ss['median']} max={ss['max']} neg={ss['negatives']} zeros={ss['zeros']} "
                  f">=2^31={ss['ge_2_31']} >=2^32={ss['ge_2_32']} distinct={ss['distinct']} "
                  f"top_fill={ss['top_fill']}")
        print(f"{res['year']}: data_rows={st['data_rows']} fieldcount_rejects={st['fieldcount_rejects']} "
              f"blank_lines={st['blank_lines']} header_columns={len(cols)}")
        all_stats[str(res["year"])] = fs
    with open(args.index, "w", encoding="utf-8") as f:
        for r in index_rows:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    summary = summarize(all_stats)
    with open(args.stats, "w", encoding="utf-8") as f:
        json.dump({"per_file": all_stats, "summary": summary}, f, indent=1, sort_keys=True)
    print(json.dumps(summary, indent=1, sort_keys=True))


def summarize(all_stats):
    out = {}
    for sid in SERIES:
        tot = Counter()
        for fs in all_stats.values():
            ss = fs["series"][sid]
            for k in ("value_count", "missing", "lossy_exponent_dropped", "negatives", "zeros", "ge_2_31", "ge_2_32",
                      "lt_neg_2_31", "nonzero_mult_1000"):
                tot[k] += ss[k]
        n = tot["value_count"]
        out[sid] = dict(tot)
        out[sid].update({
            "samples": len(all_stats), "total_bytes": 8 * n,
            "share_negative": round(tot["negatives"] / n, 6),
            "share_zero": round(tot["zeros"] / n, 6),
            "share_ge_2_31": round(tot["ge_2_31"] / n, 6),
            "share_ge_2_32": round(tot["ge_2_32"] / n, 6),
            "share_nonzero_mult_1000": round(tot["nonzero_mult_1000"] / n, 6),
            "min": min(fs["series"][sid]["min"] for fs in all_stats.values()),
            "max": max(fs["series"][sid]["max"] for fs in all_stats.values()),
        })
    return out


# --------------------------------------------------------------------------
# Verify parser: own ZIP structure parse + raw zlib inflate, own CRC, own line
# splitter and own quote-aware CSV splitter. Shares only `classify` semantics
# (the documented missing-value policy) and header naming rules.
# --------------------------------------------------------------------------
def zip_member_raw(path, res):
    size = os.path.getsize(path)
    with open(path, "rb") as f:
        f.seek(max(0, size - 65558))
        tail = f.read()
        i = tail.rfind(b"PK\x05\x06")
        if i < 0:
            die(f"{path}: no end-of-central-directory record")
        _, _, _, _, n, cdsize, cdoff, _ = struct.unpack("<IHHHHIIH", tail[i:i + 22])
        if n != 1:
            die(f"{path}: {n} central-directory entries, expected 1")
        f.seek(cdoff)
        cd = f.read(cdsize)
        (sig, _, _, flag, meth, _, _, crc, cs, us, nl, el, cl, _, _, _, lho) = struct.unpack(
            "<IHHHHHHIIIHHHHHII", cd[:46])
        if sig != 0x02014B50:
            die(f"{path}: bad central-directory signature")
        name = cd[46:46 + nl].decode("cp437")
        if name != res["member"] or meth != 8 or flag & 1:
            die(f"{path}: entry {name!r} method={meth} flag={flag} unexpected")
        if (f"{crc:08x}", us, cs) != (res["member_crc32"], res["member_uncompressed_bytes"],
                                      res["member_compressed_bytes"]):
            die(f"{path}: central-directory CRC/sizes differ from pin")
        f.seek(lho)
        lh = f.read(30)
        lsig, _, _, _, _, _, _, _, _, lnl, lel = struct.unpack("<IHHHHHIIIHH", lh)
        if lsig != 0x04034B50:
            die(f"{path}: bad local header signature")
        return lho + 30 + lnl + lel, cs, crc, us


def iter_member_lines(path, res):
    """Raw inflate of the single member; yields lines (without b'\\n'),
    checks CRC-32 and length at the end."""
    off, cs, crc_pin, us_pin = zip_member_raw(path, res)
    d = zlib.decompressobj(-15)
    crc = 0
    total = 0
    buf = b""
    with open(path, "rb") as f:
        f.seek(off)
        left = cs
        while left > 0:
            chunk = f.read(min(CHUNK, left))
            if not chunk:
                die(f"{path}: truncated member data")
            left -= len(chunk)
            out = d.decompress(chunk)
            crc = zlib.crc32(out, crc)
            total += len(out)
            buf += out
            parts = buf.split(b"\n")
            buf = parts.pop()
            yield from parts
        out = d.flush()
        crc = zlib.crc32(out, crc)
        total += len(out)
        buf += out
        parts = buf.split(b"\n")
        buf = parts.pop()
        yield from parts
    if buf:
        yield buf
    if not d.eof:
        die(f"{path}: deflate stream not terminated")
    if crc != crc_pin or total != us_pin:
        die(f"{path}: inflated CRC {crc:08x}/len {total} != pinned {crc_pin:08x}/{us_pin}")


def split_csv_quoted(line):
    """Quote-aware split of one complete CSV record (bytes). Returns
    (fields, complete) where complete=False means a quoted field runs past
    the end of the line."""
    fields, cur, i, n, inq = [], bytearray(), 0, len(line), False
    while i < n:
        c = line[i]
        if inq:
            if c == 0x22:
                if i + 1 < n and line[i + 1] == 0x22:
                    cur.append(0x22)
                    i += 1
                else:
                    inq = False
            else:
                cur.append(c)
        elif c == 0x22:
            inq = True
        elif c == 0x2C:
            fields.append(bytes(cur))
            cur = bytearray()
        else:
            cur.append(c)
        i += 1
    fields.append(bytes(cur))
    return fields, not inq


def iter_rows_verify(lines, layout):
    first = next(lines)
    cols = header_columns(first + b"\n", layout)
    yield cols, None
    n = 1
    pending = None
    for raw in lines:
        n += 1
        line = raw[:-1] if raw.endswith(b"\r") else raw
        if layout == "dat":
            yield n, line.split(b" ")
            continue
        if pending is not None:
            line = pending + b"\n" + line
            pending = None
        if b'"' not in line:
            yield n, line.split(b",")
            continue
        fields, complete = split_csv_quoted(line)
        if not complete:
            pending = line
            continue
        yield n, fields
    if pending is not None:
        die("unterminated quoted CSV field at end of file")


def parse_file_verify(path, res, label):
    it = iter_rows_verify(iter_member_lines(path, res), res["layout"])
    cols, _ = next(it)
    idx = [(sid, cols.index(c)) for sid, c in SERIES.items()]
    ncol = len(cols)
    vals = {sid: [] for sid in SERIES}
    st = Counter()
    for line_no, f in it:
        if len(f) == 1 and f[0].strip(b" \t") in (b"", b"\x1a"):
            st["blank_lines"] += 1
            continue
        if len(f) != ncol:
            die(f"{label} line {line_no}: {len(f)} fields != header {ncol} (field-count mismatch is fatal)")
        st["data_rows"] += 1
        for sid, i in idx:
            try:
                v = classify(f[i].strip(b" \t"))
            except Fatal as e:
                die(f"{label} line {line_no}: {e}")
            if v is None:
                st[f"missing:{sid}"] += 1
            elif v is LOSSY:
                st[f"lossy_exponent:{sid}"] += 1
            else:
                vals[sid].append(v)
    return cols, vals, st


def load_manifest_series(path):
    """Minimal TOML reader for the [[series]] id / sample_count / total_size_bytes keys."""
    out, cur = {}, None
    for ln in open(path, encoding="utf-8"):
        s = ln.strip()
        if s == "[[series]]":
            cur = {}
            continue
        if s.startswith("["):
            cur = None
            continue
        if cur is None or "=" not in s:
            continue
        k, v = (x.strip() for x in s.split("=", 1))
        if k == "id":
            cur["id"] = v.strip('"')
            out[cur["id"]] = cur
        elif k in ("sample_count", "total_size_bytes"):
            cur[k] = int(v)
    return out


def cmd_verify(args):
    resources = read_resources(args.resources)
    data_root = os.path.abspath(args.data_root)
    idx_rows = [json.loads(l) for l in open(args.index, encoding="utf-8") if l.strip()]
    by_key = {}
    for r in idx_rows:
        if r["dataset_id"] != DATASET_ID or r["series_id"] not in SERIES:
            die(f"bad index row {r}")
        for k, v in (("numeric_kind", "int"), ("bit_width", 64), ("endianness", "little"), ("element_size_bytes", 8)):
            if r[k] != v:
                die(f"index row {r['sample_path']}: {k}={r[k]!r} != {v!r}")
        key = (r["series_id"], r["filing_year"])
        if key in by_key:
            die(f"duplicate index row {key}")
        by_key[key] = r
    if len(idx_rows) != len(SERIES) * len(resources):
        die(f"index has {len(idx_rows)} rows, expected {len(SERIES) * len(resources)}")
    on_disk = set()
    for sid in SERIES:
        d = os.path.join(args.samples_dir, sid)
        on_disk |= {os.path.join(d, x) for x in os.listdir(d)}
    if on_disk != {os.path.join(data_root, r["sample_path"]) for r in idx_rows}:
        die("sample files on disk do not match the index")
    totals = {sid: [0, 0] for sid in SERIES}
    ge32 = Counter()
    for res in resources:
        label = f"{res['year']} {res['member']}"
        zp = os.path.join(args.downloads, res["zip_name"])
        if os.path.getsize(zp) != res["size_bytes"]:
            die(f"{label}: local zip size differs from pin")
        require_sha_pin(zp, res, label)
        cols, vals, st = parse_file_verify(zp, res, label)
        check_thresholds(label, st)
        for sid in SERIES:
            r = by_key[(sid, res["year"])]
            expect = array.array("q", vals[sid])
            raw = le_bytes(expect)
            p = os.path.join(data_root, r["sample_path"])
            if os.path.basename(p) != sample_name(res) or os.path.basename(os.path.dirname(p)) != sid:
                die(f"{label}: unexpected sample path {r['sample_path']}")
            got = open(p, "rb").read()
            if got != raw:
                die(f"{label} {sid}: sample bytes differ from independent re-derivation")
            ss = sample_stats(expect)
            checks = {"value_count": len(expect), "sample_size_bytes": len(raw), "missing": st[f"missing:{sid}"],
                      "lossy_exponent_dropped": st[f"lossy_exponent:{sid}"],
                      "fieldcount_rejects": st["fieldcount_rejects"], "data_rows": st["data_rows"],
                      "min": ss["min"], "max": ss["max"], "negatives": ss["negatives"],
                      "ge_2_31": ss["ge_2_31"], "ge_2_32": ss["ge_2_32"], "sha256": ss["sha256"],
                      "source_column": SERIES[sid], "source_member": res["member"]}
            for k, v in checks.items():
                if r.get(k) != v:
                    die(f"{label} {sid}: index {k}={r.get(k)!r} != recomputed {v!r}")
            if ss["value_count"] < MIN_VALUES_PER_SAMPLE:
                die(f"{label} {sid}: {ss['value_count']} values < {MIN_VALUES_PER_SAMPLE}")
            if ss["distinct"] < MIN_DISTINCT_PER_SAMPLE:
                die(f"{label} {sid}: only {ss['distinct']} distinct values")
            if ss["top_fill"] > MAX_TOP_FILL:
                die(f"{label} {sid}: value {ss['top_value']} fills {ss['top_fill']:.1%}")
            if ss["min"] == ss["max"]:
                die(f"{label} {sid}: constant sample")
            totals[sid][0] += 1
            totals[sid][1] += len(raw)
            ge32[sid] += ss["ge_2_32"]
            print(f"ok {res['year']} {sid}: values={ss['value_count']} distinct={ss['distinct']} "
                  f"top_fill={ss['top_fill']} >=2^32={ss['ge_2_32']} neg={ss['negatives']}")
    man = load_manifest_series(args.manifest)
    for sid in SERIES:
        if ge32[sid] == 0:
            die(f"{sid}: no value >= 2^32 anywhere; int64 width unjustified")
        if sid not in man:
            die(f"manifest lacks series {sid}")
        if [man[sid].get("sample_count"), man[sid].get("total_size_bytes")] != totals[sid]:
            die(f"{sid}: manifest sample_count/total_size_bytes {man[sid].get('sample_count')}/"
                f"{man[sid].get('total_size_bytes')} != realized {totals[sid][0]}/{totals[sid][1]}")
        print(f"series {sid}: samples={totals[sid][0]} bytes={totals[sid][1]} values>=2^32={ge32[sid]}")
    print("verify ok")


# --------------------------------------------------------------------------
# download-side validation and discovery helper
# --------------------------------------------------------------------------
def cmd_validate_zip(args):
    resources = read_resources(args.resources)
    name = os.path.basename(args.zip)
    res = [r for r in resources if r["zip_name"] == name]
    if len(res) != 1:
        die(f"{name} not pinned in resources.tsv")
    res = res[0]
    with zipfile.ZipFile(args.zip) as zf:
        check_pin_zipfile(zf, res)
        rows = 0
        with zf.open(res["member"]) as fh:   # full read: zipfile verifies CRC-32 at EOF
            cols = header_columns(fh.readline(), res["layout"])
            for _ in fh:
                rows += 1
    if rows < MIN_DATA_ROWS:
        die(f"{name}: only {rows} lines after the header")
    print(f"valid {name}: member={res['member']} layout={res['layout']} columns={len(cols)} lines={rows} "
          f"crc32={res['member_crc32']}")


def cmd_pin_sha256(args):
    """Fill EMPTY sha256 cells of resources.tsv from the SHA256SUMS written by
    download.sh (which only writes it after every zip passed the size and
    member CRC-32 pins). Never overwrites an existing pin."""
    resources = read_resources(args.resources)
    sums = {}
    for ln in open(args.sums, encoding="utf-8"):
        if ln.strip():
            h, name = ln.split(None, 1)
            sums[os.path.basename(name.strip())] = h
    lines = open(args.resources, encoding="utf-8").read().splitlines()
    hdr = lines[0].split("\t")
    out = [lines[0]]
    changed = 0
    for ln, res in zip([l for l in lines[1:] if l.strip()], resources):
        f = ln.split("\t")
        if len(f) == len(hdr) - 1:
            f.append("")
        if res["zip_name"] not in sums:
            die(f"SHA256SUMS lacks {res['zip_name']}")
        zp = os.path.join(args.downloads, res["zip_name"])
        if file_sha256(zp) != sums[res["zip_name"]]:
            die(f"{res['zip_name']}: local file does not match SHA256SUMS")
        if f[-1] == "-":
            f[-1] = ""
        if f[-1] and f[-1] != sums[res["zip_name"]]:
            die(f"{res['zip_name']}: existing pin {f[-1]} != SHA256SUMS {sums[res['zip_name']]}")
        if not f[-1]:
            with zipfile.ZipFile(zp) as zf:
                check_pin_zipfile(zf, res)
            f[-1] = sums[res["zip_name"]]
            changed += 1
        out.append("\t".join(f))
    open(args.resources, "w", encoding="utf-8").write("\n".join(out) + "\n")
    print(f"pinned {changed} new sha256 values; {len(resources) - changed} already pinned")


def cmd_cd_entry(args):
    tail = open(args.tail, "rb").read()
    i = tail.rfind(b"PK\x05\x06")
    if i < 0:
        die("no EOCD in tail")
    _, _, _, _, n, cdsize, cdoff, _ = struct.unpack("<IHHHHIIH", tail[i:i + 22])
    base = args.size - len(tail)
    if cdoff < base:
        die("central directory not inside fetched tail; fetch a longer tail")
    cd = tail[cdoff - base:cdoff - base + cdsize]
    p = 0
    for _ in range(n):
        (sig, _, _, flag, meth, _, _, crc, cs, us, nl, el, cl, _, _, _, lho) = struct.unpack(
            "<IHHHHHHIIIHHHHHII", cd[p:p + 46])
        if sig != 0x02014B50:
            die("bad central-directory signature")
        name = cd[p + 46:p + 46 + nl].decode("cp437")
        print(f"{name}\t{meth}\t{crc:08x}\t{us}\t{cs}")
        p += 46 + nl + el + cl


# --------------------------------------------------------------------------
# selftest
# --------------------------------------------------------------------------
def _mkzip(path, member, payload):
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(member, payload)
    with zipfile.ZipFile(path) as zf:
        i = zf.getinfo(member)
        return {"year": 0, "member": member, "member_crc32": f"{i.CRC:08x}", "member_uncompressed_bytes": i.file_size,
                "member_compressed_bytes": i.compress_size}


def cmd_selftest(_args):
    global MIN_DATA_ROWS
    saved = MIN_DATA_ROWS
    MIN_DATA_ROWS = 1
    big = (1 << 40) + 7
    try:
        with tempfile.TemporaryDirectory() as td:
            # dat: trailing empty last field, negative, leading zeros, a bad-count row.
            dat = (b"EIN tax_prd totrevenue x totassetsend last\r\n"
                   b"1 201106 100 a 5000 z\r\n"
                   b"2 201106 -42 b 0 \r\n"            # trailing empty field keeps its slot
                   b"3 201106 007 c " + str(big).encode() + b" q\r\n"
                   b"5 201106 12 e 13 w\r\n")
            res = _mkzip(os.path.join(td, "d.zip"), "x.dat", dat)
            res["layout"] = "dat"
            with zipfile.ZipFile(os.path.join(td, "d.zip")) as zf, zf.open("x.dat") as fh:
                _, vb, sb, _ = parse_file_build(fh, "dat", "selftest-dat")
            _, vv, sv = parse_file_verify(os.path.join(td, "d.zip"), res, "selftest-dat")
            assert list(vb["eo990_total_revenue_usd_i64"]) == [100, -42, 7, 12] == vv["eo990_total_revenue_usd_i64"]
            assert list(vb["eo990_total_assets_eoy_usd_i64"]) == [5000, 0, big, 13] == vv["eo990_total_assets_eoy_usd_i64"]
            assert sb["fieldcount_rejects"] == sv["fieldcount_rejects"] == 0
            assert sb["data_rows"] == sv["data_rows"] == 4
            # csv: BOM, quoted comma, quoted newline, blank cell, ' ' cell, empty trailing line.
            csvb = (BOM + b"efile,EIN,totrevenue,name,totassetsend,z\r\n"
                    b"E,1,10,\",\",20,\r\n"
                    b"P,2,,\"a\"\"b\nc\",30,x\r\n"
                    b"E,3, ,plain,-5,\r\n"
                    b"E,5," + str(big).encode() + b",n,6,\r\n")
            res = _mkzip(os.path.join(td, "c.zip"), "y.csv", csvb)
            res["layout"] = "csv"
            with zipfile.ZipFile(os.path.join(td, "c.zip")) as zf, zf.open("y.csv") as fh:
                _, vb, sb, _ = parse_file_build(fh, "csv", "selftest-csv")
            _, vv, sv = parse_file_verify(os.path.join(td, "c.zip"), res, "selftest-csv")
            assert list(vb["eo990_total_revenue_usd_i64"]) == [10, big] == vv["eo990_total_revenue_usd_i64"], (vb, vv)
            assert list(vb["eo990_total_assets_eoy_usd_i64"]) == [20, 30, -5, 6] == vv["eo990_total_assets_eoy_usd_i64"]
            assert sb["missing:eo990_total_revenue_usd_i64"] == sv["missing:eo990_total_revenue_usd_i64"] == 2
            assert sb["data_rows"] == sv["data_rows"] == 4
            # decimal / scientific tokens and field-count mismatches (dat: a
            # whitespace run, csv: a short row) are fatal in both parsers.
            cases = [("csv", b"ein,totrevenue,totassetsend\r\n1," + bad + b",2\r\n") for bad in (b"12.5", b"1e6", b"$5")]
            cases += [("csv", b"ein,totrevenue,totassetsend\r\n1,2,3\r\n4,5\r\n"),
                      ("dat", b"ein totrevenue totassetsend\r\n1 2 3\r\n4  5 6\r\n"),
                      ("dat", b"ein totrevenue totassetsend\r\n1 2 3\r\n4 5\r\n")]
            for layout, payload in cases:
                bad = payload
                member = "b." + layout
                res = _mkzip(os.path.join(td, "b.zip"), member, payload)
                res["layout"] = layout
                for fn in ("build", "verify"):
                    try:
                        if fn == "build":
                            with zipfile.ZipFile(os.path.join(td, "b.zip")) as zf, zf.open(member) as fh:
                                parse_file_build(fh, layout, "bad")
                        else:
                            parse_file_verify(os.path.join(td, "b.zip"), res, "bad")
                    except Fatal:
                        continue
                    raise AssertionError(f"{fn} accepted bad input {bad!r}")
            # truncated spreadsheet exponent tokens: dropped (not coerced) and
            # counted in both parsers; more than MAX_LOSSY_EXPONENT_PER_FILE is fatal;
            # an exponent without a mantissa point ('1e6' above) stays fatal.
            lp = b"ein,totrevenue,totassetsend\r\n1,2,1.00652E+11\r\n2,3,4\r\n"
            res = _mkzip(os.path.join(td, "l.zip"), "l.csv", lp)
            res["layout"] = "csv"
            with zipfile.ZipFile(os.path.join(td, "l.zip")) as zf, zf.open("l.csv") as fh:
                _, vb, sb, rj = parse_file_build(fh, "csv", "selftest-lossy")
            _, vv, sv = parse_file_verify(os.path.join(td, "l.zip"), res, "selftest-lossy")
            sid = "eo990_total_assets_eoy_usd_i64"
            assert list(vb[sid]) == [4] == vv[sid]
            assert sb[f"lossy_exponent:{sid}"] == sv[f"lossy_exponent:{sid}"] == 1
            assert sb[f"missing:{sid}"] == sv[f"missing:{sid}"] == 0
            assert rj == [{"series": sid, "line": 2, "token": "1.00652E+11"}], rj
            many = Counter({"data_rows": 10, f"lossy_exponent:{sid}": MAX_LOSSY_EXPONENT_PER_FILE + 1})
            try:
                check_thresholds("selftest-lossy-many", many)
            except Fatal:
                pass
            else:
                raise AssertionError("too many exponent tokens accepted")
            # stored round trip
            a = array.array("q", [big, -1, 0])
            assert struct.unpack("<3q", le_bytes(a)) == (big, -1, 0)
    finally:
        MIN_DATA_ROWS = saved
    print("selftest ok")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    p = sub.add_parser("cd-entry")
    p.add_argument("--tail", required=True)
    p.add_argument("--size", type=int, required=True)
    p = sub.add_parser("pin-sha256")
    p.add_argument("--resources", required=True)
    p.add_argument("--downloads", required=True)
    p.add_argument("--sums", required=True)
    p = sub.add_parser("validate-zip")
    p.add_argument("--resources", required=True)
    p.add_argument("--zip", required=True)
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--resources", required=True)
        p.add_argument("--downloads", required=True)
        p.add_argument("--samples-dir", required=True)
        p.add_argument("--index", required=True)
        p.add_argument("--data-root", required=True)
        if name == "build":
            p.add_argument("--stats", required=True)
        else:
            p.add_argument("--manifest", required=True)
    args = ap.parse_args()
    csv.field_size_limit(1 << 30)
    try:
        {"selftest": cmd_selftest, "cd-entry": cmd_cd_entry, "validate-zip": cmd_validate_zip, "pin-sha256": cmd_pin_sha256,
         "build": cmd_build, "verify": cmd_verify}[args.cmd](args)
    except Fatal as e:
        sys.exit(f"FATAL: {e}")


if __name__ == "__main__":
    main()
