#!/usr/bin/env python3
"""ICES DATRAS HL catch-category weight (CatCatchWgt, grams) -> uint32 LE.

Subcommands
  check-zip  validate one downloaded GetDATRAS HL zip (used by download.sh)
  check-hh   validate one downloaded GetDATRAS HH zip (used by download.sh)
  build      emit one uint32 sample per survey-year-quarter + samples.jsonl,
             keeping only catch categories of DataType R/S/P hauls (raw
             per-haul weights; DataType C = per-hour CPUE is excluded)
  verify     independently re-derive every sample and check index/manifest

Pure standard library. Run with python3 -I.
"""
import argparse
import array
import collections
import csv
import hashlib
import io
import json
import re
import sys
import zipfile
from pathlib import Path

DATASET_ID = "ices_datras_hl_catch_category_weight_g_u32"
SERIES_ID = DATASET_ID
MIN_VALUES = 1000
U32_MAX = 2**32 - 1
REQUIRED = [
    "RecordType", "Survey", "Quarter", "Country", "Ship", "Gear", "StNo", "HaulNo",
    "Year", "SpecCodeType", "SpecCode", "SpecVal", "Sex", "CatIdentifier",
    "CatCatchWgt", "LngtClass", "DateofCalculation",
]
# Catch-category key. Year and Quarter are constant within one file.
KEY = ["Country", "Ship", "Gear", "StNo", "HaulNo", "SpecCodeType", "SpecCode",
       "SpecVal", "Sex", "CatIdentifier"]
HH_REQUIRED = [
    "RecordType", "Survey", "Year", "Quarter", "Country", "Ship", "Gear",
    "StNo", "HaulNo", "DataType", "HaulDur",
]
HAUL_KEY = ["Country", "Ship", "Gear", "StNo", "HaulNo"]
# ICES HH DataType: R raw, S subsampled, P pseudocategory (Scotland) are
# weights as recorded per haul; C = "CPUE (per hour) data; TotalNo and
# CatCatchWgt are adjusted per hour trawling" -> excluded.
KEEP_DT = ("R", "S", "P")
KNOWN_DT = ("R", "S", "P", "C")
MAX_UNJOINED_FRAC = 0.01
MAX_ADJ_EQUAL = 0.10
INT_RE = re.compile(r"-?[0-9]+")
# DATRAS missing sentinel -9; "-900" is the same sentinel after DATRAS's
# unit conversion to grams (seen only in NS-IBTS 1991/1992/1998 Q1).
MISSING = ("", "-9", "-900")


def die(msg):
    sys.stderr.write(f"FATAL: {msg}\n")
    sys.exit(1)


def zip_name(survey, year, quarter, rt="HL"):
    return f"{rt}_{survey}_{year}_Q{quarter}.zip"


def read_pins(path):
    pins = []
    for line in Path(path).read_text(encoding="ascii").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        s, y, q = line.split("\t")
        pins.append((s, int(y), int(q)))
    return pins


def read_table(path):
    with zipfile.ZipFile(path) as z:
        names = z.namelist()
        if names != ["Table.csv"]:
            raise ValueError(f"zip members {names}, expected ['Table.csv']")
        raw = z.read("Table.csv")
    return raw.decode("utf-8-sig")


# --------------------------------------------------------------------- check
def cmd_check_zip(a):
    p = Path(a.zip)
    head = p.read_bytes()[:4]
    if head != b"PK\x03\x04":
        die(f"{p.name}: not a zip (first bytes {head!r})")
    try:
        text = read_table(p)
    except Exception as e:  # noqa: BLE001
        die(f"{p.name}: unreadable zip: {e}")
    reader = csv.DictReader(io.StringIO(text, newline=""))
    hdr = reader.fieldnames or []
    missing = [f for f in REQUIRED if f not in hdr]
    if missing:
        die(f"{p.name}: header lacks {missing}; header={hdr}")
    rows = 0
    docs = set()
    for r in reader:
        rows += 1
        if r["RecordType"] != "HL":
            die(f"{p.name}: row {rows} RecordType {r['RecordType']!r}")
        if (r["Survey"].strip(), r["Year"].strip(), r["Quarter"].strip()) != (a.survey, str(a.year), str(a.quarter)):
            die(f"{p.name}: row {rows} is {r['Survey']}/{r['Year']}/{r['Quarter']}, "
                f"requested {a.survey}/{a.year}/{a.quarter}")
        w = r["CatCatchWgt"].strip()
        if w and not INT_RE.fullmatch(w):
            die(f"{p.name}: row {rows} CatCatchWgt {w!r} is not integer-formatted")
        docs.add(r["DateofCalculation"].strip())
    sha = hashlib.sha256(p.read_bytes()).hexdigest()
    print(f"{a.survey}\t{a.year}\t{a.quarter}\t{p.stat().st_size}\t{sha}\t{rows}\t{max(docs) if docs else ''}")


def cmd_check_hh(a):
    p = Path(a.zip)
    head = p.read_bytes()[:4]
    if head != b"PK\x03\x04":
        die(f"{p.name}: not a zip (first bytes {head!r})")
    try:
        text = read_table(p)
    except Exception as e:  # noqa: BLE001
        die(f"{p.name}: unreadable zip: {e}")
    reader = csv.DictReader(io.StringIO(text, newline=""))
    hdr = reader.fieldnames or []
    missing = [f for f in HH_REQUIRED if f not in hdr]
    if missing:
        die(f"{p.name}: header lacks {missing}; header={hdr}")
    rows = 0
    keys = set()
    dts = collections.Counter()
    for r in reader:
        rows += 1
        if r["RecordType"] != "HH":
            die(f"{p.name}: row {rows} RecordType {r['RecordType']!r}")
        if (r["Survey"].strip(), r["Year"].strip(), r["Quarter"].strip()) != (a.survey, str(a.year), str(a.quarter)):
            die(f"{p.name}: row {rows} is {r['Survey']}/{r['Year']}/{r['Quarter']}, "
                f"requested {a.survey}/{a.year}/{a.quarter}")
        k = tuple(r[f].strip() for f in HAUL_KEY)
        if k in keys:
            die(f"{p.name}: duplicate haul key {k}")
        keys.add(k)
        dts[r["DataType"].strip()] += 1
    sha = hashlib.sha256(p.read_bytes()).hexdigest()
    dt = ",".join(f"{k or '<blank>'}:{v}" for k, v in sorted(dts.items()))
    print(f"{a.survey}\t{a.year}\t{a.quarter}\t{p.stat().st_size}\t{sha}\t{rows}\t{dt}")


# --------------------------------------------------------------------- build
def load_hh(path):
    """Haul key -> DataType for one HH quarter file (DictReader)."""
    reader = csv.DictReader(io.StringIO(read_table(path), newline=""))
    m = {}
    for r in reader:
        k = tuple(r[f].strip() for f in HAUL_KEY)
        if k in m:
            die(f"{path.name}: duplicate haul key {k}")
        m[k] = r["DataType"].strip()
    return m


def extract_file(path, hh, stats):
    """Return kept CatCatchWgt values of one quarter file in first-occurrence order."""
    text = read_table(path)
    reader = csv.DictReader(io.StringIO(text, newline=""))
    seen = {}
    emitted = {}  # G = KEY[:8] (haul x species x SpecVal) -> emitted weights
    vals = []
    for r in reader:
        stats["rows"] += 1
        key = tuple(r[k].strip() for k in KEY)
        w = r["CatCatchWgt"].strip()
        if key in seen:
            if seen[key] != w:
                stats["weight_conflicts"] += 1
            continue
        seen[key] = w
        stats["categories"] += 1
        dt = hh.get(key[:5])
        if dt is None:
            stats["no_hh_match_dropped"] += 1
            continue
        if dt not in KNOWN_DT:
            stats["datatype_other_dropped"] += 1
            continue
        stats[f"datatype_{dt}"] += 1
        if dt == "C":
            stats["datatype_c_dropped"] += 1
            if w == "-900":
                stats["m900_in_c_hauls"] += 1
            continue
        if r["SpecVal"].strip() == "0":
            stats["specval0_dropped"] += 1
            continue
        if w in MISSING:
            stats["missing_dropped"] += 1
            if w == "-900":
                stats["missing_m900_dropped"] += 1
            continue
        if not INT_RE.fullmatch(w):
            die(f"{path.name}: CatCatchWgt {w!r} is not integer-formatted")
        v = int(w)
        if v < 0:
            die(f"{path.name}: unexpected negative CatCatchWgt {v}")
        if v == 0:
            stats["zero_dropped"] += 1
            continue
        if v > U32_MAX:
            die(f"{path.name}: CatCatchWgt {v} exceeds uint32")
        # Labs that record one species total and repeat it on every Sex /
        # pseudocategory row (ES, NO, GB-SCT): emit each distinct recorded
        # weight once per haul x species x SpecVal group.
        ws = emitted.setdefault(key[:8], set())
        if v in ws:
            stats["repeat_weight_collapsed"] += 1
            stats[f"repeat_weight_collapsed:{key[0]}"] += 1
            continue
        ws.add(v)
        vals.append(v)
    cats = stats["categories"]
    for k in ("no_hh_match_dropped", "datatype_other_dropped"):
        if stats[k] > MAX_UNJOINED_FRAC * cats:
            die(f"{path.name}: {k}={stats[k]} exceeds 1% of {cats} catch categories")
    return vals


STAT_KEYS = ["rows", "categories", "weight_conflicts", "no_hh_match_dropped",
             "datatype_other_dropped", "datatype_R", "datatype_S", "datatype_P",
             "datatype_C", "datatype_c_dropped", "m900_in_c_hauls", "specval0_dropped",
             "missing_dropped", "missing_m900_dropped", "zero_dropped",
             "repeat_weight_collapsed"]
CC_PREFIX = "repeat_weight_collapsed:"


def file_status(ddir, s, y, q, rt="HL"):
    z = ddir / zip_name(s, y, q, rt)
    if z.is_file():
        return "zip", z
    if (ddir / (zip_name(s, y, q, rt) + ".empty")).is_file():
        return "empty", None
    die(f"missing download for {rt} {s} {y} Q{q}: {z}; run download.sh")


def hh_for(ddir, s, y, q):
    kind, z = file_status(ddir, s, y, q, "HH")
    if kind != "zip":
        die(f"HL zip exists for {s} {y} Q{q} but its HH zip is missing/empty")
    return z


def cmd_build(a):
    ddir = Path(a.downloads)
    root = Path(a.data_root)
    out_dir = root / "samples" / DATASET_ID / SERIES_ID
    idx_dir = root / "index" / DATASET_ID
    filt_dir = root / "filtered" / DATASET_ID
    for d in (out_dir, idx_dir, filt_dir):
        d.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.bin"):
        old.unlink()
    pins = read_pins(a.pins)
    index, per_sample, dropped = [], [], []
    totals = dict.fromkeys(STAT_KEYS, 0)
    totals["empty_quarters"] = 0
    cc_total = collections.Counter()
    for s, y, q in pins:
        kind, z = file_status(ddir, s, y, q)
        if kind == "empty":
            totals["empty_quarters"] += 1
            continue
        hh = load_hh(hh_for(ddir, s, y, q))
        st = collections.Counter(dict.fromkeys(STAT_KEYS, 0))
        vals = extract_file(z, hh, st)
        by_cc = {k[len(CC_PREFIX):]: v for k, v in sorted(st.items()) if k.startswith(CC_PREFIX)}
        st = {k: st[k] for k in STAT_KEYS}
        st["repeat_weight_collapsed_by_country"] = by_cc
        cc_total.update(by_cc)
        for k in STAT_KEYS:
            totals[k] += st[k]
        rec = dict(survey=s, year=y, quarter=q, values=len(vals), **st)
        if len(vals) < MIN_VALUES:
            rec["dropped_reason"] = f"fewer than {MIN_VALUES} kept values"
            dropped.append(rec)
            continue
        arr = array.array("I", vals)
        if arr.itemsize != 4:
            die("array('I') is not 4 bytes on this platform")
        if sys.byteorder != "little":
            arr.byteswap()
        name = f"{s}_{y}_Q{q}.u32le.bin"
        path = out_dir / name
        data = arr.tobytes()
        path.write_bytes(data)
        rec.update(min=min(vals), max=max(vals), distinct=len(set(vals)),
                   frac_gt_65535=round(sum(1 for v in vals if v > 65535) / len(vals), 4),
                   sample=name)
        per_sample.append(rec)
        index.append(dict(
            dataset_id=DATASET_ID, series_id=SERIES_ID,
            sample_path=str(path.relative_to(root)),
            numeric_kind="uint", bit_width=32, endianness="little",
            element_size_bytes=4, sample_size_bytes=len(data), value_count=len(vals),
            survey=s, year=y, quarter=q,
            min=min(vals), max=max(vals), sha256=hashlib.sha256(data).hexdigest(),
        ))
        print(f"sample {name} values={len(vals)} max={max(vals)} R={st['datatype_R']} "
              f"S={st['datatype_S']} P={st['datatype_P']} C_dropped={st['datatype_c_dropped']} "
              f"missing={st['missing_dropped']} zero={st['zero_dropped']} specval0={st['specval0_dropped']} "
              f"repeat_collapsed={st['repeat_weight_collapsed']}")
    by_survey = collections.Counter(r["survey"] for r in index)
    lost = sorted({s for s, _, _ in pins} - set(by_survey))
    with open(idx_dir / "samples.jsonl", "w", encoding="ascii") as fh:
        for rec in index:
            fh.write(json.dumps(rec, sort_keys=True) + "\n")
    totals["repeat_weight_collapsed_by_country"] = dict(cc_total.most_common())
    n_vals = sum(r["value_count"] for r in index)
    n_bytes = sum(r["sample_size_bytes"] for r in index)
    gt = sum(r["frac_gt_65535"] * r["values"] for r in per_sample)
    summary = dict(samples=len(index), values=n_vals, bytes=n_bytes,
                   dropped_quarters=len(dropped), totals=totals,
                   samples_by_survey=dict(sorted(by_survey.items())),
                   surveys_without_samples=lost,
                   frac_values_gt_65535=round(gt / n_vals, 4) if n_vals else 0,
                   samples_max_gt_65535=sum(1 for r in index if r["max"] > 65535),
                   per_sample=per_sample, dropped=dropped)
    (filt_dir / "ingest_stats.json").write_text(json.dumps(summary, indent=1) + "\n")
    print(f"build_summary samples={len(index)} values={n_vals} bytes={n_bytes} "
          f"dropped_quarters={len(dropped)} by_survey={json.dumps(summary['samples_by_survey'])} "
          f"surveys_without_samples={lost} totals={json.dumps(totals)}")
    if not index:
        die("no samples built")


# -------------------------------------------------------------------- verify
def _rows(path):
    with zipfile.ZipFile(path) as z:
        text = z.read("Table.csv").decode("utf-8")
    if text.startswith("\ufeff"):
        text = text[1:]
    rows = csv.reader(text.splitlines())
    hdr = next(rows)
    return {h: i for i, h in enumerate(hdr)}, rows


def rederive_hh(path):
    pos, rows = _rows(path)
    hk = [pos[k] for k in ("Country", "Ship", "Gear", "StNo", "HaulNo")]
    dp = pos["DataType"]
    m = {}
    for row in rows:
        if not row:
            continue
        k = tuple(row[i].strip() for i in hk)
        if k in m:
            die(f"verify: {path.name}: duplicate haul {k}")
        m[k] = row[dp].strip()
    return m


def rederive(path, hh, dtc):
    """Independent re-derivation using csv.reader with header positions."""
    pos, rows = _rows(path)
    kpos = [pos[k] for k in KEY]
    sv, wp = pos["SpecVal"], pos["CatCatchWgt"]
    first = set()
    group_w = collections.defaultdict(set)  # (haul, species, SpecVal) -> weights
    out = []
    for row in rows:
        if not row:
            continue
        key = tuple(row[i].strip() for i in kpos)
        if key in first:
            continue
        first.add(key)
        dt = hh.get(key[:5], "<nomatch>")
        dtc[dt] += 1
        if dt not in ("R", "S", "P"):
            continue
        if row[sv].strip() == "0":
            continue
        w = row[wp].strip()
        if w in ("", "-9", "-900"):
            continue
        if not w.lstrip("-").isdigit():
            die(f"verify: {path.name}: non-integer CatCatchWgt {w!r}")
        v = int(w)
        if v < 0 or v > U32_MAX:
            die(f"verify: {path.name}: out-of-range CatCatchWgt {v}")
        if v and v not in group_w[key[:8]]:
            group_w[key[:8]].add(v)
            out.append(v)
    n = sum(dtc.values())
    unjoined = dtc["<nomatch>"]
    other = n - unjoined - sum(dtc[d] for d in ("R", "S", "P", "C"))
    if unjoined > 0.01 * n or other > 0.01 * n:
        die(f"verify: {path.name}: unjoined={unjoined} other_datatype={other} of {n} categories")
    return out


def manifest_series(text):
    """Minimal TOML read of [[series]] sample_count/total_size_bytes."""
    m = re.search(r"\[\[series\]\](.*)", text, re.S)
    if not m:
        die("manifest has no [[series]]")
    body = m.group(1)
    sc = re.search(r"^sample_count\s*=\s*(\d+)", body, re.M)
    tb = re.search(r"^total_size_bytes\s*=\s*(\d+)", body, re.M)
    return int(sc.group(1)), int(tb.group(1))


def cmd_verify(a):
    ddir = Path(a.downloads)
    root = Path(a.data_root)
    idx_path = root / "index" / DATASET_ID / "samples.jsonl"
    index = {}
    for line in idx_path.read_text(encoding="ascii").splitlines():
        r = json.loads(line)
        index[r["sample_path"]] = r
    out_dir = root / "samples" / DATASET_ID / SERIES_ID
    on_disk = {str(p.relative_to(root)) for p in out_dir.glob("*.bin")}
    if on_disk != set(index):
        die(f"sample files and index disagree: extra={sorted(on_disk - set(index))[:5]} "
            f"missing={sorted(set(index) - on_disk)[:5]}")
    expected = set()
    n_vals = n_bytes = n_big = 0
    n_adj = n_pairs = 0
    worst_adj = 0.0
    dt_total = collections.Counter()
    for s, y, q in read_pins(a.pins):
        kind, z = file_status(ddir, s, y, q)
        if kind != "zip":
            continue
        hz = ddir / zip_name(s, y, q, "HH")
        if not hz.is_file():
            die(f"verify: HH zip missing for {s} {y} Q{q}")
        dtc = collections.Counter()
        vals = rederive(z, rederive_hh(hz), dtc)
        dt_total.update(dtc)
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{s}_{y}_Q{q}.u32le.bin"
        if len(vals) < MIN_VALUES:
            if rel in index:
                die(f"{rel}: only {len(vals)} values but sample exists")
            continue
        expected.add(rel)
        if rel not in index:
            die(f"{rel}: expected sample missing from index")
        r = index[rel]
        data = (root / rel).read_bytes()
        want = array.array("I", vals)
        if sys.byteorder != "little":
            want.byteswap()
        if data != want.tobytes():
            die(f"{rel}: bytes differ from independent re-derivation")
        checks = dict(dataset_id=DATASET_ID, series_id=SERIES_ID, numeric_kind="uint",
                      bit_width=32, endianness="little", element_size_bytes=4,
                      sample_size_bytes=len(data), value_count=len(vals),
                      survey=s, year=y, quarter=q, min=min(vals), max=max(vals),
                      sha256=hashlib.sha256(data).hexdigest())
        for k, v in checks.items():
            if r.get(k) != v:
                die(f"{rel}: index {k}={r.get(k)!r}, expected {v!r}")
        counts = collections.Counter(vals)
        distinct = len(counts)
        mode_share = counts.most_common(1)[0][1] / len(vals)
        if distinct < 100:
            die(f"{rel}: degenerate, only {distinct} distinct values")
        if mode_share >= 0.5:
            die(f"{rel}: one value covers {mode_share:.0%} of the sample")
        if min(vals) < 1:
            die(f"{rel}: zero value present")
        adj = sum(1 for i in range(1, len(vals)) if vals[i] == vals[i - 1])
        adj_frac = adj / (len(vals) - 1)
        if adj_frac > MAX_ADJ_EQUAL:
            die(f"{rel}: {adj_frac:.4f} of adjacent values are equal (> {MAX_ADJ_EQUAL})")
        n_adj += adj
        n_pairs += len(vals) - 1
        worst_adj = max(worst_adj, adj_frac)
        n_vals += len(vals)
        n_bytes += len(data)
        n_big += sum(1 for v in vals if v > 65535)
    if expected != set(index):
        die(f"index has unexpected samples {sorted(set(index) - expected)[:5]}")
    # Series-level use of the upper bytes (samples are never selected by max).
    big = sum(1 for r in index.values() if r["max"] > 65535)
    frac_big = n_big / n_vals if n_vals else 0
    print(f"upper_bytes values_gt_65535={n_big}/{n_vals} ({frac_big:.4f}) "
          f"samples_max_gt_65535={big}/{len(index)}")
    print(f"adjacent_equal series={n_adj / n_pairs:.4f} ({n_adj}/{n_pairs}) "
          f"worst_sample={worst_adj:.4f}")
    print(f"datatype_categories {json.dumps(dict(sorted(dt_total.items())))}")
    if frac_big < 0.01:
        die(f"only {frac_big:.4f} of values exceed 65535 (< 1%)")
    if big < len(index) * 0.5:
        die(f"only {big}/{len(index)} samples have max > 65535 (< 50%)")
    sc, tb = manifest_series(Path(a.manifest).read_text(encoding="utf-8"))
    if (sc, tb) != (len(index), n_bytes):
        die(f"manifest sample_count/total_size_bytes {sc}/{tb} != realized {len(index)}/{n_bytes}")
    if n_vals < 10000 and n_bytes < 100000:
        die("below repository floor")
    sizes = sorted(r["value_count"] for r in index.values())
    median = sizes[len(sizes) // 2]
    if median < 1000:
        die(f"median sample {median} values < 1000")
    print(f"verify_ok samples={len(index)} values={n_vals} bytes={n_bytes} median_values={median}")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("check-zip", "check-hh"):
        c = sub.add_parser(name)
        c.add_argument("--zip", required=True)
        c.add_argument("--survey", required=True)
        c.add_argument("--year", type=int, required=True)
        c.add_argument("--quarter", type=int, required=True)
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--pins", required=True)
        p.add_argument("--downloads", required=True)
        p.add_argument("--data-root", required=True)
        if name == "verify":
            p.add_argument("--manifest", required=True)
    a = ap.parse_args()
    {"check-zip": cmd_check_zip, "check-hh": cmd_check_hh,
     "build": cmd_build, "verify": cmd_verify}[a.cmd](a)


if __name__ == "__main__":
    main()
