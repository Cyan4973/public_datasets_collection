#!/usr/bin/env python3
"""Semantic check of one downloaded aia.lev1 spikes.fits file (used by download.sh).

usage: check_payload.py FILE NSPIKES
Decodes the RICE_1 tile-compressed NSPIKES x 3 int32 image (header regime,
DATASUM, HDU CHECKSUM, full Rice decode of all 3 rows) and applies the shared
record policy to row 0 (length == pinned NSPIKES, no BLANK, addresses inside
the 4096x4096 lattice, <= 3 ascending despike runs). HTML error pages (JSOC
answers HTTP 200 with its home page for a bad path) fail the FITS signature.
Prints "sha256 size_bytes ascending_runs" on success; exits non-zero otherwise.
"""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import aia_spikes  # noqa: E402


def main() -> None:
    path, nspikes = sys.argv[1], int(sys.argv[2])
    blob = Path(path).read_bytes()
    try:
        rows, n, _ = aia_spikes.decode_spikes(blob)
    except aia_spikes.FitsError as exc:
        raise SystemExit(f"{path}: {exc}")
    why = aia_spikes.policy_reason(rows[0], nspikes)
    if why:
        raise SystemExit(f"{path}: policy {why} (decoded {n}, pinned NSPIKES {nspikes})")
    print(hashlib.sha256(blob).hexdigest(), len(blob), aia_spikes.ascending_runs(rows[0]))


if __name__ == "__main__":
    main()
