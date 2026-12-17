#!/usr/bin/env bash
# Fetch the header and the 8 pinned genomic-locus windows of ONE ENCODE BAM.
# Called by download.sh (possibly in parallel). Arguments:
#   fetch_one.sh ACC FILE_SIZE ETAG URL OUT_DIR
# Output in OUT_DIR:
#   head.bin head.json   first 256 KiB (BGZF block 0.., BAM header) and parsed facts
#   keys.tsv             bisection probes: byte offset, first-record refID, pos
#   w<locus>.bin         WINDOW_BYTES bytes starting at the locus bracket offset
#   windows.tsv          locus, target, offset, length, check-target JSON stats
#   fetched_bytes        bytes transferred for this file (probes included)
#   done.ok | excluded   completion marker, or exclusion reason (header @PG check)
set -euo pipefail
ACC="$1"; SIZE="$2"; ETAG="$3"; URL="$4"; D="$5"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PY="$RECIPE_DIR/scripts/bamtlen.py"
TARGETS="$RECIPE_DIR/targets.tsv"
UA="openzl-public-datasets/1.0 (numeric dataset collection)"
HEAD_BYTES=262144
PROBE_BYTES=49152
PROBE_RETRY_BYTES=196608
STOP_GAP=262144
WINDOW_BYTES=2097152

mkdir -p "$D"
if [[ -f "$D/done.ok" || -f "$D/excluded" ]]; then
  echo "$ACC already complete"
  exit 0
fi
[[ -f "$D/fetched_bytes" ]] || echo 0 > "$D/fetched_bytes"

# fetch_range FIRST LAST OUT: HTTP 206, Content-Range bytes FIRST-LAST/SIZE,
# the pinned S3 ETag, exact length. Retries transient failures.
fetch_range() {
  local first="$1" last="$2" out="$3" want code cr et attempt
  want=$((last - first + 1))
  for attempt in 1 2 3 4 5 6; do
    rm -f "$out.part" "$out.hdr"
    curl -sS --globoff --retry 5 --retry-delay 5 --retry-all-errors --connect-timeout 60 \
      --speed-limit 1024 --speed-time 120 --max-filesize $((want + 1024)) -A "$UA" \
      -r "$first-$last" -D "$out.hdr" -o "$out.part" "$URL" || true
    code="$(tr -d '\r' < "$out.hdr" 2>/dev/null | awk '/^HTTP\//{c=$2} END{print c}')"
    cr="$(tr -d '\r' < "$out.hdr" 2>/dev/null | awk 'tolower($1)=="content-range:"{print $2" "$3}' | tail -n 1)"
    et="$(tr -d '\r"' < "$out.hdr" 2>/dev/null | awk 'tolower($1)=="etag:"{print $2}' | tail -n 1)"
    if [[ "$code" == 206 && "$cr" == "bytes $first-$last/$SIZE" && "$et" == "$ETAG" \
          && -f "$out.part" && "$(stat -c %s "$out.part")" == "$want" ]]; then
      mv "$out.part" "$out"
      rm -f "$out.hdr"
      echo $(( $(cat "$D/fetched_bytes") + want )) > "$D/fetched_bytes"
      return 0
    fi
    echo "$ACC retry attempt=$attempt http=$code content_range='$cr' etag='$et' range=$first-$last" >&2
    sleep $((attempt * 10))
  done
  echo "FATAL: $ACC range $first-$last failed" >&2
  return 1
}

# ------------------------------------------------------------ header --
if [[ ! -s "$D/head.json" ]]; then
  fetch_range 0 $((HEAD_BYTES - 1)) "$D/head.bin"
  python3 -I "$PY" header "$D/head.bin" > "$D/head.json.part"
  mv "$D/head.json.part" "$D/head.json"
fi
reason="$(python3 -I - "$D/head.json" "$TARGETS" <<'PY'
import json, sys
h = json.load(open(sys.argv[1]))
lens = dict(zip(h["names"], h["lens"]))
bad = []
if not any("SO:coordinate" in l for l in h["hd"]):
    bad.append("not_coordinate_sorted")
star = [l for l in h["pg"] if "\tID:STAR" in l]
if not star or "\tVN:STAR_2.5.1b" not in star[0]:
    bad.append("pg_not_star_2.5.1b")
elif "--alignMatesGapMax 1000000" not in star[0] or "--alignIntronMax 1000000" not in star[0]:
    bad.append("star_gap_limits_differ")
for ln in open(sys.argv[2]).read().splitlines()[1:]:
    _, chrom, _start, ln_ = ln.split("\t")
    if lens.get(chrom) != int(ln_):
        bad.append(f"{chrom}_length")
print(",".join(bad))
PY
)"
if [[ -n "$reason" ]]; then
  echo "$reason" > "$D/excluded"
  echo "$ACC EXCLUDED: $reason"
  exit 0
fi

# ------------------------------------------------- locus windows --
touch "$D/keys.tsv"
: > "$D/windows.tsv.part"
prev_end=0
while IFS=$'\t' read -r -u 3 locus chrom start _len; do
  [[ "$locus" != locus ]] || continue
  target="$chrom:$start"
  while :; do
    read -r kind off < <(python3 -I "$PY" bisect-step "$D/head.json" "$D/keys.tsv" "$target" "$SIZE" "$STOP_GAP")
    [[ "$kind" == probe ]] || break
    fetch_range "$off" $((off + PROBE_BYTES - 1)) "$D/probe.bin"
    if ! key="$(python3 -I "$PY" probe-key "$D/probe.bin" "$D/head.json" 2>/dev/null)"; then
      last=$((off + PROBE_RETRY_BYTES - 1)); (( last < SIZE )) || last=$((SIZE - 1))
      fetch_range "$off" "$last" "$D/probe.bin"
      key="$(python3 -I "$PY" probe-key "$D/probe.bin" "$D/head.json")"
    fi
    echo "$off $key" >> "$D/keys.tsv"
    rm -f "$D/probe.bin"
  done
  [[ "$kind" == window ]] || { echo "FATAL: $ACC bisect-step output '$kind'" >&2; exit 1; }
  (( off >= prev_end )) || { echo "FATAL: $ACC locus $target window at $off overlaps previous window end $prev_end" >&2; exit 1; }
  last=$((off + WINDOW_BYTES - 1)); (( last < SIZE )) || last=$((SIZE - 1))
  w="$D/w$locus.bin"
  if [[ ! -s "$w" || "$(stat -c %s "$w")" != $((last - off + 1)) ]]; then
    fetch_range "$off" "$last" "$w"
  fi
  stats="$(python3 -I "$PY" check-target "$w" "$D/head.json" "$target" "$off")"
  printf '%s\t%s\t%s\t%s\t%s\n' "$locus" "$target" "$off" $((last - off + 1)) "$stats" >> "$D/windows.tsv.part"
  prev_end=$((last + 1))
done 3< "$TARGETS"
mv "$D/windows.tsv.part" "$D/windows.tsv"
date -Is > "$D/done.ok"
echo "$ACC ok fetched_bytes=$(cat "$D/fetched_bytes") probes=$(wc -l < "$D/keys.tsv")"
