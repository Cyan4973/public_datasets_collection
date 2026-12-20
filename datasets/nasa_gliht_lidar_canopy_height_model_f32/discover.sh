#!/usr/bin/env bash
# Authoring-time discovery (NOT run by download/build/verify). Reproduces how
# sources.tsv was resolved:
#   1. GET the G-LiHT campaign index (Apache listing of ~1,614 directories).
#   2. Split campaign names into five pinned regional strata by prefix:
#        AK = ^AK_ (Alaska boreal forest and tundra)
#        PR = ^PR_ (Puerto Rico tropical/subtropical forest)
#        MX = ^AMIGACarb_ (Mexico dry and tropical forest, AMIGACarb project)
#        FL = ^FL_ (Florida wetlands, pine and hardwood forest)
#        NE = ^(ME|MA)_ (New England: Maine and Massachusetts forests)
#   3. Within each stratum sort names bytewise and visit them in golden-ratio
#      order (key = frac(i * 0.6180339887498949) over the sorted index i), which
#      spreads the visits over dates and sites deterministically.
#   4. Skip names that denote calibration, test, backup or superseded copies
#      (regex (?i)((^|_)cal(_|$)|tarp|runway|test|_bak$|_orig$)).
#   5. For each visited campaign: HEAD <c>/lidar/geotiff/<c>_CHM.tar.gz; keep it
#      if HTTP 200 and 1,000,000 <= Content-Length <= 30,000,000 (small-to-
#      medium tars only); then GET the last 8 bytes (gzip trailer: CRC32 and
#      ISIZE of the uncompressed tar) and pin them. Skip a campaign whose
#      ISIZE equals one already kept in the same stratum: identical tar sizes
#      mark a re-flight of the same planned strip footprint (e.g. the PR BG0
#      plot flown am/noon on several days), i.e. near-duplicate rasters.
#   6. Stop a stratum after 6 kept campaigns (or 120 visits). Requests are
#      paced (0.5 s) against the single NASA server.
#   build.sh then keeps at most 4 evenly spaced quality-passing strips per
#   campaign (see scripts/gliht_chm.py), so 30 campaigns -> at most 120 strips.
# Output: sources.tsv in this recipe directory (stratum, campaign, url,
# size_bytes, etag, last_modified, gzip_crc32, gzip_isize).
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BASE="https://glihtdata.gsfc.nasa.gov/files/G-LiHT/"
WORK="${DISCOVER_WORK:-/tmp/autocollect/nasa_gliht_lidar_canopy_height_model_f32/discover}"
OUT="${DISCOVER_OUT:-$RECIPE_DIR/sources.tsv}"
KEEP_PER_STRATUM=6
MAX_VISITS=120
UA="openzl-public-datasets-gliht-chm/1.0"
mkdir -p "$WORK"

curl -fsS --max-time 120 --user-agent "$UA" -o "$WORK/index.html" "$BASE"

python3 -I - "$WORK/index.html" > "$WORK/visit_order.tsv" <<'PY'
import re, sys
html = open(sys.argv[1], encoding="latin1").read()
names = sorted({h[:-1] for h in re.findall(r'href="([^"/?][^"]*/)"', html)}, key=lambda s: s.encode())
strata = [("AK", r"^AK_"), ("PR", r"^PR_"), ("MX", r"^AMIGACarb_"), ("FL", r"^FL_"), ("NE", r"^(ME|MA)_")]
phi = 0.6180339887498949
for sid, pat in strata:
    skip = re.compile(r"(?i)((^|_)cal(_|$)|tarp|runway|test|_bak$|_orig$)")
    members = [n for n in names if re.match(pat, n) and "%" not in n and not skip.search(n)]
    order = sorted(range(len(members)), key=lambda i: ((i * phi) % 1.0, i))
    for rank, i in enumerate(order):
        print(f"{sid}\t{rank}\t{members[i]}")
PY

printf 'stratum\tcampaign\turl\tsize_bytes\tetag\tlast_modified\tgzip_crc32\tgzip_isize\n' > "$OUT.part"
for sid in AK PR MX FL NE; do
  kept=0
  visits=0
  seen_isize=" "
  while IFS=$'\t' read -r s rank camp; do
    [ "$s" = "$sid" ] || continue
    [ "$kept" -lt "$KEEP_PER_STRATUM" ] || break
    [ "$visits" -lt "$MAX_VISITS" ] || break
    visits=$((visits + 1))
    url="${BASE}${camp}/lidar/geotiff/${camp}_CHM.tar.gz"
    hdr="$(curl -sS -I --max-time 60 --user-agent "$UA" "$url" | tr -d '\r' || true)"
    sleep 0.5
    status="$(printf '%s\n' "$hdr" | awk '/^HTTP\//{s=$2} END{print s}')"
    [ "$status" = "200" ] || { echo "skip $camp status=$status" >&2; continue; }
    size="$(printf '%s\n' "$hdr" | awk 'tolower($1)=="content-length:"{v=$2} END{print v}')"
    etag="$(printf '%s\n' "$hdr" | awk 'tolower($1)=="etag:"{v=$2} END{gsub(/"/,"",v); print v}')"
    lm="$(printf '%s\n' "$hdr" | awk 'tolower($1)=="last-modified:"{$1=""; v=substr($0,2)} END{print v}')"
    if [ "$size" -lt 1000000 ] || [ "$size" -gt 30000000 ]; then
      echo "skip $camp size=$size" >&2; continue
    fi
    trailer="$(curl -fsS --max-time 60 --user-agent "$UA" -r -8 "$url" | od -An -tu4 | tr -s ' ')"
    sleep 0.5
    crc="$(printf '%s' "$trailer" | awk '{printf "%08x", $1}')"
    isize="$(printf '%s' "$trailer" | awk '{print $2}')"
    [ -n "$isize" ] && [ "$isize" -gt 0 ] || { echo "skip $camp bad trailer" >&2; continue; }
    case "$seen_isize" in *" $isize "*) echo "skip $camp duplicate isize=$isize" >&2; continue ;; esac
    seen_isize="$seen_isize$isize "
    kept=$((kept + 1))
    printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$sid" "$camp" "$url" "$size" "$etag" "$lm" "$crc" "$isize" >> "$OUT.part"
    echo "keep $sid $camp size=$size isize=$isize kept=$kept" >&2
  done < "$WORK/visit_order.tsv"
done
mv "$OUT.part" "$OUT"
echo "wrote $OUT" >&2
