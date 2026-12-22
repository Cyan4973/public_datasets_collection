#!/usr/bin/env python3
"""SBA 7(a) FOIA loan data: per-loan GrossApproval (whole USD) as uint32,
one sample per ApprovalFY.

Subcommands:
  validate  --file F --first-fy A --last-fy B      structural check of one CSV
  build     --downloads D --data-root R             write samples + index
  verify    --downloads D --data-root R --manifest M independent re-derivation

Only the Program, GrossApproval and ApprovalFY columns are read. Borrower and
bank names/addresses are never written anywhere outside the downloaded CSV.

Build uses the stdlib csv module. Verify uses an independent quote-aware
line/regex parser (no csv module) and compares bytes and sha256.
"""
from __future__ import annotations

import argparse
import collections
import csv
import hashlib
import io
import json
import os
import re
import sys
import tomllib
from array import array
from decimal import Decimal, InvalidOperation
from pathlib import Path

DATASET_ID = "sba_foia_7a_loan_gross_approval_usd_u32"
SERIES_ID = "gross_approval_usd_u32"
FIRST_FY = 1991
LAST_FY = 2026  # the asof_260930 release closes FY2026 (FY ends 30 September)

EXPECTED_HEADER = [
    "AsOfDate", "Program", "LocationID", "BorrName", "BorrStreet", "BorrCity", "BorrState", "BorrZip",
    "BankName", "BankFDICNumber", "BankNCUANumber", "BankStreet", "BankCity", "BankState", "BankZip",
    "GrossApproval", "SBAGuaranteedApproval", "ApprovalDate", "ApprovalFY", "FirstDisbursementDate",
    "ProcessingMethod", "InitialInterestRate", "FixedorVariableInterestInd", "TermInMonths", "NaicsCode",
    "NaicsDescription", "FranchiseCode", "FranchiseName", "ProjectCounty", "ProjectState",
    "SBADistrictOffice", "CongressionalDistrict", "BusinessType", "BusinessAge", "LoanStatus",
    "PaidInFullDate", "ChargeOffDate", "GrossChargeOffAmount", "RevolverStatus", "JobsSupported",
    "CollateralInd", "SoldSecMrktInd",
]
NCOL = len(EXPECTED_HEADER)  # 42
I_PROGRAM = EXPECTED_HEADER.index("Program")          # 1
I_GROSS = EXPECTED_HEADER.index("GrossApproval")      # 15
I_FY = EXPECTED_HEADER.index("ApprovalFY")            # 18

# Source files in published order, with the FY range each one covers.
# The as-of suffix is resolved by download.sh and recorded in resolved_files.tsv.
FILE_SLOTS = [
    ("FY1991_FY1999", 1991, 1999),
    ("FY2000_FY2009", 2000, 2009),
    ("FY2010_FY2019", 2010, 2019),
    ("FY2020_Present", 2020, LAST_FY),
]

# Missing-value policy (shared by build and verify):
#  * GrossApproval must parse as a decimal. An empty or unparsable value is fatal.
#  * Non-integral values (a cents amount such as 131470.46; about 1 row in 7,000,
#    mostly early 1990s) and values <= 0 or >= 2^32 are dropped and counted.
#  * Dropped rows may not exceed MAX_DROP_FRAC of any FY's 7(a) rows; above that is fatal.
#  * Program (stripped) must be '7A'; other programs are dropped and counted (none expected).
#  * ApprovalFY must be an integer inside the file's FY range; otherwise fatal.
MAX_DROP_FRAC = 0.01


def expected_fys() -> list[int]:
    return [fy for _, a, b in FILE_SLOTS for fy in range(a, b + 1)]

MIN_ROWS_PER_FY = 1000
U32_LIMIT = 1 << 32


def log(msg: str) -> None:
    print(f"[sba] {msg}", flush=True)


def fatal(msg: str) -> None:
    print(f"[sba] FATAL: {msg}", file=sys.stderr, flush=True)
    sys.exit(1)


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def classify_gross(text: str):
    """Return ('ok', int) or ('nonintegral'|'nonpositive'|'overflow', None). Fatal on unparsable."""
    try:
        d = Decimal(text)
    except InvalidOperation:
        return ("unparsable", None)
    if not d.is_finite():
        return ("unparsable", None)
    if d != d.to_integral_value():
        return ("nonintegral", None)
    v = int(d)
    if v <= 0:
        return ("nonpositive", None)
    if v >= U32_LIMIT:
        return ("overflow", None)
    return ("ok", v)


def open_text(path: Path):
    """utf-8 first, latin-1 fallback (decided by a full strict decode pass)."""
    try:
        with path.open("r", encoding="utf-8", newline="") as fh:
            while fh.read(1 << 24):
                pass
        enc = "utf-8"
    except UnicodeDecodeError:
        enc = "latin-1"
    return enc, path.open("r", encoding=enc, newline="")


# --------------------------------------------------------------------------
# build-side parser (csv module)
# --------------------------------------------------------------------------

def parse_csv(path: Path, first_fy: int, last_fy: int):
    """Yield per-FY arrays in published row order plus stats."""
    enc, fh = open_text(path)
    per_fy: dict[int, array] = collections.OrderedDict()
    st = collections.Counter()
    drops: dict[int, collections.Counter] = collections.defaultdict(collections.Counter)
    with fh:
        rd = csv.reader(fh)
        header = next(rd, None)
        if header is None:
            fatal(f"{path.name}: empty file")
        if header and header[0].startswith("\ufeff"):
            header[0] = header[0][1:]
        if header != EXPECTED_HEADER:
            fatal(f"{path.name}: header mismatch: {header!r}")
        for lineno, row in enumerate(rd, start=2):
            if len(row) != NCOL:
                fatal(f"{path.name}: record {lineno} has {len(row)} fields, expected {NCOL}")
            st["rows_total"] += 1
            fy_s = row[I_FY].strip()
            if not fy_s.isdigit():
                fatal(f"{path.name}: record {lineno} ApprovalFY {row[I_FY]!r} not an integer")
            fy = int(fy_s)
            if not (first_fy <= fy <= last_fy):
                fatal(f"{path.name}: record {lineno} ApprovalFY {fy} outside {first_fy}-{last_fy}")
            if row[I_PROGRAM].strip() != "7A":
                st["non_7a_dropped"] += 1
                drops[fy]["non_7a"] += 1
                continue
            kind, v = classify_gross(row[I_GROSS].strip())
            if kind == "unparsable":
                fatal(f"{path.name}: record {lineno} GrossApproval {row[I_GROSS]!r} unparsable")
            if kind != "ok":
                drops[fy][kind] += 1
                st[f"{kind}_dropped"] += 1
                continue
            a = per_fy.get(fy)
            if a is None:
                a = per_fy[fy] = array("I")
            a.append(v)
    st["encoding_" + enc] = 1
    return per_fy, dict(st), {fy: dict(c) for fy, c in drops.items()}


def resolved_files(downloads: Path) -> list[tuple[str, int, int, Path]]:
    tsv = downloads / "resolved_files.tsv"
    if not tsv.is_file():
        fatal(f"missing {tsv}; run download.sh")
    names = {}
    for line in tsv.read_text().splitlines()[1:]:
        parts = line.split("\t")
        names[parts[0]] = parts[1]
    out = []
    for slot, a, b in FILE_SLOTS:
        if slot not in names:
            fatal(f"resolved_files.tsv lacks slot {slot}")
        p = downloads / names[slot]
        if not p.is_file():
            fatal(f"missing local file {p}; run download.sh")
        out.append((slot, a, b, p))
    return out


def cmd_validate(args) -> None:
    path = Path(args.file)
    per_fy, st, drops = parse_csv(path, args.first_fy, args.last_fy)
    kept = sum(len(a) for a in per_fy.values())
    if st.get("rows_total", 0) < 100_000:
        fatal(f"{path.name}: only {st.get('rows_total', 0)} rows")
    for fy in range(args.first_fy, args.last_fy + 1):
        if fy not in per_fy:
            fatal(f"{path.name}: no 7(a) rows for FY{fy}")
    log(f"validate ok {path.name} rows={st['rows_total']} kept={kept} "
        f"fys={min(per_fy)}-{max(per_fy)} stats={json.dumps(st, sort_keys=True)}")


def check_fy_policy(fy: int, n_kept: int, drop: dict) -> None:
    n_drop = sum(v for k, v in drop.items() if k != "non_7a")
    if n_kept < MIN_ROWS_PER_FY:
        fatal(f"FY{fy}: only {n_kept} kept values (< {MIN_ROWS_PER_FY})")
    if n_drop > MAX_DROP_FRAC * (n_kept + n_drop):
        fatal(f"FY{fy}: {n_drop} dropped GrossApproval values exceed {MAX_DROP_FRAC:.0%} of rows")


def cmd_build(args) -> None:
    data_root = Path(args.data_root)
    downloads = Path(args.downloads)
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    stats_path = data_root / "filtered" / DATASET_ID / "ingest_stats.json"
    for d in (out_dir, index_path.parent, stats_path.parent):
        d.mkdir(parents=True, exist_ok=True)
    for stale in out_dir.glob("*.bin"):
        stale.unlink()

    # FY -> concatenation (in file order, then row order) across source files.
    per_fy: dict[int, array] = {}
    fy_files: dict[int, list[str]] = collections.defaultdict(list)
    fy_drops: dict[int, collections.Counter] = collections.defaultdict(collections.Counter)
    file_stats = []
    for slot, a, b, path in resolved_files(downloads):
        arrs, st, drops = parse_csv(path, a, b)
        st["file"] = path.name
        st["bytes"] = path.stat().st_size
        file_stats.append(st)
        log(f"parsed {path.name} {json.dumps(st, sort_keys=True)}")
        for fy, arr in arrs.items():
            per_fy.setdefault(fy, array("I")).extend(arr)
            fy_files[fy].append(path.name)
        for fy, c in drops.items():
            fy_drops[fy].update(c)

    missing = [fy for fy in expected_fys() if fy not in per_fy]
    if missing:
        fatal(f"no 7(a) rows for FY {missing}")

    rows_out = []
    for fy in expected_fys():
        arr = per_fy[fy]
        drop = dict(fy_drops.get(fy, {}))
        check_fy_policy(fy, len(arr), drop)
        if sys.byteorder != "little":
            arr = array("I", arr)
            arr.byteswap()
        raw = arr.tobytes()
        out = out_dir / f"fy{fy}.bin"
        tmp = out.with_suffix(".bin.tmp")
        tmp.write_bytes(raw)
        os.replace(tmp, out)
        vals = per_fy[fy]
        row = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": str(out.relative_to(data_root)),
            "numeric_kind": "uint",
            "bit_width": 32,
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": len(raw),
            "value_count": len(vals),
            "approval_fy": fy,
            "source_files": fy_files[fy],
            "dropped_nonintegral": drop.get("nonintegral", 0),
            "dropped_nonpositive": drop.get("nonpositive", 0),
            "dropped_overflow": drop.get("overflow", 0),
            "dropped_non_7a": drop.get("non_7a", 0),
            "min": min(vals),
            "max": max(vals),
            "distinct": len(set(vals)),
            "sha256": sha256_bytes(raw),
        }
        rows_out.append(row)
        log(f"FY{fy} kept={len(vals)} drops={json.dumps(drop, sort_keys=True)} min={row['min']} "
            f"max={row['max']} distinct={row['distinct']} files={','.join(fy_files[fy])}")
    with index_path.open("w") as fh:
        for row in rows_out:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    stats_path.write_text(json.dumps({"dataset_id": DATASET_ID, "files": file_stats}, indent=2) + "\n")
    log(f"build summary samples={len(rows_out)} values={sum(r['value_count'] for r in rows_out)} "
        f"bytes={sum(r['sample_size_bytes'] for r in rows_out)}")


# --------------------------------------------------------------------------
# verify-side parser (independent: no csv module)
# --------------------------------------------------------------------------

FIELD_RE = re.compile(r'"((?:[^"]|"")*)"|([^,"]*)')


def split_record(rec: str) -> list[str]:
    out = []
    pos = 0
    n = len(rec)
    while True:
        m = FIELD_RE.match(rec, pos)
        if m is None:
            raise ValueError(f"unparsable field at {pos}")
        out.append(m.group(1).replace('""', '"') if m.group(1) is not None else m.group(2))
        pos = m.end()
        if pos == n:
            return out
        if rec[pos] != ",":
            raise ValueError(f"junk after field at {pos}")
        pos += 1
        if pos == n:
            out.append("")
            return out


def iter_records(path: Path):
    """Records joined across physical lines while the double-quote count is odd."""
    raw = path.read_bytes()
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        text = raw.decode("latin-1")
    del raw
    if text.startswith("\ufeff"):
        text = text[1:]
    buf = None
    quotes = 0
    for line in text.split("\n"):
        if buf is None:
            buf = line
            quotes = line.count('"')
        else:
            buf = buf + "\n" + line
            quotes += line.count('"')
        if quotes % 2 == 0:
            rec = buf[:-1] if buf.endswith("\r") else buf
            buf = None
            if rec != "":
                yield rec
    if buf is not None:
        raise ValueError(f"{path.name}: unterminated quoted field at EOF")


def derive_independently(path: Path, first_fy: int, last_fy: int):
    it = iter_records(path)
    header = split_record(next(it))
    if header != EXPECTED_HEADER:
        fatal(f"verify: {path.name} header mismatch")
    per_fy: dict[int, list[int]] = collections.defaultdict(list)
    drops: dict[int, collections.Counter] = collections.defaultdict(collections.Counter)
    for k, rec in enumerate(it, start=2):
        f = split_record(rec)
        if len(f) != NCOL:
            fatal(f"verify: {path.name} record {k} has {len(f)} fields")
        fy = int(f[I_FY])
        if not (first_fy <= fy <= last_fy):
            fatal(f"verify: {path.name} record {k} FY {fy} out of range")
        if f[I_PROGRAM].strip() != "7A":
            drops[fy]["non_7a"] += 1
            continue
        g = f[I_GROSS].strip()
        # Independent numeric check: plain decimal string, integral iff all fraction digits are 0.
        m = re.fullmatch(r"(-?)(\d+)(?:\.(\d*))?", g)
        if m is None:
            fatal(f"verify: {path.name} record {k} GrossApproval {g!r} unparsable")
        sign, ip, fp = m.group(1), m.group(2), m.group(3) or ""
        if fp.strip("0"):
            drops[fy]["nonintegral"] += 1
            continue
        v = int(ip)
        if sign == "-" or v == 0:
            drops[fy]["nonpositive"] += 1
            continue
        if v >= U32_LIMIT:
            drops[fy]["overflow"] += 1
            continue
        per_fy[fy].append(v)
    return per_fy, drops


def cmd_verify(args) -> None:
    data_root = Path(args.data_root)
    downloads = Path(args.downloads)
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    if not index_path.is_file():
        fatal(f"missing {index_path}; run build.sh")
    rows = [json.loads(l) for l in index_path.read_text().splitlines() if l.strip()]
    by_fy = {r["approval_fy"]: r for r in rows}
    if sorted(by_fy) != expected_fys() or len(rows) != len(by_fy):
        fatal(f"index FYs {sorted(by_fy)} != expected {expected_fys()}")

    per_fy: dict[int, list[int]] = collections.defaultdict(list)
    drops: dict[int, collections.Counter] = collections.defaultdict(collections.Counter)
    for slot, a, b, path in resolved_files(downloads):
        p, d = derive_independently(path, a, b)
        for fy, vals in p.items():
            per_fy[fy].extend(vals)
        for fy, c in d.items():
            drops[fy].update(c)
        log(f"verify parsed {path.name}")

    total_values = total_bytes = 0
    sample_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in sample_dir.glob("*.bin"))
    if on_disk != sorted(f"fy{fy}.bin" for fy in by_fy):
        fatal(f"sample dir contents {on_disk} do not match index")
    for fy in expected_fys():
        r = by_fy[fy]
        for k, v in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "uint"),
                     ("bit_width", 32), ("endianness", "little"), ("element_size_bytes", 4)):
            if r.get(k) != v:
                fatal(f"FY{fy}: index {k}={r.get(k)!r} != {v!r}")
        vals = per_fy.get(fy, [])
        check_fy_policy(fy, len(vals), dict(drops.get(fy, {})))
        for k, key in (("nonintegral", "dropped_nonintegral"), ("nonpositive", "dropped_nonpositive"),
                       ("overflow", "dropped_overflow"), ("non_7a", "dropped_non_7a")):
            if drops.get(fy, {}).get(k, 0) != r.get(key):
                fatal(f"FY{fy}: drop count {k} {drops.get(fy, {}).get(k, 0)} != index {r.get(key)}")
        expect = b"".join(v.to_bytes(4, "little") for v in vals)
        path = data_root / r["sample_path"]
        got = path.read_bytes()
        if got != expect:
            fatal(f"FY{fy}: sample bytes differ from independent re-derivation")
        if len(got) != r["sample_size_bytes"] or len(vals) != r["value_count"] or len(got) != 4 * len(vals):
            fatal(f"FY{fy}: size/count mismatch")
        if sha256_bytes(got) != r["sha256"]:
            fatal(f"FY{fy}: sha256 mismatch")
        stored = array("I")
        stored.frombytes(got)
        if sys.byteorder != "little":
            stored.byteswap()
        mn, mx = min(stored), max(stored)
        if (mn, mx) != (r["min"], r["max"]):
            fatal(f"FY{fy}: min/max {mn}/{mx} != index {r['min']}/{r['max']}")
        cnt = collections.Counter(stored)
        top_v, top_n = cnt.most_common(1)[0]
        if len(cnt) < 50:
            fatal(f"FY{fy}: degenerate, only {len(cnt)} distinct values")
        if top_n >= 0.5 * len(stored):
            fatal(f"FY{fy}: value {top_v} fills {top_n / len(stored):.1%}")
        if len(cnt) != r["distinct"]:
            fatal(f"FY{fy}: distinct {len(cnt)} != index {r['distinct']}")
        total_values += len(stored)
        total_bytes += len(got)
        log(f"FY{fy} ok values={len(stored)} distinct={len(cnt)} top={top_v}x{top_n} min={mn} max={mx}")

    man = tomllib.loads(Path(args.manifest).read_text())
    ser = [s for s in man["series"] if s["id"] == SERIES_ID]
    if len(ser) != 1:
        fatal("manifest series missing")
    s = ser[0]
    if s["sample_count"] != len(rows) or s["total_size_bytes"] != total_bytes:
        fatal(f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} "
              f"!= realized {len(rows)}/{total_bytes}")
    counts = sorted(r["value_count"] for r in rows)
    median = (counts[(len(counts) - 1) // 2] + counts[len(counts) // 2]) / 2
    if total_values < 10_000 or median < 1000:
        fatal(f"below floor: total {total_values}, median {median}")
    log(f"verify summary samples={len(rows)} values={total_values} bytes={total_bytes} median_values={median}")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("validate")
    v.add_argument("--file", required=True)
    v.add_argument("--first-fy", type=int, required=True)
    v.add_argument("--last-fy", type=int, required=True)
    b = sub.add_parser("build")
    b.add_argument("--downloads", required=True)
    b.add_argument("--data-root", required=True)
    w = sub.add_parser("verify")
    w.add_argument("--downloads", required=True)
    w.add_argument("--data-root", required=True)
    w.add_argument("--manifest", required=True)
    args = ap.parse_args()
    {"validate": cmd_validate, "build": cmd_build, "verify": cmd_verify}[args.cmd](args)


if __name__ == "__main__":
    main()
