#!/usr/bin/env bash
# Fetch the pinned Groove MIDI Dataset v1.0.0 MIDI-only archive (3,260,318 B)
# from the official Magenta Google Cloud Storage bucket and validate it:
# exact size, SHA-256, ZIP integrity (CRC of every member), 1,150 .mid
# members each starting with MThd, the CC BY 4.0 groove/LICENSE text, and an
# info.csv that lists exactly the 1,150 MIDI members (503 beat, 647 fill).
# Re-runs keep a valid archive and resume a partial one.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="magenta_groove_midi_td11_drum_hit_events_u8"
DL="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
URL="https://storage.googleapis.com/magentadata/datasets/groove/groove-v1.0.0-midionly.zip"
OUT="$DL/groove-v1.0.0-midionly.zip"
SIZE=3260318
SHA256="651cbc524ffb891be1a3e46d89dc82a1cecb09a57c748c7b45b844c4841dcc1e"

mkdir -p "$DL" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

archive_ok() {
  [[ -f "$OUT" ]] || return 1
  [[ "$(stat -c %s "$OUT")" == "$SIZE" ]] || return 1
  [[ "$(sha256sum "$OUT" | awk '{print $1}')" == "$SHA256" ]] || return 1
  return 0
}

if archive_ok; then
  echo "archive already present and valid"
else
  rm -f "$OUT"
  # A stale .part larger than the pinned size cannot be resumed.
  if [[ -f "$OUT.part" && "$(stat -c %s "$OUT.part")" -gt "$SIZE" ]]; then rm -f "$OUT.part"; fi
  curl -fL -C - --retry 10 --retry-delay 5 --retry-all-errors \
    --speed-limit 1024 --speed-time 120 \
    -o "$OUT.part" "$URL"
  mv "$OUT.part" "$OUT"
  archive_ok || { echo "archive size/SHA-256 mismatch (expected $SIZE B, sha256 $SHA256)" >&2; rm -f "$OUT"; exit 1; }
fi

python3 -I - "$OUT" <<'PY'
import csv, io, sys, zipfile
z = zipfile.ZipFile(sys.argv[1])
bad = z.testzip()
if bad is not None:
    sys.exit(f"CRC failure in member {bad}")
names = z.namelist()
mids = sorted(n for n in names if n.endswith(".mid"))
if len(mids) != 1150:
    sys.exit(f"expected 1150 .mid members, found {len(mids)}")
for n in mids:
    if not n.startswith("groove/drummer") or z.read(n)[:4] != b"MThd":
        sys.exit(f"member {n} is not an SMF under groove/drummer*")
lic = z.read("groove/LICENSE").decode("utf-8")
if "Creative Commons Attribution 4.0 International License" not in lic:
    sys.exit("groove/LICENSE lacks the CC BY 4.0 statement")
rows = list(csv.DictReader(io.StringIO(z.read("groove/info.csv").decode("utf-8"))))
listed = sorted("groove/" + r["midi_filename"] for r in rows)
if listed != mids:
    sys.exit("info.csv midi_filename set differs from the archive's .mid members")
types = {}
for r in rows:
    types[r["beat_type"]] = types.get(r["beat_type"], 0) + 1
if types != {"beat": 503, "fill": 647}:
    sys.exit(f"unexpected beat_type counts {types}")
print(f"zip ok: {len(names)} entries, {len(mids)} MIDI members, beat_type {types}, licence CC BY 4.0")
PY

sha256sum "$OUT" > "$DL/sha256.lock"
echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$(stat -c %s "$OUT")"
