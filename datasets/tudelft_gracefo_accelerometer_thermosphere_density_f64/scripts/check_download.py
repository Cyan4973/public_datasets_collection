#!/usr/bin/env python3
"""Semantic validation of the downloaded TU Delft GRACE-FO v02c density zips.

Checks, per pinned file in files.tsv: exact size, sha256 when pinned (and
records every computed sha256 to sha256.tsv), the single expected zip member
(CRC verified by zipfile), the CC BY 4.0 header text, the column 9/10/11
definitions and the exact Fortran format string, and that the first and last
1,000 data rows parse under the fixed format. Also checks the CC BY 4.0
license text file.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gfo_dns  # noqa: E402

LICENSE_MARKERS = ("Attribution 4.0 International", "Creative Commons Attribution 4.0 International Public License")


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--download-dir", required=True)
    ap.add_argument("--files", required=True)
    ap.add_argument("--report", required=True)
    a = ap.parse_args()
    ddir = Path(a.download_dir)
    rows = list(csv.DictReader(open(a.files, newline=""), delimiter="\t"))
    out = []
    n_zip = 0
    for r in rows:
        name = r["file_name"]
        p = ddir / name
        size = p.stat().st_size
        if size != int(r["size_bytes"]):
            raise SystemExit(f"size mismatch {name}: {size} != {r['size_bytes']}")
        digest = sha256(p)
        if r["sha256"] and digest != r["sha256"]:
            raise SystemExit(f"sha256 mismatch {name}: {digest} != {r['sha256']}")
        if name == "License_CC_BY_4.txt":
            text = p.read_text("utf-8", errors="replace")
            for mk in LICENSE_MARKERS:
                if mk not in text:
                    raise SystemExit(f"license text marker missing: {mk!r}")
            out.append((name, size, digest, "", "", ""))
            continue
        m = gfo_dns.FILE_RE.match(name)
        if not m:
            raise SystemExit(f"unexpected file name {name}")
        year, month = int(m.group(1)), int(m.group(2))
        text = gfo_dns.read_member_text(p, name)
        _header, body = gfo_dns.split_header(text, name)
        if len(body) < 1000:
            raise SystemExit(f"{name}: only {len(body)} data rows")
        probe = body[:1000] + body[-1000:]
        dens, _flags, st = gfo_dns.parse_rows(probe, name, year, month)
        if min(dens) == max(dens):
            raise SystemExit(f"{name}: constant density in probe rows")
        out.append((name, size, digest, len(body), st["time_system"], f"{st['first_time']}..{st['last_time']}"))
        n_zip += 1
        print(f"ok {name} bytes={size} rows={len(body)} sys={st['time_system']} sha256={digest}")
    with open(a.report, "w", newline="") as fh:
        w = csv.writer(fh, delimiter="\t", lineterminator="\n")
        w.writerow(["file_name", "size_bytes", "sha256", "data_rows", "time_system", "probe_time_span"])
        w.writerows(out)
    print(f"validated zips={n_zip} report={a.report}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
