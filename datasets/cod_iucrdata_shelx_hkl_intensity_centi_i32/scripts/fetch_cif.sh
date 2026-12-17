#!/usr/bin/env bash
# Fetch one COD CIF with pacing, retries and exponential backoff.
# Usage: fetch_cif.sh <cod_id>   (env: CIF_DIR, STATE_DIR, UA, MIN_DELAY)
set -u   # no pipefail: 'head | grep -q' must not fail on SIGPIPE

id="$1"
[[ "$id" =~ ^[0-9]{7}$ ]] || { echo "bad id: $id" >&2; exit 2; }
target="$CIF_DIR/$id.cif"
url="https://www.crystallography.net/cod/$id.cif"

valid_cif() {
  local f="$1"
  [[ -s "$f" ]] || return 1
  head -c 2 "$f" | grep -q '^#' || return 1
  head -n 8 "$f" | grep -Eq "^#\\\$URL: svn://www\\.crystallography\\.net/cod/cif/[0-9/]+/$id\\.cif \\\$" || return 1
  grep -q -m1 "^data_$id[[:space:]]*\$" "$f" || return 1
  # reject HTML error pages served with HTTP 200
  head -c 4096 "$f" | grep -qi '<html' && return 1
  # a complete CIF text file ends with a newline
  tail -c 1 "$f" | od -An -tx1 | grep -q '0a' || return 1
  return 0
}

if valid_cif "$target"; then
  echo "cache_hit id=$id bytes=$(stat -c %s "$target")"
  exit 0
fi

n404=0
for attempt in 1 2 3 4 5 6 7 8 9 10; do
  sleep "${MIN_DELAY:-1}"
  rm -f "$target.part"
  code="$(curl --globoff --silent --show-error --location \
    --connect-timeout 30 --max-time 3600 \
    --speed-limit 1024 --speed-time 120 \
    --user-agent "$UA" --output "$target.part" \
    --write-out '%{http_code}' "$url" 2>>"$STATE_DIR/curl_errors.log")"
  rc=$?
  if [[ $rc -eq 0 && "$code" == "200" ]]; then
    if valid_cif "$target.part"; then
      mv "$target.part" "$target"
      echo "fetched id=$id bytes=$(stat -c %s "$target") attempt=$attempt"
      exit 0
    fi
    echo "invalid_payload id=$id attempt=$attempt" >&2
  elif [[ $rc -eq 0 && "$code" == "404" ]]; then
    n404=$((n404 + 1))
    if [[ $n404 -ge 3 ]]; then
      rm -f "$target.part"
      echo "$id" >> "$STATE_DIR/unavailable_404.txt"
      echo "unavailable id=$id http=404"
      exit 0
    fi
  else
    echo "retry id=$id attempt=$attempt curl_rc=$rc http=$code" >&2
  fi
  backoff=$(( 5 * (1 << (attempt - 1)) ))
  (( backoff > 300 )) && backoff=300
  sleep "$backoff"
done
rm -f "$target.part"
echo "$id" >> "$STATE_DIR/failed.txt"
echo "FAILED id=$id after retries" >&2
exit 0
