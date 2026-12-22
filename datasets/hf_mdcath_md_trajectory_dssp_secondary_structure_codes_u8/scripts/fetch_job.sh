#!/usr/bin/env bash
# One range job for download.sh (run in parallel through xargs).
# Arguments: kind domain start end(inclusive) path file_size lfs_sha256 sha256
# Environment (exported by download.sh): PY RESOLVE UA RESULTS
# Appends one line to $RESULTS: "ok <kind> <bytes>", "reject <kind> <reason>"
# or "fatal <kind> <reason>" (semantically invalid references).
set -uo pipefail

kind="$1" domain="$2" start="$3" end="$4" path="$5" file_size="$6" etag="$7" sha="$8"
url="$RESOLVE/data/mdcath_dataset_$domain.h5"
want=$((end - start + 1))
piece="$path.piece"
headers="$path.headers"
mkdir -p "$(dirname "$path")"
rm -f "$piece" "$headers"

# --max-filesize aborts at once if a server ignores the Range header and
# announces the whole file (status 200) instead of the span.  curl applies it
# to every hop, including the ~1 KB body of the HF 302 redirect, so allow a
# 1 MiB margin over the requested span.
if ! curl --fail --silent --show-error --location --globoff \
    --retry 10 --retry-delay 5 --retry-all-errors --connect-timeout 30 \
    --speed-limit 1024 --speed-time 120 --user-agent "$UA" \
    --range "$start-$end" --max-filesize "$((want + 1048576))" \
    --dump-header "$headers" --output "$piece" "$url"; then
  echo "reject $kind curl_failed $domain $start-$end" >> "$RESULTS"
  rm -f "$piece" "$headers"
  exit 0
fi
if ! python3 -I "$PY" check-piece --headers "$headers" --body "$piece" \
    --start "$start" --end "$end" --size "$file_size" --etag "$etag" > /dev/null; then
  echo "reject $kind bad_response $domain $start-$end" >> "$RESULTS"
  rm -f "$piece" "$headers"
  exit 0
fi
rc=0
python3 -I "$PY" finish-piece --kind "$kind" --body "$piece" --out "$path" \
  --bytes "$want" --sha256 "$sha" || rc=$?
if [ "$rc" = 0 ]; then
  echo "ok $kind $want" >> "$RESULTS"
elif [ "$rc" = 2 ]; then
  echo "fatal $kind invalid_references $domain $start-$end" >> "$RESULTS"
else
  echo "reject $kind bad_piece $domain $start-$end" >> "$RESULTS"
fi
rm -f "$piece" "$headers"
exit 0
