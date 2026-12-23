#!/usr/bin/env bash
# Parse every beat-type MIDI file of the pinned Groove MIDI-only zip (local
# file only) and emit three uint8 series: TD-11 hit key, hit velocity, and CC4
# hi-hat pedal position, one sample per MIDI file per series.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="magenta_groove_midi_td11_drum_hit_events_u8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

python3 -I "$RECIPE_DIR/scripts/groove_hits.py" selftest
python3 -I "$RECIPE_DIR/scripts/groove_hits.py" build --data-root "$DATA_ROOT"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
