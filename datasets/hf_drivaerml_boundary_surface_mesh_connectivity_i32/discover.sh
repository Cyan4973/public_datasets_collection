#!/usr/bin/env bash
# Regenerate selection.tsv: for each selected run (run_1, run_100, run_200,
# run_300, run_400, run_500 at the pinned revision) pin the boundary VTP size,
# LFS sha256 and xet hash from the paths-info API, then locate the
# Polys/connectivity and Polys/offsets base64 blocks with small HTTP Range
# requests only (~5 KB per run):
#   1. bytes 0-2047 -> VTKFile attributes, NumberOfPoints/NumberOfPolys, Points
#      base64 start (its UInt64 header must be 12*NumberOfPoints)
#   2. 272 bytes at the computed Points end -> '</Points><Polys>' + the exact
#      connectivity tag; connectivity base64 start and its UInt64 header
#   3. last 1,024 bytes -> end of the last CellData base64 block
#   4. walk backwards over the fixed CellData order
#      wallShearStressMeanTrim(3) <- pPrime2MeanTrim <- pMeanTrim <- CpMeanTrim,
#      each block ceil((8 + 4*NumberOfPolys*ncomp)/3)*4 chars long, confirming
#      each opening tag and decoded UInt64 header (exact for these arrays);
#      the step before CpMeanTrim must be '</DataArray></Polys><CellData>'
#      -> offsets base64 end
#   5. offsets base64 start = end - ceil((8 + 4*NumberOfPolys)/3)*4; confirm the
#      exact offsets tag, header 4*NumberOfPolys, and that the connectivity
#      block closes right before it -> connectivity base64 end
#   6. last 16 base64 chars of offsets -> offsets[-1] = connectivity id count;
#      the connectivity span must be exactly ceil((8 + 4*count)/3)*4 chars.
# The connectivity UInt64 header (16 x count in this writer) is recorded, not
# trusted. Never fetches bulk bytes, volume_*.vtu, slices/ or whole VTPs.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hf_drivaerml_boundary_surface_mesh_connectivity_i32"
WORK_DIR="${WORK_DIR:-$DATA_ROOT/downloads/$DATASET_ID/discover}"
SELECTION_OUT="${SELECTION_OUT:-$RECIPE_DIR/selection.tsv}"
REVISION="5d448b209bf654503c64ce7261c34fa125f46392"
HF="https://huggingface.co"
API_INFO_URL="$HF/api/datasets/neashton/drivaerml/revision/$REVISION?expand%5B%5D=cardData&expand%5B%5D=sha&expand%5B%5D=gated&expand%5B%5D=private&expand%5B%5D=disabled"
PATHS_INFO_URL="$HF/api/datasets/neashton/drivaerml/paths-info/$REVISION"
RESOLVE_BASE="$HF/datasets/neashton/drivaerml/resolve/$REVISION"
HELPER="$RECIPE_DIR/scripts/drivaerml_conn.py"
UA="openzl-public-datasets-drivaerml/1.0"
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "$WORK_DIR/meta" "$WORK_DIR/probe"
echo "[$(date -Is)] discover start dataset=$DATASET_ID revision=$REVISION work=$WORK_DIR"
python3 -I "$HELPER" selftest

small_get() {  # url output
  rm -f "$2.part"
  curl --fail --silent --show-error --location \
    --retry 6 --retry-all-errors --connect-timeout 30 --max-time 180 \
    --max-filesize 5000000 --user-agent "$UA" --output "$2.part" "$1"
  mv "$2.part" "$2"
}

small_get "$API_INFO_URL" "$WORK_DIR/meta/api_info.json"
small_get "$RESOLVE_BASE/README.md" "$WORK_DIR/meta/README.md"
small_get "$RESOLVE_BASE/LICENSE.txt" "$WORK_DIR/meta/LICENSE.txt"
python3 -I "$HELPER" check-meta --api-info "$WORK_DIR/meta/api_info.json" \
  --readme "$WORK_DIR/meta/README.md" --license "$WORK_DIR/meta/LICENSE.txt"

python3 -I "$HELPER" plan | cut -f2 | sed -e 's#/#%2F#g' -e 's#^#paths=#' | paste -sd '&' - | tr -d '\n' \
  > "$WORK_DIR/meta/paths_form.txt"
rm -f "$WORK_DIR/meta/paths_info.json.part"
curl --fail --silent --show-error --retry 6 --retry-all-errors --connect-timeout 30 --max-time 180 \
  --user-agent "$UA" -X POST --data "@$WORK_DIR/meta/paths_form.txt" \
  --output "$WORK_DIR/meta/paths_info.json.part" "$PATHS_INFO_URL"
mv "$WORK_DIR/meta/paths_info.json.part" "$WORK_DIR/meta/paths_info.json"
python3 -I "$HELPER" pin-paths --out "$WORK_DIR/meta/draft.tsv" "$WORK_DIR/meta/paths_info.json"

probe() {  # repo_path start end size lfs xet output
  local attempt
  for attempt in 1 2 3 4; do
    rm -f "$7" "$7.http"
    if curl --fail --silent --show-error --location --proto-redir =https \
        --retry 6 --retry-all-errors --connect-timeout 30 --max-time 120 \
        --max-filesize 100000 --range "$2-$3" --user-agent "$UA" \
        --dump-header "$7.http" --output "$7" "$RESOLVE_BASE/$1"; then
      python3 -I "$HELPER" check-http --http "$7.http" --start "$2" --end "$3" --size "$4" --lfs "$5" --xet "$6"
      sleep 0.2
      return 0
    fi
    echo "WARN: probe $1 $2-$3 failed (attempt $attempt)" >&2
    sleep 30
  done
  echo "FATAL: probe $1 $2-$3 failed" >&2
  return 1
}

tmp_out="$SELECTION_OUT.part"
python3 -I - > "$tmp_out" <<'PY'
print("\t".join(["run", "path", "size_bytes", "lfs_sha256", "xet_hash", "number_of_points", "number_of_polys",
                 "connectivity_count", "conn_header_u64", "conn_b64_start", "conn_b64_end",
                 "offsets_b64_start", "offsets_b64_end"]))
PY
while IFS=$'\t' read -r run path size lfs xet; do
  [ "$run" = "run" ] && continue
  p="$WORK_DIR/probe/run_$run"
  probe "$path" 0 2047 "$size" "$lfs" "$xet" "$p.head"
  read -r npoints npolys pts_start < <(python3 -I "$HELPER" parse-head --head "$p.head")
  pts_end=$((pts_start + (8 + 12 * npoints + 2) / 3 * 4))
  probe "$path" $((pts_end - 16)) $((pts_end + 255)) "$size" "$lfs" "$xet" "$p.connstart"
  read -r conn_start conn_header < <(python3 -I "$HELPER" conn-start --window "$p.connstart" \
    --window-start $((pts_end - 16)) --points-end "$pts_end")
  tail_start=$((size - 1024))
  probe "$path" "$tail_start" $((size - 1)) "$size" "$lfs" "$xet" "$p.tail"
  end="$(python3 -I "$HELPER" tail-end --tail "$p.tail" --tail-start "$tail_start" --size "$size")"
  for spec in "wallShearStressMeanTrim:3" "pPrime2MeanTrim:1" "pMeanTrim:1" "CpMeanTrim:1"; do
    name="${spec%:*}"
    ncomp="${spec##*:}"
    start=$((end - (8 + 4 * npolys * ncomp + 2) / 3 * 4))
    probe "$path" $((start - 256)) $((start + 15)) "$size" "$lfs" "$xet" "$p.$name.win"
    end="$(python3 -I "$HELPER" walk-step --window "$p.$name.win" --window-start $((start - 256)) \
      --b64-start "$start" --name "$name" --ncomp "$ncomp" --polys "$npolys")"
  done
  offsets_end="$end"
  offsets_start=$((offsets_end - (8 + 4 * npolys + 2) / 3 * 4))
  probe "$path" $((offsets_start - 256)) $((offsets_start + 15)) "$size" "$lfs" "$xet" "$p.offsets.win"
  conn_end="$(python3 -I "$HELPER" walk-step --window "$p.offsets.win" --window-start $((offsets_start - 256)) \
    --b64-start "$offsets_start" --name offsets --ncomp 1 --polys "$npolys")"
  probe "$path" $((offsets_end - 16)) $((offsets_end - 1)) "$size" "$lfs" "$xet" "$p.offsets.last"
  count="$(python3 -I "$HELPER" last-int --chars "$p.offsets.last")"
  python3 -I "$HELPER" pin-run --run "$run" --path "$path" --size "$size" --lfs "$lfs" --xet "$xet" \
    --points "$npoints" --polys "$npolys" --count "$count" --conn-header "$conn_header" \
    --conn-start "$conn_start" --conn-end "$conn_end" --offsets-start "$offsets_start" --offsets-end "$offsets_end" \
    >> "$tmp_out"
  echo "run=$run points=$npoints polys=$npolys ids=$count conn_header=$conn_header conn_b64=[$conn_start,$conn_end) offsets_b64=[$offsets_start,$offsets_end)"
done < "$WORK_DIR/meta/draft.tsv"
mv "$tmp_out" "$SELECTION_OUT"
python3 -I "$HELPER" check-paths --selection "$SELECTION_OUT" "$WORK_DIR/meta/paths_info.json"
echo "[$(date -Is)] discover done selection=$SELECTION_OUT"
