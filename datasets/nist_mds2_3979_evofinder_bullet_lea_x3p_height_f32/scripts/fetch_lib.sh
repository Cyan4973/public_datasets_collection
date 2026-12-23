# Shared curl helpers for discover.sh and download.sh (sourced, not executed).
# All network I/O of this recipe goes through these functions.

EVO_RMM_URL="https://data.nist.gov/rmm/records?@id=ark:/88434/mds2-3979"
EVO_DS_BASE="https://data.nist.gov/od/ds/ark:/88434/mds2-3979"
EVO_UA="openzl-public-datasets-nist-mds2-3979/1.0"
EVO_TAIL_BYTES=65536
EVO_REQUEST_INTERVAL="${EVO_REQUEST_INTERVAL:-0.3}"

evo_url() {
  printf '%s/%s' "$EVO_DS_BASE" "$1"
}

# evo_curl_get URL OUT MAX_BYTES : small whole-object GET (record JSON, .sha256).
evo_curl_get() {
  local url="$1" out="$2" max_bytes="$3"
  rm -f "$out.part"
  curl --fail --silent --show-error --location \
    --retry 8 --retry-all-errors --retry-delay 5 --retry-max-time 1800 \
    --connect-timeout 30 --speed-limit 1024 --speed-time 120 \
    --max-filesize "$max_bytes" --user-agent "$EVO_UA" \
    --output "$out.part" "$url"
  mv "$out.part" "$out"
  sleep "$EVO_REQUEST_INTERVAL"
}

# evo_curl_range URL START END OUT HEADERS : exact inclusive byte range.
# data.nist.gov answers 302 to an S3 object; --location follows it and the
# caller validates the final 206 status and Content-Range total. Ranges are
# at most a few MB, so a failed attempt is simply re-requested whole.
evo_curl_range() {
  local url="$1" start="$2" end="$3" out="$4" headers="$5"
  rm -f "$out.part" "$headers.part"
  curl --fail --silent --show-error --location \
    --retry 8 --retry-all-errors --retry-delay 5 --retry-max-time 1800 \
    --connect-timeout 30 --speed-limit 1024 --speed-time 120 \
    --max-filesize "$((end - start + 1 + 1024))" --user-agent "$EVO_UA" \
    --range "$start-$end" --dump-header "$headers.part" --output "$out.part" "$url"
  mv "$headers.part" "$headers"
  mv "$out.part" "$out"
  sleep "$EVO_REQUEST_INTERVAL"
}

# evo_fetch_directory TOOL META_DIR ARCHIVE SIZE : tail + exact central directory.
evo_fetch_directory() {
  local tool="$1" meta_dir="$2" archive="$3" size="$4"
  local url cd_range cd_start cd_end
  url="$(evo_url "$archive")"
  if [ ! -s "$meta_dir/$archive.tail.bin" ] || [ ! -s "$meta_dir/$archive.tail.headers" ] \
    || ! python3 "$tool" locate --tail "$meta_dir/$archive.tail.bin" \
         --headers "$meta_dir/$archive.tail.headers" --size "$size" >/dev/null 2>&1; then
    evo_curl_range "$url" "$((size - EVO_TAIL_BYTES))" "$((size - 1))" \
      "$meta_dir/$archive.tail.bin" "$meta_dir/$archive.tail.headers"
  fi
  cd_range="$(python3 "$tool" locate --tail "$meta_dir/$archive.tail.bin" \
    --headers "$meta_dir/$archive.tail.headers" --size "$size")"
  cd_start="${cd_range%%$'\t'*}"
  cd_end="${cd_range##*$'\t'}"
  if [ -s "$meta_dir/$archive.cd.bin" ] && [ -s "$meta_dir/$archive.cd.headers" ] \
    && python3 "$tool" check-range --headers "$meta_dir/$archive.cd.headers" \
      --file "$meta_dir/$archive.cd.bin" --start "$cd_start" --end "$cd_end" --total "$size" >/dev/null 2>&1; then
    echo "cache_hit central_directory archive=$archive"
  else
    evo_curl_range "$url" "$cd_start" "$cd_end" "$meta_dir/$archive.cd.bin" "$meta_dir/$archive.cd.headers"
  fi
  python3 "$tool" check-range --headers "$meta_dir/$archive.cd.headers" \
    --file "$meta_dir/$archive.cd.bin" --start "$cd_start" --end "$cd_end" --total "$size"
}
