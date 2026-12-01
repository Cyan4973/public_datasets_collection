#!/usr/bin/env bash
# Fetch a fixed 60,000,000-byte prefix of the pinned AudioSet v1 features.tar.gz
# (2,588,881,044 bytes, generation 1488737414213291, 2017-03-05). The tar member
# order is eval/, bal_train/, unbal_train/; bal_train ends near compressed byte
# 52.8 MB, so the prefix holds both balanced splits whole plus a margin. The
# prefix is validated by stream-decoding it up to the unbal_train header.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="google_audioset_vggish_embeddings_u8"
URL="https://storage.googleapis.com/us_audioset/youtube_corpus/v1/features/features.tar.gz"
LICENSE_URL="https://research.google.com/audioset/download.html"
EXPECTED_OBJECT_BYTES=2588881044
EXPECTED_ETAG='"1e44f31aec58d8c2506aedc53d6e69f5"'
EXPECTED_GENERATION=1488737414213291
EXPECTED_LAST_MODIFIED="Sun, 05 Mar 2017 18:10:14 GMT"
PREFIX_BYTES=60000000
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PREFIX="$DOWNLOAD_DIR/features.tar.gz.prefix_0_59999999"
PART="$PREFIX.part"
UA="openzl-public-datasets-audioset-vggish/1.0"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID prefix_bytes=$PREFIX_BYTES"

# 1. License evidence page (small).
curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --max-time 120 \
  --max-filesize 2000000 --user-agent "$UA" -o "$DOWNLOAD_DIR/download.html.part" "$LICENSE_URL"
mv "$DOWNLOAD_DIR/download.html.part" "$DOWNLOAD_DIR/download.html"
python3 -I - "$DOWNLOAD_DIR/download.html" <<'PY'
import html, re, sys
text = open(sys.argv[1], encoding="utf-8", errors="replace").read()
text = html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", text)))
need = [
    "made available by Google Inc. under a Creative Commons Attribution 4.0 International (CC BY 4.0) license",
    "128-dimensional audio features extracted at 1Hz",
    "quantized to be compatible with the audio features provided with YouTube-8M",
    "features.tar.gz",
]
missing = [n for n in need if n not in text]
if missing:
    sys.exit(f"FATAL: license/download page lacks expected text: {missing}")
print("license_page_ok CC-BY-4.0 grant and feature description present")
PY

# 2. Object identity (HEAD is fine for GCS; follow redirects).
HEADERS="$DOWNLOAD_DIR/object_head.txt"
curl --fail --silent --show-error --location --head --retry 5 --retry-delay 3 --max-time 60 \
  --user-agent "$UA" -o /dev/null -D "$HEADERS" "$URL"
python3 -I - "$HEADERS" "$EXPECTED_OBJECT_BYTES" "$EXPECTED_ETAG" "$EXPECTED_GENERATION" "$EXPECTED_LAST_MODIFIED" <<'PY'
import sys
path, size, etag, gen, lm = sys.argv[1:]
blocks = open(path, encoding="latin-1").read().replace("\r", "").strip().split("\n\n")
final = {}
for line in blocks[-1].split("\n")[1:]:
    if ":" in line:
        k, v = line.split(":", 1)
        final[k.strip().lower()] = v.strip()
checks = {
    "content-length": size,
    "etag": etag,
    "x-goog-generation": gen,
    "last-modified": lm,
}
bad = {k: (final.get(k), v) for k, v in checks.items() if final.get(k) != v}
if bad:
    sys.exit(f"FATAL: object identity changed: {bad}")
print(f"object_identity_ok size={size} etag={etag} generation={gen} last_modified={lm!r}")
PY

# 3. Prefix: manual range resume (curl -C - must not be combined with -r).
if [ -f "$PREFIX" ] && [ "$(stat -c %s "$PREFIX")" = "$PREFIX_BYTES" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
  echo "cache_hit path=$PREFIX"
else
  [ "${FORCE_DOWNLOAD:-0}" = "1" ] && rm -f "$PREFIX" "$PART"
  touch "$PART"
  attempt=0
  while :; do
    have="$(stat -c %s "$PART")"
    if [ "$have" -gt "$PREFIX_BYTES" ]; then
      echo "FATAL: partial file larger than the prefix ($have > $PREFIX_BYTES)" >&2
      exit 1
    fi
    [ "$have" -eq "$PREFIX_BYTES" ] && break
    attempt=$((attempt + 1))
    if [ "$attempt" -gt 30 ]; then
      echo "FATAL: prefix still incomplete after 30 attempts ($have bytes)" >&2
      exit 1
    fi
    remaining=$((PREFIX_BYTES - have))
    echo "range_request attempt=$attempt bytes=$have-$((PREFIX_BYTES - 1))"
    rm -f "$PART.chunk" "$PART.hdr"
    set +e
    curl --silent --show-error --location \
      --range "$have-$((PREFIX_BYTES - 1))" \
      --header "x-goog-if-generation-match: $EXPECTED_GENERATION" \
      --header "If-Match: $EXPECTED_ETAG" \
      --speed-limit 1024 --speed-time 120 --connect-timeout 60 \
      --max-filesize "$remaining" \
      --user-agent "$UA" -D "$PART.hdr" -o "$PART.chunk" "$URL"
    rc=$?
    set -e
    status="$(awk 'toupper($1) ~ /^HTTP\// {code=$2} END {print code}' "$PART.hdr" 2>/dev/null || true)"
    crange="$(tr -d '\r' < "$PART.hdr" 2>/dev/null | awk 'tolower($1)=="content-range:" {v=$2" "$3} END {print v}' || true)"
    if [ "$status" != "206" ]; then
      echo "warning: attempt=$attempt curl_rc=$rc http_status=${status:-none}; not appending" >&2
      if [ "$status" = "412" ] || [ "$status" = "200" ]; then
        echo "FATAL: server refused the pinned generation or ignored the range (status $status)" >&2
        exit 1
      fi
      sleep 5
      continue
    fi
    case "$crange" in
      "bytes $have-$((PREFIX_BYTES - 1))/$EXPECTED_OBJECT_BYTES") ;;
      *) echo "FATAL: unexpected Content-Range '$crange' for start $have" >&2; exit 1 ;;
    esac
    got="$(stat -c %s "$PART.chunk" 2>/dev/null || echo 0)"
    if [ "$got" -gt "$remaining" ]; then
      echo "FATAL: range response larger than requested ($got > $remaining)" >&2
      exit 1
    fi
    cat "$PART.chunk" >> "$PART"
    rm -f "$PART.chunk"
    echo "appended bytes=$got curl_rc=$rc total=$(stat -c %s "$PART")"
    [ "$rc" -ne 0 ] && sleep 5
  done
  rm -f "$PART.chunk" "$PART.hdr"
  mv "$PART" "$PREFIX"
fi

# 4. Semantic validation of the prefix.
actual="$(stat -c %s "$PREFIX")"
if [ "$actual" != "$PREFIX_BYTES" ]; then
  echo "FATAL: prefix size $actual != $PREFIX_BYTES" >&2
  exit 1
fi
magic="$(head -c 3 "$PREFIX" | od -An -tx1 | tr -d ' \n')"
if [ "$magic" != "1f8b08" ]; then
  echo "FATAL: prefix does not start with gzip/deflate magic (got $magic); HTML or error body?" >&2
  exit 1
fi
python3 -I "$RECIPE_DIR/scripts/audioset_features.py" scan "$PREFIX"
sha="$(sha256sum "$PREFIX" | awk '{print $1}')"
printf '%s  %s\n' "$sha" "$(basename "$PREFIX")" > "$PREFIX.sha256"
echo "prefix_sha256=$sha"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
