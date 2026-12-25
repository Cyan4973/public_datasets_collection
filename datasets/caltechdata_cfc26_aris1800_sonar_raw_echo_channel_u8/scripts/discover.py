#!/usr/bin/env python3
"""Document how the CFC26 resources were resolved and (re)write windows.tsv.

Run once by the author on 2026-12-25; not called by download/build/verify.

Resolution record (all anonymous HTTPS):
- https://data.caltech.edu/api/records/c4y7r-zrc03 : CFC26 record, version
  index 1 (is_latest), published 2026-10-23, metadata.rights = cc-by-4.0,
  26 files. Sizes: frames_unwarped_3_channel_dungeness.tar 182,169,600;
  _chemainus.tar 3,650,529,280; _elwha.tar 25,534,484,480;
  metadata.tar.gz 1,157,457 (md5 e88c0b6b13e80d4603e86d2675b38b5c).
- https://data.caltech.edu/records/c4y7r-zrc03/files/<file>?download=1 answers
  302 -> https://caltech1.osn.mghpcc.org/cfc26/frames/unwarped/3_channel/<site>.tar
  (the record description also advertises the bucket). The OSN (Ceph RGW)
  listing gives ETags: dungeness "2e80b83d6f0ed89e8fba518823f6d1c6"
  (single part = MD5), chemainus "d2c20d11b03d348708e713690e1792f1-697",
  elwha "30e11e49573196acecc58286c7879f17-4871"; Range and If-Match work
  (wrong ETag -> 412).
- metadata.tar.gz: camera_type is ARIS1800_96 for every clip of dungeness (6),
  chemainus (12) and elwha (208 hour files); eel, klamath, mad, nushagak are
  ARIS1800_1200_48, kenai-channel ARIS_Telephoto_48, kenai-leftbank and
  nanaimo mix camera types. Only the three all-ARIS1800_96 sites are used.
- Tars are GNU format (magic 'ustar  '), one directory entry per clip, every
  frame preceded by a ././@LongLink entry; frames are 96 x H 8-bit RGB PNGs
  (H = 1160..1260 range samples) of 224-238 KB.
- Channel layout: CFC22 convert.py (github.com/visipedia/caltech-fish-counting
  CFC/convert.py) builds R = raw frame, G = (blur5x5 - clip mean)/max|.|
  rescaled around 127, B = |G[t+1] - G[t]|. Probed on 11 consecutive dungeness
  pairs: B[t] equals |G[t+1] - G[t]| within 1 on 100.0 % of pixels
  (corr 0.998); a plain |R[t] - R[t-1]| test fails (corr 0.08), as expected
  since B is built from blurred, normalised frames.
- Mid-archive range reads (elwha @12,000,000,000 and chemainus
  @1,800,000,000) resync on the first LongLink header and walk complete PNG
  members, which is what the window plan relies on.

Usage: discover.py   (rewrites windows.tsv next to this file, sha256 column
kept from the existing file when the row is unchanged, '-' = not pinned yet)
"""
from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import cfc_common as cc  # noqa: E402


def main() -> int:
    path = HERE / "windows.tsv"
    old = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines()[1:]:
            f = line.split("\t")
            old[f[4]] = f[5]
    lines = ["site\tk\toffset\tlength\tfile\tsha256"]
    for site in cc.SITES:
        if cc.TARS[site]["mode"] != "windows":
            continue
        for k, off in enumerate(cc.window_offsets(site)):
            name = cc.window_name(site, k, off)
            lines.append(f"{site}\t{k}\t{off}\t{cc.WINDOW_BYTES}\t{name}\t{old.get(name, '-')}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"wrote {len(lines) - 1} windows to {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
