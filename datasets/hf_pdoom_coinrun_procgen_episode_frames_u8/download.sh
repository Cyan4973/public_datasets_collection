#!/usr/bin/env bash
# Fetch the two pinned CoinRun test-split ArrayRecord shards plus the dataset
# metadata, dataset card and Procgen asset-license file. curl only.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hf_pdoom_coinrun_procgen_episode_frames_u8"
HF_REV="aaf8f4c8a77c6059ace243a1e4838ece7eb4fdd1"
HF_BASE="https://huggingface.co/datasets/p-doom/coinrun-dataset/resolve/$HF_REV"
PROCGEN_REV="37b521dbb530f0734fd82f72d921f5e0e715c0d1"
PROCGEN_BASE="https://raw.githubusercontent.com/openai/procgen/$PROCGEN_REV"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-coinrun/1.0"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID hf_rev=$HF_REV"

# local_name|url|bytes|sha256
RESOURCES=(
  "test_data_0000.array_record|$HF_BASE/test/data_0000.array_record|10551296|4dadbb5136b45f8786364e8a71922bdd0c3ce6218d8d97cbff7d9e8822db269a"
  "test_data_0001.array_record|$HF_BASE/test/data_0001.array_record|10092544|bb9e9eec0c20633d48b69aad935bf04b7cbc931deeeedd9c897d132878eeb796"
  "metadata.json|$HF_BASE/metadata.json|963841|f1f579f0df248b17eb1926f01130714d5df0940288324fd4bf801a552d6cb0c3"
  "hf_dataset_card_README.md|$HF_BASE/README.md|1933|febdefee3ce343ef592ed8b3223d0af6da7af39a209bb8e1cc67cdad6cc437bb"
  "procgen_ASSET_LICENSES.md|$PROCGEN_BASE/ASSET_LICENSES.md|2091|2d8857c3fe4252eb19eaf1187274a0aa4ea8c4ca0bea389268f7b118c0c72141"
)

check_file() {
  local path="$1" bytes="$2" sha="$3"
  [ -f "$path" ] || return 1
  [ "$(wc -c < "$path" | tr -d ' ')" = "$bytes" ] || return 1
  printf '%s  %s\n' "$sha" "$path" | sha256sum --check --status
}

for entry in "${RESOURCES[@]}"; do
  IFS='|' read -r name url bytes sha <<< "$entry"
  out="$DOWNLOAD_DIR/$name"
  if [ "${FORCE_DOWNLOAD:-0}" != "1" ] && check_file "$out" "$bytes" "$sha"; then
    echo "cache_hit $name bytes=$bytes"
    continue
  fi
  [ "${FORCE_DOWNLOAD:-0}" = "1" ] && rm -f "$out" "$out.part"
  rm -f "$out"
  # a stale .part larger than the target can never resume correctly
  if [ -f "$out.part" ] && [ "$(wc -c < "$out.part" | tr -d ' ')" -ge "$bytes" ]; then
    rm -f "$out.part"
  fi
  echo "downloading $name expected_bytes=$bytes url=$url"
  curl --fail --location --continue-at - \
    --retry 10 --retry-delay 5 --retry-all-errors \
    --speed-limit 1024 --speed-time 120 \
    --user-agent "$UA" --output "$out.part" "$url"
  actual="$(wc -c < "$out.part" | tr -d ' ')"
  if [ "$actual" != "$bytes" ]; then
    echo "FATAL: $name size $actual != expected $bytes" >&2
    exit 1
  fi
  if ! printf '%s  %s\n' "$sha" "$out.part" | sha256sum --check --status; then
    rm -f "$out.part"
    echo "FATAL: $name SHA-256 mismatch (partial removed; re-run to refetch)" >&2
    exit 1
  fi
  mv "$out.part" "$out"
  echo "ok $name bytes=$bytes sha256=$sha"
done

# Semantic validation: Riegeli/ArrayRecord structure, metadata identity,
# dataset license and asset-license text.
python3 -I - "$DOWNLOAD_DIR" <<'PY'
import json
import struct
import sys
from pathlib import Path

d = Path(sys.argv[1])
for shard in ("test_data_0000.array_record", "test_data_0001.array_record"):
    buf = (d / shard).read_bytes()
    if len(buf) % 65536 or len(buf) < 2 * 65536:
        raise SystemExit(f"{shard}: size is not a multiple of the Riegeli block size")
    _h, prev, nxt = struct.unpack_from("<QQQ", buf, 0)
    _hh, size, _dh, tn, dec = struct.unpack_from("<QQQQQ", buf, 24)
    if (prev, nxt, size, tn, dec) != (0, 64, 0, ord("s"), 0):
        raise SystemExit(f"{shard}: missing Riegeli signature chunk")
    _hh, size, _dh, tn, dec = struct.unpack_from("<QQQQQ", buf, 64)
    if chr(tn & 0xFF) != "r" or tn >> 8 != 1 or buf[104] != ord("z"):
        raise SystemExit(f"{shard}: first data chunk is not a one-record zstd simple chunk")
    print(f"{shard}: riegeli_signature=ok first_chunk_decoded_bytes={dec}")

meta = json.loads((d / "metadata.json").read_text())
if meta.get("env") != "coinrun" or meta.get("num_episodes_test") is None:
    raise SystemExit("metadata.json is not the CoinRun dataset metadata")
names = {Path(e["path"]).name: e for e in meta["episode_metadata_test"]}
for n in ("data_0000.array_record", "data_0001.array_record"):
    if names.get(n, {}).get("num_chunks") != 100:
        raise SystemExit(f"metadata.json does not list test/{n} with 100 chunks")
print("metadata=ok env=coinrun test_chunks=100+100")

card = (d / "hf_dataset_card_README.md").read_text()
if "license: cc0-1.0" not in card or "CoinRun" not in card:
    raise SystemExit("dataset card lacks the CC0-1.0 license declaration")
assets = (d / "procgen_ASSET_LICENSES.md").read_text()
if "Author: kenney" not in assets or "CC0" not in assets:
    raise SystemExit("Procgen ASSET_LICENSES.md content unexpected")
print("license_text=ok dataset=CC0-1.0 assets=CC0/CC-BY/OGA-BY attribution file present")
PY

echo "[$(date -Is)] download done dataset=$DATASET_ID"
