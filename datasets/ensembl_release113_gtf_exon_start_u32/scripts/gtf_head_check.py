#!/usr/bin/env python3
"""Structural check of the head of one Ensembl GTF (.gtf.gz) file.

Requires the Ensembl '#!genome-build' and '#!genome-version' header lines
('#!genome-build-accession', when present, must be GCA_...; legacy pre-INSDC
assemblies such as TETRAODON8 omit it), and that the first records
are 9-column tab-separated GTF lines with integer start <= end and strand in
{+, -, .}.  Prints the genome-version; a mismatch between it and the assembly
token of the file name is reported as a warning only (Ensembl file names and
header versions are not always spelled identically).
Usage: gtf_head_check.py FILE.gtf.gz
"""
from __future__ import annotations

import gzip
import sys
from pathlib import Path

FEATURES = {b"gene", b"transcript", b"exon", b"CDS", b"start_codon", b"stop_codon",
            b"five_prime_utr", b"three_prime_utr", b"Selenocysteine"}


def main() -> int:
    path = Path(sys.argv[1])
    headers: dict[bytes, bytes] = {}
    records = 0
    with gzip.open(path, "rb") as fh:
        for line in fh:
            if line.startswith(b"#!"):
                key, _, val = line[2:].rstrip(b"\n").partition(b" ")
                headers[key] = val
                continue
            if line.startswith(b"#"):
                continue
            cols = line.rstrip(b"\n").split(b"\t")
            if len(cols) != 9:
                raise SystemExit(f"FATAL {path.name}: record with {len(cols)} columns: {line[:200]!r}")
            if cols[2] not in FEATURES:
                raise SystemExit(f"FATAL {path.name}: unexpected feature {cols[2]!r}")
            start, end = int(cols[3]), int(cols[4])
            if not (1 <= start <= end):
                raise SystemExit(f"FATAL {path.name}: bad interval {start}..{end}")
            if cols[6] not in (b"+", b"-", b"."):
                raise SystemExit(f"FATAL {path.name}: bad strand {cols[6]!r}")
            if b'gene_id "' not in cols[8]:
                raise SystemExit(f"FATAL {path.name}: attribute column lacks gene_id")
            records += 1
            if records >= 200:
                break
    for key in (b"genome-build", b"genome-version"):
        if key not in headers:
            raise SystemExit(f"FATAL {path.name}: missing #!{key.decode()} header")
    # Legacy pre-INSDC assemblies (e.g. Tetraodon TETRAODON8, 2007) carry no
    # accession header; when the header is present it must be a GCA_ accession.
    acc = headers.get(b"genome-build-accession", b"none(legacy assembly)")
    if b"genome-build-accession" in headers and not acc.startswith(b"GCA_"):
        raise SystemExit(f"FATAL {path.name}: genome-build-accession {acc!r}")
    if records < 200:
        raise SystemExit(f"FATAL {path.name}: only {records} records")
    version = headers[b"genome-version"].decode("ascii", "replace")
    stem = path.name[: -len(".113.chr.gtf.gz")]
    assembly = stem.split(".", 1)[1] if "." in stem else ""
    note = "" if assembly == version else f" WARNING filename assembly {assembly!r} != header {version!r}"
    print(f"gtf head ok {path.name} genome-version={version} "
          f"accession={acc.decode('ascii', 'replace')}{note}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
