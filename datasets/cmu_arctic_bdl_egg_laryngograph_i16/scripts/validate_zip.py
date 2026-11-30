#!/usr/bin/env python3
"""Semantic validation of the downloaded CMU ARCTIC BDL WAVEGG zip.

Checks the pinned size, the pinned SHA-256 of the central directory + EOCD
(bytes 379,439,117..end, range-probed at authoring time), the exact member
inventory (1131 orig/arctic_[ab]NNNN.wav with arctic_a0507 absent upstream,
plus README, COPYING, etc/txt.done.data), the CRC-32 of every member, the
COPYING licence text, and the RIFF/fmt header of every WAV. Writes
download_inventory.json next to the zip.
"""
from __future__ import annotations

import hashlib
import json
import re
import struct
import sys
import zipfile
from pathlib import Path

ZIP_SIZE = 379_550_478
CD_OFFSET = 379_439_117
CD_TAIL_SHA256 = "7c657cb67be2568e1dbc1d86d377cd0b85588ab6f2f20a0c74f47b011842eb5d"
WAV_RE = re.compile(r"cmu_us_bdl_arctic/orig/arctic_([ab])(\d{4})\.wav")
OTHER = {"cmu_us_bdl_arctic/", "cmu_us_bdl_arctic/orig/", "cmu_us_bdl_arctic/etc/",
         "cmu_us_bdl_arctic/etc/txt.done.data", "cmu_us_bdl_arctic/README", "cmu_us_bdl_arctic/COPYING"}


def main() -> int:
    zpath = Path(sys.argv[1])
    expected_sha = sys.argv[2] if len(sys.argv) > 2 else ""
    if zpath.stat().st_size != ZIP_SIZE:
        raise SystemExit(f"size {zpath.stat().st_size} != {ZIP_SIZE}")
    with zpath.open("rb") as fh:
        fh.seek(CD_OFFSET)
        if hashlib.sha256(fh.read()).hexdigest() != CD_TAIL_SHA256:
            raise SystemExit("central directory SHA-256 differs from the pinned value")
    h = hashlib.sha256()
    with zpath.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    zip_sha = h.hexdigest()
    if expected_sha and zip_sha != expected_sha:
        raise SystemExit(f"zip SHA-256 {zip_sha} != pinned {expected_sha}")

    with zipfile.ZipFile(zpath) as zf:
        names = [i.filename for i in zf.infolist()]
        wavs = sorted(n for n in names if WAV_RE.fullmatch(n))
        want_wavs = sorted({f"cmu_us_bdl_arctic/orig/arctic_a{i:04d}.wav" for i in range(1, 594) if i != 507}
                           | {f"cmu_us_bdl_arctic/orig/arctic_b{i:04d}.wav" for i in range(1, 540)})
        if wavs != want_wavs:
            raise SystemExit("WAV member inventory differs from the pinned set")
        if set(names) - set(wavs) != OTHER or len(names) != len(set(names)):
            raise SystemExit(f"unexpected non-WAV members: {sorted(set(names) - set(wavs))}")
        bad = zf.testzip()  # CRC-32 of every member
        if bad is not None:
            raise SystemExit(f"CRC-32 failure in {bad}")
        copying = zf.read("cmu_us_bdl_arctic/COPYING").decode("ascii")
        if "free for use for any purpose (commercial or otherwise)" not in copying or "Carnegie Mellon University" not in copying:
            raise SystemExit("COPYING licence text changed")
        frames = 0
        for n in wavs:
            with zf.open(n) as m:
                head = m.read(36)
            if head[:4] != b"RIFF" or head[8:16] != b"WAVEfmt ":
                raise SystemExit(f"{n}: not a RIFF WAVE with leading fmt chunk")
            tag, ch, rate, _br, _al, bits = struct.unpack_from("<HHIIHH", head, 20)
            if (tag, ch, rate, bits) != (1, 2, 32000, 16):
                raise SystemExit(f"{n}: unexpected format {(tag, ch, rate, bits)}")
            frames += (zf.getinfo(n).file_size - 44) // 4
    inv = {"zip": zpath.name, "bytes": ZIP_SIZE, "sha256": zip_sha, "central_directory_sha256": CD_TAIL_SHA256,
           "members": len(names), "wav_members": len(wavs), "approx_frames": frames}
    (zpath.parent / "download_inventory.json").write_text(json.dumps(inv, indent=1, sort_keys=True) + "\n")
    print(json.dumps(inv, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
