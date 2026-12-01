#!/usr/bin/env bash
# Documents how scripts/star_files.tsv was resolved (metadata probes only; run
# by the recipe author, not by download.sh).
#
# Selection (2026-11-30):
#   * 19 files (20 minus e10641) from the autocollect scout crawl of EMPIAR entries up to ~12100,
#     kept because they hold one RELION refinement particle loop with
#     _rlnAngleRot/_rlnAngleTilt/_rlnAnglePsi and pass the float32 round-trip
#     guard on tilt (< 0.5 of tokens float32-reproducible at printed decimals).
#   * 6 files from the builder's crawl of EMPIAR-12100..13350: entry JSON
#     (https://www.ebi.ac.uk/empiar/api/entry/EMPIAR-N/) -> imagesets whose
#     category contains "particle" -> autoindex listing of each imageset
#     directory and of data/ -> *.star >= 10 MB not named *model* -> 400 KB
#     range probe -> same guard.  Of 59 such files: 15 had no angle loop
#     (extraction/initial picks), 13345 (23 files), 12180, 12443, 12444, 12510,
#     12552, 13011, 13209 round-trip float32 at ~100 % (cryoSPARC/pyem exports),
#     13104-13106 ("float16" study) are mixed 0.28-0.74 and were excluded as a
#     different export path, 12121 and 12800 are helical refinements
#     (_rlnHelicalTubeID, tilt prior 90) and were excluded as a different
#     regime, 12450 EMD-52071..52073 are focused/class re-refinements of the
#     EMD-52070 consensus particles (only the consensus is kept), and 13110
#     keeps job150/run_data.star only (the other job150 files are iterations of
#     the same refinement; job144/shiny.star is its polishing input).
#   * e10641_dataset_all (scout list) was dropped after the first download:
#     only 3,030 distinct (rot, tilt) pairs (HEALPix order 4), below the
#     >= 5,000 distinct-value guard.
#   * Excluded by the scout and kept excluded: 10579, 10674, 11899, the 10687
#     U2/brr2 focused refinements, and the float32-exact files listed in the
#     README.
#
# For each pinned file this prints: key, entry, relpath, HEAD Content-Length,
# Last-Modified and the SHA-256 of the first 65,536 bytes (one range GET).
set -euo pipefail
UA="openzl-public-datasets-acquisition/1.0"
BASE="https://ftp.ebi.ac.uk/empiar/world_availability"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

while read -r key entry relpath; do
  [[ -z "$key" || "$key" == \#* ]] && continue
  url="$BASE/$entry/$relpath"
  hdr="$(curl -sfIL --max-time 60 -A "$UA" "$url" | tr -d '\r')"
  size="$(awk -F': ' 'tolower($1)=="content-length"{v=$2} END{print v}' <<<"$hdr")"
  lm="$(awk -F': ' 'tolower($1)=="last-modified"{v=$2} END{print v}' <<<"$hdr")"
  curl -sfL --max-time 120 -A "$UA" -r 0-65535 -o "$TMP/head" "$url"
  [[ "$(stat -c %s "$TMP/head")" == 65536 ]] || { echo "short range for $key" >&2; exit 1; }
  hs="$(sha256sum "$TMP/head" | cut -d' ' -f1)"
  printf '%s\t%s\t%s\t%s\t%s\t%s\t-\n' "$key" "$entry" "$relpath" "$size" "$lm" "$hs"
done <<'EOF'
e10400_run_data 10400 data/Particles/run_data.star
e10401_global_run_data 10401 data/Picked_particles_processed_classified_conformations/global_run_data.star
e10409_map1_refine3d 10409 data/Map1_Refine3D.star
e10585_run_data 10585 data/Particles/run_data.star
e10642_final_particles 10642 data/final-particle-stack/final-particles.star
e10662_run_data_pose2 10662 data/SN407_particles/run_data_pose2.star
e10667_run_it015_data 10667 data/upload/run_it015_data.star
e10687_core_refinement 10687 data/EMPIAR_C/core_refinement_EMD12107_data.star
e10714_dataset_all 10714 data/Particles/dataset-all.star
e10975_dataset0_run_data 10975 data/Particles/dataset0_run_data.star
e10975_dataset1_run_data 10975 data/Particles/dataset1_run_data.star
e10996_dataset2_all 10996 data/Particles/dataset2-all.star
e11211_job067 11211 data/job067/job067.star
e11559_join_particles 11559 data/raw/join_particles.star
e11570_run_data 11570 data/tif-frames/run_data.star
e11571_run_data 11571 data/temp6_tif-frames_fixed/run_data.star
e11572_j158_run_data 11572 data/temp7_tif-frames/J158_run_data.star
e11573_run_data 11573 data/tempdNTP_tif-frames/run_data.star
e11574_run_data 11574 data/templena_tif-frames_fixed/run_data.star
e12272_job1409_shiny 12272 data/job1409/shiny.star
e12272_job1468_shiny 12272 data/job1468/shiny.star
e12450_emd52070_particlestack 12450 data/ParticleStacks/EMD-52070/EMD-52070_ParticleStack.star
e12875_pore_j913_run_data 12875 data/aLTX_Coordinates_Pore_4_EMPIAR/Pore_aLTX_j913_run_data.star
e12875_prepore_j459_run_data 12875 data/aLTX_Coordinates_Prepore_4_EMPIAR/Prepore_aLTX_j459_run_data.star
e13110_job150_run_data 13110 data/job150/run_data.star
EOF
