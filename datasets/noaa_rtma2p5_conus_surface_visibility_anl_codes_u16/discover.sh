#!/usr/bin/env bash
# Documentation / re-pinning helper (not part of the download path; small requests only).
# For the 1st and 15th of every month 2024-01 .. 2026-12 (72 requested dates):
#   1. S3 list-type=2 listing of the date prefix; the 12z RTMA analysis object
#      rtma2p5.t12z.2dvaranl_ndfd.grb2_wexp and its .idx must both exist,
#   2. fetch the .idx (~660 B) and locate the unique 'VIS:surface:anl' line
#      (offset; length = next line's offset - offset; never a hardcoded message number),
#   3. range-GET the first 400 bytes of that message and check sections 0-6 against the
#      pinned layout (grid 3.30 2345x1597 scan 0x40, product 4.0 19/0 surface anl,
#      DRS 5.0 R=1 E=0 D=0 nbits=14, bitmap indicator 255).
# A requested date failing any step is replaced by the nearest day (-1,+1,-2,+2,-3,+3)
# that passes, and the substitution is logged on stderr and kept in the plan
# ('requested' column). Output (stdout) = scripts/plan.tsv:
#   date  requested  offset  length  msgno  sha256   (sha256 written as '-')
# scripts/plan.tsv was produced by this script on 2026-12-24, then every sha256 was
# pinned from the first download's downloads/<id>/messages.tsv. download.sh, build and
# verify reject a '-' sha256, so a fresh discover output must be re-pinned (fill column 6
# with the per-message sha256 of a checked fetch) before download.sh is run again.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PARSER="$RECIPE_DIR/scripts/rtma_vis_grib2.py"
BASE="https://noaa-rtma-pds.s3.amazonaws.com"
OBJ="rtma2p5.t12z.2dvaranl_ndfd.grb2_wexp"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

try_day() {  # yyyymmdd -> prints 'off len msgno' if usable
  local d="$1" listing off len no
  listing="$(curl -fsS --retry 5 --retry-delay 5 --max-time 60 \
    "$BASE/?list-type=2&prefix=rtma2p5.$d/$OBJ")" || return 1
  grep -q "<Key>rtma2p5.$d/$OBJ</Key>" <<<"$listing" || { echo "  $d: object not listed" >&2; return 1; }
  grep -q "<Key>rtma2p5.$d/$OBJ.idx</Key>" <<<"$listing" || { echo "  $d: idx not listed" >&2; return 1; }
  curl -fsS --retry 5 --retry-delay 5 --max-time 60 -o "$TMP/$d.idx" "$BASE/rtma2p5.$d/$OBJ.idx" || return 1
  read -r off len no < <(python3 -I "$PARSER" pick-idx "$TMP/$d.idx" "$d") || { echo "  $d: idx rejected" >&2; return 1; }
  curl -fsS --retry 5 --retry-delay 5 --max-time 60 -r "$off-$((off + 399))" -o "$TMP/$d.hdr" "$BASE/rtma2p5.$d/$OBJ" || return 1
  if ! python3 -I -c 'import json,sys; d=json.loads(sys.stdin.read()); sys.exit(1 if d["deviations"] else 0)' \
      < <(python3 -I "$PARSER" hdr "$TMP/$d.hdr" "$d"); then
    echo "  $d: header deviates: $(python3 -I "$PARSER" hdr "$TMP/$d.hdr" "$d")" >&2; return 1
  fi
  echo "$off $len $no"
}

printf 'date\trequested\toffset\tlength\tmsgno\tsha256\n'
for y in 2024 2025 2026; do
  for m in 01 02 03 04 05 06 07 08 09 10 11 12; do
    for dd in 01 15; do
      req="$y$m$dd"
      found=""
      for delta in 0 -1 1 -2 2 -3 3; do
        d="$(date -u -d "$y-$m-$dd $delta day" +%Y%m%d)"
        if r="$(try_day "$d")"; then found="$d $r"; break; fi
      done
      [[ -n "$found" ]] || { echo "no usable day near $req" >&2; exit 1; }
      read -r d off len no <<<"$found"
      [[ "$d" == "$req" ]] || echo "SUBSTITUTED $req -> $d" >&2
      printf '%s\t%s\t%s\t%s\t%s\t-\n' "$d" "$req" "$off" "$len" "$no"
    done
  done
done
