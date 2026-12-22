#!/usr/bin/env bash
# Fetch bounded byte prefixes of four pinned Lc0 test79 hourly training tars
# plus the training_data LICENSE.txt.
#
# storage.lczero.org (Cloudflare) advertises accept-ranges but answers Range
# requests with HTTP 200 and the full 0.7-2.0 GB body, so each prefix is taken
# by streaming curl through `head -c PREFIX_BYTES`. A prefix cannot be resumed
# (no Range support); an interrupted transfer is restarted from byte 0. Only
# PREFIX_BYTES per tar ever reach the disk. Only test79 tars are used: the
# test80 run is already ingested by lczero_test80_selfplay_mcts_policy_f32.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="lczero_test79_selfplay_piece_bitboard_planes_u64"
BASE_URL="https://storage.lczero.org/files/training_data"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-lczero-test79/1.0"

PREFIX_BYTES=80000000
ID_BYTES=2000000
LICENSE_SHA256="3668939ba431fc3bcc1e216e97041e491dee17bbfe97ab84bd58b135fa5a9333"
# stamp  full_tar_bytes(listing/Content-Length)  sha256(first 2,000,000 bytes)  sha256(first PREFIX_BYTES bytes, pinned from the 2026-12-22 run)
TARS=(
  "20220303-1217 2037688320 db3ed33b6c26b79a362eaff88d6872c15e4f8964e280e7d46d7d5640f079be26 8144e4f411cb8fb57a3d02fcd88444688de4396a0bf7275cf289c202db482956"
  "20220322-0717 2011893760 a878da52f62fdc641c603be983a96c6a18fdd2255202a42b40fb546d15b51329 14e83288ba4a1767c024b8efe0883e829b2440cfd4d86c1314e2d5c42d4b93e7"
  "20220410-0120 1378990080 145944232c15b4c9b9ed6fd0fa053a64205e5af0a1dd95c2d5e88860f9dfc262 04ff18580e6eade973990ba9e2bf639fcd0f45acc0a113f047584d867280f129"
  "20220429-1122 741806080 435f4d81a37767aa1359705880b7f458292b4bc37d572e444414770a529c970f f002562e3bf56e48852b4853c12e2da65927ca78ff4d9b1a5852cad9d6e03326"
)

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID prefix_bytes=$PREFIX_BYTES tars=${#TARS[@]}"

# ---- license text (small, exact) ----
lic="$DOWNLOAD_DIR/LICENSE.txt"
if [ ! -s "$lic" ] || [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors \
    --max-time 120 --max-filesize 100000 --user-agent "$UA" \
    --output "$lic.part" "$BASE_URL/LICENSE.txt"
  mv "$lic.part" "$lic"
fi
echo "$LICENSE_SHA256  $lic" | sha256sum --check --status || { echo "FATAL: LICENSE.txt sha256 mismatch" >&2; exit 1; }
grep -q "Open Database License" "$lic" && grep -q "Database Contents License" "$lic" \
  || { echo "FATAL: LICENSE.txt lacks the ODbL/DbCL grant" >&2; exit 1; }
echo "license_ok=1 sha256=$LICENSE_SHA256"

sha_of_head() { head -c "$2" "$1" | sha256sum | cut -d' ' -f1; }

validate_prefix() {
  local f="$1" id_sha="$2" full_sha="$3"
  local sz
  sz="$(wc -c < "$f" | tr -d ' ')"
  [ "$sz" = "$PREFIX_BYTES" ] || { echo "size $sz != $PREFIX_BYTES"; return 1; }
  [ "$(sha_of_head "$f" "$ID_BYTES")" = "$id_sha" ] || { echo "identity sha256 (first $ID_BYTES bytes) mismatch"; return 1; }
  if [ "$full_sha" != "-" ]; then
    [ "$(sha256sum "$f" | cut -d' ' -f1)" = "$full_sha" ] || { echo "prefix sha256 mismatch"; return 1; }
  fi
  # semantic check: >= 2500 complete training.<n>.gz members, first 50 fully decoded
  # (len % 8356 == 0, version 6, input_format 1, legal-board invariants on planes 0..11)
  python3 -I "$RECIPE_DIR/scripts/lc0_bitboards.py" check --prefix "$f" --min-games 2500 --decode 50 || return 1
  return 0
}

SUMS="$DOWNLOAD_DIR/prefix_sha256.tsv"
: > "$SUMS.tmp"
for entry in "${TARS[@]}"; do
  read -r stamp tar_bytes id_sha full_sha <<< "$entry"
  name="training-run2-test79-$stamp.tar"
  url="$BASE_URL/test79/$name"
  out="$DOWNLOAD_DIR/$name.prefix"
  if [ -s "$out" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ] && validate_prefix "$out" "$id_sha" "$full_sha" >/dev/null; then
    echo "cache_hit name=$name.prefix"
  else
    rm -f "$out"
    # Upstream identity: Content-Length of the full tar must equal the pinned listing size.
    clen="$(curl --fail --silent --show-error --location --head --retry 5 --retry-delay 3 --retry-all-errors \
      --max-time 60 --user-agent "$UA" "$url" | tr -d '\r' | awk 'tolower($1)=="content-length:"{v=$2} END{print v}')"
    if [ "$clen" != "$tar_bytes" ]; then
      echo "FATAL: $name Content-Length '$clen' != pinned $tar_bytes" >&2; exit 1
    fi
    ok=0
    for attempt in 1 2 3 4 5; do
      rm -f "$out.part"
      echo "fetch name=$name attempt=$attempt prefix_bytes=$PREFIX_BYTES (full tar $tar_bytes)"
      set +e
      curl --fail --silent --show-error --location --connect-timeout 30 \
        --speed-limit 1024 --speed-time 120 --user-agent "$UA" "$url" \
        | head -c "$PREFIX_BYTES" > "$out.part"
      st=("${PIPESTATUS[@]}")
      set -e
      got="$(wc -c < "$out.part" | tr -d ' ')"
      echo "  curl_status=${st[0]} head_status=${st[1]} bytes=$got"
      # curl normally ends with 23 (write error) or SIGPIPE once head has its bytes.
      if [ "$got" = "$PREFIX_BYTES" ]; then ok=1; break; fi
      sleep $((attempt * 10))
    done
    [ "$ok" = 1 ] || { echo "FATAL: could not obtain $PREFIX_BYTES bytes of $name" >&2; rm -f "$out.part"; exit 1; }
    if ! reason="$(validate_prefix "$out.part" "$id_sha" "$full_sha")"; then
      echo "FATAL: $name prefix invalid: $reason" >&2; rm -f "$out.part"; exit 1
    fi
    echo "  $reason"
    mv "$out.part" "$out"
  fi
  printf '%s\t%s\t%s\n' "$name.prefix" "$PREFIX_BYTES" "$(sha256sum "$out" | cut -d' ' -f1)" >> "$SUMS.tmp"
done
mv "$SUMS.tmp" "$SUMS"
cat "$SUMS"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
