# shellcheck shell=bash
# curl helpers shared by download.sh (sourced, not executed).
# All network I/O of the recipe goes through fetch_small and fetch_range.
# Adapted from the accepted dandi_002010_vanderhorst_mouse_gait_emg_voltage_f64 recipe (itself from
# dandi_001211 / dandi_haesemeyer / dandi_000678 / dandi_000013 / dandi_001201). Change: fetch_range now
# resumes a partial .part file with a follow-up byte range instead of restarting it, and checks the
# Content-Range of that follow-up range.

USER_AGENT="openzl-public-datasets-dandi-001044-lfp/1.0"
RANGE_LIB="${BASH_SOURCE[0]}"
export RANGE_LIB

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
# One exact byte range of a pinned S3 blob, written to OUTPUT.part and renamed when complete.
# Every response must be a 206 whose Content-Range is exactly FROM-END/TOTAL (FROM = START plus the bytes
# already in OUTPUT.part) and whose ETag is the pinned DANDI etag of the whole object, so every byte
# provably comes from the same immutable blob. A complete OUTPUT is kept on re-runs; an interrupted
# OUTPUT.part is resumed with a follow-up range (stall-bounded with --speed-limit/--speed-time, no
# --max-time).
fetch_range() {
  local url="$1" start="$2" end="$3" output="$4" total="$5" etag="$6"
  local expected=$((end - start + 1))
  if [ -f "$output" ] && [ "$(stat -c %s "$output")" = "$expected" ]; then
    return 0
  fi
  mkdir -p "$(dirname "$output")"
  rm -f "$output"
  local attempt have from content_range etag_seen size sha
  for attempt in 1 2 3 4 5 6; do
    have=0
    [ -f "$output.part" ] && have="$(stat -c %s "$output.part")"
    if [ "$have" -gt "$expected" ]; then
      rm -f "$output.part"
      have=0
    fi
    [ "$have" = "$expected" ] && break
    from=$((start + have))
    rm -f "$output.seg" "$output.hdr"
    if ! curl --fail --silent --show-error --location \
      --retry 10 --retry-delay 5 --retry-all-errors \
      --connect-timeout 60 --speed-limit 1024 --speed-time 120 \
      --user-agent "$USER_AGENT" --range "$from-$end" \
      --dump-header "$output.hdr" --output "$output.seg" "$url" < /dev/null; then
      echo "range attempt=$attempt failed for ${output##*/}; keeping $have bytes of .part" >&2
      rm -f "$output.seg" "$output.hdr"
      sleep 5
      continue
    fi
    content_range="$(tr -d '\r' < "$output.hdr" | grep -i '^content-range:' | tail -n 1 | cut -d' ' -f2- || true)"
    etag_seen="$(tr -d '\r"' < "$output.hdr" | grep -i '^etag:' | tail -n 1 | cut -d' ' -f2- || true)"
    if [ "$content_range" != "bytes $from-$end/$total" ]; then
      rm -f "$output.seg" "$output.hdr" "$output.part"
      die "unexpected Content-Range '$content_range' for $url $from-$end (want bytes $from-$end/$total)"
    fi
    if [ "$etag_seen" != "$etag" ]; then
      rm -f "$output.seg" "$output.hdr" "$output.part"
      die "ETag '$etag_seen' != pinned '$etag' for $url"
    fi
    cat "$output.seg" >> "$output.part"
    rm -f "$output.seg" "$output.hdr"
  done
  size=0
  [ -f "$output.part" ] && size="$(stat -c %s "$output.part")"
  if [ "$size" != "$expected" ]; then
    die "range $start-$end of $url has $size of $expected bytes after retries (partial kept for resume)"
  fi
  sha="$(sha256sum "$output.part" | cut -d' ' -f1)"
  mv "$output.part" "$output"
  echo "range_fetched start=$start end=$end bytes=$expected sha256=$sha file=${output##*/}"
}

# fetch_range_list LIST JOBS
# LIST holds one range per line: "URL START END OUTPUT TOTAL ETAG" (no spaces
# inside fields). Runs fetch_range on JOBS lines in parallel; any failing range
# makes xargs (and therefore download.sh under set -e) fail.
fetch_range_list() {
  local list="$1" jobs="$2"
  [ -s "$list" ] || return 0
  # shellcheck disable=SC2016
  xargs -P "$jobs" -L 1 bash -c 'source "$RANGE_LIB"; fetch_range "$@"' fetch_range_worker < "$list"
}
