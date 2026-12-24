#!/usr/bin/env python3
"""Parse and validate one ENCODE4 MACS2 narrowPeak (.bed.gz) peak file.

Used by download.sh (payload validation) and build_samples.py (emission).
verify_samples.py deliberately does NOT import this module.

narrowPeak columns (BED6+4): chrom, chromStart, chromEnd, name, score, strand,
signalValue (MACS2 fold enrichment at the summit), pValue (-log10), qValue
(-log10), peak (summit offset).  Only column 7 (signalValue) is emitted.

CLI:
  narrowpeak.py selftest
  narrowpeak.py check <file.bed.gz> <size> <md5>     # size + md5 + full parse
"""
import gzip
import hashlib
import os
import re
import struct
import sys

N_COLS = 10
COL = 6  # 0-based index of signalValue (column 7)
MIN_ROWS = 1000
MIN_DISTINCT = 100  # low-depth libraries are coarse: ENCFF165VDC has 493 over 9,787 peaks
TOKEN_RE = re.compile(r"(0|[1-9][0-9]*)\.[0-9]{5}\Z")
INT_RE = re.compile(r"(0|[1-9][0-9]*)\Z")
CHROM_RE = re.compile(r"chr[0-9A-Za-z_]+\Z")


class PeakError(ValueError):
    pass


def parse_text(text: str, min_rows: int = MIN_ROWS, min_distinct: int = MIN_DISTINCT):
    """Return the list of column-7 floats in stored row order. Raises PeakError."""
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
        vals.append(float(tok))
    if len(vals) < min_rows:
        raise PeakError(f"only {len(vals)} peaks (< {min_rows})")
    if len(set(vals)) < min_distinct:
        raise PeakError(f"only {len(set(vals))} distinct signalValue values (< {min_distinct})")
    return vals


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


def selftest() -> None:
    rows = [("chr1", 100, 400, "Peak_1", 1000, "39.20559"), ("chr1", 900, 1200, "Peak_2", 17, "3.82017"),
            ("chrX", 5, 50, "Peak_3", 5, "1.25282"), ("chr10", 7, 9, "Peak_4", 666, "96.67152")]
    good = "".join(f"{c}\t{s}\t{e}\t{n}\t{sc}\t.\t{v}\t227.44075\t224.07478\t146\n" for c, s, e, n, sc, v in rows)
    vals = parse_text(good, min_rows=4, min_distinct=4)
    assert vals == [39.20559, 3.82017, 1.25282, 96.67152], vals
    assert struct.pack("<4d", *vals) == b"".join(struct.pack("<d", float(r[5])) for r in rows)
    # stored order kept (not re-sorted)
    assert vals[2] == 1.25282 and vals[3] == 96.67152
    for bad_tok in ["-1.00000", "1.5", "1.234567", "NA", "", "01.00000", "1e3", "3.8201", "inf"]:
        bad = good.replace("\t3.82017\t", f"\t{bad_tok}\t")
        try:
            parse_text(bad, min_rows=4, min_distinct=1)
        except PeakError:
            continue
        raise AssertionError(f"accepted bad token {bad_tok!r}")
    for bad in [good[:-1], good.replace("\t146\n", "\n", 1), good + "chr1\t1\t2\n",
                good.replace("chr1\t100\t400", "chr1\t400\t100"), good.replace("chr1\t100", "chr1\t-100")]:
        try:
            parse_text(bad, min_rows=4, min_distinct=1)
        except PeakError:
            continue
        raise AssertionError("accepted malformed file")
    try:
        parse_text(good, min_rows=5, min_distinct=1)
        raise AssertionError("accepted too few rows")
    except PeakError:
        pass
    try:
        parse_text(good.replace("3.82017", "39.20559").replace("1.25282", "39.20559"), min_rows=4, min_distinct=3)
        raise AssertionError("accepted too few distinct values")
    except PeakError:
        pass
    print("narrowpeak selftest ok")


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
        print(f"valid peaks={len(vals)} distinct={len(set(vals))} min={min(vals)} max={max(vals)}")
        return 0
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
