#!/usr/bin/env bash
# Fetch the 2025-12-30 adsb.lol globe_history tar from its traces section to the
# end: one resumable byte range of part .aa (from the ./LICENSE-ODbL.txt member
# header, just before ./traces/, to EOF) plus the complete part .ab.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
DATASET_ID="adsblol_globe_history_adsb_vertical_rate_i16"
TAG="v2025.12.30-planes-readsb-prod-0"
BASE="https://github.com/adsblol/globe_history_2025/releases/download/$TAG"
AA_URL="$BASE/$TAG.tar.aa"
AB_URL="$BASE/$TAG.tar.ab"
AA_SIZE=2000000000
AA_ETAG='"0x8DE481C93916A02"'
RANGE_START=762891776          # tar header of ./LICENSE-ODbL.txt
RANGE_END=1999999999           # last byte of part .aa
RANGE_BYTES=1237108224
TRACES_HEADER_REL=364544       # ./traces/ directory header (absolute 763256320)
RANGE_SHA256="${ADSBLOL_RANGE_SHA256-8097536a13d344fefbf57ff8c3cc0acb32e55afdd931265f049fbc1965ee6585}"   # pinned from the 2026-12-16 fetch; ADSBLOL_RANGE_SHA256= disables
AB_SIZE=1196860416
AB_SHA256="29a68e0dbe4aa6ff6ff5c6d781124248569a477670f607df01e1fc3f09f1b6fa"
UA="openzl-public-datasets-adsblol-vrate/1.0"

DL="$REPO_ROOT/$DATA_DIR/downloads/$DATASET_ID"
LOG_DIR="$REPO_ROOT/$DATA_DIR/logs/$DATASET_ID"
mkdir -p "$DL" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID tag=$TAG"

fsize() { stat -c %s "$1" 2>/dev/null || echo 0; }

# 1. Identity of part .aa (size; ETag drift is reported, structure is checked below).
head_out="$(curl -sS -I -L --max-time 120 --retry 5 --retry-delay 5 --retry-all-errors -A "$UA" "$AA_URL" | tr -d '\r')"
aa_len="$(printf '%s\n' "$head_out" | awk 'tolower($1)=="content-length:"{v=$2} END{print v}')"
aa_etag="$(printf '%s\n' "$head_out" | awk 'tolower($1)=="etag:"{v=$2} END{print v}')"
echo "aa_head content_length=$aa_len etag=$aa_etag"
if [ "$aa_len" != "$AA_SIZE" ]; then
  echo "FATAL: part .aa size $aa_len != pinned $AA_SIZE" >&2
  exit 1
fi
if [ "$aa_etag" != "$AA_ETAG" ]; then
  echo "WARNING: part .aa ETag $aa_etag differs from pinned $AA_ETAG (structure and gzip CRCs still validated)"
fi

# 2. Byte range of part .aa, resumed by explicit absolute offset. The signed CDN
#    redirect is re-resolved with -L on every attempt.
RANGE_FILE="$DL/$TAG.tar.aa.range_${RANGE_START}-${RANGE_END}"
if [ "$(fsize "$RANGE_FILE")" = "$RANGE_BYTES" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
  echo "cache_hit $RANGE_FILE"
else
  rm -f "$RANGE_FILE"
  [ "${FORCE_DOWNLOAD:-0}" = "1" ] && rm -f "$RANGE_FILE.part"
  attempt=0
  while :; do
    have="$(fsize "$RANGE_FILE.part")"
    if [ "$have" -ge "$RANGE_BYTES" ]; then break; fi
    attempt=$((attempt + 1))
    if [ "$attempt" -gt 60 ]; then
      echo "FATAL: range download did not complete after 60 attempts (have=$have)" >&2
      exit 1
    fi
    offset=$((RANGE_START + have))
    echo "range attempt=$attempt offset=$offset have=$have/$RANGE_BYTES"
    code="$(curl -sS -f -L -C "$offset" --speed-limit 1024 --speed-time 120 \
      -A "$UA" -w '%{http_code}' -o "$RANGE_FILE.part" "$AA_URL" || true)"
    echo "range attempt=$attempt http_code=$code size=$(fsize "$RANGE_FILE.part")"
    if [ "$(fsize "$RANGE_FILE.part")" -lt "$RANGE_BYTES" ]; then sleep 5; fi
  done
  if [ "$(fsize "$RANGE_FILE.part")" != "$RANGE_BYTES" ]; then
    echo "FATAL: range file size $(fsize "$RANGE_FILE.part") != $RANGE_BYTES; removing" >&2
    rm -f "$RANGE_FILE.part"
    exit 1
  fi
  mv "$RANGE_FILE.part" "$RANGE_FILE"
fi
if [ -n "$RANGE_SHA256" ]; then
  printf '%s  %s\n' "$RANGE_SHA256" "$RANGE_FILE" | sha256sum --check --status || {
    echo "FATAL: range SHA-256 mismatch" >&2; exit 1; }
  echo "range_sha256=ok"
else
  echo "range_sha256=$(sha256sum "$RANGE_FILE" | cut -d' ' -f1) (not pinned)"
fi

# 3. Complete part .ab, checked against the GitHub-published asset digest.
AB_FILE="$DL/$TAG.tar.ab"
if [ -s "$AB_FILE" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
  echo "cache_hit $AB_FILE"
else
  [ "${FORCE_DOWNLOAD:-0}" = "1" ] && rm -f "$AB_FILE" "$AB_FILE.part"
  curl -f -L -C - --retry 10 --retry-delay 5 --retry-all-errors \
    --speed-limit 1024 --speed-time 120 -A "$UA" -o "$AB_FILE.part" "$AB_URL"
  mv "$AB_FILE.part" "$AB_FILE"
fi
if [ "$(fsize "$AB_FILE")" != "$AB_SIZE" ]; then
  echo "FATAL: part .ab size $(fsize "$AB_FILE") != $AB_SIZE" >&2; exit 1
fi
printf '%s  %s\n' "$AB_SHA256" "$AB_FILE" | sha256sum --check --status || {
  echo "FATAL: part .ab SHA-256 mismatch" >&2; exit 1; }
echo "ab_sha256=ok"

# 4. Semantic checks of the range: tar header checksums of the leading members,
#    in-tar README licence statements and the ./traces/ header position.
python3 -I - "$RANGE_FILE" "$TRACES_HEADER_REL" "$DL" <<'PY'
import sys
from pathlib import Path

path, traces_rel, out_dir = sys.argv[1], int(sys.argv[2]), Path(sys.argv[3])

def hdr(fh, off):
    fh.seek(off)
    h = fh.read(512)
    stored = int(h[148:156].replace(b"\0", b" ").strip() or b"0", 8)
    if stored != sum(h[:148]) + 256 + sum(h[156:]):
        raise SystemExit(f"bad tar header checksum at range offset {off}")
    name = h[:100].rstrip(b"\0").decode()
    size = int(h[124:136].replace(b"\0", b" ").strip() or b"0", 8)
    return name, size, h[156:157]

with open(path, "rb") as fh:
    off = 0
    seen = []
    while off < traces_rel:
        name, size, typ = hdr(fh, off)
        seen.append(name)
        if name in ("./README.txt", "./LICENSE-ODbL.txt", "./LICENSE-cc0.txt"):
            fh.seek(off + 512)
            (out_dir / ("intar_" + name[2:])).write_bytes(fh.read(size))
        off += 512 + (size + 511) // 512 * 512
    if off != traces_rel:
        raise SystemExit(f"member walk reached {off}, expected ./traces/ at {traces_rel}")
    name, size, typ = hdr(fh, traces_rel)
    if name != "./traces/" or typ != b"5":
        raise SystemExit(f"header at {traces_rel} is {name!r} type {typ!r}, expected ./traces/ directory")
    name2, size2, typ2 = hdr(fh, traces_rel + 512)
    nxt = hdr(fh, traces_rel + 1024)
    if not name2.startswith("./traces/") or not nxt[0].startswith("./traces/"):
        raise SystemExit("members after ./traces/ are not traces")
if seen[0] != "./LICENSE-ODbL.txt":
    raise SystemExit(f"range does not start at ./LICENSE-ODbL.txt: {seen[0]!r}")
readme = " ".join((out_dir / "intar_README.txt").read_text(encoding="utf-8").split())
for needle in ("This database is made available under the Open Database License",
               "day of 2025-12-30", "v2025.12.30-planes-readsb-prod-0",
               "associating your work with the CC0 license"):
    if needle not in readme:
        raise SystemExit(f"in-tar README lacks {needle!r}")
odbl = (out_dir / "intar_LICENSE-ODbL.txt").read_text(encoding="utf-8")
if "ODC Open Database License (ODbL)" not in odbl:
    raise SystemExit("LICENSE-ODbL.txt is not the ODbL text")
print("range_validation=ok members_before_traces=" + ",".join(seen))
PY

echo "[$(date -Is)] download done dataset=$DATASET_ID range_bytes=$RANGE_BYTES ab_bytes=$AB_SIZE"
