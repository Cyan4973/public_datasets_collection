#!/usr/bin/env bash
# Fetch only the footer and the `timestamp` list column chunk of the pinned Yambda-50M
# sequential/50m/listens.parquet (426 MB) with HTTP range requests (~161 MB). See README.md.
#
# Validation:
#  * HF API: not gated, not private, cardData license apache-2.0
#  * LICENSE and README.md at the pinned revision: sha256 pins, Apache-2.0 text / license line
#  * HEAD of the pinned resolve URL: x-repo-commit, x-linked-size and x-linked-etag
#    (LFS sha256 of the whole file) must equal the pins
#  * last 8 bytes: PAR1 magic and footer length; then footer + trailer (2110 bytes):
#    sha256 pin, schema, rows, codec, statistics; the column chunk byte range is taken
#    from the parsed footer (yambda_ts.py footer), not hard-coded here
#  * the chunk is fetched in 16 MiB pieces (HTTP 206 + exact length required, retried,
#    completed pieces survive re-runs), concatenated, then page-walked and fully decoded
#    with the value policy enforced (yambda_ts.py check-chunk)
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hf_yandex_yambda50m_listen_timestamp_s_u32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
REPO="yandex/yambda"
REV="4dcfdd370180347ac75f6ece07d76cac196e3da4"
BASE="https://huggingface.co/datasets/$REPO/resolve/$REV"
FILE_PATH="sequential/50m/listens.parquet"
FILE_SIZE=426248769
FILE_LFS_SHA256="c07db8326739b23fd4fb0a25037304e78b2e916320ccf1b01dc904d2b1b376c7"
LICENSE_SHA256="ca813f6eb8cffc9d35c80d37e2e15c33b786d65c4e73a1f4a002e95ae21e819d"
README_SHA256="6cad3edc2f564137e2440df0b30ca1b3563a16802ae39c82e198b2b7dfcfcf32"
# sha256 of the assembled timestamp chunk, pinned from the first successful download (2026-12-23)
CHUNK_SHA256="53139997eacb39597cc225edd2929293e24e110ef1b9496e0eaf75908804ed84"
PIECE=$((16 * 1024 * 1024))
UA="openzl-public-datasets-yambda/1.0"
PY="$RECIPE_DIR/scripts/yambda_ts.py"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID rev=$REV"

# ------------------------------------------------------------- metadata ----
api="$DOWNLOAD_DIR/api_dataset.json"
curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors --max-time 120 \
  --max-filesize 5000000 --user-agent "$UA" --output "$api.part" \
  "https://huggingface.co/api/datasets/$REPO?expand%5B%5D=gated&expand%5B%5D=private&expand%5B%5D=sha&expand%5B%5D=cardData"
mv "$api.part" "$api"
python3 -I - "$api" <<'PY'
import json, sys
d = json.load(open(sys.argv[1], encoding="utf-8"))
if d.get("gated") not in (False, None) or d.get("private"):
    raise SystemExit(f"dataset is gated or private: gated={d.get('gated')!r} private={d.get('private')!r}")
lic = (d.get("cardData") or {}).get("license")
if str(lic).lower() != "apache-2.0":
    raise SystemExit(f"cardData license changed: {lic!r}")
print(f"api_validation=ok gated={d.get('gated')} private={d.get('private')} license={lic} main_sha={d.get('sha')}")
PY

fetch_small() {  # name sha256 : pinned small file at the pinned revision
  local name="$1" want="$2" dest="$DOWNLOAD_DIR/$1"
  if [ ! -f "$dest" ] || [ "$(sha256sum "$dest" | cut -d' ' -f1)" != "$want" ]; then
    curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors --max-time 120 \
      --max-filesize 1000000 --user-agent "$UA" --output "$dest.part" "$BASE/$name"
    mv "$dest.part" "$dest"
  fi
  if [ "$(sha256sum "$dest" | cut -d' ' -f1)" != "$want" ]; then
    echo "ERROR: $name at $REV differs from the pinned sha256 $want" >&2
    exit 1
  fi
}
fetch_small LICENSE "$LICENSE_SHA256"
fetch_small README.md "$README_SHA256"
grep -q 'Licensed under the Apache License, Version 2.0' "$DOWNLOAD_DIR/LICENSE" || { echo "ERROR: LICENSE is not Apache-2.0" >&2; exit 1; }
grep -q 'Copyright 2025 YANDEX LLC' "$DOWNLOAD_DIR/LICENSE" || { echo "ERROR: LICENSE lost the YANDEX LLC notice" >&2; exit 1; }
grep -q '^license: apache-2.0' "$DOWNLOAD_DIR/README.md" || { echo "ERROR: dataset card lost 'license: apache-2.0'" >&2; exit 1; }
grep -q 'Delta times, binned into 5s units' "$DOWNLOAD_DIR/README.md" || { echo "ERROR: dataset card lost the timestamp description" >&2; exit 1; }
echo "license_validation=ok LICENSE=$LICENSE_SHA256 README=$README_SHA256"

# ---------------------------------------------------------------- helpers --
fetch_range() {  # url first last dest : one HTTP 206 range, exact length, retried
  local url="$1" first="$2" last="$3" dest="$4"
  local want=$((last - first + 1)) attempt code got
  for attempt in 1 2 3 4 5 6; do
    rm -f "$dest.part"
    # --max-filesize also applies to the ~1 KB 302 redirect body, hence the 1 MiB slack;
    # it still aborts if the CDN ignored the range and started sending the whole file
    code="$(curl --fail --location --silent --show-error \
      --retry 10 --retry-delay 5 --retry-all-errors --speed-limit 1024 --speed-time 120 \
      --max-filesize $((want + 1048576)) --range "$first-$last" --user-agent "$UA" \
      --write-out '%{http_code}' --output "$dest.part" "$url" || true)"
    got=0
    [ -f "$dest.part" ] && got="$(wc -c < "$dest.part")"
    if [ "$code" = "206" ] && [ "$got" -eq "$want" ]; then
      mv "$dest.part" "$dest"
      return 0
    fi
    echo "range $first-$last attempt $attempt: http=$code bytes=$got want=$want; retrying" >&2
    sleep $((attempt * 5))
  done
  rm -f "$dest.part"
  echo "ERROR: range $first-$last of $url failed" >&2
  return 1
}

fetch_chunk() {  # url start length dest : fixed-size pieces, resumable across runs
  local url="$1" start="$2" length="$3" dest="$4"
  local pdir="$dest.pieces" off=0 i=0 first last want p
  mkdir -p "$pdir"
  while [ "$off" -lt "$length" ]; do
    first=$((start + off))
    last=$((start + off + PIECE - 1))
    [ "$last" -ge $((start + length)) ] && last=$((start + length - 1))
    want=$((last - first + 1))
    p="$pdir/$(printf 'p%05d' "$i").bin"
    if [ ! -f "$p" ] || [ "$(wc -c < "$p")" -ne "$want" ]; then
      fetch_range "$url" "$first" "$last" "$p"
      echo "[$(date -Is)] piece $i bytes $first..$last ok"
    fi
    off=$((off + want))
    i=$((i + 1))
  done
  cat "$pdir"/p*.bin > "$dest.part"
  if [ "$(wc -c < "$dest.part")" -ne "$length" ]; then
    rm -f "$dest.part"
    echo "ERROR: assembled $dest has the wrong length" >&2
    return 1
  fi
  mv "$dest.part" "$dest"
  rm -rf "$pdir"
}

# ------------------------------------------------------------------ file ---
url="$BASE/$FILE_PATH"
hdr="$(curl --silent --show-error --head --max-time 60 --retry 5 --retry-delay 3 --retry-all-errors \
  --user-agent "$UA" "$url" | tr -d '\r')"
h_commit="$(grep -i '^x-repo-commit:' <<<"$hdr" | tail -1 | awk '{print $2}')"
h_size="$(grep -i '^x-linked-size:' <<<"$hdr" | tail -1 | awk '{print $2}')"
h_etag="$(grep -i '^x-linked-etag:' <<<"$hdr" | tail -1 | awk '{print $2}' | tr -d '"')"
if [ "$h_commit" != "$REV" ] || [ "$h_size" != "$FILE_SIZE" ] || [ "$h_etag" != "$FILE_LFS_SHA256" ]; then
  echo "ERROR: $FILE_PATH HEAD commit=$h_commit size=$h_size etag=$h_etag; pinned $REV $FILE_SIZE $FILE_LFS_SHA256" >&2
  exit 1
fi
echo "head_validation=ok commit=$h_commit size=$h_size lfs_sha256=$h_etag"

trailer="$DOWNLOAD_DIR/trailer.bin"
fetch_range "$url" $((FILE_SIZE - 8)) $((FILE_SIZE - 1)) "$trailer"
footer_len="$(python3 -I - "$trailer" <<'PY'
import struct, sys
t = open(sys.argv[1], "rb").read()
if len(t) != 8 or t[4:] != b"PAR1":
    raise SystemExit("ERROR: trailer lacks the PAR1 magic")
print(struct.unpack("<I", t[:4])[0])
PY
)"
echo "trailer_validation=ok footer_len=$footer_len"

footer="$DOWNLOAD_DIR/footer.bin"
if ! { [ -f "$footer" ] && python3 -I -B "$PY" footer --footer "$footer" > /dev/null 2>&1; }; then
  fetch_range "$url" $((FILE_SIZE - 8 - footer_len)) $((FILE_SIZE - 1)) "$footer"
fi
range="$(python3 -I -B "$PY" footer --footer "$footer")"
start="$(cut -f1 <<<"$range")"
length="$(cut -f2 <<<"$range")"
echo "footer_validation=ok timestamp_chunk_start=$start length=$length"

chunk="$DOWNLOAD_DIR/timestamp.chunk"
if [ -f "$chunk" ] && [ "$(wc -c < "$chunk")" -eq "$length" ] && \
   python3 -I -B "$PY" check-chunk --footer "$footer" --chunk "$chunk"; then
  echo "cache_hit timestamp.chunk ($length bytes)"
else
  rm -f "$chunk"
  echo "[$(date -Is)] fetching timestamp chunk bytes $start..$((start + length - 1)) ($length bytes)"
  fetch_chunk "$url" "$start" "$length" "$chunk"
  if ! python3 -I -B "$PY" check-chunk --footer "$footer" --chunk "$chunk"; then
    rm -f "$chunk"
    echo "ERROR: timestamp chunk failed validation; removed" >&2
    exit 1
  fi
fi
actual="$(sha256sum "$chunk" | cut -d' ' -f1)"
if [ -n "$CHUNK_SHA256" ] && [ "$actual" != "$CHUNK_SHA256" ]; then
  rm -f "$chunk"
  echo "ERROR: timestamp chunk sha256 $actual != pinned $CHUNK_SHA256" >&2
  exit 1
fi
echo "timestamp_chunk_sha256=$actual"
echo "[$(date -Is)] download done dataset=$DATASET_ID range_bytes=$((8 + footer_len + 8 + length))"
