#!/usr/bin/env python3
"""SEC Form N-PORT data sets -> FUND_REPORTED_HOLDING.CURRENCY_VALUE (USD) as float64 LE.

The upstream quarterly zips (240-725 MB) are not downloaded whole. download.sh
range-fetches, per data set, three pieces into downloads/<id>/<label>/:

  cd.bin          central directory + end-of-central-directory record
  prefix.bin      bytes [0, holding_lho): the small members stored before the
                  holding table (nport_metadata.json, nport_readme.htm,
                  SUBMISSION.tsv, ...)
  holding.member  local file header + raw-deflate data of FUND_REPORTED_HOLDING.tsv

Subcommands:
  discover-parse  turn a probed tail + local header into one resources.tsv row
  validate        structural / semantic check of one fetched data set (download.sh)
  build           one float64 sample per data set + samples.jsonl + ingest stats
  verify          independent re-derivation (second, text-mode parser) and checks
  selftest        run validate/build/verify parsers on a synthetic zip

Pure standard library. Run with `python3 -I`.
"""
import argparse
import array
import decimal
import hashlib
import html
import io
import json
import math
import os
import re
import struct
import sys
import tempfile
import zipfile
import zlib
from collections import Counter

DATASET_ID = "sec_nport_fund_holding_value_usd_f64"
SERIES_ID = "nport_holding_currency_value_usd_f64"
# Every Q2 and Q4 data set from the first (2019q4) through 2026q2.
EXPECTED_LABELS = [
    "2019q4", "2020q2", "2020q4", "2021q2", "2021q4", "2022q2", "2022q4",
    "2023q2", "2023q4", "2024q2", "2024q4", "2025q2", "2025q4", "2026q2",
]
HOLDING_MEMBER = "FUND_REPORTED_HOLDING.tsv"
SMALL_MEMBERS = ["nport_metadata.json", "nport_readme.htm", "SUBMISSION.tsv"]
REQUIRED_HOLDING_COLS = ["ACCESSION_NUMBER", "HOLDING_ID", "CURRENCY_CODE", "CURRENCY_VALUE", "PERCENTAGE"]
REQUIRED_SUBMISSION_COLS = ["ACCESSION_NUMBER", "SUB_TYPE", "REPORT_DATE"]
# Readme table row for the field (normalized whitespace).
README_FIELD_PHRASE = "CURRENCY_VALUE Value NUMBER(36,12) Y C.2.c"
# Fatal thresholds (fractions of holding data rows in one data set).
MAX_FIELDCOUNT_REJECT_FRAC = 0.0005
MAX_MALFORMED_FRAC = 0.0005
MAX_MISSING_FRAC = 0.005
MAX_UNMATCHED_ACCESSION_ROW_FRAC = 0.001
MAX_DUP_HOLDING_KEY_FRAC = 0.001
# USD-consistency test (see usd_check): non-USD rows whose implied net assets
# (value / percentage * 100) disagree with the filing's USD-row median by
# more than USD_REL_TOL count as inconsistent.
USD_REL_TOL = 0.05
USD_MIN_TESTED = 50
USD_MAX_INCONSISTENT_FRAC = 0.05
USD_MIN_ABS_PCT = 1e-3
NONCURRENCY_CODES = {"", "USD", "N/A"}
VALUE_RE = re.compile(rb"^-?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)$")
CHUNK = 1 << 24


def die(msg):
    sys.exit(f"FATAL: {msg}")


# --------------------------------------------------------------------------
# resources.tsv
# --------------------------------------------------------------------------
RES_INT_FIELDS = ["size_bytes", "cd_offset", "cd_size", "holding_lho", "holding_local_header_bytes",
                  "holding_compressed_bytes", "holding_uncompressed_bytes"]


def read_resources(path, check_labels=True):
    lines = open(path, encoding="utf-8").read().splitlines()
    hdr = lines[0].split("\t")
    rows = []
    for ln in lines[1:]:
        if not ln.strip():
            continue
        r = dict(zip(hdr, ln.split("\t")))
        for k in RES_INT_FIELDS:
            r[k] = int(r[k])
        rows.append(r)
    if check_labels and [r["label"] for r in rows] != EXPECTED_LABELS:
        die(f"resources.tsv labels {[r['label'] for r in rows]} != expected {EXPECTED_LABELS}")
    return rows


def find_res(resources, label):
    for r in resources:
        if r["label"] == label:
            return r
    die(f"label {label} not in resources.tsv")


# --------------------------------------------------------------------------
# ZIP structures (classic ZIP only; ZIP64 / encryption / odd layouts refused)
# --------------------------------------------------------------------------
def parse_central_directory(blob, cd_offset):
    """blob = bytes [cd_offset, EOF). Returns {name: entry}."""
    if len(blob) < 22:
        die("central directory blob too short")
    if b"PK\x06\x06" in blob or b"PK\x06\x07" in blob:
        die("ZIP64 end-of-central-directory structures present; refusing")
    eocd = blob[-22:]
    sig, disk, cddisk, n_disk, n, cdsize, cdoff, clen = struct.unpack("<IHHHHIIH", eocd)
    if sig != 0x06054B50 or clen != 0:
        die("EOCD not at EOF-22 (comment present or not a zip tail)")
    if disk != 0 or cddisk != 0 or n_disk != n:
        die("multi-disk zip refused")
    if cdoff == 0xFFFFFFFF or cdsize == 0xFFFFFFFF or n == 0xFFFF:
        die("ZIP64 sentinel in EOCD; refusing")
    if cdoff != cd_offset or cdsize != len(blob) - 22:
        die(f"EOCD cd_offset/size {cdoff}/{cdsize} != expected {cd_offset}/{len(blob) - 22}")
    entries = {}
    p = 0
    for _ in range(n):
        if blob[p:p + 4] != b"PK\x01\x02":
            die("bad central directory entry signature")
        (_sig, _vm, _vn, flag, meth, _mt, _md, crc, cs, us, fl, el, cl, _dn, _ia, _ea,
         lho) = struct.unpack("<IHHHHHHIIIHHHHHII", blob[p:p + 46])
        name = blob[p + 46:p + 46 + fl].decode("utf-8")
        if 0xFFFFFFFF in (cs, us, lho):
            die(f"ZIP64 sentinel sizes for {name}; refusing")
        if flag & 0x1:
            die(f"encrypted member {name}")
        if name in entries:
            die(f"duplicate member name {name}")
        entries[name] = {"name": name, "flag": flag, "method": meth, "crc32": crc,
                         "compressed": cs, "uncompressed": us, "lho": lho}
        p += 46 + fl + el + cl
    if p != len(blob) - 22:
        die("central directory size mismatch after parsing entries")
    return entries


def parse_local_header(buf, expected_name):
    if len(buf) < 30 or buf[:4] != b"PK\x03\x04":
        die(f"bad local header signature for {expected_name}")
    (_sig, _ver, flag, meth, _mt, _md, _crc, _cs, _us, fl, el) = struct.unpack("<IHHHHHIIIHH", buf[:30])
    name = buf[30:30 + fl].decode("utf-8")
    if name != expected_name:
        die(f"local header name {name!r} != {expected_name!r}")
    if flag & 0x1:
        die(f"encrypted member {name}")
    if meth != 8:
        die(f"member {name} method {meth} != 8 (deflate)")
    return 30 + fl + el


def inflate_small(prefix, entry):
    lho = entry["lho"]
    hl = parse_local_header(prefix[lho:lho + 30 + 1024], entry["name"])
    start = lho + hl
    end = start + entry["compressed"]
    if end > len(prefix):
        die(f"{entry['name']} is not inside prefix.bin")
    if entry["method"] != 8:
        die(f"{entry['name']} method {entry['method']} != 8")
    d = zlib.decompressobj(-15)
    raw = d.decompress(prefix[start:end]) + d.flush()
    if not d.eof or d.unused_data:
        die(f"{entry['name']}: deflate stream not cleanly terminated")
    if len(raw) != entry["uncompressed"] or (zlib.crc32(raw) & 0xFFFFFFFF) != entry["crc32"]:
        die(f"{entry['name']}: size/CRC-32 mismatch")
    return raw


def holding_entry_check(entries, res):
    if HOLDING_MEMBER not in entries:
        die(f"{res['label']}: {HOLDING_MEMBER} not in central directory")
    e = entries[HOLDING_MEMBER]
    got = (e["lho"], e["compressed"], e["uncompressed"], f"{e['crc32']:08x}", e["method"])
    want = (res["holding_lho"], res["holding_compressed_bytes"], res["holding_uncompressed_bytes"],
            res["holding_crc32"], 8)
    if got != want:
        die(f"{res['label']}: central directory {HOLDING_MEMBER} {got} != pinned {want} (re-pin resources.tsv)")
    for name in SMALL_MEMBERS:
        if name not in entries:
            die(f"{res['label']}: member {name} missing")
        s = entries[name]
        if s["lho"] + 30 + len(name) + s["compressed"] > res["holding_lho"]:
            die(f"{res['label']}: {name} not stored before {HOLDING_MEMBER}; layout changed")
    return e


def load_quarter_dir(qdir, res):
    """Read cd.bin + prefix.bin; return (entries, small members dict)."""
    cd = open(os.path.join(qdir, "cd.bin"), "rb").read()
    if len(cd) != res["cd_size"] + 22:
        die(f"{res['label']}: cd.bin size {len(cd)} != {res['cd_size'] + 22}")
    entries = parse_central_directory(cd, res["cd_offset"])
    holding_entry_check(entries, res)
    prefix = open(os.path.join(qdir, "prefix.bin"), "rb").read()
    if len(prefix) != res["holding_lho"]:
        die(f"{res['label']}: prefix.bin size {len(prefix)} != {res['holding_lho']}")
    small = {name: inflate_small(prefix, entries[name]) for name in SMALL_MEMBERS}
    return entries, small


def holding_path(qdir):
    return os.path.join(qdir, "holding.member")


def check_holding_member_size(qdir, res):
    p = holding_path(qdir)
    want = res["holding_local_header_bytes"] + res["holding_compressed_bytes"]
    if not os.path.isfile(p) or os.path.getsize(p) != want:
        die(f"{res['label']}: holding.member missing or size != {want}")
    with open(p, "rb") as fh:
        hl = parse_local_header(fh.read(30 + 1024), HOLDING_MEMBER)
    if hl != res["holding_local_header_bytes"]:
        die(f"{res['label']}: local header length {hl} != pinned {res['holding_local_header_bytes']}")
    return p


def iter_inflated(path, skip, compressed):
    """Build-path inflater: yields decompressed chunks, checks CRC/size/EOF."""
    d = zlib.decompressobj(-15)
    left = compressed
    with open(path, "rb") as fh:
        fh.seek(skip)
        while left > 0:
            buf = fh.read(min(CHUNK, left))
            if not buf:
                die(f"{path}: truncated deflate data")
            left -= len(buf)
            out = d.decompress(buf)
            if out:
                yield out
            if d.eof:
                break
        tail = d.flush()
        if tail:
            yield tail
    if not d.eof or d.unused_data or left != 0:
        die(f"{path}: deflate stream not cleanly terminated at the pinned compressed size")


# --------------------------------------------------------------------------
# Semantic gates on metadata / readme / submissions
# --------------------------------------------------------------------------
def norm_html(raw):
    t = raw.decode("utf-8", errors="replace")
    t = re.sub(r"<script.*?</script>", " ", t, flags=re.S)
    t = html.unescape(re.sub(r"<[^>]+>", " ", t))
    return re.sub(r"\s+", " ", t)


def check_unit_docs(small, label):
    meta = json.loads(small["nport_metadata.json"].decode("utf-8"))
    tables = {t.get("url"): t for t in meta.get("tables", [])}
    if HOLDING_MEMBER not in tables:
        die(f"{label}: metadata lacks {HOLDING_MEMBER}")
    cols = {c["name"]: c for c in tables[HOLDING_MEMBER]["tableSchema"]["columns"]}
    for c in REQUIRED_HOLDING_COLS:
        if c not in cols:
            die(f"{label}: metadata {HOLDING_MEMBER} lacks column {c}")
    cv = cols["CURRENCY_VALUE"]
    dt_ = cv.get("datatype", {})
    if cv.get("dc:description") != "Value" or dt_.get("base") != "NUMBER" or dt_.get("dataScale") != 12:
        die(f"{label}: metadata CURRENCY_VALUE definition changed: {cv}")
    if meta.get("dialect", {}).get("delimiter") != "\t":
        die(f"{label}: metadata dialect is not tab-delimited")
    text = norm_html(small["nport_readme.htm"])
    if README_FIELD_PHRASE not in text:
        die(f"{label}: readme lacks '{README_FIELD_PHRASE}' (Form N-PORT Item C.2.c = value in USD)")
    if "N-PORT" not in text or "amendments" not in text:
        die(f"{label}: readme does not look like the N-PORT data set readme")


def load_submissions(raw, label):
    lines = raw.split(b"\n")
    hdr = lines[0].rstrip(b"\r").decode("utf-8").split("\t")
    for c in REQUIRED_SUBMISSION_COLS:
        if c not in hdr:
            die(f"{label}: SUBMISSION.tsv lacks {c}")
    ia, it, ir = (hdr.index(c) for c in REQUIRED_SUBMISSION_COLS)
    subs = {}
    for ln in lines[1:]:
        ln = ln.rstrip(b"\r")
        if not ln:
            continue
        f = ln.split(b"\t")
        if len(f) != len(hdr):
            continue
        subs[f[ia]] = (f[it].decode("utf-8", "replace"), f[ir].decode("utf-8", "replace"))
    if not subs:
        die(f"{label}: SUBMISSION.tsv empty")
    return subs


# --------------------------------------------------------------------------
# USD consistency: within one filing (accession), value / percentage * 100 is
# the fund's net assets. If CURRENCY_VALUE is in USD for every holding, the
# figure implied by non-USD holdings must agree with the one implied by USD
# holdings. Scale-free (works whether PERCENTAGE is percent or fraction).
# --------------------------------------------------------------------------
class UsdCheck:
    def __init__(self):
        self.cur = None
        self.usd = []
        self.non = []
        self.tested = 0
        self.inconsistent = 0
        self.accessions_tested = 0

    def _flush(self):
        if len(self.usd) >= 3 and self.non:
            s = sorted(self.usd)
            med = s[len(s) // 2]
            if med != 0:
                self.accessions_tested += 1
                for x in self.non:
                    self.tested += 1
                    if abs(x / med - 1.0) > USD_REL_TOL:
                        self.inconsistent += 1
        self.usd = []
        self.non = []

    def add(self, acc, code, value, pct_bytes):
        if acc != self.cur:
            self._flush()
            self.cur = acc
        if value == 0 or not pct_bytes:
            return
        try:
            pct = float(pct_bytes)
        except ValueError:
            return
        if abs(pct) < USD_MIN_ABS_PCT:
            return
        r = value / pct * 100.0
        if code == b"USD":
            self.usd.append(r)
        elif code.decode("ascii", "replace") not in NONCURRENCY_CODES:
            self.non.append(r)

    def finish(self):
        self._flush()
        frac = self.inconsistent / self.tested if self.tested else 1.0
        return {"nonusd_rows_tested": self.tested, "nonusd_rows_inconsistent": self.inconsistent,
                "inconsistent_frac": frac, "accessions_tested": self.accessions_tested,
                "rel_tol": USD_REL_TOL}


# --------------------------------------------------------------------------
# Build parser: bytes, split(b"\n") / split(b"\t"), regex + float().
# --------------------------------------------------------------------------
def build_one(qdir, res):
    label = res["label"]
    _entries, small = load_quarter_dir(qdir, res)
    check_unit_docs(small, label)
    subs = load_submissions(small["SUBMISSION.tsv"], label)
    path = check_holding_member_size(qdir, res)
    vals = array.array("d")
    st = Counter()
    sub_types = Counter()
    report_months = Counter()
    accessions = set()
    acc_runs = 0
    last_acc = None
    hold_ids = array.array("q")
    nonint_hold_ids = 0
    decimals = Counter()
    currencies = Counter()
    usd = UsdCheck()
    crc = 0
    total = 0
    hdr = None
    ncol = 0
    rest = b""
    ia = ih = ic = iv = ip = 0

    def handle(line):
        nonlocal last_acc, acc_runs, nonint_hold_ids
        if line.endswith(b"\r"):
            line = line[:-1]
        f = line.split(b"\t")
        st["data_rows"] += 1
        if len(f) != ncol:
            st["fieldcount_rejects"] += 1
            return
        acc = f[ia]
        if acc != last_acc:
            acc_runs += 1
            last_acc = acc
            accessions.add(acc)
        s = subs.get(acc)
        if s is None:
            st["unmatched_accession_rows"] += 1
        else:
            sub_types[s[0]] += 1
            report_months[s[1][3:]] += 1
        hid = f[ih]
        if hid.isdigit():
            hold_ids.append(int(hid))
        else:
            nonint_hold_ids += 1
        v = f[iv]
        if not v:
            st["missing_value_rows"] += 1
            return
        if not VALUE_RE.match(v):
            st["malformed_value_rows"] += 1
            return
        x = float(v)
        vals.append(x)
        dot = v.find(b".")
        decimals[0 if dot < 0 else min(len(v) - dot - 1, 6)] += 1
        if x < 0:
            st["negative_values"] += 1
        elif x == 0:
            st["zero_values"] += 1
        code = f[ic]
        currencies["USD" if code == b"USD" else ("blank_or_NA" if code in (b"", b"N/A") else "non_USD")] += 1
        usd.add(acc, code, x, f[ip])

    for chunk in iter_inflated(path, res["holding_local_header_bytes"], res["holding_compressed_bytes"]):
        crc = zlib.crc32(chunk, crc)
        total += len(chunk)
        buf = rest + chunk
        lines = buf.split(b"\n")
        rest = lines.pop()
        start = 0
        if hdr is None:
            hdr = lines[0].rstrip(b"\r").decode("utf-8").split("\t")
            for c in REQUIRED_HOLDING_COLS:
                if c not in hdr:
                    die(f"{label}: holding header lacks {c}: {hdr}")
            if hdr.count("CURRENCY_VALUE") != 1:
                die(f"{label}: CURRENCY_VALUE appears {hdr.count('CURRENCY_VALUE')} times in header")
            ncol = len(hdr)
            ia, ih, ic, iv, ip = (hdr.index(c) for c in REQUIRED_HOLDING_COLS)
            start = 1
        for line in lines[start:]:
            handle(line)
    if rest:
        handle(rest)
    if total != res["holding_uncompressed_bytes"] or (crc & 0xFFFFFFFF) != int(res["holding_crc32"], 16):
        die(f"{label}: inflated holding size/CRC-32 mismatch")
    rows = st["data_rows"]
    if rows == 0:
        die(f"{label}: no data rows")
    if st["fieldcount_rejects"] > MAX_FIELDCOUNT_REJECT_FRAC * rows:
        die(f"{label}: field-count rejects {st['fieldcount_rejects']} > {MAX_FIELDCOUNT_REJECT_FRAC:%} of {rows}")
    if st["malformed_value_rows"] > MAX_MALFORMED_FRAC * rows:
        die(f"{label}: malformed values {st['malformed_value_rows']} > {MAX_MALFORMED_FRAC:%} of {rows}")
    if st["missing_value_rows"] > MAX_MISSING_FRAC * rows:
        die(f"{label}: missing values {st['missing_value_rows']} > {MAX_MISSING_FRAC:%} of {rows}")
    if st["unmatched_accession_rows"] > MAX_UNMATCHED_ACCESSION_ROW_FRAC * rows:
        die(f"{label}: rows with accession not in SUBMISSION.tsv {st['unmatched_accession_rows']} too many")
    if vals and not all(math.isfinite(x) for x in (min(vals), max(vals))):
        die(f"{label}: non-finite value parsed")
    # Duplicate holding keys (HOLDING_ID is the unique per-holding key in the readme).
    hs = sorted(hold_ids)
    dup = sum(1 for i in range(1, len(hs)) if hs[i] == hs[i - 1])
    del hs
    st["duplicate_holding_ids"] = dup
    st["nonint_holding_ids"] = nonint_hold_ids
    if dup > MAX_DUP_HOLDING_KEY_FRAC * rows:
        die(f"{label}: duplicate HOLDING_ID rows {dup} too many")
    uc = usd.finish()
    if uc["nonusd_rows_tested"] < USD_MIN_TESTED or uc["inconsistent_frac"] > USD_MAX_INCONSISTENT_FRAC:
        die(f"{label}: USD-consistency test failed {uc}")
    diag = {
        "rows_by_submission_type": dict(sub_types),
        "rows_by_report_month": dict(sorted(report_months.items())),
        "accessions": len(accessions),
        "accession_runs": acc_runs,
        "value_fraction_digits": {str(k): v for k, v in sorted(decimals.items())},
        "rows_by_currency_class": dict(currencies),
        "usd_consistency": uc,
    }
    return vals, dict(st), diag, accessions


def summarize(vals):
    s = sorted(vals)
    n = len(s)
    distinct = 1
    best = run = 1
    best_v = s[0]
    for i in range(1, n):
        if s[i] == s[i - 1]:
            run += 1
        else:
            distinct += 1
            run = 1
        if run > best:
            best = run
            best_v = s[i]
    min_nonzero_abs = min((abs(x) for x in s if x != 0), default=0.0)
    max_abs = max(abs(s[0]), abs(s[-1]))
    return {"min": s[0], "max": s[-1], "median": s[n // 2], "distinct_values": distinct,
            "top_value": best_v, "top_value_count": best, "top_value_share": best / n,
            "min_nonzero_abs": min_nonzero_abs, "max_abs": max_abs,
            "log10_magnitude_span": (math.log10(max_abs / min_nonzero_abs) if min_nonzero_abs > 0 else None)}


def pack_le(vals):
    a = array.array("d", vals)
    if sys.byteorder != "little":
        a.byteswap()
    return a.tobytes()


def sample_name(label):
    return f"{label}.bin"


def cmd_build(args):
    resources = read_resources(args.resources, check_labels=not args.selftest)
    out_dir = os.path.join(args.samples_dir, SERIES_ID)
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(os.path.dirname(args.index), exist_ok=True)
    os.makedirs(os.path.dirname(args.stats), exist_ok=True)
    index_rows = []
    all_stats = {}
    acc_sets = {}
    for res in resources:
        qdir = os.path.join(args.downloads, res["label"])
        vals, st, diag, accs = build_one(qdir, res)
        if len(vals) < 1000:
            die(f"{res['label']}: only {len(vals)} values")
        payload = pack_le(vals)
        out = os.path.join(out_dir, sample_name(res["label"]))
        tmp = out + ".tmp"
        with open(tmp, "wb") as fh:
            fh.write(payload)
        os.replace(tmp, out)
        summ = summarize(vals)
        row = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID,
            "sample_path": os.path.relpath(out, args.data_root),
            "numeric_kind": "float", "bit_width": 64, "endianness": "little", "float_format": "ieee754",
            "element_size_bytes": 8, "sample_size_bytes": len(payload), "value_count": len(vals),
            "data_set": res["label"], "source_url": res["url"], "source_member": HOLDING_MEMBER,
            "source_field": "CURRENCY_VALUE",
            "holding_data_rows": st.get("data_rows", 0),
            "fieldcount_rejects": st.get("fieldcount_rejects", 0),
            "missing_value_rows": st.get("missing_value_rows", 0),
            "malformed_value_rows": st.get("malformed_value_rows", 0),
            "negative_values": st.get("negative_values", 0),
            "zero_values": st.get("zero_values", 0),
            **summ,
            "sha256": hashlib.sha256(payload).hexdigest(),
        }
        index_rows.append(row)
        acc_sets[res["label"]] = accs
        all_stats[res["label"]] = {"stats": st, **diag, **summ}
        print(f"{res['label']}: values={len(vals)} bytes={len(payload)} rows={st.get('data_rows', 0)} "
              f"rejects={st.get('fieldcount_rejects', 0)} missing={st.get('missing_value_rows', 0)} "
              f"malformed={st.get('malformed_value_rows', 0)} neg={st.get('negative_values', 0)} "
              f"zero={st.get('zero_values', 0)} min={summ['min']} max={summ['max']} median={summ['median']} "
              f"distinct={summ['distinct_values']} top_share={summ['top_value_share']:.4f} "
              f"dup_hold_ids={st.get('duplicate_holding_ids', 0)} types={diag['rows_by_submission_type']} "
              f"usd={diag['usd_consistency']['nonusd_rows_tested']}/"
              f"{diag['usd_consistency']['nonusd_rows_inconsistent']}", flush=True)
        del vals
    # Cross-data-set accession overlap (each filing should be disseminated once).
    labels = list(acc_sets)
    overlap = {}
    for i, a in enumerate(labels):
        for b in labels[i + 1:]:
            k = len(acc_sets[a] & acc_sets[b])
            if k:
                overlap[f"{a}&{b}"] = k
    if overlap:
        print(f"WARNING: accessions shared between data sets: {overlap}")
    with open(args.index + ".tmp", "w") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    os.replace(args.index + ".tmp", args.index)
    tv = sum(r["value_count"] for r in index_rows)
    tb = sum(r["sample_size_bytes"] for r in index_rows)
    if tb > 1_000_000_000:
        die(f"primary output {tb} bytes exceeds 1 GB")
    all_stats["_totals"] = {"samples": len(index_rows), "values": tv, "bytes": tb,
                            "cross_data_set_shared_accessions": overlap}
    with open(args.stats + ".tmp", "w") as fh:
        json.dump(all_stats, fh, indent=1, sort_keys=True)
    os.replace(args.stats + ".tmp", args.stats)
    print(f"TOTAL samples={len(index_rows)} values={tv} bytes={tb} shared_accessions={sum(overlap.values())}")


# --------------------------------------------------------------------------
# Verify parser: RawIOBase inflater -> BufferedReader -> TextIOWrapper
# (newline="\n"), str.split("\t"), column re-located by name, validation via
# str methods, conversion via decimal.Decimal -> float.
# --------------------------------------------------------------------------
class InflateRaw(io.RawIOBase):
    def __init__(self, path, skip, compressed):
        self.fh = open(path, "rb")
        self.fh.seek(skip)
        self.left = compressed
        self.d = zlib.decompressobj(-15)
        self.pending = b""
        self.crc = 0
        self.total = 0
        self.done = False

    def readable(self):
        return True

    def readinto(self, b):
        while not self.pending and not self.done:
            if self.left > 0 and not self.d.eof:
                buf = self.fh.read(min(1 << 20, self.left))
                if not buf:
                    raise IOError("truncated deflate data")
                self.left -= len(buf)
                self.pending = self.d.decompress(buf)
            else:
                self.pending = self.d.flush()
                self.done = True
            if self.pending:
                self.crc = zlib.crc32(self.pending, self.crc)
                self.total += len(self.pending)
        n = min(len(b), len(self.pending))
        b[:n] = self.pending[:n]
        self.pending = self.pending[n:]
        return n

    def close(self):
        self.fh.close()
        super().close()


def valid_value_text(s):
    if not s.isascii():
        return False
    body = s[1:] if s.startswith("-") else s
    ip, dot, fp = body.partition(".")
    if ip and not ip.isdigit():
        return False
    if fp and not fp.isdigit():
        return False
    if not ip and not fp:
        return False
    return True


def verify_values(qdir, res):
    label = res["label"]
    _entries, small = load_quarter_dir(qdir, res)
    check_unit_docs(small, label)
    path = check_holding_member_size(qdir, res)
    raw = InflateRaw(path, res["holding_local_header_bytes"], res["holding_compressed_bytes"])
    text = io.TextIOWrapper(io.BufferedReader(raw, 1 << 20), encoding="utf-8", errors="surrogateescape",
                            newline="\n")
    vals = array.array("d")
    cnt = Counter()
    first = text.readline()
    hdr = first.rstrip("\n").rstrip("\r").split("\t")
    iv = hdr.index("CURRENCY_VALUE")
    ncol = len(hdr)
    D = decimal.Decimal
    for line in text:
        if line.endswith("\n"):
            line = line[:-1]
        if line.endswith("\r"):
            line = line[:-1]
        cnt["data_rows"] += 1
        f = line.split("\t")
        if len(f) != ncol:
            cnt["fieldcount_rejects"] += 1
            continue
        s = f[iv]
        if s == "":
            cnt["missing_value_rows"] += 1
            continue
        if not valid_value_text(s):
            cnt["malformed_value_rows"] += 1
            continue
        vals.append(float(D(s)))
    text.close()
    if not raw.d.eof or raw.d.unused_data or raw.left != 0:
        die(f"{label}: verify inflater: stream not cleanly terminated")
    if raw.total != res["holding_uncompressed_bytes"] or (raw.crc & 0xFFFFFFFF) != int(res["holding_crc32"], 16):
        die(f"{label}: verify inflater: size/CRC-32 mismatch")
    return vals, cnt


def read_manifest_series(path):
    txt = open(path, encoding="utf-8").read()
    m = re.search(r'\[\[series\]\]\s*\nid = "' + SERIES_ID + r'"(.*?)(?=\n\[\[|\Z)', txt, re.S)
    if not m:
        die("series not found in manifest")
    body = m.group(1)
    sc = int(re.search(r"\nsample_count = (\d+)", body).group(1))
    tb = int(re.search(r"\ntotal_size_bytes = (\d+)", body).group(1))
    return sc, tb


def cmd_verify(args):
    resources = read_resources(args.resources, check_labels=not args.selftest)
    rows = [json.loads(l) for l in open(args.index, encoding="utf-8") if l.strip()]
    stats = json.load(open(args.stats, encoding="utf-8"))
    if [r["data_set"] for r in rows] != [r["label"] for r in resources]:
        die("index data sets do not match resources.tsv order")
    out_dir = os.path.join(args.samples_dir, SERIES_ID)
    on_disk = sorted(os.listdir(out_dir))
    if on_disk != sorted(sample_name(r["label"]) for r in resources):
        die(f"unexpected files in {out_dir}: {on_disk}")
    total_bytes = 0
    for res, r in zip(resources, rows):
        label = res["label"]
        for k, v in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "float"),
                     ("bit_width", 64), ("endianness", "little"), ("element_size_bytes", 8),
                     ("float_format", "ieee754")):
            if r.get(k) != v:
                die(f"{label}: index field {k}={r.get(k)!r} != {v!r}")
        path = os.path.join(args.data_root, r["sample_path"])
        payload = open(path, "rb").read()
        if len(payload) != r["sample_size_bytes"] or len(payload) != 8 * r["value_count"]:
            die(f"{label}: sample size mismatch")
        if hashlib.sha256(payload).hexdigest() != r["sha256"]:
            die(f"{label}: sample sha256 != index")
        vals, cnt = verify_values(os.path.join(args.downloads, label), res)
        ref = pack_le(vals)
        if ref != payload:
            die(f"{label}: re-derived values differ from sample bytes")
        bst = stats[label]["stats"]
        for k in ("data_rows", "fieldcount_rejects", "missing_value_rows", "malformed_value_rows"):
            if cnt.get(k, 0) != bst.get(k, 0) or cnt.get(k, 0) != r.get(k if k != "data_rows" else "holding_data_rows", 0):
                die(f"{label}: count {k} verify={cnt.get(k, 0)} build={bst.get(k, 0)}")
        # Degeneracy / regime checks from the stored dtype.
        stored = array.array("d")
        stored.frombytes(payload)
        if sys.byteorder != "little":
            stored.byteswap()
        if any(not math.isfinite(x) for x in (min(stored), max(stored))):
            die(f"{label}: non-finite stored value")
        summ = summarize(stored)
        for k in ("min", "max", "median", "distinct_values", "top_value_share"):
            if summ[k] != r[k]:
                die(f"{label}: summary {k} {summ[k]} != index {r[k]}")
        neg = sum(1 for x in stored if x < 0)
        if neg != r["negative_values"] or neg == 0:
            die(f"{label}: negatives {neg} (index {r['negative_values']}); expected > 0")
        min_distinct = 50 if args.selftest else 1000
        if summ["distinct_values"] < min_distinct or summ["min"] == summ["max"]:
            die(f"{label}: degenerate sample (distinct={summ['distinct_values']})")
        if summ["top_value_share"] > 0.5:
            die(f"{label}: one value dominates ({summ['top_value_share']:.3f})")
        if not args.selftest and (summ["log10_magnitude_span"] is None or summ["log10_magnitude_span"] < 6):
            die(f"{label}: magnitude span too small {summ['log10_magnitude_span']}")
        uc = stats[label]["usd_consistency"]
        if uc["nonusd_rows_tested"] < USD_MIN_TESTED or uc["inconsistent_frac"] > USD_MAX_INCONSISTENT_FRAC:
            die(f"{label}: recorded USD-consistency test does not pass {uc}")
        total_bytes += len(payload)
        print(f"{label}: ok values={len(stored)} distinct={summ['distinct_values']} neg={neg} "
              f"min={summ['min']} max={summ['max']} span=1e{summ['log10_magnitude_span']:.1f} "
              f"top_share={summ['top_value_share']:.4f}", flush=True)
    if total_bytes > 1_000_000_000:
        die(f"primary bytes {total_bytes} > 1 GB")
    if args.manifest:
        sc, tb = read_manifest_series(args.manifest)
        if sc != len(rows) or tb != total_bytes:
            die(f"manifest sample_count/total_size_bytes {sc}/{tb} != realized {len(rows)}/{total_bytes}")
    print(f"VERIFY OK samples={len(rows)} bytes={total_bytes}")


# --------------------------------------------------------------------------
# validate (download.sh) and discover-parse
# --------------------------------------------------------------------------
def validate_quarter(qdir, res):
    label = res["label"]
    _entries, small = load_quarter_dir(qdir, res)
    check_unit_docs(small, label)
    subs = load_submissions(small["SUBMISSION.tsv"], label)
    path = check_holding_member_size(qdir, res)
    crc = 0
    total = 0
    head = b""
    for chunk in iter_inflated(path, res["holding_local_header_bytes"], res["holding_compressed_bytes"]):
        crc = zlib.crc32(chunk, crc)
        total += len(chunk)
        if len(head) < 65536:
            head += chunk[:65536]
    if total != res["holding_uncompressed_bytes"] or (crc & 0xFFFFFFFF) != int(res["holding_crc32"], 16):
        die(f"{label}: holding size/CRC-32 mismatch after inflate")
    hdr = head.split(b"\n", 1)[0].rstrip(b"\r").decode("utf-8").split("\t")
    for c in REQUIRED_HOLDING_COLS:
        if c not in hdr:
            die(f"{label}: holding header lacks {c}")
    print(f"validated {label}: submissions={len(subs)} holding_bytes={total} crc32={crc & 0xFFFFFFFF:08x}")


def cmd_validate(args):
    res = find_res(read_resources(args.resources, check_labels=not args.selftest), args.label)
    validate_quarter(args.dir, res)


def cmd_discover_parse(args):
    tail = open(args.tail, "rb").read()
    size = args.size
    eocd = tail[-22:]
    sig, _d, _cd, _nd, _n, cdsize, cdoff, clen = struct.unpack("<IHHHHIIH", eocd)
    if sig != 0x06054B50 or clen != 0:
        die("EOCD not at EOF-22")
    base = size - len(tail)
    if cdoff < base:
        die("tail probe too short for the central directory")
    blob = tail[cdoff - base:]
    entries = parse_central_directory(blob, cdoff)
    e = entries[HOLDING_MEMBER]
    lh = open(args.local_header, "rb").read()
    hl = parse_local_header(lh, HOLDING_MEMBER)
    for name in SMALL_MEMBERS:
        s = entries[name]
        if s["lho"] >= e["lho"]:
            die(f"{name} stored after {HOLDING_MEMBER}")
    print("\t".join(str(x) for x in [
        args.label, args.url, size, args.last_modified, cdoff, cdsize, e["lho"], hl,
        e["compressed"], e["uncompressed"], f"{e['crc32']:08x}"]))


# --------------------------------------------------------------------------
# selftest: synthetic zip, split like download.sh, run validate/build/verify
# --------------------------------------------------------------------------
def cmd_selftest(_args):
    import random
    # The synthetic table injects ~1% of each defect class on purpose.
    global MAX_FIELDCOUNT_REJECT_FRAC, MAX_MALFORMED_FRAC, MAX_MISSING_FRAC
    MAX_FIELDCOUNT_REJECT_FRAC = MAX_MALFORMED_FRAC = MAX_MISSING_FRAC = 0.05
    rnd = random.Random(7)
    tmp = tempfile.mkdtemp(prefix="nport_selftest_")
    cols = ["ACCESSION_NUMBER", "HOLDING_ID", "ISSUER_NAME", "ISSUER_LEI", "ISSUER_TITLE", "ISSUER_CUSIP",
            "BALANCE", "UNIT", "OTHER_UNIT_DESC", "CURRENCY_CODE", "CURRENCY_VALUE", "EXCHANGE_RATE",
            "PERCENTAGE", "PAYOFF_PROFILE", "ASSET_CAT"]
    meta = {"@context": "http://www.w3.org/ns/csvw",
            "dialect": {"header": True, "headerRowCount": 1, "delimiter": "\t"},
            "tables": [{"url": HOLDING_MEMBER, "tableSchema": {"columns": [
                {"name": c, "dc:description": "Value" if c == "CURRENCY_VALUE" else c,
                 "datatype": {"base": "NUMBER", "dataPrecision": 36, "dataScale": 12}} for c in cols]}}]}
    readme = ("<html><body><h1>N-PORT</h1><p>These data sets includes any amendments.</p><table><tr>"
              "<td>CURRENCY_VALUE</td><td>Value</td><td>NUMBER(36,12)</td><td>Y</td><td>C.2.c</td>"
              "</tr></table></body></html>").encode()
    sub_lines = ["ACCESSION_NUMBER\tFILING_DATE\tFILE_NUM\tSUB_TYPE\tREPORT_ENDING_PERIOD\tREPORT_DATE\tIS_LAST_FILING"]
    rows = ["\t".join(cols)]
    expected = []
    exp = Counter()
    hid = 1000
    for a in range(40):
        acc = f"0000000000-26-{a:06d}"
        sub_lines.append(f"{acc}\t01-JAN-2026\t\t{'NPORT-P/A' if a % 9 == 0 else 'NPORT-P'}\t30-SEP-2026\t31-DEC-2025\tN")
        na = rnd.uniform(1e6, 1e10)
        for k in range(60):
            hid += 1
            code = "USD" if k % 4 else rnd.choice(["EUR", "JPY", "GBP"])
            v = round(rnd.uniform(-0.2, 1.0) * na * rnd.choice([1e-1, 1e-3, 1e-5]), rnd.choice([0, 1, 2, 2, 2]))
            pct = v / na * 100
            vs = repr(v)
            if vs.endswith(".0"):
                vs = vs[:-2]
            if vs.startswith("0.") or vs.startswith("-0."):
                vs = vs.replace("0.", ".", 1)
            kind = rnd.random()
            exp["data_rows"] += 1
            if kind < 0.01:
                rows.append(f"{acc}\t{hid}\tname\textra\tfield")  # field-count reject
                exp["fieldcount_rejects"] += 1
                continue
            if kind < 0.02:
                vs = ""
                exp["missing_value_rows"] += 1
            elif kind < 0.025:
                vs = rnd.choice(["N/A", "1e5", "--3", "+4", ".", "-", "1,000"])
                exp["malformed_value_rows"] += 1
            else:
                expected.append(float(vs))
            rows.append("\t".join([acc, str(hid), "Issuer\u00e9", "LEI", "T", "CUSIP", "100", "NS", "", code, vs,
                                   "" if code == "USD" else "1.1", f"{pct:.12f}", "Long", "EC"]))
    expected_vals = expected
    zpath = os.path.join(tmp, "2026q9_nport.zip")
    with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("nport_metadata.json", json.dumps(meta))
        zf.writestr("nport_readme.htm", readme)
        zf.writestr("SUBMISSION.tsv", "\n".join(sub_lines) + "\n")
        zf.writestr("REGISTRANT.tsv", "x\ty\n1\t2\n")
        zf.writestr(HOLDING_MEMBER, ("\r\n".join(rows) + "\r\n").encode("utf-8"))
        zf.writestr("IDENTIFIERS.tsv", "a\tb\n" * 100)
    data = open(zpath, "rb").read()
    size = len(data)
    # Split exactly as download.sh does (via discover-parse logic).
    tail_p = os.path.join(tmp, "tail.bin")
    open(tail_p, "wb").write(data[-65536:])
    zf = zipfile.ZipFile(zpath)
    info = zf.getinfo(HOLDING_MEMBER)
    lh_p = os.path.join(tmp, "lh.bin")
    open(lh_p, "wb").write(data[info.header_offset:info.header_offset + 256])
    buf = io.StringIO()
    old = sys.stdout
    sys.stdout = buf
    try:
        cmd_discover_parse(argparse.Namespace(tail=tail_p, size=size, local_header=lh_p, label="2026q9",
                                              url="file://" + zpath, last_modified="synthetic"))
    finally:
        sys.stdout = old
    hdr = ("label\turl\tsize_bytes\tlast_modified\tcd_offset\tcd_size\tholding_lho\tholding_local_header_bytes\t"
           "holding_compressed_bytes\tholding_uncompressed_bytes\tholding_crc32")
    res_p = os.path.join(tmp, "resources.tsv")
    open(res_p, "w").write(hdr + "\n" + buf.getvalue())
    res = read_resources(res_p, check_labels=False)[0]
    downloads = os.path.join(tmp, "downloads")
    qdir = os.path.join(downloads, "2026q9")
    os.makedirs(qdir)
    open(os.path.join(qdir, "cd.bin"), "wb").write(data[res["cd_offset"]:])
    open(os.path.join(qdir, "prefix.bin"), "wb").write(data[:res["holding_lho"]])
    end = res["holding_lho"] + res["holding_local_header_bytes"] + res["holding_compressed_bytes"]
    open(os.path.join(qdir, "holding.member"), "wb").write(data[res["holding_lho"]:end])
    validate_quarter(qdir, res)
    vals, st, diag, _ = build_one(qdir, res)
    if list(vals) != expected_vals:
        die("selftest: build values differ from expected")
    for k in ("data_rows", "fieldcount_rejects", "missing_value_rows", "malformed_value_rows"):
        if st.get(k, 0) != exp.get(k, 0):
            die(f"selftest: build count {k} {st.get(k, 0)} != {exp.get(k, 0)}")
    if diag["usd_consistency"]["nonusd_rows_inconsistent"] != 0:
        die("selftest: USD check flagged consistent synthetic data")
    v2, c2 = verify_values(qdir, res)
    if pack_le(v2) != pack_le(vals):
        die("selftest: verify parser disagrees with build parser")
    for k in ("data_rows", "fieldcount_rejects", "missing_value_rows", "malformed_value_rows"):
        if c2.get(k, 0) != exp.get(k, 0):
            die(f"selftest: verify count {k} {c2.get(k, 0)} != {exp.get(k, 0)}")
    # Full build/verify plumbing on the synthetic tree.
    data_root = os.path.join(tmp, "data")
    ns = argparse.Namespace(resources=res_p, downloads=downloads, samples_dir=os.path.join(data_root, "samples"),
                            index=os.path.join(data_root, "index", "samples.jsonl"),
                            stats=os.path.join(data_root, "filtered", "ingest_stats.json"),
                            data_root=data_root, selftest=True, manifest=None)
    old = sys.stdout
    sys.stdout = io.StringIO()
    try:
        cmd_build(ns)
        cmd_verify(ns)
    finally:
        sys.stdout = old
    # Corruption must be caught: flip one byte in the sample.
    sp = os.path.join(data_root, "samples", SERIES_ID, "2026q9.bin")
    b = bytearray(open(sp, "rb").read())
    b[3] ^= 0x40
    open(sp, "wb").write(bytes(b))
    try:
        sys.stdout = io.StringIO()
        cmd_verify(ns)
    except SystemExit:
        pass
    else:
        die("selftest: verify accepted a corrupted sample")
    finally:
        sys.stdout = old
    # A non-USD value in local currency must fail the USD check.
    uc = UsdCheck()
    for i in range(5):
        uc.add(b"A", b"USD", 1000.0 * (i + 1), str(0.01 * (i + 1)).encode())
    for i in range(60):
        uc.add(b"A", b"JPY", 150000.0, b"0.01")
    if uc.finish()["inconsistent_frac"] < 0.99:
        die("selftest: USD check missed local-currency values")
    # ZIP64 refusal.
    try:
        parse_central_directory(b"PK\x06\x06" + b"\0" * 60, 0)
    except SystemExit:
        pass
    else:
        die("selftest: ZIP64 not refused")
    print(f"selftest ok: values={len(vals)} rows={st['data_rows']} rejects={st.get('fieldcount_rejects', 0)} "
          f"missing={st.get('missing_value_rows', 0)} malformed={st.get('malformed_value_rows', 0)}")


def main():
    ap = argparse.ArgumentParser()
    sp = ap.add_subparsers(dest="cmd", required=True)
    p = sp.add_parser("discover-parse")
    p.add_argument("--tail", required=True)
    p.add_argument("--size", type=int, required=True)
    p.add_argument("--local-header", required=True)
    p.add_argument("--label", required=True)
    p.add_argument("--url", required=True)
    p.add_argument("--last-modified", required=True)
    p = sp.add_parser("validate")
    p.add_argument("--resources", required=True)
    p.add_argument("--label", required=True)
    p.add_argument("--dir", required=True)
    p.add_argument("--selftest", action="store_true")
    for name in ("build", "verify"):
        p = sp.add_parser(name)
        p.add_argument("--resources", required=True)
        p.add_argument("--downloads", required=True)
        p.add_argument("--samples-dir", required=True)
        p.add_argument("--index", required=True)
        p.add_argument("--stats", required=True)
        p.add_argument("--data-root", required=True)
        p.add_argument("--manifest", default=None)
        p.add_argument("--selftest", action="store_true")
    sp.add_parser("selftest")
    args = ap.parse_args()
    {"discover-parse": cmd_discover_parse, "validate": cmd_validate, "build": cmd_build,
     "verify": cmd_verify, "selftest": cmd_selftest}[args.cmd](args)


if __name__ == "__main__":
    main()
