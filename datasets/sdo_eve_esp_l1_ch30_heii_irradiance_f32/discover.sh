#!/usr/bin/env bash
# Documents how files.tsv was resolved (metadata only; no data downloads).
#
# Selection rule (fixed before looking at any data): the ESP Level 1 v008 file
# of the 15th of every month from 2010-05 (first full month of ESP L1, which
# starts 2010-120) to 2026-11.  If a 15th is missing, or its file is not of
# the current (2025 reprocessing) product generation, the nearest available
# day of the same month is used (earlier day first on ties).
#
# Product generation: LASP reprocessed ESP L1 v008 in June 2025 (FITS DATE
# 2025-06-07 onward) into a 126-byte-row BINTABLE with EXTNAME 'ESP_L1',
# integer FILTER and TUNITn cards.  A few files of the older generation
# (FITS DATE 2023-10-06, 128-byte rows, EXTNAME 'ESP', float FILTER, no TUNIT
# cards, possibly older calibration) were never rewritten and remain in the
# archive under the same _008 name, e.g. esp_L1_2022256/2022258.  A
# candidate is accepted only if its first 64 KiB (one range GET) decompress
# to a BINTABLE header with NAXIS1 = 126 and EXTNAME = 'ESP_L1'.  In the
# 2026-12-21 listing this replaces exactly one 15th: 2022-09-15
# (esp_L1_2022258_008, old generation) -> 2022-09-14 (esp_L1_2022257_008).
#
# For every selected file the year directory listing must contain exactly one
# esp_L1_YYYYDDD_*.fit.gz entry whose version is 008, and an HTTP HEAD pins
# its Content-Length and Last-Modified.
#
# Usage: bash discover.sh > files.tsv   (writes nothing else)
# The committed files.tsv adds a sha256 column, filled for the three files
# fetched during probing (2010-05-15, 2014-03-15, 2026-11-15) and '-' (not
# pinned) for the rest; download.sh records observed hashes of all files.
set -euo pipefail

BASE_URL="https://lasp.colorado.edu/eve/data_access/eve_data/products/level1/esp"
UA="openzl-public-datasets-sdo-eve-esp/1.0"
TMP="$(mktemp -d /tmp/esp_discover.XXXXXX)"
trap 'rm -rf "$TMP"' EXIT

for y in $(seq 2010 2026); do
  curl --fail --silent --show-error --location --max-time 120 --retry 8 --retry-delay 15 \
    --user-agent "$UA" "$BASE_URL/$y/" -o "$TMP/$y.html"
  sleep 2   # LASP answers HTTP 429 to rapid request bursts
done

python3 -I - "$TMP" <<'PY' > "$TMP/selection.tsv"
import datetime, os, re, sys
tmp = sys.argv[1]
avail = {}
for y in range(2010, 2027):
    html = open(os.path.join(tmp, f"{y}.html"), encoding="utf-8").read()
    for name in sorted(set(re.findall(r'href="(esp_L1_(\d{4})(\d{3})_(\d{3})\.fit\.gz)"', html))):
        fn, yy, ddd, ver = name
        day = datetime.date(int(yy), 1, 1) + datetime.timedelta(days=int(ddd) - 1)
        avail.setdefault(day, []).append((fn, ver))
months = []
y, m = 2010, 5
while (y, m) <= (2026, 11):
    months.append((y, m))
    m += 1
    if m == 13:
        y, m = y + 1, 1
for y, m in months:
    target = datetime.date(y, m, 15)
    n = 0
    for delta in range(0, 16):
        pair = (target,) if delta == 0 else (target - datetime.timedelta(days=delta),
                                             target + datetime.timedelta(days=delta))
        for cand in pair:
            if cand.month != m or cand not in avail:
                continue
            entries = avail[cand]
            if len(entries) != 1 or entries[0][1] != "008":
                sys.exit(f"unexpected versions for {cand}: {entries}")
            print(f"{y}-{m:02d}\t{cand.isoformat()}\t{cand.year}\t{entries[0][0]}")
            n += 1
    if n == 0:
        sys.exit(f"no file for {y}-{m:02d}")
PY

printf 'date\tyear\tfilename\tsize_bytes\tlast_modified\n'
done_month=""
while IFS=$'\t' read -r month date year fn; do
  [ "$month" = "$done_month" ] && continue
  url="$BASE_URL/$year/$fn"
  curl --fail --silent --show-error --location --max-time 60 --retry 8 --retry-delay 15 \
    --user-agent "$UA" --range 0-65535 -o "$TMP/head.gz" "$url"
  gen="$(python3 -I - "$TMP/head.gz" <<'PY'
import sys, zlib
d = zlib.decompressobj(31).decompress(open(sys.argv[1], "rb").read())
end = d.find(b"END     ", 2880)
h = d[2880:end]
c = {}
for j in range(0, len(h), 80):
    if h[j + 8:j + 10] == b"= ":
        c[h[j:j + 8].decode().strip()] = h[j + 10:j + 80].decode("latin-1").split("/")[0].strip().strip("'").strip()
print("current" if end > 0 and c.get("NAXIS1") == "126" and c.get("EXTNAME") == "ESP_L1" else
      f"old NAXIS1={c.get('NAXIS1')} EXTNAME={c.get('EXTNAME')}")
PY
)"
  sleep 2   # LASP answers HTTP 429 to rapid request bursts
  if [ "$gen" != "current" ]; then
    echo "skip $fn ($gen)" >&2
    continue
  fi
  hdr="$(curl --fail --silent --show-error --location --head --max-time 60 --retry 8 --retry-delay 15 \
    --user-agent "$UA" "$url" | tr -d '\r')"
  size="$(printf '%s\n' "$hdr" | awk -F': ' 'tolower($1)=="content-length" {v=$2} END {print v}')"
  lm="$(printf '%s\n' "$hdr" | awk -F': ' 'tolower($1)=="last-modified" {v=$2} END {print v}')"
  if ! [[ "$size" =~ ^[0-9]+$ ]] || [ "$size" -lt 1000000 ]; then
    echo "bad size for $fn: '$size'" >&2
    exit 1
  fi
  printf '%s\t%s\t%s\t%s\t%s\n' "$date" "$year" "$fn" "$size" "$lm"
  done_month="$month"
  sleep 2
done < "$TMP/selection.tsv"
