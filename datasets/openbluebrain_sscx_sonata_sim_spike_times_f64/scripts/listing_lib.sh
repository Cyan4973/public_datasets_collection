# shellcheck shell=bash
# fetch_campaign_listing OUT_DIR: paginated anonymous ListObjectsV2 of campaign
# ae0e75e96c (continuation-token), one XML page per file page_NNN.xml.
# Requires RECIPE_DIR to be set by the caller.

LISTING_BASE="https://openbluebrain.s3.amazonaws.com/?list-type=2&max-keys=1000&prefix=Simulation_data/Simulation_Campaigns/Rat/SSCx/ae0e75e96c/"

fetch_campaign_listing() {
  local out="$1" cont="" page=0 url file
  rm -rf "$out"
  mkdir -p "$out"
  while :; do
    url="$LISTING_BASE"
    if [ -n "$cont" ]; then url="$url&continuation-token=$cont"; fi
    file="$out/$(printf 'page_%03d.xml' "$page")"
    curl -fsS --retry 5 --retry-delay 5 --connect-timeout 30 --max-time 300 "$url" -o "$file"
    cont="$(python3 -I -B "$RECIPE_DIR/scripts/s3_listing.py" next-token "$file")"
    page=$((page + 1))
    if [ -z "$cont" ]; then break; fi
    if [ "$page" -gt 50 ]; then echo "ERROR: listing did not terminate after 50 pages" >&2; return 1; fi
  done
  echo "listing pages: $page"
}
