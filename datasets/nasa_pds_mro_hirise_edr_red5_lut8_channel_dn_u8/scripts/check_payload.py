#!/usr/bin/env python3
"""Semantic payload checks used by download.sh.

  check_payload.py evidence <AAREADME.TXT>
  check_payload.py edr <file.IMG> <product_id> <size_bytes> <lines> <label_sha256>
      -> prints "<sha256> <missing_fraction>" on success
"""
from __future__ import annotations

import hashlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hirise  # noqa: E402


def evidence(path: Path) -> None:
    text = path.read_text(encoding="ascii", errors="replace").lower()
    if "high resolution imaging science experiment" not in text or "experimental data record" not in text:
        raise SystemExit(f"{path}: not the HiRISE EDR/RDR volume AAREADME")
    for word in ("copyright", "all rights reserved", "proprietary", "license"):
        if word in text:
            raise SystemExit(f"{path}: AAREADME now mentions {word!r}; re-check the rights basis")


def edr(path: Path, product: str, size: int, lines: int, label_sha: str) -> None:
    raw = path.read_bytes()
    if len(raw) != size:
        raise SystemExit(f"{product}: size {len(raw)} != pinned {size}")
    if hashlib.sha256(raw[: hirise.LABEL_BYTES]).hexdigest() != label_sha:
        raise SystemExit(f"{product}: attached label SHA-256 differs from the pin (product re-issued?)")
    try:
        _, stats = hirise.decode(raw, product)
    except hirise.LabelError as exc:
        raise SystemExit(f"{product}: {exc}")
    if stats["lines"] != lines:
        raise SystemExit(f"{product}: LINES {stats['lines']} != pinned {lines}")
    print(hashlib.sha256(raw).hexdigest(), stats["missing_fraction"])


def main() -> int:
    mode = sys.argv[1]
    if mode == "evidence":
        evidence(Path(sys.argv[2]))
    elif mode == "edr":
        edr(Path(sys.argv[2]), sys.argv[3], int(sys.argv[4]), int(sys.argv[5]), sys.argv[6])
    else:
        raise SystemExit(f"unknown mode {mode}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
