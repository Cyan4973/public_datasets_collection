#!/usr/bin/env bash
# Download the 330 MusicNet label CSVs (320 train + 10 test) listed in
# sources.tsv from the Hugging Face mirror DreamyWanderer/MusicNet at a pinned
# commit, plus licence and revision evidence:
#   - DataCite metadata for the upstream DOI 10.5281/zenodo.5120004
#     (rightsList must carry cc-by-4.0; title MusicNet; Thickstun/Harchaoui/Kakade)
#   - the HF tree listings of data/train and data/test at the pinned commit
#     (must list exactly the pinned *.csv paths, sizes and git blob ids)
# The .wav audio files are never fetched.
# Per label file: curl with retries, exact byte size and git blob SHA-1 check,
# then every file is parsed (exact MusicNet header, 7 fields per row, integer
# start_time <= end_time); invalid payloads are removed and the script fails.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hf_musicnet_note_onset_sample_index_u32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
UA="openzl-public-datasets-musicnet/1.0"
export PYTHONDONTWRITEBYTECODE=1

REV="15078b3037afe83bdcacb9cea14232e4debffd2b"
BASE="https://huggingface.co/datasets/DreamyWanderer/MusicNet/resolve/$REV"
TREE_API="https://huggingface.co/api/datasets/DreamyWanderer/MusicNet/tree/$REV/data"
DATACITE_URL="https://api.datacite.org/dois/10.5281/zenodo.5120004"

mkdir -p "$DOWNLOAD_DIR/evidence" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID revision=$REV"

size_of() { stat -L -c %s "$1"; }

fetch_small() {
  local url="$1" out="$2"
  rm -f "$out.part"
  curl --fail --silent --show-error --location --retry 5 --retry-delay 5 --retry-all-errors \
    --max-time 180 --max-filesize 5000000 --user-agent "$UA" --output "$out.part" "$url"
  mv "$out.part" "$out"
}

# 1. Licence evidence (upstream DOI) and revision evidence (tree listings).
fetch_small "$DATACITE_URL" "$DOWNLOAD_DIR/evidence/datacite_zenodo_5120004.json"
fetch_small "$TREE_API/train" "$DOWNLOAD_DIR/evidence/hf_tree_train.json"
fetch_small "$TREE_API/test" "$DOWNLOAD_DIR/evidence/hf_tree_test.json"
python3 -I - "$DOWNLOAD_DIR/evidence" "$SOURCES" <<'PY'
import json
import sys
from pathlib import Path

ev, sources = Path(sys.argv[1]), Path(sys.argv[2])
attrs = json.loads((ev / "datacite_zenodo_5120004.json").read_text())["data"]["attributes"]
if attrs.get("doi", "").lower() != "10.5281/zenodo.5120004":
    raise SystemExit("DataCite record is not 10.5281/zenodo.5120004")
if [t.get("title") for t in attrs.get("titles", [])][:1] != ["MusicNet"]:
    raise SystemExit("DataCite title is not MusicNet")
families = {c.get("familyName") for c in attrs.get("creators", [])}
if not {"Thickstun", "Harchaoui", "Kakade"} <= families:
    raise SystemExit(f"DataCite creators unexpected: {families}")
rights = [r for r in attrs.get("rightsList", []) if r.get("rightsIdentifier", "").lower() == "cc-by-4.0"]
if not rights or rights[0].get("rights") != "Creative Commons Attribution 4.0 International":
    raise SystemExit("DataCite rightsList lacks Creative Commons Attribution 4.0 International (cc-by-4.0)")
desc = " ".join(d.get("description", "") for d in attrs.get("descriptions", []))
if "330 freely-licensed classical music recordings" not in desc or "CSV-encoded note label files" not in desc:
    raise SystemExit("DataCite description does not describe the 330 MusicNet recordings and CSV labels")
print("licence_ok doi=10.5281/zenodo.5120004 rights=cc-by-4.0")

pinned = {}
for line in sources.read_text().splitlines()[1:]:
    split, mid, path, size, oid, wav = line.split("\t")
    pinned[path] = (int(size), oid, int(wav))
listed = {}
wavs = {}
for split in ("train", "test"):
    for e in json.loads((ev / f"hf_tree_{split}.json").read_text()):
        if e.get("type") != "file":
            continue
        if e["path"].endswith(".csv"):
            listed[e["path"]] = (e["size"], e["oid"])
        elif e["path"].endswith(".wav"):
            wavs[e["path"][:-4] + ".csv"] = e["size"]
if set(listed) != set(pinned):
    raise SystemExit(f"tree listing csv set differs from sources.tsv: "
                     f"{sorted(set(listed) ^ set(pinned))[:10]}")
for path, (size, oid, wav) in pinned.items():
    if listed[path] != (size, oid) or wavs.get(path) != wav:
        raise SystemExit(f"tree listing disagrees with sources.tsv for {path}")
print(f"revision_ok csv_files={len(listed)} listing matches sources.tsv")
PY

# 2. Label CSVs (sources.tsv: split, musicnet_id, path, size_bytes, git_blob_sha1, wav_size_bytes).
n_total=$(($(wc -l < "$SOURCES") - 1))
bytes_total="$(tail -n +2 "$SOURCES" | awk -F'\t' '{s+=$4} END {printf "%d", s}')"
echo "sources files=$n_total bytes=$bytes_total"
fetched=0; hits=0
while IFS=$'\t' read -r split mid path size oid wav; do
  dest="$DOWNLOAD_DIR/$path"
  part="$dest.part"
  mkdir -p "$(dirname "$dest")"
  if [ -f "$dest" ] && [ "$(size_of "$dest")" = "$size" ]; then
    hits=$((hits + 1))
    continue
  fi
  rm -f "$dest" "$part"
  attempt=0
  until [ -f "$part" ] && [ "$(size_of "$part")" = "$size" ]; do
    attempt=$((attempt + 1))
    if [ "$attempt" -gt 6 ]; then
      echo "FATAL: $path still incomplete after 6 attempts; re-run to resume" >&2
      exit 1
    fi
    if [ -f "$part" ] && [ "$(size_of "$part")" -gt "$size" ]; then rm -f "$part"; fi
    curl --fail --location --silent --show-error -C - \
      --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 --max-filesize 5000000 \
      --user-agent "$UA" --output "$part" "$BASE/$path" \
      || { echo "curl exited non-zero for $path (attempt $attempt)"; sleep 5; }
  done
  mv "$part" "$dest"
  fetched=$((fetched + 1))
  if [ $((fetched % 50)) = 0 ]; then echo "progress fetched=$fetched cache_hits=$hits of=$n_total"; fi
done < <(tail -n +2 "$SOURCES")
echo "fetch_done fetched=$fetched cache_hits=$hits files=$n_total"

# 3. Semantic validation of every file (size, git blob id, header, row structure).
if ! python3 -I "$RECIPE_DIR/scripts/musicnet_labels.py" check-all "$DOWNLOAD_DIR" "$SOURCES"; then
  echo "FATAL: label validation failed; removing files that differ from the pin" >&2
  python3 -I - "$DOWNLOAD_DIR" "$SOURCES" <<'PY'
import hashlib, sys
from pathlib import Path
root, src = Path(sys.argv[1]), Path(sys.argv[2])
for line in src.read_text().splitlines()[1:]:
    _, _, path, size, oid, _ = line.split("\t")
    p = root / path
    if p.exists():
        d = p.read_bytes()
        if len(d) != int(size) or hashlib.sha1(b"blob %d\0" % len(d) + d).hexdigest() != oid:
            p.unlink(); print(f"removed {path}")
PY
  exit 1
fi

echo "[$(date -Is)] download done dataset=$DATASET_ID files=$n_total csv_bytes=$bytes_total"
