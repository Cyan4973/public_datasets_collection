#!/usr/bin/env bash
# Metadata-only probe documenting how the pins were resolved (2026-11-30):
# HEAD for size, a range read of the zip tail (central directory + EOCD),
# its SHA-256, and the member inventory. Not part of the build path.
set -euo pipefail
URL="http://festvox.org/cmu_arctic/cmu_arctic/orig/cmu_us_bdl_arctic-WAVEGG.zip"
TMP="${TMPDIR:-/tmp}/cmu_arctic_bdl_egg_discover"
mkdir -p "$TMP"
curl -fsSI --max-time 60 "$URL" | grep -i -E '^(content-length|last-modified|etag|accept-ranges)'
curl -fsS --max-time 120 -r 379439117-379550477 -o "$TMP/cd_tail.bin" "$URL"
sha256sum "$TMP/cd_tail.bin"   # expect 7c657cb67be2568e1dbc1d86d377cd0b85588ab6f2f20a0c74f47b011842eb5d
python3 -I - "$TMP/cd_tail.bin" <<'PY'
import struct, sys
t = open(sys.argv[1], "rb").read()
n = struct.unpack_from("<H", t, len(t) - 12)[0]
p, wavs, usize = 0, 0, 0
for _ in range(n):
    fnl, exl, cml = struct.unpack_from("<HHH", t, p + 28)
    name = t[p + 46:p + 46 + fnl].decode()
    if name.endswith(".wav"):
        wavs += 1
        usize += struct.unpack_from("<I", t, p + 24)[0]
    p += 46 + fnl + exl + cml
print(f"entries={n} wav_members={wavs} wav_uncompressed_bytes={usize} egg_bytes~={(usize - 44 * wavs) // 2}")
PY
