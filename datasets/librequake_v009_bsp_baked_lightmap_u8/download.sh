#!/usr/bin/env bash
# Fetch the pinned LibreQuake v0.09-beta "full" release archive (one file).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="librequake_v009_bsp_baked_lightmap_u8"
URL="https://github.com/lavenderdotpet/LibreQuake/releases/download/v0.09-beta/full.zip"
EXPECTED_BYTES=115678161
EXPECTED_SHA256="623e463b35811216244f9ba15e0c45abc1765288650b5e3d36a899b35e4bcf3d"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
OUT="$DOWNLOAD_DIR/full.zip"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID url=$URL"

sha_ok() { printf '%s  %s\n' "$EXPECTED_SHA256" "$1" | sha256sum --check --status; }

if [ -f "$OUT" ] && [ "$(stat -c %s "$OUT")" = "$EXPECTED_BYTES" ] && sha_ok "$OUT"; then
  echo "cache_hit path=$OUT"
else
  rm -f "$OUT"
  if [ -f "$OUT.part" ] && [ "$(stat -c %s "$OUT.part")" -gt "$EXPECTED_BYTES" ]; then
    echo "discarding oversized partial file"
    rm -f "$OUT.part"
  fi
  # Liveness: one-byte range GET (follows the GitHub -> objects CDN redirect)
  curl -fsSL --max-time 60 -r 0-0 -o /dev/null "$URL"
  if [ ! -f "$OUT.part" ] || [ "$(stat -c %s "$OUT.part")" -lt "$EXPECTED_BYTES" ]; then
    curl -fL -C - --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 \
      -o "$OUT.part" "$URL"
  fi
  got="$(stat -c %s "$OUT.part")"
  if [ "$got" != "$EXPECTED_BYTES" ]; then
    echo "FATAL: size mismatch expected=$EXPECTED_BYTES got=$got" >&2
    exit 1
  fi
  if ! sha_ok "$OUT.part"; then
    echo "FATAL: sha256 mismatch; removing partial file" >&2
    rm -f "$OUT.part"
    exit 1
  fi
  mv "$OUT.part" "$OUT"
fi

# Semantic validation: the archive must be the LibreQuake full release with the
# BSD-3 project license, the license-scope note, both PACK files, and the loose
# deathmatch maps; the PACK headers and loose BSP headers must parse.
python3 -I - "$OUT" <<'PY'
import struct, sys, zipfile
zf = zipfile.ZipFile(sys.argv[1])
names = set(zf.namelist())
need = ["full/id1/docs/COPYING", "full/id1/docs/README-IMPORTANT-LICENCE-INFO",
        "full/id1/pak0.pak", "full/id1/pak1.pak"]
for n in need:
    if n not in names:
        raise SystemExit(f"FATAL: archive lacks {n}")
copying = zf.read("full/id1/docs/COPYING").decode("utf-8")
if "Contributors to the LibreQuake project" not in copying or "Redistribution and use in source and binary forms" not in copying:
    raise SystemExit("FATAL: docs/COPYING is not the LibreQuake BSD-3 text")
info = zf.read("full/id1/docs/README-IMPORTANT-LICENCE-INFO").decode("utf-8")
for frag in ("bsd3 is permissive and is what all the models textures and sounds are under",
             "gpl2 is more restrictive and just applies to the quakec, progs.dat and pop.lmp"):
    if frag not in info:
        raise SystemExit(f"FATAL: license-scope note changed: missing {frag!r}")
for pak in ("full/id1/pak0.pak", "full/id1/pak1.pak"):
    with zf.open(pak) as fh:
        head = fh.read(12)
    if head[:4] != b"PACK":
        raise SystemExit(f"FATAL: {pak} is not a PACK file")
    dirofs, dirlen = struct.unpack("<ii", head[4:12])
    size = zf.getinfo(pak).file_size
    if dirofs < 12 or dirlen <= 0 or dirlen % 64 or dirofs + dirlen > size:
        raise SystemExit(f"FATAL: {pak} directory out of range")
loose = sorted(n for n in names if n.startswith("full/id1/maps/") and n.endswith(".bsp"))
if len(loose) < 10:
    raise SystemExit(f"FATAL: only {len(loose)} loose maps")
for n in loose:
    with zf.open(n) as fh:
        h = fh.read(4)
    if h not in (b"\x1d\x00\x00\x00", b"BSP2", b"2PSB"):
        raise SystemExit(f"FATAL: {n} is not a Quake BSP")
print(f"archive_validation=ok loose_bsp={len(loose)} license=BSD-3-Clause")
PY

echo "[$(date -Is)] download done bytes=$EXPECTED_BYTES sha256=$EXPECTED_SHA256"
