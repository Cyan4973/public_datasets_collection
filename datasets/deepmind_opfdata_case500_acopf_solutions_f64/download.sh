#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="deepmind_opfdata_case500_acopf_solutions_f64"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
mkdir -p "$LOG_DIR" "$DOWNLOAD_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# DeepMind GridOpt / OPFData release 1 (load perturbations only), grid
# pglib_opf_case500_goc, shard 0. The full shard is 1,203,343,027 bytes
# (~15,000 solved instances); we fetch only a fixed leading byte range and
# the build keeps the first 3,900 complete instances in tar order.
URL="https://storage.googleapis.com/gridopt-dataset/dataset_release_1/pglib_opf_case500_goc_0.tar.gz"
GENERATION="1713959852406713"
OBJECT_SIZE=1203343027
PREFIX_BYTES=335000000
# Pinned from the first download (2026-11-30).
PREFIX_SHA256="ed294fcaa7a3233a7d8867b8ade0b9ca900bec0d8b65d4c68297ca0cea5e4cc8"
LICENSE_URL="https://storage.googleapis.com/gridopt-dataset/LICENSE"
UA="openzl-public-datasets/1.0 (numeric dataset collection)"

OUT="$DOWNLOAD_DIR/pglib_opf_case500_goc_0.tar.gz.prefix$PREFIX_BYTES"
PART="$OUT.part"

# License text: small, kept beside the payload as evidence.
curl -fsSL --retry 5 --retry-delay 5 --max-time 120 -A "$UA" -o "$DOWNLOAD_DIR/LICENSE.txt" "$LICENSE_URL"
grep -q "Creative Commons Attribution 4.0 International" "$DOWNLOAD_DIR/LICENSE.txt" \
  || { echo "FATAL: LICENSE no longer states CC BY 4.0"; exit 1; }

# Object identity: the generation-match header makes GCS answer 412 if the
# object was replaced. The Content-Range total pins the full object size.
hdr="$(curl -fsSL -r 0-0 -o /dev/null -D - --max-time 120 -A "$UA" \
        -H "x-goog-if-generation-match: $GENERATION" "$URL" | tr -d '\r')"
echo "$hdr" | grep -qi "^x-goog-generation: $GENERATION\$" \
  || { echo "FATAL: object generation is not $GENERATION"; exit 1; }
echo "$hdr" | grep -qi "^content-range: bytes 0-0/$OBJECT_SIZE\$" \
  || { echo "FATAL: object size is not $OBJECT_SIZE"; exit 1; }
echo "object ok generation=$GENERATION size=$OBJECT_SIZE"

validate() {
  python3 -I "$RECIPE_DIR/scripts/opfdata.py" check-prefix --prefix "$1" --expect-bytes "$PREFIX_BYTES"
}

if [ -f "$OUT" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
  if validate "$OUT" && [ "$(sha256sum "$OUT" | cut -d' ' -f1)" = "$PREFIX_SHA256" ]; then
    echo "cache_hit $(basename "$OUT") bytes=$(wc -c < "$OUT" | tr -d ' ')"
  else
    echo "cached prefix invalid; refetching"; rm -f "$OUT"
  fi
fi

if [ ! -f "$OUT" ]; then
  # Resumable bounded range fetch: append the missing byte range to .part.
  # (curl cannot combine -C with -r, so resume is done by range arithmetic.)
  attempt=0
  while :; do
    have=0
    [ -f "$PART" ] && have="$(wc -c < "$PART" | tr -d ' ')"
    if [ "$have" -ge "$PREFIX_BYTES" ]; then break; fi
    attempt=$((attempt + 1))
    if [ "$attempt" -gt 40 ]; then echo "FATAL: too many attempts (have=$have)"; exit 1; fi
    echo "fetch attempt=$attempt range=$have-$((PREFIX_BYTES - 1))"
    # -f keeps error bodies out of .part; --max-filesize rejects a 200
    # full-object reply from a server that ignores Range before any byte lands.
    HDRS="$DOWNLOAD_DIR/last_response_headers.txt"
    : > "$HDRS"
    rc=0
    curl -fsSL --speed-limit 1024 --speed-time 120 \
      --max-filesize "$((PREFIX_BYTES + 1))" \
      -H "x-goog-if-generation-match: $GENERATION" \
      -r "$have-$((PREFIX_BYTES - 1))" -A "$UA" \
      -D "$HDRS" "$URL" >> "$PART" || rc=$?
    code="$(tr -d '\r' < "$HDRS" | awk '/^HTTP\//{c=$2} END{print c}')"
    now="$(wc -c < "$PART" | tr -d ' ')"
    if [ "$now" -gt "$PREFIX_BYTES" ]; then echo "FATAL: .part overran the prefix ($now)"; rm -f "$PART"; exit 1; fi
    case "$code" in
      206) [ "$rc" -eq 0 ] || { echo "  WARN: curl rc=$rc after $((now - have)) new bytes; resuming"; sleep 5; } ;;
      412) echo "FATAL: generation changed (HTTP 412)"; exit 1 ;;
      200) echo "FATAL: server ignored Range (HTTP 200)"; rm -f "$PART"; exit 1 ;;
      *) echo "  WARN: HTTP '$code' rc=$rc; retrying in 10 s"; sleep 10 ;;
    esac
  done
  got="$(wc -c < "$PART" | tr -d ' ')"
  if [ "$got" -ne "$PREFIX_BYTES" ]; then
    echo "FATAL: prefix has $got bytes, expected $PREFIX_BYTES"; rm -f "$PART"; exit 1
  fi
  validate "$PART" || { echo "FATAL: prefix failed semantic validation"; rm -f "$PART"; exit 1; }
  mv "$PART" "$OUT"
fi

# The prefix is a truncated gzip stream by construction: do not run gzip -t.
sha="$(sha256sum "$OUT" | cut -d' ' -f1)"
echo "prefix_sha256=$sha"
if [ -n "$PREFIX_SHA256" ] && [ "$sha" != "$PREFIX_SHA256" ]; then
  echo "FATAL: prefix sha256 $sha != pinned $PREFIX_SHA256"; exit 1
fi
printf 'url\tgeneration\tobject_size\tprefix_bytes\tprefix_sha256\n%s\t%s\t%s\t%s\t%s\n' \
  "$URL" "$GENERATION" "$OBJECT_SIZE" "$PREFIX_BYTES" "$sha" > "$DOWNLOAD_DIR/download_plan.tsv"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
