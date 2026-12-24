#!/usr/bin/env python3
"""Parse and validate one ENCODE4 RSEM transcript-quantification TSV.

Used by download.sh (payload validation) and build_samples.py (emission).
verify_samples.py deliberately does NOT import this module.

CLI:
  rsem_tsv.py selftest
  rsem_tsv.py check <file.tsv> <size> <md5>     # size + md5 + full parse
"""
import hashlib
import os
import re
import struct
import sys

HEADER = ("transcript_id\tgene_id\tlength\teffective_length\texpected_count\tTPM\tFPKM\tIsoPct\t"
          "posterior_mean_count\tposterior_standard_deviation_of_count\tpme_TPM\tpme_FPKM\t"
          "IsoPct_from_pme_TPM\tTPM_ci_lower_bound\tTPM_ci_upper_bound\t"
          "TPM_coefficient_of_quartile_variation\tFPKM_ci_lower_bound\tFPKM_ci_upper_bound\t"
          "FPKM_coefficient_of_quartile_variation")
N_COLS = 19
N_ROWS = 207507
# sha256 of "".join(transcript_id + "\t" + gene_id + "\n" for every data row),
# identical in every probed file (GENCODE V29 + ENCODE tRNA/spike-in rows).
ID_ORDER_SHA256 = "0ba021a9bf009ddabc633f5007e117123d6b6f2baeab069a4689cd46d046d77c"
FIELD = "expected_count"
TOKEN_RE = re.compile(r"(0|[1-9][0-9]*)\.[0-9]{2}\Z")


class RsemError(ValueError):
    pass


def parse_text(text: str, n_rows: int = N_ROWS, id_sha: str = ID_ORDER_SHA256):
    """Return (values, id_order_text). Raises RsemError on any deviation."""
    if not text.endswith("\n"):
        raise RsemError("file does not end with a newline")
    lines = text[:-1].split("\n")
    if lines[0] != HEADER:
        raise RsemError(f"unexpected header: {lines[0][:120]!r}")
    col = lines[0].split("\t").index(FIELD)
    rows = lines[1:]
    if len(rows) != n_rows:
        raise RsemError(f"expected {n_rows} data rows, got {len(rows)}")
    ids = []
    vals = []
    for ln, line in enumerate(rows, start=2):
        f = line.split("\t")
        if len(f) != N_COLS:
            raise RsemError(f"line {ln}: {len(f)} fields")
        tok = f[col]
        if not TOKEN_RE.match(tok):
            raise RsemError(f"line {ln}: expected_count token {tok!r} is not a non-negative 2-decimal number")
        ids.append(f[0] + "\t" + f[1] + "\n")
        vals.append(float(tok))
    id_text = "".join(ids)
    got = hashlib.sha256(id_text.encode("utf-8")).hexdigest()
    if id_sha and got != id_sha:
        raise RsemError(f"transcript/gene id order sha256 {got} != pinned {id_sha}")
    if not any(vals):
        raise RsemError("all expected_count values are zero")
    return vals, id_text


def md5_file(path: str) -> str:
    h = hashlib.md5()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def check_file(path: str, size: int, md5: str):
    st = os.stat(path).st_size
    if st != size:
        raise RsemError(f"{path}: size {st} != pinned {size}")
    got = md5_file(path)
    if got != md5:
        raise RsemError(f"{path}: md5 {got} != pinned {md5}")
    with open(path, "r", encoding="ascii", newline="") as fh:
        text = fh.read()
    return parse_text(text)


def selftest() -> None:
    hdr = HEADER + "\n"
    rest = "\t".join(["0"] * (N_COLS - 5))
    good = hdr + "".join(f"T{i}\tG{i}\t100\t50.00\t{v}\t{rest}\n" for i, v in enumerate(["0.00", "12.34", "1874851.00"]))
    vals, idt = parse_text(good, n_rows=3, id_sha="")
    assert vals == [0.0, 12.34, 1874851.0], vals
    assert struct.pack("<3d", *vals) == struct.pack("<d", 0.0) + struct.pack("<d", 12.34) + struct.pack("<d", 1874851.0)
    sha = hashlib.sha256(idt.encode()).hexdigest()
    parse_text(good, n_rows=3, id_sha=sha)
    for bad_tok in ["-1.00", "1.5", "1.234", "NA", "", "01.00", "1e3"]:
        bad = good.replace("\t12.34\t", f"\t{bad_tok}\t")
        try:
            parse_text(bad, n_rows=3, id_sha="")
        except RsemError:
            continue
        raise AssertionError(f"accepted bad token {bad_tok!r}")
    for bad in [good[:-1], good.replace("expected_count", "expected"), good + "x\n"]:
        try:
            parse_text(bad, n_rows=3, id_sha="")
        except RsemError:
            continue
        raise AssertionError("accepted malformed file")
    try:
        parse_text(good, n_rows=3, id_sha="0" * 64)
        raise AssertionError("accepted wrong id order")
    except RsemError:
        pass
    print("rsem_tsv selftest ok")


def main() -> int:
    if len(sys.argv) >= 2 and sys.argv[1] == "selftest":
        selftest()
        return 0
    if len(sys.argv) == 5 and sys.argv[1] == "check":
        try:
            vals, _ = check_file(sys.argv[2], int(sys.argv[3]), sys.argv[4])
        except (RsemError, UnicodeDecodeError) as e:
            print(f"INVALID: {e}", file=sys.stderr)
            return 1
        nz = sum(1 for v in vals if v == 0.0)
        print(f"valid rows={len(vals)} zeros={nz} max={max(vals)}")
        return 0
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
