#!/usr/bin/env python3
"""SEC Form D data sets -> OFFERING.tsv TOTALAMOUNTSOLD / TOTALOFFERINGAMOUNT
(whole US dollars) as int64 little-endian, one sample per quarterly data set
per column.

Subcommands:
  cd-entry      parse a range-fetched zip tail, print the OFFERING.tsv entry (discover.sh)
  validate-zip  structural / semantic check of one downloaded zip (download.sh)
  build         one int64 sample per quarter per series + samples.jsonl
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
import struct
import sys
import tempfile
import zipfile
import zlib
from collections import Counter

DATASET_ID = "sec_formd_offering_amount_sold_usd_i64"
# series_id -> source column
SERIES = {
    "formd_total_amount_sold_usd_i64": "TOTALAMOUNTSOLD",
    "formd_total_offering_amount_usd_i64": "TOTALOFFERINGAMOUNT",
}
FIRST_LABEL, LAST_LABEL = "2014q1", "2026q3"
REQUIRED_OFFERING_COLS = ["ACCESSIONNUMBER", "ISAMENDMENT", "TOTALOFFERINGAMOUNT", "TOTALAMOUNTSOLD"]
REQUIRED_SUBMISSION_COLS = ["ACCESSIONNUMBER", "FILING_DATE", "SUBMISSIONTYPE"]
REQUIRED_MEMBERS = ["OFFERING.tsv", "FORMDSUBMISSION.tsv", "ISSUERS.tsv"]
INDEFINITE = b"Indefinite"
# Fatal thresholds (fractions of OFFERING data rows in one data set).
MAX_FIELDCOUNT_REJECT_FRAC = 0.0005
MAX_BAD_FRAC = 0.01            # empty + malformed (non-integer, not 'Indefinite') per column
MAX_UNMATCHED_ACCESSION_FRAC = 0.001
MAX_OUT_OF_WINDOW_FILING_FRAC = 0.01
MIN_VALUES_PER_SAMPLE = 1000
INT64_MIN, INT64_MAX = -(1 << 63), (1 << 63) - 1
MONTHS = {m: i for i, m in enumerate(
    ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"], 1)}
INT_RE = re.compile(rb"^-?[0-9]+$")
DEC_RE = re.compile(rb"^-?[0-9]*\.[0-9]+$|^-?[0-9]+\.$")
CHUNK = 1 << 20


def die(msg):
    sys.exit(f"FATAL: {msg}")


def expected_labels():
    out = []
    y, q = int(FIRST_LABEL[:4]), int(FIRST_LABEL[5])
    while True:
        lab = f"{y}q{q}"
        out.append(lab)
        if lab == LAST_LABEL:
            return out
        q += 1
        if q == 5:
            y, q = y + 1, 1


EXPECTED_LABELS = expected_labels()


def quarter_window(label):
    y, q = int(label[:4]), int(label[5])
    start = dt.date(y, 3 * q - 2, 1)
    end = (dt.date(y + 1, 1, 1) if q == 4 else dt.date(y, 3 * q + 1, 1)) - dt.timedelta(days=1)
    return start, end


def read_resources(path):
    lines = open(path, encoding="utf-8").read().splitlines()
    hdr = lines[0].split("\t")
    rows = [dict(zip(hdr, ln.split("\t"))) for ln in lines[1:] if ln.strip()]
    labels = [r["label"] for r in rows]
    if labels != EXPECTED_LABELS:
        die(f"resources.tsv labels {labels[:3]}..{labels[-3:]} ({len(labels)}) != expected "
            f"{FIRST_LABEL}..{LAST_LABEL} ({len(EXPECTED_LABELS)})")
    for r in rows:
        r["size_bytes"] = int(r["size_bytes"])
        r["offering_uncompressed_bytes"] = int(r["offering_uncompressed_bytes"])
        r["offering_compressed_bytes"] = int(r["offering_compressed_bytes"])
        r["ws"], r["we"] = quarter_window(r["label"])
        r["zip_name"] = r["url"].rsplit("/", 1)[1]
        if r["zip_name"] != f"{r['label']}_d.zip":
            die(f"{r['label']}: unexpected zip name {r['zip_name']}")
        if r["offering_member"].rsplit("/", 1)[-1] != "OFFERING.tsv":
            die(f"{r['label']}: pinned member is not OFFERING.tsv")
    return rows


_ISO_DATE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})(?:[ T]\d{2}:\d{2}:\d{2}(?:\.\d+)?)?$")
_DMY_DATE = re.compile(r"^(\d{1,2})-([A-Za-z]{3})-(\d{4})(?:[ T]\d{2}:\d{2}:\d{2}(?:\.\d+)?)?$")


def parse_filing_date(s):
    """FILING_DATE drifts by era: 'YYYY-MM-DD HH:MM:SS' (2014q1, observed) and
    'DD-MON-YYYY' (recent eras). Any other shape is fatal (no guessing)."""
    s = s.strip()
    m = _ISO_DATE.match(s)
    if m:
        return dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    m = _DMY_DATE.match(s)
    if m and m.group(2).upper() in MONTHS:
        return dt.date(int(m.group(3)), MONTHS[m.group(2).upper()], int(m.group(1)))
    die(f"unrecognized FILING_DATE format: {s!r}")


def find_member(zf, basename):
    hits = [n for n in zf.namelist() if n.rsplit("/", 1)[-1] == basename]
    if len(hits) != 1:
        die(f"expected exactly one {basename} in zip, found {hits}")
    return hits[0]


def load_submissions(zf, res):
    """accession -> submission type; check filing dates fall in the quarter."""
    raw = zf.read(find_member(zf, "FORMDSUBMISSION.tsv")).decode("utf-8", "surrogateescape")
    lines = raw.split("\n")
    hdr = lines[0].lstrip("\ufeff").rstrip("\r").split("\t")
    for c in REQUIRED_SUBMISSION_COLS:
        if c not in hdr:
            die(f"{res['label']}: FORMDSUBMISSION.tsv header lacks {c}: {hdr}")
    ia, idt, ity = (hdr.index(c) for c in REQUIRED_SUBMISSION_COLS)
    subs = {}
    out_of_window = bad_lines = 0
    dmin = dmax = None
    for ln in lines[1:]:
        ln = ln.rstrip("\r")
        if not ln:
            continue
        f = ln.split("\t")
        if len(f) != len(hdr):
            bad_lines += 1
            continue
        fd = parse_filing_date(f[idt])
        if not (res["ws"] <= fd <= res["we"]):
            out_of_window += 1
        dmin = fd if dmin is None or fd < dmin else dmin
        dmax = fd if dmax is None or fd > dmax else dmax
        subs[f[ia]] = f[ity].strip()
    if not subs:
        die(f"{res['label']}: empty FORMDSUBMISSION.tsv")
    if bad_lines > MAX_FIELDCOUNT_REJECT_FRAC * len(subs) + 1:
        die(f"{res['label']}: FORMDSUBMISSION.tsv field-count mismatches {bad_lines}")
    if out_of_window > MAX_OUT_OF_WINDOW_FILING_FRAC * len(subs):
        die(f"{res['label']}: {out_of_window}/{len(subs)} filings outside quarter {res['ws']}..{res['we']}")
    return subs, {"submissions": len(subs), "submission_fieldcount_mismatch": bad_lines,
                  "filings_outside_quarter": out_of_window,
                  "min_filing_date": dmin.isoformat(), "max_filing_date": dmax.isoformat()}


def check_pin(zf, res):
    member = find_member(zf, "OFFERING.tsv")
    if member != res["offering_member"]:
        die(f"{res['label']}: OFFERING member {member!r} != pinned {res['offering_member']!r}")
    info = zf.getinfo(member)
    if (f"{info.CRC:08x}" != res["offering_crc32"] or info.file_size != res["offering_uncompressed_bytes"]
            or info.compress_size != res["offering_compressed_bytes"]):
        die(f"{res['label']}: OFFERING central-directory CRC/sizes differ from pin")
    return member


# --------------------------------------------------------------------------
# Build parser: bytes, chunked split on b"\n", split on b"\t" only, regexes.
# --------------------------------------------------------------------------
def classify_bytes(tok):
    if tok == b"":
        return "missing"
    if INT_RE.match(tok):
        return "int"
    if tok == INDEFINITE:
        return "indefinite"
    if DEC_RE.match(tok):
        return "decimal"
    return "malformed"


def build_one(zip_path, res):
    with zipfile.ZipFile(zip_path) as zf:
        subs, sub_stats = load_submissions(zf, res)
        member = check_pin(zf, res)
        vals = {sid: array.array("q") for sid in SERIES}
        st = {sid: Counter() for sid in SERIES}
        common = Counter()
        types = Counter()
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
                        names = [h.decode("ascii").strip() for h in hdr]
                        for c in REQUIRED_OFFERING_COLS:
                            if names.count(c) != 1:
                                die(f"{res['label']}: OFFERING header must contain {c} once: {names}")
                        nf = len(hdr)
                        icol = {sid: names.index(col) for sid, col in SERIES.items()}
                        iacc = names.index("ACCESSIONNUMBER")
                        continue
                    if not ln:
                        common["blank_lines"] += 1
                        continue
                    common["data_rows"] += 1
                    f = ln.split(b"\t")
                    if len(f) != nf:
                        common["fieldcount_rejects"] += 1
                        continue
                    acc = f[iacc].decode("ascii", "replace").strip()
                    t = subs.get(acc)
                    if t is None:
                        common["unmatched_accession_rows"] += 1
                        types["UNMATCHED"] += 1
                    else:
                        types[t] += 1
                    for sid, ic in icol.items():
                        tok = f[ic]
                        k = classify_bytes(tok)
                        s = st[sid]
                        if k != "int":
                            s[k + "_rows"] += 1
                            continue
                        v = int(tok)
                        if v < INT64_MIN or v > INT64_MAX:
                            die(f"{res['label']}: {SERIES[sid]} {tok!r} outside int64")
                        vals[sid].append(v)
                        if v < 0:
                            s["negative_values"] += 1
                        elif v == 0:
                            s["zero_values"] += 1
                        if v >= (1 << 31):
                            s["values_ge_2p31"] += 1
                        if v >= (1 << 32):
                            s["values_ge_2p32"] += 1
                if not chunk:
                    break
        if f"{crc & 0xffffffff:08x}" != res["offering_crc32"]:
            die(f"{res['label']}: streamed OFFERING CRC mismatch")
    rows = common["data_rows"]
    if rows == 0:
        die(f"{res['label']}: no data rows")
    if common["fieldcount_rejects"] > MAX_FIELDCOUNT_REJECT_FRAC * rows:
        die(f"{res['label']}: fieldcount_rejects={common['fieldcount_rejects']} of {rows}")
    if common["unmatched_accession_rows"] > MAX_UNMATCHED_ACCESSION_FRAC * rows:
        die(f"{res['label']}: unmatched_accession_rows={common['unmatched_accession_rows']} of {rows}")
    for sid in SERIES:
        s = st[sid]
        bad = s["missing_rows"] + s["decimal_rows"] + s["malformed_rows"]
        if bad > MAX_BAD_FRAC * rows:
            die(f"{res['label']}: {SERIES[sid]} empty+decimal+malformed rows {bad} exceed {MAX_BAD_FRAC:.2%} of {rows}")
        if SERIES[sid] == "TOTALAMOUNTSOLD" and s["indefinite_rows"]:
            die(f"{res['label']}: TOTALAMOUNTSOLD has 'Indefinite' tokens (unexpected schema)")
    return vals, {sid: dict(s) for sid, s in st.items()}, dict(common), dict(types), sub_stats


def summarize(vals):
    s = sorted(vals)
    n = len(s)
    return {"min": s[0], "max": s[-1], "median": s[n // 2], "distinct_values": len(set(s))}


def pack_le(vals):
    a = array.array("q", vals)
    if sys.byteorder != "little":
        a.byteswap()
    return a.tobytes()


STAT_KEYS = ("missing_rows", "indefinite_rows", "decimal_rows", "malformed_rows",
             "negative_values", "zero_values", "values_ge_2p31", "values_ge_2p32")


def cmd_build(args):
    resources = read_resources(args.resources)
    for sid in SERIES:
        os.makedirs(os.path.join(args.samples_dir, sid), exist_ok=True)
    os.makedirs(os.path.dirname(args.index), exist_ok=True)
    os.makedirs(os.path.dirname(args.stats), exist_ok=True)
    index_rows = []
    all_stats = {}
    for res in resources:
        zp = os.path.join(args.downloads, res["zip_name"])
        if not os.path.isfile(zp) or os.path.getsize(zp) != res["size_bytes"]:
            die(f"missing or wrong-size local zip {zp}")
        vals, st, common, types, sub_stats = build_one(zp, res)
        all_stats[res["label"]] = {"common": common, "rows_by_submission_type": types,
                                   "submissions": sub_stats, "series": {}}
        msg = [f"{res['label']}: rows={common['data_rows']} rejects={common.get('fieldcount_rejects', 0)} "
               f"types={types}"]
        for sid, col in SERIES.items():
            v = vals[sid]
            if len(v) < MIN_VALUES_PER_SAMPLE:
                die(f"{res['label']}: {col} only {len(v)} values")
            payload = pack_le(v)
            out = os.path.join(args.samples_dir, sid, f"{res['label']}.bin")
            with open(out + ".tmp", "wb") as fh:
                fh.write(payload)
            os.replace(out + ".tmp", out)
            summ = summarize(v)
            s = st[sid]
            row = {
                "dataset_id": DATASET_ID, "series_id": sid,
                "sample_path": os.path.relpath(out, args.data_root),
                "numeric_kind": "int", "bit_width": 64, "endianness": "little",
                "element_size_bytes": 8, "sample_size_bytes": len(payload), "value_count": len(v),
                "data_set": res["label"], "window_start": res["ws"].isoformat(), "window_end": res["we"].isoformat(),
                "source_zip": res["zip_name"], "source_member": res["offering_member"], "source_field": col,
                "offering_data_rows": common["data_rows"],
                "fieldcount_rejects": common.get("fieldcount_rejects", 0),
                **{k: s.get(k, 0) for k in STAT_KEYS},
                "rows_by_submission_type": types,
                **summ,
                "sha256": hashlib.sha256(payload).hexdigest(),
            }
            index_rows.append(row)
            all_stats[res["label"]]["series"][sid] = {**{k: s.get(k, 0) for k in STAT_KEYS}, **summ,
                                                      "value_count": len(v)}
            msg.append(f"  {col}: values={len(v)} empty={s.get('missing_rows', 0)} indefinite={s.get('indefinite_rows', 0)} "
                       f"decimal={s.get('decimal_rows', 0)} malformed={s.get('malformed_rows', 0)} "
                       f"zero={s.get('zero_values', 0)} ge2^32={s.get('values_ge_2p32', 0)} "
                       f"({s.get('values_ge_2p32', 0) / len(v):.3%}) max={summ['max']} distinct={summ['distinct_values']}")
        print("\n".join(msg), flush=True)
    with open(args.index + ".tmp", "w") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    os.replace(args.index + ".tmp", args.index)
    totals = {}
    for sid in SERIES:
        rs = [r for r in index_rows if r["series_id"] == sid]
        tv = sum(r["value_count"] for r in rs)
        tb = sum(r["sample_size_bytes"] for r in rs)
        g32 = sum(r["values_ge_2p32"] for r in rs)
        totals[sid] = {"samples": len(rs), "values": tv, "bytes": tb, "values_ge_2p32": g32,
                       "share_ge_2p32": g32 / tv,
                       "excluded": {k: sum(r[k] for r in rs) for k in
                                    ("missing_rows", "indefinite_rows", "decimal_rows", "malformed_rows")}}
        print(f"TOTAL {sid}: samples={len(rs)} values={tv} bytes={tb} ge2^32={g32} ({g32 / tv:.4%}) "
              f"excluded={totals[sid]['excluded']}")
    all_stats["_totals"] = totals
    with open(args.stats, "w") as fh:
        json.dump(all_stats, fh, indent=1, sort_keys=True)


# --------------------------------------------------------------------------
# Verify parser: text mode (TextIOWrapper), str.split("\t"), columns located
# again by name, integrality via str methods + int().
# --------------------------------------------------------------------------
def classify_str(t):
    if not t:
        return "missing"
    body = t[1:] if t.startswith("-") else t
    if body and body.isascii() and body.isdigit():
        return "int"
    if t == "Indefinite":
        return "indefinite"
    if body.count(".") == 1 and body.replace(".", "").isascii() and body.replace(".", "").isdigit() and body != ".":
        return "decimal"
    return "malformed"


def verify_values(zip_path, res):
    with zipfile.ZipFile(zip_path) as zf:
        if zf.testzip() is not None:
            die(f"{res['label']}: zip CRC test failed")
        subs, _ = load_submissions(zf, res)
        member = check_pin(zf, res)
        with zf.open(member) as raw:
            txt = io.TextIOWrapper(raw, encoding="utf-8", errors="surrogateescape", newline="\n")
            header = [h.strip() for h in txt.readline().rstrip("\n").rstrip("\r").lstrip("\ufeff").split("\t")]
            cols = {sid: header.index(col) for sid, col in SERIES.items()}
            acol = header.index("ACCESSIONNUMBER")
            width = len(header)
            out = {sid: [] for sid in SERIES}
            cnt = {sid: Counter() for sid in SERIES}
            rows = rej = unmatched = 0
            for line in txt:
                line = line[:-1] if line.endswith("\n") else line
                line = line[:-1] if line.endswith("\r") else line
                if line == "":
                    continue
                rows += 1
                parts = line.split("\t")
                if len(parts) != width:
                    rej += 1
                    continue
                if parts[acol].strip() not in subs:
                    unmatched += 1
                for sid, c in cols.items():
                    k = classify_str(parts[c])
                    if k == "int":
                        out[sid].append(int(parts[c]))
                    else:
                        cnt[sid][k + "_rows"] += 1
    return out, cnt, {"data_rows": rows, "fieldcount_rejects": rej, "unmatched_accession_rows": unmatched}


def read_manifest_series(path):
    import tomllib
    with open(path, "rb") as fh:
        m = tomllib.load(fh)
    if m.get("dataset_id") != DATASET_ID:
        die("manifest dataset_id mismatch")
    ser = {s["id"]: s for s in m["series"]}
    if set(ser) != set(SERIES):
        die(f"manifest series {sorted(ser)} != {sorted(SERIES)}")
    for sid, col in SERIES.items():
        if ser[sid].get("source_field") != col or ser[sid].get("role") != "primary":
            die(f"manifest {sid}: source_field/role mismatch")
    return ser


def cmd_verify(args):
    resources = read_resources(args.resources)
    rows = [json.loads(l) for l in open(args.index) if l.strip()]
    by = {(r["series_id"], r["data_set"]): r for r in rows}
    if len(by) != len(rows) or len(rows) != len(SERIES) * len(EXPECTED_LABELS):
        die(f"index has {len(rows)} rows, expected {len(SERIES) * len(EXPECTED_LABELS)} unique")
    for sid in SERIES:
        on_disk = sorted(os.listdir(os.path.join(args.samples_dir, sid)))
        if on_disk != sorted(f"{l}.bin" for l in EXPECTED_LABELS):
            die(f"{sid}: unexpected sample files on disk ({len(on_disk)})")
    tot = {sid: Counter() for sid in SERIES}
    for res in resources:
        zp = os.path.join(args.downloads, res["zip_name"])
        vals, cnt, common = verify_values(zp, res)
        n = common["data_rows"]
        if common["fieldcount_rejects"] > MAX_FIELDCOUNT_REJECT_FRAC * n:
            die(f"{res['label']}: too many field-count rejects")
        if common["unmatched_accession_rows"] > MAX_UNMATCHED_ACCESSION_FRAC * n:
            die(f"{res['label']}: too many rows whose accession is not in FORMDSUBMISSION.tsv")
        line = [f"verified {res['label']}: rows={n}"]
        for sid, col in SERIES.items():
            r = by[(sid, res["label"])]
            v = vals[sid]
            c = cnt[sid]
            blob = open(os.path.join(args.data_root, r["sample_path"]), "rb").read()
            if blob != pack_le(v):
                die(f"{res['label']} {col}: sample bytes differ from independent re-derivation")
            want = {"dataset_id": DATASET_ID, "numeric_kind": "int", "bit_width": 64,
                    "endianness": "little", "element_size_bytes": 8, "source_field": col}
            for k, w in want.items():
                if r[k] != w:
                    die(f"{res['label']} {col}: index {k}={r[k]!r} != {w!r}")
            if r["sample_path"] != os.path.join("samples", DATASET_ID, sid, f"{res['label']}.bin"):
                die(f"{res['label']} {col}: unexpected sample_path {r['sample_path']}")
            if r["value_count"] != len(v) or r["sample_size_bytes"] != len(blob) or len(blob) != 8 * len(v):
                die(f"{res['label']} {col}: index count/size mismatch")
            if r["offering_data_rows"] != n or r["fieldcount_rejects"] != common["fieldcount_rejects"]:
                die(f"{res['label']}: row/reject counts build={r['offering_data_rows']}/{r['fieldcount_rejects']} "
                    f"verify={n}/{common['fieldcount_rejects']}")
            for k in ("missing_rows", "indefinite_rows", "decimal_rows", "malformed_rows"):
                if r[k] != c.get(k, 0):
                    die(f"{res['label']} {col}: {k} build={r[k]} verify={c.get(k, 0)}")
            bad = c["missing_rows"] + c["decimal_rows"] + c["malformed_rows"]
            if bad > MAX_BAD_FRAC * n:
                die(f"{res['label']} {col}: too many empty/decimal/malformed tokens ({bad})")
            if col == "TOTALAMOUNTSOLD" and c["indefinite_rows"]:
                die(f"{res['label']}: TOTALAMOUNTSOLD has 'Indefinite' tokens")
            if len(v) + sum(c.values()) + common["fieldcount_rejects"] != n:
                die(f"{res['label']} {col}: kept + excluded + rejects != rows")
            if hashlib.sha256(blob).hexdigest() != r["sha256"]:
                die(f"{res['label']} {col}: sha256 mismatch")
            if len(v) < MIN_VALUES_PER_SAMPLE:
                die(f"{res['label']} {col}: only {len(v)} values")
            s = sorted(v)
            distinct = len(set(s))
            if s[0] == s[-1] or distinct < 500:
                die(f"{res['label']} {col}: degenerate sample (distinct={distinct})")
            if (r["min"], r["max"], r["median"], r["distinct_values"]) != (s[0], s[-1], s[len(s) // 2], distinct):
                die(f"{res['label']} {col}: index min/max/median/distinct mismatch")
            top = Counter(v).most_common(1)[0][1]
            if top > 0.5 * len(v):
                die(f"{res['label']} {col}: one value fills {top / len(v):.1%} of the sample")
            neg = sum(1 for x in v if x < 0)
            zero = sum(1 for x in v if x == 0)
            ge32 = sum(1 for x in v if x >= (1 << 32))
            if (neg, zero, ge32) != (r["negative_values"], r["zero_values"], r["values_ge_2p32"]):
                die(f"{res['label']} {col}: negative/zero/ge2^32 counts mismatch")
            t = tot[sid]
            t["samples"] += 1
            t["values"] += len(v)
            t["bytes"] += len(blob)
            t["ge32"] += ge32
            t["samples_with_ge32"] += 1 if ge32 else 0
            for k, x in c.items():
                t[k] += x
            line.append(f"{col}={len(v)} (distinct={distinct} ge2^32={ge32} max={s[-1]} "
                        f"excl={dict(c)})")
        print(" ".join(line), flush=True)
    ser = read_manifest_series(args.manifest)
    for sid in SERIES:
        t = tot[sid]
        if ser[sid]["sample_count"] != t["samples"] or ser[sid]["total_size_bytes"] != t["bytes"]:
            die(f"manifest {sid} sample_count/total_size_bytes {ser[sid]['sample_count']}/"
                f"{ser[sid]['total_size_bytes']} != realized {t['samples']}/{t['bytes']}")
        med = sorted(r["value_count"] for r in rows if r["series_id"] == sid)[len(EXPECTED_LABELS) // 2]
        if t["values"] < 10000 or med < 1000:
            die(f"{sid}: below acceptance floor")
        if t["ge32"] == 0:
            die(f"{sid}: no value uses the upper 32 bits (hollow int64)")
        print(f"VERIFY {sid}: samples={t['samples']} values={t['values']} bytes={t['bytes']} "
              f"ge2^32={t['ge32']} ({t['ge32'] / t['values']:.4%}) samples_with_ge2^32={t['samples_with_ge32']} "
              f"excluded: empty={t['missing_rows']} indefinite={t['indefinite_rows']} decimal={t['decimal_rows']} "
              f"malformed={t['malformed_rows']}")
    tb = sum(tot[sid]["bytes"] for sid in SERIES)
    if tb > 1_000_000_000:
        die("primary output exceeds 1 GB")
    print(f"VERIFY OK series={len(SERIES)} samples={sum(tot[s]['samples'] for s in SERIES)} bytes={tb}")


def cmd_validate_zip(args):
    resources = {r["zip_name"]: r for r in read_resources(args.resources)}
    name = os.path.basename(args.zip)
    res = resources.get(name)
    if res is None:
        die(f"{name} not pinned")
    if os.path.getsize(args.zip) != res["size_bytes"]:
        die(f"{name}: size mismatch")
    try:
        zf = zipfile.ZipFile(args.zip)
    except zipfile.BadZipFile as e:
        die(f"{name}: not a zip ({e})")
    with zf:
        for need in REQUIRED_MEMBERS:
            find_member(zf, need)
        member = check_pin(zf, res)
        _, sst = load_submissions(zf, res)
        crc = 0
        first = None
        with zf.open(member) as fh:
            while True:
                c = fh.read(CHUNK)
                if not c:
                    break
                if first is None:
                    first = c[:8192]
                crc = zlib.crc32(c, crc)
        if f"{crc & 0xffffffff:08x}" != res["offering_crc32"]:
            die(f"{name}: OFFERING inflate CRC mismatch")
        hdr = [h.strip() for h in first.split(b"\n", 1)[0].rstrip(b"\r").lstrip(b"\xef\xbb\xbf").decode("ascii").split("\t")]
        for c in REQUIRED_OFFERING_COLS:
            if c not in hdr:
                die(f"{name}: OFFERING header lacks {c}")
    print(f"validated {name}: submissions={sst['submissions']} filing_dates={sst['min_filing_date']}..{sst['max_filing_date']} "
          f"outside_quarter={sst['filings_outside_quarter']}")


def cmd_cd_entry(args):
    """Locate OFFERING.tsv in the central directory of a range-fetched zip tail."""
    tail = open(args.tail, "rb").read()
    base = args.zip_size - len(tail)
    i = tail.rfind(b"PK\x05\x06")
    if i < 0:
        die("no end-of-central-directory record in tail")
    _, _, _, _, n, cdsize, cdoff, _ = struct.unpack("<IHHHHIIH", tail[i:i + 22])
    p = cdoff - base
    if p < 0:
        die("central directory not inside fetched tail")
    hits = []
    for _ in range(n):
        (sig, _, _, _, meth, _, _, crc, cs, us, nl, el, cl, _, _, _, off) = struct.unpack(
            "<IHHHHHHIIIHHHHHII", tail[p:p + 46])
        if sig != 0x02014B50:
            die("bad central-directory signature")
        name = tail[p + 46:p + 46 + nl].decode("utf-8")
        if name.rsplit("/", 1)[-1] == "OFFERING.tsv":
            hits.append((name, crc, us, cs))
        p += 46 + nl + el + cl
    if len(hits) != 1:
        die(f"expected one OFFERING.tsv, found {hits}")
    name, crc, us, cs = hits[0]
    print(f"{name}\t{crc:08x}\t{us}\t{cs}")


# --------------------------------------------------------------------------
def cmd_selftest(_args):
    """Synthetic zip: BOM, CRLF/LF mix, short row, empty / Indefinite /
    decimal / malformed tokens, values beyond 2^32, a negative, zeros, an
    unmatched accession, chunk boundaries."""
    cols = ["ACCESSIONNUMBER", "INDUSTRYGROUPTYPE", "ISAMENDMENT", "MINIMUMINVESTMENTACCEPTED",
            "TOTALOFFERINGAMOUNT", "TOTALAMOUNTSOLD", "TOTALREMAINING", "SALESAMTCLARIFICATIONOFRESP"]
    hdr = "\t".join(cols)
    lines = []
    exp_sold, exp_off = [], []
    for i in range(3000):
        sold = (i * 7919) % 100000 * 125
        if i % 7 == 0:
            sold = 0
        if i % 97 == 0:
            sold = 999_999_750_000 - i
        if i == 5:
            sold = -42
        if i % 3 == 0:
            off = "Indefinite"
        else:
            off = str(1_000_000 * (i % 50) + (6_000_000_000 if i % 101 == 1 else 0))
            exp_off.append(int(off))
        exp_sold.append(sold)
        lines.append(f"0000000001-26-{i % 5:06d}\tOther Ré™\t{'true' if i % 2 else 'false'}\t0\t{off}\t{sold}\tx\tnote {i}")
    extra = [
        "0000000001-26-000000\tSHORT ROW\ttrue",                       # fieldcount reject
        "0000000001-26-000001\tX\tfalse\t0\t\t\tx\t",                  # both empty
        "0000000001-26-000002\tX\tfalse\t0\t125000.00\t125000.00\tx\t",  # both decimal
        "0000000001-26-000003\tX\tfalse\t0\tabc\t1,000\tx\t",          # both malformed
        "0000000009-26-000009\tX\tfalse\t0\t7\t8\tx\t",                # unmatched accession (kept)
    ]
    exp_sold.append(8)
    exp_off.append(7)
    all_lines = lines[:10] + extra[:4] + lines[10:] + extra[4:]
    body = "\ufeff" + hdr + "\r\n" + "".join(l + ("\r\n" if k % 2 else "\n") for k, l in enumerate(all_lines))
    subs = "ACCESSIONNUMBER\tFILE_NUM\tFILING_DATE\tSUBMISSIONTYPE\n" + "".join(
        f"0000000001-26-{k:06d}\t021-1   \t"
        f"{(f'{10 + k}-AUG-2026') if k % 2 else (f'2026-08-{10 + k} 17:30:58')}\t"
        f"{'D/A' if k % 2 else 'D'}\n" for k in range(5))
    with tempfile.TemporaryDirectory() as td:
        zp = os.path.join(td, "2026q3_d.zip")
        ob = body.encode("utf-8")
        with zipfile.ZipFile(zp, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("2026Q3_d/OFFERING.tsv", ob)
            zf.writestr("2026Q3_d/FORMDSUBMISSION.tsv", subs)
            zf.writestr("2026Q3_d/ISSUERS.tsv", "ACCESSIONNUMBER\n")
        info = zipfile.ZipFile(zp).getinfo("2026Q3_d/OFFERING.tsv")
        ws, we = quarter_window("2026q3")
        res = {"label": "2026q3", "ws": ws, "we": we, "offering_member": "2026Q3_d/OFFERING.tsv",
               "offering_crc32": f"{zlib.crc32(ob):08x}", "offering_uncompressed_bytes": len(ob),
               "offering_compressed_bytes": info.compress_size}
        # central-directory reader used by discover.sh
        size = os.path.getsize(zp)
        global CHUNK, MAX_FIELDCOUNT_REJECT_FRAC, MAX_UNMATCHED_ACCESSION_FRAC
        old = (CHUNK, MAX_FIELDCOUNT_REJECT_FRAC, MAX_UNMATCHED_ACCESSION_FRAC)
        CHUNK = 777  # force many chunk boundaries
        MAX_FIELDCOUNT_REJECT_FRAC = MAX_UNMATCHED_ACCESSION_FRAC = 0.01  # tiny synthetic file
        vals, st, common, types, _ = build_one(zp, res)
        assert list(vals["formd_total_amount_sold_usd_i64"]) == exp_sold, "build sold values differ"
        assert list(vals["formd_total_offering_amount_usd_i64"]) == exp_off, "build offering values differ"
        so, of = st["formd_total_amount_sold_usd_i64"], st["formd_total_offering_amount_usd_i64"]
        assert common["fieldcount_rejects"] == 1 and common["data_rows"] == 3005, common
        assert common["unmatched_accession_rows"] == 1, common
        assert so["missing_rows"] == so["decimal_rows"] == so["malformed_rows"] == 1, so
        assert so.get("indefinite_rows", 0) == 0 and so["negative_values"] == 1, so
        assert of["indefinite_rows"] == 1000 and of["decimal_rows"] == 1 and of["malformed_rows"] == 1, of
        assert so["values_ge_2p32"] == sum(1 for v in exp_sold if v >= 1 << 32), so
        assert of["values_ge_2p32"] == sum(1 for v in exp_off if v >= 1 << 32) > 0, of
        assert types == {"D": 1801, "D/A": 1202, "UNMATCHED": 1}, types
        v2, c2, com2 = verify_values(zp, res)
        assert v2["formd_total_amount_sold_usd_i64"] == exp_sold, "verify sold values differ"
        assert v2["formd_total_offering_amount_usd_i64"] == exp_off, "verify offering values differ"
        for sid in SERIES:
            for k in ("missing_rows", "indefinite_rows", "decimal_rows", "malformed_rows"):
                assert c2[sid].get(k, 0) == st[sid].get(k, 0), (sid, k)
        assert com2["data_rows"] == 3005 and com2["fieldcount_rejects"] == 1 and com2["unmatched_accession_rows"] == 1
        CHUNK, MAX_FIELDCOUNT_REJECT_FRAC, MAX_UNMATCHED_ACCESSION_FRAC = old
        blob = pack_le(vals["formd_total_amount_sold_usd_i64"])
        assert blob[5 * 8:6 * 8] == (-42).to_bytes(8, "little", signed=True)
        assert blob[97 * 8:98 * 8] == (999_999_750_000 - 97).to_bytes(8, "little", signed=True)
        # cd-entry on the zip tail
        tailp = os.path.join(td, "tail.bin")
        with open(zp, "rb") as fh:
            data = fh.read()
        with open(tailp, "wb") as fh:
            fh.write(data[-min(len(data), 65536):])
        import contextlib
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            cmd_cd_entry(argparse.Namespace(tail=tailp, zip_size=size))
        want = f"2026Q3_d/OFFERING.tsv\t{res['offering_crc32']}\t{len(ob)}\t{info.compress_size}"
        assert buf.getvalue().strip() == want, buf.getvalue()
    assert len(EXPECTED_LABELS) == 51 and quarter_window("2024q4") == (dt.date(2024, 10, 1), dt.date(2024, 12, 31))
    assert classify_str("125000.00") == "decimal" and classify_bytes(b"125000.00") == "decimal"
    assert classify_str("-7") == "int" and classify_str("1e6") == "malformed" and classify_bytes(b"1e6") == "malformed"
    print("selftest OK: build and verify parsers agree on synthetic zip "
          "(3000+ rows; reject, empty, Indefinite, decimal, malformed, unmatched, >2^32, negative)")


def main():
    ap = argparse.ArgumentParser()
    sp = ap.add_subparsers(dest="cmd", required=True)
    p = sp.add_parser("cd-entry")
    p.add_argument("--tail", required=True)
    p.add_argument("--zip-size", type=int, required=True)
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
    {"cd-entry": cmd_cd_entry, "validate-zip": cmd_validate_zip, "build": cmd_build,
     "verify": cmd_verify, "selftest": cmd_selftest}[args.cmd](args)


if __name__ == "__main__":
    main()
