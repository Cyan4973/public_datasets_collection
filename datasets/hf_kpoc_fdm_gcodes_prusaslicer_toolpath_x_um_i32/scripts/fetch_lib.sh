# Shared curl helpers for discover.sh and download.sh (sourced, not executed).
# All network I/O of this recipe goes through these functions.

FDM_SHA="1c53240754b7fa4f19caf1af0918e1e46f04caf3"
FDM_BASE="https://huggingface.co/datasets/kpoc/FDM-gcodes/resolve/$FDM_SHA"
FDM_TREE_URL="https://huggingface.co/api/datasets/kpoc/FDM-gcodes/tree/$FDM_SHA/data"
FDM_UA="openzl-public-datasets-fdm-gcodes/1.0"
FDM_META_TOTAL=191606821
FDM_FIRST_SHARD=1
FDM_LAST_SHARD=10

fdm_shard_url() {
  printf '%s/data/%s' "$FDM_BASE" "$1"
}

# fdm_curl_get URL OUT MAX_BYTES : small whole-object GET (README, API JSON).
fdm_curl_get() {
  local url="$1" out="$2" max_bytes="$3"
  rm -f "$out.part"
  curl --fail --silent --show-error --location \
    --retry 8 --retry-all-errors --retry-delay 5 --retry-max-time 1800 \
    --connect-timeout 30 --speed-limit 1024 --speed-time 120 \
    --max-filesize "$max_bytes" --user-agent "$FDM_UA" \
    --output "$out.part" "$url"
  mv "$out.part" "$out"
}

# fdm_curl_range URL START END OUT HEADERS : exact inclusive byte range
# (follows the HF -> CDN redirect). The caller validates the final 206 status,
# the Content-Range total and the body length (fdm_tool.py check-range).
fdm_curl_range() {
  local url="$1" start="$2" end="$3" out="$4" headers="$5"
  rm -f "$out.part" "$headers.part"
  curl --fail --silent --show-error --location \
    --retry 10 --retry-all-errors --retry-delay 5 --retry-max-time 1800 \
    --connect-timeout 30 --speed-limit 1024 --speed-time 120 \
    --user-agent "$FDM_UA" \
    --range "$start-$end" --dump-header "$headers.part" --output "$out.part" "$url"
  mv "$headers.part" "$headers"
  mv "$out.part" "$out"
}
