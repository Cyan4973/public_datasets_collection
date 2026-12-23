#!/usr/bin/env bash
# Documentation of how plan.tsv was resolved (run once on 2026-12-22; build and
# verify never run this). Fetches the CD channel inventory into $WORK (default
# a mktemp dir) and writes plan.tsv into $PLAN_OUT (default $WORK/plan.tsv;
# copy it into the recipe deliberately). No data probe is made; see
# scripts/discover.py for why.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BASE="${EARTHSCOPE_FDSNWS_BASE:-https://service.earthscope.org/fdsnws}"
WORK="${WORK:-$(mktemp -d /tmp/cd_cdsn_discover.XXXXXX)}"
PLAN_OUT="${PLAN_OUT:-$WORK/plan.tsv}"
mkdir -p "$WORK"
UA="openzl-public-datasets-collection/1.0 (earthscope_cd_cdsn_lhz_gain_ranged_words_u16 discover)"

curl --fail --silent --show-error --location --max-time 120 --user-agent "$UA" \
  --output "$WORK/cd_channels.txt" \
  "$BASE/station/1/query?net=CD&level=channel&format=text"
python3 -I "$RECIPE_DIR/scripts/discover.py" plan --inventory "$WORK/cd_channels.txt" --out "$PLAN_OUT"
echo "plan written to $PLAN_OUT"
