#!/usr/bin/env python3
"""Copy the SHA-256 recorded by download.sh ($DATA_DIR/downloads/<id>/SHA256SUMS)
into sources.tsv so later download.sh runs enforce them.

The LCRO_0001 volume publishes no per-file checksums, so the pins are taken
from the first validated download (each file already checked for exact size and
label layout). Refuses to overwrite an existing, different pin.

  python3 scripts/freeze_checksums.py <download_dir> <sources.tsv>
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lcross  # noqa: E402


def main() -> int:
    download_dir, sources = Path(sys.argv[1]), Path(sys.argv[2])
    sums = {}
    for line in (download_dir / "SHA256SUMS").read_text(encoding="ascii").splitlines():
        digest, name = line.split("  ", 1)
        sums[Path(name).name] = digest
    rows = lcross.read_sources(sources)
    for r in rows:
        for col, ext in (("img_sha256", ".IMG"), ("lbl_sha256", ".LBL")):
            new = sums[r["product_id"] + ext]
            if r[col] and r[col] != new:
                raise SystemExit(f"{r['product_id']}{ext}: existing pin {r[col]} != recorded {new}")
            r[col] = new
    lcross.write_sources(sources, rows)
    print(f"froze SHA-256 for {len(rows)} products")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
