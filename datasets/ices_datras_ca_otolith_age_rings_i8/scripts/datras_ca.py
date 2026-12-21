#!/usr/bin/env python3
"""ICES DATRAS CA otolith age (AgeRings, integer years) -> int8.

Subcommands
  check-zip  validate one downloaded GetDATRAS CA zip (used by download.sh)
  build      emit one int8 sample per survey-year-quarter + samples.jsonl
  verify     independently re-derive every sample and check index/manifest
  selftest   exercise both parsers on a synthetic in-memory zip

Values are the published AgeRings of every CA row, in published row order
(no expansion by CANoAtLngt). -9 (the DATRAS exchange-format missing code,
"fish not aged") is kept as the native code. Blank / "NA" cells are not a
documented DATRAS code: they are dropped and counted. Negatives other than -9
(e.g. ES hake '-1', isolated typos) are neither ages nor the documented code:
they are dropped and counted. Any non-integral value or any value above 127 is
fatal.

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

DATASET_ID = "ices_datras_ca_otolith_age_rings_i8"
SERIES_ID = DATASET_ID
MIN_VALUES = 1000
MAX_MISSING_FRAC = 0.80   # a file whose -9 share is >= 80% is dropped
MISSING_CODE = -9
I8_MAX = 127
REQUIRED = [
    "RecordType", "Survey", "Quarter", "Year", "Country", "Ship", "Gear",
    "StNo", "HaulNo", "SpecCodeType", "SpecCode", "LngtClass", "PlusGr",
    "AgeRings", "CANoAtLngt", "DateofCalculation",
]
BLANKS = ("", "NA")


class BadValue(ValueError):
    pass


def die(msg):
    sys.stderr.write(f"FATAL: {msg}\n")
    sys.exit(1)


def zip_name(survey, year, quarter):
    return f"CA_{survey}_{year}_Q{quarter}.zip"


def sample_name(survey, year, quarter):
    return f"{survey}_{year}_Q{quarter}.i8.bin"


def read_pins(path):
    pins = []
    for line in Path(path).read_text(encoding="ascii").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        s, y, q = line.split("\t")
        pins.append((s, int(y), int(q)))
    return pins


def read_table_bytes(path):
    with zipfile.ZipFile(path) as z:
        names = z.namelist()
        if names != ["Table.csv"]:
            raise ValueError(f"zip members {names}, expected ['Table.csv']")
        return z.read("Table.csv")


def parse_age(cell):
    """Build-side parser: None for blank/NA, else an int (int(float()))."""
    s = cell.strip()
    if s in BLANKS:
        return None
    try:
        f = float(s)
    except ValueError:
        raise BadValue(f"AgeRings {cell!r} is not numeric")
    if f != f or not f.is_integer():
        raise BadValue(f"AgeRings {cell!r} is not integral")
    return int(f)


# --------------------------------------------------------------------- check
def cmd_check_zip(a):
    p = Path(a.zip)
    raw = p.read_bytes()
    if raw[:4] != b"PK\x03\x04":
        die(f"{p.name}: not a zip (first bytes {raw[:4]!r})")
    try:
        text = read_table_bytes(p).decode("utf-8-sig")
    except Exception as e:  # noqa: BLE001
        die(f"{p.name}: unreadable zip: {e}")
    reader = csv.DictReader(io.StringIO(text, newline=""))
    hdr = reader.fieldnames or []
    missing = [f for f in REQUIRED if f not in hdr]
    if missing:
        die(f"{p.name}: header lacks {missing}; header={hdr}")
    rows = n_m9 = n_blank = n_bad_range = 0
    max_age = None
    docs = set()
    want = (a.survey, str(a.year), str(a.quarter))
    for r in reader:
        rows += 1
        if r["RecordType"].strip() != "CA":
            die(f"{p.name}: row {rows} RecordType {r['RecordType']!r}")
        got = (r["Survey"].strip(), r["Year"].strip(), r["Quarter"].strip())
        if got != want:
            die(f"{p.name}: row {rows} is {'/'.join(got)}, requested {'/'.join(want)}")
        try:
            v = parse_age(r["AgeRings"])
        except BadValue as e:
            die(f"{p.name}: row {rows}: {e}")
        if v is None:
            n_blank += 1
        elif v == MISSING_CODE:
            n_m9 += 1
        else:
            if v < 0 or v > I8_MAX:
                n_bad_range += 1   # negatives dropped, >127 fatal in build/verify
            max_age = v if max_age is None else max(max_age, v)
        docs.add(r["DateofCalculation"].strip())
    sha = hashlib.sha256(raw).hexdigest()
    print(f"{a.survey}\t{a.year}\t{a.quarter}\t{len(raw)}\t{sha}\t{rows}\t{n_m9}\t"
          f"{n_blank}\t{n_bad_range}\t{'' if max_age is None else max_age}\t"
          f"{max(docs) if docs else ''}")


# --------------------------------------------------------------------- build
def extract_file(path, stats):
    """Return the kept AgeRings values of one CA file in published row order."""
    text = read_table_bytes(path).decode("utf-8-sig")
    reader = csv.DictReader(io.StringIO(text, newline=""))
    vals = []
    for r in reader:
        stats["rows"] += 1
        try:
            v = parse_age(r["AgeRings"])
        except BadValue as e:
            die(f"{path.name}: row {stats['rows']}: {e}")
        if v is None:
            stats["blank_or_na_dropped"] += 1
            continue
        if v == MISSING_CODE:
            stats["missing_m9_kept"] += 1
        elif v < 0:
            # Not a valid age and not the documented -9 code (e.g. ES hake '-1',
            # PL typos '-5', '-95'): dropped and counted, never remapped.
            stats["invalid_negative_dropped"] += 1
            continue
        elif v > I8_MAX:
            die(f"{path.name}: row {stats['rows']}: AgeRings {v} exceeds int8")
        if r["PlusGr"].strip() == "+":
            stats["plus_group_rows"] += 1
        vals.append(v)
    return vals


STAT_KEYS = ["rows", "blank_or_na_dropped", "invalid_negative_dropped", "missing_m9_kept",
             "plus_group_rows"]


def file_status(ddir, s, y, q):
    z = ddir / zip_name(s, y, q)
    if z.is_file():
        return "zip", z
    if (ddir / (zip_name(s, y, q) + ".empty")).is_file():
        return "empty", None
    die(f"missing download for CA {s} {y} Q{q}: {z}; run download.sh")


def encode(vals):
    arr = array.array("b", vals)
    if arr.itemsize != 1:
        die("array('b') is not 1 byte on this platform")
    return arr.tobytes()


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
    totals = collections.Counter()
    hist = collections.Counter()
    for s, y, q in pins:
        kind, z = file_status(ddir, s, y, q)
        if kind == "empty":
            totals["empty_quarters_204"] += 1
            continue
        st = collections.Counter(dict.fromkeys(STAT_KEYS, 0))
        vals = extract_file(z, st)
        st = {k: st[k] for k in STAT_KEYS}
        for k in STAT_KEYS:
            totals[k] += st[k]
        n = len(vals)
        m9 = sum(1 for v in vals if v == MISSING_CODE)
        rec = dict(survey=s, year=y, quarter=q, values=n,
                   missing_frac=round(m9 / n, 4) if n else None, **st)
        if n < MIN_VALUES:
            rec["dropped_reason"] = f"fewer than {MIN_VALUES} values"
            dropped.append(rec)
            totals["dropped_small"] += 1
            continue
        if m9 >= MAX_MISSING_FRAC * n:
            rec["dropped_reason"] = f"-9 (not aged) share {m9 / n:.3f} >= {MAX_MISSING_FRAC}"
            dropped.append(rec)
            totals["dropped_mostly_missing"] += 1
            continue
        data = encode(vals)
        name = sample_name(s, y, q)
        path = out_dir / name
        path.write_bytes(data)
        stored = array.array("b", data)
        hist.update(stored)
        rec.update(min=min(stored), max=max(stored), distinct=len(set(stored)), sample=name)
        per_sample.append(rec)
        index.append(dict(
            dataset_id=DATASET_ID, series_id=SERIES_ID,
            sample_path=str(path.relative_to(root)),
            numeric_kind="int", bit_width=8, endianness="little",
            element_size_bytes=1, sample_size_bytes=len(data), value_count=n,
            survey=s, year=y, quarter=q,
            min=min(stored), max=max(stored), sha256=hashlib.sha256(data).hexdigest(),
        ))
        print(f"sample {name} values={n} max={max(stored)} missing_frac={m9 / n:.3f} "
              f"blank_na={st['blank_or_na_dropped']} neg_dropped={st['invalid_negative_dropped']} plus_group={st['plus_group_rows']}")
    by_survey = collections.Counter(r["survey"] for r in index)
    lost = sorted({s for s, _, _ in pins} - set(by_survey))
    with open(idx_dir / "samples.jsonl", "w", encoding="ascii") as fh:
        for rec in index:
            fh.write(json.dumps(rec, sort_keys=True) + "\n")
    n_vals = sum(r["value_count"] for r in index)
    n_bytes = sum(r["sample_size_bytes"] for r in index)
    summary = dict(samples=len(index), values=n_vals, bytes=n_bytes,
                   dropped_quarters=len(dropped), totals=dict(totals),
                   samples_by_survey=dict(sorted(by_survey.items())),
                   surveys_without_samples=lost,
                   value_histogram={str(k): hist[k] for k in sorted(hist)},
                   missing_frac_series=round(hist[MISSING_CODE] / n_vals, 4) if n_vals else None,
                   per_sample=per_sample, dropped=dropped)
    (filt_dir / "ingest_stats.json").write_text(json.dumps(summary, indent=1) + "\n")
    print(f"build_summary samples={len(index)} values={n_vals} bytes={n_bytes} "
          f"dropped_quarters={len(dropped)} by_survey={json.dumps(summary['samples_by_survey'])} "
          f"surveys_without_samples={lost} totals={json.dumps(dict(totals))} "
          f"missing_frac_series={summary['missing_frac_series']}")
    if not index:
        die("no samples built")


# -------------------------------------------------------------------- verify
AGE_RE = re.compile(r"(-?[0-9]+)(?:\.0*)?")


def rederive(path):
    """Independent re-derivation: csv.reader over header positions, regex parse."""
    with zipfile.ZipFile(path) as z:
        text = z.read("Table.csv").decode("utf-8")
    if text.startswith("\ufeff"):
        text = text[1:]
    rows = csv.reader(text.splitlines())
    hdr = next(rows)
    pos = {h: i for i, h in enumerate(hdr)}
    ap = pos["AgeRings"]
    out = []
    blank = neg = 0
    for row in rows:
        if not row:
            continue
        cell = row[ap].strip()
        if cell == "" or cell == "NA":
            blank += 1
            continue
        m = AGE_RE.fullmatch(cell)
        if not m:
            die(f"verify: {path.name}: AgeRings {cell!r} is not an integer")
        v = int(m.group(1))
        if v < 0 and v != -9:
            neg += 1
            continue
        if v > 127:
            die(f"verify: {path.name}: AgeRings {v} above int8 range")
        out.append(v)
    return out, blank, neg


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
    n_vals = n_bytes = n_m9 = n_blank = n_neg = 0
    hist = collections.Counter()
    by_survey = collections.Counter()
    worst_missing = 0.0
    for s, y, q in read_pins(a.pins):
        z = ddir / f"CA_{s}_{y}_Q{q}.zip"
        if not z.is_file():
            if not (ddir / f"CA_{s}_{y}_Q{q}.zip.empty").is_file():
                die(f"verify: no download or .empty marker for {s} {y} Q{q}")
            continue
        vals, blank, neg = rederive(z)
        n_blank += blank
        n_neg += neg
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{s}_{y}_Q{q}.i8.bin"
        miss = sum(1 for v in vals if v == -9)
        keep = len(vals) >= 1000 and miss / len(vals) < 0.80
        if not keep:
            if rel in index:
                die(f"{rel}: n={len(vals)} missing={miss} should have been dropped")
            continue
        expected.add(rel)
        if rel not in index:
            die(f"{rel}: expected sample missing from index")
        r = index[rel]
        data = (root / rel).read_bytes()
        want = bytes(v & 0xFF for v in vals)
        if data != want:
            die(f"{rel}: bytes differ from independent re-derivation")
        stored = [b - 256 if b > 127 else b for b in data]
        checks = dict(dataset_id=DATASET_ID, series_id=SERIES_ID, numeric_kind="int",
                      bit_width=8, endianness="little", element_size_bytes=1,
                      sample_size_bytes=len(data), value_count=len(vals),
                      survey=s, year=y, quarter=q, min=min(stored), max=max(stored),
                      sha256=hashlib.sha256(data).hexdigest())
        for k, v in checks.items():
            if r.get(k) != v:
                die(f"{rel}: index {k}={r.get(k)!r}, expected {v!r}")
        counts = collections.Counter(stored)
        if len(counts) < 3:
            die(f"{rel}: degenerate, only {len(counts)} distinct values")
        top_v, top_n = counts.most_common(1)[0]
        if top_n >= 0.80 * len(stored):
            die(f"{rel}: value {top_v} covers {top_n / len(stored):.0%} of the sample")
        if max(stored) <= 0:
            die(f"{rel}: no aged fish (max {max(stored)})")
        hist.update(counts)
        by_survey[s] += 1
        worst_missing = max(worst_missing, miss / len(vals))
        n_m9 += miss
        n_vals += len(vals)
        n_bytes += len(data)
    if expected != set(index):
        die(f"index has unexpected samples {sorted(set(index) - expected)[:5]}")
    if not index:
        die("no samples")
    print(f"value_histogram {json.dumps({str(k): hist[k] for k in sorted(hist)})}")
    print(f"missing_m9 series={n_m9 / n_vals:.4f} worst_sample={worst_missing:.4f} "
          f"blank_or_na_dropped={n_blank} invalid_negative_dropped={n_neg}")
    print(f"samples_by_survey {json.dumps(dict(sorted(by_survey.items())))}")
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


# ------------------------------------------------------------------ selftest
def cmd_selftest(_a):
    hdr = ",".join(REQUIRED)
    def row(age, plus="-9"):
        d = dict.fromkeys(REQUIRED, "x")
        d.update(RecordType="CA", Survey="T", Year="2000", Quarter="1",
                 PlusGr=plus, AgeRings=age, DateofCalculation="20200101")
        return ",".join(d[k] for k in REQUIRED)
    cells = ["3", "-9", "2.0", "", "NA", "0", "-1", "127", " 5 ", "-95", "12.00"]
    want = [3, -9, 2, 0, 127, 5, 12]
    body = "\ufeff" + "\r\n".join([hdr] + [row(c) for c in cells] + [row("4", "+")]) + "\r\n"
    want.append(4)
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "CA_T_2000_Q1.zip"
        with zipfile.ZipFile(p, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("Table.csv", body.encode("utf-8"))
        st = collections.Counter()
        got = extract_file(p, st)
        assert got == want, (got, want)
        assert st["blank_or_na_dropped"] == 2 and st["invalid_negative_dropped"] == 2, st
        assert st["missing_m9_kept"] == 1 and st["plus_group_rows"] == 1, st
        got2, blank, neg = rederive(p)
        assert got2 == want and blank == 2 and neg == 2, (got2, blank, neg)
        assert encode(got) == bytes(v & 0xFF for v in want)
        assert array.array("b", encode(got)).tolist() == want
        for bad in ("2.5", "abc", "128", "-2.5"):
            with zipfile.ZipFile(p, "w") as z:
                z.writestr("Table.csv", ("\ufeff" + hdr + "\r\n" + row(bad) + "\r\n").encode())
            for fn in (lambda: extract_file(p, collections.Counter()), lambda: rederive(p)):
                try:
                    fn()
                except (SystemExit, BadValue):
                    continue
                raise AssertionError(f"{bad!r} accepted")
    print("selftest ok")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check-zip")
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
    sub.add_parser("selftest")
    a = ap.parse_args()
    {"check-zip": cmd_check_zip, "build": cmd_build, "verify": cmd_verify,
     "selftest": cmd_selftest}[a.cmd](a)


if __name__ == "__main__":
    main()
