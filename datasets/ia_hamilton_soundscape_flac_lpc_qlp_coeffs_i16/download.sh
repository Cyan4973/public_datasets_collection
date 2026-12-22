#!/usr/bin/env bash
# Download the 34 pinned Hamilton Naturalists' Club soundscape FLACs (Internet
# Archive derives, libFLAC 1.3.1) listed in sources.tsv, plus each item's
# metadata JSON (license evidence and checksums).
#
# Per item: /metadata/<item> must still declare CC BY 4.0 (http or https form)
# and list the slot file with the pinned size, md5 and sha1. Each FLAC is
# fetched with resumable curl (-C -, stall-based abort, no hard --max-time)
# into a .part file, then checked for size + md5 + sha1 and renamed.
# Semantic check: fLaC STREAMINFO 48 kHz / mono / 16 bit / blocksize 4096,
# pinned total_samples, VORBIS_COMMENT vendor 'reference libFLAC 1.3.1
# 20141125', and the first MiB of frames must walk (CRC-8, CRC-16, frame
# numbers) with QLP precision 12.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ia_hamilton_soundscape_flac_lpc_qlp_coeffs_i16"
DL_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
JOBS="${DOWNLOAD_JOBS:-4}"
UA="openzl-public-datasets-hamilton-flac-qlp/1.0"
mkdir -p "$DL_DIR/files" "$DL_DIR/metadata" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID jobs=$JOBS"

SOURCES="$RECIPE_DIR/sources.tsv"
[ -s "$SOURCES" ] || { echo "FATAL: missing $SOURCES" >&2; exit 1; }
export DL_DIR UA RECIPE_DIR

fetch_one() {
  local ident="$1" fname="$2" size="$3" md5="$4" sha1="$5"
  local meta="$DL_DIR/metadata/$ident.json"
  local dest="$DL_DIR/files/$ident/$fname"
  mkdir -p "$DL_DIR/files/$ident"
  curl -fsS --retry 8 --retry-delay 5 --retry-all-errors --max-time 180 -A "$UA" \
    -o "$meta.part" "https://archive.org/metadata/$ident"
  mv "$meta.part" "$meta"
  python3 -I - "$meta" "$fname" "$size" "$md5" "$sha1" <<'PY' || return 1
import json, sys
meta, fname, size, md5, sha1 = sys.argv[1:]
m = json.load(open(meta))
lic = m.get("metadata", {}).get("licenseurl")
if lic not in ("http://creativecommons.org/licenses/by/4.0/", "https://creativecommons.org/licenses/by/4.0/"):
    sys.exit(f"FATAL: {meta}: licenseurl {lic!r} is not CC BY 4.0")
f = [x for x in m.get("files", []) if x.get("name") == fname]
if not f or (f[0].get("size"), f[0].get("md5"), f[0].get("sha1")) != (size, md5, sha1):
    sys.exit(f"FATAL: {fname} changed upstream: {f[:1]}")
PY
  local check='import hashlib, sys
p, size, md5, sha1 = sys.argv[1], int(sys.argv[2]), sys.argv[3], sys.argv[4]
d = open(p, "rb").read()
sys.exit(0 if len(d) == size and hashlib.md5(d).hexdigest() == md5 and hashlib.sha1(d).hexdigest() == sha1 else 1)'
  if [ -s "$dest" ] && python3 -I -c "$check" "$dest" "$size" "$md5" "$sha1"; then
    echo "ok (cached) $ident/$fname"
    return 0
  fi
  local url="https://archive.org/download/$ident/$fname" attempt got
  for attempt in 1 2 3 4 5 6; do
    got="$(stat -c %s "$dest.part" 2>/dev/null || echo 0)"
    if [ "$got" -gt "$size" ]; then rm -f "$dest.part"; fi
    if [ "$got" -lt "$size" ]; then
      curl -fL -C - --retry 10 --retry-delay 5 --retry-all-errors --speed-limit 1024 --speed-time 120 \
        -sS -A "$UA" -o "$dest.part" "$url" || { echo "retry $ident/$fname attempt $attempt: transfer error" >&2; sleep $((attempt * 15)); continue; }
    fi
    if python3 -I -c "$check" "$dest.part" "$size" "$md5" "$sha1"; then
      mv "$dest.part" "$dest"
      echo "ok $ident/$fname ($size bytes, md5 $md5, attempt $attempt)"
      return 0
    fi
    echo "retry $ident/$fname attempt $attempt: size/md5/sha1 check failed ($(stat -c %s "$dest.part" 2>/dev/null || echo 0) bytes); restarting" >&2
    rm -f "$dest.part"
    sleep $((attempt * 15))
  done
  echo "FATAL: $ident/$fname failed after 6 attempts" >&2
  return 1
}
export -f fetch_one

python3 -I -c 'import sys
for line in open(sys.argv[1]).read().splitlines()[1:]:
    f = line.split("\t")
    sys.stdout.write("\0".join(f[:5]) + "\0")' "$SOURCES" \
  | xargs -0 -n 5 -P "$JOBS" bash -c 'fetch_one "$@"' _ || {
    echo "FATAL: one or more files failed; re-run to resume" >&2
    exit 1
  }

# Semantic check of every file's stream profile and pinned encoder (full
# frame walking happens in build.sh, full decoding in verify.sh).
python3 -I - "$SOURCES" "$DL_DIR/files" "$RECIPE_DIR/scripts" <<'PY'
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[3])
import flacqlp as F

lines = Path(sys.argv[1]).read_text().splitlines()
head = lines[0].split("\t")
bad, total = [], 0
for line in lines[1:]:
    r = dict(zip(head, line.split("\t")))
    p = Path(sys.argv[2]) / r["identifier"] / r["file"]
    try:
        with open(p, "rb") as fh:
            prefix = fh.read(1 << 20)
        total += p.stat().st_size
        meta = F.parse_metadata(prefix)
        F.check_profile(meta)
        if meta["total_samples"] != int(r["total_samples"]):
            raise F.FlacError(f"total_samples {meta['total_samples']} != pinned {r['total_samples']}")
        frames = list(F.walk(prefix, meta, partial=True))
        precs = {s["precision"] for _, _, s in frames if s["kind"] == "LPC"}
        if len(frames) < 50 or precs != {F.EXPECTED_PRECISION}:
            raise F.FlacError(f"prefix walk: {len(frames)} frames, LPC precisions {sorted(precs)}")
    except (F.FlacError, OSError, ValueError) as exc:
        bad.append(f"{r['identifier']}/{r['file']}: {exc}")
if bad:
    print("FATAL: semantically invalid payloads:\n  " + "\n  ".join(bad), file=sys.stderr)
    sys.exit(1)
print(f"semantic_check=ok files={len(lines) - 1} bytes={total}")
PY
echo "[$(date -Is)] download done dataset=$DATASET_ID"
