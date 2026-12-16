#!/usr/bin/env python3
"""download.sh helpers: semantic validation of fetched payloads.

  check_payload.py rawtag <path> <filename> <nevents> <data_offset> <first_hex> <last_hex>  -> prints sha256
  check_payload.py evidence <path>                                                         -> MAST data-use check
"""
from __future__ import annotations

import array
import hashlib
import html
import re
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cos_rawtag as C  # noqa: E402


def check_rawtag(path: Path, filename: str, nevents: int, data_offset: int, first_hex: str, last_hex: str) -> None:
    data = path.read_bytes()
    info = C.walk(data, filename)
    if info["nrows"] != nevents:
        raise C.RawtagError(f"{filename}: NAXIS2={info['nrows']}, pinned {nevents}")
    if info["data_off"] != data_offset:
        raise C.RawtagError(f"{filename}: EVENTS data offset {info['data_off']}, pinned {data_offset}")
    le = C.time_column_le(data, info["data_off"], info["rowlen"], info["time_off"], info["nrows"])
    vals = array.array("f")
    vals.frombytes(le)
    if sys.byteorder != "little":
        vals.byteswap()
    if struct.pack(">f", vals[0]).hex() != first_hex or struct.pack(">f", vals[-1]).hex() != last_hex:
        raise C.RawtagError(f"{filename}: first/last TIME differ from pinned {first_hex}/{last_hex}")
    C.lattice_stats(vals, float(info["ev"]["EXPTIME"]))
    print(hashlib.sha256(data).hexdigest())


def check_evidence(path: Path) -> None:
    text = path.read_text(encoding="utf-8", errors="replace")
    text = re.sub(r"<script.*?</script>|<style.*?</style>", " ", text, flags=re.S | re.I)
    text = html.unescape(re.sub(r"<[^>]+>", " ", text))
    text = re.sub(r"\s+", " ", text)
    for needle in ("Most data hosted at MAST are in the public domain", "licensed under CC0",
                   "science data become available for public use without restriction"):
        if needle not in text:
            raise SystemExit(f"MAST data-use page no longer contains: {needle!r}")
    start = text.find("are not in the public domain")
    stop = text.find("DSS Copyright Holders", start)
    if start < 0 or stop < 0:
        raise SystemExit("MAST data-use page lacks the not-public-domain collections section")
    section = text[start:stop]
    if "Digitized Sky Survey" not in section or re.search(r"\bHST\b|Hubble|\bCOS\b|Cosmic Origins", section, re.I):
        raise SystemExit("MAST not-public-domain list changed or now names HST/COS")
    print("evidence_ok public_domain_cc0_default=yes hst_cos_in_restricted_list=no")


def main() -> int:
    mode = sys.argv[1]
    if mode == "rawtag":
        check_rawtag(Path(sys.argv[2]), sys.argv[3], int(sys.argv[4]), int(sys.argv[5]), sys.argv[6], sys.argv[7])
    elif mode == "evidence":
        check_evidence(Path(sys.argv[2]))
    else:
        raise SystemExit(f"unknown mode {mode}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except C.RawtagError as exc:
        print(f"payload rejected: {exc}", file=sys.stderr)
        sys.exit(3)
