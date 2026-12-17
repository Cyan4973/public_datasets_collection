#!/usr/bin/env python3
"""SEC Form 13F data sets -> INFOTABLE VALUE (whole US dollars) as int64 LE.

Subcommands:
  validate-zip  structural / semantic check of one downloaded zip (download.sh)
  build         one int64 sample per dollar-era data set + samples.jsonl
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
from collections import Counter, defaultdict

DATASET_ID = "sec_form13f_infotable_holding_value_usd_i64"
SERIES_ID = "form13f_infotable_value_usd_i64"
EXPECTED_LABELS = [
    "2023q1", "2023q2", "2023q3", "2023q4",
    "01jan2024-29feb2024", "01mar2024-31may2024", "01jun2024-31aug2024",
    "01sep2024-30nov2024", "01dec2024-28feb2025", "01mar2025-31may2025",
    "01jun2025-31aug2025", "01sep2025-30nov2025", "01dec2025-28feb2026",
    "01mar2026-31may2026", "01jun2026-31aug2026", "01sep2026-30nov2026",
]
# Readme / metadata: "Starting on January 3, 2023, market value is reported
# rounded to the nearest dollar. Previously, market value was reported in thousands."
DOLLAR_RULE_DATE = dt.date(2023, 1, 3)
DOLLAR_PHRASE = "rounded to the nearest dollar"
REQUIRED_INFOTABLE_COLS = ["ACCESSION_NUMBER", "INFOTABLE_SK", "VALUE", "SSHPRNAMT", "SSHPRNAMTTYPE"]
REQUIRED_SUBMISSION_COLS = ["ACCESSION_NUMBER", "FILING_DATE", "SUBMISSIONTYPE"]
# Fatal thresholds (fractions of INFOTABLE data rows in one data set).
MAX_FIELDCOUNT_REJECT_FRAC = 0.0005
MAX_MISSING_OR_MALFORMED_FRAC = 0.0005
MAX_UNMATCHED_ACCESSION_ROW_FRAC = 0.001
MAX_OUT_OF_WINDOW_FILING_FRAC = 0.01
INT64_MIN, INT64_MAX = -(1 << 63), (1 << 63) - 1
MONTHS = {m: i for i, m in enumerate(
    ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"], 1)}
INT_RE = re.compile(rb"^-?[0-9]+$")
CHUNK = 1 << 24


def die(msg):
    sys.exit(f"FATAL: {msg}")


def read_resources(path):
    lines = open(path, encoding="utf-8").read().splitlines()
    hdr = lines[0].split("\t")
    rows = [dict(zip(hdr, ln.split("\t"))) for ln in lines[1:] if ln.strip()]
    labels = [r["label"] for r in rows]
    if labels != EXPECTED_LABELS:
        die(f"resources.tsv labels {labels} != expected dollar-era list")
    prev_end = None
    for r in rows:
        r["size_bytes"] = int(r["size_bytes"])
        r["infotable_uncompressed_bytes"] = int(r["infotable_uncompressed_bytes"])
        r["ws"] = dt.date.fromisoformat(r["window_start"])
        r["we"] = dt.date.fromisoformat(r["window_end"])
        if r["ws"] < DOLLAR_RULE_DATE.replace(day=1):
            die(f"{r['label']} window starts before the dollar-unit rule")
        if prev_end is not None and r["ws"] != prev_end + dt.timedelta(days=1):
            die(f"windows not contiguous at {r['label']}")
        prev_end = r["we"]
        r["zip_name"] = r["url"].rsplit("/", 1)[1]
    return rows


def parse_filing_date(s):
    # DD-MON-YYYY
    d, m, y = s.split("-")
    return dt.date(int(y), MONTHS[m.upper()], int(d))


def find_member(zf, basename):
    hits = [n for n in zf.namelist() if n.rsplit("/", 1)[-1] == basename]
    if len(hits) != 1:
        die(f"expected exactly one {basename} in zip, found {hits}")
    return hits[0]


def check_metadata(zf):
    """VALUE must be documented in whole dollars in this zip's own metadata."""
    meta = json.loads(zf.read(find_member(zf, "FORM13F_metadata.json")).decode("utf-8"))
    desc = None
    for t in meta.get("tables", []):
        if t.get("url", "").endswith("INFOTABLE.tsv"):
            for c in t.get("tableSchema", {}).get("columns", []):
                if c.get("name") == "VALUE":
                    desc = c.get("dc:description", "")
    if desc is None or DOLLAR_PHRASE not in desc:
        die(f"FORM13F_metadata.json VALUE description lacks '{DOLLAR_PHRASE}': {desc!r}")
    readme = zf.read(find_member(zf, "FORM13F_readme.htm")).decode("utf-8", "replace")
    if DOLLAR_PHRASE not in re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", readme)):
        die(f"FORM13F_readme.htm lacks '{DOLLAR_PHRASE}'")
    return desc


def load_submissions(zf, res):
    """accession -> (filing_date, submission_type); enforce the dollar-rule date."""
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
        if fd < DOLLAR_RULE_DATE:
            die(f"{res['label']}: accession {f[ia]} filed {fd} before the dollar-unit rule date")
        if not (res["ws"] <= fd <= res["we"]):
            out_of_window += 1
        subs[f[ia]] = (fd, f[ity])
    if not subs:
        die("empty SUBMISSION.tsv")
    if out_of_window > MAX_OUT_OF_WINDOW_FILING_FRAC * len(subs):
        die(f"{res['label']}: {out_of_window}/{len(subs)} filings outside window")
    dates = sorted(v[0] for v in subs.values())
    return subs, {"submissions": len(subs), "filings_outside_window": out_of_window,
                  "min_filing_date": dates[0].isoformat(), "max_filing_date": dates[-1].isoformat()}


# --------------------------------------------------------------------------
# Build parser: bytes, chunked split on b"\n", split on b"\t" only.
# --------------------------------------------------------------------------
def build_one(zip_path, res):
    with zipfile.ZipFile(zip_path) as zf:
        meta_desc = check_metadata(zf)
        subs, sub_stats = load_submissions(zf, res)
        member = res["infotable_member"]
        info = zf.getinfo(member)
        if f"{info.CRC:08x}" != res["infotable_crc32"] or info.file_size != res["infotable_uncompressed_bytes"]:
            die(f"{res['label']}: INFOTABLE CRC/size differ from pin")
        vals = array.array("q")
        st = Counter()
        type_rows = Counter()
        implied = defaultdict(list)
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
                        for c in REQUIRED_INFOTABLE_COLS:
                            if c not in names:
                                die(f"INFOTABLE header lacks {c}: {names}")
                        nf = len(hdr)
                        iv = names.index("VALUE")
                        ia = names.index("ACCESSION_NUMBER")
                        isa = names.index("SSHPRNAMT")
                        ist = names.index("SSHPRNAMTTYPE")
                        continue
                    if not ln:
                        st["blank_lines"] += 1
                        continue
                    st["data_rows"] += 1
                    f = ln.split(b"\t")
                    if len(f) != nf:
                        st["fieldcount_rejects"] += 1
                        continue
                    tok = f[iv]
                    if tok == b"":
                        st["missing_value_rows"] += 1
                        continue
                    if not INT_RE.match(tok):
                        st["malformed_value_rows"] += 1
                        continue
                    v = int(tok)
                    if v < INT64_MIN or v > INT64_MAX:
                        die(f"{res['label']}: VALUE {tok!r} outside int64")
                    vals.append(v)
                    acc = f[ia].decode("ascii", "replace")
                    s = subs.get(acc)
                    if s is None:
                        st["unmatched_accession_rows"] += 1
                        type_rows["UNMATCHED"] += 1
                    else:
                        type_rows[s[1]] += 1
                    if v < 0:
                        st["negative_values"] += 1
                    elif v == 0:
                        st["zero_values"] += 1
                    if v >= (1 << 32):
                        st["values_ge_2p32"] += 1
                    if v >= (1 << 31):
                        st["values_ge_2p31"] += 1
                    if f[ist] == b"SH" and INT_RE.match(f[isa]):
                        sh = int(f[isa])
                        if sh > 0:
                            implied[acc].append(v / sh)
                if not chunk:
                    break
        if f"{crc & 0xffffffff:08x}" != res["infotable_crc32"]:
            die(f"{res['label']}: streamed INFOTABLE CRC mismatch")
    rows = st["data_rows"]
    if rows == 0:
        die(f"{res['label']}: no data rows")
    for key, lim in (("fieldcount_rejects", MAX_FIELDCOUNT_REJECT_FRAC),
                     ("unmatched_accession_rows", MAX_UNMATCHED_ACCESSION_ROW_FRAC)):
        if st[key] > lim * rows:
            die(f"{res['label']}: {key}={st[key]} exceeds {lim:.4%} of {rows} rows")
    bad = st["missing_value_rows"] + st["malformed_value_rows"]
    if bad > MAX_MISSING_OR_MALFORMED_FRAC * rows:
        die(f"{res['label']}: missing+malformed VALUE rows {bad} exceed {MAX_MISSING_OR_MALFORMED_FRAC:.4%}")
    # Diagnostic only (nothing is dropped): filings whose median implied price
    # per share (VALUE / SSHPRNAMT over SH rows) is below $1 likely still
    # report VALUE in thousands despite the 2023 rule.
    sus_acc = 0
    sus_rows = 0
    for acc, lst in implied.items():
        lst.sort()
        med = lst[len(lst) // 2]
        if med < 1.0:
            sus_acc += 1
            sus_rows += len(lst)
    diag = {"filings_with_sh_rows": len(implied), "filings_median_implied_price_lt_1usd": sus_acc,
            "sh_rows_in_those_filings": sus_rows}
    return vals, dict(st), dict(type_rows), sub_stats, diag, meta_desc


def summarize(vals):
    s = sorted(vals)
    n = len(s)
    return {"min": s[0], "max": s[-1], "median": s[n // 2], "distinct_values": len(set(s))}


def pack_le(vals):
    a = array.array("q", vals)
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
        vals, st, types, sub_stats, diag, _ = build_one(zp, res)
        if len(vals) < 1000:
            die(f"{res['label']}: only {len(vals)} values")
        payload = pack_le(vals)
        out = os.path.join(out_dir, f"{res['label']}.bin")
        tmp = out + ".tmp"
        with open(tmp, "wb") as fh:
            fh.write(payload)
        os.replace(tmp, out)
        summ = summarize(vals)
        row = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID,
            "sample_path": os.path.relpath(out, args.data_root),
            "numeric_kind": "int", "bit_width": 64, "endianness": "little",
            "element_size_bytes": 8, "sample_size_bytes": len(payload), "value_count": len(vals),
            "data_set": res["label"], "window_start": res["window_start"], "window_end": res["window_end"],
            "source_zip": res["zip_name"], "source_member": res["infotable_member"],
            "source_field": "VALUE",
            "infotable_data_rows": st.get("data_rows", 0),
            "fieldcount_rejects": st.get("fieldcount_rejects", 0),
            "missing_value_rows": st.get("missing_value_rows", 0),
            "malformed_value_rows": st.get("malformed_value_rows", 0),
            "negative_values": st.get("negative_values", 0),
            "zero_values": st.get("zero_values", 0),
            "values_ge_2p31": st.get("values_ge_2p31", 0),
            "values_ge_2p32": st.get("values_ge_2p32", 0),
            "rows_by_submission_type": types,
            **summ,
            "sha256": hashlib.sha256(payload).hexdigest(),
        }
        index_rows.append(row)
        all_stats[res["label"]] = {"stats": st, "rows_by_submission_type": types,
                                   "submissions": sub_stats, "thousands_diagnostic": diag, **summ}
        print(f"{res['label']}: values={len(vals)} bytes={len(payload)} rejects={st.get('fieldcount_rejects', 0)} "
              f"missing={st.get('missing_value_rows', 0)} malformed={st.get('malformed_value_rows', 0)} "
              f"neg={st.get('negative_values', 0)} ge2^32={st.get('values_ge_2p32', 0)} max={summ['max']} "
              f"median={summ['median']} types={types} filings_lt1usd={diag['filings_median_implied_price_lt_1usd']}/"
              f"{diag['filings_with_sh_rows']} ({diag['sh_rows_in_those_filings']} rows)", flush=True)
    with open(args.index + ".tmp", "w") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    os.replace(args.index + ".tmp", args.index)
    tv = sum(r["value_count"] for r in index_rows)
    tb = sum(r["sample_size_bytes"] for r in index_rows)
    g32 = sum(r["values_ge_2p32"] for r in index_rows)
    g31 = sum(r["values_ge_2p31"] for r in index_rows)
    totals = {"samples": len(index_rows), "values": tv, "bytes": tb, "values_ge_2p32": g32,
              "share_ge_2p32": g32 / tv, "values_ge_2p31": g31, "share_ge_2p31": g31 / tv}
    all_stats["_totals"] = totals
    with open(args.stats, "w") as fh:
        json.dump(all_stats, fh, indent=1, sort_keys=True)
    print(f"TOTAL samples={len(index_rows)} values={tv} bytes={tb} ge2^32={g32} ({g32 / tv:.5%}) "
          f"ge2^31={g31} ({g31 / tv:.5%})")


# --------------------------------------------------------------------------
# Verify parser: text mode (TextIOWrapper, newline="\n"), str.split("\t"),
# column located again by name, integrality via str methods + int().
# --------------------------------------------------------------------------
def verify_values(zip_path, res):
    with zipfile.ZipFile(zip_path) as zf:
        if zf.testzip() is not None:
            die(f"{res['label']}: zip CRC test failed")
        check_metadata(zf)
        subs, _ = load_submissions(zf, res)
        with zf.open(res["infotable_member"]) as raw:
            txt = io.TextIOWrapper(raw, encoding="utf-8", errors="surrogateescape", newline="\n")
            header = txt.readline().rstrip("\n").rstrip("\r").lstrip("\ufeff").split("\t")
            col = header.index("VALUE")
            acol = header.index("ACCESSION_NUMBER")
            width = len(header)
            out = []
            rows = rej = miss = malf = unmatched = 0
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
                t = parts[col]
                if not t:
                    miss += 1
                    continue
                body = t[1:] if t.startswith("-") else t
                if not (body and body.isascii() and body.isdigit()):
                    malf += 1
                    continue
                out.append(int(t))
                if parts[acol] not in subs:
                    unmatched += 1
    return out, {"data_rows": rows, "fieldcount_rejects": rej, "missing_value_rows": miss,
                 "malformed_value_rows": malf, "unmatched_accession_rows": unmatched}


def read_manifest_series(path):
    import tomllib
    with open(path, "rb") as fh:
        m = tomllib.load(fh)
    if m.get("dataset_id") != DATASET_ID:
        die("manifest dataset_id mismatch")
    ser = [s for s in m["series"] if s["id"] == SERIES_ID]
    if len(ser) != 1:
        die("manifest must contain exactly one primary series " + SERIES_ID)
    return ser[0]


def cmd_verify(args):
    resources = read_resources(args.resources)
    rows = [json.loads(l) for l in open(args.index) if l.strip()]
    if [r["data_set"] for r in rows] != EXPECTED_LABELS:
        die("index rows do not match the 16 expected data sets in order")
    out_dir = os.path.join(args.samples_dir, SERIES_ID)
    on_disk = sorted(os.listdir(out_dir))
    if on_disk != sorted(f"{l}.bin" for l in EXPECTED_LABELS):
        die(f"unexpected sample files: {on_disk}")
    tv = tb = g32 = 0
    for res, r in zip(resources, rows):
        zp = os.path.join(args.downloads, res["zip_name"])
        vals, st = verify_values(zp, res)
        path = os.path.join(args.data_root, r["sample_path"])
        blob = open(path, "rb").read()
        expect = array.array("q", vals)
        if sys.byteorder != "little":
            expect.byteswap()
        if blob != expect.tobytes():
            die(f"{res['label']}: sample bytes differ from independent re-derivation")
        for k in ("dataset_id", "series_id", "numeric_kind", "bit_width", "endianness", "element_size_bytes"):
            want = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "int", "bit_width": 64,
                    "endianness": "little", "element_size_bytes": 8}[k]
            if r[k] != want:
                die(f"{res['label']}: index {k}={r[k]!r} != {want!r}")
        if r["value_count"] != len(vals) or r["sample_size_bytes"] != len(blob) or len(blob) != 8 * len(vals):
            die(f"{res['label']}: index count/size mismatch")
        for k in ("data_rows", "fieldcount_rejects", "missing_value_rows", "malformed_value_rows"):
            ik = "infotable_data_rows" if k == "data_rows" else k
            if r[ik] != st[k]:
                die(f"{res['label']}: {k} build={r[ik]} verify={st[k]}")
        n = st["data_rows"]
        if st["fieldcount_rejects"] > MAX_FIELDCOUNT_REJECT_FRAC * n:
            die(f"{res['label']}: too many field-count rejects")
        if st["missing_value_rows"] + st["malformed_value_rows"] > MAX_MISSING_OR_MALFORMED_FRAC * n:
            die(f"{res['label']}: too many missing/malformed VALUE rows")
        if st["unmatched_accession_rows"] > MAX_UNMATCHED_ACCESSION_ROW_FRAC * n:
            die(f"{res['label']}: too many rows with accession not in SUBMISSION.tsv")
        if hashlib.sha256(blob).hexdigest() != r["sha256"]:
            die(f"{res['label']}: sha256 mismatch")
        s = sorted(vals)
        distinct = len(set(s))
        if s[0] == s[-1] or distinct < 1000:
            die(f"{res['label']}: degenerate sample (distinct={distinct})")
        if (r["min"], r["max"], r["median"], r["distinct_values"]) != (s[0], s[-1], s[len(s) // 2], distinct):
            die(f"{res['label']}: index min/max/median/distinct mismatch")
        top = Counter(vals).most_common(1)[0][1]
        if top > 0.5 * len(vals):
            die(f"{res['label']}: one value fills {top / len(vals):.1%} of the sample")
        neg = sum(1 for v in vals if v < 0)
        ge32 = sum(1 for v in vals if v >= (1 << 32))
        if neg != r["negative_values"] or ge32 != r["values_ge_2p32"]:
            die(f"{res['label']}: negative/ge2^32 counts mismatch")
        if s[-1] < (1 << 32):
            die(f"{res['label']}: no value uses the upper 32 bits (hollow int64)")
        tv += len(vals)
        tb += len(blob)
        g32 += ge32
        print(f"verified {res['label']}: values={len(vals)} distinct={distinct} ge2^32={ge32} max={s[-1]}", flush=True)
    ser = read_manifest_series(args.manifest)
    if ser["sample_count"] != len(rows) or ser["total_size_bytes"] != tb:
        die(f"manifest sample_count/total_size_bytes {ser['sample_count']}/{ser['total_size_bytes']} "
            f"!= realized {len(rows)}/{tb}")
    med = sorted(r["value_count"] for r in rows)[len(rows) // 2]
    if tv < 10000 or med < 1000:
        die("below acceptance floor")
    if tb > 1_000_000_000:
        die("primary output exceeds 1 GB")
    print(f"VERIFY OK samples={len(rows)} values={tv} bytes={tb} ge2^32={g32} ({g32 / tv:.5%})")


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
        names = [n.rsplit("/", 1)[-1] for n in zf.namelist()]
        for need in ("INFOTABLE.tsv", "SUBMISSION.tsv", "FORM13F_metadata.json", "FORM13F_readme.htm"):
            if need not in names:
                die(f"{name}: member {need} missing")
        info = zf.getinfo(res["infotable_member"])
        if f"{info.CRC:08x}" != res["infotable_crc32"] or info.file_size != res["infotable_uncompressed_bytes"]:
            die(f"{name}: INFOTABLE central-directory CRC/size differ from pin")
        check_metadata(zf)
        subs, sst = load_submissions(zf, res)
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
        hdr = first.split(b"\n", 1)[0].rstrip(b"\r").lstrip(b"\xef\xbb\xbf").decode("ascii").split("\t")
        for c in REQUIRED_INFOTABLE_COLS:
            if c not in hdr:
                die(f"{name}: INFOTABLE header lacks {c}")
    print(f"validated {name}: submissions={sst['submissions']} filing_dates={sst['min_filing_date']}..{sst['max_filing_date']} "
          f"outside_window={sst['filings_outside_window']}")


# --------------------------------------------------------------------------
def cmd_selftest(_args):
    """Synthetic zip: mixed line endings, BOM, odd issuer bytes, a short row,
    an empty VALUE, a malformed VALUE, values beyond 2^32 and negatives."""
    hdr = "ACCESSION_NUMBER\tINFOTABLE_SK\tNAMEOFISSUER\tTITLEOFCLASS\tCUSIP\tFIGI\tVALUE\tSSHPRNAMT\tSSHPRNAMTTYPE\tPUTCALL"
    good = []
    expect = []
    for i in range(3000):
        v = (i * 7919) % 100000 * 1000 + i
        if i % 97 == 0:
            v = 5_000_000_000 + i * 1_234_567
        if i == 5:
            v = -42
        if i == 6:
            v = 0
        good.append(f"0000000001-23-00000{i % 3}\t{i}\tACME é™ CORP #{i}\tCOM\t00000000{i % 10}\t\t{v}\t{100 + i}\tSH\t")
        expect.append(v)
    lines = good[:10] + ["0000000001-23-000000\t9\tSHORT ROW\tCOM"] + good[10:20] + \
        ["0000000001-23-000000\t9\tEMPTY\tCOM\tX\t\t\t1\tSH\t", "0000000001-23-000001\t9\tBAD\tCOM\tX\t\t12.5\t1\tSH\t"] + good[20:]
    body = "\ufeff" + hdr + "\r\n" + "".join(l + ("\r\n" if k % 2 else "\n") for k, l in enumerate(lines))
    subs = "ACCESSION_NUMBER\tFILING_DATE\tSUBMISSIONTYPE\tCIK\tPERIODOFREPORT\n" + "".join(
        f"0000000001-23-00000{k}\t1{k}-FEB-2023\t13F-HR\t1\t31-DEC-2022\n" for k in range(3))
    meta = {"tables": [{"url": "INFOTABLE.tsv", "tableSchema": {"columns": [
        {"name": "VALUE", "dc:description": "Market value. Starting on January 3, 2023, market value is reported rounded to the nearest dollar."}]}}]}
    with tempfile.TemporaryDirectory() as td:
        zp = os.path.join(td, "2023q1_form13f.zip")
        info_bytes = body.encode("utf-8")
        with zipfile.ZipFile(zp, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("sub/INFOTABLE.tsv", info_bytes)
            zf.writestr("sub/SUBMISSION.tsv", subs)
            zf.writestr("sub/FORM13F_metadata.json", json.dumps(meta))
            zf.writestr("sub/FORM13F_readme.htm", "<p>rounded to the\nnearest dollar</p>")
        res = {"label": "2023q1", "ws": dt.date(2023, 1, 1), "we": dt.date(2023, 3, 31),
               "infotable_member": "sub/INFOTABLE.tsv", "infotable_crc32": f"{zlib.crc32(info_bytes):08x}",
               "infotable_uncompressed_bytes": len(info_bytes)}
        global CHUNK, MAX_FIELDCOUNT_REJECT_FRAC, MAX_MISSING_OR_MALFORMED_FRAC
        old = CHUNK
        CHUNK = 777  # force many chunk boundaries
        # the synthetic file is tiny, so relax the per-data-set fatal fractions
        MAX_FIELDCOUNT_REJECT_FRAC = MAX_MISSING_OR_MALFORMED_FRAC = 0.01
        vals, st, types, _, diag, _ = build_one(zp, res)
        CHUNK = old
        assert list(vals) == expect, "build parser values differ"
        assert st["fieldcount_rejects"] == 1 and st["missing_value_rows"] == 1 and st["malformed_value_rows"] == 1, st
        assert st["negative_values"] == 1 and st["zero_values"] == 1, st
        assert st["values_ge_2p32"] == sum(1 for v in expect if v >= 1 << 32), st
        assert types == {"13F-HR": 3000}, types
        v2, st2 = verify_values(zp, res)
        assert v2 == expect, "verify parser values differ"
        assert st2["fieldcount_rejects"] == 1 and st2["missing_value_rows"] == 1 and st2["malformed_value_rows"] == 1
        assert st2["data_rows"] == st["data_rows"] == 3003
        blob = pack_le(vals)
        assert blob[:8] == expect[0].to_bytes(8, "little", signed=True)
        assert blob[5 * 8:6 * 8] == (-42).to_bytes(8, "little", signed=True)
    print("selftest OK: build and verify parsers agree on synthetic zip "
          f"(3000 values, ge2^32={st['values_ge_2p32']}, 1 reject, 1 missing, 1 malformed)")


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
