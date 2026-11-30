#!/usr/bin/env python3
"""download.sh helpers: semantic validation of fetched payloads.

  check_payload.py ttag <path> <filename> <crc32> <isize> <nevents>  -> prints sha256 on success
  check_payload.py evidence <path>                                     -> MAST data-use policy check
"""
from __future__ import annotations

import collections
import hashlib
import html
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fuse_ttag as F  # noqa: E402


def check_ttag(path: Path, filename: str, crc32: str, isize: int, nevents: int) -> None:
    data = path.read_bytes()
    raw = F.gunzip_checked(data, crc32, isize)
    pha, prim, _ev = F.decode(raw)
    got = prim.get("FILENAME", "")
    if got.split(".")[0].lower() != filename.split(".")[0].lower():
        raise F.TtagError(f"primary FILENAME={got!r} does not match {filename}")
    if len(pha) != nevents:
        raise F.TtagError(f"{filename}: {len(pha)} events, pinned {nevents}")
    counts = collections.Counter(pha)
    share = counts.most_common(1)[0][1] / len(pha)
    if len(counts) < F.MIN_DISTINCT or share > F.MAX_MODE_FRACTION:
        raise F.TtagError(f"{filename}: degenerate PHA (distinct={len(counts)}, mode share={share:.3f})")
    print(hashlib.sha256(data).hexdigest())


def check_evidence(path: Path) -> None:
    text = path.read_text(encoding="utf-8", errors="replace")
    text = re.sub(r"<script.*?</script>|<style.*?</style>", " ", text, flags=re.S | re.I)
    text = html.unescape(re.sub(r"<[^>]+>", " ", text))
    text = re.sub(r"\s+", " ", text)
    for needle in ("Most data hosted at MAST are in the public domain", "licensed under CC0"):
        if needle not in text:
            raise SystemExit(f"MAST data-use page no longer contains: {needle!r}")
    start = text.find("are not in the public domain")
    stop = text.find("DSS Copyright Holders", start)
    if start < 0 or stop < 0:
        raise SystemExit("MAST data-use page lacks the not-public-domain collections section")
    section = text[start:stop]
    if "Digitized Sky Survey" not in section or re.search(r"\bFUSE\b|Far Ultraviolet", section, re.I):
        raise SystemExit("MAST not-public-domain list changed or now names FUSE")
    print("evidence_ok public_domain_cc0_default=yes fuse_in_restricted_list=no")


def main() -> int:
    mode = sys.argv[1]
    if mode == "ttag":
        check_ttag(Path(sys.argv[2]), sys.argv[3], sys.argv[4], int(sys.argv[5]), int(sys.argv[6]))
    elif mode == "evidence":
        check_evidence(Path(sys.argv[2]))
    else:
        raise SystemExit(f"unknown mode {mode}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except F.TtagError as exc:
        print(f"payload rejected: {exc}", file=sys.stderr)
        sys.exit(3)
