#!/usr/bin/env python3
"""Parser / validator for ENCODE eCLIP input-normalized narrowPeak .bed.gz files.

Layout (10 tab-separated columns, no header):
  chrom  start  end  name  score  strand  log2FC  -log10p  -1  -1
Column 7 (signalValue) is the per-peak log2 fold enrichment over the
size-matched input; column 8 (pValue) is -log10 p (capped at 400).

Regime checks (ENCODE3 Perl input normalization only):
  * within every maximal run of consecutive rows sharing (chrom, strand),
    column 8 is non-increasing (rows sorted by -log10 p descending);
  * no column-7 token has more than 15 significant digits (%.15g prints).

Usage:
  eclip_bed.py selftest
  eclip_bed.py check FILE SIZE MD5      (exit 0 if valid; prints a summary)
"""
import gzip
import hashlib
import io
import math
import os
import sys
import tempfile

N_COLS = 10
MIN_ROWS = 100
MAX_SIG_DIGITS = 15


class EclipBedError(Exception):
    pass


def _int(tok, where):
    if not tok or not tok.isdigit():
        raise EclipBedError(f"{where}: non-integer field {tok!r}")
    return int(tok)


def _finite(tok, where):
    try:
        v = float(tok)
    except ValueError:
        raise EclipBedError(f"{where}: non-numeric field {tok!r}") from None
    if not math.isfinite(v):
        raise EclipBedError(f"{where}: non-finite value {tok!r}")
    return v


def sig_digits(tok):
    """Significant digits of a decimal token (sign, exponent, point stripped)."""
    m = tok.lstrip("+-").lower().split("e")[0].replace(".", "")
    return len(m.strip("0"))


def parse_text(text):
    """Return (log2fc_values, stats) for the decompressed file text."""
    if not text.endswith("\n"):
        raise EclipBedError("missing trailing newline")
    lines = text[:-1].split("\n")
    vals = []
    pzero = 0
    blocks = 0
    prev_key = None
    prev_p = None
    for i, line in enumerate(lines):
        where = f"row {i}"
        p = line.split("\t")
        if len(p) != N_COLS:
            raise EclipBedError(f"{where}: {len(p)} columns")
        if not p[0].startswith("chr"):
            raise EclipBedError(f"{where}: bad chrom {p[0]!r}")
        s, e = _int(p[1], where), _int(p[2], where)
        if e <= s:
            raise EclipBedError(f"{where}: end {e} <= start {s}")
        _int(p[4], where)
        if p[5] not in ("+", "-"):
            raise EclipBedError(f"{where}: bad strand {p[5]!r}")
        if p[8] != "-1" or p[9] != "-1":
            raise EclipBedError(f"{where}: columns 9/10 are {p[8]!r}/{p[9]!r}, expected -1/-1")
        fc = _finite(p[6], where)
        pv = _finite(p[7], where)
        if pv < 0.0:
            raise EclipBedError(f"{where}: negative -log10 p {pv!r}")
        if sig_digits(p[6]) > MAX_SIG_DIGITS:
            raise EclipBedError(f"{where}: log2FC token {p[6]!r} has more than {MAX_SIG_DIGITS} significant digits")
        key = (p[0], p[5])
        if key != prev_key:
            blocks += 1
            prev_key = key
        elif pv > prev_p:
            raise EclipBedError(f"{where}: -log10 p {pv!r} > previous {prev_p!r} within (chrom, strand) block {key}")
        prev_p = pv
        pzero += pv == 0.0
        vals.append(fc)
    if len(vals) < MIN_ROWS:
        raise EclipBedError(f"only {len(vals)} rows")
    if len(set(vals)) < 2:
        raise EclipBedError("constant log2FC column")
    return vals, {"rows": len(vals), "pvalue_zero_rows": pzero, "chrom_strand_blocks": blocks}


def md5_file(path):
    h = hashlib.md5()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def check_file(path, size, md5):
    got = os.path.getsize(path)
    if got != size:
        raise EclipBedError(f"size {got} != pinned {size}")
    m = md5_file(path)
    if m != md5:
        raise EclipBedError(f"md5 {m} != pinned {md5}")
    with gzip.open(path, "rb") as fh:
        raw = fh.read()
    return parse_text(raw.decode("ascii"))


def selftest():
    good = (
        "chr1\t16054\t16126\t.\t200\t-\t1.23103769269271\t0.172859890661466\t-1\t-1\n"
        "chr1\t17457\t17508\t.\t200\t-\t-1.17660570493387\t0.0\t-1\t-1\n"
        "chr14_GL000194v1_random\t81947\t82002\tHNRNPA1_K562_rep01\t1000\t+\t2.23843179434498\t400.0\t-1\t-1\n"
    ) * 40
    vals, st = parse_text(good)
    assert len(vals) == 120 and st["pvalue_zero_rows"] == 40, st
    assert vals[1] == -1.17660570493387 and vals[2] == 2.23843179434498
    assert sig_digits("-0.000123450") == 5 and sig_digits("1.5e-05") == 2 and sig_digits("100") == 1
    bad_cases = [
        good.replace("\t-1\t-1\n", "\t-1\t0\n", 1),
        good.replace("1.23103769269271", "nan", 1),
        good.replace("1.23103769269271", "inf", 1),
        good.replace("\t-\t", "\t.\t", 1),
        good.replace("16126", "16000", 1),
        good.replace("\t-1\t-1\n", "\t-1\n", 1),
        good[:-1],
        good[: good.index("\n") + 1] * 120,
        good[: good.index("\n") + 1] * 50,
        good.replace("2.23843179434498", "2.2384317943449803", 1),
        good.replace("\t0.0\t-1", "\t0.5\t-1", 1),
    ]
    for j, b in enumerate(bad_cases):
        try:
            parse_text(b)
        except EclipBedError:
            continue
        raise AssertionError(f"bad case {j} accepted")
    # round trip through gzip + size/md5 check
    with tempfile.TemporaryDirectory() as td:
        p = os.path.join(td, "x.bed.gz")
        with gzip.open(p, "wb") as fh:
            fh.write(good.encode())
        v2, _ = check_file(p, os.path.getsize(p), md5_file(p))
        assert v2 == vals
        try:
            check_file(p, os.path.getsize(p), "0" * 32)
            raise AssertionError("md5 mismatch accepted")
        except EclipBedError:
            pass
        with open(p, "rb") as fh:
            data = fh.read()
        with open(p, "wb") as fh:
            fh.write(data[:-12])
        try:
            check_file(p, os.path.getsize(p), md5_file(p))
            raise AssertionError("truncated gzip accepted")
        except (EclipBedError, EOFError, OSError):
            pass
    print("eclip_bed selftest ok")


def main(argv):
    if argv[1:2] == ["selftest"]:
        selftest()
        return 0
    if len(argv) == 5 and argv[1] == "check":
        try:
            vals, st = check_file(argv[2], int(argv[3]), argv[4])
        except (EclipBedError, EOFError, OSError, UnicodeDecodeError) as e:
            print(f"INVALID {argv[2]}: {e}", file=sys.stderr)
            return 1
        print(f"valid {os.path.basename(argv[2])} rows={st['rows']} min={min(vals)} max={max(vals)}")
        return 0
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
