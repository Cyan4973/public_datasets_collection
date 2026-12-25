#!/usr/bin/env python3
"""Parse and validate one ENCODE4 TF ChIP-seq 'IDR thresholded peaks' file (.bed.gz).

Used by download.sh (payload validation) and build_samples.py (emission).
verify_samples.py deliberately does NOT import this module.

The file is BED6+4 narrowPeak written by the ENCODE chip-seq-pipeline2 IDR
task: chrom, chromStart, chromEnd, name ('.'), score (IDR-derived int),
strand, signalValue (SPP signal of the pooled oracle peak, printed by IDR
with '%.5f'), pValue (always -1.00000: SPP reports none), qValue, summit
offset.  The pipeline sorts the rows with `sort -grk7`, i.e. by descending
signalValue.  Only column 7 (signalValue) is emitted.

Format validation (download and build, fatal):
  size + md5, gzip/ASCII, trailing newline, exactly 10 tab-separated fields,
  chrom/start/end interval, column 7 a non-negative decimal with exactly
  5 fraction digits, column 8 exactly '-1.00000'.
Admission (build only, the file is excluded and recorded, never re-sorted):
  >= 1,000 peaks, and column 7 non-increasing in stored order.

CLI:
  idrpeak.py selftest
  idrpeak.py check <file.bed.gz> <size> <md5>     # size + md5 + format parse
"""
import gzip
import hashlib
import os
import re
import struct
import sys

N_COLS = 10
COL = 6  # 0-based index of signalValue (column 7)
PVAL = "-1.00000"
MIN_ROWS = 1000
MIN_DISTINCT = 100
TOKEN_RE = re.compile(r"(0|[1-9][0-9]*)\.[0-9]{5}\Z")
INT_RE = re.compile(r"(0|[1-9][0-9]*)\Z")
CHROM_RE = re.compile(r"chr[0-9A-Za-z_]+\Z")


class PeakError(ValueError):
    pass


def parse_text(text: str):
    """Return the list of column-7 floats in stored row order. Raises PeakError on format errors."""
    if not text.endswith("\n"):
        raise PeakError("file does not end with a newline")
    lines = text[:-1].split("\n")
    vals = []
    for ln, line in enumerate(lines, start=1):
        f = line.split("\t")
        if len(f) != N_COLS:
            raise PeakError(f"line {ln}: {len(f)} fields, expected {N_COLS}")
        if not CHROM_RE.match(f[0]) or not INT_RE.match(f[1]) or not INT_RE.match(f[2]) or int(f[1]) >= int(f[2]):
            raise PeakError(f"line {ln}: bad interval {f[0]!r} {f[1]!r} {f[2]!r}")
        tok = f[COL]
        if not TOKEN_RE.match(tok):
            raise PeakError(f"line {ln}: signalValue token {tok!r} is not a non-negative 5-decimal number")
        if f[7] != PVAL:
            raise PeakError(f"line {ln}: pValue column {f[7]!r} != {PVAL!r}")
        vals.append(float(tok))
    return vals


def admission(vals):
    """Return None if the file is admitted, else the exclusion reason."""
    if len(vals) < MIN_ROWS:
        return "lt_1000_peaks"
    for i in range(1, len(vals)):
        if vals[i] > vals[i - 1]:
            return f"not_non_increasing_at_row_{i + 1}"
    return None


def md5_file(path: str) -> str:
    h = hashlib.md5()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def check_file(path: str, size: int, md5: str):
    st = os.stat(path).st_size
    if st != size:
        raise PeakError(f"{path}: size {st} != pinned {size}")
    got = md5_file(path)
    if got != md5:
        raise PeakError(f"{path}: md5 {got} != pinned {md5}")
    try:
        with gzip.open(path, "rb") as fh:
            raw = fh.read()
        text = raw.decode("ascii")
    except (OSError, EOFError, UnicodeDecodeError) as e:
        raise PeakError(f"{path}: cannot decompress/decode: {e}")
    return parse_text(text)


def _line(c, s, e, v, p=PVAL):
    return f"{c}\t{s}\t{e}\t.\t1000\t.\t{v}\t{p}\t1.85126\t242\n"


def selftest() -> None:
    rows = [("chr6", 16265783, 16266394, "787.69826"), ("chr1", 0, 771, "599.12543"),
            ("chrX", 5, 50, "599.12543"), ("chr10", 7, 9, "19.46684")]
    good = "".join(_line(*r) for r in rows)
    vals = parse_text(good)
    assert vals == [787.69826, 599.12543, 599.12543, 19.46684], vals
    assert struct.pack("<4d", *vals) == b"".join(struct.pack("<d", float(r[3])) for r in rows)
    assert admission(vals) == "lt_1000_peaks"
    long_desc = [float(f"{(5000 - i) // 3}.{i % 7:05d}") for i in range(1200)]
    long_desc.sort(reverse=True)
    assert admission(long_desc) is None  # ties allowed, >= 1,000 rows
    bump = list(long_desc)
    bump[600] = bump[599] + 1.0
    assert admission(bump) == "not_non_increasing_at_row_601", admission(bump)
    for bad_tok in ["-1.00000", "1.5", "1.234567", "NA", "", "01.00000", "1e3", "3.8201", "inf", "1404.6607"]:
        bad = good.replace("\t599.12543\t", f"\t{bad_tok}\t", 1)
        try:
            parse_text(bad)
        except PeakError:
            continue
        raise AssertionError(f"accepted bad token {bad_tok!r}")
    for bad in [good[:-1], good.replace("\t242\n", "\n", 1), good + "chr1\t1\t2\n",
                good.replace("chr6\t16265783\t16266394", "chr6\t16266394\t16265783"),
                good.replace("chr1\t0", "chr1\t-1"), good.replace("\t-1.00000\t", "\t-1\t", 1),
                good.replace("\t-1.00000\t", "\t3.20000\t", 1), good.replace("chr10", "10")]:
        try:
            parse_text(bad)
        except PeakError:
            continue
        raise AssertionError("accepted malformed file")
    print("idrpeak selftest ok")


def main() -> int:
    if len(sys.argv) >= 2 and sys.argv[1] == "selftest":
        selftest()
        return 0
    if len(sys.argv) == 5 and sys.argv[1] == "check":
        try:
            vals = check_file(sys.argv[2], int(sys.argv[3]), sys.argv[4])
        except PeakError as e:
            print(f"INVALID: {e}", file=sys.stderr)
            return 1
        print(f"valid peaks={len(vals)} admission={admission(vals) or 'ok'} "
              f"min={min(vals) if vals else None} max={max(vals) if vals else None}")
        return 0
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
