#!/usr/bin/env bash
# Fetch the fixed 2 MiB prefix (bytes 0-2097151) of one pinned ENCODE BAM and
# validate it. Usage: fetch_one.sh ACC FILE_SIZE ETAG URL OUT_DIR
set -euo pipefail
acc="$1"; size="$2"; etag="$3"; url="$4"; out="$5"
PREFIX_BYTES=2097152
UA="openzl-public-datasets/1.0 (numeric dataset collection)"
final="$out/$acc.prefix.bam"
ok="$out/$acc.ok"
if [[ -f "$final" && -f "$ok" && "$(stat -c %s "$final")" == "$PREFIX_BYTES" ]]; then
  echo "skip $acc (already validated)"; exit 0
fi
rm -f "$ok"
part="$out/$acc.prefix.bam.part"
hdr="$out/$acc.headers.txt"
for attempt in 1 2 3 4 5 6; do
  rm -f "$part" "$hdr"
  code="$(curl -sS -g -L --retry 5 --retry-delay 5 --retry-all-errors --connect-timeout 30 \
           --speed-limit 1024 --speed-time 120 -A "$UA" \
           -r "0-$((PREFIX_BYTES - 1))" -D "$hdr" -o "$part" -w '%{http_code}' "$url" || true)"
  [[ "$code" == 206 && -s "$part" ]] && break
  echo "attempt $attempt for $acc: HTTP '$code'; retrying" >&2
  sleep $((attempt * 10))
done
[[ "$code" == 206 ]] || { echo "FATAL $acc: HTTP $code (want 206)"; exit 1; }
# Proxies may prepend a CONNECT block: inspect the last response's headers.
last="$(tr -d '\r' < "$hdr" | awk '/^HTTP\//{buf=""} {buf=buf $0 "\n"} END{printf "%s", buf}')"
cr="$(printf '%s' "$last" | awk 'tolower($1)=="content-range:"{print $2" "$3}')"
got_etag="$(printf '%s' "$last" | awk 'tolower($1)=="etag:"{print $2}' | tr -d '"')"
[[ "$cr" == "bytes 0-$((PREFIX_BYTES - 1))/$size" ]] || { echo "FATAL $acc: Content-Range '$cr' (want bytes 0-$((PREFIX_BYTES - 1))/$size)"; exit 1; }
[[ "$got_etag" == "$etag" ]] || { echo "FATAL $acc: ETag '$got_etag' != pinned '$etag'"; exit 1; }
[[ "$(stat -c %s "$part")" == "$PREFIX_BYTES" ]] || { echo "FATAL $acc: got $(stat -c %s "$part") bytes"; exit 1; }
python3 -I "$(dirname "${BASH_SOURCE[0]}")/bsxm.py" check "$part" 5000 || { echo "FATAL $acc: prefix failed semantic validation"; exit 1; }
mv "$part" "$final"
rm -f "$hdr"
sha256sum "$final" | cut -d' ' -f1 > "$ok"
echo "done $acc"
