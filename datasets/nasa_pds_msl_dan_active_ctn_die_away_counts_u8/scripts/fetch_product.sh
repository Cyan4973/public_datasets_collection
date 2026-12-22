#!/usr/bin/env bash
# Fetch one pinned DAN active product (.lbl + .dat). Called by download.sh via
# xargs with one sources.tsv line (tab-separated) as $1. Requires DOWNLOAD_DIR,
# BASE and UA in the environment. Idempotent: files already matching the
# pinned MD5 (and size for .dat) are kept.
set -euo pipefail
IFS=$'\t' read -r sol rel_dir product dat_bytes dat_md5 lbl_md5 <<< "$1"
case "$rel_dir" in data/sol[0-9][0-9][0-9][0-9][0-9]) ;; *) echo "FATAL: bad rel_dir $rel_dir" >&2; exit 1 ;; esac
case "$product" in dn[ab]_[0-9]*eac[0-9]*_______m1) ;; *) echo "FATAL: bad product $product" >&2; exit 1 ;; esac
dir="$DOWNLOAD_DIR/$rel_dir"
mkdir -p "$dir"
fsize() { stat -c %s "$1" 2>/dev/null || echo 0; }
fmd5() { md5sum "$1" | cut -d' ' -f1; }

fetch() {  # fetch <ext> <md5> <bytes or empty>
  local ext="$1" md5="$2" bytes="$3" out part attempt
  out="$dir/$product.$ext"
  part="$out.part"
  if [ -f "$out" ] && { [ -z "$bytes" ] || [ "$(fsize "$out")" = "$bytes" ]; } && [ "$(fmd5 "$out")" = "$md5" ]; then
    return 0
  fi
  rm -f "$out"
  if [ -n "$bytes" ] && [ "$(fsize "$part")" -gt "$bytes" ]; then rm -f "$part"; fi
  for attempt in 1 2 3 4 5 6; do
    if [ -n "$bytes" ] && [ "$(fsize "$part")" = "$bytes" ]; then break; fi
    if curl --fail --silent --show-error --location --retry 10 --retry-delay 5 --retry-all-errors \
        --speed-limit 1024 --speed-time 120 --user-agent "$UA" \
        --continue-at - --output "$part" "$BASE/$rel_dir/$product.$ext" < /dev/null; then
      break
    fi
    echo "retry $product.$ext attempt=$attempt have=$(fsize "$part")" >&2
    rm -f "$part"
    sleep $((attempt * 10))
  done
  if [ -n "$bytes" ] && [ "$(fsize "$part")" != "$bytes" ]; then
    echo "FATAL: $product.$ext is $(fsize "$part") bytes, pinned $bytes" >&2
    rm -f "$part"
    exit 1
  fi
  if [ "$(fmd5 "$part")" != "$md5" ]; then
    echo "FATAL: $product.$ext MD5 $(fmd5 "$part") differs from the pin $md5" >&2
    rm -f "$part"
    exit 1
  fi
  mv "$part" "$out"
  echo "fetched sol=$sol $product.$ext"
}

fetch lbl "$lbl_md5" ""
fetch dat "$dat_md5" "$dat_bytes"
