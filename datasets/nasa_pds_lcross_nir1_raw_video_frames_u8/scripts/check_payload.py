#!/usr/bin/env python3
"""Semantic payload checks for download.sh.

  check_payload.py meta <download_dir> <sources.tsv>
      pinned index/label/catalog size+SHA-256, catalog text, and the 950-product
      selection re-derived from the local index must equal sources.tsv.
  check_payload.py products <download_dir> <sources.tsv>
      every .IMG is exactly 349,920 bytes, every detached .LBL declares the pinned
      layout and matches its index row, pinned SHA-256 (when present in
      sources.tsv) match; more than 5% byte-identical frames is fatal (a
      broken/placeholder payload); writes SHA256SUMS.
"""
from __future__ import annotations

import hashlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lcross  # noqa: E402

STRIP = ("img_sha256", "lbl_sha256")


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def meta(download_dir: Path, sources: Path) -> None:
    idx = download_dir / "index"
    for pin in (lcross.INDEX_TAB, lcross.INDEX_LBL, lcross.DS_CAT):
        p = idx / pin["name"]
        data = p.read_bytes()
        if len(data) != pin["size"] or hashlib.sha256(data).hexdigest() != pin["sha256"]:
            raise SystemExit(f"{p} does not match pinned size/SHA-256")
    cat = (idx / lcross.DS_CAT["name"]).read_text(encoding="latin-1")
    for needle in ("LCROSS-E/L-NIR1-2-RAW-V1.0", "720 x 486", "8-bit integer greyscale",
                   "Test images include ramps"):
        if needle not in cat:
            raise SystemExit(f"dataset catalog lacks expected text {needle!r}")
    derived = lcross.select(lcross.parse_index(idx / lcross.INDEX_TAB["name"], idx / lcross.INDEX_LBL["name"]))
    pinned = lcross.read_sources(sources)
    strip = lambda rows: [{k: v for k, v in r.items() if k not in STRIP} for r in rows]  # noqa: E731
    if strip(derived) != strip(pinned):
        raise SystemExit("selection re-derived from the local index differs from sources.tsv")
    print(f"meta_ok index_rows={lcross.INDEX_ROWS} selected={len(pinned)}")


def products(download_dir: Path, sources: Path) -> None:
    rows = lcross.read_sources(sources)
    frames = download_dir / "frames"
    sums = []
    digests: dict[str, str] = {}
    dup = 0
    for s in rows:
        stem = s["product_id"]
        img, lbl = frames / f"{stem}.IMG", frames / f"{stem}.LBL"
        data = img.read_bytes()
        if len(data) != lcross.FRAME_BYTES:
            raise SystemExit(f"{img.name}: {len(data)} bytes, expected {lcross.FRAME_BYTES}")
        lab = lcross.parse_frame_label(lbl.read_text(encoding="ascii"))
        lcross.check_frame_label(lab, s)
        d_img, d_lbl = hashlib.sha256(data).hexdigest(), sha(lbl)
        if s["img_sha256"] and s["img_sha256"] != d_img:
            raise SystemExit(f"{img.name}: SHA-256 {d_img} differs from pin {s['img_sha256']}")
        if s["lbl_sha256"] and s["lbl_sha256"] != d_lbl:
            raise SystemExit(f"{lbl.name}: SHA-256 {d_lbl} differs from pin {s['lbl_sha256']}")
        if d_img in digests:
            dup += 1
        digests.setdefault(d_img, stem)
        sums.append(f"{d_img}  frames/{img.name}")
        sums.append(f"{d_lbl}  frames/{lbl.name}")
    if dup > len(rows) // 20:
        raise SystemExit(f"{dup} byte-identical frames among {len(rows)}: payload looks invalid")
    (download_dir / "SHA256SUMS").write_text("\n".join(sums) + "\n", encoding="ascii")
    pinned = sum(1 for s in rows if s["img_sha256"])
    print(f"products_ok frames={len(rows)} duplicate_frames={dup} sha256_pinned={pinned}")


def main() -> int:
    mode, download_dir, sources = sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3])
    {"meta": meta, "products": products}[mode](download_dir, sources)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
