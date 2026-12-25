#!/usr/bin/env python3
"""Author-time discovery: pin the selected slide zips (not run by download/build/verify).

Usage: python3 -I discover.py <pangaea_textfile> <out_selection.tsv>

For every 4th data row of the PANGAEA.855899 textfile (0-based rows 0, 4, ..., 136) this
issues a HEAD (size, ETag) and a ranged GET of the last 64 KiB of the *_Tiff.zip with curl,
parses the zip central directory, and records its SHA-256 plus the TIFF / auxiliary member
counts. The central directory carries each member's CRC-32 and sizes, so its digest pins the
archive content; download.sh re-checks it and zipfile.testzip() checks every member CRC.
"""
from __future__ import annotations

import hashlib
import subprocess
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import amor  # noqa: E402


def curl(args: list[str]) -> bytes:
    return subprocess.run(["curl", "-sS", "-fL", "--max-time", "120", "--retry", "5", *args],
                          check=True, capture_output=True).stdout


def main() -> int:
    table, out = Path(sys.argv[1]), Path(sys.argv[2])
    rows = amor.select_rows(amor.parse_table(table.read_text(encoding="utf-8")))
    lines = ["\t".join(amor.SELECTION_FIELDS)]
    for row in rows:
        headers = curl(["-I", row["url"]]).decode("latin-1").replace("\r", "").split("\n")
        size = etag = None
        for line in headers:
            key, _, value = line.partition(":")
            if key.lower() == "content-length":
                size = int(value.strip())
            elif key.lower() == "etag":
                etag = value.strip()
        start = max(0, size - 65536)
        tail = curl(["-r", f"{start}-{size - 1}", row["url"]])
        if len(tail) != size - start:
            raise SystemExit(f"{row['zip_name']}: short range read")
        _off, cd = amor.central_directory(tail, size)
        kinds = [amor.classify_member(e[0]) for e in amor.cd_entries(cd)]
        if "unknown" in kinds:
            raise SystemExit(f"{row['zip_name']}: unknown members {[e[0] for e in amor.cd_entries(cd)]}")
        entries = amor.cd_entries(cd)
        for name, _crc, _cs, usize in entries:
            if amor.classify_member(name) == "tif" and usize not in (amor.PIXELS + 248, amor.PIXELS + 250):
                # Not the AMOR/IMAQ writer's layout (e.g. a Photoshop re-save); build.sh decides by tags.
                print(f"note {row['zip_name']}: nonstandard TIFF member {name} size {usize}", file=sys.stderr)
        # Whole-file sha256 needs the full archive; it was filled in from the author-time download's
        # SHA256SUMS (2026-12-25) after the first download, so discovery leaves it empty.
        rec = dict(row, size=size, etag=etag, cd_sha256=hashlib.sha256(cd).hexdigest(), sha256="",
                   n_tif=kinds.count("tif"), n_other=kinds.count("aux"))
        lines.append("\t".join(str(rec[k]) for k in amor.SELECTION_FIELDS))
        print(lines[-1], flush=True)
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
