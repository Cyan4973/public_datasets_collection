#!/usr/bin/env python3
"""Validate one downloaded zip member range (local header + deflate stream):
exact size, local header vs pinned central-directory values, raw inflate to
the pinned uncompressed size, CRC32, HDF5 signature, and a full structural
decode (AU63 PVOL with exactly one uint16 VRADDH moment per sweep).

The pinned regime (sweep signature, VRADDH coding) is reported but not
enforced here: a regime mismatch is a selection decision made by build.sh,
not an invalid payload."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from odim_h5 import H5Error  # noqa: E402
from pins import read_volumes  # noqa: E402
from vraddh import RegimeMismatch, extract_volume  # noqa: E402
from zipentry import ZipEntryError, inflate_entry  # noqa: E402


def main() -> None:
    volumes, member, path = Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3])
    rows = [r for r in read_volumes(volumes) if r["member"] == member]
    if len(rows) != 1:
        raise SystemExit(f"{member}: not pinned in volumes.tsv")
    r = rows[0]
    blob = path.read_bytes()
    try:
        raw = inflate_entry(blob, r["member"], r["data_rel"], r["compressed_size"],
                            r["uncompressed_size"], r["crc32"])
    except ZipEntryError as exc:
        raise SystemExit(f"{path.name}: {exc}")
    if raw[:8] != b"\x89HDF\r\n\x1a\n":
        raise SystemExit(f"{path.name}: inflated member lacks the HDF5 signature")
    try:
        payload, meta = extract_volume(raw, check_regime=False)
    except (H5Error, ValueError, KeyError) as exc:
        raise SystemExit(f"{path.name}: {exc}")
    try:
        extract_volume(raw)
        regime = "pinned-regime"
    except RegimeMismatch as exc:
        regime = f"regime-mismatch ({str(exc)[:80]})"
    print(f"ok {member} entry_bytes={len(blob)} h5_bytes={len(raw)} sweeps={len(meta['signature'])} "
          f"vraddh_values={len(payload) // 2} sw={meta['sw_version']} {regime}")


if __name__ == "__main__":
    main()
