#!/usr/bin/env bash
# Download, for each of the 14 NIST mds2-2553 'time series/<site>.tar.gz'
# archives, only the leading byte range that holds the complete FIRST tar
# member (one daily sensor CSV), plus README.txt and the PDR record.
#
# The archives are 0.01-20 GB; tar members are only reachable by streaming the
# gzip from byte 0, so we fetch fixed 8 MiB ranges (HTTP 206 required) and
# append them until scripts/spectrum.py check-prefix confirms that the first
# member, its zero padding and the next 512-byte tar header all decompress.
# The resulting prefix length is therefore a deterministic multiple of 8 MiB
# (or the whole archive, if smaller). Resume granularity is one chunk: an
# interrupted chunk is re-fetched, completed chunks are kept.
# Once pinned in pins.tsv, prefix length and SHA-256 are enforced.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nist_mds2_2553_spectrum_occupancy_band_power_mw_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BASE_URL="https://data.nist.gov/od/ds/ark:/88434/mds2-2553"
RMM_URL="https://data.nist.gov/rmm/records?@id=ark:/88434/mds2-2553"
UA="openzl-public-datasets-nist-mds2-2553/1.0"
PINS="$RECIPE_DIR/pins.tsv"
SPECTRUM="$RECIPE_DIR/scripts/spectrum.py"
CHUNK=8388608
README_SIZE=7287
README_SHA="450d07d7654973bc86654be743e7ee27af982ea6fa5330ccd5846be4026a39aa"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

python3 -I "$SPECTRUM" selftest

# 1) PDR record: identity, version, public access, license, archive sizes/hashes.
record="$DOWNLOAD_DIR/pdr_record.json"
rm -f "$record.part"
curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors \
  --max-time 120 --max-filesize 20000000 --user-agent "$UA" \
  --header "Accept: application/json" --output "$record.part" "$RMM_URL"
mv "$record.part" "$record"
python3 -I - "$record" "$PINS" "$README_SIZE" "$README_SHA" <<'PY'
import json, sys
rec = json.load(open(sys.argv[1], encoding="utf-8"))
items = rec.get("ResultData") or []
if len(items) != 1:
    raise SystemExit(f"expected one PDR record, found {len(items)}")
r = items[0]
if "mds2-2553" not in str(r.get("@id", "")) + str(r.get("ediid", "")) + str(r.get("doi", "")):
    raise SystemExit(f"unexpected record {r.get('@id')!r}")
if "spectrum occupancy" not in str(r.get("title", "")).lower():
    raise SystemExit(f"unexpected title {r.get('title')!r}")
for k, v in (("accessLevel", "public"), ("license", "https://www.nist.gov/open/license"), ("version", "1.0.0")):
    if r.get(k) != v:
        raise SystemExit(f"PDR {k} changed: {r.get(k)!r}")
comps = {c.get("filepath"): c for c in r.get("components", []) if c.get("filepath")}
c = comps.get("README.txt") or {}
if int(c.get("size", -1)) != int(sys.argv[3]) or (c.get("checksum") or {}).get("hash") != sys.argv[4]:
    raise SystemExit("README.txt size/checksum changed in PDR record")
n = 0
for line in open(sys.argv[2], encoding="utf-8"):
    if line.startswith("#") or not line.strip():
        continue
    site, asize, asha = line.rstrip("\n").split("\t")[:3]
    c = comps.get(f"time series/{site}.tar.gz")
    if c is None:
        raise SystemExit(f"time series/{site}.tar.gz missing from PDR record")
    if int(c.get("size", -1)) != int(asize) or (c.get("checksum") or {}).get("hash") != asha:
        raise SystemExit(f"time series/{site}.tar.gz size/checksum changed: {c.get('size')} {c.get('checksum')}")
    n += 1
if n != 14:
    raise SystemExit(f"pins.tsv lists {n} sites, expected 14")
print(f"pdr_record_ok version=1.0.0 license={r['license']} archives={n}")
PY

# 2) README.txt (whole file, pinned) and semantic check of the documented layout.
readme="$DOWNLOAD_DIR/README.txt"
if ! { [ -f "$readme" ] && printf '%s  %s\n' "$README_SHA" "$readme" | sha256sum --check --status; }; then
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors \
    --max-time 120 --max-filesize 100000 --user-agent "$UA" --output "$readme.part" "$BASE_URL/README.txt"
  printf '%s  %s\n' "$README_SHA" "$readme.part" | sha256sum --check --status \
    || { echo "FATAL: README.txt SHA-256 mismatch" >&2; rm -f "$readme.part"; exit 1; }
  mv "$readme.part" "$readme"
fi
grep -q "Average power recorded during the time bin specified by the column label (decimal, in mW)" "$readme" \
  || { echo "FATAL: README no longer documents the mW power columns" >&2; exit 1; }
grep -q "corrected with an offset calibration (in dB) to give power at the input (in mW), but not corrected to remove noise" "$readme" \
  || { echo "FATAL: README no longer documents the raw (non-denoised) time series" >&2; exit 1; }

# 3) Leading ranges of each site archive.
fetch_chunk() {  # url start end out
  local url="$1" start="$2" end="$3" out="$4" want=$(( $3 - $2 + 1 )) attempt code got
  for attempt in 1 2 3 4 5 6; do
    rm -f "$out"
    code="$(curl --fail --location --silent --show-error \
      --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 --max-filesize "$want" \
      --user-agent "$UA" --range "$start-$end" --output "$out" \
      --write-out '%{http_code}' "$url" || true)"
    got="$(stat -c %s "$out" 2>/dev/null || echo 0)"
    if [ "$code" = "206" ] && [ "$got" = "$want" ]; then
      return 0
    fi
    echo "chunk $start-$end attempt $attempt: http=$code bytes=$got/$want; retrying" >&2
    sleep $(( attempt * 10 ))
  done
  rm -f "$out"
  echo "FATAL: could not fetch bytes $start-$end of $url" >&2
  return 1
}

while IFS=$'\t' read -r -u 3 site asize asha mname msize pbytes psha msha; do
  case "$site" in \#*|"") continue ;; esac
  url="$BASE_URL/time%20series/$site.tar.gz"
  out="$DOWNLOAD_DIR/$site.prefix.tar.gz"
  # hard ceiling: compression ratio is ~5x; refuse to go below 2.5x
  max_bytes=$(( ( (msize + 2048) * 2 / 5 / CHUNK + 2 ) * CHUNK ))
  [ "$max_bytes" -gt "$asize" ] && max_bytes="$asize"
  while :; do
    cur="$(stat -c %s "$out" 2>/dev/null || echo 0)"
    if [ "$cur" -gt 0 ] && [ $(( cur % CHUNK )) -ne 0 ] && [ "$cur" != "$asize" ]; then
      echo "prefix $site has non-chunk length $cur; restarting it" >&2
      rm -f "$out"; continue
    fi
    if [ "$cur" -gt 0 ]; then
      set +e
      status="$(python3 -I "$SPECTRUM" check-prefix "$out" "$mname" "$msize")"; rc=$?
      set -e
      if [ "$rc" = 0 ]; then
        echo "site=$site prefix_complete bytes=$cur $status"
        break
      elif [ "$rc" != 10 ]; then
        echo "FATAL: site $site prefix invalid: $status" >&2
        exit 1
      fi
    fi
    if [ "$pbytes" != "-" ] && [ "$cur" -ge "$pbytes" ]; then
      echo "FATAL: site $site first member not complete within pinned $pbytes bytes" >&2; exit 1
    fi
    if [ "$cur" -ge "$max_bytes" ]; then
      echo "FATAL: site $site first member not complete within $max_bytes bytes" >&2; exit 1
    fi
    end=$(( cur + CHUNK - 1 )); [ "$end" -ge "$asize" ] && end=$(( asize - 1 ))
    fetch_chunk "$url" "$cur" "$end" "$out.chunk"
    cat "$out.chunk" >> "$out"
    rm -f "$out.chunk"
  done
  cur="$(stat -c %s "$out")"
  sha="$(sha256sum "$out" | cut -d' ' -f1)"
  if [ "$pbytes" != "-" ] && { [ "$cur" != "$pbytes" ] || [ "$sha" != "$psha" ]; }; then
    echo "FATAL: site $site prefix ($cur, $sha) differs from pinned ($pbytes, $psha)" >&2; exit 1
  fi
  if [ "$cur" = "$asize" ] && [ "$sha" != "$asha" ]; then
    echo "FATAL: site $site whole-archive SHA-256 mismatch" >&2; exit 1
  fi
  echo "site=$site prefix_bytes=$cur prefix_sha256=$sha member=\"$mname\" member_size=$msize"
done 3< "$PINS"

echo "[$(date -Is)] download done dataset=$DATASET_ID total_bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
