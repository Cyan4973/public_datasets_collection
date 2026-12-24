#!/usr/bin/env python3
"""SEC Form 13F data sets 2014q1..2022q4 -> INFOTABLE SSHPRNAMT of SH rows as uint32 LE.

Subcommands:
  validate-zip  structural / semantic check of one downloaded zip (download.sh)
  build         one uint32 sample per quarterly data set + samples.jsonl
  verify        independent re-derivation (second parser) and checks
  selftest      run build+verify parsers on a synthetic zip

Pure standard library. Run with `python3 -I`.
"""
import argparse
import array
import datetime as dt
import hashlib
import io
import json
import os
import re
import sys
import tempfile
import zipfile
import zlib
from collections import Counter

DATASET_ID = "sec_form13f_2014_2022_infotable_position_shares_u32"
SERIES_ID = "form13f_infotable_sh_position_shares_u32"
EXPECTED_LABELS = [f"{y}q{q}" for y in range(2014, 2023) for q in range(1, 5)]
# Thousands-era only: the dollar-era zips (2023q1+) belong to
# sec_form13f_infotable_holding_value_usd_i64 and are never touched here.
LAST_ALLOWED_DAY = dt.date(2022, 12, 31)
EXPECTED_HEADER = ["ACCESSION_NUMBER", "INFOTABLE_SK", "NAMEOFISSUER", "TITLEOFCLASS", "CUSIP", "FIGI",
                   "VALUE", "SSHPRNAMT", "SSHPRNAMTTYPE", "PUTCALL", "INVESTMENTDISCRETION", "OTHERMANAGER",
                   "VOTING_AUTH_SOLE", "VOTING_AUTH_SHARED", "VOTING_AUTH_NONE"]
REQUIRED_SUBMISSION_COLS = ["ACCESSION_NUMBER", "FILING_DATE", "SUBMISSIONTYPE"]
SSHPRNAMT_PHRASE = "number of shares or principal amount"
# Fatal thresholds.
MAX_FIELDCOUNT_REJECT_FRAC = 0.0005      # of INFOTABLE data rows
MAX_SH_REJECT_FRAC = 0.0001              # (missing+non-integer+negative+overflow) / SH rows
MAX_UNMATCHED_ACCESSION_ROW_FRAC = 0.001  # of kept SH values
MAX_OUT_OF_WINDOW_FILING_FRAC = 0.01     # of submissions
U32_LIMIT = 1 << 32
MONTHS = {m: i for i, m in enumerate(
    ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"], 1)}
UINT_RE = re.compile(rb"^[0-9]+$")
NEG_RE = re.compile(rb"^-[0-9]+$")
DEC_RE = re.compile(rb"^[+-]?([0-9]+\.[0-9]*|\.[0-9]+)$")
SCI_RE = re.compile(rb"^[+-]?([0-9]+\.?[0-9]*|\.[0-9]+)[eE][+-]?[0-9]+$")
REJECT_KINDS = ("missing", "negative", "decimal", "scientific", "other_malformed", "overflow_ge_2p32")
CHUNK = 1 << 24
LIST_CAP = 200


def die(msg):
    sys.exit(f"FATAL: {msg}")


def read_resources(path):
    lines = open(path, encoding="utf-8").read().splitlines()
    hdr = lines[0].split("\t")
    rows = [dict(zip(hdr, ln.split("\t"))) for ln in lines[1:] if ln.strip()]
    labels = [r["label"] for r in rows]
    if labels != EXPECTED_LABELS:
        die(f"resources.tsv labels {labels} != expected 2014q1..2022q4 list")
    prev_end = None
    for r in rows:
        r["size_bytes"] = int(r["size_bytes"])
        r["infotable_uncompressed_bytes"] = int(r["infotable_uncompressed_bytes"])
        r["sha256"] = (r.get("sha256") or "").strip().lower()
        r["ws"] = dt.date.fromisoformat(r["window_start"])
        r["we"] = dt.date.fromisoformat(r["window_end"])
        if r["we"] > LAST_ALLOWED_DAY or not re.fullmatch(r"20(1[4-9]|2[0-2])q[1-4]", r["label"]):
            die(f"{r['label']}: outside the thousands-era 2014q1..2022q4 scope")
        if not r["url"].endswith(f"/{r['label']}_form13f.zip"):
            die(f"{r['label']}: URL does not match label")
        if prev_end is not None and r["ws"] != prev_end + dt.timedelta(days=1):
            die(f"windows not contiguous at {r['label']}")
        prev_end = r["we"]
        r["zip_name"] = r["url"].rsplit("/", 1)[1]
    return rows


def parse_filing_date(s):
    d, m, y = s.split("-")  # DD-MON-YYYY
    return dt.date(int(y), MONTHS[m.upper()], int(d))


def find_member(zf, basename):
    hits = [n for n in zf.namelist() if n.rsplit("/", 1)[-1] == basename]
    if len(hits) != 1:
        die(f"expected exactly one {basename} in zip, found {hits}")
    return hits[0]


def check_metadata(zf):
    """SSHPRNAMT / SSHPRNAMTTYPE semantics must be as documented in this zip."""
    meta = json.loads(zf.read(find_member(zf, "FORM13F_metadata.json")).decode("utf-8"))
    desc = {}
    for t in meta.get("tables", []):
        if t.get("url", "").endswith("INFOTABLE.tsv"):
            for c in t.get("tableSchema", {}).get("columns", []):
                desc[c.get("name")] = c.get("dc:description", "")
    if SSHPRNAMT_PHRASE not in desc.get("SSHPRNAMT", "").lower():
        die(f"metadata SSHPRNAMT description unexpected: {desc.get('SSHPRNAMT')!r}")
    tdesc = desc.get("SSHPRNAMTTYPE", "")
    if "(SH)" not in tdesc or "(PRN)" not in tdesc:
        die(f"metadata SSHPRNAMTTYPE description unexpected: {tdesc!r}")
    readme = zf.read(find_member(zf, "FORM13F_readme.htm")).decode("utf-8", "replace")
    if SSHPRNAMT_PHRASE not in re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", readme)).lower():
        die(f"FORM13F_readme.htm lacks '{SSHPRNAMT_PHRASE}'")
    return desc["SSHPRNAMT"]


def load_submissions(zf, res):
    """accession -> (filing_date, submission_type); enforce the thousands-era window."""
    raw = zf.read(find_member(zf, "SUBMISSION.tsv")).decode("utf-8", "surrogateescape")
    lines = raw.split("\n")
    hdr = lines[0].lstrip("\ufeff").rstrip("\r").split("\t")
    for c in REQUIRED_SUBMISSION_COLS:
        if c not in hdr:
            die(f"SUBMISSION.tsv header lacks {c}: {hdr}")
    ia, idt, ity = (hdr.index(c) for c in REQUIRED_SUBMISSION_COLS)
    subs = {}
    out_of_window = 0
    for ln in lines[1:]:
        ln = ln.rstrip("\r")
        if not ln:
            continue
        f = ln.split("\t")
        if len(f) != len(hdr):
            die(f"SUBMISSION.tsv field-count mismatch: {ln[:200]!r}")
        fd = parse_filing_date(f[idt])
        if fd > LAST_ALLOWED_DAY:
            die(f"{res['label']}: accession {f[ia]} filed {fd}, after the thousands era")
        if not (res["ws"] <= fd <= res["we"]):
            out_of_window += 1
        subs[f[ia]] = (fd, f[ity])
    if not subs:
        die("empty SUBMISSION.tsv")
    if out_of_window > MAX_OUT_OF_WINDOW_FILING_FRAC * len(subs):
        die(f"{res['label']}: {out_of_window}/{len(subs)} filings outside window")
    dates = sorted(v[0] for v in subs.values())
    types = Counter(v[1] for v in subs.values())
    return subs, {"submissions": len(subs), "filings_outside_window": out_of_window,
                  "min_filing_date": dates[0].isoformat(), "max_filing_date": dates[-1].isoformat(),
                  "submissions_by_type": dict(types)}


def check_header(names):
    if names != EXPECTED_HEADER:
        die(f"INFOTABLE header differs from the 15-column schema: {names}")


# --------------------------------------------------------------------------
# Build parser: bytes, chunked split on b"\n", split on b"\t", regex classes.
# --------------------------------------------------------------------------
def classify_b(tok):
    """bytes token -> (kind, value or None)."""
    if tok == b"":
        return "missing", None
    if UINT_RE.match(tok):
        v = int(tok)
        if v >= U32_LIMIT:
            return "overflow_ge_2p32", None
        return "ok", v
    if NEG_RE.match(tok):
        return "negative", None
    if DEC_RE.match(tok):
        return "decimal", None
    if SCI_RE.match(tok):
        return "scientific", None
    return "other_malformed", None


def build_one(zip_path, res):
    with zipfile.ZipFile(zip_path) as zf:
        check_metadata(zf)
        subs, sub_stats = load_submissions(zf, res)
        member = res["infotable_member"]
        info = zf.getinfo(member)
        if f"{info.CRC:08x}" != res["infotable_crc32"] or info.file_size != res["infotable_uncompressed_bytes"]:
            die(f"{res['label']}: INFOTABLE CRC/size differ from pin")
        vals = array.array("I")
        if vals.itemsize != 4:
            die("array('I') is not 4 bytes on this platform")
        st = Counter()
        rej = Counter()
        rej_examples = []
        type_tokens = Counter()
        sub_type_rows = Counter()
        hdr = None
        crc = 0
        with zf.open(member) as fh:
            buf = b""
            while True:
                chunk = fh.read(CHUNK)
                if chunk:
                    crc = zlib.crc32(chunk, crc)
                    buf += chunk
                    lines = buf.split(b"\n")
                    buf = lines.pop()
                else:
                    lines = [buf] if buf else []
                    buf = b""
                for ln in lines:
                    if ln.endswith(b"\r"):
                        ln = ln[:-1]
                    if hdr is None:
                        hdr = ln.lstrip(b"\xef\xbb\xbf").split(b"\t")
                        names = [h.decode("ascii") for h in hdr]
                        check_header(names)
                        nf = len(hdr)
                        isa = names.index("SSHPRNAMT")
                        ist = names.index("SSHPRNAMTTYPE")
                        ia = names.index("ACCESSION_NUMBER")
                        isk = names.index("INFOTABLE_SK")
                        continue
                    if not ln:
                        st["blank_lines"] += 1
                        continue
                    st["data_rows"] += 1
                    f = ln.split(b"\t")
                    if len(f) != nf:
                        st["fieldcount_rejects"] += 1
                        continue
                    typ = f[ist]
                    if typ != b"SH":
                        if typ == b"PRN":
                            st["prn_rows"] += 1
                        else:
                            st["other_type_rows"] += 1
                            type_tokens[typ.decode("utf-8", "replace")] += 1
                        continue
                    st["sh_rows"] += 1
                    tok = f[isa]
                    kind, v = classify_b(tok)
                    if kind != "ok":
                        rej[kind] += 1
                        if len(rej_examples) < LIST_CAP:
                            rej_examples.append({"kind": kind, "accession": f[ia].decode("ascii", "replace"),
                                                 "infotable_sk": f[isk].decode("ascii", "replace"),
                                                 "token": tok.decode("utf-8", "replace")})
                        continue
                    if len(tok) > 1 and tok[:1] == b"0":
                        st["leading_zero_tokens"] += 1
                    vals.append(v)
                    s = subs.get(f[ia].decode("ascii", "replace"))
                    if s is None:
                        st["unmatched_accession_rows"] += 1
                        sub_type_rows["UNMATCHED"] += 1
                    else:
                        sub_type_rows[s[1]] += 1
                    if v == 0:
                        st["zero_values"] += 1
                    if v > 0xFFFF:
                        st["values_gt_65535"] += 1
                    if v >= (1 << 24):
                        st["values_ge_2p24"] += 1
                    if v >= (1 << 31):
                        st["values_ge_2p31"] += 1
                if not chunk:
                    break
        if f"{crc & 0xffffffff:08x}" != res["infotable_crc32"]:
            die(f"{res['label']}: streamed INFOTABLE CRC mismatch")
    for k in REJECT_KINDS:
        st[f"sh_reject_{k}"] = rej[k]
    st["sh_rejects_total"] = sum(rej.values())
    check_thresholds(res["label"], st)
    return vals, dict(st), dict(sub_type_rows), sub_stats, dict(type_tokens), rej_examples


def check_thresholds(label, st):
    rows = st.get("data_rows", 0)
    sh = st.get("sh_rows", 0)
    if rows == 0 or sh == 0:
        die(f"{label}: no data rows / no SH rows")
    if st.get("fieldcount_rejects", 0) > MAX_FIELDCOUNT_REJECT_FRAC * rows:
        die(f"{label}: fieldcount_rejects={st['fieldcount_rejects']} exceeds {MAX_FIELDCOUNT_REJECT_FRAC:.4%} of {rows}")
    if st.get("sh_rejects_total", 0) > MAX_SH_REJECT_FRAC * sh:
        detail = {k: st.get(f"sh_reject_{k}", 0) for k in REJECT_KINDS}
        die(f"{label}: SH rows with missing/non-integer/negative/>=2^32 SSHPRNAMT = {st['sh_rejects_total']} "
            f"exceed {MAX_SH_REJECT_FRAC:.4%} of {sh} SH rows {detail}; swap this data set out of resources.tsv")
    kept = sh - st.get("sh_rejects_total", 0)
    if st.get("unmatched_accession_rows", 0) > MAX_UNMATCHED_ACCESSION_ROW_FRAC * kept:
        die(f"{label}: unmatched_accession_rows={st['unmatched_accession_rows']} too many")


def summarize(vals):
    s = sorted(vals)
    n = len(s)
    return {"min": s[0], "max": s[-1], "median": s[n // 2], "distinct_values": len(set(s))}


def pack_le(vals):
    a = array.array("I", vals)
    if sys.byteorder != "little":
        a.byteswap()
    return a.tobytes()


def cmd_build(args):
    resources = read_resources(args.resources)
    out_dir = os.path.join(args.samples_dir, SERIES_ID)
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(os.path.dirname(args.index), exist_ok=True)
    os.makedirs(os.path.dirname(args.stats), exist_ok=True)
    index_rows = []
    all_stats = {}
    for res in resources:
        zp = os.path.join(args.downloads, res["zip_name"])
        if not os.path.isfile(zp) or os.path.getsize(zp) != res["size_bytes"]:
            die(f"missing or wrong-size local zip {zp}")
        vals, st, types, sub_stats, type_tokens, examples = build_one(zp, res)
        if len(vals) < 1000:
            die(f"{res['label']}: only {len(vals)} values")
        payload = pack_le(vals)
        out = os.path.join(out_dir, f"{res['label']}.bin")
        with open(out + ".tmp", "wb") as fh:
            fh.write(payload)
        os.replace(out + ".tmp", out)
        summ = summarize(vals)
        row = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID,
            "sample_path": os.path.relpath(out, args.data_root),
            "numeric_kind": "uint", "bit_width": 32, "endianness": "little",
            "element_size_bytes": 4, "sample_size_bytes": len(payload), "value_count": len(vals),
            "data_set": res["label"], "window_start": res["window_start"], "window_end": res["window_end"],
            "source_zip": res["zip_name"], "source_member": res["infotable_member"],
            "source_field": "SSHPRNAMT", "row_filter": "SSHPRNAMTTYPE == 'SH'",
            "infotable_data_rows": st.get("data_rows", 0),
            "fieldcount_rejects": st.get("fieldcount_rejects", 0),
            "sh_rows": st.get("sh_rows", 0), "prn_rows": st.get("prn_rows", 0),
            "other_type_rows": st.get("other_type_rows", 0),
            **{f"sh_reject_{k}": st.get(f"sh_reject_{k}", 0) for k in REJECT_KINDS},
            "zero_values": st.get("zero_values", 0),
            "values_gt_65535": st.get("values_gt_65535", 0),
            "values_ge_2p24": st.get("values_ge_2p24", 0),
            "values_ge_2p31": st.get("values_ge_2p31", 0),
            "rows_by_submission_type": types,
            **summ,
            "sha256": hashlib.sha256(payload).hexdigest(),
        }
        index_rows.append(row)
        all_stats[res["label"]] = {"stats": st, "rows_by_submission_type": types, "submissions": sub_stats,
                                   "other_type_tokens": type_tokens, "sh_reject_examples": examples, **summ}
        amend = types.get("13F-HR/A", 0)
        print(f"{res['label']}: values={len(vals)} bytes={len(payload)} sh={st.get('sh_rows', 0)} "
              f"prn={st.get('prn_rows', 0)} other_type={st.get('other_type_rows', 0)} "
              f"rejects={ {k: st.get(f'sh_reject_{k}', 0) for k in REJECT_KINDS} } "
              f"fieldcount_rej={st.get('fieldcount_rejects', 0)} zeros={st.get('zero_values', 0)} "
              f">65535={st.get('values_gt_65535', 0) / len(vals):.1%} max={summ['max']} median={summ['median']} "
              f"distinct={summ['distinct_values']} amend_rows={amend} ({amend / len(vals):.1%})", flush=True)
    with open(args.index + ".tmp", "w") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    os.replace(args.index + ".tmp", args.index)
    tv = sum(r["value_count"] for r in index_rows)
    tb = sum(r["sample_size_bytes"] for r in index_rows)
    totals = {"samples": len(index_rows), "values": tv, "bytes": tb}
    for k in ["sh_rows", "prn_rows", "other_type_rows", "zero_values", "values_gt_65535", "values_ge_2p24",
              "values_ge_2p31"] + [f"sh_reject_{k}" for k in REJECT_KINDS]:
        totals[k] = sum(r[k] for r in index_rows)
    totals["amendment_rows"] = sum(r["rows_by_submission_type"].get("13F-HR/A", 0) for r in index_rows)
    all_stats["_totals"] = totals
    with open(args.stats, "w") as fh:
        json.dump(all_stats, fh, indent=1, sort_keys=True)
    print("TOTAL " + json.dumps(totals, sort_keys=True))


# --------------------------------------------------------------------------
# Verify parser: text mode (TextIOWrapper, newline="\n"), str.split("\t"),
# columns located again by name, classification via str methods.
# --------------------------------------------------------------------------
def classify_s(t):
    if t == "":
        return "missing", None
    if t.isascii() and t.isdigit():
        v = int(t)
        return ("overflow_ge_2p32", None) if v > 0xFFFFFFFF else ("ok", v)
    if t[0] == "-" and t[1:].isascii() and t[1:].isdigit():
        return "negative", None
    body = t[1:] if t[0] in "+-" else t
    if body.isascii():
        low = body.lower()
        if "e" in low:
            mant, _, exp = low.partition("e")
            exp = exp[1:] if exp[:1] in ("+", "-") else exp
            if exp.isdigit() and mant.count(".") <= 1 and mant.replace(".", "").isdigit():
                return "scientific", None
        elif body.count(".") == 1 and body.replace(".", "").isdigit():
            return "decimal", None
    return "other_malformed", None


def verify_values(zip_path, res):
    with zipfile.ZipFile(zip_path) as zf:
        if zf.testzip() is not None:
            die(f"{res['label']}: zip CRC test failed")
        check_metadata(zf)
        subs, _ = load_submissions(zf, res)
        with zf.open(res["infotable_member"]) as raw:
            txt = io.TextIOWrapper(raw, encoding="utf-8", errors="surrogateescape", newline="\n")
            header = txt.readline().rstrip("\n").rstrip("\r").lstrip("\ufeff").split("\t")
            check_header(header)
            col = header.index("SSHPRNAMT")
            tcol = header.index("SSHPRNAMTTYPE")
            acol = header.index("ACCESSION_NUMBER")
            width = len(header)
            out = []
            st = Counter()
            for line in txt:
                line = line[:-1] if line.endswith("\n") else line
                line = line[:-1] if line.endswith("\r") else line
                if line == "":
                    continue
                st["data_rows"] += 1
                parts = line.split("\t")
                if len(parts) != width:
                    st["fieldcount_rejects"] += 1
                    continue
                typ = parts[tcol]
                if typ == "PRN":
                    st["prn_rows"] += 1
                    continue
                if typ != "SH":
                    st["other_type_rows"] += 1
                    continue
                st["sh_rows"] += 1
                kind, v = classify_s(parts[col])
                if kind != "ok":
                    st[f"sh_reject_{kind}"] += 1
                    st["sh_rejects_total"] += 1
                    continue
                out.append(v)
                if parts[acol] not in subs:
                    st["unmatched_accession_rows"] += 1
    return out, st


def read_manifest_series(path):
    import tomllib
    with open(path, "rb") as fh:
        m = tomllib.load(fh)
    if m.get("dataset_id") != DATASET_ID:
        die("manifest dataset_id mismatch")
    ser = [s for s in m["series"] if s.get("role", "primary") == "primary"]
    if len(ser) != 1 or ser[0]["id"] != SERIES_ID:
        die("manifest must contain exactly one primary series " + SERIES_ID)
    return ser[0]


def cmd_verify(args):
    resources = read_resources(args.resources)
    rows = [json.loads(l) for l in open(args.index) if l.strip()]
    if [r["data_set"] for r in rows] != EXPECTED_LABELS:
        die("index rows do not match the 36 expected data sets in order")
    out_dir = os.path.join(args.samples_dir, SERIES_ID)
    if sorted(os.listdir(args.samples_dir)) != [SERIES_ID]:
        die(f"unexpected series directories: {os.listdir(args.samples_dir)}")
    on_disk = sorted(os.listdir(out_dir))
    if on_disk != sorted(f"{l}.bin" for l in EXPECTED_LABELS):
        die(f"unexpected sample files: {on_disk}")
    fixed = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 32,
             "endianness": "little", "element_size_bytes": 4}
    tv = tb = 0
    for res, r in zip(resources, rows):
        zp = os.path.join(args.downloads, res["zip_name"])
        if os.path.getsize(zp) != res["size_bytes"]:
            die(f"{res['label']}: local zip size differs from pin")
        vals, st = verify_values(zp, res)
        check_thresholds(res["label"], st)
        path = os.path.join(args.data_root, r["sample_path"])
        if os.path.dirname(os.path.abspath(path)) != os.path.abspath(out_dir):
            die(f"{res['label']}: sample_path outside series directory")
        blob = open(path, "rb").read()
        # independent packing: int.to_bytes per value
        expect = b"".join(v.to_bytes(4, "little") for v in vals)
        if blob != expect:
            die(f"{res['label']}: sample bytes differ from independent re-derivation")
        for k, want in fixed.items():
            if r[k] != want:
                die(f"{res['label']}: index {k}={r[k]!r} != {want!r}")
        if r["value_count"] != len(vals) or r["sample_size_bytes"] != len(blob) or len(blob) != 4 * len(vals):
            die(f"{res['label']}: index count/size mismatch")
        for k in ["fieldcount_rejects", "sh_rows", "prn_rows", "other_type_rows"] + \
                [f"sh_reject_{x}" for x in REJECT_KINDS]:
            if r[k] != st.get(k, 0):
                die(f"{res['label']}: {k} build={r[k]} verify={st.get(k, 0)}")
        if r["infotable_data_rows"] != st["data_rows"]:
            die(f"{res['label']}: data_rows build={r['infotable_data_rows']} verify={st['data_rows']}")
        if hashlib.sha256(blob).hexdigest() != r["sha256"]:
            die(f"{res['label']}: sha256 mismatch")
        # stored-dtype statistics, recomputed from the bytes on disk
        stored = array.array("I")
        stored.frombytes(blob)
        if sys.byteorder != "little":
            stored.byteswap()
        s = sorted(stored)
        distinct = len(set(s))
        zeros = s.count(0) if s[0] == 0 else 0
        gt16 = sum(1 for v in s if v > 0xFFFF)
        if (r["min"], r["max"], r["median"], r["distinct_values"]) != (s[0], s[-1], s[len(s) // 2], distinct):
            die(f"{res['label']}: index min/max/median/distinct mismatch")
        if r["zero_values"] != zeros or r["values_gt_65535"] != gt16:
            die(f"{res['label']}: zero / >65535 counts mismatch")
        if s[0] == s[-1] or distinct < 1000:
            die(f"{res['label']}: degenerate sample (distinct={distinct})")
        top = Counter(stored).most_common(1)[0][1]
        if top > 0.5 * len(s):
            die(f"{res['label']}: one value fills {top / len(s):.1%} of the sample")
        if s[-1] <= 0xFFFF or gt16 < 0.01 * len(s):
            die(f"{res['label']}: hollow uint32 (only {gt16} values above 65535)")
        tv += len(s)
        tb += len(blob)
        print(f"verified {res['label']}: values={len(s)} distinct={distinct} zeros={zeros} "
              f">65535={gt16 / len(s):.1%} max={s[-1]} rejects={st.get('sh_rejects_total', 0)}", flush=True)
    ser = read_manifest_series(args.manifest)
    if ser["sample_count"] != len(rows) or ser["total_size_bytes"] != tb:
        die(f"manifest sample_count/total_size_bytes {ser['sample_count']}/{ser['total_size_bytes']} "
            f"!= realized {len(rows)}/{tb}")
    if (ser["numeric_kind"], ser["bit_width"], ser["endianness"]) != ("uint", 32, "little"):
        die("manifest series dtype mismatch")
    med = sorted(r["value_count"] for r in rows)[len(rows) // 2]
    if tv < 10000 or med < 1000:
        die("below acceptance floor")
    if tb > 1_000_000_000:
        die("primary output exceeds 1 GB")
    print(f"VERIFY OK samples={len(rows)} values={tv} bytes={tb}")


def cmd_validate_zip(args):
    resources = {r["zip_name"]: r for r in read_resources(args.resources)}
    name = os.path.basename(args.zip)
    res = resources.get(name)
    if res is None:
        die(f"{name} not pinned")
    if os.path.getsize(args.zip) != res["size_bytes"]:
        die(f"{name}: size mismatch")
    if res["sha256"]:
        h = hashlib.sha256()
        with open(args.zip, "rb") as fh:
            for c in iter(lambda: fh.read(CHUNK), b""):
                h.update(c)
        if h.hexdigest() != res["sha256"]:
            die(f"{name}: sha256 {h.hexdigest()} != pinned {res['sha256']}")
    try:
        zf = zipfile.ZipFile(args.zip)
    except zipfile.BadZipFile as e:
        die(f"{name}: not a zip ({e})")
    with zf:
        names = [n.rsplit("/", 1)[-1] for n in zf.namelist()]
        for need in ("INFOTABLE.tsv", "SUBMISSION.tsv", "FORM13F_metadata.json", "FORM13F_readme.htm"):
            if need not in names:
                die(f"{name}: member {need} missing")
        info = zf.getinfo(res["infotable_member"])
        if f"{info.CRC:08x}" != res["infotable_crc32"] or info.file_size != res["infotable_uncompressed_bytes"]:
            die(f"{name}: INFOTABLE central-directory CRC/size differ from pin")
        check_metadata(zf)
        _, sst = load_submissions(zf, res)
        crc = 0
        first = None
        with zf.open(res["infotable_member"]) as fh:
            while True:
                c = fh.read(CHUNK)
                if not c:
                    break
                if first is None:
                    first = c[:4096]
                crc = zlib.crc32(c, crc)
        if f"{crc & 0xffffffff:08x}" != res["infotable_crc32"]:
            die(f"{name}: INFOTABLE inflate CRC mismatch")
        check_header(first.split(b"\n", 1)[0].rstrip(b"\r").lstrip(b"\xef\xbb\xbf").decode("ascii").split("\t"))
    print(f"validated {name}: submissions={sst['submissions']} filing_dates={sst['min_filing_date']}.."
          f"{sst['max_filing_date']} outside_window={sst['filings_outside_window']} types={sst['submissions_by_type']}")


# --------------------------------------------------------------------------
def cmd_selftest(_args):
    """Synthetic zip: BOM, mixed line endings, odd issuer bytes, a short row,
    PRN and odd-type rows, every SH reject class, 2^32-1 / 2^32 boundary."""
    hdr = "\t".join(EXPECTED_HEADER)
    rows = []
    expect = []

    def row(acc, sk, amt, typ):
        return f"{acc}\t{sk}\tACME é™ CORP #{sk}\tCOM\t00000000{sk % 10}\t\t{sk * 3}\t{amt}\t{typ}\t\tSOLE\t\t1\t0\t0"

    for i in range(3000):
        v = (i * 7919) % 100000 * 37 + i
        if i % 97 == 0:
            v = 3_000_000_000 + i * 12_345
        if i == 6:
            v = 0
        if i == 7:
            v = 0xFFFFFFFF
        amt = str(v)
        if i == 8:
            amt, v = "00042", 42
        rows.append(row(f"0000000001-17-00000{i % 3}", i, amt, "SH"))
        expect.append(v)
    extras = [
        "0000000001-17-000000\t9\tSHORT ROW\tCOM",
        row("0000000001-17-000000", 9001, "", "SH"),
        row("0000000001-17-000001", 9002, "12.5", "SH"),
        row("0000000001-17-000001", 9003, "1.5E+07", "SH"),
        row("0000000001-17-000001", 9004, "-3", "SH"),
        row("0000000001-17-000002", 9005, "4294967296", "SH"),
        row("0000000001-17-000002", 9006, "1,000", "SH"),
        row("0000000001-17-000002", 9007, "500000", "PRN"),
        row("0000000001-17-000002", 9008, "700", "sh"),
    ]
    lines = rows[:10] + extras + rows[10:]
    body = "\ufeff" + hdr + "\r\n" + "".join(l + ("\r\n" if k % 2 else "\n") for k, l in enumerate(lines))
    subs = "ACCESSION_NUMBER\tFILING_DATE\tSUBMISSIONTYPE\tCIK\tPERIODOFREPORT\n" + "".join(
        f"0000000001-17-00000{k}\t1{k}-FEB-2017\t13F-HR{'/A' if k == 2 else ''}\t1\t31-DEC-2016\n" for k in range(3))
    meta = {"tables": [{"url": "INFOTABLE.tsv", "tableSchema": {"columns": [
        {"name": "SSHPRNAMT", "dc:description": "Number of Shares or principal amount"},
        {"name": "SSHPRNAMTTYPE", "dc:description": "Shares (SH) or principal amount (PRN) type SH/PRN"}]}}]}
    with tempfile.TemporaryDirectory() as td:
        zp = os.path.join(td, "2017q1_form13f.zip")
        info_bytes = body.encode("utf-8")
        with zipfile.ZipFile(zp, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("INFOTABLE.tsv", info_bytes)
            zf.writestr("SUBMISSION.tsv", subs)
            zf.writestr("FORM13F_metadata.json", json.dumps(meta))
            zf.writestr("FORM13F_readme.htm", "<p>SSHPRNAMT Number of shares or\nprincipal amount. NUMBER(16)</p>")
        res = {"label": "2017q1", "ws": dt.date(2017, 1, 1), "we": dt.date(2017, 3, 31),
               "infotable_member": "INFOTABLE.tsv", "infotable_crc32": f"{zlib.crc32(info_bytes):08x}",
               "infotable_uncompressed_bytes": len(info_bytes)}
        global CHUNK, MAX_FIELDCOUNT_REJECT_FRAC, MAX_SH_REJECT_FRAC
        saved = (CHUNK, MAX_FIELDCOUNT_REJECT_FRAC, MAX_SH_REJECT_FRAC)
        CHUNK = 777  # force many chunk boundaries
        MAX_FIELDCOUNT_REJECT_FRAC = MAX_SH_REJECT_FRAC = 0.01  # tiny synthetic file
        try:
            vals, st, types, _, ttok, ex = build_one(zp, res)
            assert list(vals) == expect, "build parser values differ"
            assert st["fieldcount_rejects"] == 1 and st["prn_rows"] == 1 and st["other_type_rows"] == 1, st
            assert ttok == {"sh": 1}, ttok
            want = {"missing": 1, "decimal": 1, "scientific": 1, "negative": 1, "overflow_ge_2p32": 1,
                    "other_malformed": 1}
            for k, n in want.items():
                assert st[f"sh_reject_{k}"] == n, (k, st)
            assert st["sh_rows"] == 3006 and st["data_rows"] == 3009, st
            assert st["zero_values"] == 1 and st["leading_zero_tokens"] == 1, st
            assert types == {"13F-HR": 2000, "13F-HR/A": 1000}, types
            assert len(ex) == 6
            v2, st2 = verify_values(zp, res)
            assert v2 == expect, "verify parser values differ"
            for k in ["data_rows", "fieldcount_rejects", "sh_rows", "prn_rows", "other_type_rows"] + \
                    [f"sh_reject_{x}" for x in REJECT_KINDS]:
                assert st2.get(k, 0) == st.get(k, 0), (k, st2.get(k), st.get(k))
            blob = pack_le(vals)
            assert blob == b"".join(v.to_bytes(4, "little") for v in expect)
            assert blob[7 * 4:8 * 4] == b"\xff\xff\xff\xff"
            # threshold enforcement at the real limit
            MAX_SH_REJECT_FRAC = saved[2]
            try:
                check_thresholds("synthetic", st)
                raise AssertionError("reject threshold not enforced")
            except SystemExit:
                pass
        finally:
            CHUNK, MAX_FIELDCOUNT_REJECT_FRAC, MAX_SH_REJECT_FRAC = saved
    for t, k in [("1", "ok"), ("4294967295", "ok"), ("4294967296", "overflow_ge_2p32"), ("-0", "negative"),
                 ("3.", "decimal"), (".5", "decimal"), ("2e5", "scientific"), ("1.2E-3", "scientific"),
                 ("12a", "other_malformed"), ("١٢", "other_malformed"), (" 12", "other_malformed")]:
        kb, _ = classify_b(t.encode("utf-8"))
        ks, _ = classify_s(t)
        assert kb == ks == k, (t, kb, ks, k)
    print("selftest OK: build and verify parsers agree on synthetic zip "
          "(3000 SH values incl. 2^32-1, 1 PRN, 1 odd type, 6 reject classes, 1 short row)")


def main():
    ap = argparse.ArgumentParser()
    sp = ap.add_subparsers(dest="cmd", required=True)
    p = sp.add_parser("validate-zip")
    p.add_argument("--resources", required=True)
    p.add_argument("--zip", required=True)
    p = sp.add_parser("build")
    for a in ("--resources", "--downloads", "--samples-dir", "--index", "--stats", "--data-root"):
        p.add_argument(a, required=True)
    p = sp.add_parser("verify")
    for a in ("--resources", "--downloads", "--samples-dir", "--index", "--manifest", "--data-root"):
        p.add_argument(a, required=True)
    sp.add_parser("selftest")
    args = ap.parse_args()
    {"validate-zip": cmd_validate_zip, "build": cmd_build, "verify": cmd_verify,
     "selftest": cmd_selftest}[args.cmd](args)


if __name__ == "__main__":
    main()
