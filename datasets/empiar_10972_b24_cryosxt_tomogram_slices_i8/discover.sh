#!/usr/bin/env bash
# Metadata-only discovery that produced scripts/tomograms.tsv, scripts/z_profiles.tsv
# and the section list in scripts/slices.tsv. Not run by download.sh.
#
# 1. Fetch the 1024-byte MRC header of all 14 EMPIAR-10972 .rec files and print
#    mode / dims / IMOD stamp / flags / Content-Range size (only mode-0,
#    IMOD-stamped, signed-byte 946x946 files qualify; see README for the 6
#    excluded files and for the 4 near-flat HFF-hTERT volumes).
# 2. For each pinned tomogram, probe every 12th section (z = 6, 18, ...) with ONE
#    multipart byte-range request for 32 strided rows (rows 15, 45, ..., 945;
#    30,272 bytes) and record the signed-voxel mean / sd / distinct / modal
#    fraction per section (about 1 MB per tomogram).
# 3. Recompute the section selection ('cryosxt.py select') from the profiles.
# Section SHA-256 pins in scripts/slices.tsv are filled from the first verified
# download with 'cryosxt.py record-sha'.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATASET_ID="empiar_10972_b24_cryosxt_tomogram_slices_i8"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
OUT_DIR="$DATA_ROOT/discovery/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PY=(python3 -I -B "$RECIPE_DIR/scripts/cryosxt.py")
BASE="https://ftp.ebi.ac.uk/empiar/world_availability/10972/data"
CURL=(curl --fail --silent --show-error --location --retry 10 --retry-delay 5 --retry-all-errors --max-time 120 --user-agent "openzl-public-datasets-empiar-discovery/1.0")
ALL_FILES=(
  hsv_remodelling/hsv_perinuclear_viral_particle_hff-htert/KLN_Dec2018_Box14_Grid2_D3F.SXT.FOV1.rec
  hsv_remodelling/early_stage_hsv_u2os/SXT/KLN_July2020_Box1G2_B1F.SXT.FOV3.rec
  hsv_remodelling/early_stage_hsv_u2os/SXT/KLN_July2020_Box1G2_D3A.SXT.FOV1.rec
  hsv_remodelling/hsv_cell_surface_viral_particles_hff-htert/SXT/KLN_Feb2019_Feb2_Grid3_E3C.SXT.FOV1.rec
  hsv_remodelling/hsv_cytoplasmic_viral_particles_hff-htert/SXT/KLN_Dec2018_Box12_Grid2_E4D.SXT.FOV2.rec
  hsv_remodelling/hsv_nuclear_capsids_hff-htert/SXT/KLN_Feb2019_Feb2G1_D4F.SXT.FOV1.rec
  hsv_remodelling/late_stage_hsv_u2os/SXT/BoxK1p3_Grid4_E5D.SXT.FOV2.rec
  hsv_remodelling/late_stage_hsv_u2os/SXT/KLN_July2020_Box8G1_E2E.SXT.FOV2.rec
  hsv_remodelling/uninfected_u2os/SXT/BoxK1p1_Grid2_A4B.SXT.FOV5.rec
  hsv_remodelling/uninfected_u2os/SXT/KLN_July2020_Box2_G2_F5A.SXT.FOV1.rec
  contour_supplementary_figure/HFF-hTERT/SXT/KLN_Oct2020_Box8G2_E1C.SXT.FOV1.rec
  contour_supplementary_figure/HaCaT/SXT/KLN_Jun2018_Box8G2_E5A.SXT.FOV1.rec
  contour_supplementary_figure/U2OS/SXT/KLN_July2020_Box9G3_D5C.SXT.FOV1.rec
  contour_supplementary_figure/Vero/SXT/NV_Box3G3_B3D.SXT.FOV1.rec
)

mkdir -p "$OUT_DIR/headers" "$OUT_DIR/probes" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/discover.$RUN_TS.log" "$LOG_DIR/discover.latest.log") 2>&1
echo "[$(date -Is)] discovery start dataset=$DATASET_ID"

for path in "${ALL_FILES[@]}"; do
  name="$(basename "$path")"
  "${CURL[@]}" --range 0-1023 --dump-header "$OUT_DIR/headers/$name.h" --output "$OUT_DIR/headers/$name.hdr" "$BASE/$path"
  total="$(tr -d '\r' < "$OUT_DIR/headers/$name.h" | awk 'tolower($1)=="content-range:"{split($3,a,"/"); v=a[2]} END{print v}')"
  echo "$path size=$total $("${PY[@]}" parse-header "$OUT_DIR/headers/$name.hdr" | cut -c1-400)"
done

PROFILES="$OUT_DIR/z_profiles.tsv"
printf 'key\tz\trows\tmean\tsd\tdistinct\tmodal_value\tmodal_fraction\tminimum\tmaximum\n' > "$PROFILES.part"
while IFS=$'\t' read -r key path size nz _rest; do
  [[ "$key" == "key" ]] && continue
  for ((z = 6; z < nz; z += 12)); do
    base=$((1024 + z * 946 * 946)); ranges=""
    for ((row = 15; row < 946; row += 30)); do s=$((base + row * 946)); ranges="$ranges,$s-$((s + 945))"; done
    probe="$OUT_DIR/probes/${key}_z$z"
    for attempt in 1 2 3 4 5 6; do
      if "${CURL[@]}" --range "${ranges#,}" --dump-header "$probe.h" --output "$probe.bin" "$BASE/$path" \
          && row_tsv="$("${PY[@]}" profile-row "$key" "$z" "$probe.bin" "$probe.h")"; then
        break
      fi
      row_tsv=""; sleep $((attempt * 20))
    done
    [[ -n "$row_tsv" ]] || { echo "ERROR: probe failed for $key z=$z" >&2; exit 1; }
    echo "$row_tsv" | tee -a "$PROFILES.part"
  done
done < "$RECIPE_DIR/scripts/tomograms.tsv"
mv "$PROFILES.part" "$PROFILES"
echo "profiles written to $PROFILES; compare with $RECIPE_DIR/scripts/z_profiles.tsv"
echo "[$(date -Is)] discovery done dataset=$DATASET_ID"
