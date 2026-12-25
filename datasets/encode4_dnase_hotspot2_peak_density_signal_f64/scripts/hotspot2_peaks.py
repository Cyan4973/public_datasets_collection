#!/usr/bin/env python3
"""Parse and validate one ENCODE4 hotspot2 DNase-seq narrowPeak (.bed.gz) file.

Used by download.sh (payload validation) and build_samples.py (emission).
verify_samples.py deliberately does NOT import this module.

The ENCODE4 DNase pipeline (hotspot2 density-peaks.bash) writes each peak as
  chrom start end "." "0" "." <density> "-1" "-1" <half-bin>
where <density> = count * (1000000 / total_tags), computed in awk (double) and
printed with awk's default "%.6g".  Only column 7 is emitted.

Per-file checks (any failure rejects the file):
  * exactly 10 tab-separated fields; chrN interval with start < end;
  * columns 4/5/6/8/9 are "."/"0"/"."/"-1"/"-1"; column 10 a plain integer;
  * column 7 is a plain positive decimal (no sign, exponent, leading zero or
    trailing fraction zero), has at most 6 significant digits, and is exactly
    what "%.6g" prints for its own value;
  * no value is zero;
  * at most 1% of values are integer-valued (an all-integer column 7 is the
    ENCODE3 dnase-call-hotspots-*-step-v-2-1 raw-count regime);
  * >= 1,000 peaks and >= 50 distinct values.

CLI:
  hotspot2_peaks.py selftest
  hotspot2_peaks.py check <file.bed.gz> <size> <md5>     # size + md5 + full parse
"""
import gzip
import hashlib
import os
import re
import struct
import sys

N_COLS = 10
COL = 6  # 0-based index of the density column (column 7)
MIN_ROWS = 1000
MIN_DISTINCT = 50  # low-depth libraries give coarse lattices: ENCFF637NQZ has 159 over 21,726 peaks
MAX_INT_FRACTION = 0.01
TOKEN_RE = re.compile(r"(0|[1-9][0-9]*)(\.[0-9]*[1-9])?\Z")
INT_RE = re.compile(r"(0|[1-9][0-9]*)\Z")
CHROM_RE = re.compile(r"chr[0-9A-Za-z_]+\Z")
FIXED = {3: ".", 4: "0", 5: ".", 7: "-1", 8: "-1"}


class PeakError(ValueError):
    pass


def sig_digits(tok: str) -> int:
    return len(tok.replace(".", "").lstrip("0"))


def parse_text(text: str, min_rows: int = MIN_ROWS, min_distinct: int = MIN_DISTINCT):
    """Return the list of column-7 floats in stored row order. Raises PeakError."""
    if not text.endswith("\n"):
        raise PeakError("file does not end with a newline")
    lines = text[:-1].split("\n")
    vals = []
    n_int = 0
    for ln, line in enumerate(lines, start=1):
        f = line.split("\t")
        if len(f) != N_COLS:
            raise PeakError(f"line {ln}: {len(f)} fields, expected {N_COLS}")
        if not CHROM_RE.match(f[0]) or not INT_RE.match(f[1]) or not INT_RE.match(f[2]) or int(f[1]) >= int(f[2]):
            raise PeakError(f"line {ln}: bad interval {f[0]!r} {f[1]!r} {f[2]!r}")
        for c, want in FIXED.items():
            if f[c] != want:
                raise PeakError(f"line {ln}: column {c + 1} is {f[c]!r}, expected {want!r}")
        if not INT_RE.match(f[9]):
            raise PeakError(f"line {ln}: column 10 {f[9]!r} is not an integer")
        tok = f[COL]
        if not TOKEN_RE.match(tok):
            raise PeakError(f"line {ln}: density token {tok!r} is not a plain non-negative decimal")
        if sig_digits(tok) > 6:
            raise PeakError(f"line {ln}: density token {tok!r} has more than 6 significant digits")
        v = float(tok)
        if v == 0.0:
            raise PeakError(f"line {ln}: zero density")
        if "%.6g" % v != tok:
            raise PeakError(f"line {ln}: density token {tok!r} is not the %.6g rendering of its value")
        if "." not in tok:
            n_int += 1
        vals.append(v)
    if len(vals) < min_rows:
        raise PeakError(f"only {len(vals)} peaks (< {min_rows})")
    if n_int > MAX_INT_FRACTION * len(vals):
        raise PeakError(f"{n_int} of {len(vals)} densities are integer-valued (raw-count v2-1 regime?)")
    if len(set(vals)) < min_distinct:
        raise PeakError(f"only {len(set(vals))} distinct density values (< {min_distinct})")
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
    toks = ["3.967", "1.9313", "0.491452", "21.3568", "2.59615", "14.563", "0.1"]
    rows = [("chr1", 100, 400), ("chr1", 900, 1200), ("chr10", 5, 50), ("chr2", 7, 9),
            ("chrX", 1, 3), ("chrY", 10, 30), ("chr22", 4, 8)]
    good = "".join(f"{c}\t{s}\t{e}\t.\t0\t.\t{t}\t-1\t-1\t75\n" for (c, s, e), t in zip(rows, toks))
    vals = parse_text(good, min_rows=7, min_distinct=7)
    assert vals == [3.967, 1.9313, 0.491452, 21.3568, 2.59615, 14.563, 0.1], vals
    assert struct.pack("<7d", *vals) == b"".join(struct.pack("<d", float(t)) for t in toks)
    # stored order kept (not re-sorted)
    assert vals[2] == 0.491452 and vals[3] == 21.3568
    for bad_tok in ["-1.5", "1.50", "1.2345678", "NA", "", "01.5", "1e-05", "2.3e+06", "inf", "0", "0.0",
                    ".5", "5.", "+1.2", "1234567", "0.1234567"]:
        bad = good.replace("\t1.9313\t", f"\t{bad_tok}\t")
        try:
            parse_text(bad, min_rows=7, min_distinct=1)
        except PeakError:
            continue
        raise AssertionError(f"accepted bad token {bad_tok!r}")
    for bad in [good[:-1], good.replace("\t75\n", "\n", 1), good + "chr1\t1\t2\n",
                good.replace("chr1\t100\t400", "chr1\t400\t100"), good.replace("chr1\t100", "chr1\t-100"),
                good.replace("\t0\t.\t3.967", "\t5\t.\t3.967"), good.replace("\t1.9313\t-1\t-1", "\t1.9313\t-1\t2.5"),
                good.replace(".\t0\t.\t2.59615", "x\t0\t.\t2.59615"), good.replace("21.3568\t-1\t-1\t75", "21.3568\t-1\t-1\tx")]:
        try:
            parse_text(bad, min_rows=7, min_distinct=1)
        except PeakError:
            continue
        raise AssertionError("accepted malformed file")
    # integer-valued densities (raw-count regime) rejected
    raw = "".join(f"{c}\t{s}\t{e}\t.\t0\t.\t{n}\t-1\t-1\t75\n" for (c, s, e), n in zip(rows, [3, 17, 5, 9, 12, 4, 8]))
    try:
        parse_text(raw, min_rows=7, min_distinct=1)
        raise AssertionError("accepted all-integer densities")
    except PeakError:
        pass
    try:
        parse_text(good, min_rows=8, min_distinct=1)
        raise AssertionError("accepted too few rows")
    except PeakError:
        pass
    try:
        parse_text(good, min_rows=7, min_distinct=8)
        raise AssertionError("accepted too few distinct values")
    except PeakError:
        pass
    print("hotspot2_peaks selftest ok")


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
