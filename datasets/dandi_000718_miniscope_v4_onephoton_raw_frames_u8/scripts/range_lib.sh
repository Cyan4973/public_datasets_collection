# shellcheck shell=bash
# curl helpers shared by download.sh (sourced, not executed).
# All network I/O of the recipe goes through these two functions.
# Adapted from the accepted dandi_000559_moseq_processed_depth_video_mm_u8
# recipe (itself from dandi_002050 / dandi_001461): USER_AGENT, comments and
# the URL scheme (API download URL with -L instead of the S3 blob URL) changed.

USER_AGENT="openzl-public-datasets-dandi-000718-miniscope-frames/1.0"

die() {
  echo "ERROR: $*" >&2
  exit 1
}

# fetch_small URL OUTPUT MAX_BYTES
# Small JSON metadata; always refreshed so license/asset checks see the live API.
fetch_small() {
  local url="$1" output="$2" cap="$3"
  mkdir -p "$(dirname "$output")"
  rm -f "$output.part"
  curl --fail --silent --show-error --location \
    --retry 5 --retry-delay 3 --retry-all-errors \
    --max-time 300 --max-filesize "$cap" \
    --user-agent "$USER_AGENT" --output "$output.part" "$url" < /dev/null
  mv "$output.part" "$output"
  echo "fetched url=$url bytes=$(stat -c %s "$output")"
}

# fetch_range URL START END OUTPUT TOTAL ETAG
# One exact byte range of a pinned DANDI asset. URL is the asset's API download
# endpoint (https://api.dandiarchive.org/api/assets/<id>/download/); curl -L
# follows its 302 to a freshly presigned S3 URL on every call, so no expiring
# URL is ever cached. The final response must be a 206 whose Content-Range is
# exactly START-END/TOTAL and whose ETag is the pinned DANDI etag of the whole
# object, so every range provably comes from the same immutable blob.
# Existing complete files are kept (re-runs resume at range granularity).
# A transport failure is retried up to 4 times (a range is at most ~7.2 MB
# here, so a restart costs little); a semantic mismatch is fatal.
fetch_range() {
  local url="$1" start="$2" end="$3" output="$4" total="$5" etag="$6"
  local expected=$((end - start + 1))
  if [ -f "$output" ] && [ "$(stat -c %s "$output")" = "$expected" ]; then
    return 0
  fi
  mkdir -p "$(dirname "$output")"
  local attempt=0
  while :; do
    attempt=$((attempt + 1))
    rm -f "$output.part" "$output.hdr"
    if curl --fail --silent --show-error --location \
        --retry 10 --retry-delay 5 --retry-all-errors \
        --connect-timeout 60 --speed-limit 1024 --speed-time 120 \
        --user-agent "$USER_AGENT" --range "$start-$end" \
        --dump-header "$output.hdr" --output "$output.part" "$url" < /dev/null; then
      break
    fi
    [ "$attempt" -lt 4 ] || die "range $start-$end of $url failed after $attempt attempts"
    echo "retry range start=$start attempt=$attempt"
    sleep 10
  done
  local content_range etag_seen size sha
  content_range="$(tr -d '\r' < "$output.hdr" | grep -i '^content-range:' | tail -n 1 | cut -d' ' -f2- || true)"
  etag_seen="$(tr -d '\r"' < "$output.hdr" | grep -i '^etag:' | tail -n 1 | cut -d' ' -f2- || true)"
  size="$(stat -c %s "$output.part")"
  if [ "$content_range" != "bytes $start-$end/$total" ]; then
    rm -f "$output.part"
    die "unexpected Content-Range '$content_range' for $url $start-$end (want bytes $start-$end/$total)"
  fi
  if [ "$etag_seen" != "$etag" ]; then
    rm -f "$output.part"
    die "ETag '$etag_seen' != pinned '$etag' for $url"
  fi
  if [ "$size" != "$expected" ]; then
    rm -f "$output.part"
    die "range $start-$end of $url returned $size bytes, expected $expected"
  fi
  sha="$(sha256sum "$output.part" | cut -d' ' -f1)"
  mv "$output.part" "$output"
  rm -f "$output.hdr"
  echo "range_fetched start=$start end=$end bytes=$expected sha256=$sha file=${output##*/}"
}
