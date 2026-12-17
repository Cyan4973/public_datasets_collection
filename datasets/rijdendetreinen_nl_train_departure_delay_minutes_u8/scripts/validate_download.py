"""Semantic validation of the downloaded Rijden de Treinen monthly files.

Usage: python3 -I validate_download.py <downloads_dir> <pinned_files.tsv>

For every pinned services-YYYY-MM.csv.gz: exact size, full gzip decode,
exact 20-column header, every row has 20 fields, >= 99% of Service:Date
values fall in the file's month (services crossing midnight keep their
schedule date, so a handful of neighbouring dates are tolerated), every
non-empty Stop:Departure delay is an integer, and the file has at least
1,000,000 rows. Writes downloads/<id>/download_inventory.tsv with sha256
and row counts. When the pin carries a sha256 ('-' = not yet pinned) it must match.
"""
import csv
import gzip
import hashlib
import io
import re
import sys
from pathlib import Path

HEADER = [
    "Service:RDT-ID", "Service:Date", "Service:Type", "Service:Company",
    "Service:Train number", "Service:Completely cancelled",
    "Service:Partly cancelled", "Service:Maximum delay", "Stop:RDT-ID",
    "Stop:Station code", "Stop:Station name", "Stop:Arrival time",
    "Stop:Arrival delay", "Stop:Arrival cancelled", "Stop:Departure time",
    "Stop:Departure delay", "Stop:Departure cancelled",
    "Stop:Platform change", "Stop:Planned platform", "Stop:Actual platform",
]
INT_RE = re.compile(r"^-?\d+$")
MIN_ROWS = 1_000_000


def main() -> None:
    dl = Path(sys.argv[1])
    pinned = [l.split("\t") for l in Path(sys.argv[2]).read_text().splitlines()[1:] if l.strip()]
    inv = ["file_name\tsize_bytes\tsha256\trows\trows_in_month"]
    for fields in pinned:
        name, size = fields[0], int(fields[1])
        pin_sha = fields[4].strip() if len(fields) > 4 else ""
        if pin_sha == "-":
            pin_sha = ""
        month = re.fullmatch(r"services-(\d{4}-\d{2})\.csv\.gz", name).group(1)
        p = dl / "services" / name
        data = p.read_bytes()
        if len(data) != size:
            sys.exit(f"{name}: size {len(data)} != pinned {size}")
        sha = hashlib.sha256(data).hexdigest()
        if pin_sha and pin_sha != sha:
            sys.exit(f"{name}: sha256 {sha} != pinned {pin_sha} (re-issued file?)")
        if data[:2] != b"\x1f\x8b":
            sys.exit(f"{name}: not a gzip file")
        rows = in_month = 0
        with gzip.open(io.BytesIO(data), "rt", encoding="utf-8", newline="") as fh:
            reader = csv.reader(fh)
            header = next(reader)
            if header != HEADER:
                sys.exit(f"{name}: unexpected header {header}")
            for row in reader:
                if len(row) != 20:
                    sys.exit(f"{name}: row {rows + 2} has {len(row)} fields")
                rows += 1
                if row[1].startswith(month):
                    in_month += 1
                d = row[15]
                if d and not INT_RE.match(d):
                    sys.exit(f"{name}: row {rows + 1} non-integer departure delay {d!r}")
        if rows < MIN_ROWS:
            sys.exit(f"{name}: only {rows} rows (< {MIN_ROWS})")
        if in_month < 0.99 * rows:
            sys.exit(f"{name}: only {in_month}/{rows} rows dated in {month}")
        inv.append(f"{name}\t{size}\t{sha}\t{rows}\t{in_month}")
        print(f"{name}: ok rows={rows} in_month={in_month} sha256={sha}", flush=True)
    (dl / "download_inventory.tsv").write_text("\n".join(inv) + "\n")
    print(f"semantic_validation=ok files={len(pinned)}")


if __name__ == "__main__":
    main()
