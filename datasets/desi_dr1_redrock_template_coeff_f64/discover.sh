#!/usr/bin/env bash
# Documents how pinned_healpix.tsv was resolved (run once at authoring time;
# download.sh does not call it). Lists every healpix group directory of the
# DESI DR1 iron main/dark healpix tree, collects all healpix directories, and
# picks TARGET evenly spaced entries from the globally sorted healpix list.
# Output: TSV (healpix, group) written to $OUT (default ./pinned_healpix.tsv).
set -euo pipefail
BASE="https://data.desi.lbl.gov/public/dr1/spectro/redux/iron/healpix/main/dark"
UA="openzl-public-datasets-desi-dr1-redrock/1.0"
TARGET="${TARGET:-2000}"
OUT="${OUT:-pinned_healpix.tsv}"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

curl -fsS --retry 5 --retry-delay 3 --max-time 120 --user-agent "$UA" "$BASE/" -o "$WORK/top.html"
grep -o 'href="[0-9]*/"' "$WORK/top.html" | sed 's/href="\([0-9]*\)\/"/\1/' | sort -n > "$WORK/groups.txt"
echo "groups=$(wc -l < "$WORK/groups.txt")" >&2
: > "$WORK/all.tsv"
while read -r g; do
  curl -fsS --retry 5 --retry-delay 3 --max-time 120 --user-agent "$UA" "$BASE/$g/" -o "$WORK/g.html"
  grep -o 'href="[0-9]*/"' "$WORK/g.html" | sed 's/href="\([0-9]*\)\/"/\1/' \
    | awk -v g="$g" '{ if (int($1/100) != g) { print "bad healpix " $1 " in group " g > "/dev/stderr"; exit 1 } print $1 "\t" g }' >> "$WORK/all.tsv"
  sleep 0.2
done < "$WORK/groups.txt"
sort -n -k1,1 "$WORK/all.tsv" > "$WORK/sorted.tsv"
n="$(wc -l < "$WORK/sorted.tsv")"
echo "healpix_total=$n target=$TARGET" >&2
{
  printf 'healpix\tgroup\n'
  awk -v n="$n" -v t="$TARGET" 'BEGIN{ for (i = 0; i < t; i++) want[int(i * n / t) + 1] = 1 } (NR in want)' "$WORK/sorted.tsv"
} > "$OUT"
echo "selected=$(($(wc -l < "$OUT") - 1)) groups_covered=$(awk -F'\t' 'NR>1{print $2}' "$OUT" | sort -u | wc -l)" >&2
