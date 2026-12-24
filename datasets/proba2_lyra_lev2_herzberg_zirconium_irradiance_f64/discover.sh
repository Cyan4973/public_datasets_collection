#!/usr/bin/env bash
# Documents how files.tsv was resolved (metadata only: HEAD requests and one
# 8,640-byte range GET of the FITS header per candidate; no data downloads).
#
# Selection rule (fixed before looking at any data): the LYRA Level-2
# standard file of the 15th of every 7th month, starting 2011-01 and ending
# 2026-10 (28 target months; a 7-month step visits every calendar month, so
# eclipse/occultation seasons and non-occultation seasons are both sampled).
# 2010 is excluded: commissioning-era files (e.g. 2010-03-15) are at 10 ms
# cadence (~8.6M rows/day), a different regime.
#
# A candidate day is accepted only if
#   - https://proba2.sidc.be/lyra/data/bsd/YYYY/MM/DD/lyra_YYYYMMDD-000000_lev2_std.fits
#     answers HEAD 200 with a Content-Length,
#   - its header (first 8,640 bytes) has an empty primary HDU with
#     INSTRUME 'LYRA', LEVEL '2', OBS_MODE 'standard',
#     ALGOR_V 'EDG=2.1  BSDG=1.0' (the single calibration generation seen on
#     every probed day 2011..2026), and a BINTABLE 'IRRAD LEVEL 2' with
#     NAXIS1 45, TFIELDS 6, PCOUNT 0, GCOUNT 1,
#   - 1,500,000 <= NAXIS2 <= 1,728,000 (the 50 ms lattice holds at most
#     86400/0.05 = 1,728,000 rows; the floor rejects days with long outages),
#   - Content-Length equals the padded size of exactly header + NAXIS2*45.
# Otherwise the nearest day of the same month is tried (16, 14, 17, 13, ...).
#
# Usage: bash discover.sh > files.tsv   (writes nothing else)
set -euo pipefail

BASE_URL="https://proba2.sidc.be/lyra/data/bsd"
UA="openzl-public-datasets-proba2-lyra/1.0"
TMP="$(mktemp -d /tmp/lyra_discover.XXXXXX)"
trap 'rm -rf "$TMP"' EXIT

printf 'date\tfilename\tsize_bytes\tlast_modified\tnaxis2\talgor_v\tfits_date\tsha256\n'

y=2011; m=1
while [ $(( y * 100 + m )) -le 202610 ]; do
  mm="$(printf '%02d' "$m")"
  chosen=""
  for dd in 15 16 14 17 13 18 12 19 11 20 10 21 9 22 8; do
    d2="$(printf '%02d' "$dd")"
    fn="lyra_${y}${mm}${d2}-000000_lev2_std.fits"
    url="$BASE_URL/$y/$mm/$d2/$fn"
    if ! curl --fail --silent --show-error --location --max-time 60 --retry 5 --retry-delay 5 \
        --user-agent "$UA" --head "$url" -o "$TMP/head.txt" 2>/dev/null; then
      echo "skip $y-$mm-$d2: HEAD failed" >&2
      continue
    fi
    curl --fail --silent --show-error --location --max-time 60 --retry 5 --retry-delay 5 \
      --user-agent "$UA" --range 0-8639 "$url" -o "$TMP/hdr.bin"
    if row="$(python3 -I - "$TMP/head.txt" "$TMP/hdr.bin" "$y-$mm-$d2" "$fn" <<'PY'
import sys
head, hdr, date, fn = sys.argv[1:5]
h = {}
for line in open(head, encoding="latin-1"):
    if ":" in line:
        k, v = line.split(":", 1)
        h[k.strip().lower()] = v.strip()
size = int(h["content-length"])
lm = h.get("last-modified", "-")
data = open(hdr, "rb").read()

def parse(off):
    cards = {}
    pos = off
    while pos + 80 <= len(data):
        c = data[pos:pos + 80].decode("ascii")
        pos += 80
        if c.startswith("END") and c[3:].strip() == "":
            end = ((pos + 2879) // 2880) * 2880
            return cards, end
        if len(c) > 9 and c[8] == "=":
            v = c[10:].split("/", 1)[0].strip() if not c[10:].strip().startswith("'") else c[10:].strip()
            if v.startswith("'"):
                v = v[1:].split("'", 1)[0].rstrip()
            cards[c[:8].strip()] = v
    raise SystemExit("no END card")

p, e0 = parse(0)
b, e1 = parse(e0)
naxis2 = int(b["NAXIS2"])
ok = (p.get("NAXIS") == "0" and p.get("INSTRUME") == "LYRA" and p.get("LEVEL") == "2"
      and p.get("OBS_MODE") == "standard" and p.get("ALGOR_V") == "EDG=2.1  BSDG=1.0"
      and p.get("FILENAME") == fn and b.get("XTENSION") == "BINTABLE"
      and b.get("EXTNAME") == "IRRAD LEVEL 2" and b.get("NAXIS1") == "45"
      and b.get("TFIELDS") == "6" and b.get("PCOUNT") == "0" and b.get("GCOUNT") == "1"
      and 1500000 <= naxis2 <= 1728000
      and size == ((e1 + naxis2 * 45 + 2879) // 2880) * 2880)
if not ok:
    print(f"reject {date}: naxis2={naxis2} size={size} algor={p.get('ALGOR_V')!r}", file=sys.stderr)
    sys.exit(1)
print(f"{date}\t{fn}\t{size}\t{lm}\t{naxis2}\t{p['ALGOR_V']}\t{p.get('DATE', '-')}\t-")
PY
)"; then
      chosen="$row"
      break
    fi
    sleep 1
  done
  if [ -z "$chosen" ]; then
    echo "FATAL: no acceptable day in $y-$mm" >&2
    exit 1
  fi
  printf '%s\n' "$chosen"
  sleep 1
  m=$(( m + 7 ))
  if [ "$m" -gt 12 ]; then m=$(( m - 12 )); y=$(( y + 1 )); fi
done
