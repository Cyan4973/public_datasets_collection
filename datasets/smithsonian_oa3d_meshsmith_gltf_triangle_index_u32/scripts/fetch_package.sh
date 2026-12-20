#!/usr/bin/env bash
# fetch_package.sh <uuid> <gltf_name> <gltf_etag> <gltf_size> <svx_etag> <svx_size>
#                  <bin_name> <bin_etag> <bin_size> <index_offset> <index_length>
# Fetches one pinned package: the .gltf JSON, scene.svx.json, and ONE HTTP
# range GET of the uint32 index bufferView inside the shared .bin. Never the
# whole .bin. Env: OA_DL (download dir), OA_BASE (bucket URL), OA_UA.
set -euo pipefail
uuid="$1" gltf="$2" gltf_etag="$3" gltf_size="$4" svx_etag="$5" svx_size="$6"
bin="$7" bin_etag="$8" bin_size="$9" off="${10}" len="${11}"
dir="$OA_DL/packages/$uuid"
mkdir -p "$dir"
[[ -f "$dir/ok" ]] && exit 0

md5_ok() { [[ -f "$1" ]] && [[ "$(stat -c %s "$1")" == "$2" ]] && [[ "$(md5sum "$1" | cut -d' ' -f1)" == "$3" ]]; }

get_small() {  # key target size md5
  local key="$1" target="$2" size="$3" md5="$4" attempt
  md5_ok "$target" "$size" "$md5" && return 0
  for attempt in 1 2 3 4 5; do
    curl -fsS --retry 5 --retry-delay 3 --max-time 120 --user-agent "$OA_UA" -o "$target.part" "$OA_BASE/$key" || true
    if md5_ok "$target.part" "$size" "$md5"; then mv "$target.part" "$target"; return 0; fi
    rm -f "$target.part"; sleep $((3 * attempt))
  done
  echo "$uuid: $key does not match pinned size/ETag ($size/$md5)" >&2
  return 1
}

get_small "3d/$uuid/$gltf" "$dir/$gltf" "$gltf_size" "$gltf_etag"
get_small "3d/$uuid/scene.svx.json" "$dir/scene.svx.json" "$svx_size" "$svx_etag"

end=$((off + len - 1))
span="$dir/index_span.bin"
for attempt in 1 2 3 4 5; do
  rm -f "$span.part" "$dir/span.hdr"
  if curl -fsS --retry 5 --retry-delay 3 --speed-limit 1024 --speed-time 120 --user-agent "$OA_UA" \
       -r "$off-$end" -D "$dir/span.hdr" -o "$span.part" "$OA_BASE/3d/$uuid/$bin"; then
    hdr="$(tr -d '\r' < "$dir/span.hdr")"
    status="$(printf '%s\n' "$hdr" | awk 'toupper($1) ~ /^HTTP/ {s=$2} END {print s}')"
    crange="$(printf '%s\n' "$hdr" | awk 'tolower($1)=="content-range:" {print $2" "$3}' | tail -1)"
    etag="$(printf '%s\n' "$hdr" | awk 'tolower($1)=="etag:" {print $2}' | tail -1 | tr -d '"')"
    if [[ "$status" == 206 && "$crange" == "bytes $off-$end/$bin_size" && "$etag" == "$bin_etag" \
          && "$(stat -c %s "$span.part")" == "$len" ]]; then
      mv "$span.part" "$span"
      printf '%s\t%s\t%s\t%s\n' "$uuid" "$bin_etag" "$crange" "$(sha256sum "$span" | cut -d' ' -f1)" > "$dir/ok"
      rm -f "$dir/span.hdr"
      exit 0
    fi
    echo "$uuid: range response mismatch status=$status range='$crange' etag=$etag (want 206, bytes $off-$end/$bin_size, $bin_etag)" >&2
  fi
  sleep $((5 * attempt))
done
echo "$uuid: unable to fetch index span of $bin" >&2
exit 1
