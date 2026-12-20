#!/usr/bin/env bash
# Fetch and validate one pinned MagIC contribution zip.
# Usage: fetch_contribution.sh <contribution_id> <pinned_version>
# Env: ZIP_DIR, STATE_DIR, RECIPE_DIR, UA
# Writes $STATE_DIR/<id>.ok (one plan line) or $STATE_DIR/<id>.rejected.
set -uo pipefail

cid="$1"
version="${2:-}"
zip="$ZIP_DIR/$cid.zip"
ok="$STATE_DIR/$cid.ok"
rej="$STATE_DIR/$cid.rejected"
api="https://api.earthref.org/v1/MagIC/download"

if [ -s "$zip" ] && [ -s "$ok" ]; then
  exit 0
fi
rm -f "$rej"

fetch() {
  local url="$1"
  local code
  rm -f "$zip.part"
  code="$(curl --silent --show-error --location \
    --retry 6 --retry-delay 5 --retry-all-errors \
    --connect-timeout 30 --max-time 900 --speed-limit 512 --speed-time 120 \
    --max-filesize 400000000 \
    --user-agent "$UA" --output "$zip.part" --write-out '%{http_code}' "$url")" || code="curl_error"
  echo "$code"
}

# Server-side overload shows up as bursts of HTTP 5xx or as truncated/non-zip
# 200 payloads; both are retried here with a growing backoff (curl's own
# --retry only spans ~30 s) before the id is declared a transport failure.
MAX_ATTEMPTS="${MAGIC_MAX_ATTEMPTS:-6}"
for variant in latest all; do
  if [ "$variant" = latest ]; then
    url="$api?id=$cid&only_latest=true"
  else
    url="$api?id=$cid"
  fi
  attempt=1
  while :; do
    code="$(fetch "$url")"
    rc=0
    if [ "$code" = "200" ]; then
      line="$(python3 -I "$RECIPE_DIR/scripts/check_zip.py" "$zip.part" "$cid" "$version")"
      rc=$?
      [ "$rc" = 4 ] || break
      echo "id=$cid variant=$variant attempt=$attempt unreadable zip payload (retryable)" >&2
    elif [ "$code" = "204" ]; then
      break
    else
      echo "id=$cid variant=$variant attempt=$attempt http=$code (retryable)" >&2
    fi
    if [ "$attempt" -ge "$MAX_ATTEMPTS" ]; then
      break
    fi
    sleep $((attempt * 30))
    attempt=$((attempt + 1))
  done
  if [ "$code" = "204" ]; then
    echo "id=$cid variant=$variant http=204 (no public contribution)"
    printf '%s\t%s\thttp_204\n' "$cid" "$version" > "$rej"
    rm -f "$zip.part"
    exit 0
  fi
  if [ "$code" = "curl_error" ] || [ "$code" = "000" ]; then
    # Network-level failure (no HTTP answer): stop so the run can be resumed.
    echo "id=$cid variant=$variant transport_failure http=$code after $attempt attempts" >&2
    rm -f "$zip.part"
    exit 1
  fi
  if [ "$code" != "200" ] || [ "$rc" = 4 ]; then
    # The server answered but kept failing for this id (5xx gateway errors or
    # unreadable payloads) through the whole backoff window. Some ids fail
    # deterministically (zip generation times out server-side), so the id is
    # recorded as unavailable; download.sh caps these at 2% of the pinned
    # list, and every re-run retries them because rejections are cleared.
    echo "id=$cid variant=$variant persistent_server_failure http=$code check_rc=$rc after $attempt attempts; recorded unavailable" >&2
    printf '%s\t%s\tunavailable_http_%s_rc%s\n' "$cid" "$version" "$code" "$rc" > "$rej"
    rm -f "$zip.part"
    exit 0
  fi
  if [ "$rc" = 0 ]; then
    mv "$zip.part" "$zip"
    bytes="$(stat -c %s "$zip")"
    printf '%s\t%s\t%s\t%s\t%s\t%s\n' "$cid" "$version" "$variant" "$bytes" "$line" "$url" > "$ok.tmp"
    mv "$ok.tmp" "$ok"
    echo "id=$cid variant=$variant zip_bytes=$bytes ok"
    exit 0
  fi
  if [ "$rc" = 3 ] && [ "$variant" = latest ]; then
    echo "id=$cid pinned member absent from only_latest zip; retrying with all versions"
    continue
  fi
  echo "id=$cid variant=$variant semantic_rejection rc=$rc"
  printf '%s\t%s\tinvalid_payload_rc%s\n' "$cid" "$version" "$rc" > "$rej"
  rm -f "$zip.part"
  exit 0
done
