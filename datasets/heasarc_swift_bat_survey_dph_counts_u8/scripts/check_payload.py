#!/usr/bin/env python3
"""Semantic validation of downloaded payloads (called by download.sh).

  check_payload.py evidence <license.html>
  check_payload.py all <dph_dir> <sources.tsv> <download_plan.tsv>

'all' checks every pinned file: exact size, gzip CRC (full decompress), FITS
structure, BAT_DPH located by EXTNAME, header regime (bat_fits.regime_problems),
NAXIS2 / data offset / CHECKSUM / DATASUM strings equal to the pins, the
BAT_DPH DATASUM recomputed over the data unit, and every DPH_COUNTS value in
0..255 (TNULL -32768 tolerated: such rows are dropped by build).  Invalid
files are deleted and the run fails.  Writes download_plan.tsv with the
SHA-256 of every validated file (enforced by build.py and verify.sh).
"""
from __future__ import annotations

import csv
import gzip
import hashlib
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bat_fits as bf  # noqa: E402

LICENSE_SENTENCE = re.compile(
    r"data\s+that\s+is\s+provided\s+from\s+a\s+NASA-led\s+mission.{0,200}?licensed\s+as\s+Creative\s+Commons\s+Zero",
    re.S | re.I)


def evidence(path: Path) -> None:
    text = re.sub(r"<[^>]+>", " ", path.read_text(encoding="utf-8", errors="replace"))
    text = re.sub(r"\s+", " ", text)
    if not LICENSE_SENTENCE.search(text):
        raise SystemExit(f"FATAL license evidence {path}: CC0 sentence for NASA-led mission data not found")
    print(f"license_evidence_ok {path.name}")


def check_file(path: Path, src: dict) -> str:
    gzb = path.read_bytes()
    if len(gzb) != int(src["size_bytes"]):
        raise bf.FitsError(f"size {len(gzb)} != pinned {src['size_bytes']}")
    raw = gzip.decompress(gzb)
    prim, dph, dpos = bf.find_hdu(raw, "BAT_DPH")
    bad = bf.regime_problems(prim, dph, src["obsid"])
    if bad:
        raise bf.FitsError("regime: " + "; ".join(bad))
    for key, col in (("NAXIS2", "naxis2"), ("CHECKSUM", "dph_checksum"), ("DATASUM", "dph_datasum"),
                     ("DATE-OBS", "date_obs")):
        if dph.get(key, "").strip() != src[col].strip():
            raise bf.FitsError(f"{key}={dph.get(key)!r} differs from pin {src[col]!r}")
    if dpos != int(src["dph_data_offset"]):
        raise bf.FitsError(f"BAT_DPH data offset {dpos} != pin {src['dph_data_offset']}")
    bf.check_datasum(raw, dph, dpos)
    n2 = int(dph["NAXIS2"])
    if dpos + n2 * bf.NAXIS1 > len(raw):
        raise bf.FitsError("BAT_DPH table truncated")
    nulls = 0
    for r in range(n2):
        d = bf.decode_row(raw[dpos + r * bf.NAXIS1:dpos + (r + 1) * bf.NAXIS1])
        nulls += d["has_null"]
    return hashlib.sha256(gzb).hexdigest() + (f" null_rows={nulls}" if nulls else "")


def check_all(dph_dir: Path, sources: Path, plan: Path) -> None:
    with sources.open(encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh, delimiter="\t"))
    out, failed = [], []
    for k, src in enumerate(rows, 1):
        path = dph_dir / src["file_name"]
        try:
            res = check_file(path, src)
        except (bf.FitsError, OSError, EOFError, gzip.BadGzipFile, ValueError) as exc:
            print(f"INVALID {src['file_name']}: {exc}; deleting", flush=True)
            path.unlink(missing_ok=True)
            failed.append(src["file_name"])
            continue
        sha, _, note = res.partition(" ")
        out.append({"file_name": src["file_name"], "size_bytes": src["size_bytes"], "sha256": sha})
        print(f"ok {k}/{len(rows)} {src['file_name']} rows={src['naxis2']} {note}".rstrip(), flush=True)
    if failed:
        raise SystemExit(f"FATAL {len(failed)} invalid payloads (deleted; re-run download.sh): {failed[:5]}")
    with plan.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, ["file_name", "size_bytes", "sha256"], delimiter="\t", lineterminator="\n")
        w.writeheader()
        w.writerows(out)
    print(f"payload_ok files={len(out)} plan={plan}")


def main() -> None:
    if len(sys.argv) == 3 and sys.argv[1] == "evidence":
        evidence(Path(sys.argv[2]))
    elif len(sys.argv) == 5 and sys.argv[1] == "all":
        check_all(Path(sys.argv[2]), Path(sys.argv[3]), Path(sys.argv[4]))
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main()
