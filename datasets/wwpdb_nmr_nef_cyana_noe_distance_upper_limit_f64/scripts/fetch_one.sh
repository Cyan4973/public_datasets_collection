#!/usr/bin/env bash
# NEF_DIR=... fetch_one.sh <pdb_id> <url> <approx_size>
# Prints one TSV status line: pdb_id status bytes sha256 note
set -uo pipefail
pdb_id="$1"; url="$2"; approx="$3"; nef_dir="${NEF_DIR:?}"
target="$nef_dir/${pdb_id}_nmr-data.nef.gz"
UA="openzl-public-datasets-wwpdb-nmr-nef/1.0"

validate() {
  # gzip integrity + NEF header signature in the decompressed head.
  # The head is captured into a variable instead of piped to `grep -q`: under
  # pipefail, grep -q exiting early SIGPIPEs head and spuriously fails small
  # files (observed on 46 ~1 KB entries in the first run).
  # Signature: a STAR `data_` block header plus a `_nef_*.sf_category` tag.
  # The _nef_nmr_meta_data saveframe is NOT required: some wwPDB files (e.g.
  # 7l98, 9m8x) start directly with save_assembly / _nef_molecular_system.
  gzip -t "$1" 2>/dev/null || return 1
  local hdr
  hdr="$(gzip -dc "$1" 2>/dev/null | head -c 8192 | tr -d '\000' || true)"
  [[ "$hdr" =~ (^|$'\n')[[:space:]]*data_[^[:space:]]+ ]] || return 1
  [[ "$hdr" =~ _nef_[a-z_]+\.sf_category ]] || return 1
  return 0
}

if [ -s "$target" ] && validate "$target"; then
  note="cache_hit"
else
  rm -f "$target"
  code=""
  for attempt in 1 2 3 4 5; do
    rm -f "$target.part"
    code="$(curl -sS -L --retry 5 --retry-delay 5 --retry-connrefused \
      --speed-limit 1024 --speed-time 120 -A "$UA" \
      -w '%{http_code}' -o "$target.part" "$url" 2>/dev/null)" || true
    if [ "$code" = "200" ] || [ "$code" = "206" ]; then break; fi
    if [ "$code" = "403" ] || [ "$code" = "404" ] || [ "$code" = "410" ]; then break; fi
    sleep $((attempt * 3))
  done
  if [ "$code" = "403" ] || [ "$code" = "404" ] || [ "$code" = "410" ]; then
    rm -f "$target.part"
    printf '%s\tmissing\t0\t-\thttp_%s\n' "$pdb_id" "$code"; exit 0
  fi
  if [ "$code" != "200" ] && [ "$code" != "206" ]; then
    printf '%s\terror\t0\t-\thttp_%s\n' "$pdb_id" "${code:-none}"; exit 0
  fi
  if ! validate "$target.part"; then
    rm -f "$target.part"
    printf '%s\tinvalid\t0\t-\tnot_gzip_nef\n' "$pdb_id"; exit 0
  fi
  mv "$target.part" "$target"
  note="fetched"
fi
bytes="$(stat -c %s "$target")"
sha="$(sha256sum "$target" | cut -d' ' -f1)"
tol=$(( approx / 50 )); [ "$tol" -lt 128 ] && tol=128
diff=$(( bytes - approx )); [ "$diff" -lt 0 ] && diff=$(( -diff ))
[ "$diff" -gt "$tol" ] && note="$note;size_differs_from_listing(listed~$approx)"
printf '%s\tok\t%s\t%s\t%s\n' "$pdb_id" "$bytes" "$sha" "$note"
