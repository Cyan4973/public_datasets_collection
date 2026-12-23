#!/usr/bin/env bash
# Fetch the pinned evidence files (official OLMo 2 stage-1 config, olmo-mix-1124
# and peS2o dataset cards) and a fixed 10 MiB (10,485,760-byte) leading byte
# range of each of the 18 full-text peS2o part-NN-00000.npy dolma2 token files
# listed in parts.tsv. Each range is pinned by the upstream ETag and total
# Content-Length (checked on every 206 response) and by the SHA-256 of its
# first 65,536 bytes; each prefix is then checked semantically (dolma2 id range,
# EOS-delimited full-text papers, 17-bit tail).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="olmo_pes2o_dolma2_token_ids_u32"
DL="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PY="$RECIPE_DIR/scripts/pes2o_tokens.py"
UA="openzl-public-datasets-pes2o/1.0"
PREFIX_BYTES=10485760
HEAD_BYTES=65536
BASE_URL="http://olmo-data.org/preprocessed/pes2o/allenai/dolma2-tokenizer"

OLMO_COMMIT="090253dac6688f2532509daa7aa2eb5fae50e956"
CONFIG_URL="https://raw.githubusercontent.com/allenai/OLMo/$OLMO_COMMIT/configs/official-1124/OLMo2-7B-stage1.yaml"
CONFIG_SHA256="5e68e7b1be2eff3749790f6e122cba93f029b75602c0c241cf5269451dc0d081"
MIX_REV="99ee6aaace88779d1ef099d36251b91101c1679b"
MIX_URL="https://huggingface.co/datasets/allenai/olmo-mix-1124/raw/$MIX_REV/README.md"
MIX_SHA256="8a0a0c243be08a014bb85062f1117c4fbe97d6caeb22a69545ffdf58c3a49ae5"
PES2O_REV="636a503e44a3ca1b58e01fb61eab0825cd574de0"
PES2O_URL="https://huggingface.co/datasets/allenai/peS2o/raw/$PES2O_REV/README.md"
PES2O_SHA256="8cbd5c10032bf8ca29054c627bd446557272b3661fad191d3c1c80501fe900bf"

mkdir -p "$DL" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

python3 -I "$PY" selftest

fetch_small() {  # url output sha256
  local url="$1" out="$2" sha="$3"
  if [ -f "$out" ] && printf '%s  %s\n' "$sha" "$out" | sha256sum --check --status; then
    echo "cache_hit ${out#"$DATA_ROOT/"}"
    return 0
  fi
  rm -f "$out" "$out.part"
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors \
    --max-time 120 --max-filesize 2000000 --user-agent "$UA" --output "$out.part" "$url"
  if ! printf '%s  %s\n' "$sha" "$out.part" | sha256sum --check --status; then
    echo "FATAL: SHA-256 mismatch for $url (got $(sha256sum "$out.part" | cut -d' ' -f1))" >&2
    rm -f "$out.part"
    exit 1
  fi
  mv "$out.part" "$out"
  echo "fetched ${out#"$DATA_ROOT/"}"
}

# 1. Evidence: official config (part list, vocab, EOS, uint32) and license cards.
fetch_small "$CONFIG_URL" "$DL/OLMo2-7B-stage1.yaml" "$CONFIG_SHA256"
fetch_small "$MIX_URL" "$DL/olmo-mix-1124.README.md" "$MIX_SHA256"
fetch_small "$PES2O_URL" "$DL/peS2o.README.md" "$PES2O_SHA256"
python3 -I "$PY" check-config --config "$DL/OLMo2-7B-stage1.yaml"
python3 -I "$PY" check-cards --mix "$DL/olmo-mix-1124.README.md" --pes2o "$DL/peS2o.README.md"

# 2. Leading 10 MiB of each full-text part, resumable by explicit byte offset.
check_headers() {  # header_file expected_start expected_total expected_etag
  local hdr="$1" start="$2" total="$3" etag="$4" block status crange got_etag
  # keep only the last header block (after any redirects)
  block="$(tr -d '\r' < "$hdr" | awk 'BEGIN{RS="";ORS="\n\n"} {last=$0} END{print last}')"
  status="$(printf '%s\n' "$block" | awk 'NR==1{print $2}')"
  crange="$(printf '%s\n' "$block" | awk 'tolower($1)=="content-range:"{print $2" "$3}')"
  got_etag="$(printf '%s\n' "$block" | awk 'tolower($1)=="etag:"{gsub(/"/,"",$2); print $2}')"
  if [ "$status" != "206" ]; then echo "FATAL: HTTP status $status (expected 206 Partial Content)" >&2; return 1; fi
  case "$crange" in "bytes $start-"*"/$total") ;; *) echo "FATAL: Content-Range '$crange' (expected bytes $start-*/$total)" >&2; return 1 ;; esac
  if [ "$got_etag" != "$etag" ]; then echo "FATAL: ETag '$got_etag' != pinned '$etag' (upstream file changed)" >&2; return 1; fi
}

fetch_prefix() {  # part content_length etag head_sha256
  local part="$1" total="$2" etag="$3" head_sha="$4"
  local url="$BASE_URL/part-$part-00000.npy"
  local out="$DL/part-$part-00000.prefix.bin"
  local tmp="$out.part" chunk="$out.chunk" hdr="$out.hdr"
  local end=$((PREFIX_BYTES - 1)) attempt have
  if [ -f "$out" ] && [ "$(stat -c %s "$out")" = "$PREFIX_BYTES" ] \
     && [ "$(head -c "$HEAD_BYTES" "$out" | sha256sum | cut -d' ' -f1)" = "$head_sha" ]; then
    echo "cache_hit part-$part"
    return 0
  fi
  rm -f "$out"
  touch "$tmp"
  if [ "$(stat -c %s "$tmp")" -gt "$PREFIX_BYTES" ]; then : > "$tmp"; fi
  for attempt in $(seq 1 20); do
    have="$(stat -c %s "$tmp")"
    [ "$have" = "$PREFIX_BYTES" ] && break
    rm -f "$chunk" "$hdr"
    # --max-filesize guards against a server ignoring Range and sending the 4-12 GB file.
    if curl --silent --show-error --location --range "$have-$end" \
         --speed-limit 1024 --speed-time 120 --connect-timeout 30 \
         --max-filesize "$((PREFIX_BYTES - have))" --user-agent "$UA" \
         --dump-header "$hdr" --output "$chunk" "$url"; then :; else
      echo "warn: curl exit $? for part-$part at offset $have (attempt $attempt)"
    fi
    if [ -s "$hdr" ] && check_headers "$hdr" "$have" "$total" "$etag"; then
      if [ -f "$chunk" ] && [ "$(( have + $(stat -c %s "$chunk") ))" -le "$PREFIX_BYTES" ]; then
        cat "$chunk" >> "$tmp"
      else
        echo "warn: oversize or missing chunk for part-$part; discarding"
      fi
    elif [ -s "$hdr" ]; then
      rm -f "$chunk" "$hdr"
      exit 1
    fi
    rm -f "$chunk" "$hdr"
    [ "$(stat -c %s "$tmp")" = "$PREFIX_BYTES" ] || sleep 5
  done
  have="$(stat -c %s "$tmp")"
  if [ "$have" != "$PREFIX_BYTES" ]; then
    echo "FATAL: part-$part prefix has $have bytes after retries, expected $PREFIX_BYTES (partial kept for resume)" >&2
    exit 1
  fi
  if [ "$(head -c "$HEAD_BYTES" "$tmp" | sha256sum | cut -d' ' -f1)" != "$head_sha" ]; then
    echo "FATAL: part-$part first $HEAD_BYTES bytes do not match pinned SHA-256; deleting" >&2
    rm -f "$tmp"
    exit 1
  fi
  python3 -I "$PY" check-prefix --prefix "$tmp" --part "$part"
  mv "$tmp" "$out"
  echo "fetched part-$part bytes=$PREFIX_BYTES upstream_total=$total etag=$etag"
}

n=0
while IFS=$'\t' read -r part total etag head_sha _modified; do
  case "$part" in ''|'#'*) continue ;; esac
  # liveness: one-byte range GET
  code="$(curl --silent --location --range 0-0 --max-time 60 --user-agent "$UA" \
    --output /dev/null --write-out '%{http_code}' "$BASE_URL/part-$part-00000.npy" || true)"
  case "$code" in 206) ;; *) echo "FATAL: part-$part liveness range GET returned HTTP $code (expected 206)" >&2; exit 1 ;; esac
  fetch_prefix "$part" "$total" "$etag" "$head_sha"
  n=$((n + 1))
done < "$RECIPE_DIR/parts.tsv"
if [ "$n" != 18 ]; then echo "FATAL: processed $n parts, expected 18" >&2; exit 1; fi

( cd "$DL" && sha256sum part-*-00000.prefix.bin > prefixes.sha256 )
echo "prefix checksums recorded in ${DL#"$DATA_ROOT/"}/prefixes.sha256"
echo "download_bytes_on_disk=$(du -sb "$DL" | cut -f1)"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
