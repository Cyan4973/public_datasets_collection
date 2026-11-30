#!/usr/bin/env bash
# Maintainer tool (not part of download/build): re-derive members.tsv and
# expected_trials.tsv from the live archive. Reads the ZIP64 central directory,
# lists the candidate No_Arm members of six studies (scripts/b3dzip.py
# STUDIES), fetches a small prefix of each member (local header + the DEFLATE
# start, 0.7-2.8 MB) to inflate only its B3D header, applies the trial policy
# and pins the exact byte range of every member holding a kept trial.
# Total probe traffic was about 88 MB for 110 candidate members (2026-11-30).
# Usage: bash discover.sh [OUT_DIR]
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT="${1:-/tmp/autocollect/simtk_addbiomechanics_inverse_dynamics_joint_torque_f64/discover}"
URL="http://archive.simtk.org/addbiomechanics/addbiomechanics.zip"
mkdir -p "$OUT/prefix"
size="$(curl -sSIL "$URL" | tr -d '\r' | awk 'tolower($1)=="content-length:"{v=$2} END{print v}')"
echo "archive_bytes=$size"
curl -sS --fail -r "$((size-65536))-$((size-1))" -o "$OUT/tail.bin" "$URL"
read -r cdoff cdsize < <(python3 -I "$HERE/scripts/b3dzip.py" eocd "$OUT/tail.bin" "$size")
echo "cd_offset=$cdoff cd_size=$cdsize"
curl -sS --fail -r "$cdoff-$((cdoff+cdsize-1))" -o "$OUT/cd.bin" "$URL"
python3 -I "$HERE/scripts/b3dzip.py" cd "$OUT/cd.bin" > "$OUT/candidates.tsv"
echo "candidates=$(($(wc -l < "$OUT/candidates.tsv")-1))"
while IFS=$'\t' read -r -u 3 name method crc cs us off; do
  [ "$name" = "member" ] && continue
  f="$OUT/prefix/${name//\//__}"
  n=700000
  while :; do
    want=$(( n < cs + 400 ? n : cs + 400 ))
    if [ ! -s "$f" ] || [ "$(stat -c %s "$f")" -lt "$want" ]; then
      curl -sS --fail -r "$off-$((off+want-1))" -o "$f" "$URL"
    fi
    python3 -I - "$f" <<'PY' && break
import struct, sys, zlib
b = open(sys.argv[1], "rb").read()
nl, el = struct.unpack_from("<HH", b, 26)
h = zlib.decompressobj(-15).decompress(b[30 + nl + el:])
sys.exit(0 if len(h) >= 8 and len(h) >= 8 + struct.unpack_from("<q", h, 0)[0] else 1)
PY
    n=$((n * 2))
  done
done 3< "$OUT/candidates.tsv"
python3 -I "$HERE/scripts/b3dzip.py" scan "$OUT/candidates.tsv" "$OUT/prefix" > "$OUT/members.tsv"
echo "wrote $OUT/members.tsv ($(($(wc -l < "$OUT/members.tsv")-1)) members), $OUT/expected_trials.tsv ($(($(wc -l < "$OUT/expected_trials.tsv")-1)) trials)"
